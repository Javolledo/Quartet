"""Verification tests for the JTAG controller (examples/jtag)."""
import os
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board
from devices.jtag.device import Checker, Tap, Timing

import jtag as jtag_mod

RTL = os.getenv("CHIP") == "rtl"
PINS = {"tck": "uio0", "tms": "uio1", "tdi": "uio2", "tdo": "ui3"}
PIN_MAP = {"uio0": 0, "uio1": 1, "uio2": 2, "ui3": 3}

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def _build_board(div=4, defines=None, noisy=False):
    board = Board()
    prog = jtag_mod.add(board, cluster=0, threads=0, unit=0, group=0, pins=PINS, div=div, defines=defines)
    src = {0: prog}
    if noisy:
        nprog = assemble(NOISY_ASM)
        for t in (1, 2, 3):
            board.thread(t, nprog, data={0: 0xA55A}, group=1)
            src[t] = nprog
    return board, src


@cocotb.test()
async def test_complete_use(dut):
    """Single TAP and two-device chain: IDCODE, arbitrary-length IR/DR scans, mixed BYPASS/IDCODE."""
    board, src = _build_board(div=4)
    prog_words = len(src[0].words)
    print(
        f"RESOURCES jtag: threads=1 line_units=1 luts=7 "
        f"prog_words={prog_words} data_words=256 fastest_rate=15.0MHz",
        flush=True,
    )

    # 1. Single TAP: IDCODE, IR=DATA, 8-bit DR write/readback, 0-bit and 1-bit BYPASS
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
        tap = Tap(pins, Timebase(), idcode=0x12345001, ir_width=4, data_width=8, delay=9)
        checker = Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used)
        chip.spawn(tap.run())
        chip.spawn(checker.run())
        await delay(100)

        def host_single(link):
            j = jtag_mod.Jtag(link)
            ids = j.read_idcodes(1)
            ir_out = j.scan_ir(Tap.DATA, 4)
            j.scan_dr(0xA5, 8)
            dr_back = j.scan_dr(0x3C, 8)
            j.scan_ir(0xF, 4)  # BYPASS
            byp = j.scan_dr(1, 1)
            return ids, ir_out, dr_back, byp

        ids, ir_out, dr_back, byp = await chip.host(host_single)
        await delay(100)
        chip.report.clean()
        assert ids == [0x12345001], ids
        assert (ir_out & 3) == 1, bin(ir_out)
        assert dr_back == 0xA5, hex(dr_back)
        assert byp == 0, byp

    # 2. Chain of two devices: TAP 1 (ir=5, data=12, near TDI) -> TAP 0 (ir=4, data=8, near TDO)
    # Wire 4 links TAP 1's TDO to TAP 0's TDI.
    chain_map = {"uio0": 0, "uio1": 1, "uio2": 2, "ui3": 3, "ui4": 4}
    async with Chip(dut, chain_map) as chip:
        await chip.load(board, src)
        tck = chip.wire("uio0")
        tms = chip.wire("uio1")
        tdi = chip.wire("uio2")
        tdo = chip.wire("ui3", 0)
        mid_drv = chip.wire("ui4", 0)
        mid_in = chip.wire("ui4")
        tap1 = Tap([tck, tms, tdi, mid_drv], Timebase(seed=1), idcode=0x87654003, ir_width=5, data_width=12, delay=9)
        tap0 = Tap([tck, tms, mid_in, tdo], Timebase(seed=2), idcode=0x12345001, ir_width=4, data_width=8, delay=9)
        checker = Checker([tck, tms, tdi, tdo], chip.report, Timing(), tdo_driven=tdo.used)
        chip.spawn(tap1.run())
        chip.spawn(tap0.run())
        chip.spawn(checker.run())
        await delay(100)

        def host_chain(link):
            j = jtag_mod.Jtag(link)
            # 64-bit IDCODE scan across both TAPs
            ids = j.read_idcodes(2)
            # 9-bit IR scan: TAP 0 = DATA (2, 4b), TAP 1 = DATA (2, 5b) -> 0x22
            ir_cap = j.scan_ir((Tap.DATA << 4) | Tap.DATA, 9)
            # 20-bit DR scan: TAP 0 = 0x23 (8b), TAP 1 = 0xBA1 (12b) -> 0xBA123
            j.scan_dr(0xBA123, 20)
            dr_back = j.scan_dr(0x00000, 20)
            # Mixed: TAP 0 = BYPASS (0xF, 4b), TAP 1 = IDCODE (1, 5b) -> 33-bit DR scan
            j.scan_ir((Tap.IDCODE << 4) | 0xF, 9)
            mixed = j.scan_dr(0, 33)
            return ids, ir_cap, dr_back, mixed

        ids, ir_cap, dr_back, mixed = await chip.host(host_chain)
        await delay(100)
        chip.report.clean()
        assert ids == [0x12345001, 0x87654003], [hex(x) for x in ids]
        assert (ir_cap & 3) == 1, bin(ir_cap)
        assert dr_back == 0xBA123, hex(dr_back)
        assert (mixed >> 1) == 0x87654003, hex(mixed)


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """Slowest (14.65 kHz, DIV=4096) and fastest (15 MHz, DIV=4) rates, +-100 ppm chip / +-1000 ppm TAP."""
    # Fastest: 15 MHz (DIV=4, 66.7 ns period) at +100 ppm chip / -1000 ppm TAP, 15 ns max TDO delay
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP, ppm=100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
        tap = Tap(pins, Timebase(ppm=-1000, jitter_ns=0.5), idcode=0x12345001, delay=14)
        checker = Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used)
        chip.spawn(tap.run())
        chip.spawn(checker.run())
        await delay(100)
        ids = await chip.host(lambda link: jtag_mod.Jtag(link).read_idcodes(1))
        await delay(100)
        chip.report.clean()
        assert ids == [0x12345001]

        # Stale HEV after an interrupted host call must not corrupt later 320-bit scans at div=64
        def check_stale_hev(link):
            j = jtag_mod.Jtag(link)
            j.read_idcodes(1, div=64)
            j.scan_ir(0xF, 4, div=64)  # BYPASS (1-bit shift register)
            real_read = link.read_word
            def interrupt(c, a):
                raise KeyboardInterrupt
            link.read_word = interrupt
            try:
                j.scan_dr(0x222, 12, div=64)
            except KeyboardInterrupt:
                pass
            link.read_word = real_read
            for k in (1, 2, 3):
                v = int.from_bytes(bytes([0x11 * k]) * 40, "little")
                got = j.scan_dr(v, 320, div=64)
                want = (v << 1) & ((1 << 320) - 1)
                assert got == want, f"stale HEV scan {k}: got 0x{got:x}, want 0x{want:x}"

        await chip.host(check_stale_hev)
        await delay(100)
        chip.report.clean()

    # -100 ppm chip / +1000 ppm TAP at 15 MHz
    async with Chip(dut, PIN_MAP, ppm=-100) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
        tap = Tap(pins, Timebase(ppm=1000, jitter_ns=0.5), idcode=0x87654003, delay=14)
        checker = Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used)
        chip.spawn(tap.run())
        chip.spawn(checker.run())
        await delay(100)
        ids = await chip.host(lambda link: jtag_mod.Jtag(link).read_idcodes(1))
        await delay(100)
        chip.report.clean()
        assert ids == [0x87654003]

    # Slowest: DIV=4096 (14.65 kHz), 4-bit IR scan
    board_slow, src_slow = _build_board(div=4096)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board_slow, src_slow)
        pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
        tap = Tap(pins, Timebase(), idcode=0x12345001, delay=9)
        checker = Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used)
        chip.spawn(tap.run())
        chip.spawn(checker.run())
        await delay(100)
        ir = await chip.host(lambda link: (jtag_mod.Jtag(link).reset(), jtag_mod.Jtag(link).scan_ir(2, 4))[1])
        await delay(100)
        chip.report.clean()
        assert (ir & 3) == 1


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Disconnected / stuck TDO: host detects invalid Capture-IR and IDCODE, never hangs, next scan works."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
        # No TAP running -> TDO pulled high (all 1s)
        await delay(100)

        def check_stuck(link):
            j = jtag_mod.Jtag(link)
            id_err = ir_err = False
            try:
                j.read_idcodes(1)
            except jtag_mod.JtagError:
                id_err = True
            try:
                j.scan_ir(2, 4, check_capture=True)
            except jtag_mod.JtagError:
                ir_err = True
            return id_err, ir_err

        id_err, ir_err = await chip.host(check_stuck)
        assert id_err and ir_err, (id_err, ir_err)

        # Attach a healthy TAP and verify recovery
        tap = Tap(pins, Timebase(), idcode=0x12345001, delay=9)
        checker = Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used)
        chip.spawn(tap.run())
        chip.spawn(checker.run())
        await delay(100)
        ids = await chip.host(lambda link: jtag_mod.Jtag(link).read_idcodes(1))
        await delay(100)
        chip.report.clean()
        assert ids == [0x12345001]

        # Stale HEV after an interrupted host call must not corrupt later 320-bit scans at div=64
        def check_stale_hev(link):
            j = jtag_mod.Jtag(link)
            j.read_idcodes(1, div=64)
            j.scan_ir(0xF, 4, div=64)  # BYPASS (1-bit shift register)
            real_read = link.read_word
            def interrupt(c, a):
                raise KeyboardInterrupt
            link.read_word = interrupt
            try:
                j.scan_dr(0x222, 12, div=64)
            except KeyboardInterrupt:
                pass
            link.read_word = real_read
            for k in (1, 2, 3):
                v = int.from_bytes(bytes([0x11 * k]) * 40, "little")
                got = j.scan_dr(v, 320, div=64)
                want = (v << 1) & ((1 << 320) - 1)
                assert got == want, f"stale HEV scan {k}: got 0x{got:x}, want 0x{want:x}"

        await chip.host(check_stale_hev)
        await delay(100)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """Exact TCK/TMS/TDI edge timing with all free threads saturating the bus in group 1 and continuous host reads."""
    async def capture(noisy):
        board, src = _build_board(div=4, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
            tap = Tap(pins, Timebase(), idcode=0x12345001, delay=9)
            chip.spawn(tap.run())

            async def record():
                t0 = None
                while True:
                    await First(pins[0].change(), pins[1].change(), pins[2].change())
                    t = get_sim_time("ps")
                    state = (pins[0].read(), pins[1].read(), pins[2].read())
                    if t0 is None:
                        if state[0] == 1:
                            t0 = t
                        else:
                            continue
                    dt = round((t - t0) / chip.period)
                    if edges and edges[-1][0] == dt:
                        edges[-1] = (dt, state)
                    else:
                        edges.append((dt, state))

            await delay(200)
            await chip.host(lambda link: jtag_mod.Jtag(link).reset())
            await delay(100)
            edges.clear()
            chip.spawn(record())
            await delay(100)
            poll_addr = 0x100 if noisy else None
            val = await chip.host(lambda link: jtag_mod.Jtag(link).scan_dr(0, 32, poll_addr=poll_addr))
            await delay(200)
            assert val == 0x12345001
        return edges

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"edge mismatch:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant (DIV_SUB=1 -> DIV=3 -> 50 ns < 55.5 ns PERIOD) is caught by the checker."""
    board, src = _build_board(div=4, defines={"DIV_SUB": 1})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
        tap = Tap(pins, Timebase(), idcode=0x12345001, delay=9)
        checker = Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used)
        chip.spawn(tap.run())
        chip.spawn(checker.run())
        await delay(100)
        await chip.host(lambda link: jtag_mod.Jtag(link).reset())
        await delay(100)
        assert any(v.rule == "PERIOD" for v in chip.report.violations), chip.report.violations
