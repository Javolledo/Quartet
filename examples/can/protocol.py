"""CAN: the controller of can.py against the independent nodes of verif/devices/can."""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First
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
RATES = 1_000_000, 800_000, 500_000           # at 1 Mbit/s the program has 15 instructions for a bit, and then 18 and 30
# A thread has one clock in four. The bits of a frame that the chip sends can start in any of them, and then the program sees each bit
# up to three clocks later. That decides at the fastest rate.
TURNS = ("rate", "turn"), [(RATES[0], 0), (RATES[0], 1), (RATES[0], 2), (RATES[0], 3), (RATES[1], 0), (RATES[2], 0)]


def same(mine, other):
    """A frame of can.py and one of the device."""
    return (mine.identifier, mine.data, mine.extended, mine.remote, mine.dlc) == \
           (other.identifier, other.data, other.extended, other.remote, other.dlc)


class Rig:
    """A chip with the controller, some nodes on the same wire and a checker that only listens."""

    def __init__(self, dut, rate=1_000_000, nodes=1, chip_ppm=0, node_ppm=(0, 0, 0), jitter=0.0, hz=60_000_000, wrong_hz=None,
                 thread=0, pins=(BUS,), turn=None):
        """With two pins the first one is the bus, as after a transceiver, and the second one goes to the transceiver.
        turn: the bit timer starts once more, so many clocks later."""
        self.chip = Chip(dut, {pin: i for i, pin in enumerate(pins)}, hz=hz, ppm=chip_ppm)
        self.rate, self.thread, self.jitter, self.pins = rate, thread, jitter, pins
        self.board = Board()
        self.port = can.add(self.board, threads=(thread,), rate=rate, hz=wrong_hz or hz, pins=pins)
        self.board.interrupts(events=3 << 2 * thread)
        self.timing = device.Timing(rate=rate)
        self.node_ppm, self.count, self.turn, self.clock = node_ppm, nodes, turn, 1e9 / hz
        self.deaf, self.moved = False, Event()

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
        if self.turn is not None:
            await delay((self.turn + 1) * self.clock)
            await self.chip.write(0, isa.lu_address(self.thread // 2, "DIV"), can.bit_time(1e9 / self.clock, self.rate)[1])
        await delay(40 * self.bit)       # until it takes part
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    async def transceiver(self):
        transmit, bus = self.chip.wire(self.pins[1]), self.chip.wire(self.pins[0], 3)
        while True:
            bus.release() if transmit.read() or self.deaf else bus.drive(0)
            await First(transmit.change(), self.moved.wait())
            self.moved.clear()

    def hide(self, deaf):
        """While this is on, the chip does not see what it sends."""
        self.deaf = deaf
        self.moved.set()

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

    async def idle(self, bits=11):
        """Until the bus was recessive for so many bits."""
        wire, count = self.chip.wire(self.pins[0]), 0
        while count < 4 * bits:
            await delay(self.bit / 4)
            count = count + 1 if wire.read() else 0

    async def healthy(self):
        """No error flag of the chip, and none of the errors that would mean that the program was late."""
        errors = await self.chip.read(0, ERR), await self.chip.read(0, ERR2)
        assert errors == (0, 0), errors


SAMPLES = (Frame(0x123, b"hello"), Frame(0x000, bytes(8)), Frame(0x7FF), Frame(0x555, b"\xff" * 8), Frame(0x7F0, b"\x0f"),
           Frame(0x1ABCDE0, b"\x78\x79\x7a", extended=True), Frame(0, bytes(7), extended=True), Frame(0x1FFFFFFF, b"\xff" * 6, extended=True),
           Frame(0x2A5, remote=True, dlc=4), Frame(0x1555AAAA, extended=True, remote=True, dlc=8))


STUFFED = Frame(0x138, b"\x01")          # its CRC ends in 011111, so a stuff bit comes after it
FEW = (SAMPLES[0], SAMPLES[5], STUFFED)         # one of each kind, for the slow simulation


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
    await talk(dut, FEW if RTL else SAMPLES + (STUFFED,), rate=1_000_000)
    board = Board()
    can.add(board)
    words = len(board._threads[0, 0]["words"])
    print(f"RESOURCES can: 1 thread, 1 line unit, 16 LUTs, {words} program words, 256 data words, 1000000 bit/s", flush=True)


@cocotb.test()
async def half_rate(dut):
    """500 kbit/s, on another thread and with the two pins of a transceiver."""
    await talk(dut, FEW if RTL else SAMPLES, rate=500_000, thread=2, pins=("ui3", "uio5"))


# Every end of a field. A stuff bit right after it comes when the program is changing something for the next field, and random frames
# almost never have it. So these tests look for a frame for each case.

def field_ends(frame):
    """Number of raw bits from the start bit to the end of each field, and of each word of the program, without the CRC."""
    ends = (12, 13, 14, 16, 30, 32, 33, 34, 35, 39) if frame.extended else (12, 13, 14, 15, 19)
    return ends + tuple(ends[-1] + 8 * (i + 1) for i in range(len(frame.data)))


def unstuff(wire):
    """The raw bits up to the end of the CRC, and for each one whether a stuff bit follows it. `wire` has 10 bits after the CRC."""
    raw, stuffed, last, run = [], [], None, 0
    for bit in wire[:-10]:
        if run == 5:
            stuffed[-1], last, run = True, bit, 1
            continue
        raw.append(bit)
        stuffed.append(False)
        last, run = bit, run + 1 if bit == last else 1
    return raw, stuffed


def candidates(extended, seed):
    """Frames without end, with long runs of equal bits in every field."""
    rng = random.Random(seed)

    def piece(bits):
        """Two runs of equal bits, or anything."""
        ones, level = (1 << rng.randrange(bits + 1)) - 1, rng.getrandbits(1)
        return rng.choice((rng.getrandbits(bits), ones ^ level * ((1 << bits) - 1)))
    while True:
        ident = piece(11) << 18 | piece(18) if extended else piece(11)
        remote = rng.random() < .15
        size = rng.choice((0, 1, 1, 1, 2, 3, 8))
        yield Frame(ident, b"" if remote else bytes(piece(8) for _ in range(size)), extended=extended, remote=remote, dlc=size)


def crc_endings(extended):
    """{(last six bits of the CRC, a stuff bit follows): frame}, all 70 that exist. A stuff bit follows five equal bits, and the first
    of them can be a stuff bit too. So six ends have both forms."""
    found = {}
    for frame in candidates(extended, 1):
        raw, stuffed = unstuff(device.encode(frame)[0])
        found.setdefault((tuple(raw[-6:]), stuffed[-1]), frame)
        if len(found) == 70:
            return found


def field_endings(extended, tries=6000):
    """{(field, level of its last bit, equal bits at its end, a stuff bit follows): frame}"""
    found = {}
    for frame, _ in zip(candidates(extended, 2), range(tries)):
        wire = device.encode(frame)[0]
        raw, stuffed = unstuff(wire)
        for end in field_ends(frame):
            run = 1
            while run < 6 and run < end and raw[end - run - 1] == raw[end - 1]:
                run += 1
            found.setdefault((end, raw[end - 1], run, stuffed[end - 1]), frame)
    return found


CLOCKS = (0, 0), (6250, -100), (-6250, 100)     # ppm of the node and of the chip


async def both_ways(dut, frames, rate, phase):
    """Each frame received, with the start at another place inside the clock and the bit of the chip, and sent."""
    node_ppm, chip_ppm = CLOCKS[phase % 3]
    async with Rig(dut, rate=rate, node_ppm=(node_ppm,), chip_ppm=chip_ppm) as rig:
        node = rig.nodes[0]
        for first in range(0, len(frames), 12):
            group = frames[first:first + 12]
            for i, frame in enumerate(group):
                await delay(rig.bit * ((phase + 7 * i) % 60) / 60 + phase / 3)
                assert await node.attempt(frame) == "sent", (frame, node.errors, await rig.host("status"))
            await delay(4 * rig.bit)
            await rig.expect(*group)
            for frame in group:
                listen = rig.chip.spawn(node.attempt())
                await rig.give(frame)
                await rig.sent()
                assert await listen == "received" and node.received[-1] == frame, (frame, node.errors)
        rig.chip.report.clean()
        status = await rig.host("status")
        assert status[:4] == ("active", 0, 0, 0), status
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, extended=(False, True), phase=range(0, 60, 10))
async def crc_ends(dut, rate, extended, phase):
    """Every end of the CRC, its last six bits, with and without a stuff bit after it."""
    found = crc_endings(extended)
    await both_ways(dut, list(found.values()), rate, phase)


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, extended=(False, True), phase=(3, 23, 43))
async def field_ends_stuffed(dut, rate, extended, phase):
    """Every end of every field that can have a stuff bit right after it, and the same with four equal bits."""
    found = field_endings(extended)
    frames = list(dict.fromkeys(frame for key, frame in found.items() if key[3] or key[2] == 4))
    assert len({key[:2] for key in found if key[3]}) == (30 if extended else 23), len(found)
    await both_ways(dut, frames, rate, phase)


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
@cocotb.parametrize(rate=RATES, extended=(False, True), run=range(4))
async def arbitration_bits(dut, rate, extended, run):
    """The chip loses in each bit of the arbitration, and wins in it. The bits before are four zeros or ones, so a stuff bit follows at
    once in one frame or in the other, or the two frames have any bits there."""
    rng, width = random.Random(run), 29 if extended else 11
    async with Rig(dut, rate=rate) as rig:
        node = rig.nodes[0]
        for at in range(width + 1):                             # the last one is the RTR bit
            ident = rng.getrandbits(width)
            if run < 2:
                above = 15 << width - at & (1 << width) - 1     # the four bits before it
                ident = ident & ~above | above * run
            mask = 1 << width >> at + 1                         # 0 for the RTR bit
            lower = ident & ~mask & ~(mask - 1 if mask else 0) | rng.getrandbits(width) & (mask - 1 if mask else 0)
            high = Frame(ident | mask, b"" if not mask else b"ab", extended, remote=not mask)
            low = Frame(lower, b"cd", extended)
            await contend(rig, high)                            # the chip loses, and then sends its frame
            assert await node.attempt(low) == "sent", (at, node.errors)
            assert await node.attempt() == "received" and node.received[-1] == high, (at, node.errors)
            await rig.sent()
            await rig.expect(BUSY, low)
            await contend(rig, low)                             # the chip wins
            assert await node.attempt(high) == "received" and node.received[-1] == low, (at, node.errors)
            await rig.sent()
            await rig.expect(BUSY)
        rig.chip.report.clean()
        status = await rig.host("status")
        assert status[:4] == ("active", 0, 0, 0), status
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
@cocotb.parametrize(TURNS)
async def nobody_listens(dut, rate, turn):
    """Without acknowledge the frame is repeated. The error counter stops at 128, where the chip becomes error passive."""
    async with Rig(dut, rate=rate, turn=turn) as rig:
        await rig.give(SAMPLES[0])
        for _ in range(60):
            await delay(50 * rig.bit)
        status = await rig.host("status")
        assert status[:3] == ("passive", 128, 0) and status.last_error == "acknowledge", status
        only(rig, "ACK")
        assert await rig.host("waiting")
        await rig.idle()                                        # a node that joins inside a frame would raise an error flag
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


