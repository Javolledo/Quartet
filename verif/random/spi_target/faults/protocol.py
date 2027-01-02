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
ROUTES = {lib.DEFAULT_PINS[name]: number for number, name in enumerate(ORDER)}
# The shortest times of the README, in ns: select high, select to SCK, SCK to select, SCK high. A clock is 200 ns in
# thread 0 and 230 ns in the others.
HIGH, LEAD, LAG, SCK_HIGH = 35, 5, 20, 18
READ = 0x80


class Controller:
    def __init__(self, chip, mode):
        self.mode = mode
        self.cs, self.ck, self.si = (chip.wire(lib.DEFAULT_PINS[name], 0) for name in ORDER[:3])
        self.so = chip.wire(lib.DEFAULT_PINS["miso"])
        self.cs.drive(1)
        self.ck.drive(mode >> 1)
        self.si.drive(0)

    async def select(self, words, low, high, lead=LEAD, lag=LAG, clocked=None):
        """One select. Returns the bytes of the output. clocked: so many bits only."""
        got = []
        bits = [word >> (7 - i) & 1 for word in words for i in range(8)][:clocked]
        self.cs.drive(0)
        if self.mode == 0:
            self.si.drive(bits[0])
        await delay(lead)
        for number, bit in enumerate(bits):
            if self.mode == 3:
                self.ck.drive(0)
                self.si.drive(bit)
                await delay(low)
            got.append(self.so.read())
            self.ck.drive(1)
            if self.mode == 0:
                await delay(high)
                self.ck.drive(0)
                if number + 1 < len(bits):
                    self.si.drive(bits[number + 1])
                    await delay(low)
            elif number + 1 < len(bits):
                await delay(high)
        await delay(lag)
        self.cs.drive(1)
        return [sum(bit << (7 - i) for i, bit in enumerate(got[k:k + 8])) for k in range(0, len(got), 8)]


async def write_then_select(dut, mode, thread, register, value, phase):
    """The controller writes one register and selects again as soon as the README allows. What the host reads, and
    what the controller reads in that second select."""
    async with Chip(dut, ROUTES) as chip:
        bus = Controller(chip, mode)
        board = Board()
        lib.add(board, mode=mode, threads=(thread, thread ^ 1))
        low = (200 if thread == 0 else 230) - SCK_HIGH
        await chip.load(board)
        await delay(2_000 + phase)
        await bus.select([register, value], low, SCK_HIGH)
        await delay(HIGH)
        on_wire = (await bus.select([READ | register, 0], low, SCK_HIGH))[1]
        await delay(3_000)
        at_host = await chip.host(lambda link: lib.SpiSensor(link, threads=(thread, thread ^ 1)).read_reg(register))
        return at_host, on_wire


@cocotb.test()
async def next_select_spoils_the_copy(dut):
    """A write of one byte, and the next select after the shortest times of the README, all at once: SCK high for 18 ns,
    20 ns to the select, 35 ns high, 5 ns to SCK. In mode 0 the first bit of the next select then comes 78 ns after the
    last bit of the byte. The thread has not yet taken the byte for the copy that the host reads, and takes it moved by
    one bit. The wire reads it right. With the select high for 100 ns and more it does not happen."""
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


async def stop_in_a_select(dut, stop_after_ns):
    """The host stops the thread during a read of one register at 1 MHz and starts it when the select is over. Then two
    more reads of registers 0x10 and 0x11, which hold 0x5A and 0xC3. What these two gave, and the registers that the
    host then finds changed."""
    async with Chip(dut, ROUTES) as chip:
        bus = Controller(chip, 3)
        board = Board()
        values = [(7 * k + 3) & 0xFF for k in range(64)]
        values[0x10], values[0x11] = 0x5A, 0xC3
        lib.add(board, registers=dict(enumerate(values)))
        await chip.load(board)
        await delay(2_000)
        first = chip.spawn(bus.select([READ | 0x20, 0], 500, 500, lead=100, lag=100))
        await delay(stop_after_ns)
        await chip.stop(0)
        await first
        await delay(5_000)
        await chip.start(0)
        await delay(5_000)
        second = (await bus.select([READ | 0x10, 0], 500, 500, lead=100, lag=100))[1]
        await delay(5_000)
        third = (await bus.select([READ | 0x11, 0], 500, 500, lead=100, lag=100))[1]
        at_host = await chip.host(lambda link: lib.SpiSensor(link).read_regs(0, 64))
        return second, third, [(hex(k), hex(at_host[k])) for k in range(64) if at_host[k] != values[k]]


