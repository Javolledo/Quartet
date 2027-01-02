"""Random sessions of the UART. PLAN.md has the requirements and the bins, ../common.py what all protocols share.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/uart

The other end is the device model of verif/devices/uart, and the host side is the driver of examples/uart, with its calls
in an order that the seed chooses.
"""
import importlib.util
import math
import os
import shutil
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[2] / "examples/uart"
sys.path.insert(0, str(EXAMPLE))
spec = importlib.util.spec_from_file_location("sessions", HERE.parent / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)

import uart as lib                                  # noqa: E402  the driver of the example
from bench import Chip                              # noqa: E402
from common import Timebase, delay                  # noqa: E402
from devices.uart import device                     # noqa: E402
from quartet import isa                             # noqa: E402
from quartet.asm import assemble                    # noqa: E402
from quartet.board import Board                     # noqa: E402

HZ = 60_000_000
SLOWEST, FASTEST = -0.025, 0.023        # the peer against the chip, as the README of the example states
RX_SIZE = 128                           # frames that the chip keeps for the host
WRITE_NS = 4_300                        # a write of the host to one register, from its first bit to its effect

# Errors planted on purpose, QUARTET_PLANT=name: (file of the example, text, text that replaces it).
PLANTS = {
    # the transmit ring wraps at half its size
    "ring": ("uart.s", "andi r1, TX_SIZE-1", "andi r1, TX_SIZE/2-1"),
    # the mark "frames were lost before this one" is never taken away
    "mark": ("uart.s", "or r1, r7               ; the first frame that is kept after a loss always comes this way\n"
             "        ldi r7, 0", "or r1, r7"),
    # a low pulse is a start bit, however short
    "glitch": ("uart.v", "started ? rx_last : pin[0]", "started ? rx_last : 1'b0"),
}
DEVICE_PLANTS = ("peer",)               # the peer sends one wrong bit in some bytes
# Faults that the sessions found and that nobody has corrected yet, each with its smallest case in faults/protocol.py.
# While a name is here the sessions stay away from it, so that they can look for the next one. Take it out to try again.
OPEN_FAULTS = sessions.open_faults()

RATE = {"lowest": (7_327, 10_000), "low": (10_000, 100_000), "middle": (100_000, 1_000_000),
        "high": (1_000_000, 4_500_000), "highest": (4_500_000, 5_000_000)}
ERROR = {"slowest": (SLOWEST, SLOWEST + 0.001), "fastest": (FASTEST - 0.001, FASTEST), "equal": (-0.001, 0.001),
         "slow": (SLOWEST, 0), "fast": (0, FASTEST)}
GAP = {"none": (0, 0), "under one bit": (0, 1), "1 to 10 bits": (1, 10), "long": (10, 1e9)}
BIT = [*range(12), "rest"]

SETUP = sessions.Group("uart.setup", {
    "rate": RATE, "chip ppm": [-100, 0, 100], "peer": ERROR, "turn": sessions.TURN, "part": sessions.PART,
    "bits": [7, 8], "parity": ["none", "even", "odd"], "stop": [1, 2], "peer stop": [1, 1.5, 2],
    "jitter": {"none": 0, "small": (0, 1 / 64), "large": (1 / 64, 1 / 32)},
    "thread": [0, 1, 2, 3], "unit": [0, 1], "cluster": [0, 1], "group": [0, 1, 2, 3],
    "neighbours": [False, True], "host reads": [False, True],
}, crosses=[("rate", "peer", "turn"), ("rate", "chip ppm"), ("rate", "part"), ("bits", "parity", "stop"),
            ("stop", "peer stop"), ("rate", "jitter"), ("thread", "unit"), ("rate", "neighbours")])
# What the chip received, one sample for each frame of the peer
RECEIVED = sessions.Group("uart.received", {
    "data": {"zeros": 0, "ones": frozenset((0x7F, 0xFF)), "0x55": 0x55, "0xAA": frozenset((0xAA, 0x2A)),
             "other": (0, 255)},
    "error": ["none", "parity", "framing", "break"],
    "place": ["first", "later"],        # of a burst. The last one of a burst is the one with "rest" after it
    "next": ["rest", "at once", "error", "break"],
    "gap": GAP,
    "sending": BIT,                     # bit of the frame that the chip was sending when this start edge came
}, crosses=[("error", "place", "next"), ("gap", "error")])
RING = sessions.Group("uart.ring", {
    "fill": {"empty": 0, "middle": (1, RX_SIZE - 2), "one free": RX_SIZE - 1, "full": RX_SIZE},
    "host reads now": [False, True], "kept": [False, True]}, crosses=[("fill", "host reads now")])
GLITCH = sessions.Group("uart.glitch", {
    "width": {"under 1/4 bit": (0, 0.25), "1/4 to 1/2 bit": (0.25, 0.5)},
    "where": ["at rest", "after a frame"], "rate": RATE}, crosses=[("width", "where"), ("width", "rate")])