async def play(rig, levels, hidden=()):
    """One node that sends these levels and looks at nothing. Returns what the wire had in each bit, in its sample point. What the
    chip sends in the hidden bits does not get to the wire."""
    clock, seen = rig.nodes[0].clock, []
    for i, level in enumerate(levels):
        if hidden and i in (hidden[0], hidden[-1] + 1):
            rig.hide(i in hidden)
        seen.append(await clock.bit(level, sof=i == 0))
    clock.bus.release()
    return seen


def flipped(wire, at):
    return wire[:at] + [1 - wire[at]]


def stuff_bits(wire):
    """Positions of the stuff bits."""
    found, last, run = [], None, 0
    for i, bit in enumerate(wire[:-10]):
        if run == 5:
            found.append(i)
            last, run = bit, 1
        else:
            last, run = bit, run + 1 if bit == last else 1
    return found


async def counters(rig, transmit=0, receive=0):
    """Sets the error counters. The program reads them when it changes them."""
    await rig.chip.write(0, isa.data_address(rig.thread) + can.TEC, [transmit, receive])


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, extended=(False, True), phase=(0, 20, 40))
async def stuff_errors(dut, rate, extended, phase):
    """Every stuff bit inverted, also the one after the CRC. The flag comes in the next bit and nobody gets the frame."""
    frames = [frame for key, frame in crc_endings(extended).items() if key[1]]
    frames += [frame for key, frame in field_endings(extended).items() if key[3]][phase // 20::3]
    async with Rig(dut, rate=rate) as rig:
        cases = [(frame, at) for frame in frames for at in stuff_bits(device.encode(frame)[0])]
        for i, (frame, at) in enumerate(cases):
            await delay(rig.bit * ((phase + 7 * i) % 60) / 60)
            seen = await play(rig, flipped(device.encode(frame)[0], at) + [1] * 7)
            assert seen[at + 1:] == [0] * 6 + [1], (frame, at, seen[at:])
            await rig.idle()
            status = await rig.host("status")
            assert (status.receive_errors, status.errors, status.last_error) == (1, i + 1, "receiving"), (frame, at, status)
            await counters(rig)
            await rig.expect()
        assert await rig.nodes[0].attempt(frame) == "sent"
        await delay(4 * rig.bit)
        await rig.expect(frame)
        only(rig, "STUFF")
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, extended=(False, True))
async def after_the_crc(dut, rate, extended):
    """Every end of the CRC again. With a wrong CRC there is no acknowledge, and the flag comes after the acknowledge delimiter. With a
    dominant CRC delimiter it comes at once, whether the CRC was right or not."""
    async with Rig(dut, rate=rate) as rig:
        total = 0
        for i, frame in enumerate(crc_endings(extended).values()):
            for fault, delimiter in ("CRC", 1), ("CRC", 0), (None, 0):
                await delay(rig.bit * (7 * total % 60) / 60)
                wire = device.encode(frame, fault)[0]
                end = len(wire) - 10                            # the CRC delimiter
                seen = await play(rig, wire[:end] + [delimiter] + [1] * 10)
                answer = [0] * 6 + [1] * 4 if not delimiter else [1, 1] + [0] * 6 + [1, 1]
                assert seen[end + 1:] == answer, (frame, fault, delimiter, seen[end:])
                await rig.idle()
                total += 1
                status = await rig.host("status")
                assert (status.receive_errors, status.errors) == (1, total), (frame, fault, delimiter, status)
                assert status.last_error == ("CRC" if fault else "receiving"), (frame, fault, delimiter, status)
                await counters(rig)
        await rig.expect()
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, extended=(False, True))
async def after_the_acknowledge(dut, rate, extended):
    """A received frame with every end of the CRC and a dominant bit after the acknowledge: in its delimiter, and in each bit of the end of
    the frame. The flag comes in the next bit. In the last bit it is an overload flag, and the frame is good."""
    async with Rig(dut, rate=rate) as rig:
        total = errors = 0
        for i, frame in enumerate(crc_endings(extended).values()):
            wire = device.encode(frame)[0]
            for at in 2, 3 + i % 7:                             # bits after the CRC delimiter
                await delay(rig.bit * (7 * total % 60) / 60)
                spoiled = len(wire) - 10 + at
                seen = await play(rig, wire[:spoiled] + [0] + [1] * 9)
                assert seen[spoiled - at + 1] == 0 and seen[spoiled + 1:] == [0] * 6 + [1] * 3, (frame, at, seen[spoiled - at:])
                await rig.idle()
                failed = at < 9
                total, errors = total + 1, errors + failed
                status = await rig.host("status")
                assert (status.receive_errors, status.errors) == (failed, errors), (frame, at, status)
                await rig.expect(*([] if failed else [frame]))
                await counters(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(ppm=(0, 3000, 6250))
async def early_acknowledge(dut, ppm):
    """A faster node acknowledges before the chip, and that edge makes the bit shorter. The end of the frame still starts in time: an
    error flag of somebody in its last bit is no error for a receiver, and the chip keeps the frame."""
    frame = Frame(216)                                          # its last edge is ten bits before the acknowledge: no frame has more
    last = len(device.encode(frame)[0]) - 1
    async with Rig(dut, nodes=3, node_ppm=(0, ppm, 0), chip_ppm=-100 if ppm else 0) as rig:
        sender, fast, third = rig.nodes
        rig.chip.spawn(fast.receive())
        for quarter in range(16):                               # the start goes through the four turns in quarters of a clock
            start = rig.chip.time_of(4 * (rig.chip.clock // 4 + 2) + quarter / 4) / 1000
            await delay(start - get_sim_time("ns"))
            attempt = rig.chip.spawn(sender.attempt(frame))
            await delay(last * rig.bit)
            third.bus.open_drain(0)
            await delay(6 * rig.bit)
            third.bus.release()
            await attempt
            await rig.idle(20)
            await rig.expect(frame)
            assert (await rig.host("status"))[:4] == ("active", 0, 0, 0), (quarter, await rig.host("status"))
        await rig.healthy()


async def shoot(rig, frame, *dominant):
    """The chip sends a frame once, and somebody pulls the wire down in these ranges of its bits. Returns the wire in each bit."""
    wire, saboteur, seen = rig.chip.wire(rig.pins[0]), rig.chip.wire(rig.pins[0], 3), []
    await rig.give(frame)
    await wire.falling()
    start = get_sim_time("ns")
    cancel = rig.chip.spawn(rig.host("cancel"))
    for i in range(max(bits.stop for bits in dominant) + 1):
        await delay(max(start + (i + .05) * rig.bit - get_sim_time("ns"), .001))
        saboteur.drive(0) if any(i in bits for bits in dominant) else saboteur.release()
        await delay(.65 * rig.bit)
        seen.append(wire.read())
    await cancel
    await rig.idle(30)
    return seen


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS, extended=(False, True))
async def spoiled_stuff_bits(dut, rate, turn, extended):
    """Every recessive stuff bit that the chip sends is pulled down, also after the CRC. In the arbitration that costs nothing."""
    async with Rig(dut, rate=rate, turn=turn) as rig:
        for frame in dict.fromkeys(frame for key, frame in field_endings(extended).items() if key[3] and not key[1]):
            wire, last = device.encode(frame)
            rtr = last if extended else last - 1 - ((last - 1) in stuff_bits(wire))     # for the standard `last` is the bit after it
            for at in stuff_bits(wire):
                if wire[at] and at > 8:                         # the request is taken back before
                    seen = await shoot(rig, frame, range(at, at + 1), range(at + 7, at + 7))
                    assert seen[at + 1:] == [0] * 6 + [1], (frame, at, seen[at:])
                    status = await rig.host("status")
                    assert status.transmit_errors == (8 if at > rtr else 0), (frame, at, status)
                    await counters(rig)
        only(rig, "STUFF")
        await rig.healthy()


def losses(extended):
    """{(raw bit, dominant bits right before it): (frame, its place on the wire, those bits)} for recessive bits of the arbitration, but
    not stuff bits. All the places with four before it, where the next bit already is an error, and any number where a word ends."""
    found, borders = {}, (2, 12, 13, 15, 16, 29, 30, 31, 32)
    for frame, _ in zip(candidates(extended, 3), range(3000)):
        wire, place = device.encode(frame)[0], -1
        stuffed = stuff_bits(wire)
        for at, bit in enumerate(wire):
            if at in stuffed:
                continue
            place += 1
            if place > (32 if extended else 12):
                break
            before = next((i for i in range(at) if wire[at - 1 - i]), at)
            if bit and (before == 4 or place in borders):
                found.setdefault((place, before), (frame, at, before))
    return found


@cocotb.test()
@cocotb.parametrize(TURNS, extended=(False, True))
async def error_after_a_loss(dut, rate, turn, extended):
    """The chip loses a bit of the arbitration, and the wire stays dominant until the sixth equal bit, one to five bits later. That is the
    error of a receiver: the flag comes in the next bit, and only the receive counter moves."""
    cases = list(losses(extended).values())
    assert len(cases) == (55 if extended else 14), len(cases)
    if RTL:
        cases = cases[turn::12]
    async with Rig(dut, rate=rate, turn=turn) as rig:
        for total, (frame, at, before) in enumerate(cases, 1):
            error, more = at + 5 - before, 7 * (total % 2)      # every second time the first bit after our flag is dominant too
            seen = await shoot(rig, frame, range(at, error + 1 + more), range(error + 7, error + 7))
            assert seen[error + 1:error + 8] == [0] * 6 + [int(not more)], (frame, at, seen[at:])
            status = await rig.host("status")
            assert status[1:] == (0, 9 if more else 1, total, "receiving", False), (frame, at, status)
            await counters(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def spoiled_end(dut, rate, turn):
    """Each bit after the CRC of a frame that the chip sends is pulled down. The flag comes in the next bit."""
    async with Rig(dut, rate=rate, turn=turn) as rig:
        for frame in (SAMPLES[0], SAMPLES[5], *(frame for key, frame in crc_endings(False).items() if key[1])):
            end = len(device.encode(frame)[0]) - 10
            for at in (0, *range(2, 10)):                       # the CRC delimiter, and from the acknowledge delimiter on
                given = range(end + 1, end + 2) if at else range(0)
                seen = await shoot(rig, frame, given, range(end + at, end + at + 1), range(end + at + 7, end + at + 7))
                assert seen[end + at:] == [0] * 7 + [1], (frame, at, seen[end:])
                status = await rig.host("status")
                assert (status.transmit_errors, status.last_error) == (8, "acknowledge" if at else "sending"), (frame, at, status)
                await counters(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, first=range(1, 5))
async def long_flags(dut, rate, first):
    """Others pull the wire down for 1 to 32 bits, so their flags lie over ours. The first dominant bit after our error flag costs a
    receiver 8, but not after an overload flag. And every 8 of them cost 8, to a sender and to a receiver."""
    frame = SAMPLES[0]
    wire = device.encode(frame)[0]
    end, acknowledge, stuff = len(wire), len(wire) - 9, stuff_bits(wire)[-1]
    async with Rig(dut, rate=rate, node_ppm=(6250 * (first % 3 - 1),)) as rig:
        async def check(transmit, receive, errors):
            nonlocal total
            total += errors
            status = await rig.host("status")
            assert status[1:4] == (transmit, receive, total), (length, start, (transmit, receive, total), status)
            await counters(rig)

        total = 0
        for length in range(first, 33, 4):
            more = max(0, length - 7) // 8 * 8                  # an overload flag of ours is 6 bits and starts one bit later
            for start in end - 1, end, end + 1:                 # the last bit of the frame, and two of the intermission
                seen = await play(rig, wire[:end - 1] + [1] * (start - end + 1) + [0] * length)
                assert seen[acknowledge] == 0
                await rig.idle()
                await check(0, more, 0)
                await rig.expect(frame)
                failed = start < end                            # the last bit of the frame only matters to its sender
                await shoot(rig, frame, range(acknowledge, acknowledge + 1), range(start, start + length))
                await check(more + 8 * failed, 0, failed)
            after = max(0, length - 6)
            await play(rig, flipped(wire, stuff) + [0] * length)
            await rig.idle()
            await check(0, 1 + 8 * (after > 0) + after // 8 * 8, 1)
            # An overload flag after an error that we received: the error does not make its first bit cost 8
            await play(rig, flipped(wire, stuff)[:stuff + 1] + [0] * 6 + [1] * 8 + [0] * length)
            await rig.idle()
            await check(0, 1 + more, 1)
        await rig.expect()
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=RATES, extra=range(8))
async def after_long_flags(dut, rate, extra):
    """The flags of others end some bits after ours. The next frame starts as early as it may, after 8 bits of delimiter and 3 of
    intermission. The chip receives it, whether its flag was for an error that it received or sent, or for an overload."""
    first, second = SAMPLES[0], SAMPLES[2]
    wire, following = device.encode(first)[0], device.encode(second)[0]
    stuff, pause = stuff_bits(wire)[-1], [1] * 11
    data = next(i for i in range(25, 60) if wire[i - 1:i + 1] == [1, 1])        # a recessive bit that the chip sends, in the middle of a word
    async with Rig(dut, rate=rate, node_ppm=(6250 * (extra % 3 - 1),)) as rig:
        node, total = rig.nodes[0], 0
        for phase in range(0, 60, 7):
            await delay(rig.bit * phase / 60)
            end = len(wire)
            await play(rig, flipped(wire, stuff)[:stuff + 1] + [0] * (6 + extra) + pause + following + [1] * 4)
            await rig.expect(second)
            total += 1
            status = await rig.host("status")
            assert status[1:4] == (0, 8 * (extra > 0), total), (phase, status)
            await counters(rig)
            await play(rig, wire + [0] * (7 + extra) + pause + following + [1] * 4)
            await rig.expect(first, second)
            assert (await rig.host("status"))[1:4] == (0, 0, total), phase
            await rig.idle(20)
            moved = rig.chip.spawn(first_edge(rig.chip.wire(rig.pins[0])))
            await rig.give(first)
            await moved
            start = get_sim_time("ns")
            cancel = rig.chip.spawn(rig.host("cancel"))
            await delay(start + data * rig.bit - get_sim_time("ns"))
            await play(rig, [0] * (7 + extra) + pause + following + [1] * 4)
            await cancel
            await rig.expect(second)
            total += 1
            status = await rig.host("status")
            assert status[1:4] == (8, 0, total), (phase, status)
            await counters(rig)
            await rig.idle(20)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def passive_sender(dut, rate, turn):
    """An error passive sender without an acknowledge keeps its counter, but only if nobody moves the wire in its flag. Any other error
    at the end of the frame costs 8, also if the acknowledge was there."""
    frame = SAMPLES[0]
    acknowledge = len(device.encode(frame)[0]) - 9
    none, one = range(0), range(acknowledge, acknowledge + 1)
    async with Rig(dut, rate=rate, turn=turn) as rig:
        await rig.give(frame)
        while (await rig.host("status")).transmit_errors < 128:
            await delay(20 * rig.bit)
        await rig.host("cancel")
        await delay(200 * rig.bit)
        for given, dominant, cost in ((none, none, 0), (none, range(acknowledge + 2, acknowledge + 8), 8),      # a CRC error of the others
                                      (none, range(acknowledge + 4, acknowledge + 5), 8),
                                      (none, range(acknowledge + 1, acknowledge + 7), 8),      # all of our flag, its last bit, and the next
                                      (none, range(acknowledge + 6, acknowledge + 7), 8), (none, range(acknowledge + 7, acknowledge + 8), 0),
                                      (none, range(acknowledge + 15, acknowledge + 21), 0),     # an overload flag in the intermission
                                      (none, range(acknowledge + 15, acknowledge + 24), 0),
                                      (one, range(acknowledge + 1, acknowledge + 2), 8), (one, range(acknowledge + 1, acknowledge + 7), 8),
                                      (one, range(acknowledge + 4, acknowledge + 5), 8), (one, none, -1)):
            await counters(rig, transmit=128)
            await shoot(rig, frame, given, dominant, range(acknowledge + 9, acknowledge + 9))
            await rig.idle(30)
            status = await rig.host("status")
            assert status.transmit_errors == 128 + cost, (given, dominant, status)
            assert cost < 0 or status.last_error == "acknowledge", (given, dominant, status)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(turn=range(4))
async def sizes_with_a_fast_node(dut, turn):
    """After a word the chip sets the size of the next one. With a node that is 6250 ppm fast, an edge right after the last bit makes the
    time for that shorter. After IDE in the arbitration, when the next bit is the one that we lose, and after the DLC of a frame."""
    top = 0b10101000001 << 18                           # five zeros, the stuff bit and three ones up to IDE: no edge in nine bits
    long = Frame(392429695, b"?\xeb\0", extended=True)   # the same before the end of its DLC
    async with Rig(dut, turn=turn, node_ppm=(6250,), chip_ppm=-100) as rig:
        node = rig.nodes[0]
        for i in range(1, 31):
            mine, theirs = Frame(top | 0x20000 | i, bytes([i]), extended=True), Frame(top | 0x155 * i, b"ab", extended=True)
            await delay(rig.bit * i / 30)
            await contend(rig, mine)
            assert await node.attempt(theirs) == "sent", (i, node.errors)
            assert await node.attempt() == "received" and node.received[-1] == mine, (i, node.errors)
            await rig.sent()
            await delay(rig.bit * i / 30)
            assert await node.attempt(long) == "sent", (i, node.errors)
            await delay(4 * rig.bit)
            await rig.expect(BUSY, theirs, long)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS, passive=(None, "receive", "transmit"))
async def after_a_flag(dut, rate, turn, passive):
    """The CRC is wrong, and the others hold the wire for some bits more than our flag. Then one bit is dominant: in the delimiter it is the
    next error, and from its last bit on it asks for an overload flag, which is dominant in every state and costs nothing. Passive from either
    counter, because the way of the program is not the same."""
    wire = device.encode(SAMPLES[0], "CRC")[0][:-7]             # up to the acknowledge delimiter
    async with Rig(dut, rate=rate, turn=turn) as rig:
        state = {passive: 140} if passive else {}
        await counters(rig, **state)
        assert await rig.nodes[0].attempt(SAMPLES[1]) == "sent"
        await rig.idle(20)
        errors = 0
        for more in 0, 1, 2, 7, 8, 9:
            for bit in range(2, 11):
                await counters(rig, **state)
                levels = wire + [1] * 6 + [0] * more + [1] * (bit - 1) + [0]
                seen = await play(rig, levels + [1] * 8)
                answer = [int(passive is not None and bit < 8)] * 6 + [1]
                tail = seen[len(levels):len(levels) + 7]
                longer = passive and bit == 8 and rate == 1_000_000 and tail == [1] * 7     # one bit of the delimiter more: see can.s
                assert tail == answer or longer, (more, bit, seen[len(wire):])
                await rig.idle(30)
                status = await rig.host("status")
                errors += 1 + (bit < 8 or bool(longer))
                assert status.errors == errors, (more, bit, status)
                assert passive or status.receive_errors == 1 + 8 * (more > 0) + more // 8 * 8 + (bit < 8), (more, bit, status)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(error=("stuff", "CRC", "delimiter"), passive=(None, "receive", "transmit"))
async def every_clock(dut, error, passive):
    """What follows a flag at 1 Mbit/s, where the program has the least time, with the error in every half clock of an instruction. Others make
    the flag one bit longer and pull the bus down in bit 7, 8 or 9 of the delimiter. Or nobody makes it longer, and the first bit after it is
    dominant and up to 0.1 of a bit late: no new error. Bit 8 after a passive flag can still be an error for the chip, see can.s."""
    good, wrong = device.encode(SAMPLES[1])[0], device.encode(SAMPLES[0], "CRC")[0][:-7]
    wire = {"stuff": good[:12] + [1 - good[11]] + [good[11]] * 6, "CRC": wrong, "delimiter": wrong + [1] * 8 + [0]}[error]
    async with Rig(dut, rate=1_000_000, **TWO) as rig:
        transmit, state = rig.chip.wire(rig.pins[1]), {passive: 140} if passive else {}
        for bit, late in (7, 0), (8, 0), (9, 0), (0, 0), (0, .1):
            for place in range(8):
                await counters(rig, **state)
                await play(rig, good + [1] * 20)
                await rig.expect(SAMPLES[1])
                await counters(rig, **state)
                before = (await rig.host("status")).errors
                clock = get_sim_time("ns") * .06
                await delay((int(clock / 4 + 2) * 4 + place / 2 - clock) / .06)
                await play(rig, wire + [1] * 6 + ([0] + [1] * (bit - 1) + [0] if bit else []))
                if bit:
                    seen = []
                    for _ in range(6):                          # in the middle of each bit
                        await delay(rig.bit / 2)
                        seen.append(transmit.read())
                        await delay(rig.bit / 2)
                    flag = int(passive is not None and bit < 8)
                    assert seen == [flag] * 6 or passive and bit == 8 and seen == [1] * 6, (bit, place, seen)
                else:
                    await delay(late * rig.bit)
                    await play(rig, [0] * 3)
                await rig.idle(30)
                errors = (await rig.host("status")).errors - before - (error == "delimiter")
                assert errors == 1 + (bit == 7) or passive and bit == 8 and errors == 2, (bit, late, place, errors)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def passive_flags(dut, rate, turn):
    """The flag of an error passive node ends after six equal bits, whatever others do from its first bit on. A dominant bit 8 of the
    delimiter shows where that was."""
    wire = device.encode(SAMPLES[0], "CRC")[0][:-7]
    async with Rig(dut, rate=rate, turn=turn) as rig:
        await counters(rig, transmit=140)
        assert await rig.nodes[0].attempt(SAMPLES[1]) == "sent"
        await rig.idle(20)
        errors = 0
        for first, other in (0, 1), (1, 0):
            for size in range(6):
                await counters(rig, transmit=140)
                levels = wire + [first] * size + [other] * 6 + [1] * 7 + [0]
                seen = await play(rig, levels + [1] * 8)
                assert seen[len(levels):len(levels) + 7] == [0] * 6 + [1], (first, size, seen[len(wire):])
                await rig.idle(30)
                status, errors = await rig.host("status"), errors + 1
                assert (status.receive_errors, status.errors) == (1, errors), (first, size, status)
        # A dominant bit behind the flag, an error in bit 2 of the delimiter, and the flag for that one
        await counters(rig, transmit=140)
        await play(rig, wire + [0] * 7 + [1, 0] + [0] * 2 + [1] * 5 + [0] * 6 + [1] * 8)
        await rig.idle(30)
        status = await rig.host("status")
        assert (status.receive_errors, status.errors) == (10, errors + 2), status
        await rig.healthy()


async def sends(rig, frame, *hidden, bits=40):
    """The chip sends a frame, and does not see what it sends in these ranges of its bits. Returns what it sends in each bit."""
    transmit, seen = rig.chip.wire(rig.pins[1]), []
    edge = rig.chip.spawn(first_edge(transmit))
    await rig.give(frame)
    await edge
    start = get_sim_time("ns")
    for i in range(max(part.stop for part in hidden) + bits):
        await delay(max(start + (i - .05) * rig.bit - get_sim_time("ns"), .001))
        rig.hide(any(i in part for part in hidden))
        await delay(.55 * rig.bit)
        seen.append(transmit.read())
    return seen


TWO = dict(pins=("ui3", "uio5"))


# Where the overload flag of an error active node for a late edge in the second bit of the intermission is not complete, in bits after the
# flag before. That bit is from 9 to 10, so it is an edge that is late by 0.45 of a bit or more
TOO_LATE = {1_000_000: (9.45, 9.75), 800_000: (9.6, 9.75), 666_667: (9.65, 9.75)}


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 800_000, 666_667, 500_000, 250_000, 125_000), passive=(False, True))
async def late_edge_in_the_intermission(dut, rate, passive):
    """After an error flag somebody pulls the bus down, at any moment from the last bit of the delimiter to the end of the intermission. Up to
    the sample point of its second bit the chip answers with a whole overload flag. Later that is a start bit, and it sends nothing."""
    wrong = device.encode(SAMPLES[0], "CRC")[0][:-7]
    early, late = (9.75, 9.75) if passive else TOO_LATE.get(rate, (9.75, 9.75))
    async with Rig(dut, rate=rate, **TWO) as rig:
        transmit, other = rig.chip.wire(rig.pins[1]), rig.chip.wire(rig.pins[0], 2)
        for extra in 0, 1, 8:
            for place in range(7 * 20 + 1, 11 * 20):
                place /= 20
                await counters(rig, **(dict(transmit=140) if passive else {}))
                await play(rig, device.encode(SAMPLES[0])[0] + [1] * 12)
                await rig.expect(SAMPLES[0])
                before = (await rig.host("status")).errors
                await play(rig, wrong + [1] * 6 + [0] * extra + [1] * 7)
                await delay((place - 7) * rig.bit)
                other.drive(0)
                low = 0
                for i in range(9 * 20):
                    if i == 5 * 20:
                        other.release()
                    await delay(rig.bit / 20)
                    low += not transmit.read()
                await rig.idle(30)
                errors = (await rig.host("status")).errors - before
                if not early - .02 < place < late + .05:
                    assert low > 5.2 * 20 if place < 9.75 else low == 0, (extra, place, low / 20)
                    assert errors == 1 + (place > 9.75), (extra, place, errors)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def silent_passive_flag(dut, rate, turn):
    """The flag of an error passive receiver does not pull the bus down, not even for a moment. The error is a sixth equal bit, a wrong CRC, or
    a dominant bit in the end of the frame or in the delimiter."""
    good, wrong = device.encode(SAMPLES[0])[0], device.encode(SAMPLES[0], "CRC")[0][:-7]
    async with Rig(dut, rate=rate, turn=turn, **TWO) as rig:
        transmit = rig.chip.wire(rig.pins[1])
        errors = 0
        for levels in (good[:20] + [0] * 6, good[:20] + [1] * 6, wrong, good[:-7] + [1, 1, 0], good[:-6] + [0], wrong + [1] * 8 + [0]):
            for place in range(4):
                await counters(rig, transmit=140)
                await play(rig, good + [1] * 12)
                await rig.expect(SAMPLES[0])
                await delay(place * rig.bit / 4)
                watch = []
                player = rig.chip.spawn(play(rig, levels + [1] * 16))
                while not player.done():
                    await delay(1e3 / 120)
                    watch.append(transmit.read())
                low = len(watch) - sum(watch)
                assert low in (0, *range(int(rig.bit * .12) - 3, int(rig.bit * .12) + 4)), (levels, place, low)      # only an acknowledge
                await rig.idle(30)
                errors += 1 + (levels[-9:] == [1] * 8 + [0])
                assert (await rig.host("status")).errors == errors, (levels, place)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def hidden_bits_of_a_dominant_flag(dut, rate, turn):
    """An error passive node sends an overload flag, or an error makes a node passive and its flag is the last dominant one. Some bits of that
    flag do not get to the bus. It ends after six bits all the same, and the next frame can start right after its delimiter."""
    good, wrong = device.encode(SAMPLES[0])[0], device.encode(SAMPLES[0], "CRC")[0][:-7]
    async with Rig(dut, rate=rate, turn=turn, **TWO) as rig:
        errors = 0
        for error in False, True:
            for size in range(1, 5):
                for start in range(1, 6 - size):                # the last bit is seen. If it is not, the flag goes on
                    await counters(rig, **(dict(receive=128) if error else dict(transmit=140)))
                    await play(rig, good + [1] * 12)            # this takes one from REC, and only then the chip looks at its state
                    before = wrong if error else good + [0]
                    hidden = range(len(before) + start, len(before) + start + size)
                    seen = await play(rig, before + [1] * (6 + 8 + 3) + good + [1] * 12, hidden)
                    flag = [int(len(before) + i in hidden) for i in range(6)]
                    assert seen[len(before):len(before) + 7] == flag + [1], (error, start, size, seen[len(before):])
                    await rig.idle(30)
                    status, errors = await rig.host("status"), errors + error
                    assert status.errors == errors, (error, start, size, status)
                    await rig.expect(*[SAMPLES[0]] * (3 - error))
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 500_000, 125_000))
async def silent_after_the_last_flag(dut, rate):
    """An error takes the chip to bus-off, and its flag is recessive. From then on it drives nothing, whatever bit after the flag is dominant:
    it would be an error in the delimiter, or ask for an overload flag."""
    frame = Frame(0x2AA, b"\x55")
    wire = device.encode(frame)[0]
    hidden = next(i for i in range(20, 40) if wire[i - 1:i + 1] == [1, 0])
    for after in range(1, 16):
        async with Rig(dut, rate=rate, **TWO) as rig:
            await counters(rig, transmit=250)
            assert await rig.nodes[0].attempt(SAMPLES[1]) == "sent"
            await rig.idle(20)
            other = rig.chip.wire(rig.pins[0], 2)
            bits = rig.chip.spawn(sends(rig, frame, range(hidden, hidden + 1)))
            await first_edge(rig.chip.wire(rig.pins[1]))
            await delay((hidden + 6 + after) * rig.bit)
            other.drive(0)
            await delay(rig.bit)
            other.release()
            seen = await bits
            assert seen[:hidden + 1] == wire[:hidden + 1] and all(seen[hidden + 1:]), (after, seen[hidden:])
            assert (await rig.host("status")).state == "bus-off"


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def good_frame_when_passive(dut, rate, turn):
    """An error takes REC over 128. The next frame starts in the intermission of an error passive node or in the 8 bits after it. It is good,
    and then REC is 127."""
    wrong, good = device.encode(SAMPLES[0], "CRC")[0][:-7], device.encode(SAMPLES[1])[0]
    async with Rig(dut, rate=rate, turn=turn) as rig:
        for more in 0, 1, 9:
            for free in range(3, 14):
                await counters(rig, receive=127)
                await play(rig, wrong + [1] * 6 + [0] * more + [1] * (8 + free) + good + [1] * 12)
                await rig.idle(30)
                status = await rig.host("status")
                assert (status.receive_errors, status.state) == (127, "active"), (more, free, status)
                await rig.expect(SAMPLES[1])
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 800_000, 666_667, 500_000, 250_000), ppm=(6250, -6250))
async def long_passive_flag(dut, rate, ppm):
    """Another node sends on while the chip, error passive, waits for its six equal bits. Its clock is fast or slow, and the edges of each of its
    bits move with it. Then six dominant bits end the flag, and the next one is recessive: one error for the receiver, and not 8 more."""
    good = device.encode(SAMPLES[0])[0]
    async with Rig(dut, rate=rate, node_ppm=(ppm,)) as rig:
        wrong = []
        for others in range(4, 125, 4):
            await counters(rig, transmit=140)
            await play(rig, good + [1] * 30)
            await rig.expect(SAMPLES[0])
            await play(rig, good[:15] + [0] * 6 + [1, 1, 0, 0] * (others // 4) + [1] + [0] * 6 + [1] * 30)
            count = (await rig.host("status")).receive_errors
            if count != 1:
                wrong.append((others, count))
        assert not wrong, wrong
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 800_000, 666_667, 500_000, 250_000), ppm=(-6250, -2500, 0, 2500, 6250))
async def break_after_a_passive_flag(dut, rate, ppm):
    """An error passive node, and others that go on during its flag until six equal bits end it. Then its delimiter is broken, and others send
    a flag of six bits. It has to count that one as well, and where it ends: one more break of the delimiter is one error more, and not 8 or
    none. So its flag has to begin in the right bit in every phase between the clocks."""
    good, wrong = device.encode(SAMPLES[0])[0], {}
    async with Rig(dut, rate=rate, node_ppm=(ppm,)) as rig:
        for level in 0, 1:
            for bit in range(2, 8):
                for others in range(0, 40, 1 if rate == 1_000_000 else 7):
                    await counters(rig, transmit=140)
                    before = (await rig.host("status")).errors
                    wire = good[:15] + [0] * 6 + ([1, 1, 0, 0] * 10)[:others] + [1 - level] + [level] * 6 + [1] * (bit - 1)
                    await delay(rig.bit * (others * 7 % 60) / 240)
                    await play(rig, wire + [0] * 7 + [1] * 5 + [0] * 7 + [1] * 30)
                    status = await rig.host("status")
                    if (status.receive_errors, status.errors - before) != (3, 3):
                        wrong.setdefault((level, bit), []).append((others, status.receive_errors, status.errors - before))
        assert not wrong, wrong
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 952_381, 909_091, 800_000, 500_000), hold=(1, 6))
async def flag_after_a_wrong_crc(dut, rate, hold):
    """A frame with a wrong CRC, and a fast node that acknowledges it. Another node is dominant for one bit or six, from some clocks before the
    flag of the chip on. The chip sends its six bits. The README has what is left at the highest rates: CAN-13 in verif/random/faults."""
    open_from = {1_000_000: 1, 952_381: 8}.get(rate, 99)       # clocks, up to a quarter of a bit
    for number in range(2000):                                  # no stuff bit near the end
        wire = device.encode(Frame(number, b"hi"), "CRC")[0][:-7]
        if wire[-8:-4] != [0] * 4 and len(set(wire[-9:-4])) > 1 and len(set(wire[-8:-3])) > 1:
            break
    wire[-2], wrong = 1, {}
    async with Rig(dut, rate=rate, nodes=2, **TWO) as rig:
        transmit, other, clock = rig.chip.wire(rig.pins[1]), rig.chip.wire(rig.pins[0], 2), 1000 / 60
        for early in range(0, 7, 2):
            for before in (0, 1, 2, 4, 8, 12, 15, 20):
                for quarter in range(0, 16, 2):
                    await counters(rig)
                    start = rig.chip.time_of(4 * (rig.chip.clock // 4 + 2) + quarter / 4) / 1000
                    await delay(start - get_sim_time("ns"))
                    player = rig.chip.spawn(play(rig, wire + [1] * 20))
                    await delay((len(wire) - 2) * rig.bit - early * clock)
                    other.drive(0)
                    await delay(rig.bit)
                    other.release()
                    await delay(rig.bit - before * clock)
                    other.drive(0)
                    seen = []
                    for bit in range(1, 9):
                        await delay(start + (len(wire) - .5 + bit) * rig.bit - (early + before) * clock - get_sim_time("ns"))
                        seen.append(transmit.read())
                        if bit == hold:
                            other.release()
                    await player
                    await rig.idle(20)
                    left = [0] + [1] * (1 if hold == 1 else 5) + [0] * (5 if hold == 1 else 1) + [1] if open_from <= before < 15 else None
                    if seen not in ([0] * 6 + [1] * 2, left):
                        wrong.setdefault((early, before), []).append("".join(map(str, seen)))
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 500_000), bit=(7, 8, 9))
async def alone_every_clock(dut, rate, bit):
    """An error passive node sends right after the frame of another node, which comes in every half clock of an instruction, and nobody gives the
    acknowledge. Then a bit after its flag is dominant: in bit 7 an error, in bit 8 or 9 an overload flag of somebody. That one is no error."""
    good, ours, wrong = device.encode(SAMPLES[1])[0], device.encode(Frame(0x123, b"a"))[0], []
    async with Rig(dut, rate=rate, **TWO) as rig:
        transmit = rig.chip.wire(rig.pins[1])
        for place in range(8):
            for late in range(0, 13, 2):                        # hundredths of a bit
                await counters(rig, transmit=140)
                before = (await rig.host("status")).errors
                clock = get_sim_time("ns") * .06
                await delay((int(clock / 4 + 2) * 4 + place / 2 - clock) / .06)
                player = rig.chip.spawn(play(rig, good + [1] * 3))
                await rig.give(Frame(0x123, b"a"))
                await player
                await first_edge(transmit)
                await delay((len(ours) - 8 + 6 + bit - 1 + late / 100) * rig.bit)
                await play(rig, [0] * (1 if bit == 7 else 6))
                await rig.host("cancel")
                await rig.idle(40)
                await rig.expect(SAMPLES[1])
                errors = (await rig.host("status")).errors - before
                if errors != 1 + (bit == 7):
                    wrong.append((place, late, errors))
        assert not wrong, wrong
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def taken_back_in_the_pause(dut, rate, turn):
    """A frame waits behind one of another node. The host takes it back after the intermission, in the 8 bits that an error passive node leaves
    to the others. So it does not go out, and the next one that the host gives is not mixed with it."""
    async with Rig(dut, rate=rate, turn=turn, **TWO) as rig:
        transmit, ready = rig.chip.wire(rig.pins[1]), 0
        for place in range(1, 9):
            await counters(rig, transmit=140)
            wire = device.encode(SAMPLES[0])[0]
            await play(rig, wire + [1] * 12)                        # after a frame the program looks at the counters
            await rig.expect(SAMPLES[0])
            player = rig.chip.spawn(play(rig, wire))
            await rig.give(Frame(0x555))
            await player
            end = get_sim_time("ns")
            await delay((3 + place) * rig.bit)
            await rig.host("cancel")
            if get_sim_time("ns") < end + 10 * rig.bit:             # the host needs some time for it
                ready += 1
                for _ in range(40 * 4):
                    await delay(rig.bit / 4)
                    assert transmit.read(), (place, get_sim_time("ns") - end)
            else:
                await rig.idle(60)
            await rig.expect(SAMPLES[0])
        assert ready
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 500_000, 125_000))
async def broken_receiver(dut, rate):
    """The chip sees nothing of what it sends, so it does not see its flag either. The flag ends after some bits more, and the next error
    comes. So it becomes passive, lets the wire go, and then goes to bus-off. When the receiver works again and the host says so, the
    frame gets through."""
    async with Rig(dut, rate=rate, **TWO) as rig:
        transmit = rig.chip.wire(rig.pins[1])
        rig.hide(True)
        edge = rig.chip.spawn(first_edge(transmit))
        await rig.give(SAMPLES[0])
        await edge
        for held in range(440):
            await delay(rig.bit)
            if transmit.read():
                break
        status = await rig.host("status")
        assert held < 410 and status.state == "passive", (held, status)
        for _ in range(100):
            await rig.idle(20)
            if (await rig.host("status")).state == "bus-off":
                break
        assert transmit.read() and (await rig.host("status")).state == "bus-off"
        rig.hide(False)
        await rig.host("recover")
        assert await rig.nodes[0].attempt() == "received"
        assert same(SAMPLES[0], rig.nodes[0].received[-1])
        await rig.sent(2000)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 800_000, 600_000, 500_000), turn=range(4))
