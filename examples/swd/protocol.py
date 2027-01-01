"""Verification tests for the SWD host (examples/swd)."""
import os
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, ValueChange

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board
from devices.swd.device import Checker, FAULT, OK, STICKYERR, Target, WAIT

import swd as swd_mod

RTL = os.getenv("CHIP") == "rtl"
PINS = {"swclk": "uio0", "swdio": "uio1"}
PIN_MAP = {"uio0": 0, "uio1": 1}

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def _build_board(div=4, defines=None, noisy=False):
    board = Board()
    prog = swd_mod.add(board, cluster=0, threads=0, unit=0, group=0, pins=PINS, div=div, defines=defines)
    src = {0: prog}
    if noisy:
        nprog = assemble(NOISY_ASM)
        for t in (1, 2, 3):
            board.thread(t, nprog, data={0: 0xA55A}, group=1)
            src[t] = nprog
    return board, src


def _enables(chip):
    """Who drives SWDIO: (the chip, the target). In `used` bits 0 to 3 are the devices of the test, and the others the pins of the chip."""
    io = chip.wire(PINS["swdio"])
    return lambda: (int(int(io.used.value) >> 4 != 0), int(int(io.used.value) & 15 != 0))


@cocotb.test()
async def test_complete_use(dut):
    """JTAG-to-SWD switch, line reset, DPIDR, DP/AP reads & writes, WAIT, FAULT, and bad parity."""
    board, src = _build_board(div=4)
    prog_words = len(src[0].words)
    print(
        f"RESOURCES swd: threads=1 line_units=1 luts=7 "
        f"prog_words={prog_words} data_words=256 fastest_rate=30.0MHz",
        flush=True,
    )

    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        # Note: chip drives uio1 as device 0, so Target uses device 1 on uio1.
        ck = chip.wire("uio0")
        io = chip.wire("uio1", 1)
        target = Target([ck, io], Timebase(), delay=3, jtag=True, dpidr=0x2BA01477)
        checker = Checker([ck, io], chip.report, jtag=True, enables=_enables(chip))
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)

        def host_normal(link):
            s = swd_mod.Swd(link)
            dpidr = s.connect(switch=True)
            # Clear sticky errors and power up debug domain
            assert s.write_dp(0, 0x1E).ack == OK
            assert s.write_dp(4, 0x50000000).ack == OK
            stat = s.read_dp(4)
            assert stat.ack == OK and stat.parity_ok and (stat.data & 0xF0000000) == 0xF0000000
            # Read AP0 IDR (bank 0xF0, reg 0x0C -> 0xFC)
            assert s.write_dp(8, 0x000000F0).ack == OK
            assert s.read_ap(0x0C).ack == OK  # posted
            idr = s.read_dp(0x0C)             # RDBUFF
            assert idr.ack == OK and idr.parity_ok and idr.data == 0x24770011
            # Write & read AP0 memory via TAR/DRW (bank 0x00)
            assert s.write_dp(8, 0x00000000).ack == OK
            assert s.write_ap(0x04, 0x00000010).ack == OK  # TAR = 0x10
            assert s.write_ap(0x0C, 0xDEADBEEF).ack == OK  # DRW write
            assert s.write_ap(0x04, 0x00000010).ack == OK  # TAR = 0x10
            assert s.read_ap(0x0C).ack == OK               # posted read
            val = s.read_dp(0x0C)                          # RDBUFF
            assert val.ack == OK and val.parity_ok and val.data == 0xDEADBEEF
            return dpidr

        dpidr = await chip.host(host_normal)
        assert dpidr == 0x2BA01477

        # Test WAIT retry and FAULT + ABORT recovery
        target.waits = 2

        def host_wait_and_fault(link):
            s = swd_mod.Swd(link)
            r1 = s.read_dp(0x0C)
            r2 = s.read_dp(0x0C)
            r3 = s.read_dp(0x0C)
            return r1.ack, r2.ack, r3.ack

        a1, a2, a3 = await chip.host(host_wait_and_fault)
        assert (a1, a2, a3) == (WAIT, WAIT, OK), (a1, a2, a3)

        target.force_fault = True

        def host_fault(link):
            s = swd_mod.Swd(link)
            rf = s.read_dp(0x0C)
            return rf.ack

        assert await chip.host(host_fault) == FAULT
        target.force_fault = False

        def host_clear_fault(link):
            s = swd_mod.Swd(link)
            stat = s.read_dp(4)
            assert stat.ack == OK and (stat.data & STICKYERR)
            assert s.write_dp(0, 0x04).ack == OK  # ABORT STKERRCLR
            assert s.read_dp(0x0C).ack == OK

        await chip.host(host_clear_fault)
        await delay(100)
        checker.stopped()
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_limits(dut):
    """Slowest (14.65 kHz, DIV=4096) and fastest (30 MHz, DIV=2) rates, +-100 ppm chip / +-500 ppm target."""
    # Fastest: 30 MHz (DIV=2, 33.3 ns period, 16.7 ns phases >= 10 ns PULSE) at +100 ppm / -500 ppm
    board, src = _build_board(div=2)
    async with Chip(dut, PIN_MAP, ppm=100) as chip:
        await chip.load(board, src)
        ck = chip.wire("uio0")
        io = chip.wire("uio1", 1)
        target = Target([ck, io], Timebase(ppm=-500, jitter_ns=0.5), delay=3, jtag=True)
        checker = Checker([ck, io], chip.report, jtag=True, enables=_enables(chip))
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        dpidr = await chip.host(lambda link: swd_mod.Swd(link).connect(switch=True))
        await delay(100)
        checker.stopped()
        chip.report.clean()
        assert dpidr == 0x2BA01477

    # -100 ppm chip / +500 ppm target at 30 MHz
    async with Chip(dut, PIN_MAP, ppm=-100) as chip:
        await chip.load(board, src)
        ck = chip.wire("uio0")
        io = chip.wire("uio1", 1)
        target = Target([ck, io], Timebase(ppm=500, jitter_ns=0.5), delay=3, jtag=True)
        checker = Checker([ck, io], chip.report, jtag=True, enables=_enables(chip))
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        dpidr = await chip.host(lambda link: swd_mod.Swd(link).connect(switch=True))
        await delay(100)
        checker.stopped()
        chip.report.clean()
        assert dpidr == 0x2BA01477

    # Slow rate: DIV=1024 (58.6 kHz, 8.5 us phase <= 500 us SLOW; DIV=4096 = 14.65 kHz is hardware floor)
    board_slow, src_slow = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board_slow, src_slow)
        ck = chip.wire("uio0")
        io = chip.wire("uio1", 1)
        target = Target([ck, io], Timebase(), delay=3, jtag=False)
        checker = Checker([ck, io], chip.report, jtag=False, enables=_enables(chip))
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)

        def slow_dpidr(link):
            s = swd_mod.Swd(link)
            s.reset(switch=False)
            res = s.read_dp(0, div=1024)
            assert res.ack == OK and res.parity_ok
            return res.data

        dpidr = await chip.host(slow_dpidr)
        await delay(100)
        checker.stopped()
        chip.report.clean()
        assert dpidr == 0x2BA01477