BREAK = sessions.Group("uart.break", {
    "length": {"one frame": (1, 1.25), "up to two frames": (1.25, 2), "long": (2, 100)},
    "then": {"under one bit of rest": (0, 1), "1 to 10 bits of rest": (1, 10), "long rest": (10, 1e9)},
}, crosses=[("length", "then")])
SENT = sessions.Group("uart.sent", {
    "burst": {"1": 1, "2": 2, "3 to 64": (3, 64), "more than the buffer": (65, 1000)},
    "pause": ["none", "short", "long"],
    "data": {"zeros": 0, "ones": frozenset((0x7F, 0xFF)), "0x55": 0x55, "0xAA": frozenset((0xAA, 0x2A)),
             "other": (0, 255)}}, crosses=[("burst", "pause")])
WIRE = sessions.Group("uart.wire", {"gap": GAP, "rate": RATE}, crosses=[("gap", "rate")])
FLUSH = sessions.Group("uart.flush", {"asked": ["while sending", "in the stop bit", "after"]})
STOPPED = sessions.Group("uart.stopped", {"sending": [False, True], "receiving": [False, True],
                                          "frames": {"under one": (0, 1), "more": (1, 100)}},
                         crosses=[("sending", "receiving")])
# Frames that did not reach the other side, and why. The README allows each of these, and the host is told of each:
# by lost(), or by the mark `lost` of the next frame, or, for a frame to send, by the stop that the host made itself.
GONE = sessions.Group("uart.gone", {"where": ["ring full", "line unit", "received at the stop", "sent at the stop"]})
CHANGE = sessions.Group("uart.change", {"what": ["same", "rate", "format", "both"],
                                        "line": ["at rest", "a frame arriving"]}, crosses=[("what", "line")])


def planted(name):
    """A copy of the example with one change. The driver then takes its program and its Verilog from the copy."""
    folder = Path(tempfile.mkdtemp(prefix="plant-"))
    for path in EXAMPLE.glob("uart.*"):
        shutil.copy(path, folder)
    file, old, new = PLANTS[name]
    text = (folder / file).read_text()
    assert old in text, f"the planted error '{name}' no longer fits {file}"
    (folder / file).write_text(text.replace(old, new))
    return folder


class WrongPeer(device.UartTransmitter):
    """The planted error of the device: bit 6 is wrong in the bytes that end in 0b101."""

    async def send_bytes(self, values, gap_ns=0.0, inject_at=None):
        await super().send_bytes([v ^ 0x40 if v & 7 == 5 else v for v in values], gap_ns, inject_at)


def draw_rate(s):
    """(baud that the user asks for, rate that the chip really has). The divider may miss the rate by up to 2 %."""
    low, high = RATE[s.choice(RATE)]
    while True:
        baud = round(s.spread(low, high)) if s.chance(0.7) else s.choice((low, high))
        try:
            div, slow = lib.divider(baud, HZ)
        except ValueError:
            continue
        if s.chance(0.5):               # a rate that the divider has exactly
            baud = min(max(round(HZ / (div * (2 if slow else 1))), low), high)
            div, slow = lib.divider(baud, HZ)
        return baud, HZ / (div * (2 if slow else 1))


def draw_setup(s, clusters):
    baud, real = draw_rate(s)
    where = s.choice(ERROR)
    error = {"slowest": SLOWEST, "equal": 0.0, "fastest": FASTEST}.get(where)
    if error is None:
        error = s.rng.uniform(*ERROR[where])
    drive = [name for name in isa.DRIVE_PINS]
    tx = s.choice(drive)
    rx = s.choice([name for name in isa.READ_PINS[:13] if name != tx])
    jitter = s.choice((0, 0, s.rng.uniform(0.001, 1 / 64), s.rng.uniform(1 / 64 + 0.001, 1 / 32)))
    return dict(baud=baud, real=real, error=error, tx=tx, rx=rx, jitter=jitter,
                data_bits=s.choice((7, 8)), parity=s.choice(lib.PARITIES), stop_bits=s.choice((1, 2)),
                peer_stop=s.choice((1, 1.5, 2)), thread=s.choice(range(4)), unit=s.choice((0, 1)),
                cluster=s.choice(range(clusters)), group=s.choice(range(4)), chip_ppm=s.choice((-100, 0, 100)),
                neighbours=s.chance(0.4), host_reads=s.chance(0.4))


