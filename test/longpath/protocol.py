"""The longest path that a program can make: receive counter of line unit 1, two LUTs of its eFPGA, pin matrix.

Line 0 is rx_last through the LUTs, with no flip-flop on the way. Line 1 is the same value from a flip-flop of the
eFPGA, so its pin has to change exactly one clock after the pin of line 0. If the combinational path does not make it
in one period, both pins change at the same edge. CHIP_HZ is the clock of the chip."""
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import delay
from quartet import isa
from quartet.board import Board

HZ = float(os.getenv("CHIP_HZ", 50e6))
FABRIC = Path(__file__).with_name("longpath.v")


async def edges(pin, record):
    while True:
        await pin.change()
        record.append(get_sim_time("ps"))


@cocotb.test()
async def longpath(dut):
    board = Board()
    # words of 2 bits, one bit in 8 clocks: rx_last changes every 8 clocks. PSEL 15 is the constant 0.
    board.line_unit(1, fabric=FABRIC, ctrl=isa.CTRL_FABEN | isa.CTRL_RXEN | 1 << isa.CTRL_RXNB_SHIFT,
                    txc=1, div=8, mid=4, psel=0xFFFF)
    board.pin("uo0", line=(1, 0))
    board.pin("uo1", line=(1, 1))
    async with Chip(dut, {"uo0": 0, "uo1": 1}, hz=HZ) as chip:
        await chip.load(board, {})
        await delay(500)
        first, second = [], []
        tasks = [chip.spawn(edges(chip.wire("uo0"), first)), chip.spawn(edges(chip.wire("uo1"), second))]
        await delay(4000)
        for task in tasks:
            task.cancel()
        if second and first and second[0] < first[0]:
            second = second[1:]
        lags = [(b - a) / chip.period for a, b in zip(first, second)]
        assert len(lags) > 20, f"{len(lags)} edges of the two pins"
        late = [round(lag, 2) for lag in lags if abs(lag - 1) > 0.5]
        assert not late, f"{len(late)} of {len(lags)} edges: the registered pin follows {late[0]} clocks behind, not 1"
        print(f"longpath: {len(lags)} edges, the registered pin one clock behind, within "
              f"{max(abs(lag - 1) for lag in lags):.3f} clocks", flush=True)
