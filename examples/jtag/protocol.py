"""Verification tests for the JTAG controller (examples/jtag)."""
import os
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from bench import Chip
from common import Timebase, delay
from quartet import isa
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


async def _with_tap(chip, board, src, **tap):
    await chip.load(board, src)
    pins = [chip.wire(PINS[k], 0 if k == "tdo" else None) for k in ("tck", "tms", "tdi", "tdo")]
    chip.spawn(Tap(pins, Timebase(), idcode=0x12345001, **tap).run())
    chip.spawn(Checker(pins, chip.report, Timing(), tdo_driven=pins[3].used).run())
    await delay(100)


def _raises(error, function, *args, **kw):
    try:
        function(*args, **kw)
    except error:
        return True
    return False


def _cut(link, after, function, *args, **kw):
    """Runs a call of the driver, and interrupts it before a transfer of the host port. True if it came so far."""
    real, left = link.transfer, [after]

    def transfer(frame):
        if not left[0]:
            raise KeyboardInterrupt
        left[0] -= 1
        return real(frame)

    link.transfer = transfer
    try:
        return _raises(KeyboardInterrupt, function, *args, **kw)
    finally:
        link.transfer = real


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def test_restart(dut):
    """RUN 0 and 1 at many moments of a scan: its call ends with an error, and nothing of it is left for the next one."""
    board, src = _build_board(div=32)
    async with Chip(dut, PIN_MAP) as chip:
        await _with_tap(chip, board, src)
        cuts = 0
        for at in range(30_000, 85_000, 20_000 if RTL else 3_100):      # the line unit works from 45 to 75 us
            await chip.host(lambda link: jtag_mod.Jtag(link).reset())
            scan = chip.spawn(chip.host(lambda link: _raises(jtag_mod.JtagError, jtag_mod.Jtag(link).scan_dr, 0, 32)))
            await delay(at)
            await chip.stop(0)
            await delay(at // 100 % 5 * 4_000)
            await chip.start(0)
            was_cut = await scan
            cuts += was_cut

            def next_scan(link):
                j = jtag_mod.Jtag(link)
                if was_cut:
                    assert _raises(jtag_mod.JtagError, j.scan_dr, 0, 8), "a scan from an unknown state of the TAP"
                return j.read_idcodes(1)

            assert await chip.host(next_scan) == [0x12345001], at
        assert cuts > 1
        await delay(100)
        chip.report.clean()


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def test_restart_long(dut):
    """The same in a scan of several lists, where the first ones also leave the TAP inside: the right data or an error."""
    board, src = _build_board(div=32)
    sent = 0x8421_7BDE_0F1E_2D3C
    whole, jtag_mod.MAX_PAIRS = jtag_mod.MAX_PAIRS, 3
    try:
        async with Chip(dut, PIN_MAP) as chip:
            await _with_tap(chip, board, src)
            cuts = 0
            for at in range(30_000, 190_000, 40_000 if RTL else 7_100):
                def scan(link):
                    try:
                        return jtag_mod.Jtag(link).scan_dr(sent, 96)
                    except jtag_mod.JtagError:
                        return None

                await chip.host(lambda link: jtag_mod.Jtag(link).reset())
                call = chip.spawn(chip.host(scan))
                await delay(at)
                await chip.stop(0)
                await delay(at // 100 % 5 * 4_000)
                await chip.start(0)
                got = await call
                cuts += got is None
                assert got in (None, 0x12345001 | sent << 32), (at, hex(got))
            assert cuts > 1, cuts
            await delay(100)
            chip.report.clean()
    finally:
        jtag_mod.MAX_PAIRS = whole


@cocotb.test()
async def test_cut_call(dut):
    """The computer interrupts a call before any of its transfers. The next call waits for the scan and has the right data."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await _with_tap(chip, board, src)

        def cut_scans(link):
            j = jtag_mod.Jtag(link)
            j.reset()
            j.scan_ir(Tap.DATA, 4)
            j.scan_dr(0, 8)
            old, after = 0, 0
            while _cut(link, after, j.scan_dr, 0x80 + after, 8, div=512):
                got = jtag_mod.Jtag(link).scan_dr(0x40 + after, 8, div=8)
                assert got in (old, 0x80 + after), (after, hex(got))
                old, after = 0x40 + after, after + 1
            assert after > 8, after

        await chip.host(cut_scans)

        def cut_long_scan(link):
            """It needs several lists, here of 4 pairs. Between them the TAP is in Shift-DR."""
            j = jtag_mod.Jtag(link)
            j.scan_ir(0xF, 4, div=4)
            value = (1 << 90) // 3
            errors = after = 0
            while _cut(link, after, j.scan_dr, value, 90):
                try:
                    got = j.scan_dr(0b1011, 5)
                except jtag_mod.JtagError:
                    errors += 1
                    assert j.read_idcodes(1) == [0x12345001]
                    j.scan_ir(0xF, 4)
                    got = j.scan_dr(0b1011, 5)
                assert got == 0b10110, (after, bin(got))
                after += 1
            assert 0 < errors < after, (errors, after)
            assert j.scan_dr(value, 90) == value << 1 & (1 << 90) - 1

        if not RTL:
            longest, jtag_mod.MAX_PAIRS = jtag_mod.MAX_PAIRS, 4
            try:
                await chip.host(cut_long_scan)
            finally:
                jtag_mod.MAX_PAIRS = longest
        await delay(100)
        chip.report.clean()


@cocotb.test()
async def test_settings(dut):
    """The ends of the ranges of div and mid keep the limits of the TAP. What is outside is refused."""
    for div, mid in ((3, None), (0, None), (4097, None), (4, 1), (4, 3), (8, 0), (8, 7)):
        assert _raises(ValueError, jtag_mod.add, Board(), div=div, mid=mid), (div, mid)
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await _with_tap(chip, board, src, delay=14)

        def rates(link):
            j = jtag_mod.Jtag(link)
            for bad in ({"div": 3}, {"div": 4097}, {"div": 4, "mid": 1}, {"mid": 2}):
                assert _raises(ValueError, j.reset, **bad), bad
            for div, mid in ((4, 2), (5, 2), (5, 3), (16, 2), (16, 14)):
                assert j.read_idcodes(1, div=div, mid=mid) == [0x12345001], (div, mid)

        await chip.host(rates)
        await delay(100)
        chip.report.clean()


@cocotb.test(skip=RTL, timeout_time=300, timeout_unit="ms")
async def test_no_answer(dut):
    """No call waits for ever if the thread is stopped or its line unit is off. And a slow rate is not cut."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await _with_tap(chip, board, src)
        longest, jtag_mod.MAX_PAIRS = jtag_mod.MAX_PAIRS, 16    # a stopped thread is noticed sooner

        def use(link, div):
            j = jtag_mod.Jtag(link)
            j.reset(div=div)
            assert j.read_idcodes(1) == [0x12345001]
            j.scan_ir(0xF, 4)
            assert j.scan_dr(1 << 200 | 5, 300 if div == 4096 else 10) == (1 << 201 if div == 4096 else 0) | 10

        def fails(link):
            start = link.time(0)
            try:
                use(link, 256)
            except jtag_mod.JtagError as error:
                assert "is it running" in str(error), error
                return (link.time(0) - start) * chip.period / 1e9       # ms
            raise AssertionError("no error")

        try:
            await chip.host(use, 4)
            # The thread is stopped before the scan, or in the middle; or the line unit is turned off in the middle
            for at, name, value in ((0, "RUN", 0), (250_000, "RUN", 0), (250_000, "CTRL", 0)):
                job = chip.spawn(chip.host(fails))
                await delay(at)
                await chip.write(0, isa.sys_address(name) if name == "RUN" else isa.lu_address(0, name), value)
                assert 4 < await job < 20, (at, name)
                assert await chip.host(fails) > 4, "the next call"
                await chip.stop(0)
                await chip.start(0)
                await chip.host(use, 4)
            await chip.host(use, 4096)
        finally:
            jtag_mod.MAX_PAIRS = longest