class Port:
    """One UART on the chip with its peer, and everything that went over the two wires."""

    def __init__(self, chip, s, cfg):
        self.chip, self.s, self.cfg = chip, s, cfg
        self.mask = (1 << cfg["data_bits"]) - 1
        form = dict(data_bits=cfg["data_bits"], parity=cfg["parity"])
        # The peer has its own rate and its own stop bits. The checker measures the chip against what the user asked for.
        self.peer_cfg = device.UartConfig(baud=cfg["real"] * (1 + cfg["error"]), stop_bits=cfg["peer_stop"], **form)
        self.asked = device.UartConfig(baud=cfg["baud"], stop_bits=cfg["stop_bits"], **form)
        self.bit = self.peer_cfg.bit_ns
        self.frame_ns = self.asked.frame_bits * 1e9 / cfg["real"]
        wire_rx = chip.wire(cfg["rx"], 0)
        clock = Timebase(jitter_ns=cfg["jitter"] * self.bit, seed=s.rng.randrange(1 << 30))
        self.peer = (WrongPeer if sessions.PLANT == "peer" else device.UartTransmitter)(wire_rx, self.peer_cfg, clock)
        self.peer.idle()
        self.checker = device.UartChecker(chip.wire(cfg["tx"]), chip.report, self.asked)
        self.listener = device.UartReceiver(chip.wire(cfg["tx"]), device.UartConfig(
            baud=self.peer_cfg.baud, stop_bits=cfg["stop_bits"], **form))
        self.tasks = [chip.spawn(self.checker.run()), chip.spawn(self.listen())]
        self.stops = []                 # (stop asked, stop done, start asked, start done) in ns, for each stop
        # What the chip may hold now: (frames that the host has, frames that the chip kept, the next frame gets the
        # mark, lost in the ring, lost in the line unit, stops that the thread has behind it, a frame that the thread
        # will never take waits in the line unit)
        self.states = {(0, 0, False, 0, False, 0, False)}
        self.sent = []                  # bytes given to send()
        self.sends = []                 # when each send() began, in ns
        self.rx_begin = None            # when the last frame of the peer began, in ns
        self.expected = []              # what the peer sent: [Received without lost, start ns, end ns, gap, kind]
        self.got = []                   # what receive() gave
        self.reads = []                 # (start ns, end ns, frames taken before, after) of every receive()

    async def listen(self):
        while True:
            try:
                await self.listener.receive_frame(timeout_ns=1e9)
            except TimeoutError:
                pass

    async def load(self, again=False):
        cfg = self.cfg
        board = Board(n_cluster=self.chip.clusters)
        folder, lib.HERE = lib.HERE, planted(sessions.PLANT) if sessions.PLANT in PLANTS else lib.HERE
        try:
            lib.add(board, cluster=cfg["cluster"], threads=(cfg["thread"],), unit=cfg["unit"], group=cfg["group"],
                    pins=(cfg["tx"], cfg["rx"]), baud=cfg["baud"], data_bits=cfg["data_bits"], parity=cfg["parity"],
                    stop_bits=cfg["stop_bits"])
        finally:
            lib.HERE = folder
        if cfg["neighbours"]:
            others = [t for t in range(4) if t != cfg["thread"]]
            sessions.busy_neighbours(board, assemble, others, cfg["cluster"], group=(cfg["group"] + 1) % 4)
        # The board does not start a thread again by itself when only its line unit changes
        await self.chip.load(board, restart=[(cfg["cluster"], cfg["thread"])] if again else ())
        await self.open()

    def close(self):
        """Before the chip gets other settings: nobody measures the wires with the old ones."""
        for task in self.tasks:
            task.cancel()

    async def open(self):
        cfg = self.cfg
        self.port = await self.chip.host(lambda link: lib.Uart(
            link, thread=cfg["thread"], unit=cfg["unit"], cluster=cfg["cluster"], data_bits=cfg["data_bits"],
            parity=cfg["parity"], stop_bits=cfg["stop_bits"], patience=20))

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.port, method)(*args))

    async def stop(self, frames, aim=None):
        """The host stops the thread for so many frame times. (when it asked, when the thread ran again).

        A stop at any moment almost never falls into the few instructions in which the thread has a frame in its hands.
        aim puts it there: "receive" is when a frame of the peer ends, "send" when the chip begins one of its own,
        which is when the thread gives the next one to the line unit."""
        chip, cfg, s = self.chip, self.cfg, self.s
        base = None
        if aim == "receive" and self.rx_begin is not None:
            base = self.rx_begin + (self.asked.frame_bits - cfg["stop_bits"] + 0.5) * self.bit
            step = self.peer_cfg.frame_bits * self.bit
        elif aim == "send" and self.checker.frames:
            base, step = self.checker.frames[-1].start_ns, self.frame_ns
        if base is None:
            asked = get_sim_time("ns")
            await chip.stop(cfg["thread"], cfg["cluster"])
        else:
            reg = isa.sys_address("RUN")
            value = await chip.read(cfg["cluster"], reg)
            now = get_sim_time("ns")
            # If frames follow each other without a pause, one begins every `step`. The loop of the thread is 2 us.
            at = base + s.rng.uniform(-300, 2_000) - WRITE_NS
            at += step * max(0, math.ceil((now - at) / step))
            await delay(at - now)
            asked = get_sim_time("ns")
            await chip.write(cfg["cluster"], reg, value & ~(1 << cfg["thread"]))
        stopped = get_sim_time("ns")
        await delay(frames * self.frame_ns)
        start = get_sim_time("ns")
        await chip.start(cfg["thread"], cfg["cluster"])
        self.stops.append((asked, stopped, start, get_sim_time("ns")))
        self.s.note(f"the thread was stopped from {asked:.0f} to {get_sim_time('ns'):.0f} ns")
        return asked, get_sim_time("ns")

    async def send(self, data):
        self.sent += [b & self.mask for b in data]
        self.sends.append(get_sim_time("ns"))
        await self.host("send", data)

    async def chase(self, data, last):
        """Sends `data`, and then the byte `last` at the moment when the wire comes to rest.

        A frame that begins a fraction of a bit after the stop bit of the one before needs this aim: the ring is
        empty when the stop bit ends, and the next byte comes a moment later. Left to chance it happens at the low
        rates only, where a bit is long against a call of the host. The line must be at rest when this begins."""
        tx, s = self.chip.wire(self.cfg["tx"]), self.s

        async def falls():
            return await tx.wait_level(0, 50 * self.frame_ns + 1e6) and get_sim_time("ns")

        # How long one byte takes from send() to its start bit
        watch, asked = self.chip.spawn(falls()), get_sim_time("ns")
        await self.send(data[:1])
        fell = await watch
        if not fell:
            return
        took = fell - asked
        await self.host("flush")
        watch = self.chip.spawn(falls())
        await self.send(data[1:])
        fell = await watch
        if not fell:
            return
        # The loop of the thread is 2 us, so at the high rates only some of the tries land in the bit after the stop bit
        at = fell + (len(data) - 1) * self.frame_ns - took + s.rng.uniform(0.05, 1) * 1e9 / self.cfg["real"]
        if 1e9 / self.cfg["real"] < 2_000:
            at += s.rng.uniform(-1_000, 1_000)
        s.note(f"a send aimed at the end of a frame: a byte takes {took:.0f} ns to the wire, and there are "
               f"{at - get_sim_time('ns'):.0f} ns left")
        await delay(max(at - get_sim_time("ns"), 0))
        await self.send([last])

    async def receive(self, count=None):
        start, before = get_sim_time("ns"), len(self.got)
        self.got += await self.host("receive", count)
        self.reads.append((start, get_sim_time("ns"), before, len(self.got)))

    # -- the peer ---------------------------------------------------------------------------------------------------
    async def play(self, events):
        """Sends what draw_events made, and writes down what a right receiver must give for each."""
        s, peer, bit = self.s, self.peer, self.bit
        even_ones = self.cfg["parity"] == "odd"     # a break has no ones: with odd parity that is a parity error too
        last_end = None
        for event in events:
            await peer.time.wait(event["gap"] * bit)
            start = get_sim_time("ns")
            gap = None if last_end is None else (start - last_end) / bit
            if event["kind"] == "break":
                await peer.send_break(bits=event["bits"], recovery_bits=event["rest"])
                end = start + event["bits"] * bit
                self.expected.append([lib.Received(0, True, even_ones, False), start, end, gap, "break"])
                last_end = get_sim_time("ns")
                continue
            self.rx_begin = start + (event["glitch"] + 1) * bit if event["glitch"] else start
            inject = device.UartErrorInjection(
                parity_error=event["kind"] == "parity", framing_error=event["kind"] == "framing",
                stop_bits=event["stop"], glitch_ns=event["glitch"] * bit)
            await peer.send_bytes([event["data"]], inject_at={0: inject})
            if event["glitch"]:
                start += (event["glitch"] + 1) * bit
            data = event["data"] & self.mask
            self.expected.append([lib.Received(data, event["kind"] == "framing", event["kind"] == "parity", False),
                                  start, get_sim_time("ns"), gap, event["kind"]])
            last_end = get_sim_time("ns")

    # -- the scoreboard -----------------------------------------------------------------------------------------------
    def tail(self, time_ns, early):
        """Frames that the host had taken at a moment: the least (early) or the most that the chip can have seen."""
        taken = 0
        for start, end, before, after in self.reads:
            if (end <= time_ns) if early else (start <= time_ns):
                taken = after
        return taken

    def check_received(self, first, ring, unit):
        """Everything that the peer sent since `first` came once, in order, with its own errors and no others.

        A frame may only be missing for one of three reasons, and the host is told of each. The ring of the chip was
        full: lost() counts it and the next frame has the mark. The thread stood still and the line unit, which holds
        one frame, got another: lost() says so. Or the host stopped the thread in the few instructions between the flag
        of the frame and its place in the ring: one frame for each stop, as the README says. If that was between the
        flag and the read, the frame stays in the line unit until the next one comes, and then lost() tells it as a loss
        of the line unit. After a stop and a start the first frame has the mark in any case. ring and unit are what
        lost() says now.

        While the host reads, the ring can be full or not, a stop can come before or after a frame, and bytes repeat.
        So this follows every way in which the chip may have taken the frames, and one of them must end with what the
        host got and with what lost() says."""
        s, events = self.s, self.expected[first:]
        slack = 5_000 + 2 * self.bit                        # the thread stores a frame some instructions after its end
        ways = {state: () for state in self.states}
        for index, (want, start, end, gap, kind) in enumerate(events):
            # The thread takes the frame when the line unit has seen its stop bit, or when it runs again
            early = start + (self.asked.frame_bits - self.cfg["stop_bits"] - 1) * self.bit
            late = early + 2 * self.bit + slack
            must = sum(done < early for _, done, _, _ in self.stops)        # stops that are behind the thread for sure
            can, still = 0, False
            for number, (asked, _, _, runs) in enumerate(self.stops):
                if asked <= late:
                    can = number + 1
                    if runs + slack >= early:               # the frame came, or waited, while the thread stood still
                        still, late = True, max(late, runs + slack)
            after = {}
            for (at, kept, mark, lost, in_unit, behind, stuck), way in ways.items():
                low, high = kept - self.tail(end + slack, False), kept - self.tail(start, True)
                fill = (min(max(low, 0), RX_SIZE), min(max(high, 0), RX_SIZE))
                in_unit = in_unit or stuck                  # this frame pushes out the one that nobody took
                for now in range(max(behind, must), can + 1):
                    marked = mark or now > behind           # a start puts the mark on the next frame that is kept
                    if low < RX_SIZE and at < len(self.got) and self.got[at] == want._replace(lost=marked):
                        after.setdefault((at + 1, kept + 1, False, lost, in_unit, now, False), way + (("kept", *fill),))
                    if high >= RX_SIZE:
                        after.setdefault((at, kept, True, lost + 1, in_unit, now, False), way + (("ring full", *fill),))
                    if still:
                        after.setdefault((at, kept, marked, lost, True, now, False), way + (("line unit", *fill),))
                    if now < can:                           # this stop caught the frame on its way into the ring
                        for waits in (False, True):
                            after.setdefault((at, kept, True, lost, in_unit, now + 1, waits),
                                             way + (("received at the stop", *fill),))
            if not after:
                at, kept, mark, lost, in_unit, behind, stuck = min(ways)
                low, high = kept - self.tail(end + slack, False), kept - self.tail(start, True)
                raise AssertionError(
                    f"frame {first + index} of the peer, {want}, sent at {start:.0f} ns: the host got "
                    f"{self.got[at] if at < len(self.got) else 'nothing'}" + (", expected with the mark 'lost'" if mark else "")
                    + f". The ring held {low} to {high} frames, {len(self.got) - at} more frames came to the host, and "
                    f"the thread had {must} to {can} stops behind it")
            ways = after
        good = [(key, way) for key, way in ways.items() if key[0] == len(self.got)]
        assert good, (f"the host got {len(self.got) - max(key[0] for key in ways)} frames that nobody sent: "
                      f"{self.got[max(key[0] for key in ways):][:4]}")
        told = [(key, way) for key, way in good if key[3:5] == (ring, unit)]
        assert told, (f"lost() says {(ring, unit)}, and the wires say {sorted(set(key[3:5] for key, _ in good))}: "
                      "frames lost in the ring, and in the line unit")
        self.states = {key for key, _ in told}
        for index, ((want, start, end, gap, kind), (fate, low, high)) in enumerate(zip(events, told[0][1])):
            following = events[index + 1] if index + 1 < len(events) else None
            if following is None or following[3] > 3:
                after = "rest"
            else:
                after = {"break": "break", "parity": "error", "framing": "error"}.get(following[4], "at once")
            place = "first" if index == 0 or gap is None or gap > 3 else "later"
            if fate == "kept":
                s.cover(RECEIVED, data=want.data, error=kind if kind != "good" else "none", place=place, next=after,
                        gap=1e6 if gap is None else 0 if gap < 0.001 else gap, sending=self.sending_at(start))
            else:
                s.cover(GONE, where=fate)
            if fate in ("kept", "ring full"):
                s.cover(RING, fill=high, **{"host reads now": low != high, "kept": fate == "kept"})

    def sending_at(self, time_ns):
        """The bit of its own frame that the chip was sending at this moment, or "rest"."""
        bit = 1e9 / self.cfg["real"]
        for frame in self.checker.frames:
            place = (time_ns - frame.start_ns) / bit
            if 0 <= place < self.asked.frame_bits:
                return int(place)
        return "rest"

    def check_sent(self):
        """The wire carried what send() was given, in order and no byte twice, also for a receiver with the clock of
        the peer. A byte may only be missing where the host stopped the thread: one for each stop, and it is the one
        that the thread was taking from its ring at that moment."""
        s, frames = self.s, self.checker.frames
        for name, seen in (("checker", frames), ("receiver", self.listener.frames)):
            assert all(f.framing_ok and f.parity_ok and not f.is_break for f in seen), f"the {name} saw a bad frame"
        assert [f.data for f in self.listener.frames] == [f.data for f in frames], \
            "a receiver with the clock of the peer did not read what the wire carried"
        # (bytes missing, stops used) -> the stops at which a byte was lost
        ways = {(0, 0): ()}
        for index, byte in enumerate(self.sent):
            after = {}
            for (missing, used), way in ways.items():
                at = index - missing
                if at < len(frames) and frames[at].data == byte:
                    after.setdefault((missing, used), way)
                # The thread takes a byte from the ring when the one before has begun on the wire
                before = frames[at - 1].start_ns - self.bit if at else 0
                then = frames[at].start_ns if at < len(frames) else 1e18
                for number in range(used, len(self.stops)):
                    if self.stops[number][0] <= then and self.stops[number][1] >= before:
                        after.setdefault((missing + 1, number + 1), way + (number,))
            assert after, (f"byte {index} that the host sent, 0x{byte:02X}, is not on the wire, which carried "
                           f"{len(frames)} of {len(self.sent)} bytes; the host stopped the thread {len(self.stops)} times")
            ways = after
        whole = [way for (missing, _), way in ways.items() if len(self.sent) - missing == len(frames)]
        assert whole, f"the wire carried {len(frames)} frames and the host sent {len(self.sent)}: some came twice"
        for number in min(whole, key=len):
            if number >= self.stops_judged:
                s.cover(GONE, where="sent at the stop")
        self.stops_judged = len(self.stops)
        bit = 1e9 / self.cfg["real"]
        for a, b in zip(frames[self.wire_checked:], frames[self.wire_checked + 1:]):
            gap = (b.start_ns - a.start_ns) / bit - self.asked.frame_bits
            s.cover(WIRE, gap=0 if gap < 0.05 else max(gap, 0.06), rate=self.cfg["baud"])
        self.wire_checked = max(len(frames) - 1, 0)

    wire_checked = stops_judged = 0     # frames on the wire, and stops of the thread, that the scoreboard has judged


