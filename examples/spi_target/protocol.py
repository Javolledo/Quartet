"""Verification tests for the fast SPI register-sensor target (examples/spi_target)."""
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
    src = target_mod.add(
        board, cluster=0, threads=(0, 1), unit=0, group=0, pins=PINS, mode=mode, defines=defines
    )
    if noisy:
        nprog = assemble(NOISY_ASM)
        for t in (2, 3):
            board.thread(t, nprog, data={0: 0xA55A}, group=1)
            src[t] = nprog
    return board, src


def _miso_driven(chip):
    return chip.wire(PINS["miso"]).used


@cocotb.test()
async def test_complete_use(dut):
    """Modes 0 and 3 at 1.67 MHz: WHO_AM_I, even/odd reads, burst writes, read-only 0x0F, wrap."""
    board, src = _build_board(mode=3)
    prog_words = len(src[0].words) + len(src[1].words)
    print(
        f"RESOURCES spi_target: threads=2 line_units=1 luts=12 "
        f"prog_words={prog_words} data_words=261 fastest_rate=1.67MHz",
        flush=True,
    )

    for mode in (0, 3):
        board, src = _build_board(mode=mode)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=mode, width=8)
            ctrl = Controller(pins, Timebase(), fmt, period=600, lead=60, lag=50, idle=200)
            checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
            chip.spawn(checker.run())
            await delay(200)

            # Read WHO_AM_I (odd addr 0x0F -> 0x33) and CTRL_REG1 (even addr 0x20 -> 0x07)
            rx = await ctrl.transfer([0x8F, 0x00])
            assert rx[1] == 0x33, f"mode {mode}: WHO_AM_I got {rx[1]:#x}"
            rx = await ctrl.transfer([0xA0, 0x00])
            assert rx[1] == 0x07, f"mode {mode}: CTRL_REG1 got {rx[1]:#x}"

            # Attempt to overwrite read-only WHO_AM_I (0x0F), verify unchanged
            await ctrl.transfer([0x0F, 0xAA])
            rx = await ctrl.transfer([0x8F, 0x00])
            assert rx[1] == 0x33, f"mode {mode}: WHO_AM_I overwritten to {rx[1]:#x}"

            # Auto-increment burst write across wrap boundary (0x3E, 0x3F, 0x00, 0x01)
            await ctrl.transfer([0x40 | 0x3E, 0x52, 0x97, 0xA1, 0xB2])
            await delay(2000)

            def host_check(link):
                s = target_mod.SpiSensor(link)
                s.check_errors()
                return [s.read_reg(a) for a in (0x3E, 0x3F, 0x00, 0x01)], s.transactions()

            vals, count = await chip.host(host_check)
            assert vals == [0x52, 0x97, 0xA1, 0xB2], vals
            assert count == 5, count

            # Auto-increment burst read back across wrap boundary (even start & odd start)
            rx = await ctrl.transfer([0xC0 | 0x3E, 0, 0, 0, 0])
            assert rx[1:] == [0x52, 0x97, 0xA1, 0xB2], rx
            rx = await ctrl.transfer([0xC0 | 0x3F, 0, 0, 0])
            assert rx[1:] == [0x97, 0xA1, 0xB2], rx

            # Host updates an odd register and controller reads it
            await chip.host(lambda link: target_mod.SpiSensor(link).write_reg(0x21, 0x5C))
            rx = await ctrl.transfer([0x80 | 0x21, 0x00])
            assert rx[1] == 0x5C, rx

            await delay(200)
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """SCK sweep 50 kHz..1.67 MHz with chip-clock phase sweep (A1!=A0), modes 0 & 3, +-100 / +-500 ppm."""
    # Fastest: 1.67 MHz (600 ns) in mode 3 (+100 ppm chip / -500 ppm controller)
    board, src = _build_board(mode=3)
    async with Chip(dut, PIN_MAP, ppm=100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        ctrl = Controller(pins, Timebase(ppm=-500, jitter_ns=0.5), fmt, period=600, lead=50, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        await ctrl.transfer([0x40 | 0x10, 0x11, 0x22, 0x33])
        rx = await ctrl.transfer([0xC0 | 0x10, 0, 0, 0])
        assert rx[1:] == [0x11, 0x22, 0x33], rx
        rx = await ctrl.transfer([0xC0 | 0x11, 0, 0])
        assert rx[1:] == [0x22, 0x33], rx
        await delay(200)
        chip.report.clean()

    # Mode 0 at 1.67 MHz with -100 ppm chip / +500 ppm controller
    board, src = _build_board(mode=0)
    async with Chip(dut, PIN_MAP, ppm=-100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        ctrl = Controller(pins, Timebase(ppm=500, jitter_ns=0.5), fmt, period=600, lead=50, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        rx = await ctrl.transfer([0x8F, 0x00])
        assert rx[1] == 0x33, rx
        rx = await ctrl.transfer([0xA0, 0x00])
        assert rx[1] == 0x07, rx
        await delay(200)
        chip.report.clean()

    # Frequency and chip-clock phase sweep: 50 kHz..1.67 MHz, A1!=A0 addresses (0x21 odd, 0x22 even)
    board, src = _build_board(mode=0)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        for idx, period in enumerate((20_000, 10_000, 4_000, 2_000, 1_000, 667, 600)):
            # Sweep sub-clock (0, 4, 8, 12 ns) and thread-slot (0, 17, 33, 50 ns) phases
            for phase in (0, 4, 8, 12, 17, 33, 50):
                await delay(phase)
                ctrl = Controller(pins, Timebase(), fmt, period=period, lead=60, lag=50, idle=200)
                v_odd = (0x31 + idx * 7 + phase) & 0xFF
                v_even = (0xA4 + idx * 5 + phase) & 0xFF
                await ctrl.transfer([0x21, v_odd])   # A1=0, A0=1
                await ctrl.transfer([0x22, v_even])  # A1=1, A0=0
                rx_odd = await ctrl.transfer([0x80 | 0x21, 0x00])
                rx_even = await ctrl.transfer([0x80 | 0x22, 0x00])
                assert rx_odd[1] == v_odd, f"period={period}ns phase={phase}ns odd: {rx_odd[1]:#x} != {v_odd:#x}"
                assert rx_even[1] == v_even, f"period={period}ns phase={phase}ns even: {rx_even[1]:#x} != {v_even:#x}"
        await delay(200)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Truncated controller transfers (drops CS mid-byte): target recovers cleanly on next transfer."""
    board, src = _build_board(mode=3)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=600, lead=50, lag=50, idle=200)
        await delay(200)

        await ctrl.transfer([0x8F, 0x00], truncate=3)
        await ctrl.transfer([0x8F], truncate=5)
        await delay(200)

        # Short CS high (50 ns) after 1-byte commands and 7-bit truncated commands at 1.67 MHz
        ctrl_short = Controller(pins, Timebase(), fmt, period=600, lead=50, lag=50, idle=50)
        await ctrl_short.transfer([0x20, 0xA5])  # seed reg 0x20 = 0xA5
        # 1-byte read command then immediate read of WHO_AM_I (0x0F -> 0x33)
        await ctrl_short.transfer([0xA0])
        rx = await ctrl_short.transfer([0x8F, 0x00])
        assert rx[1] == 0x33, f"after 1-byte read with 50 ns CS high: got {rx[1]:#x}"
        # 1-byte write command then immediate read of 0x20 (must not overwrite 0x20 with 0)
        await ctrl_short.transfer([0x20])
        rx = await ctrl_short.transfer([0xA0, 0x00])
        assert rx[1] == 0xA5, f"after 1-byte write with 50 ns CS high: got {rx[1]:#x}"
        # 7-bit truncated read command then immediate read of WHO_AM_I
        await ctrl_short.transfer([0xA0], truncate=7)
        rx = await ctrl_short.transfer([0x8F, 0x00])
        assert rx[1] == 0x33, f"after 7-bit read with 50 ns CS high: got {rx[1]:#x}"
        # 7-bit truncated write command then immediate read of 0x20
        await ctrl_short.transfer([0x20], truncate=7)
        rx = await ctrl_short.transfer([0xA0, 0x00])
        assert rx[1] == 0xA5, f"after 7-bit write with 50 ns CS high: got {rx[1]:#x}"
        await delay(200)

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
            ctrl = Controller(pins, Timebase(), fmt, period=600, lead=50, lag=50, idle=200)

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
                    await chip.read(0, 0x200)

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
        ctrl = Controller(pins, Timebase(), fmt, period=600, lead=50, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, LIS3DH, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        await ctrl.transfer([0x8F, 0x00])
        await delay(200)
        assert any(v.rule in ("SO-V", "SO-H") for v in chip.report.violations), chip.report.violations
