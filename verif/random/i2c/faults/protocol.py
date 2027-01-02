"""The smallest case of each fault that the random sessions of the I2C controller found. A test here fails while its
fault is there.

    COCOTB_TEST_FILTER=two_repeated_starts .venv/bin/python -B verif/bench/run.py verif/random/i2c/faults
"""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "examples/i2c"))
import i2c as lib                                   # noqa: E402
from bench import Chip                              # noqa: E402
from common import delay                            # noqa: E402
from devices.i2c import device                      # noqa: E402
from quartet.board import Board                     # noqa: E402

SDA, SCL = "uio0", "uio1"
MODE = {100_000: "standard", 400_000: "fast", 1_000_000: "fast_plus"}


class Together(device.I2cController):
    """Another controller, which starts when it sees the START of the chip."""

    async def _start(self):
        await self.sda.wait_level(0)
        self.bus.sync()
        await self._hold_start()


async def both_read(dut, speed, address, theirs):
    """The chip and another controller start together. Both write the register number 3 and read after a repeated
    START: the chip two bytes, the other one `theirs` bytes. Returns what is wrong, as text."""
    async with Chip(dut, {SDA: 0, SCL: 1}) as chip:
        for name in (SDA, SCL):
            chip.pull(name, rise_ns=0)
        sensor = device.I2cRegisterSensor(chip.wire(SDA, 0), chip.wire(SCL, 0), address, mode=MODE[speed],
                                          registers={3: 0x96, 4: 0x0F, 5: 0x3C})
        checker = device.I2cChecker(chip.wire(SDA), chip.wire(SCL), chip.report, mode=MODE[speed])
        other = Together(chip.wire(SDA, 2), chip.wire(SCL, 2), MODE[speed])
        chip.spawn(sensor.run())
        chip.spawn(checker.run())
        board = Board()
        lib.add(board, speed=speed, free_us=8)
        await chip.load(board)
        i2c = await chip.host(lambda link: lib.I2cController(link, patience=20))
        task = chip.spawn(other.transfer(address, [3], theirs))
        try:
            got = await chip.host(lambda link: i2c.transfer(address, [3], read=2))
        except lib.I2cError as error:
            got = error
        result = await task
        other.idle()
        await delay(20_000)
        heads = {segment.head for transaction in checker.transactions for segment in transaction}
        wrong = []
        if got != b"\x96\x0f":
            wrong.append(f"the host got {got!r}")
        if heads - {address << 1, address << 1 | 1}:
            wrong.append("the wire had the first bytes " + " ".join(
                "none" if head is None else f"{head:02X}" for head in sorted(heads, key=lambda head: head or 0)))
        wrong.append(f"lost = {i2c.lost}")
        if result.arbitration_lost:
            wrong.append("the other controller lost")
        elif bytes(result.data) != b"\x96\x0f\x3c"[:theirs]:
            wrong.append(f"the other controller read {bytes(result.data).hex()}")
        if chip.report.violations:
            wrong.append(chip.report.violations[0].rule)
        return "; ".join(wrong) if len(wrong) > 1 else ""


@cocotb.test()
async def two_repeated_starts(dut):
    """Two controllers write the same register number to the same sensor and read it back, as two hosts that poll one
    sensor do. Both make the repeated START in the same place, which UM10204 3.1.8 allows: the transfer goes on for
    both, and the first bit that differs decides. Here the other controller reads one byte more, so it must win, and
    the chip must come after it with lost = 1. With the same length for both, both must read the same bytes."""
    bad, cases = [], 0
    for speed in (100_000, 400_000, 1_000_000):
        for address in (0x48, 0x24):
            for theirs in (2, 3):
                cases += 1
                wrong = await both_read(dut, speed, address, theirs)
                print(f"{speed} bit/s, address 0x{address:02X}, the other reads {theirs}: {wrong or 'good'}", flush=True)
                if wrong:
                    bad.append((speed, hex(address), theirs, wrong))
    assert not bad, f"{len(bad)} of {cases} cases are wrong; the first: {bad[0]}"


async def data_decides(dut, speed, mode):
    """The chip at `speed` and another controller at the highest rate of the mode start together. Both write register
    9 of the same sensor: the chip 0xFF, the other one 0x00, so the other one must win at the first data bit and the
    chip must come after it. Returns what is wrong, as text."""
    async with Chip(dut, {SDA: 0, SCL: 1}) as chip:
        for name in (SDA, SCL):
            chip.pull(name, rise_ns=0)
        sensor = device.I2cRegisterSensor(chip.wire(SDA, 0), chip.wire(SCL, 0), 0x44, mode=mode)
        checker = device.I2cChecker(chip.wire(SDA), chip.wire(SCL), chip.report, mode=mode)
        other = Together(chip.wire(SDA, 2), chip.wire(SCL, 2), mode)
        chip.spawn(sensor.run())
        chip.spawn(checker.run())
        board = Board()
        lib.add(board, speed=speed, free_us=8)
        await chip.load(board)
        i2c = await chip.host(lambda link: lib.I2cController(link, patience=20))
        task = chip.spawn(other.transfer(0x44, [9, 0x00]))
        try:
            got = await chip.host(lambda link: i2c.transfer(0x44, [9, 0xFF]))
        except lib.I2cError as error:
            got = error
        result = await task
        other.idle()
        await delay(20_000)
        seen = [[(segment.head, bytes(segment.data)) for segment in transaction] for transaction in checker.transactions]
        wrong = []
        if got != b"":
            wrong.append(f"the host got {got!r}")
        if result.arbitration_lost:
            wrong.append("the other controller lost")
        if seen != [[(0x88, b"\x09\x00")], [(0x88, b"\x09\xff")]]:
            wrong.append("the wire had " + ", ".join(
                " + ".join("none" if head is None else f"{head:02X}:{data.hex()}" for head, data in transaction)
                for transaction in seen))
        if sensor.registers[9] != 0xFF:
            wrong.append(f"register 9 holds 0x{sensor.registers[9]:02X}")
        if chip.report.violations:
            wrong.append(chip.report.violations[0].rule)
        return "; ".join(wrong) + f"; lost = {i2c.lost}" if wrong else ""


@cocotb.test()
async def slower_than_the_other_controller(dut):
    """Two controllers start together, and the other one runs at the highest rate of the mode. UM10204 3.1.7: the
    clock of the two is low for as long as the slower one wants and high for as long as the faster one wants, so the
    chip has to follow every falling edge of SCL. Set to a lower rate, it sleeps through most of its own high time
    and misses whole clocks of the other one."""
    bad, cases = [], 0
    for mode, speeds in (("standard", (100_000, 80_000, 50_000, 30_000)), ("fast", (400_000, 300_000, 200_000, 125_000)),
                         ("fast_plus", (1_000_000, 700_000, 500_000))):
        for speed in speeds:
            cases += 1
            wrong = await data_decides(dut, speed, mode)
            print(f"{mode}, the chip at {speed} bit/s: {wrong or 'good'}", flush=True)
            if wrong:
                bad.append((mode, speed, wrong))
    assert not bad, f"{len(bad)} of {cases} cases are wrong; the first: {bad[0]}"