def draw_events(s, cfg, budget):
    """What the peer sends in one part of a session: frames with their gaps and errors, glitches and breaks."""
    frame = 2 + cfg["data_bits"] + (cfg["parity"] != "none")
    count = min(s.choice((0, 1, 2, s.between(3, 40), s.between(3, 40), s.between(100, 300))), budget)
    quiet = s.chance(0.5)                   # a burst without errors, to see the plain case often
    events = []
    while len(events) < count:
        kind = "good" if quiet else s.rng.choices(("good", "parity", "framing", "break"), (12, 1, 1, 0.6))[0]
        if kind == "parity" and cfg["parity"] == "none":
            kind = "good"
        gap = s.rng.choices((0, s.rng.uniform(0.01, 0.99), s.rng.uniform(1, 10), s.rng.uniform(10, 30)), (6, 2, 2, 1))[0]
        if kind == "break":
            events.append(dict(kind=kind, gap=gap, bits=frame * s.choice((1.02, s.rng.uniform(1.02, 1.25),
                                                                          s.rng.uniform(1.25, 2), s.rng.uniform(2, 5))),
                               rest=s.choice((s.rng.uniform(0.3, 0.99), s.rng.uniform(1, 10), s.rng.uniform(10, 20)))))
            continue
        data = s.choice((0x00, 0xFF, 0x55, 0xAA, 1 << s.rng.randrange(8), 0xFF ^ 1 << s.rng.randrange(8),
                         *[s.rng.randrange(256) for _ in range(6)]))
        # V.14 lets a sender shorten the stop element by one eighth
        stop = s.rng.uniform(0.875, 1) if not quiet and kind != "framing" and s.chance(0.1) else None
        glitch = 0.0
        if not quiet and s.chance(0.08):
            # a receiver looks at the middle of the start bit, and the chip sees an edge up to three clocks late
            limit = 0.5 * (1 + SLOWEST) - 4 * cfg["real"] / HZ - 2 * cfg["jitter"]
            if limit > 0.02:
                glitch = s.rng.uniform(0.01, min(limit, 0.25)) if s.chance(0.5) or limit < 0.26 else s.rng.uniform(0.25, limit)
        events.append(dict(kind=kind, gap=gap, data=data, stop=stop, glitch=glitch))
    return events