@cocotb.test()
async def first_select_after_a_start(dut):
    """`RUN` 0 during a select, and `RUN` 1 when the wire is at rest again. The select of the stop is lost, and the host
    knows that. The next one must be right, and no register may change: these are only reads. But the thread starts
    with a line unit that is as the stop left it, with a word that nobody took."""
    wrong = []
    for step in range(64):                          # every quarter of a bit of the 16 of the select
        second, third, changed = await stop_in_a_select(dut, step * 250)
        if (second, third) != (0x5A, 0xC3) or changed:
            wrong.append((step / 4, hex(second), hex(third), changed[:2]))
    assert not wrong, (f"in {len(wrong)} of 64 moments of the stop a later read is wrong or a register has changed. (bit "
                       f"of the select at the stop, the read of 0x10 that holds 0x5A, the read of 0x11 that holds 0xC3, "
                       f"[(register, its value now)]): {wrong[:4]}; with a changed register: "
                       f"{[w for w in wrong if w[3]][:2]}")


async def start_in_a_select(dut, stop_after_ns):
    """A read of 12 registers at 1 MHz. The host stops the thread in it and starts it 3 us later, still in the read.
    The registers that differ afterwards from what was loaded: (address, value for the host, value on the wire)."""
    async with Chip(dut, ROUTES) as chip:
        bus = Controller(chip, 3)
        board = Board()
        values = [(7 * k + 3) & 0xFF for k in range(64)]
        lib.add(board, registers=dict(enumerate(values)))
        await chip.load(board)
        await delay(2_000)
        # What the controller sends during a read means nothing to a sensor. Here it looks like writes to register 0x3C
        read = chip.spawn(bus.select([READ | 0x40] + [0x3C, 0xE4] * 6, 500, 500, lead=100, lag=100))
        await delay(stop_after_ns)
        await chip.stop(0)
        await delay(3_000)
        await chip.start(0)
        await read
        await delay(5_000)
        await bus.select([READ | 0x40, 0], 500, 500, lead=100, lag=100)     # see first_select_after_a_start
        await delay(5_000)
        on_wire = (await bus.select([READ | 0x40] + [0] * 64, 500, 500, lead=100, lag=100))[1:]
        at_host = await chip.host(lambda link: lib.SpiSensor(link).read_regs(0, 64))
        return [(hex(k), hex(at_host[k]), hex(on_wire[k])) for k in range(64) if (at_host[k], on_wire[k]) != (values[k],) * 2]


@cocotb.test()
async def start_in_a_select_writes_registers(dut):
    """`RUN` 0 and `RUN` 1 during one read. The thread starts in the middle of the select and takes the next bits for a
    command: a register that nobody addressed is written. A start should wait for the next select."""
    wrong = []
    for step in range(48):                          # every third of a bit, over the first two bytes of data
        changed = await start_in_a_select(dut, 8_000 + step * 333)
        if changed:
            wrong.append((round(8 + step / 3, 1), changed[:2]))
    assert not wrong, (f"in {len(wrong)} of 48 moments of the stop, registers have changed after a read. (bit of the "
                       f"select at the stop, [(register, value for the host, value on the wire)]): {wrong[:3]}")


@cocotb.test()
async def clock_for_others_spoils_the_copy(dut):
    """The same fault as next_select_spoils_the_copy without a second select: after the write the select stays high,
    and the clock runs for another device of the bus, from 60 ns after the select on."""
    wrong = []
    for phase in range(0, 68, 4):
        async with Chip(dut, ROUTES) as chip:
            bus = Controller(chip, 0)
            board = Board()
            lib.add(board, mode=0)
            await chip.load(board)
            await delay(2_000 + phase)
            await bus.select([0x24, 0x8F], 200 - SCK_HIGH, SCK_HIGH)
            await delay(60)
            for _ in range(8):                      # one byte for somebody else
                bus.ck.drive(1)
                await delay(100)
                bus.ck.drive(0)
                await delay(100)
            await delay(3_000)
            at_host = await chip.host(lambda link: lib.SpiSensor(link).read_reg(0x24))
            if at_host != 0x8F:
                wrong.append((phase, hex(at_host)))
    assert not wrong, (f"in {len(wrong)} of 17 phases the host does not read the 0x8F that the controller wrote. "
                       f"(ns of phase, what the host reads): {wrong[:4]}")
