"""Verification tests for the SPI controller (examples/spi)."""
import os
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board
from devices.spi.device import Checker, Flash, Format, LIS3DH, Target, W25Q64 as W25Q64_TIMING

import spi as spi_mod

RTL = os.getenv("CHIP") == "rtl"
PINS = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "ui3"}
PIN_MAP = {"uio0": 0, "uio1": 1, "uio2": 2, "ui3": 3}

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def _build_board(mode=0, width=8, lsb=False, div=4, defines=None, noisy=False):
    board = Board()
    prog = spi_mod.add(
        board, cluster=0, threads=0, unit=0, group=0, pins=PINS,
        mode=mode, width=width, lsb=lsb, div=div, defines=defines,
    )
    src = {0: prog}
    if noisy:
        nprog = assemble(NOISY_ASM)
        for t in (1, 2, 3):
            board.thread(t, nprog, data={0: 0xA55A}, group=1)
            src[t] = nprog
    return board, src


@cocotb.test()
async def test_complete_use(dut):
    """Modes 0-3, widths 8-32 (including odd >16 and LSB), zero-gap bursts, and W25Q64 flash."""
    # 1. Modes 0..3 and word widths 8, 12, 16, 17, 24, 32 (MSB and LSB)
    cases = [
        (0, 8, False, 4, [0x96, 0x3C, 0xA5, 0x5A]),
        (1, 12, False, 4, [0xABC, 0x123, 0x555]),
        (2, 16, True, 4, [0xCAFE, 0xBEEF, 0x1357]),
        (3, 17, False, 8, [0x1A55A, 0x0BEEF, 0x15555]),
        (0, 24, False, 4, [0x123456, 0xABCDEF, 0x55AA33]),
        (3, 32, True, 4, [0xDEADBEEF, 0x12345678]),
    ]
    board, src = _build_board(mode=0, width=8, div=4)
    prog_words = len(src[0].words)
    luts = 6  # verified by quartet.fabric --report on spi.v
    print(
        f"RESOURCES spi: threads=1 line_units=1 luts={luts} "
        f"prog_words={prog_words} data_words=256 fastest_rate=15.0MHz(8b)/30.0MHz(16b)",
        flush=True,
    )

    for mode, width, lsb, div, tx in cases:
        board, src = _build_board(mode=mode, width=width, lsb=lsb, div=div)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=mode, width=width, lsb=lsb)
            initial = 0x5A5A5A5A & ((1 << width) - 1)
            target = Target(pins, Timebase(), fmt, delay=4, disable=3, initial=initial)
            checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
            chip.spawn(target.run())
            chip.spawn(checker.run())
            await delay(100)

            def host_tx(link):
                ctrl = spi_mod.Spi(link, mode=mode, width=width, lsb=lsb)
                return ctrl.transfer(tx)

            rx = await chip.host(host_tx)
            await delay(100)
            chip.report.clean()
            expected_rx = [initial] + tx[:-1]
            assert rx == expected_rx, f"mode={mode} w={width} lsb={lsb}: got {rx}, want {expected_rx}"
            assert checker.transactions == [list(zip(tx, expected_rx))]

    # 2. W25Q64: JEDEC ID, read erased, page program, read back (mode 0 and mode 3)
    for mode in (0, 3):
        board, src = _build_board(mode=mode, width=8, div=4)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=mode, width=8, lsb=False)
            flash = Flash(pins, Timebase(), fmt=fmt, delay=4, disable=3, program_ns=3_000, erase_ns=3_000)
            checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
            chip.spawn(flash.run())
            chip.spawn(checker.run())
            await delay(100)

            payload = bytes(range(0x10, 0x20))
            addr = 0x001230
            cross_addr = 0x0000FC
            cross_data = bytes(range(0xA0, 0xA8))

            def host_flash(link):
                f = spi_mod.W25Q64(spi_mod.Spi(link, mode=mode, width=8))
                ident = f.jedec_id()
                before = f.read(addr, len(payload))
                f.page_program(addr, payload)
                after = f.read(addr, len(payload))
                f.page_program(cross_addr, cross_data)
                cross_after = f.read(cross_addr, len(cross_data))
                cross_wrap = f.read(0x000000, 4)
                return ident, before, after, cross_after, cross_wrap

            ident, before, after, cross_after, cross_wrap = await chip.host(host_flash)
            await delay(100)
            chip.report.clean()
            assert ident == (0xEF, 0x40, 0x17), ident
            assert before == b"\xff" * len(payload), before
            assert after == payload, after
            assert cross_after == cross_data, cross_after
            assert cross_wrap == b"\xff" * 4, f"page_program wrapped into 0x000000: {cross_wrap!r}"


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """Slowest rate (DIV=4096), fastest rates (15 MHz 8b, 30 MHz 16b), and +-100 ppm / +-500 ppm."""
    # Fastest 16-bit burst: DIV=2 -> 30 MHz
    board, src = _build_board(mode=0, width=16, div=2)
    async with Chip(dut, PIN_MAP, ppm=100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=16)
        target = Target(pins, Timebase(ppm=-500, jitter_ns=0.5), fmt, delay=3, disable=3, initial=0x1234)
        checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        tx = [0xA55A, 0x5AA5, 0xF00F, 0x0FF0]
        rx = await chip.host(lambda link: spi_mod.Spi(link, width=16).transfer(tx))
        await delay(100)
        chip.report.clean()
        assert rx == [0x1234] + tx[:-1]

    # Fastest 8-bit burst: DIV=4 -> 15 MHz at -100 ppm chip / +500 ppm target
    board, src = _build_board(mode=3, width=8, div=4)
    async with Chip(dut, PIN_MAP, ppm=-100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        target = Target(pins, Timebase(ppm=500, jitter_ns=0.5), fmt, delay=3, disable=3, initial=0x55)
        checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        tx = [0x11, 0x22, 0x33, 0x44, 0x55]
        rx = await chip.host(lambda link: spi_mod.Spi(link, mode=3, width=8).transfer(tx))
        await delay(100)
        chip.report.clean()
        assert rx == [0x55] + tx[:-1]

    # What stops 8-bit burst above 15 MHz: DIV=3 (20 MHz = 24 clocks/byte < 28-clock loop) triggers ERR2 gap
    board, src = _build_board(mode=0, width=8, div=3)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        target = Target(pins, Timebase(), fmt, delay=3, disable=3, initial=0x55)
        chip.spawn(target.run())
        await delay(100)

        def try_too_fast(link):
            try:
                spi_mod.Spi(link, width=8).transfer([1, 2, 3, 4])
                return False
            except spi_mod.SpiError:
                return True

        assert await chip.host(try_too_fast), "expected ERR2 gap at DIV=3 for 8-bit burst"

    # Odd dual-half widths 17..31 at default div=4 (must not hang for 1 or 4 words)
    for w in (17, 19, 21, 23, 25, 27, 29, 31):
        board, src = _build_board(mode=0, width=w, div=4)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=0, width=w)
            mask = (1 << w) - 1
            init = 0x5A5A5A5A & mask
            target = Target(pins, Timebase(), fmt, delay=3, disable=3, initial=init)
            checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
            chip.spawn(target.run())
            chip.spawn(checker.run())
            await delay(100)
            tx1 = [0x12345678 & mask]
            tx4 = [(0x11111111 * (i + 1)) & mask for i in range(4)]

            def run_odd(link):
                ctrl = spi_mod.Spi(link, mode=0, width=w)
                return ctrl.transfer(tx1), ctrl.transfer(tx4)

            rx1, rx4 = await chip.host(run_odd)
            await delay(100)
            chip.report.clean()
            assert rx1 == [init], f"w={w} n=1: got {rx1}"
            assert rx4 == [init] + tx4[:-1], f"w={w} n=4: got {rx4}"

    # Slowest rate: DIV=4096 (reg 0) -> 14.65 kHz
    board, src = _build_board(mode=0, width=8, div=4096)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        target = Target(pins, Timebase(), fmt, delay=10, disable=10, initial=0x7E)
        checker = Checker(pins, chip.report, fmt, LIS3DH)
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        rx = await chip.host(lambda link: spi_mod.Spi(link, width=8).transfer([0xA5]))
        await delay(100)
        chip.report.clean()
        assert rx == [0x7E]


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Stuck MISO (no device) and stuck BUSY flash: host detects errors, never hangs, next transfer works."""
    board, src = _build_board(mode=0, width=8, div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
        # No target running -> MISO pulled high (0xFF) -> invalid JEDEC ID
        await delay(100)

        def check_no_device(link):
            f = spi_mod.W25Q64(spi_mod.Spi(link, mode=0, width=8))
            try:
                f.jedec_id()
                return False
            except spi_mod.SpiError:
                return True

        assert await chip.host(check_no_device)

        # Now attach a flash whose program takes 500 us (near typical 0.4 ms) -> timeout, then recovery
        fmt = Format(mode=0, width=8)
        flash = Flash(pins, Timebase(), fmt=fmt, delay=4, disable=3, program_ns=500_000, erase_ns=500_000)
        checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
        chip.spawn(flash.run())
        chip.spawn(checker.run())
        await delay(100)

        def check_busy_and_recover(link):
            f = spi_mod.W25Q64(spi_mod.Spi(link, mode=0, width=8))
            timed_out = False
            try:
                f.page_program(0x100, b"\x12\x34", timeout_s=0.0001)
            except spi_mod.SpiError:
                timed_out = True
            assert timed_out, "expected busy timeout"
            # Wait for flash to finish and verify the next transfer works cleanly
            f.wait_ready(timeout_s=0.005)
            assert f.jedec_id() == (0xEF, 0x40, 0x17)
            assert f.read(0x100, 2) == b"\x12\x34"
            # Sector erase with default timeout (0.5 s >= 400 ms datasheet max)
            f.sector_erase(0x000000)
            assert f.read(0x100, 2) == b"\xff\xff"
            # Stale HEV left set by an interrupted host call must not pollute the next transfer
            real_read = link.read_word
            def boom(c, a):
                raise KeyboardInterrupt
            link.read_word = boom
            try:
                f.jedec_id()
            except KeyboardInterrupt:
                pass
            link.read_word = real_read
            assert f.jedec_id() == (0xEF, 0x40, 0x17)

        await chip.host(check_busy_and_recover)
        await delay(100)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """Exact pin edge timing with all free threads saturating the bus in group 1 and continuous host reads."""
    async def capture(noisy):
        board, src = _build_board(mode=0, width=8, div=4, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=0, width=8)
            target = Target(pins, Timebase(), fmt, delay=4, disable=3, initial=0x5A)
            chip.spawn(target.run())

            async def record():
                t0 = None
                while True:
                    await First(pins[0].change(), pins[1].change(), pins[2].change())
                    t = get_sim_time("ps")
                    state = (pins[0].read(), pins[1].read(), pins[2].read())
                    if t0 is None:
                        if state[0] == 0:
                            t0 = t
                        else:
                            continue
                    dt = round((t - t0) / chip.period)
                    if edges and edges[-1][0] == dt:
                        edges[-1] = (dt, state)
                    else:
                        edges.append((dt, state))

            chip.spawn(record())
            await delay(200)
            tx = [(i * 37 + 0x5A) & 0xFF for i in range(64)]
            poll_addr = 0x100 if noisy else None
            rx = await chip.host(lambda link: spi_mod.Spi(link, width=8).transfer(tx, poll_addr=poll_addr))
            await delay(200)
            assert rx == [0x5A] + tx[:-1]
        return edges

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"edge timing shifted:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant (TXC_XOR=1 -> 7 bits instead of 8) is caught by the checker."""
    board, src = _build_board(mode=0, width=8, div=4, defines={"TXC_XOR": 1})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        target = Target(pins, Timebase(), fmt, delay=4, disable=3, initial=0x69)
        checker = Checker(pins, chip.report, fmt, W25Q64_TIMING)
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        await chip.host(lambda link: spi_mod.Spi(link, width=8).transfer([0x96]))
        await delay(100)
        chip.report.expect("WORD")