async def part(s, port, budget):
    """One transfer in both directions, with the calls of the host in an order that the seed chooses."""
    chip, cfg = port.chip, port.cfg
    first = len(port.expected)
    events = draw_events(s, cfg, budget)
    arriving = len(events)
    to_peer = [s.choice((0x00, 0xFF, 0x55, 0xAA, s.rng.randrange(256), s.rng.randrange(256)))
               for _ in range(min(s.choice((0, 1, 2, s.between(3, 64), s.between(65, 150))), budget))]
    late = arriving > RX_SIZE               # the host lets the ring fill, and frames are lost
    s.note(f"part: the peer sends {arriving} frames, the host {len(to_peer)}, " + ("and reads late" if late else "and reads in time"))
    for event in events:
        if event["kind"] == "break":
            frame_bits = port.peer_cfg.frame_bits - port.peer_cfg.stop_bits + 1
            s.cover(BREAK, length=event["bits"] / frame_bits, then=event["rest"])
        elif event["glitch"]:
            s.cover(GLITCH, width=event["glitch"], where="at rest" if event["gap"] > 1 else "after a frame", rate=cfg["baud"])
    sender = chip.spawn(port.play(events))
    sleep_until = get_sim_time("ns") + (s.rng.uniform(0.5, 1.2) * arriving * port.frame_ns if late else 0)
    flushes, stopped = [], []
    stops = s.choice((0, 0, 0, 0, 1, 2))
    aimed = False
    while to_peer or not sender.done():
        choices = ["pause", "waiting", "lost"]
        if to_peer:
            choices += ["send"] * 3
        if get_sim_time("ns") >= sleep_until:
            choices += ["receive"] * 2
        if port.sent and not to_peer:
            choices += ["flush"]
        # Enough frames for the call of the host that comes at their end: it takes some 20 us
        chased = 2 + min(50, math.ceil(60_000 / port.frame_ns))
        if len(to_peer) > chased and not aimed and s.chance(0.2):
            choices, aimed = ["chase"], True        # once in a part: at the low rates it costs many frame times
        if s.chance(0.03):
            choices = ["open"]
        elif stops and s.chance(0.15):
            choices, stops = ["run"], stops - 1
        what = s.choice(choices)
        if what == "send":
            count = min(len(to_peer), s.choice((1, 2, s.between(3, 64), s.between(65, 150))))
            pause = s.choice(("none", "short", "long"))
            for byte in to_peer[:count]:
                s.cover(SENT, burst=count, pause=pause, data=byte & port.mask)
            await port.send(to_peer[:count])
            del to_peer[:count]
            if pause != "none":
                await delay(port.frame_ns * (s.rng.uniform(0.05, 2) if pause == "short" else s.rng.uniform(2, 12)))
        elif what == "chase":
            asked = get_sim_time("ns")
            await port.host("flush")
            flushes.append((asked, get_sim_time("ns")))
            count = chased
            for index, byte in enumerate(to_peer[:count + 1]):
                s.cover(SENT, burst=count - 1 if 0 < index < count else 1, pause="long" if index == count else "short",
                        data=byte & port.mask)
            await port.chase(to_peer[:count], to_peer[count])
            del to_peer[:count + 1]
            await delay(port.frame_ns * s.rng.uniform(2, 3))
        elif what == "receive":
            await port.receive()
        elif what == "flush":
            asked = get_sim_time("ns")
            await port.host("flush")
            flushes.append((asked, get_sim_time("ns")))
        elif what == "open":
            await port.open()               # the program of the host starts again and finds the chip as it is
        elif what == "run":
            frames = s.choice((s.rng.uniform(0.05, 1), s.rng.uniform(1, 4)))
            stopped.append((*await port.stop(frames, s.choice((None, None, "receive", "send"))), frames))
        elif what == "pause":
            await delay(port.frame_ns * s.rng.uniform(0.1, 6))
        else:
            await port.host(what)
    await sender
    asked = get_sim_time("ns")
    await port.host("flush")
    flushes.append((asked, get_sim_time("ns")))
    await delay(2.5 * port.frame_ns + 3 * port.bit)
    await port.receive()
    port.check_received(first, *await port.host("lost"))
    if stops:
        # At rest a stop loses nothing: what the chip holds for the host is still there, and nothing is sent again
        frames = s.rng.uniform(0.05, 4)
        stopped.append((*await port.stop(frames), frames))
        await delay(2 * port.frame_ns)
    await port.receive()
    port.check_received(len(port.expected), *await port.host("lost"))        # the stop has invented nothing
    port.check_sent()
    bit = 1e9 / cfg["real"]
    frames = port.checker.frames
    for asked, answered in flushes:
        # flush() returns when the last stop bit has left, measured with the rate of the chip less its 100 ppm: the
        # wire is at rest from then until the host sends again
        again = min((t for t in port.sends if t >= answered), default=1e18)
        late = [f for f in frames if answered <= f.start_ns < again]
        assert not late, f"flush() returned at {answered:.0f} ns, and a frame began at {late[0].start_ns:.0f} ns"
        before = [f for f in frames if f.start_ns < answered]
        if not before:
            continue
        ends = before[-1].start_ns + port.asked.frame_bits * bit
        assert answered >= ends - 0.002 * port.asked.frame_bits * bit - 20, \
            f"flush() returned at {answered:.0f} ns, and the last stop bit ends at {ends:.0f} ns"
        stop_starts = ends - cfg["stop_bits"] * bit
        s.cover(FLUSH, asked="after" if asked >= ends else "in the stop bit" if asked >= stop_starts else "while sending")
    for start, end, frames in stopped:
        s.cover(STOPPED, frames=frames, receiving=any(e[1] <= end and start <= e[2] for e in port.expected[first:]),
                sending=any(f.start_ns <= end and start <= f.start_ns + port.frame_ns for f in port.checker.frames))
    chip.report.clean()


