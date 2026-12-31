"""Power-up: flip-flops, latches and RAM start unknown. After reset no output may be unknown, and while rst_n is
low no flip-flop or latch may be. Data registers that load unwritten memory in every clock are unknown again after
the release: they are counted, not an error.

rst_n is released again and again, moved through a whole clock period in steps of PHASE_PS, because the pin is
asynchronous. STATE is a file with the instance names of the flip-flops and latches of a netlist. CHIP_HZ is the clock of the chip."""
import os
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge, Timer

from bench import Chip
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

HZ = float(os.getenv("CHIP_HZ", 50e6))
PHASE_PS = int(os.getenv("PHASE_PS", 100))

TOGGLE = """
.pin P, uo4
loop:   hi      P
        ldi     r0, 100
        st      r0, [0]
        ld      r1, [0]
        lo      P
        jmp     loop
"""


def outputs(dut):
    return f"{dut.drive.value} {dut.enable.value} {dut.irq.value} {dut.miso.value}"


def known(dut, when, miso=True):
    text = outputs(dut) if miso else outputs(dut).rsplit(" ", 1)[0]
    assert set(text) <= {"0", "1", " "}, f"unknown output {when}: drive enable irq miso = {text}"


def state_of(dut):
    path = os.environ.get("STATE")
    if not path:
        return []
    plain = lambda name: name.replace("\\", "").strip()
    wanted = set(map(plain, Path(path).read_text().split("\n"))) - {""}
    found = {plain(h._name): h for h in dut.chip if plain(h._name) in wanted}
    assert set(found) == wanted, f"{len(wanted - set(found))} instances of the list are not in the design"
    return [h.Q for h in found.values()]


def unknown(state):
    return sum(str(q.value) not in ("0", "1") for q in state)


def some(state):
    return " ".join(q._path[len("bench.chip."):-2] for q in state if str(q.value) not in ("0", "1"))[:600]


@cocotb.test()
async def powerup(dut):
    state = state_of(dut)
    after = 0
    async with Chip(dut, {}, hz=HZ) as chip:
        # the bench has just released the first reset
        known(dut, "after the first reset")
        assert str(dut.drive.value) == "0" * 14 and str(dut.irq.value) == "0", f"not idle: {outputs(dut)}"
        assert await chip.read(isa.CHIP, isa.CHIP_ID) == isa.ID_VALUE
        assert await chip.read(0, isa.sys_address("RUN")) == 0
        period = round(chip.period)
        releases = range(0, period, PHASE_PS)
        for count, offset in enumerate(releases):
            dut.rst_n.value = 0
            await Timer(3 * period, "ps")
            known(dut, "during reset")
            if count % 20 == 0:
                assert unknown(state) == 0, f"{unknown(state)} of {len(state)} state bits unknown in reset: {some(state)}"
            await RisingEdge(dut.clk)
            if offset:
                await Timer(offset, "ps")
            dut.rst_n.value = 1
            for _ in range(8):
                await RisingEdge(dut.clk)
                await Timer(period // 2, "ps")
                known(dut, f"after a release {offset} ps behind the edge")
            if count % 20 == 0:
                after = unknown(state)
                assert await chip.read(isa.CHIP, isa.CHIP_ID) == isa.ID_VALUE, f"release at {offset} ps"
        # a memory word that nobody wrote is unknown, and says so only on MISO, when the host asks for it
        try:
            await chip.read(0, isa.data_address(3, 200))
            empty = "known"
        except AssertionError as error:
            empty = "unknown, as section 12 says" if "unknown bit" in str(error) else str(error)
            chip.transport.sck.drive(0)                     # the bench stopped in the middle of the frame: end it
            await Timer(chip.transport.half, "ps")
            chip.transport.cs.drive(1)
            await Timer(2 * chip.transport.half, "ps")
        known(dut, "after reading a word that nobody wrote", miso=False)    # MISO keeps the last bit
        # and the chip works from here
        source = assemble(TOGGLE)
        board = Board()
        board.thread(0, source)
        board.pin("uo4", idle=0)
        await chip.load(board, {0: source})
        pin = chip.wire("uo4")
        for _ in range(20):
            await pin.rising()
        known(dut, "while a program runs")
        assert await chip.read(0, 0) == 100
        print(f"released reset at {len(releases)} phases, {len(state)} state bits known in reset, {after} unknown after "
              f"the release, an unwritten word reads {empty}", flush=True)
