import cocotb
from cocotb.triggers import Timer

from common import Report, Timebase, pin, settle
from device import Checker, Controller, Target, OK, WAIT, FAULT, WDATAERR, STICKYERR, ORUN


async def setup(dut, switch=False, ppm=0, jitter=0, delay=3, **kw):
    def pins(d):
        return [pin(dut, i, d) for i in (0, 1)]

    def enabled():
        return [int(dut.pin[1].dev[d].en.value) for d in (0, 1)]

    c = Controller(pins(0), Timebase(ppm, jitter), **kw)
    t = Target(pins(1), Timebase(-ppm, jitter, 2), delay, switch)
    m = Checker(pins(None), Report(), switch, enabled)
    await settle()
    tasks = [cocotb.start_soon(x.run()) for x in (t, m)]
    return c, t, m, tasks


async def stop(tasks):
    await settle()
    for task in tasks:
        task.cancel()
    await settle()


@cocotb.test()
async def memory(dut):
    await settle()
    for turn, period, ppm in [(1, 20, 0), (2, 21, 500), (3, 100, -500), (4, 1000, 500)]:
        c, t, m, tasks = await setup(dut, True, ppm, .1 if ppm else 0, period=period)
        await c.reset(True, ones=50, idle=2)
        async def x(ap, read, addr, data=0, ack=OK):
            tr = await c.transfer(ap, read, addr, data)
            assert tr.ack == ack and tr.parity_ok, tr
            assert m.transactions[-1] == tr
            return tr.data
        assert await x(0, 1, 0) == 0x2ba01477
        await x(0, 0, 4, 0x50000000)
        assert await x(0, 1, 4) == 0xf0000000
        await x(0, 0, 8, 1)
        await x(0, 0, 4, (turn - 1) << 8)
        assert await x(0, 1, 4) == (0x40 | ((turn - 1) << 8))
        await x(0, 0, 8, 0xf0)
        assert await x(1, 1, 12) == 0
        assert await x(0, 1, 12) == 0x24770011
        await x(0, 0, 8, 0)
        await x(1, 0, 0, 0x12)
        await x(1, 0, 4, 12)
        for word in (0x1234, 0xdeadbeef):
            await x(1, 0, 12, word)
        await x(1, 0, 4, 12)
        t.waits = 1
        await x(1, 1, 12, ack=WAIT)
        await x(1, 1, 12)
        assert await x(1, 1, 12) == 0x1234
        assert await x(0, 1, 12) == 0xdeadbeef
        await x(1, 0, 4, 1024)
        await x(1, 1, 12)
        await x(1, 1, 0, ack=FAULT)
        assert await x(0, 1, 4) & STICKYERR
        await x(0, 0, 0, 4)
        await x(0, 0, 4, 1)
        t.waits = 1
        await x(1, 0, 0, ack=WAIT)
        assert await x(0, 1, 4) & ORUN
        await x(1, 1, 0, ack=FAULT)
        await x(0, 0, 0, 16)
        await x(0, 0, 4, 0)
        await c.reset()
        assert await x(0, 1, 0) == 0x2ba01477
        assert t.turn == 1
        m.stopped()
        await stop(tasks)
        m.report.clean()


@cocotb.test()
async def negatives(dut):
    await settle()
    for rule in ("SWITCH", "RESET", "IDLE", "DPIDR", "PULSE", "SLOW", "SETUP", "HOLD",
                 "REQUEST", "HEADER", "ACK", "STOP", "DATA", "DATA-W", "TURN", "VALID", "OUT-H"):
        c, t, m, tasks = await setup(dut, rule == "SWITCH", delay={"VALID": 55, "OUT-H": .5}.get(rule, 3),
                                     high=70 if rule == "VALID" else None)
        if rule == "SWITCH":
            await c.send([1]*50 + [0]*16)
        elif rule in ("PULSE", "SLOW", "SETUP", "HOLD"):
            await c.reset()
            await c.clock(1)
            if rule == "PULSE":
                c.high = 9
            if rule == "SLOW":
                c.low = 500001
            await c.clock(0, late=47 if rule == "SETUP" else 0, glitch=rule == "HOLD")
            await c.clock(0)
        else:
            await c.reset(ones=49 if rule == "RESET" else 50, idle=1 if rule == "IDLE" else 8)
            if rule == "IDLE":
                await c.clock(1)
            elif rule == "DPIDR":
                await c.transfer(0, 0, 8, 0)
            elif rule != "RESET":
                if rule == "DATA-W":
                    await c.transfer(0, 1, 0)
                t.bad_read = rule == "DATA"
                t.bad_ack = rule == "ACK"
                c.bad_write = rule == "DATA-W"
                tr = await c.transfer(0, not c.bad_write, 0, flip={"REQUEST": 5, "HEADER": 7}.get(rule),
                                      drive_turn=rule == "TURN", idle=7 if rule == "STOP" else 8)
                if rule == "STOP":
                    m.stopped()
                if rule == "DATA-W":
                    c.bad_write = False
                    assert (await c.transfer(0, 1, 4)).data & WDATAERR
                    await c.transfer(0, 0, 0, 8)
                    assert not t.sticky
                if rule == "DATA":
                    assert not tr.parity_ok
        await stop(tasks)
        m.report.expect("DATA" if rule == "DATA-W" else rule)