async def session(dut, s):
    clusters = 2 if sessions.MODEL else int(os.environ.get("CLUSTERS", "1"))
    cfg = draw_setup(s, clusters)
    s.note("setup: " + ", ".join(f"{k}={v:.5g}" if isinstance(v, float) else f"{k}={v}" for k, v in cfg.items()))
    async with Chip(dut, {cfg["tx"]: 0, cfg["rx"]: 1}, ppm=cfg["chip_ppm"], clusters=clusters) as chip:
        chip.pull(cfg["tx"])                # the line is high before the chip drives it
        chip.pull(cfg["rx"])
        chip.spawn(s.watch(chip))
        port = None
        for life in range(s.choice((1, 1, 1, 2, 3))):
            if port:
                # Other settings, or the same program again, while the chip is alive
                what = s.choice(("same", "rate", "format", "both"))
                if what in ("rate", "both"):
                    cfg = {**cfg, **dict(zip(("baud", "real"), draw_rate(s)))}
                if what in ("format", "both"):
                    cfg = {**cfg, "data_bits": s.choice((7, 8)), "parity": s.choice(lib.PARITIES),
                           "stop_bits": s.choice((1, 2)), "peer_stop": s.choice((1, 1.5, 2))}
                arriving = s.chance(0.4)
                s.note(f"new settings ({what}), " + ("while frames arrive: " if arriving else "at rest: ") +
                       ", ".join(f"{k}={cfg[k]}" for k in ("baud", "real", "data_bits", "parity", "stop_bits", "peer_stop")))
                s.cover(CHANGE, what=what, line="a frame arriving" if arriving else "at rest")
                old, quiet = port, port.frame_ns
                old.close()
                noise = arriving and chip.spawn(
                    old.peer.send_bytes([s.rng.randrange(256) for _ in range(s.between(1, 6))]))
            port = Port(chip, s, cfg)
            await port.load(again=life > 0)
            if life and not arriving:
                # A frame that the old thread left in the line unit may still be there
                port.states = {(0, 0, False, *await port.host("lost"), 0, stuck)
                               for stuck in {False} | {state[6] for state in old.states}}
            elif life:
                # What came during the load is lost or wrong, and nobody promises more. After a rest of the line the
                # port must be as good as new: what it holds now is thrown away, and the next frame is right.
                await noise
                await delay(2.5 * max(quiet, port.frame_ns))
                await port.peer.send_bytes([0x5A])
                await delay(2.5 * port.frame_ns)
                got = await port.host("receive")
                assert got and got[-1]._replace(lost=False) == lib.Received(0x5A, False, False, False), \
                    f"the first frame after new settings and a rest of the line: the host got {got[-3:]}"
                port.states = {(0, 0, False, *await port.host("lost"), 0, False)}
            elif cfg["host_reads"]:
                chip.spawn(sessions.host_reads(chip, s, cfg["cluster"]))
            await delay(20_000 + s.rng.uniform(0, 3 * port.frame_ns))
            # The slower the wire, the fewer frames: a session is a few seconds of computer time
            budget = max(4, min(300, int(12e6 / (11 * 1e9 / cfg["real"]))))
            for _ in range(s.choice((1, 1, 2, 3))):
                await part(s, port, budget)
                await delay(s.rng.uniform(0, 4 * port.frame_ns))
            s.cover(SETUP, rate=cfg["baud"], peer=cfg["error"], turn=int(s.phase), part=s.phase % 1, bits=cfg["data_bits"],
                    parity=cfg["parity"], stop=cfg["stop_bits"], jitter=cfg["jitter"], thread=cfg["thread"],
                    unit=cfg["unit"], cluster=cfg["cluster"], group=cfg["group"], neighbours=cfg["neighbours"],
                    **{"chip ppm": cfg["chip_ppm"], "peer stop": cfg["peer_stop"], "host reads": cfg["host_reads"]})


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "uart", session, limit_ms=300)