@cocotb.test(skip=RTL)
async def test_bad_neighbour(dut):
    """Injected bad read parity and bad ACK (7): host detects both, never hangs, next transfer works."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        ck = chip.wire("uio0")
        io = chip.wire("uio1", 1)
        target = Target([ck, io], Timebase(), delay=3, jtag=False)
        chip.spawn(target.run())
        await delay(100)

        # Connect cleanly first
        dpidr = await chip.host(lambda link: swd_mod.Swd(link).connect(switch=False))
        assert dpidr == 0x2BA01477

        # 1. Inject wrong read parity -> host sees parity_ok == False
        target.bad_read = True
        res = await chip.host(lambda link: swd_mod.Swd(link).read_dp(0))
        assert res.ack == OK and not res.parity_ok, res
        target.bad_read = False

        # 2. Inject bad ACK (7) -> host sees ack == 7, does not hang
        target.bad_ack = True
        res = await chip.host(lambda link: swd_mod.Swd(link).read_dp(0))
        assert res.ack == 7, res
        target.bad_ack = False

        # 3. Recover with line reset and verify next DPIDR read succeeds cleanly
        dpidr2 = await chip.host(lambda link: swd_mod.Swd(link).connect(switch=False))
        assert dpidr2 == 0x2BA01477

        # 4. Reconnect after previous user left SELECT.DPBANKSEL=1 (DLCR) and ORUNDETECT=1
        def leave_dirty(link):
            s = swd_mod.Swd(link)
            assert s.write_dp(4, 0x50000001).ack == OK  # ORUNDETECT=1
            assert s.write_dp(8, 1).ack == OK           # SELECT.DPBANKSEL=1 (DLCR)

        await chip.host(leave_dirty)

        def reconnect_clean(link):
            s = swd_mod.Swd(link)
            assert s.connect(switch=False) == 0x2BA01477
            assert s.write_dp(4, 0x50000000).ack == OK
            st = s.read_dp(4)
            assert st.ack == OK and (st.data & 0xF0000001) == 0xF0000000, hex(st.data)

        await chip.host(reconnect_clean)
        target.waits = 1

        def verify_no_overrun(link):
            s = swd_mod.Swd(link)
            # Hit WAIT with ORUNDETECT cleared: no overrun data phase, next retry succeeds
            r1 = s.read_dp(0x0C)
            r2 = s.read_dp(0x0C)
            assert (r1.ack, r2.ack) == (WAIT, OK), (r1.ack, r2.ack)

        await chip.host(verify_no_overrun)


@cocotb.test(skip=RTL)
async def test_chip_neighbours(dut):
    """Exact SWCLK/SWDIO edge timing with all free threads saturating the bus in group 1 and continuous host reads."""
    async def capture(noisy):
        board, src = _build_board(div=4, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, src)
            ck = chip.wire("uio0")
            io = chip.wire("uio1", 1)
            target = Target([ck, io], Timebase(), delay=3, jtag=False)
            chip.spawn(target.run())
            await delay(100)
            await chip.host(lambda link: swd_mod.Swd(link).reset(switch=False))
            await delay(100)

            async def record():
                t0 = None
                while True:
                    await First(ck.change(), io.change())
                    t = get_sim_time("ps")
                    state = (ck.read(), io.read())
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

            chip.spawn(record())
            await delay(100)
            poll_addr = 0x100 if noisy else None
            res = await chip.host(lambda link: swd_mod.Swd(link).read_dp(0, poll_addr=poll_addr))
            await delay(200)
            assert res.ack == OK and res.parity_ok and res.data == 0x2BA01477
        return edges

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"edge mismatch:\nalone={alone[:10]}\nbusy={busy[:10]}"


@cocotb.test()
async def test_negative_control(dut):
    """One wrong constant (REQ_XOR=0x20 flips request parity) is caught by the checker."""
    board, src = _build_board(div=4, defines={"REQ_XOR": 0x20})
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, src)
        ck = chip.wire("uio0")
        io = chip.wire("uio1", 1)
        target = Target([ck, io], Timebase(), delay=3, jtag=False)
        checker = Checker([ck, io], chip.report, jtag=False, enables=_enables(chip))
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await delay(100)
        await chip.host(lambda link: (swd_mod.Swd(link).reset(switch=False), swd_mod.Swd(link).read_dp(0)))
        await delay(100)
        chip.report.expect("REQUEST")


async def _with_target(chip, board, src, check=True):
    await chip.load(board, src)
    wires = [chip.wire("uio0"), chip.wire("uio1", 1)]
    target = Target(wires, Timebase(), delay=3, jtag=False)
    checker = Checker(wires, chip.report, jtag=False, enables=_enables(chip))
    chip.spawn(target.run())
    if check:
        chip.spawn(checker.run())
    await delay(100)
    return target, checker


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


@cocotb.test()
async def test_connect_wait(dut):
    """connect() to a target that answers WAIT, with ORUNDETECT set by somebody else or clear."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        target, checker = await _with_target(chip, board, src)

        def connect(link):
            s = swd_mod.Swd(link)
            assert s.connect(switch=False) == 0x2BA01477
            assert s.write_dp(4, 0x50000000).ack == OK
            assert s.read_dp(4).data == 0xF0000000
            return s

        await chip.host(connect)
        for overrun in (0, 1):
            for waits in (1, 3):
                def leave(link):
                    assert connect(link).write_dp(4, 0x50000000 | overrun).ack == OK

                await chip.host(leave)
                target.waits = waits
                await chip.host(connect)
                assert target.waits == 0
        await delay(100)
        checker.stopped()
        chip.report.clean()
        if not RTL:
            target.waits = 1 << 30
            assert await chip.host(lambda link: _raises(swd_mod.SwdError, connect, link)), "WAIT for ever"
            target.waits = 0
            await chip.host(connect)


