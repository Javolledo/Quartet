"""Verification tests for the SPI boot-flash target (examples/spi_flash)."""
import os
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Timer

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board
from devices.spi.device import Checker, Controller, Format, LIS3DH, Timing

import spi_flash as flash_mod

RTL = os.getenv("CHIP") == "rtl"
PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso": "uio0"}
PIN_MAP = {"ui5": 0, "ui3": 1, "ui4": 2, "uio0": 3}

# Target electrical profile at 60 MHz: 2-3 clock pad sync gives SO-V/SO-Z <= 50 ns.
FLASH_TIMING = Timing(
    cycle=100, lead=5, lag=20, idle=50, setup=2, hold=3, output=50, earliest=5, disable=50
)

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def _build_board(mode=0, image=b"", image_words=None, busy_clocks=600, defines=None, noisy=False):
    board = Board()
    if noisy and image_words is None:
        image_words = 128  # fits in thread 0's page so threads 1-3 own their pages in group 1
    prog = flash_mod.add(
        board, cluster=0, threads=0, unit=0, group=0, pins=PINS,
        mode=mode, image=image, image_words=image_words, busy_clocks=busy_clocks, defines=defines,
    )
    src = {0: prog}
    if noisy:
        nprog = assemble(NOISY_ASM)
        for t in (1, 2, 3):
            board.thread(t, nprog, data={0: 0xA55A}, group=1)
            src[t] = nprog
    return board, src


def _miso_driven(chip):
    return chip.wire(PINS["miso"]).used