async def unseen_start(dut, rate, turn):
    """The chip does not see its own start bit, right after a good frame and on an idle bus. The flag comes in the next bit. Above
    600 kbit/s the program has no time for that: it may be one bit later, and two after a good frame."""
    async with Rig(dut, rate=rate, turn=turn, **TWO) as rig:
        transmit = rig.chip.wire(rig.pins[1])
        for total, good in enumerate((True, False), 1):
            busy = good and rig.chip.spawn(rig.nodes[0].attempt(BUSY))
            await delay(20 * rig.bit)
            await rig.give(Frame(0x7FF, b"\xff"))
            assert not good or await busy == "sent"
            await first_edge(transmit)
            start, seen = get_sim_time("ns"), []
            rig.hide(True)
            cancel = rig.chip.spawn(rig.host("cancel"))         # only this attempt
            for i in range(1, 16):
                await delay(start + i * rig.bit - get_sim_time("ns"))
                rig.hide(False)
                await delay(rig.bit / 2)
                seen.append(transmit.read())
            late = seen.index(1) % 6 and seen.index(0, seen.index(1)) - 1       # the eFPGA sends the first bit, and the program the others
            assert late <= (1 + good if rate > 600_000 else 0) and seen[1 + late:6 + late] == [0] * 5 and seen[6 + late:] == [1] * (9 - late), seen
            await cancel
            await rig.idle(40)
            status = await rig.host("status")
            assert (status.transmit_errors, status.errors, status.last_error) == (8 * total, total, "arbitration"), status
            await rig.taken()
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS)
async def unseen_flag(dut, rate, turn):
    """Nobody gives the acknowledge, and the chip does not see a part of its own error flag. If that is the last bit, the flag goes on for
    one more. Then it leaves 8 bits of delimiter and 3 of intermission, not less, and repeats the frame."""
    frame = SAMPLES[2]
    flag = len(device.encode(frame)[0]) - 8                     # its first bit
    async with Rig(dut, rate=rate, turn=turn, **TWO) as rig:
        for first in range(1, 7):
            for size in 1, 2, 3:
                seen = await sends(rig, frame, range(flag + first - 1, flag + first - 1 + size))
                long = 6 if first + size - 1 < 6 else first + size
                assert seen[flag:flag + long + 12] == [0] * long + [1] * 11 + [0], (first, size, seen[flag:])
                await rig.host("cancel")
                await rig.idle(40)
                status = await rig.host("status")
                assert status[1:3] == (16, 0) and status.errors % 2 == 0, (first, size, status)
                await counters(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(TURNS, extended=(False, True))
async def unseen_bits(dut, rate, turn, extended):
    """The chip does not see one of its own dominant bits, from the second one on to the acknowledge slot. The flag comes in the next bit."""
    async with Rig(dut, rate=rate, turn=turn, **TWO) as rig:
        long = Frame(0x0AA << 18 | 0x1554A, b"\x15", extended=True), Frame(0x555AAAA, extended=True)
        for frame in long if extended else (Frame(0x2AA, b"\x15"), Frame(0x555)):
            wire = device.encode(frame)[0]
            for at in range(1, len(wire) - 10):
                if not wire[at]:
                    await rig.host("cancel")
                    seen = await sends(rig, frame, range(at, at + 1), bits=10)
                    assert seen[at + 1:at + 8] == [0] * 6 + [1], (frame, at, seen[at:])
                    await rig.host("cancel")
                    await rig.idle(40)
                    status = await rig.host("status")
                    assert status.transmit_errors >= 8 and not status.receive_errors, (frame, at, status)
                    await counters(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 500_000, 250_000, 125_000))
