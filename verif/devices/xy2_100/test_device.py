"""The two ends against each other, and each rule of the checker broken once on purpose."""
import random

import cocotb
from cocotb.triggers import NullTrigger

from common import Report, Timebase, delay, pin, set_wire, settle
from device import (BITS, KINDS, XY2_100, XY2_200, Checker, Receiver, Status, Transmitter, Word, command, pos16, pos18)

CLK, SYNC, DATA, STATUS = 0, 1, (2, 3, 4), 5
GOOD = [(pos16(0x1234), pos16(0xABCD)), (pos16(0x8000), pos16(0x0001)), (pos16(0x7FFF), pos16(0xFFFF))]


class Bench:
    """The controller (driver 0), the head (driver 1) and the checker on the same wires."""

    async def start(self, dut, axes=2, timing=XY2_100, status=False, statuses=(0,), tx_time=None, status_time=None,
                    data_delay_ns=0.0, status_delay_ns=50.0, modes=KINDS):
        for wire in range(6):
            for device in (0, 1):
                pin(dut, wire, device).release()
        set_wire(dut, CLK, 0)
        await settle()
        self.report = Report()
        data = DATA[:axes]
        self.tx = Transmitter(pin(dut, CLK, 0), pin(dut, SYNC, 0), [pin(dut, w, 0) for w in data], tx_time, timing,
                              pin(dut, STATUS) if status else None, data_delay_ns)
        self.rx = Receiver(pin(dut, CLK), pin(dut, SYNC), [pin(dut, w) for w in data],
                           pin(dut, STATUS, 1) if status else None, statuses, status_time, status_delay_ns)
        self.checker = Checker(pin(dut, CLK), pin(dut, SYNC), [pin(dut, w) for w in data], self.report, timing,
                               pin(dut, STATUS) if status else None, modes)
        self.tx.idle()
        await delay(1000)
        self.tasks = [cocotb.start_soon(self.checker.run()), cocotb.start_soon(self.rx.run())]
        await delay(10)
        return self

    async def stop(self):
        await delay(2000)
        for task in self.tasks:
            task.cancel()
        await NullTrigger()


async def run_frames(dut, frames, **kwargs):
    bench = await Bench().start(dut, axes=len(frames[0]), **kwargs)
    statuses = await bench.tx.send(frames)
    await bench.stop()
    return bench, statuses


def random_word(rng):
    kind = rng.choice(KINDS)
    return Word(kind, rng.getrandbits(18 if kind == "pos18" else 16))


@cocotb.test()
async def ends_talk_every_kind_and_axis_count(dut):
    rng = random.Random(1)
    corners = [pos16(0), pos16(0xFFFF), pos18(0), pos18(0x3FFFF), command(0), command(255, 255), pos16(0x8000)]
    for axes in (1, 2, 3):
        frames = [tuple([w] * axes) for w in corners]
        frames += [tuple(random_word(rng) for _ in range(axes)) for _ in range(60)]
        bench, _ = await run_frames(dut, frames)
        assert bench.rx.frames == frames
        assert bench.checker.frames == frames
        assert bench.rx.errors == 0
        bench.report.clean()


@cocotb.test()
async def status_comes_back(dut):
    rng = random.Random(2)
    sent = [Status(rng.getrandbits(16), rng.choice((0b001, 0b011))) for _ in range(20)]
    sent += [Status(0xFFFF), Status(0), Status(0x5555)]
    frames = [(i, 0xFFFF - i) for i in range(len(sent))]
    bench, got = await run_frames(dut, frames, status=True, statuses=sent)
    assert got == sent
    assert bench.checker.statuses == sent
    assert bench.rx.frames == [(pos16(a), pos16(b)) for a, b in frames]
    bench.report.clean()


