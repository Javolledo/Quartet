import os
from pathlib import Path
from time import perf_counter
import cocotb
from cocotb.simtime import get_sim_time
from common import Timebase, delay
from i2c.device import I2cRegisterSensor, I2cChecker
from quartet.asm import assemble_file
from quartet.board import Board
from bench import Chip


def setup(bad):
    asm = assemble_file(Path(__file__).with_name("controller.s"), defines={"LOW": 60 if bad else 80})
    board = Board()
    board.thread(0, asm)
    board.interrupts(events=3, errors=True)
    return board, {0: asm}


async def measure(scl, lows, periods):
    previous = None
    while True:
        await scl.falling()
        t = get_sim_time("ps")
        if previous is not None:
            periods.append(t-previous)
        previous = t
        await scl.rising()
        lows.append(get_sim_time("ps")-t)


async def exercise(dut, bad, expect_failure=False):
    chip = Chip(dut, {"uio0": 0, "uio1": 1}, hz=64_000_000)
    for name in ("uio0", "uio1"):
        chip.pull(name, rise_ns=20)
    async with chip:
        await chip.load(*setup(bad))
        pins = [chip.wire(k, 0) for k in ("uio0", "uio1")]
        sensor = I2cRegisterSensor(*pins, address=0x48, mode="fast", timebase=Timebase(),
                                   stretch_bits={3: 3500})
        checker = I2cChecker(*pins, chip.report, mode="fast")
        lows, periods = [], []
        chip.spawn(measure(pins[1], lows, periods))
        chip.spawn(sensor.run())
        chip.spawn(checker.run())
        await delay(2000)
        start, begin = perf_counter(), chip.clock
        count = 1 if bad else int(os.getenv("REPEAT", 2))
        for i in range(count):
            value = (0xa6 + i) & 255
            await chip.write(0, 2, value << 8 | 128)
            await chip.write(0, 0x605, 1)
            await chip.wait_irq(500_000)
            await delay(200)
            if expect_failure:
                assert {"I2C-FREQ", "I2C-TLOW"} <= {v.rule for v in chip.report.violations}
                print("detected", chip.report.violations[0], flush=True)
                return
            chip.report.clean()
            assert await chip.read(0, 0x606) == 1, "NACK"
            assert await chip.read(0, 5) == value, "wrong sensor readback"
            assert await chip.read(0, 0x607) == 0
            await chip.write(0, 0x606, 1)
        elapsed = perf_counter() - start
        print(f"I2C {count} write/read pairs {chip.clock-begin} clocks / {elapsed:.6f}s", flush=True)
        assert periods.count(2_500_000) >= 30*count, periods
        assert sum(t > 3_500_000 for t in lows) >= 6*count, lows


@cocotb.test()
async def i2c(dut):
    await exercise(dut, bool(int(os.getenv("BAD", 0))))


@cocotb.test(skip=bool(int(os.getenv("BAD", 0))))
async def too_fast(dut):
    await exercise(dut, True, True)