async def silent_in_bus_off(dut, rate):
    """The error that takes an error passive node to bus-off: it moves the bus no more, not even for a part of a bit."""
    frame = Frame(0x100, b"\x55")
    wire = device.encode(frame)[0]
    at = next(i for i in range(25, 60) if wire[i - 1:i + 1] == [0, 1])
    async with Rig(dut, rate=rate, **TWO) as rig:
        bus, transmit = rig.chip.wire(rig.pins[0], 2), rig.chip.wire(rig.pins[1])
        await counters(rig, transmit=250)
        assert await rig.nodes[0].attempt(SAMPLES[1]) == "sent"
        await rig.idle(20)
        edge = rig.chip.spawn(first_edge(transmit))
        await rig.give(frame)
        await edge
        await delay((at + .05) * rig.bit)
        bus.drive(0)
        moved = rig.chip.spawn(first_edge(transmit))
        await delay(rig.bit)
        bus.release()
        await delay(200 * rig.bit)
        status = await rig.host("status")
        assert status[:2] == ("bus-off", 258) and not moved.done(), status


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 800_000, 500_000, 250_000, 125_000))
async def late_silence_is_hidden(dut, rate):
    """What is left of CAN-14 in verif/random/faults. Dominant bits after the flag of the chip take it to bus-off, and then another node begins an
    overload flag. The chip can still be dominant then, but only while that node holds the bus: nobody can see it. The other node begins at any
    quarter of a bit from bit 1 of the delimiter to bit 3 of the intermission."""
    frame = Frame(0x100, b"\x55")
    wire = device.encode(frame)[0]
    at = next(i for i in range(25, 60) if wire[i - 1:i + 1] == [0, 1])
    longest, seen = 0, []
    for place in range(4, 4 * 11 + 1):
        async with Rig(dut, rate=rate, **TWO) as rig:
            bus, transmit = rig.chip.wire(rig.pins[0], 2), rig.chip.wire(rig.pins[1])
            await counters(rig, transmit=240)
            assert await rig.nodes[0].attempt(SAMPLES[1]) == "sent"
            await rig.idle(20)
            edge = rig.chip.spawn(first_edge(transmit))
            await rig.give(frame)
            await edge
            await delay(at * rig.bit)
            bus.drive(0)
            await delay(15 * rig.bit)                           # the wrong bit, the flag of the chip, and 8 more: TEC is 256
            bus.release()
            await delay((place / 4 - 1) * rig.bit)
            bus.drive(0)
            begin = get_sim_time("ns")
            step, low = rig.bit / 50, []
            for _ in range(300):                                # six bits
                await delay(step)
                if not transmit.read():
                    low.append(get_sim_time("ns") - begin)
            bus.release()
            after = rig.chip.spawn(first_edge(transmit))
            await delay(60 * rig.bit)
            status = await rig.host("status")
            assert status.state == "bus-off" and transmit.read() and not after.done(), (place / 4, low[-1:], status)
            longest = max(longest, len(low) * step)
            seen.append((place / 4, round(low[-1] / rig.bit, 2) if low else 0))
            assert not low or low[-1] < 3 * rig.bit, (place / 4, low[-1])
    print(f"{rate} bit/s: dominant for {longest:.0f} ns at most, its end in bits of the other flag: {[one for one in seen if one[1]]}", flush=True)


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


