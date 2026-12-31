import os
from pathlib import Path
import cocotb
from common import Timebase, delay
from cocotb.simtime import get_sim_time
from spi.device import Format, Target, Checker, W25Q64
from quartet.asm import assemble_file
from quartet.board import Board
from bench import Chip


def setup(bad):
    program = assemble_file(Path(__file__).with_name("send.s"), defines={"N": 7 if bad else 8})
    board = Board()
    board.thread(0, program)
    board.line_unit(0, fabric=Path(__file__).with_name("spi.v"), div=4, mid=2, ctrl=0x785, psel=0xfff8)
    board.pin("uio0", idle=1)
    board.pin("uio1", line=(0, 1), enable="always")
    board.pin("uio2", line=(0, 0), enable="always")
    board.interrupts(events=1, errors=True)
    return board, {0: program}


async def exercise(dut, bad, expect_failure=False):
    names = ["uio0", "uio1", "uio2", "ui3"]
    async with Chip(dut, dict(zip(names, range(4)))) as chip:
        await chip.load(*setup(bad))
        pins = [chip.wire(name, 0) for name in names]
        fmt = Format(mode=0)
        target = Target(pins, Timebase(), fmt, delay=3, disable=3, initial=0x69)
        checker = Checker(pins, chip.report, fmt, W25Q64)
        edges = []
        async def sample_clock():
            while True:
                await pins[1].rising()
                edges.append(get_sim_time("step"))
        chip.spawn(sample_clock())
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        await chip.write(0, 0x605, 1)
        await chip.wait_irq(50_000)
        await delay(200)
        if expect_failure:
            assert any(v.rule == "WORD" for v in chip.report.violations), chip.report.violations
            print("detected", chip.report.violations[0], flush=True)
            return
        chip.report.clean()
        assert len(edges) == 8 and all(abs(b-a-1e6/15) < 1 for a,b in zip(edges, edges[1:])), edges
        assert checker.transactions == [[(0x96, 0x69)]], checker.transactions
        assert await chip.read(0, 1) == 0x69
        assert await chip.read(0, 0x607, 2) == [0, 0]


@cocotb.test()
async def spi(dut):
    await exercise(dut, bool(int(os.getenv("BAD", 0))))


@cocotb.test(skip=bool(int(os.getenv("BAD", 0))))
async def wrong_width(dut):
    await exercise(dut, True, True)