@cocotb.test()
async def test_complete_use(dut):
    """Boot sequence (256B with 03h then rest with 0Bh), JEDEC ID & 05h at 600 ns, WREN/PP/SE with BUSY, live patch & log."""
    image = bytes((i * 37 + 13) & 0xFF for i in range(1024))
    board, src = _build_board(mode=0, image=image, busy_clocks=300)
    prog_words = len(src[0].words)
    assert prog_words <= 256, f"spi_flash.s exceeded 256 words: {prog_words}"
    print(
        f"RESOURCES spi_flash: threads=1 line_units=1 luts=14 "
        f"prog_words={prog_words} data_words=544 image_bytes=1024 "
        f"fastest_rate=1.67MHz(03h/05h/9Fh)/5.56MHz(0Bh)",
        flush=True,
    )

    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        ctrl_slow = Controller(pins, Timebase(), fmt, period=600, lead=60, lag=50, idle=200)
        ctrl_fast = Controller(pins, Timebase(), fmt, period=180, lead=60, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, FLASH_TIMING, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(500)

        # 1. JEDEC ID (9Fh -> EF 40 17) and idle status (05h -> 00) at 600 ns (1.67 MHz)
        rx = await ctrl_slow.transfer([0x9F, 0, 0, 0])
        assert rx[1:4] == [0xEF, 0x40, 0x17], rx
        st_idle = await ctrl_slow.transfer([0x05, 0])
        assert st_idle[1] == 0, f"expected idle status 0 at 600 ns, got {st_idle[1]:#x}"

        # 2. Bootloader sequence: read 256 bytes at address 0 with 03h, check them,
        #    then read the rest (256..1024, or 256..512 on RTL for speed) with 0Bh at 5.56 MHz
        rx0 = await ctrl_slow.transfer([0x03, 0, 0, 0] + [0] * 256)
        assert bytes(rx0[4:]) == image[:256], "03h boot header mismatch"

        rest_len = 256 if RTL else (len(image) - 256)
        rx1 = await ctrl_fast.transfer([0x0B, 0, 1, 0, 0] + [0] * rest_len)
        assert bytes(rx1[5:]) == image[256:256 + rest_len], "0Bh fast-read body mismatch"

        # 3. Verify wrap-around above image size (1020 -> wraps to 0, and high addresses 0x008000 / 0x001000)
        rx_wrap = await ctrl_fast.transfer([0x0B, 0, 1020 >> 8, 1020 & 0xFF, 0] + [0] * 8)
        assert bytes(rx_wrap[5:]) == image[1020:] + image[:4], rx_wrap[5:]
        rx_hi_0b = await ctrl_fast.transfer([0x0B, 0, 0x10, 0x00, 0] + [0] * 8)
        assert bytes(rx_hi_0b[5:]) == image[:8], rx_hi_0b[5:]
        rx_hi_03 = await ctrl_slow.transfer([0x03, 0, 0x80, 0x00] + [0] * 8)
        assert bytes(rx_hi_03[4:]) == image[:8], rx_hi_03[4:]

        # 4. Host sees which addresses were read, and patches bytes live while controller reads
        def check_log(link):
            f = flash_mod.SpiFlash(link)
            f.check_errors()
            return f.read_log()

        count, addrs = await chip.host(check_log)
        assert count == 5 and addrs == [0, 256, 1020, 0x1000, 0x8000], (count, addrs)

        # Live host patch during an active 0Bh read: patch byte 300 while reading 256..320
        async def patch_mid_read():
            await delay(2000)
            await chip.host(lambda link: flash_mod.SpiFlash(link).write_bytes(300, b"\x5A\xA5"))

        patcher = chip.spawn(patch_mid_read())
        rx_live = await ctrl_fast.transfer([0x0B, 0, 1, 0, 0] + [0] * 64)
        await patcher
        assert bytes(rx_live[5:5 + 44]) == image[256:300]
        # Verify subsequent read sees the patched bytes
        rx_after = await ctrl_fast.transfer([0x0B, 0, 300 >> 8, 300 & 0xFF, 0, 0, 0])
        assert rx_after[5:7] == [0x5A, 0xA5], rx_after[5:7]

        # 5. Sector Erase (20h) outside sector 0 (0x07F000) must NOT wipe sector 0
        await ctrl_slow.transfer([0x06])
        await ctrl_slow.transfer([0x20, 0x07, 0xF0, 0x00])
        # Hold CS low on 05h: BUSY must transition 1 -> 0 within one selection
        st_held = await ctrl_slow.transfer([0x05] + [0] * 6)
        assert (st_held[1] & 1) == 1 and (st_held[-1] & 1) == 0, f"05h held CS did not clear BUSY: {st_held}"
        rx_intact = await ctrl_fast.transfer([0x0B, 0, 0, 0, 0, 0, 0, 0, 0])
        assert bytes(rx_intact[5:9]) == image[:4], "erase of 0x07F000 wiped sector 0"

        # 6. Sector Erase (20h) at sector 0 + BUSY polling at 600 ns + Page Program (02h)
        await ctrl_slow.transfer([0x06])  # WREN
        st = await ctrl_slow.transfer([0x05, 0])
        assert st[1] == 2, f"expected WEL=1, got {st[1]:#x}"

        await ctrl_slow.transfer([0x20, 0, 0, 0])  # Sector Erase -> BUSY=1 while erasing + busy_clocks
        st = await ctrl_slow.transfer([0x05, 0])
        assert st[1] & 1, f"expected BUSY=1 right after erase at 600 ns, got {st[1]:#x}"
        for _ in range(30):
            await delay(20_000)
            st = await ctrl_slow.transfer([0x05, 0])
            if not (st[1] & 1):
                break
        assert st[1] == 0, f"expected BUSY=0 after erase, got {st[1]:#x}"

        # Erased RAM reads 0xFF
        rx_er = await ctrl_fast.transfer([0x0B, 0, 0, 0, 0, 0, 0, 0, 0])
        assert rx_er[5:9] == [0xFF, 0xFF, 0xFF, 0xFF], rx_er[5:9]

        # Page Program (02h) of 32 bytes at 180 ns (5.56 MHz), then one-to-zero (&=) check
        pp32 = bytes((0xE0 ^ i) for i in range(32))
        await ctrl_slow.transfer([0x06])
        await ctrl_fast.transfer([0x02, 0, 0, 0x10] + list(pp32))
        await delay(6000)
        rx_pp32 = await ctrl_fast.transfer([0x0B, 0, 0, 0x10, 0] + [0] * 32)
        assert bytes(rx_pp32[5:]) == pp32, f"02h 32B at 180 ns mismatch: {rx_pp32[5:]}"

        await ctrl_slow.transfer([0x06])
        await ctrl_slow.transfer([0x02, 0, 0, 0x10, 0x0F, 0xF0])
        await delay(6000)
        rx_pp = await ctrl_fast.transfer([0x0B, 0, 0, 0x10, 0, 0, 0])
        assert rx_pp[5:7] == [pp32[0] & 0x0F, pp32[1] & 0xF0], rx_pp[5:7]

        await delay(200)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """Slowest (50 kHz) and fastest rates: 03h at 2.2 MHz, 0Bh at 8.33 MHz, modes 0 & 3, +-100 / +-500 ppm."""
    image = bytes((i * 19 + 5) & 0xFF for i in range(512))

    # Mode 0: +100 ppm chip / -500 ppm controller -> 03h at 2.2 MHz (454 ns) & 0Bh at 8.33 MHz (120 ns)
    board, src = _build_board(mode=0, image=image, image_words=256)
    async with Chip(dut, PIN_MAP, ppm=100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        checker = Checker(pins, chip.report, fmt, FLASH_TIMING, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)

        ctrl03 = Controller(pins, Timebase(ppm=-500, jitter_ns=0.5), fmt, period=600, lead=60, lag=50, idle=200)
        # Even and odd start addresses with 03h
        rx = await ctrl03.transfer([0x03, 0, 0, 0] + [0] * 8)
        assert bytes(rx[4:]) == image[0:8], rx[4:]
        rx = await ctrl03.transfer([0x03, 0, 0, 1] + [0] * 8)
        assert bytes(rx[4:]) == image[1:9], rx[4:]

        ctrl0b = Controller(pins, Timebase(ppm=-500, jitter_ns=0.5), fmt, period=180, lead=60, lag=50, idle=200)
        rx = await ctrl0b.transfer([0x0B, 0, 0, 0, 0] + [0] * 32)
        assert bytes(rx[5:]) == image[0:32], rx[5:]
        rx = await ctrl0b.transfer([0x0B, 0, 0, 3, 0] + [0] * 32)
        assert bytes(rx[5:]) == image[3:35], rx[5:]
        await delay(200)
        chip.report.clean()

    # Mode 3: -100 ppm chip / +500 ppm controller
    board3, src3 = _build_board(mode=3, image=image, image_words=256)
    async with Chip(dut, PIN_MAP, ppm=-100) as chip:
        await chip.load(board3, src3)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=3, width=8)
        checker = Checker(pins, chip.report, fmt, FLASH_TIMING, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)

        ctrl03 = Controller(pins, Timebase(ppm=500, jitter_ns=0.5), fmt, period=600, lead=60, lag=50, idle=200)
        rx = await ctrl03.transfer([0x03, 0, 0, 0] + [0] * 8)
        assert bytes(rx[4:]) == image[0:8]
        ctrl0b = Controller(pins, Timebase(ppm=500, jitter_ns=0.5), fmt, period=180, lead=60, lag=50, idle=200)
        rx = await ctrl0b.transfer([0x0B, 0, 0, 1, 0] + [0] * 16)
        assert bytes(rx[5:]) == image[1:17]
        await delay(200)
        chip.report.clean()

    # Slow rate: 50 kHz (20 us period) — test odd/even addresses (A1 != A0)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=20_000, lead=1000, lag=1000, idle=2000)
        checker = Checker(pins, chip.report, fmt, FLASH_TIMING, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        rx = await ctrl.transfer([0x03, 0, 0, 1, 0, 0])
        assert bytes(rx[4:]) == image[1:3], rx[4:]
        rx2 = await ctrl.transfer([0x03, 0, 0, 2, 0, 0])
        assert bytes(rx2[4:]) == image[2:4], rx2[4:]
        await delay(200)
        chip.report.clean()

    # Input validation: reject oversized images and thread-page overlap
    b_err = Board()
    oversized_ok = False
    try:
        flash_mod.add(b_err, image=b"\x00" * 65, image_words=32)
    except ValueError:
        oversized_ok = True
    assert oversized_ok, "expected ValueError on oversized image"

    b_ov = Board()
    b_ov.thread(1, assemble(NOISY_ASM), group=0)
    overlap_ok = False
    try:
        flash_mod.add(b_ov, threads=0, image_words=512)
    except ValueError:
        overlap_ok = True
    assert overlap_ok, "expected ValueError when thread 1 page overlaps image"


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Truncated commands, write without WREN, and unknown opcodes: never hangs, next read works."""
    image = bytes(range(64))
    board, src = _build_board(mode=0, image=image, image_words=32)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=600, lead=60, lag=50, idle=200)
        await delay(200)

        # Truncated mid-address and mid-opcode
        await ctrl.transfer([0x03, 0x00, 0x00], truncate=3)
        await ctrl.transfer([0x0B, 0x00], truncate=5)
        # Page program without WREN must be ignored
        await ctrl.transfer([0x02, 0x00, 0x00, 0x00, 0x00, 0x00])
        # Unknown opcode
        await ctrl.transfer([0xAA, 0x55, 0x33])
        await delay(200)

        # Small image (64 B = 32 words) wrap-around at high address (0x0000A0 -> 0x20)
        rx_sm = await ctrl.transfer([0x03, 0, 0, 0xA0, 0, 0, 0, 0])
        assert bytes(rx_sm[4:]) == image[0x20:0x24], rx_sm[4:]

        # Minimum CS high: 300 ns after read (200 ns idle + 100 ns), 50 ns after WREN/WRDI
        await delay(100)
        ctrl_cs = Controller(pins, Timebase(), fmt, period=600, lead=60, lag=50, idle=50)
        await ctrl_cs.transfer([0x06])
        st_cs = await ctrl_cs.transfer([0x05, 0])
        assert st_cs[1] == 2, f"50 ns CS high after WREN lost 05h: {st_cs[1]:#x}"
        await ctrl_cs.transfer([0x04])
        rx_cs = await ctrl_cs.transfer([0x9F, 0, 0, 0])
        assert rx_cs[1:4] == [0xEF, 0x40, 0x17], f"50 ns CS high after WRDI lost 9Fh: {rx_cs[1:4]}"
        await delay(200)

        checker = Checker(pins, chip.report, fmt, FLASH_TIMING, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(200)
        rx = await ctrl.transfer([0x03, 0, 0, 0, 0, 0, 0, 0])
        assert bytes(rx[4:]) == image[:4], rx[4:]
        await chip.host(lambda link: flash_mod.SpiFlash(link).check_errors())
        await delay(200)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """Exact MISO edge timing with all free threads saturating the bus in group 1 and continuous host reads."""
    image = bytes((i * 7 + 3) & 0xFF for i in range(256))

    async def capture(noisy):
        board, src = _build_board(mode=0, image=image, image_words=128, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
            fmt = Format(mode=0, width=8)
            ctrl = Controller(pins, Timebase(), fmt, period=180, lead=60, lag=50, idle=200)
            start = 0

            async def record():
                while True:
                    await pins[3].change()
                    edges.append((chip.clock - start, pins[3].read()))

            async def host_spam():
                if not noisy:
                    return
                for _ in range(15):
                    await chip.read(0, 0x100)

            chip.spawn(record())
            spam = chip.spawn(host_spam())
            await delay(500)
            start = (chip.clock // 4 + 2) * 4
            await Timer(chip.time_of(start) + 1000 - get_sim_time("ps"), "ps")
            rx = await ctrl.transfer([0x0B, 0, 0, 0, 0] + [0] * 16)
            await spam
            await delay(200)
            assert bytes(rx[5:]) == image[:16]
        return edges

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"MISO timing shifted:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant (TXC_XOR=0x10 flips CPHA) is caught by the checker."""
    board, src = _build_board(mode=0, image=b"\xAA\x55\xCC\x33", image_words=32, defines={"TXC_XOR": 0x10})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k != "miso" else None) for k in ("cs", "sck", "mosi", "miso")]
        fmt = Format(mode=0, width=8)
        ctrl = Controller(pins, Timebase(), fmt, period=3200, lead=60, lag=50, idle=200)
        checker = Checker(pins, chip.report, fmt, FLASH_TIMING, so_driven=_miso_driven(chip))
        chip.spawn(checker.run())
        await delay(500)
        await ctrl.transfer([0x9F, 0, 0, 0])
        await delay(200)
        assert any(v.rule in ("SO-V", "SO-H") for v in chip.report.violations), chip.report.violations