@cocotb.test()
async def blind_spots(dut):
    """Injected mistakes that a buggy SWD chip could make."""
    await settle()
    missed = []

    # 1. Skipping DPIDR read after line reset (writing SELECT first).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 0, 8, 0)
    await stop(tasks)
    if "DPIDR" not in {v.rule for v in m.report.violations}:
        missed.append("skip_dpidr_after_reset")

    # 2. Target returns WAIT to exempt DPIDR read.
    c, t, m, tasks = await setup(dut)
    tasks[0].cancel()  # replace target with buggy target returning WAIT to DPIDR
    async def wait_on_dpidr():
        ck, io = pin(dut, 0, 1), pin(dut, 1, 1)
        io.release()
        ones = 0
        while True:
            await ck.rising()
            b = io.read()
            if b:
                ones += 1
            elif ones >= 50:
                await ck.rising()
                ones = 0
                break
            else:
                ones = 0
        # Wait for Start=1, then 7 remaining header bits + 1 turn rising edge
        while True:
            await ck.rising()
            if io.read():
                break
        for _ in range(8):
            await ck.rising()
        for bit in (0, 1, 0):  # WAIT = 0b010 LSB first
            await Timer(3, "ns")
            io.drive(bit)
            await ck.rising()
        await Timer(3, "ns")
        io.release()
    bt = cocotb.start_soon(wait_on_dpidr())
    await c.reset()
    await c.transfer(0, 1, 0)
    bt.cancel()
    await stop(tasks)
    if "ACK" not in {v.rule for v in m.report.violations}:
        missed.append("wait_on_exempt_dpidr")

    # 3. Same-level bus contention (both host and target drive 1 simultaneously).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 1, 0)
    c.io.drive(1)
    await Timer(5, "ns")
    pin(dut, 1, 1).drive(1)  # target drives 1 while host drives 1
    await c.clock(1)
    pin(dut, 1, 1).release()
    await stop(tasks)
    if "TURN" not in {v.rule for v in m.report.violations}:
        missed.append("same_level_contention")

    # 4. Host changes SWDIO in exact same delta as rising SWCLK (0 ns SETUP).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.clock(0)
    await Timer(50, "ns")
    c.io.drive(1)
    c.ck.drive(1)
    await Timer(50, "ns")
    c.ck.drive(0)
    await stop(tasks)
    if "SETUP" not in {v.rule for v in m.report.violations}:
        missed.append("setup_zero_same_delta")

    # 5. Target glitches SWDIO at 0.5 ns (violates OUT-H) then settles at 10 ns.
    c, t, m, tasks = await setup(dut)
    tasks[0].cancel()
    async def glitch_target():
        ck, io = pin(dut, 0, 1), pin(dut, 1, 1)
        io.release()
        ones = 0
        while True:
            await ck.rising()
            if io.read():
                ones += 1
            elif ones >= 50:
                await ck.rising()
                break
            else:
                ones = 0
        while True:
            await ck.rising()
            if io.read():
                break
        for _ in range(8):  # 7 remaining header bits + turn
            await ck.rising()
        # Drive OK (1, 0, 0) with a 0.5 ns glitch on bit 1
        await Timer(3, "ns")
        io.drive(1)
        await ck.rising()
        await Timer(0.5, "ns")  # violates OUT-H >= 1 ns
        io.drive(0)
        await Timer(5, "ns")
        io.drive(1)
        await Timer(5, "ns")
        io.drive(0)
        await ck.rising()
        await Timer(3, "ns")
        io.drive(0)
        await ck.rising()
        for _ in range(33):
            await Timer(3, "ns")
            io.drive(0)
            await ck.rising()
        await Timer(3, "ns")
        io.release()
    bt = cocotb.start_soon(glitch_target())
    await c.reset()
    await c.transfer(0, 1, 0)
    bt.cancel()
    await stop(tasks)
    if "OUT-H" not in {v.rule for v in m.report.violations}:
        missed.append("target_early_glitch_masked")

    # 6. Target drives SWDIO during READ FAULT with ORUNDETECT=1 (ADIv5 B4.2.6 Fig B4-6).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 1, 0)
    await c.transfer(0, 0, 4, 1)  # enable ORUNDETECT
    t.force_fault = True
    # Replace target response check: buggy target that drives zeros during overrun read fault
    tasks[0].cancel()
    async def driving_overrun_target():
        ck, io = pin(dut, 0, 1), pin(dut, 1, 1)
        io.release()
        while True:
            await ck.rising()
            if io.read():
                break
        for _ in range(8):  # 7 remaining header bits + turn
            await ck.rising()
        for bit in (0, 0, 1) + (0,) * 33:  # FAULT + illegally driving 33 data bits!
            await Timer(3, "ns")
            io.drive(bit)
            await ck.rising()
        await Timer(3, "ns")
        io.release()
    bt = cocotb.start_soon(driving_overrun_target())
    await c.transfer(1, 1, 0)
    bt.cancel()
    await stop(tasks)
    if "TURN" not in {v.rule for v in m.report.violations}:
        missed.append("target_drives_overrun_read_fault")

    # 7. Target WDATA parity error when ORUNDETECT=1 must set STICKYORUN (ADIv5 B4.1.6).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 1, 0)
    await c.transfer(0, 0, 4, 1)  # ORUNDETECT=1
    c.bad_write = True
    await c.transfer(0, 0, 8, 0)
    c.bad_write = False
    st = (await c.transfer(0, 1, 4)).data
    await stop(tasks)
    if not (st & ORUN):
        missed.append("wdataerr_missing_stickyorun")

    # 8. DLCR bit 6 must read as 1 (RES1, ADIv5 B2.2.3).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 1, 0)
    await c.transfer(0, 0, 8, 1)
    dlcr = (await c.transfer(0, 1, 4)).data
    await stop(tasks)
    if not (dlcr & 0x40):
        missed.append("dlcr_res1_bit6")

    assert not missed, f"missed injected mistakes: {missed}"