async def restart(rig, pause=1):
    await rig.chip.write(0, isa.sys_address("RUN"), 0)
    await delay(pause)
    await rig.chip.write(0, isa.sys_address("RUN"), 1)
    # What came while nobody looked is lost, and the unit says so. From the start on there is no error.
    await rig.chip.write(0, ERR2, 0xFFFF)


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(ours=(False, True), rate=(1_000_000, 500_000), part=range(3))
async def restarts(dut, ours, rate, part):
    """The host stops the thread in any bit of a frame, and starts it again. Nothing of that frame is left, and the chip sends and
    receives the next one. The line unit alone can spoil the frame of the others: its eFPGA starts the error flags."""
    async with Rig(dut, nodes=2, rate=rate) as rig:
        node, other = rig.nodes
        rig.chip.spawn(other.receive())
        for at in range(part, 100, 3):
            first, second = Frame(0x100 + at, bytes((at, 0xA5, 0))), Frame(0x300 + at, bytes((at, 0x5A)), extended=True)
            other.received.clear()
            if ours:
                await rig.give(first)
            else:
                theirs = rig.chip.spawn(node.attempt(first))
            await delay((1 + at * 0.8) * rig.bit)
            await restart(rig, 1 + at % 4 * 5 * rig.bit)
            if ours:
                await rig.sent(2000)
                assert same(other.received[-1], first), (at, other.received)
            else:
                await theirs
            await rig.idle(30)
            rig.chip.report.violations.clear()
            assert await node.attempt(second) == "sent", (at, node.errors)
            await delay(4 * rig.bit)
            got = await rig.taken()
            if got and not ours and at > 60 and same(got[0], first):
                got = got[1:]                                   # it was complete before the stop
            assert len(got) == 1 and same(got[0], second), (at, got)
            assert (await rig.host("status"))[:4] == ("active", 0, 0, 0), (at, await rig.host("status"))
            rig.chip.report.clean()
            await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 500_000), part=range(3))
