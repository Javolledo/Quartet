"""CAN: the controller of can.py against the independent nodes of verif/devices/can."""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time
from common import Timebase, delay
from bench import Chip
from devices.can import device
from devices.can.device import Frame
from quartet import isa
from quartet.asm import assemble, assemble_file
from quartet.board import Board

import can

RTL = os.environ.get("CHIP", "model") != "model"
BUS = "uio0"
ERR, ERR2 = isa.sys_address("ERR"), isa.sys_address("ERR2")
MODEL_ONLY = dict(skip=RTL)


def same(mine, other):
    """A frame of can.py and one of the device."""
    return (mine.identifier, mine.data, mine.extended, mine.remote, mine.dlc) == \
           (other.identifier, other.data, other.extended, other.remote, other.dlc)


class Rig:
    """A chip with the controller, some nodes on the same wire and a checker that only listens."""

    def __init__(self, dut, rate=1_000_000, nodes=1, chip_ppm=0, node_ppm=(0, 0, 0), jitter=0.0, hz=60_000_000, wrong_hz=None,
                 thread=0, pins=(BUS,)):
        """With two pins the first one is the bus, as after a transceiver, and the second one goes to the transceiver."""
        self.chip = Chip(dut, {pin: i for i, pin in enumerate(pins)}, hz=hz, ppm=chip_ppm)
        self.rate, self.thread, self.jitter, self.pins = rate, thread, jitter, pins
        self.board = Board()
        self.port = can.add(self.board, threads=(thread,), rate=rate, hz=wrong_hz or hz, pins=pins)
        self.board.interrupts(events=3 << 2 * thread)
        self.timing = device.Timing(rate=rate)
        self.node_ppm, self.count = node_ppm, nodes

    @property
    def bit(self):
        return 1e9 / self.rate

    async def __aenter__(self):
        for pin in self.pins:               # a transceiver has a pull-up too: before the load no output is driven
            self.chip.pull(pin, rise_ns=20)
        await self.chip.__aenter__()
        self.nodes = [device.Node(self.chip.wire(self.pins[0], i), Timebase(self.node_ppm[i], self.jitter, seed=i + 1), self.timing)
                      for i in range(self.count)]
        self.checker = device.Checker(self.chip.wire(self.pins[0]), Timebase(), self.chip.report, self.timing, self.jitter)
        self.chip.spawn(self.checker.run())
        if len(self.pins) > 1:
            self.chip.spawn(self.transceiver())
        await self.chip.load(self.board, {self.thread: assemble_file(can.HERE / "can.s")})
        await delay(40 * self.bit)       # until it takes part
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    async def transceiver(self):
        transmit, bus = self.chip.wire(self.pins[1]), self.chip.wire(self.pins[0], 3)
        while True:
            bus.release() if transmit.read() else bus.drive(0)
            await transmit.change()

    async def host(self, name, *args, **settings):
        """One call of the class that the user has."""
        return await self.chip.host(lambda link: getattr(can.Can(link, self.port), name)(*args, **settings))

    async def give(self, frame):
        await self.host("start", frame.identifier, frame.data, frame.extended, frame.remote, frame.dlc)

    async def sent(self, bits=400):
        for _ in range(bits // 10):
            await delay(10 * self.bit)
            if not await self.host("waiting"):
                return
        raise AssertionError(f"not sent: {await self.host('status')}\n{self.chip.describe()}")

    async def taken(self):
        frames = []
        while (frame := await self.host("receive")) is not None:
            frames.append(frame)
            assert len(frames) < can.SLOTS, "the ring has no end"
        return frames

    async def expect(self, *frames):
        """The chip has received exactly these frames."""
        got = await self.taken()
        assert len(got) == len(frames) and all(map(same, got, frames)), f"{got}\nexpected {frames}\n{await self.host('status')}"

    async def healthy(self):
        """No error flag of the chip, and none of the errors that would mean that the program was late."""
        errors = await self.chip.read(0, ERR), await self.chip.read(0, ERR2)
        assert errors == (0, 0), errors


SAMPLES = (Frame(0x123, b"hello"), Frame(0x000, bytes(8)), Frame(0x7FF), Frame(0x555, b"\xff" * 8), Frame(0x7F0, b"\x0f"),
           Frame(0x1ABCDE0, b"\x78\x79\x7a", extended=True), Frame(0, bytes(7), extended=True), Frame(0x1FFFFFFF, b"\xff" * 6, extended=True),
           Frame(0x2A5, remote=True, dlc=4), Frame(0x1555AAAA, extended=True, remote=True, dlc=8))


FEW = (SAMPLES[0], SAMPLES[5])          # one of each kind, for the slow simulation


async def talk(dut, frames, **settings):
    """Both directions, one frame after the other."""
    async with Rig(dut, **settings) as rig:
        node = rig.nodes[0]
        for frame in frames:
            listen = rig.chip.spawn(node.attempt())
            await rig.give(frame)
            await rig.sent()
            assert await listen == "received"
        assert node.received == list(frames), node.received
        for frame in frames:
            assert await node.attempt(frame) == "sent", node.errors
        await delay(4 * rig.bit)
        await rig.expect(*frames)
        rig.chip.report.clean()
        assert rig.checker.frames == 2 * list(frames)
        status = await rig.host("status")
        assert status[:4] == ("active", 0, 0, 0) and not status.dropped, status
        await rig.healthy()
        return rig


@cocotb.test()
async def both_directions(dut):
    await talk(dut, FEW if RTL else SAMPLES, rate=1_000_000)
    board = Board()
    can.add(board)
    words = len(board._threads[0, 0]["words"])
    print(f"RESOURCES can: 1 thread, 1 line unit, 16 LUTs, {words} program words, 256 data words, 1000000 bit/s", flush=True)


@cocotb.test()
async def half_rate(dut):
    """500 kbit/s, on another thread and with the two pins of a transceiver."""
    await talk(dut, FEW if RTL else SAMPLES, rate=500_000, thread=2, pins=("ui3", "uio5"))


BUSY = Frame(1, bytes(8))               # long enough to give the chip its next frame meanwhile


async def contend(rig, frame):
    """The chip gets its frame while another one is on the bus. So it starts in the same bit as whoever comes next."""
    busy = rig.chip.spawn(rig.nodes[0].attempt(BUSY))
    await delay(20 * rig.bit)
    await rig.give(frame)
    assert await busy == "sent"


@cocotb.test()
async def arbitration(dut):
    """The chip loses against a lower identifier, receives that frame, and sends its own right after it."""
    mine, extended = Frame(0x455, b"mine"), Frame(0x455 << 18 | 0x2AAAA, b"long", extended=True)
    pairs = [(mine, Frame(0x454, b"theirs")), (extended, Frame(extended.identifier - 2, b"last bit", extended=True)),
             (extended, Frame(0x455, b"short")), (Frame(0x455, remote=True, dlc=2), Frame(0x455, b"rt")),
             (Frame(extended.identifier, extended=True, remote=True, dlc=1), Frame(extended.identifier, b"x", extended=True))]
    if RTL:
        pairs = pairs[:2]
    async with Rig(dut) as rig:
        node = rig.nodes[0]
        for ours, theirs in pairs:
            await contend(rig, ours)
            assert await node.attempt(theirs) == "sent", node.errors
            begin = get_sim_time("ns")
            assert await node.attempt() == "received", node.errors
            end = get_sim_time("ns")
            assert node.received[-1] == ours
            await rig.sent()
            await rig.expect(BUSY, theirs)
            length = len(device.encode(ours)[0]) + 3
            assert end - begin < (length + 25) * rig.bit, "it did not start right after the intermission"
        # And the other way round
        for theirs, ours in pairs[:2]:
            await contend(rig, ours)
            assert await node.attempt(theirs) == "received" and node.received[-1] == ours
            assert await node.attempt(theirs) == "sent"
            await delay(4 * rig.bit)
            await rig.expect(BUSY, theirs)
        rig.chip.report.clean()
        assert (await rig.host("status"))[:4] == ("active", 0, 0, 0)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
async def busy_bus(dut):
    """Three nodes that always have something to send, and the chip in between, without idle bits."""
    rng = random.Random(4)
    async with Rig(dut, nodes=3, node_ppm=(6000, -6000, 100), chip_ppm=100, jitter=0.05) as rig:
        lists = [[Frame(rng.getrandbits(11) << 2 | i, rng.randbytes(rng.randrange(9)), extended=True) if rng.random() < .5 else
                  Frame(rng.getrandbits(9) << 2 | i, rng.randbytes(rng.randrange(9))) for _ in range(8)] for i in range(4)]

        async def run(node, frames):
            for frame in frames:
                assert await node.send(frame) == "sent", node.errors
            await node.receive()

        for node, frames in zip(rig.nodes, lists):
            rig.chip.spawn(run(node, frames))
        got = []
        for frame in lists[3]:
            await rig.give(frame)
            while await rig.host("waiting"):
                await delay(20 * rig.bit)
                got += await rig.taken()
        for _ in range(200):
            await delay(20 * rig.bit)
            got += await rig.taken()
            if len(got) == 24:
                break
        # In the arbitration two neighbouring edges can come from nodes with different clocks. RATE does not know that.
        assert {v.rule for v in rig.chip.report.violations} <= {"RATE"}, rig.chip.report.violations
        rig.chip.report.violations.clear()
        theirs = [f for f in rig.checker.frames if f not in lists[3]]
        assert len(theirs) == 24 and len(got) == 24 and all(map(same, got, theirs)), (len(got), len(theirs))
        assert sorted(map(str, rig.checker.frames)) == sorted(str(f) for frames in lists for f in frames)
        assert (await rig.host("status"))[:4] == ("active", 0, 0, 0)
        await rig.healthy()


FAULTS = "STUFF", "CRC", "CRCDEL", "ACKDEL", "EOF"        # of the device. The rule that each one breaks has the same name


def only(rig, *rules):
    """The checker saw these broken rules and no other, so what the chip answered was right. Forgets them."""
    found = {v.rule for v in rig.chip.report.violations}
    assert found == set(rules), (found, rules, rig.chip.report.violations[:4])
    rig.chip.report.violations.clear()


async def alive(rig):
    """The next transfer works, in both directions."""
    node = rig.nodes[0]
    listen = rig.chip.spawn(node.receive())
    await delay(40 * rig.bit)
    await rig.give(SAMPLES[0])
    await rig.sent(1200)
    assert node.received[-1] == SAMPLES[0]
    listen.cancel()
    await delay(20 * rig.bit)
    await rig.taken()
    assert await node.send(SAMPLES[5]) == "sent", node.errors
    await delay(4 * rig.bit)
    await rig.expect(SAMPLES[5])


@cocotb.test(**MODEL_ONLY)
async def damaged_frames(dut):
    """Everything that the device can damage. The chip answers with an error flag in the right bit and tells the host."""
    for rate in (1_000_000, 500_000):
        async with Rig(dut, rate=rate) as rig:
            node = rig.nodes[0]
            for fault in FAULTS:
                before = await rig.host("status")
                for frame in (SAMPLES[1], SAMPLES[5]):
                    result = await node.attempt(frame, fault=fault)
                    assert result not in ("sent", "received"), result
                    await delay(30 * rig.bit)
                only(rig, fault)
                status = await rig.host("status")
                assert status.errors == before.errors + 2 and status.receive_errors > before.receive_errors, (fault, status)
                assert status.last_error == ("CRC" if fault == "CRC" else "receiving"), (fault, status)
                await rig.expect()
                await alive(rig)
                rig.chip.report.clean()
            await rig.healthy()


@cocotb.test(**MODEL_ONLY)
async def overload(dut):
    """A node that asks for one or two pauses after a frame."""
    async with Rig(dut) as rig:
        node = rig.nodes[0]
        for pauses in (1, 2):
            node.overloads = pauses
            assert await node.attempt(SAMPLES[0]) == "sent"
            await delay(4 * rig.bit)
            await rig.expect(SAMPLES[0])
            node.overloads = pauses
            listen = rig.chip.spawn(node.attempt())
            await rig.give(SAMPLES[5])
            assert await listen == "received"
            await rig.sent()
            await alive(rig)
        assert rig.checker.overloads == 6, rig.checker.overloads
        rig.chip.report.clean()
        assert (await rig.host("status"))[:4] == ("active", 0, 0, 0)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
async def nobody_listens(dut):
    """Without acknowledge the frame is repeated. The error counter stops at 128, where the chip becomes error passive."""
    async with Rig(dut) as rig:
        await rig.give(SAMPLES[0])
        for _ in range(60):
            await delay(50 * rig.bit)
        status = await rig.host("status")
        assert status[:3] == ("passive", 128, 0) and status.last_error == "acknowledge", status
        only(rig, "ACK")
        assert await rig.host("waiting")
        listen = rig.chip.spawn(rig.nodes[0].receive())
        await rig.sent()
        assert rig.nodes[0].received == [SAMPLES[0]], rig.nodes[0].received
        await delay(20 * rig.bit)
        assert (await rig.host("status"))[:3] == ("active", 127, 0)
        listen.cancel()
        rig.chip.report.violations.clear()                      # the attempt that was going on
        await alive(rig)
        rig.chip.report.clean()
        await rig.healthy()


async def spoil(rig, saboteur, bits=1):
    """Pulls the bus down in a recessive bit of the data of the next frame of the chip."""
    wire = rig.chip.wire(rig.pins[0])
    await wire.falling()
    await delay(22.3 * rig.bit)
    while not wire.read():
        await delay(rig.bit)
    saboteur.drive(0)
    await delay(bits * rig.bit)
    saboteur.release()


@cocotb.test(**MODEL_ONLY)
async def disturbed(dut):
    """Somebody pulls the bus down while the chip sends: one bit, and then for longer than any flag."""
    async with Rig(dut) as rig:
        saboteur = rig.chip.wire(rig.pins[0], 3)
        rig.chip.spawn(rig.nodes[0].receive())
        frame = Frame(0x355, bytes((0xA5, 0x5A)))
        for bits, errors in ((1, 8), (6, 8), (40, 16)):
            before = await rig.host("status")
            await rig.give(frame)
            await spoil(rig, saboteur, bits)
            await rig.sent()
            await delay(20 * rig.bit)                           # the counters follow a little later
            status = await rig.host("status")
            assert status.errors > before.errors and status.last_error in ("sending", "delimiter"), (bits, status)
            assert status.transmit_errors >= before.transmit_errors + errors - 1, (bits, status)
            assert rig.nodes[0].received[-1] == frame
            rig.chip.report.violations.clear()
        await delay(20 * rig.bit)
        await rig.healthy()


async def first_edge(wire):
    await wire.falling()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(phase=range(0, 60, 12))
async def bus_off(dut, phase):
    """Every frame is spoiled until the chip leaves the bus. It stays silent, and comes back when the host says so, in any
    clock of a bit. What the unit noted before must not disturb the first frame."""
    async with Rig(dut) as rig:
        saboteur, wire = rig.chip.wire(rig.pins[0], 3), rig.chip.wire(rig.pins[0])
        frame = Frame(0x355, bytes((0xA5, 0x5A)))
        await rig.give(frame)
        seen_passive = False
        for _ in range(40):
            await spoil(rig, saboteur)
            await delay(12 * rig.bit)
            status = await rig.host("status")
            seen_passive |= status.state == "passive"
            if status.state == "bus-off":
                break
        assert status.state == "bus-off" and seen_passive and status.errors == 32, status
        await rig.host("cancel")
        await rig.give(frame)
        moved = rig.chip.spawn(first_edge(wire))
        await delay(400 * rig.bit)
        assert not moved.done(), "the chip still moves the bus"
        rig.chip.spawn(rig.nodes[0].receive())
        await delay(phase * 1000 / 60)
        await rig.host("recover")
        start = get_sim_time("ns")
        await moved
        assert get_sim_time("ns") - start >= 128 * 11 * rig.bit
        await rig.sent()
        assert rig.nodes[0].received == [frame]
        rig.chip.report.violations.clear()
        assert (await rig.host("status"))[:3] == ("active", 0, 0)


@cocotb.test(**MODEL_ONLY)
async def unread_frames(dut):
    """With the ring full the frames are acknowledged but dropped, and the host can see how many."""
    async with Rig(dut) as rig:
        frames = [Frame(i, bytes([i])) for i in range(17)]
        for frame in frames:
            assert await rig.nodes[0].attempt(frame) == "sent"
        await delay(4 * rig.bit)
        assert (await rig.host("status")).dropped
        await rig.expect(*frames[:13])
        await alive(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
async def limits(dut):
    """Slowest and fastest rate, and the clock error of the others."""
    for rate, ppm in ((21_061, 0), (125_000, 6250), (500_000, 6250), (1_000_000, 6250)):
        frames = SAMPLES[:2] if rate < 100_000 else SAMPLES
        for sign in (1, -1) if ppm else (1,):
            await talk(dut, frames, rate=rate, chip_ppm=-100 * sign, node_ppm=(ppm * sign,), jitter=0.05 if ppm else 0)
    try:
        can.bit_time(60_000_000, 1_200_000)
    except can.CanError:
        pass
    else:
        raise AssertionError("a bit of 50 clocks is too short for the program")
    print("LIMITS can: 21061 to 1000000 bit/s, the others at +-6250 ppm with the chip at -+100 ppm", flush=True)


async def edges_of(dut, crowded):
    """What the chip does on its transmit pin in a conversation, with or without neighbours.

    The times are clocks of the chip from the first edge of the frame that it can see. The rest of the wire is of the other node, whose
    clock has another phase in each run."""
    async with Rig(dut, pins=("ui3", "uio5")) as rig:
        if crowded:
            hog = assemble("again: ld r0, [1]\n st r0, [2]\n ld r1, SYS.TIMEL\n ld r0, LUX.STAT\n jmp again")
            noisy = rig.board.copy()
            for thread in (1, 2, 3):
                noisy.thread(thread, hog, group=1)
            await rig.chip.load(noisy)

            async def reads():
                while True:
                    await rig.chip.read(0, 0, 64)
            rig.chip.spawn(reads())
        bus, transmit = (rig.chip.wire(pin) for pin in rig.pins)
        starts, edges, result = [], [], []

        async def watch(wire, clocks):
            while True:
                await wire.change()
                clocks.append((rig.chip.clock, wire.read()))
        node = rig.nodes[0]
        watchers = [rig.chip.spawn(watch(bus, starts)), rig.chip.spawn(watch(transmit, edges))]

        def group():
            result.append([(clock - starts[0][0], level) for clock, level in edges])
            starts.clear()
            edges.clear()
        for frame in SAMPLES[:6]:
            listen = rig.chip.spawn(node.attempt())
            await rig.give(frame)
            assert await listen == "received"
            await rig.sent()
            group()
            assert await node.attempt(frame) == "sent"
            await delay(20 * rig.bit)
            group()
        for watcher in watchers:
            watcher.cancel()
        rig.chip.report.clean()
        assert await rig.chip.read(0, ERR2) == 0 and not await rig.chip.read(0, ERR) & 15
        return result


@cocotb.test(**MODEL_ONLY)
async def neighbours(dut):
    """The other three threads use the bus of the chip in every instruction, in another group, and the host reads without pause."""
    alone, crowded = await edges_of(dut, False), await edges_of(dut, True)
    assert len(alone) == 12 and all(alone)
    for a, b in zip(alone, crowded):
        assert a == b, (a, b)


@cocotb.test()
async def wrong_clock(dut):
    """Negative control: the bit is one clock too long, because the program was told the wrong frequency."""
    async with Rig(dut, wrong_hz=61_000_000) as rig:
        listen = rig.chip.spawn(rig.nodes[0].attempt())
        await rig.give(SAMPLES[0])
        await listen
        assert "RATE" in {v.rule for v in rig.chip.report.violations}, rig.chip.report.violations
        print("detected", rig.chip.report.violations[0], flush=True)