@cocotb.test()
async def receive_returns_frames_in_order(dut):
    bench = await Bench().start(dut)
    sender = cocotb.start_soon(bench.tx.send(GOOD))
    assert await bench.rx.receive(1) == GOOD[:1]
    assert await bench.rx.receive(2) == GOOD[1:]
    await sender
    try:
        await bench.rx.receive(1, timeout_ns=20_000)
    except TimeoutError:
        pass
    else:
        raise AssertionError("no timeout")
    await bench.stop()


@cocotb.test()
async def clock_error_and_jitter(dut):
    rng = random.Random(3)
    frames = [(rng.getrandbits(16), rng.getrandbits(16)) for _ in range(40)]
    for timing in (XY2_100, XY2_200):
        for seed, ppm in enumerate((8000, -8000, 100, -100)):
            bench, got = await run_frames(dut, frames, timing=timing, tx_time=Timebase(ppm, 5.0, seed=seed),
                                          status=True, statuses=[Status(v) for _, v in frames],
                                          status_time=Timebase(jitter_ns=10.0, seed=seed + 10))
            assert bench.rx.frames == [(pos16(a), pos16(b)) for a, b in frames]
            assert [s.value for s in got] == [v for _, v in frames]
            bench.report.clean()


@cocotb.test()
async def every_place_that_setup_and_hold_allow(dut):
    for data_delay_ns in (-150, -100, -1, 0, 1, 100, 200):
        bench, _ = await run_frames(dut, GOOD, data_delay_ns=data_delay_ns)
        assert bench.rx.frames == GOOD, data_delay_ns
        bench.report.clean()


@cocotb.test()
async def listener_that_comes_late(dut):
    bench = await Bench().start(dut)
    for task in bench.tasks:
        task.cancel()
    sender = cocotb.start_soon(bench.tx.send(GOOD))
    await delay(3100)
    bench.tasks = [cocotb.start_soon(bench.checker.run()), cocotb.start_soon(bench.rx.run())]
    await sender
    await bench.stop()
    assert bench.rx.frames == GOOD[1:] and bench.checker.frames == GOOD[1:] and bench.rx.errors == 0
    bench.report.clean()


async def send_pattern(dut, syncs, x_bits, rule, **kwargs):
    bench = await Bench().start(dut, axes=1, **kwargs)
    await bench.tx.send_bits(syncs, [x_bits])
    await bench.stop()
    bench.report.expect(rule)
    return bench


SYNCS = [1] * (BITS - 1) + [0]


@cocotb.test()
async def rule_sync_missing(dut):
    word = pos16(0x1234).bits()
    bench = await send_pattern(dut, SYNCS + [1] * BITS + SYNCS * 2, word * 4, "XY-SYNC")
    assert len(bench.rx.frames) == 2 and bench.rx.errors == 1
    assert len(bench.report.violations) == 1


@cocotb.test()
async def rule_frame_length(dut):
    word = pos16(0x1234).bits()
    for length in (1, 19):
        syncs = SYNCS + [1] * (length - 1) + [0] + SYNCS
        bench = await send_pattern(dut, syncs, word + word[:length] + word, "XY-LENGTH")
        assert bench.rx.frames == [(pos16(0x1234),)] * 2 and bench.rx.errors == 1


@cocotb.test()
async def rule_control(dut):
    for head in (0b000, 0b010, 0b011):
        bits = [head >> 2, head >> 1 & 1, head & 1] + [0] * 16
        bits.append(sum(bits) & 1)
        raw = Word("bad", int("".join(map(str, bits)), 2))
        bench, _ = await run_frames(dut, [(pos16(1),), (raw,)])
        bench.report.expect("XY-CONTROL")
        assert bench.rx.frames == [(pos16(1),), (raw,)]
    bench, _ = await run_frames(dut, [(pos18(7),)], modes=("pos16",))
    bench.report.expect("XY-CONTROL")


