"""Verification tests for the SPI register-sensor target (examples/spi_target)."""
import os
import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board
from devices.spi.device import Checker, Controller, Format, LIS3DH

import spi_target as target_mod

RTL = os.getenv("CHIP") == "rtl"
PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
PIN_MAP = {"ui5": 0, "ui3": 1, "ui4": 2, "uio0": 3}

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def _build_board(mode=3, defines=None, noisy=False):
    board = Board()
    prog = target_mod.add(board, cluster=0, threads=0, unit=0, group=0, pins=PINS, mode=mode, defines=defines)
    src = {0: prog}
    if noisy:
        nprog = assemble(NOISY_ASM)
        for t in (1, 2, 3):
            board.thread(t, nprog, data={0: 0xA55A}, group=1)
            src[t] = nprog
    return board, src


def _miso_driven(chip):
    # Pass the signal handle directly so Checker wakes on ValueChange(used).
    return chip.wire(PINS["miso"]).used


@cocotb.test()
async def test_complete_use(dut):
    """Modes 0 and 3: WHO_AM_I, single/burst writes, read-only 0x0F, auto-increment & wrap."""
    board, src = _build_board(mode=3)
    prog_words = len(src[0].words)
    print(
        f"RESOURCES spi_target: threads=1 line_units=1 luts=7 "
        f"prog_words={prog_words} data_words=66 fastest_rate=1.2MHz",
        flush=True,
    )

    for mode in (0, 3):
        board, src = _build_board(mode=mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=mode, width=8)
            ctrl = Controller(pins, Timebase(), fmt, period=900, lead=100, lag=100, idle=200)
            checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
            chip.spawn(checker.run())
            await delay(200)

            # Read WHO_AM_I (0x0F -> 0x33)
            rx = await ctrl.transfer([0x8F, 0x00])
            assert rx[1] == 0x33, f"mode {mode}: WHO_AM_I got {rx[1]:#x}"

            # Attempt to overwrite read-only WHO_AM_I (0x0F), verify unchanged
            await ctrl.transfer([0x0F, 0xAA])
            rx = await ctrl.transfer([0x8F, 0x00])
            assert rx[1] == 0x33, f"mode {mode}: WHO_AM_I overwritten to {rx[1]:#x}"

            # Auto-increment burst write across wrap boundary (0x3E, 0x3F, 0x00, 0x01)
            await ctrl.transfer([0x40 | 0x3E, 0x52, 0x97, 0xA1, 0xB2])
            await delay(2000)

            # Host reads registers via SpiSensor
            def host_check(link):
                s = target_mod.SpiSensor(link)
                s.check_errors()
                return [s.read_reg(a) for a in (0x3E, 0x3F, 0x00, 0x01)], s.transactions()

            vals, count = await chip.host(host_check)
            assert vals == [0x52, 0x97, 0xA1, 0xB2], vals
            assert count == 4, count

            # Auto-increment burst read back across wrap boundary
            rx = await ctrl.transfer([0xC0 | 0x3E, 0, 0, 0, 0])
            assert rx[1:] == [0x52, 0x97, 0xA1, 0xB2], rx

            # Host updates a register and controller reads it
            await chip.host(lambda link: target_mod.SpiSensor(link).write_reg(0x21, 0x5C))
            rx = await ctrl.transfer([0x80 | 0x21, 0x00])
            assert rx[1] == 0x5C, rx

            await delay(200)
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """Slowest rate (50 kHz), fastest rate (1.2 MHz, 833 ns period), +-100 ppm chip / +-500 ppm controller."""
    # Fastest rate: 1.2 MHz (period 834 ns = 50 clocks at 60 MHz), +100 ppm chip / -500 ppm controller
    board, src = _build_board(mode=3)
    async with Chip(dut, PIN_MAP, ppm=100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        ctrl = Controller(pins, Timebase(ppm=-500, jitter_ns=1.0), fmt, period=834, lead=50, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        await ctrl.transfer([0x40 | 0x10, 0x11, 0x22, 0x33])
        rx = await ctrl.transfer([0xC0 | 0x10, 0, 0, 0])
        assert rx[1:] == [0x11, 0x22, 0x33], rx
        await delay(200)
        chip.report.clean()

    # Mode 0 at 1.2 MHz with -100 ppm chip / +500 ppm controller
    board, src = _build_board(mode=0)
    async with Chip(dut, PIN_MAP, ppm=-100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        ctrl = Controller(pins, Timebase(ppm=500, jitter_ns=1.0), fmt, period=834, lead=50, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        rx = await ctrl.transfer([0x8F, 0x00])
        assert rx[1] == 0x33, rx
        await delay(200)
        chip.report.clean()

    # Slow rate: 50 kHz (20 us period)
    board, src = _build_board(mode=3)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=20_000, lead=1000, lag=1000, idle=2000)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        rx = await ctrl.transfer([0x8F, 0x00])
        assert rx[1] == 0x33, rx
        await delay(200)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Truncated controller transfer (drops CS mid-byte): target recovers cleanly on next transfer."""
    board, src = _build_board(mode=3)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=1000, lead=100, lag=100, idle=200)
        await delay(200)

        # Truncated transfer: drop last 3 clocks of a 2-byte read
        await ctrl.transfer([0x8F, 0x00], truncate=3)
        # Truncated mid-command: drop 5 clocks of a 1-byte command
        await ctrl.transfer([0x8F], truncate=5)
        await delay(200)

        # Next normal transfer must succeed cleanly with checker active
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        rx = await ctrl.transfer([0x8F, 0x00])
        assert rx[1] == 0x33, f"recovery failed: got {rx[1]:#x}"
        await chip.host(lambda link: target_mod.SpiSensor(link).check_errors())
        await delay(200)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """Exact MISO edge timing with all free threads saturating the bus in group 1 and continuous host reads."""
    async def capture(noisy):
        board, src = _build_board(mode=3, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=3, width=8)
            ctrl = Controller(pins, Timebase(), fmt, period=1000, lead=100, lag=100, idle=200)

            async def record():
                t0 = None
                while True:
                    await pins[3].change()
                    t = get_sim_time("ps")
                    if t0 is None:
                        t0 = t
                    edges.append((t - t0, pins[3].read()))

            async def host_spam():
                if not noisy:
                    return
                for _ in range(15):
                    await chip.read(0, 0x100)

            chip.spawn(record())
            spam = chip.spawn(host_spam())
            await delay(200)
            rx = await ctrl.transfer([0xC0 | 0x0F, 0x00, 0x00])
            await spam
            await delay(200)
            assert rx[1] == 0x33, rx
        return edges

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"MISO timing shifted:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant (TXC_XOR=0x10 flips CPHA) is caught by the checker."""
    board, src = _build_board(mode=3, defines={"TXC_XOR": 0x10})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=1000, lead=100, lag=100, idle=200)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        await ctrl.transfer([0x8F, 0x00])
        await delay(200)
        assert any(v.rule in ("SO-V", "SO-H") for v in chip.report.violations), chip.report.violations
