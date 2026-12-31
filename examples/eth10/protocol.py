"""10BASE-T: eth10.py against the independent station of verif/devices/eth10."""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time
from common import Timebase, delay
from bench import Chip
from devices.eth10 import device
from quartet import isa
from quartet.asm import assemble, assemble_file
from quartet.board import Board

import eth10

RTL = os.environ.get("CHIP", "model") != "model"
MODEL_ONLY = dict(skip=RTL)
ERR, ERR2 = isa.sys_address("ERR"), isa.sys_address("ERR2")
OURS, THEIRS = bytes.fromhex("020000000001"), bytes.fromhex("020000000002")
OUR_IP, THEIR_IP = bytes((10, 0, 0, 1)), bytes((10, 0, 0, 2))
BIT = 100                                       # ns
SHORT = eth10.SHORTEST
SHIFT = 8                                       # ns: the receiver sees the wire every 16.7 ns, so 8.3 at most for any pattern


def message(size, seed=0, to=OURS, source=THEIRS):
    """A frame with a CRC, of `size` bytes with it."""
    return eth10.with_crc(to + source + b"\x88\xb5" + random.Random(seed).randbytes(size - 18))


class Rig:
    """A chip with the interface, a station at the other end of the cable and a checker that only listens."""

    def __init__(self, dut, chip_ppm=0, ppm=0, jitter=0.0, thread=0, wrong_div=None, host_hz=8_000_000, **settings):
        pins = {"ui3": 0, "ui4": 1, "uio0": 2, "uio1": 3}       # ui4 is only a name for the negative wire. The chip ignores it
        self.chip = Chip(dut, pins, ppm=chip_ppm, host_hz=host_hz)
        self.thread = thread
        self.board = Board()
        self.port = eth10.add(self.board, threads=(thread,), **settings)
        if wrong_div:
            self.board._units[0, thread // 2]["div"] = wrong_div
        self.board.interrupts(events=3 << 2 * thread)
        self.net = eth10.Ethernet(None, self.port)
        self.time = Timebase(ppm, jitter, seed=1)

    async def __aenter__(self):
        for pin in self.chip.routes:
            if self.chip.routes[pin] < 4:
                self.chip.pull(pin, 0)
        await self.chip.__aenter__()
        wires = [tuple(self.chip.wire(pin, 0) for pin in ("ui3", "ui4")), tuple(self.chip.wire(pin) for pin in ("uio0", "uio1"))]
        self.station = device.Endpoint(wires[0], wires[1], self.time, THEIRS, THEIR_IP)
        self.checker = device.Checker(wires, self.chip.report)
        await self.chip.load(self.board, {self.thread: assemble_file(eth10.HERE / "eth10.s")})
        self.chip.spawn(self.checker.run())
        await delay(20_000)                                     # until the receiver is on
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    async def host(self, name, *args, **settings):
        """One call of the class that the user has."""
        return await self.run(lambda net: getattr(net, name)(*args, **settings))

    async def run(self, function):
        """function(net), in the computer of the user."""
        def call(link):
            self.net.link = link
            return function(self.net)
        return await self.chip.host(call)

    async def sent(self, limit_us=2000):
        """Until the frame is out."""
        while not await self.host("ready"):
            pass
        await delay(100 * BIT)
        for _ in range(limit_us // 5):
            if not self.checker.active[1]:
                await delay(100 * BIT)
                return
            await delay(5000)
        raise AssertionError(f"not sent\n{self.chip.describe()}")

    async def taken(self):
        await delay(200 * BIT)
        frames = []
        while (frame := await self.host("receive")) is not None:
            frames.append(frame)
            assert len(frames) < 20, "the ring has no end"
        return frames

    async def healthy(self):
        errors = await self.chip.read(0, ERR), await self.chip.read(0, ERR2)
        assert errors == (0, 0), errors


async def exchange(rig, sizes):
    """A frame of each size in each direction, one after the other."""
    for n, size in enumerate(sizes):
        frame = message(size, n, THEIRS, OURS)
        await rig.host("send", frame[:-4])
        await rig.sent()
        assert rig.station.received == [frame], (size, rig.station.received)
        rig.station.received.clear()
        frame = message(size, n)
        await rig.station.send(frame)
        assert await rig.taken() == [frame[:-4]], size


async def quiet_end(rig, damaged=0):
    rig.chip.report.clean()
    status = await rig.host("status")
    assert status == (True, damaged), status
    await rig.healthy()


@cocotb.test()
async def both_directions(dut):
    async with Rig(dut) as rig:
        rig.chip.spawn(rig.station.run())
        await exchange(rig, (64, 65) if RTL else (64, 65, 66, 67, 127, 128))
        await quiet_end(rig)
        words = len(rig.board._threads[0, 0]["words"])
        print(f"RESOURCES eth10: 1 thread, 1 line unit, 7 LUTs, {words} program words, 256 data words, 10000000 bit/s", flush=True)


@cocotb.test()
async def ping(dut):
    """The host behind the chip asks for the address of the station and then sends an echo request."""
    async with Rig(dut, thread=2) as rig:
        rig.chip.spawn(rig.station.run())

        async def ask(to, kind, payload):
            await rig.host("send", to + OURS + kind + payload)
            for _ in range(100):
                await delay(5000)
                if frame := await rig.host("receive"):
                    return frame
            raise AssertionError("no answer")
        answer = await ask(b"\xff" * 6, b"\x08\x06", device.arp(1, OURS, OUR_IP, bytes(6), THEIR_IP))
        assert answer[:42] == OURS + THEIRS + b"\x08\x06" + device.arp(2, THEIRS, THEIR_IP, OURS, OUR_IP)
        body = b"\0\1\0\1" + bytes(range(40))
        answer = await ask(THEIRS, b"\x08\0", device.echo(OUR_IP, THEIR_IP, body))
        assert answer == OURS + THEIRS + b"\x08\0" + device.echo(THEIR_IP, OUR_IP, body, request=False)
        await quiet_end(rig)


def line_time(size):
    """ns of a frame with its preamble and the shortest gap."""
    return (size + 8 + 12) * 8 * BIT


def pump(net, ours, count, reads):
    """What a computer does that has nothing else to do: take what has come, and give the next frame."""
    got, ours = [], ours[:]
    for _ in range(reads):
        if frame := net.receive():
            got.append(frame)
        if ours and net.ready():
            net.send(ours.pop(0))
        if not ours and len(got) >= count:
            break
    return got


async def stream(dut, host_hz, size, receive=0, send=0, count=20, **settings):
    """`count` frames in each direction that has a rate, in % of what the line can carry. None is lost, and ours are not slower."""
    async with Rig(dut, host_hz=host_hz, longest_send=size if send else SHORT, longest_receive=size if receive else SHORT,
                   **settings) as rig:
        rig.chip.spawn(rig.station.run())
        theirs = [message(size, n) for n in range(count if receive else 0)]
        ours = [message(size, 100 + n, THEIRS, OURS) for n in range(count if send else 0)]

        async def arrive():
            for frame in theirs:
                await rig.station.send(frame, gap=line_time(size) * 100 / receive / BIT - (size + 8) * 8)
        rig.chip.spawn(arrive())
        reads = 40 + int(2 * count * line_time(size) * 100 / min(receive or 100, send or 100) / 6000)
        got = await rig.run(lambda net: pump(net, [frame[:-4] for frame in ours], count if receive else 0, reads))
        await rig.sent()
        assert got == [frame[:-4] for frame in theirs], (host_hz, size, len(got))
        assert rig.station.received == ours, (host_hz, size, len(rig.station.received))
        if ours:
            times = [time for time, (side, _) in zip(rig.checker.times, rig.checker.frames) if side == 1]
            rate = 100 * line_time(size) * (len(times) - 2) / (times[-1] - times[1])
            assert rate >= send, (host_hz, size, rate)
        await quiet_end(rig) if theirs else rig.chip.report.clean()


# host_hz, bytes of a frame: received alone, sent alone and each way with both at once, in % of the line
RATES = {(8_000_000, 64): (90, 69, 40), (8_000_000, 256): (81, 73, 40), (8_000_000, 1518): (43, 78, None),
         (10_000_000, 64): (100, 86, 50), (10_000_000, 256): (100, 91, 50), (10_000_000, 1518): (49, 98, None)}
PAGES = {64: 0, 256: 1, 1518: 3}


async def one_way(dut, size, count):
    """So many frames that the free buffers do not hide a host that is too slow."""
    for host_hz in 8_000_000, 10_000_000:
        receive, send, _ = RATES[host_hz, size]
        await stream(dut, host_hz, size, receive=receive, count=count, pages=PAGES[size])
        await stream(dut, host_hz, size, send=send, count=min(count, 8), pages=PAGES[size])
        print(f"RATE eth10: host at {host_hz // 1_000_000} MHz, {size} bytes: receives {receive} %, sends {send} %", flush=True)


async def two_ways(dut, size, count):
    for host_hz in 8_000_000, 10_000_000:
        rate = RATES[host_hz, size][2]
        await stream(dut, host_hz, size, receive=rate, send=rate, count=count, pages=PAGES[size])
        print(f"RATE eth10: host at {host_hz // 1_000_000} MHz, {size} bytes: {rate} % each way at once", flush=True)


@cocotb.test(**MODEL_ONLY)
async def sustained_short(dut):
    await one_way(dut, 64, 60)


@cocotb.test(**MODEL_ONLY)
async def sustained_middle(dut):
    await one_way(dut, 256, 20)


@cocotb.test(**MODEL_ONLY)
async def sustained_long(dut):
    await one_way(dut, 1518, 3)


@cocotb.test(**MODEL_ONLY)
async def full_duplex_short(dut):
    await two_ways(dut, 64, 50)


@cocotb.test(**MODEL_ONLY)
async def full_duplex_middle(dut):
    await two_ways(dut, 256, 20)


@cocotb.test(**MODEL_ONLY)
async def bursts(dut):
    """Frames with the shortest gap, while the host does nothing, as many as there are buffers."""
    for settings, count in ((dict(longest_send=64, longest_receive=64), 5), ({}, 2), (dict(pages=1, longest_send=256, longest_receive=256), 2),
                            (dict(pages=3, longest_send=1518, longest_receive=64), 6), (dict(pages=3, longest_send=64, longest_receive=1518), 1)):
        async with Rig(dut, **settings) as rig:
            assert len(rig.port.buffers) == count, rig.port
            frames = [message(settings.get("longest_receive", 128), n) for n in range(count)]
            for frame in frames:
                await rig.station.send(frame)
            assert await rig.taken() == [frame[:-4] for frame in frames]
            rig.chip.report.clean()
            await rig.healthy()


async def phases(dut, first):
    """A frame of ours starts at any time of one of theirs. The words of both then come to the thread in any order."""
    async with Rig(dut, jitter=SHIFT) as rig:
        rig.chip.spawn(rig.station.run())
        for phase in range(first, 26, 3):                       # of 16.25 instructions: more than one word, in steps of a clock
            theirs, ours = message(101 + phase % 2, phase), message(100 + phase % 3, phase, THEIRS, OURS)
            task = rig.chip.spawn(rig.station.send(theirs))
            await delay(1 + phase * 65 * 1000 / 60)
            await rig.host("send", ours[:-4])
            await rig.sent()
            await task
            assert await rig.taken() == [theirs[:-4]], phase
            assert rig.station.received == [ours], phase
            rig.station.received.clear()
        await quiet_end(rig)


@cocotb.test()
async def phases_0(dut):
    await phases(dut, 0)


@cocotb.test()
async def phases_1(dut):
    await phases(dut, 1)


@cocotb.test()
async def phases_2(dut):
    await phases(dut, 2)


@cocotb.test(**MODEL_ONLY)
async def limits(dut):
    """The longest frame each way, with both clocks at their limits, and the shifts of single edges that the receiver stands."""
    small, large = 256, 1518
    for ppm in (100, -100):
        for ours, theirs in ((large, small), (small, large)):
            async with Rig(dut, chip_ppm=ppm, ppm=-ppm, jitter=SHIFT, pages=3, longest_send=ours, longest_receive=theirs) as rig:
                rig.chip.spawn(rig.station.run())
                frame = message(theirs, 2)
                await rig.station.send(frame)
                assert await rig.taken() == [frame[:-4]]
                frame = message(ours, 1, THEIRS, OURS)
                await rig.host("send", frame[:-4])
                await rig.sent()
                assert rig.station.received == [frame]
                await quiet_end(rig)
    print(f"LIMITS eth10: 64 to 1518 bytes, both ends at +-100 ppm, edges of the other end moved by up to {SHIFT} ns", flush=True)


@cocotb.test(**MODEL_ONLY)
async def link_pulses(dut):
    """Without frames there is a pulse every 16 ms, and the chip tells whether the other end sends them too."""
    async with Rig(dut) as rig:
        assert not (await rig.host("status")).link
        pulses = rig.chip.spawn(rig.station.link())
        await delay(17e6)
        assert (await rig.host("status")).link
        await rig.host("send", message(64)[:-4])
        await delay(34e6)
        ours = [start for side, start in rig.checker.pulses if side == 1]
        assert len(ours) == 3 and all(14e6 < b - a < 18e6 for a, b in zip(ours, ours[1:])), ours
        rig.chip.report.clean()
        pulses.cancel()
        await delay(7 * 16e6)
        assert not (await rig.host("status")).link
        await rig.healthy()


async def alive(rig):
    """The next frame passes, in both directions."""
    rig.station.received.clear()
    listen = rig.chip.spawn(rig.station.run())
    await exchange(rig, (75,))
    listen.cancel()


@cocotb.test(**MODEL_ONLY)
async def damaged_frames(dut):
    """What the station can damage. The chip drops the frame, counts it and receives the next one."""
    good = message(80, 5)
    cases = [("FCS", dict(fault="FCS"), good, 1), ("MANC", dict(fault="MANC"), good, 0), ("PRE", dict(fault="PRE"), good, 0),
             ("SFD", dict(fault="SFD"), good, None), ("SIZE", {}, message(130, 6), 1), ("SIZE", {}, good[:50], None),
             ("SIZE", {}, eth10.with_crc(good[:60])[:40], None)]
    async with Rig(dut) as rig:
        for rule, settings, frame, damaged in cases:
            before = (await rig.host("status")).damaged
            rig.station.end = get_sim_time("ns")
            await rig.station.send(frame, **settings)
            got = await rig.taken()
            assert got == ([good[:-4]] if damaged == 0 else []), (rule, got)
            counted = (await rig.host("status")).damaged - before
            assert damaged is None or counted == damaged, (rule, counted)
            rig.chip.report.violations.clear()
            await alive(rig)
            rig.chip.report.clean()
        for width in (20, 60, 150, 1000):                       # a pulse that is none
            await rig.station.pulse(width)
            await delay(500 * BIT)
            rig.chip.report.violations.clear()
            await alive(rig)
        await rig.healthy()


@cocotb.test(**MODEL_ONLY)
async def unread_frames(dut):
    """With every buffer full the receiver is off, and what arrives is lost. It works again when the host has read one."""
    async with Rig(dut) as rig:
        frames = [message(90, n) for n in range(5)]
        for frame in frames:
            await rig.station.send(frame)
        assert await rig.taken() == [frame[:-4] for frame in frames[:2]]
        await alive(rig)
        await quiet_end(rig)


async def edges_of(dut, crowded):
    """Times of the edges that the chip makes, from the first one of each frame."""
    async with Rig(dut) as rig:
        if crowded:
            hog = assemble("again: ld r0, [1]\n st r0, [2]\n ld r1, SYS.TIMEL\n ld r0, LUX.STAT\n jmp again")
            noisy = rig.board.copy()
            for thread in (1, 2, 3):
                noisy.thread(thread, hog, group=1)
            await rig.chip.load(noisy)
            await delay(20_000)

            async def reads():
                while True:
                    await rig.chip.read(0, 0, 64)
            rig.chip.spawn(reads())
        rig.chip.spawn(rig.station.run())
        wires, edges, result = [rig.chip.wire("uio0"), rig.chip.wire("uio1")], [], []

        async def watch(wire, number):
            while True:
                await wire.change()
                edges.append((get_sim_time("ns"), number, wire.read()))
        for number, wire in enumerate(wires):
            rig.chip.spawn(watch(wire, number))
        for size in (64, 77, 120):
            theirs = rig.chip.spawn(rig.station.send(message(size)))
            frame = message(size, 1, THEIRS, OURS)
            await rig.host("send", frame[:-4])
            await rig.sent()
            await theirs
            assert await rig.taken() == [message(size)[:-4]]
            result.append([(round(t - edges[0][0], 2), number, level) for t, number, level in edges])
            edges.clear()
        rig.chip.report.clean()
        assert await rig.chip.read(0, ERR2) == 0 and not await rig.chip.read(0, ERR) & 15
        return result


@cocotb.test(**MODEL_ONLY)
async def neighbours(dut):
    """The other threads use the bus of the chip in every instruction, in another group, and the host reads without pause."""
    alone, crowded = await edges_of(dut, False), await edges_of(dut, True)
    assert len(alone) == 3 and all(alone)
    for a, b in zip(alone, crowded):
        assert a == b, next(pair for pair in zip(a, b) if pair[0] != pair[1])


@cocotb.test()
async def wrong_constant(dut):
    """Negative control: a bit of 7 clocks."""
    async with Rig(dut, wrong_div=7) as rig:
        await rig.host("send", message(64)[:-4])
        await rig.sent()
        assert rig.chip.report.violations and not rig.checker.frames
        print("detected", rig.chip.report.violations[0], flush=True)