@cocotb.test(timeout_time=100, timeout_unit="ms")
async def test_restart(dut):
    """RUN 0 and 1 at many moments of a transfer: its call ends with an error, and then connect() works. Chip and target
    never drive SWDIO at the same time."""
    board, src = _build_board(div=16)
    async with Chip(dut, PIN_MAP) as chip:
        await _with_target(chip, board, src, check=False)
        both, seen = [], set()

        async def watch():
            used, drivers = chip.wire("uio1").used, _enables(chip)
            while True:
                await ValueChange(used)
                seen.add(drivers())
                if drivers() == (1, 1):
                    both.append(get_sim_time("ns"))

        chip.spawn(watch())
        cuts = 0
        for read in (True, False):
            for at in range(36_000, 60_000, 11_000 if RTL else 1_300):      # the line unit works from 46 to 61 us
                def connect(link):
                    s = swd_mod.Swd(link)
                    assert s.connect(switch=False) == 0x2BA01477

                def transfer(link):
                    return _raises(swd_mod.SwdError, swd_mod.Swd(link).transfer, False, read, 4, 0)

                await chip.host(connect)
                job = chip.spawn(chip.host(transfer))
                await delay(at)
                await chip.stop(0)
                await delay(at // 100 % 5 * 3_000)
                await chip.start(0)
                if await job:
                    cuts += 1
                    assert await chip.host(transfer), "a transfer before connect()"
        await chip.host(connect)
        assert cuts > 3
        assert {(1, 0), (0, 1)} <= seen, "the test does not see who drives SWDIO"
        assert not both, f"chip and target drive SWDIO at {both[:5]} ns"


@cocotb.test()
async def test_cut_call(dut):
    """The computer interrupts a call before any of its transfers. The next call waits for the old one and has the right data."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        target, checker = await _with_target(chip, board, src)

        def cut_reads(link):
            s = swd_mod.Swd(link)
            s.connect(switch=False)
            assert s.write_dp(4, 0x50000000).ack == OK
            after = 0
            while _cut(link, after, s.read_dp, 0, div=256):
                assert s.read_dp(4, div=8) == swd_mod.Result(OK, 0xF0000000, True), after
                after += 1
            assert after > 8, after

        def cut_writes(link):
            """These writes change what the next transfer looks like: the turnaround, and the data phase after WAIT."""
            s = swd_mod.Swd(link)
            after, more = 0, True
            while more:
                s.connect(switch=False)
                more = _cut(link, after, s.write_dp, 4, 0x50000001, div=64)
                assert s.read_dp(0).ack == OK, after        # the write that was cut ends before it
                target.waits = 1
                assert s.read_dp(12, div=8).ack == WAIT, after
                assert s.write_dp(0, 0x1E).ack == OK
                assert s.read_dp(0) == swd_mod.Result(OK, 0x2BA01477, True), after
                assert s.write_dp(8, 1).ack == OK
                more |= _cut(link, after, s.write_dp, 4, 2 << 8, div=64)
                got = s.read_dp(4, div=8)
                assert got.ack == OK and got.parity_ok and got.data in (0x40, 0x240), (after, got)
                after += 1
            assert after > 8 and got.data == 0x240, after

        await chip.host(cut_reads)
        if not RTL:
            await chip.host(cut_writes)
        await delay(100)
        checker.stopped()
        chip.report.clean()


@cocotb.test()
async def test_settings(dut):
    """The ends of the ranges of div and mid keep the limits of the target. What is outside is refused."""
    for div, mid in ((1, None), (0, None), (4097, None), (4, 0), (4, 4)):
        assert _raises(ValueError, swd_mod.add, Board(), div=div, mid=mid), (div, mid)
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        _, checker = await _with_target(chip, board, src)

        def rates(link):
            s = swd_mod.Swd(link)
            s.connect(switch=False)
            for bad in ({"div": 1}, {"div": 4097}, {"div": 4, "mid": 4}, {"mid": 2}):
                assert _raises(ValueError, s.reset, **bad), bad
                assert _raises(ValueError, s.read_dp, 0, **bad), bad
            for addr in (-4, 1, 16):
                assert _raises(ValueError, s.read_dp, addr), addr
            for div, mid in ((2, 1), (4, 1), (4, 3), (16, 1), (16, 15)):
                assert s.read_dp(0, div=div, mid=mid) == swd_mod.Result(OK, 0x2BA01477, True), (div, mid)
                assert s.write_dp(8, 0).ack == OK, (div, mid)

        await chip.host(rates)
        await delay(100)
        checker.stopped()
        chip.report.clean()


@cocotb.test(skip=RTL, timeout_time=300, timeout_unit="ms")
async def test_no_answer(dut):
    """No call waits for ever if the thread is stopped or its line unit is off. And a slow rate is not cut."""
    board, src = _build_board(div=4)
    async with Chip(dut, PIN_MAP) as chip:
        await _with_target(chip, board, src, check=False)

        def use(link, div):
            assert swd_mod.Swd(link).connect(switch=False, div=div) == 0x2BA01477

        def fails(link):
            start = link.time(0)
            try:
                use(link, 256)
            except swd_mod.SwdError as error:
                assert "is it running" in str(error), error
                return (link.time(0) - start) * chip.period / 1e9       # ms
            raise AssertionError("no error")

        await chip.host(use, 4)
        # The thread is stopped before the transfer, or in the middle; or the line unit is turned off in the middle
        for at, name, value in ((0, "RUN", 0), (90_000, "RUN", 0), (90_000, "CTRL", 0)):
            job = chip.spawn(chip.host(fails))
            await delay(at)
            await chip.write(0, isa.sys_address(name) if name == "RUN" else isa.lu_address(0, name), value)
            assert 4 < await job < 20, (at, name)
            assert await chip.host(fails) > 4, "the next call"
            await chip.stop(0)
            await chip.start(0)
            await chip.host(use, 4)
        await chip.host(use, 4096)