@cocotb.test()
async def rule_parity(dut):
    # 101, 100 and 110 are 18-bit frames, which need odd parity.
    words = [pos16(0x1234), pos18(0x12345), pos18(0), pos18(0x20000)]
    for word in words:
        bits = word.bits()
        bits[-1] ^= 1
        raw = Word("bad", int("".join(map(str, bits)), 2))
        bench, _ = await run_frames(dut, [(raw,)])
        bench.report.expect("XY-PARITY")
        assert bench.rx.frames == [(raw,)]


@cocotb.test()
async def rule_setup_and_hold(dut):
    for data_delay_ns, rule in ((230, "XY-SETUP"), (-190, "XY-HOLD")):
        bench, _ = await run_frames(dut, GOOD, data_delay_ns=data_delay_ns)
        bench.report.expect(rule)


@cocotb.test()
async def rule_period(dut):
    bench = await Bench().start(dut)
    await bench.tx.send(GOOD[:1])
    await delay(3000)                    # the clock stands still
    await bench.tx.send(GOOD[1:])
    await bench.stop()
    bench.report.expect("XY-PERIOD")
    bench, _ = await run_frames(dut, GOOD, tx_time=Timebase(ppm=100_000))
    bench.report.expect("XY-PERIOD")


@cocotb.test()
async def rule_rate(dut):
    for ppm in (20_000, -20_000):
        bench, _ = await run_frames(dut, GOOD, tx_time=Timebase(ppm=ppm))
        assert bench.rx.frames == GOOD
        bench.report.expect("XY-RATE")


@cocotb.test()
async def rule_phase(dut):
    for high_ns in (80, 405):
        bench = await Bench().start(dut, axes=1)
        for sync, bit in zip(SYNCS, pos16(0x1234).bits()):
            bench.tx.clk.drive(1)
            await delay(20)               # the data changes after the rising edge, far from both falling edges
            bench.tx.sync.drive(sync)
            bench.tx.data[0].drive(bit)
            await delay(high_ns - 20)
            bench.tx.clk.drive(0)
            await delay(500 - high_ns)
        await bench.stop()
        assert bench.rx.frames == [(pos16(0x1234),)]
        bench.report.expect("XY-PHASE")


@cocotb.test()
async def rule_clock_stops(dut):
    bench = await Bench().start(dut)
    sender = cocotb.start_soon(bench.tx.send(GOOD))
    await delay(15_000)
    bench.checker.check_running()
    bench.report.clean()
    await sender
    await delay(3000)
    bench.checker.check_running()
    await bench.stop()
    bench.report.expect("XY-RUN")


async def pulses_in_a_low_phase(bench, period):
    """The head drives STATUS by hand: a pulse while the clock is low, after the sample of one status bit that is 0."""
    for _ in range(period + 1):
        await bench.tx.clk.falling()
    for level in (1, 0):
        await delay(60)
        bench.rx.status.drive(level)


@cocotb.test()
async def rules_of_status_timing(dut):
    statuses = [Status(0xAAAA), Status(0x5555)]
    bench, _ = await run_frames(dut, [(1,), (2,)], status=True, statuses=statuses, status_delay_ns=230)
    bench.report.expect("XY-STATUS-SETUP")
    bench = await Bench().start(dut, axes=1, status=True)
    glitch = cocotb.start_soon(pulses_in_a_low_phase(bench, 5))
    got = await bench.tx.send([(1,), (2,)])
    await glitch
    await bench.stop()
    assert got == [Status(0), Status(0)]
    bench.report.expect("XY-STATUS-EDGE")


class WrongParity(Status):
    def bits(self):
        bits = super().bits()
        return bits[:-1] + [bits[-1] ^ 1]


@cocotb.test()
async def rules_of_status_format(dut):
    for status, rule in ((Status(5, control=0b100), "XY-STATUS-CONTROL"), (WrongParity(5), "XY-STATUS-PARITY")):
        bench, _ = await run_frames(dut, [(1,), (2,)], status=True, statuses=[status])
        bench.report.expect(rule)