async def joins(dut, rate, part):
    """After a start the chip takes part when the bus was free for a time. A frame of the others can start in any moment around that:
    it is received or not, but never disturbed."""
    async with Rig(dut, nodes=2, rate=rate) as rig:
        node, other = rig.nodes
        rig.chip.spawn(other.receive())
        for step in range(part, 24, 3):
            for at in (5, 17, 33):
                first, second = Frame(0x200 + at, b"\x01"), Frame(0x300 + step, bytes((at, 0x5A)), extended=True)
                theirs = rig.chip.spawn(node.attempt(first))
                await delay(at * rig.bit)
                await restart(rig)
                await theirs
                rig.chip.report.violations.clear()
                await delay((10 + step / 4) * rig.bit)          # and the 11 recessive bits at the end of the first one
                assert await node.attempt(second) == "sent", (step, at, node.errors)
                await delay(4 * rig.bit)
                got = await rig.taken()
                assert all(same(frame, second) for frame in got) and (got or step < 18), (step, at, got)
                assert (await rig.host("status"))[:4] == ("active", 0, 0, 0), (step, at, await rig.host("status"))
                rig.chip.report.clean()
                await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 800_000, 500_000, 50_000), ppm=(-6250, 0, 6250))
async def joins_a_full_bus(dut, rate, ppm):
    """Between two frames there are only the 11 recessive bits that the standard asks for. The chip takes the frame that starts right
    after the second group, whatever it saw first."""
    async with Rig(dut, nodes=2, rate=rate, node_ppm=(ppm, ppm, 0)) as rig:
        node, other = rig.nodes
        rig.chip.spawn(other.receive())
        frames = [Frame(0x100 + i, bytes((i,))) for i in range(4)]
        for at in range(1, 40, 2 if rate > 50_000 else 13):          # the write of RUN takes some bits

            async def traffic():
                for frame in frames:
                    assert await node.attempt(frame) == "sent", (at, node.errors)

            await rig.chip.write(0, isa.sys_address("RUN"), 0)
            theirs = rig.chip.spawn(traffic())
            await delay((at + at / 39) * rig.bit)               # in any phase of a bit
            await rig.chip.write(0, isa.sys_address("RUN"), 1)
            await rig.chip.write(0, ERR2, 0xFFFF)
            await theirs
            await delay(4 * rig.bit)
            await rig.expect(*frames[2:])
            assert (await rig.host("status"))[:4] == ("active", 0, 0, 0), (at, await rig.host("status"))
            await rig.idle(30)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(rate=(1_000_000, 500_000))
