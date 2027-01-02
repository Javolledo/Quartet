"""The smallest case of each fault that the random sessions of the SPI target found. A test here fails while its fault
is there.

    COCOTB_TEST_FILTER=next_select_spoils_the_copy .venv/bin/python -B verif/bench/run.py verif/random/spi_target/faults
"""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "examples/spi_target"))
import spi_target as lib                            # noqa: E402
from bench import Chip                              # noqa: E402
from common import delay                            # noqa: E402
from quartet.board import Board                     # noqa: E402

ORDER = ("cs", "sck", "mosi", "miso")
# The shortest times of the README, in ns: select high, select to SCK, SCK to select, SCK high. A clock is 200 ns in
# thread 0 and 230 ns in the others.
HIGH, LEAD, LAG, SCK_HIGH = 35, 5, 20, 18


async def write_then_select(dut, mode, thread, register, value, phase):
    """The controller writes one register and selects again as soon as the README allows. What the host reads, and
    what the controller reads in that second select."""
    async with Chip(dut, {lib.DEFAULT_PINS[name]: number for number, name in enumerate(ORDER)}) as chip:
        cs, ck, si = (chip.wire(lib.DEFAULT_PINS[name], 0) for name in ORDER[:3])
        so = chip.wire(lib.DEFAULT_PINS["miso"])
        cs.drive(1)
        ck.drive(mode >> 1)
        si.drive(0)
        board = Board()
        lib.add(board, mode=mode, threads=(thread, thread ^ 1))
        low = (200 if thread == 0 else 230) - SCK_HIGH
        await chip.load(board)
        await delay(2_000 + phase)

        async def select(words):
            got = []
            bits = [word >> (7 - i) & 1 for word in words for i in range(8)]
            cs.drive(0)
            if mode == 0:
                si.drive(bits[0])
            await delay(LEAD)
            for number, bit in enumerate(bits):
                if mode == 3:
                    ck.drive(0)
                    si.drive(bit)
                    await delay(low)
                got.append(so.read())
                ck.drive(1)
                if mode == 0:
                    await delay(SCK_HIGH)
                    ck.drive(0)
                    if number + 1 < len(bits):
                        si.drive(bits[number + 1])
                        await delay(low)
                elif number + 1 < len(bits):
                    await delay(SCK_HIGH)
            await delay(LAG)
            cs.drive(1)
            return [sum(bit << (7 - i) for i, bit in enumerate(got[k:k + 8])) for k in range(0, len(got), 8)]

        await select([register, value])
        await delay(HIGH)
        on_wire = (await select([0x80 | register, 0]))[1]
        await delay(3_000)
        at_host = await chip.host(lambda link: lib.SpiSensor(link, threads=(thread, thread ^ 1)).read_reg(register))
        return at_host, on_wire


@cocotb.test()
async def next_select_spoils_the_copy(dut):
    """A write of one byte, and the next select after the shortest times of the README, all at once: SCK high for 18 ns,
    20 ns to the select, 35 ns high, 5 ns to SCK. In mode 0 the first bit of the next select then comes 78 ns after the
    last bit of the byte. The thread has not yet taken the byte for the copy that the host reads, and takes it moved by
    one bit. The wire reads it right."""
    wrong, cases = [], 0
    for mode in (0, 3):
        for thread in (0, 1):
            for register in (0x24, 0x25):
                for phase in range(0, 68, 4):           # ns: one turn of the threads
                    at_host, on_wire = await write_then_select(dut, mode, thread, register, 0x8F, phase)
                    cases += 1
                    if (at_host, on_wire) != (0x8F, 0x8F):
                        wrong.append((mode, thread, hex(register), phase, hex(at_host), hex(on_wire)))
    assert not wrong, (f"in {len(wrong)} of {cases} cases the register is not 0x8F for both. "
                       f"(mode, thread, register, ns of phase, what the host reads, what the wire reads): {wrong[:4]}")