@cocotb.test()
async def false_alarms(dut):
    """Legal but unusual SWD traffic per ADIv5."""
    await settle()
    failures = []

    # 1. Compliant READ WAIT with ORUNDETECT=1 leaves SWDIO undriven for 33 cycles (B4.2.6 Fig B4-6).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 1, 0)
    await c.transfer(0, 0, 4, 1)  # ORUNDETECT=1
    tasks[0].cancel()
    async def compliant_overrun_wait():
        ck, io = pin(dut, 0, 1), pin(dut, 1, 1)
        io.release()
        while True:
            await ck.rising()
            if io.read():
                break
        for _ in range(8):  # 7 remaining header bits + turn
            await ck.rising()
        for bit in (0, 1, 0):  # WAIT = 0b010 LSB first
            await Timer(3, "ns")
            io.drive(bit)
            await ck.rising()
        await Timer(3, "ns")
        io.release()  # B4.2.6: line NOT driven for 33 cycles + turnaround!
    ct = cocotb.start_soon(compliant_overrun_wait())
    tr = await c.transfer(1, 1, 0)
    ct.cancel()
    m.stopped()
    await stop(tasks)
    if tr.ack != WAIT or not tr.parity_ok or m.report.violations:
        failures.append(("overrun_read_wait", (tr, [v.rule for v in m.report.violations[:5]])))

    # 2. Line reset resets DLCR but preserves SELECT.DPBANKSEL (ADIv5 B4.3.3, B2.2.9).
    c, t, m, tasks = await setup(dut)
    await c.reset()
    await c.transfer(0, 1, 0)
    await c.transfer(0, 0, 8, 1)  # DPBANKSEL=1
    await c.transfer(0, 0, 4, 2 << 8)  # turn=3
    await c.reset()
    await c.transfer(0, 1, 0)  # DPIDR
    dlcr = (await c.transfer(0, 1, 4)).data  # still bank 1 -> DLCR (turn reset to 1, bit 6 RES1)
    m.stopped()
    await stop(tasks)
    if dlcr != 0x40 or m.report.violations:
        failures.append(("line_reset_preserves_dpbanksel", (hex(dlcr), [v.rule for v in m.report.violations[:5]])))

    # 3. Back-to-back transfers with 0 idle cycles between them, then 8 idle cycles before stop (B4.1.4).
    c, t, m, tasks = await setup(dut, period=20, delay=9)
    await c.reset(ones=50, idle=2)
    r1 = await c.transfer(0, 1, 0, idle=0)
    r2 = await c.transfer(0, 1, 4, idle=8)
    m.stopped()
    await stop(tasks)
    if r1.data != 0x2ba01477 or r2.ack != OK or m.report.violations:
        failures.append(("zero_idle_back_to_back", (r1, r2, [v.rule for v in m.report.violations[:5]])))

    assert not failures, f"false alarms / failures: {failures}"