async def recovery_on_a_full_bus(dut, rate):
    """128 groups, one between each two frames: the chip takes the frame after the last group. A later stop and start needs only 2."""
    async with Rig(dut, nodes=2, rate=rate) as rig:
        node, other = rig.nodes
        rig.chip.spawn(other.receive())
        frames = [Frame(i, b"") for i in range(131)]

        async def traffic():
            for frame in frames:
                assert await node.attempt(frame) == "sent", node.errors

        theirs = rig.chip.spawn(traffic())
        await rig.host("recover")
        await theirs
        await delay(4 * rig.bit)
        await rig.expect(*frames[128:])
        await restart(rig)
        await delay(26 * rig.bit)
        assert await node.attempt(SAMPLES[0]) == "sent"
        await delay(4 * rig.bit)
        await rig.expect(SAMPLES[0])
        rig.chip.report.clean()


@cocotb.test(**MODEL_ONLY)
async def receive_counter(dut):
    """A good frame takes the receive counter to 127 at most, also when the transmit counter is above it."""
    async with Rig(dut) as rig:
        node, saboteur = rig.nodes[0], rig.chip.wire(rig.pins[0], 3)
        await rig.give(SAMPLES[0])
        for _ in range(60):
            await delay(50 * rig.bit)
        await rig.host("cancel")
        await delay(200 * rig.bit)
        await rig.chip.write(0, isa.data_address(0) + can.REC, 120)
        saboteur.drive(0)                                       # a flag of somebody, much too long
        await delay(40 * rig.bit)
        saboteur.release()
        await rig.idle(30)
        status = await rig.host("status")
        assert status.transmit_errors >= 128 and status.receive_errors >= 128, status
        for left in (127, 126):
            assert await node.attempt(SAMPLES[0]) == "sent"
            await delay(20 * rig.bit)
            assert (await rig.host("status")).receive_errors == left, await rig.host("status")
        await rig.healthy()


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
