"""Four threads that run most instructions over and over, with the host reading and both line units busy.

The signature of what they leave in memory does not depend on the clock. Run it once at a clock that is safe,
then give the number that it prints in EXPECT: any other number at a faster clock is a failure of the chip.
CHIP_HZ is the clock of the chip."""
import hashlib
import os
from pathlib import Path

import cocotb

from bench import Chip
from common import delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

HZ = float(os.getenv("CHIP_HZ", 50e6))
FABRICS = Path(__file__).resolve().parents[2] / "sw/fabric"
ROUNDS = 6

PROGRAM = """
.equ SEED, 0x1D2F
        li      r0, SEED
        li      r1, 0x8421
        ldi     r2, {rounds}
        ldi     r6, 64
        own     r4, r6              ; address of the words that this thread writes
round:  add     r0, r1
        xor     r1, r0
        sub     r3, r1
        and     r3, r0
        or      r3, r1
        not     r5, r3
        shl     r3, r5
        shr     r5, r0
        swap    r7, r3
        par     r6, r0
        add     r5, r6
        ror4    r6, r5
        xor     r0, r6
        add     r0, r7
        cmp     r0, r1
        bn      less
        addi    r1, -77
        jmp     more
less:   addi    r1, 113
more:   st      r0, [r4]
        st      r1, [r4+1]
        ld      r3, [r4]
        ld      r7, [r4+1]
        add     r3, r7
        st      r3, [r4+2]
        ld      r6, [r4+2]
        andi    r6, 0xFF
        tsti    r6, 1
        bz      even
        call    mix
even:   cmpi    r6, 100
        bnn     high
        addi    r0, 5
high:   addi    r4, 3
        djnz    r2, round
        st      r0, [0]
        st      r1, [1]
        st      r3, [2]
        notify  1
end:    jmp     end
mix:    swap    r7, r0
        xor     r0, r7
        add     r1, r6
        ret
"""


@cocotb.test()
async def stress(dut):
    board, sources = Board(), {}
    for t in range(4):
        sources[t] = assemble(PROGRAM.format(rounds=ROUNDS), defines={"SEED": 0x1D2F + 0x3333 * t})
        board.thread(t, sources[t], open_mailbox=False)
    for u, pins in ((0, ("uio1", "uio2")), (1, ("uio5", "uio6"))):
        board.line_unit(u, fabric=FABRICS / "spi_ctrl.v", ctrl=0x787, txc=7, div=8, mid=4, psel=0xFFF0 | (2 if u == 0 else 6))
        for line, pin in enumerate(pins):
            board.pin(pin, line=(u, line), enable="always")
    board.interrupts(events=1, errors=True)
    async with Chip(dut, {name: n for n, name in enumerate(("uio1", "uio2", "uio5", "uio6"))}, hz=HZ) as chip:
        await chip.load(board, sources)
        seen = []
        for step in range(8):                       # the host and the line units take turns on the bus
            word = 0x5B * (step + 1) & 0xFF
            await chip.write(0, isa.ADDR_LU[step & 1], word)
            await delay(2000)
            got = await chip.read(0, isa.ADDR_LU[step & 1] + isa.LU_REGS.index("RXD"))
            seen.append(got)
            assert got == word, f"line unit {step & 1}: received {got:#x}, sent {word:#x}"
            await chip.read(0, isa.data_address(step & 3, 64), 4)
        await delay(40_000)
        for t in range(4):
            seen += await chip.read(0, isa.data_address(t, 0), 3)
            seen += await chip.read(0, isa.data_address(t, 64), 3 * ROUNDS)
        assert await chip.read(0, isa.sys_address("HEV")) & 1, "no thread ended"
        assert await chip.read(0, isa.sys_address("ERR")) == 0
        signature = hashlib.sha256(" ".join(map(str, seen)).encode()).hexdigest()[:16]
        print(f"SIGNATURE {signature}", flush=True)
        expect = os.getenv("EXPECT")
        assert not expect or signature == expect, f"signature {signature}, {expect} expected"
