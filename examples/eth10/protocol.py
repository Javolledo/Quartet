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
SHIFT = 8                                       # ns: the receiver sees the wire every 16.7 ns, so 8.3 at most for any pattern


def message(size, seed=0, to=OURS, source=THEIRS):
    """A frame with a CRC, of `size` bytes with it."""
    return eth10.with_crc(to + source + b"\x88\xb5" + random.Random(seed).randbytes(size - 18))


class Rig:
    """A chip with the interface, a station at the other end of the cable and a checker that only listens."""

    def __init__(self, dut, chip_ppm=0, ppm=0, jitter=0.0, thread=0, wrong_div=None, **settings):
        pins = {"ui3": 0, "ui4": 1, "uio0": 2, "uio1": 3}       # ui4 is only a name for the negative wire. The chip ignores it
        self.chip = Chip(dut, pins, ppm=chip_ppm)
        self.thread = thread
        self.board = Board()
        self.port = eth10.add(self.board, threads=(thread,), **settings)
        if wrong_div:
            self.board._units[0, thread // 2]["div"] = wrong_div
        self.board.interrupts(events=3 << 2 * thread)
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
        return await self.chip.host(lambda link: getattr(eth10.Ethernet(link, self.port), name)(*args, **settings))

    async def sent(self, limit_us=2000):
        for _ in range(limit_us // 5):
            await delay(5000)
            if not await self.host("sending"):
                await delay(100 * BIT)
                return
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
        await rig.host("start", frame[:-4])
        await rig.sent()
        assert rig.station.received == [frame], (size, rig.station.received)
        rig.station.received.clear()
        frame = message(size, n)
        await rig.station.send(frame)
        assert await rig.taken() == [frame[:-4]], size


async def quiet_end(rig, damaged=0):
    rig.chip.report.clean()
    status = await rig.host("status")
    assert status == (True, damaged, False), status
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
            await rig.host("start", to + OURS + kind + payload)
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


async def stream(rig, count, size):
    """Frames in both directions at the same time, the station with the shortest gap."""
    theirs = [message(size - n % 2, n) for n in range(count)]
    ours = [message(size - n % 2, 100 + n, THEIRS, OURS) for n in range(count)]
    got = []

    async def send():
        for frame in theirs:
            await rig.station.send(frame)

    async def take():
        for _ in range(count * 60):                             # 1.5 times what the frames last
            await delay((size + 20) * 20)
            while (frame := await rig.host("receive")) is not None:
                got.append(frame)
            if len(got) >= count:
                break
    tasks = [rig.chip.spawn(rig.station.run()), rig.chip.spawn(send()), rig.chip.spawn(take())]
    for frame in ours:
        await rig.host("start", frame[:-4])
        while await rig.host("sending"):
            await delay(500)
    await tasks[2]
    await delay(200 * BIT)
    assert got == [frame[:-4] for frame in theirs], (size, len(got), [n for n, frame in enumerate(theirs) if frame[:-4] not in got], await rig.host("status"))
    assert rig.station.received == ours, len(rig.station.received)


async def both_at_once(dut, size):
    async with Rig(dut, pages=1, longest_send=256, longest_receive=256) as rig:
        await stream(rig, 12, size)
        await quiet_end(rig)


@cocotb.test(**MODEL_ONLY)
async def full_duplex_short(dut):
    await both_at_once(dut, 64)


@cocotb.test(**MODEL_ONLY)
async def full_duplex_long(dut):
    await both_at_once(dut, 256)


@cocotb.test(**MODEL_ONLY)
async def phases(dut):
    """A frame of ours starts at any time of one of theirs. The words of both then come to the thread in any order."""
    async with Rig(dut, jitter=SHIFT) as rig:
        rig.chip.spawn(rig.station.run())
        for phase in range(26):                                 # of 16.25 instructions: more than one word, in steps of a clock
            theirs, ours = message(101 + phase % 2, phase), message(100 + phase % 3, phase, THEIRS, OURS)
            task = rig.chip.spawn(rig.station.send(theirs))
            await delay(1 + phase * 65 * 1000 / 60)
            await rig.host("start", ours[:-4])
            await rig.sent()
            await task
            assert await rig.taken() == [theirs[:-4]], phase
            assert rig.station.received == [ours], phase
            rig.station.received.clear()
        await quiet_end(rig)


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
                await rig.host("start", frame[:-4])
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
        await rig.host("start", message(64)[:-4])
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
            await rig.host("start", frame[:-4])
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
        await rig.host("start", message(64)[:-4])
        await rig.sent()
        assert rig.chip.report.violations and not rig.checker.frames
        print("detected", rig.chip.report.violations[0], flush=True)
