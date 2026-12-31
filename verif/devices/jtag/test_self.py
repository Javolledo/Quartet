import cocotb
from cocotb.triggers import Timer

from common import Report, Timebase, pin, settle
from device import Checker, Controller, Tap


async def setup(dut, two=False, ppm=0, jitter=0, delay=9, disable=None, probe=True, **kw):
    def pins(d, ti=2, to=3):
        return [pin(dut, i, d) for i in (0, 1, ti, to)]
    c = Controller(pins(0), Timebase(ppm, jitter), **kw)
    taps = [Tap(pins(1, 2, 4 if two else 3), Timebase(-ppm, jitter, 2), 0x12345001,
                delay=delay, disable=disable)]
    if two:
        taps.append(Tap(pins(2, 4, 3), Timebase(ppm, jitter, 3), 0x87654003, 5, 12))
    ckw = dict(tdo_driven=dut.pin[3].used) if probe else {}
    check = Checker(pins(None), Report(), **ckw)
    await settle()
    tasks = [cocotb.start_soon(x.run()) for x in taps + [check]]
    await settle()
    return c, taps, check, tasks


async def stop(tasks):
    await Timer(25, "ns")
    for task in tasks:
        task.cancel()
    await settle()


@cocotb.test()
async def chains(dut):
    await settle()
    for period, ppm, jitter in [(55.5, 0, 0), (56, 1000, .1), (1000, -1000, .3)]:
        c, (a, b), m, tasks = await setup(dut, True, ppm, jitter, period=period)
        await c.reset()
        ids = (a.idcode << 32) | b.idcode
        assert await c.scan(0, 64) == ids
        assert await c.scan(0x42, 9, ir=True, pause_at=3) == 0x21
        assert await c.scan(0xba123, 20, pause_at=9) == 0
        assert (a.data, b.data) == (0xba, 0x123)
        assert await c.scan(0, 20) == 0xba123
        assert m.scans[:3] == [("dr", 64, 0, ids), ("ir", 9, 0x42, 0x21),
                               ("dr", 20, 0xba123, 0)]
        await c.scan(0x1ff, 9, ir=True)
        assert await c.scan(0b1101, 6) == 0b110100
        await c.scan(0x3f, 9, ir=True)
        assert await c.scan(0, 33) == a.idcode << 1
        await c.reset()
        assert await c.scan(0, 64) == ids
        await stop(tasks)
        m.report.clean()


@cocotb.test()
async def update_edge(dut):
    await settle()
    c, (a,), m, tasks = await setup(dut, delay=15)
    await c.reset()
    await c.scan(2, 4, ir=True)
    for tms in (1, 0, 0, 1):
        await c.pulse(tms, 1)
    c.ms.drive(1)
    await Timer(50, "ns")
    c.ck.drive(1)
    await Timer(50, "ns")
    assert a.state == "update_dr" and a.data == 0
    c.ck.drive(0)
    await settle()
    assert a.data == 128
    # Change both inputs exactly eight ns before a rising edge and
    # exactly ten ns after it.
    await Timer(41, "ns")
    c.ms.drive(0)
    c.di.drive(0)
    await Timer(8, "ns")
    c.ck.drive(1)
    await Timer(10, "ns")
    c.ms.drive(1)
    c.di.drive(1)
    await Timer(40, "ns")
    c.ck.drive(0)
    await stop(tasks)
    m.report.clean()


@cocotb.test()
async def negatives(dut):
    await settle()
    for rule, kw in [("PERIOD", dict(period=55)), ("LOW", dict(high=81)),
                     ("HIGH", dict(high=19)), ("TDO", dict(delay=16, disable=9)),
                     ("TDO-Z", dict(disable=16)), ("IR-CAP", {}),
                     ("TMS-S", {}), ("TMS-H", {}), ("TDI-S", {}), ("TDI-H", {})]:
        c, _, m, tasks = await setup(dut, **kw)
        if rule == "IR-CAP":
            tasks[0].cancel()
            await c.reset()
            for tms in (1, 1, 0, 0):
                await c.pulse(tms)
            for i in range(4):
                await Timer(5, "ns")
                pin(dut, 3, 1).drive(0)
                await c.pulse(int(i == 3))
            await Timer(5, "ns")
            pin(dut, 3, 1).release()
            await c.pulse(1)
            await c.pulse(0)
        else:
            await c.reset()
            await c.scan(0, 32)
            await c.pulse(int(rule == "TMS-S"), int(rule == "TDI-S"),
                          late=43 if rule.endswith("-S") else 0,
                          glitch=rule[:3] if rule.endswith("-H") else None)
        await stop(tasks)
        m.report.expect(rule)


@cocotb.test()
async def blind_spots(dut):
    """Injected mistakes that a buggy JTAG chip could make."""
    await settle()
    missed = []

    # 1. Buggy TAP launches TDO on rising TCK (same delta as rising edge).
    c, _, m, tasks = await setup(dut)
    tasks[0].cancel()
    await c.reset()
    for tms in (1, 0, 0):
        await c.pulse(tms)
    for b in range(8):
        c.ms.drive(int(b == 7))
        c.di.drive(0)
        await Timer(50, "ns")
        pin(dut, 3, 1).drive(b & 1)  # illegal: changes simultaneously with rising TCK
        c.ck.drive(1)
        await Timer(50, "ns")
        c.ck.drive(0)
    await Timer(5, "ns")
    pin(dut, 3, 1).release()
    await c.pulse(1)
    await c.pulse(0)
    await stop(tasks)
    if "TDO" not in {v.rule for v in m.report.violations}:
        missed.append("tdo_on_rising_edge_same_delta")

    # 2. Buggy TAP never releases TDO after leaving Shift.
    c, _, m, tasks = await setup(dut)
    tasks[0].cancel()
    await c.reset()
    for tms in (1, 0, 0):
        await c.pulse(tms)
    await Timer(5, "ns")
    pin(dut, 3, 1).drive(0)
    await c.pulse(1)  # shift -> exit1
    await c.pulse(1)  # exit1 -> update
    await c.pulse(0)  # update -> idle (TDO still driven 0!)
    await stop(tasks)
    pin(dut, 3, 1).release()
    if "TDO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("tdo_never_released")

    # 3. Buggy TAP releases TDO late (16 ns) when last bit matches pull-up (1).
    c, _, m, tasks = await setup(dut)
    tasks[0].cancel()
    await c.reset()
    for tms in (1, 0, 0):
        await c.pulse(tms)
    await Timer(5, "ns")
    pin(dut, 3, 1).drive(1)  # matches pull-up
    await c.pulse(1)  # shift -> exit1
    await Timer(16, "ns")
    pin(dut, 3, 1).release()
    await c.pulse(1)
    await c.pulse(0)
    await stop(tasks)
    if "TDO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("tdo_late_release_matching_pull")

    # 4. Buggy TAP drives TDO while in Idle (5 ns after falling edge).
    c, _, m, tasks = await setup(dut)
    tasks[0].cancel()
    await c.reset()
    await c.pulse(0)  # idle
    await Timer(5, "ns")
    pin(dut, 3, 1).drive(0)  # illegal: driving TDO in Idle
    await Timer(10, "ns")
    pin(dut, 3, 1).release()
    await stop(tasks)
    if "TDO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("tdo_driven_in_idle")

    # 5. Buggy TAP drives TDO during Pause-DR.
    c, _, m, tasks = await setup(dut)
    tasks[0].cancel()
    await c.reset()
    for tms in (1, 0, 0, 1, 0):  # reach pause_dr
        await c.pulse(tms)
    await Timer(5, "ns")
    pin(dut, 3, 1).drive(0)
    await c.pulse(0)  # stay in pause_dr while driving TDO
    pin(dut, 3, 1).release()
    await stop(tasks)
    if "TDO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("tdo_driven_in_pause")

    # 6. Buggy TAP loads 00 instead of mandatory 01 in Capture-IR.
    c, _, m, tasks = await setup(dut)
    tasks[0].cancel()
    await c.reset()
    for tms in (1, 1, 0, 0):  # reach shift_ir
        await c.pulse(tms)
    for i in range(4):
        await Timer(5, "ns")
        pin(dut, 3, 1).drive(0)  # all zeros instead of ...01
        await c.pulse(int(i == 3))
    await Timer(5, "ns")
    pin(dut, 3, 1).release()
    await c.pulse(1)
    await c.pulse(0)
    await stop(tasks)
    if "IR-CAP" not in {v.rule for v in m.report.violations}:
        missed.append("bad_ir_capture")

    # 7. Incomplete reset (only 4 TMS=1 pulses from Shift-DR) misses Idle.
    c, (a,), m, tasks = await setup(dut)
    await c.reset()
    for tms in (1, 0, 0):  # shift_dr
        await c.pulse(tms)
    for tms in (1, 1, 1, 1, 0):  # 4 ones instead of 5 -> lands in capture_ir, not idle
        await c.pulse(tms)
    if a.state == "idle":
        missed.append("short_reset")
    await stop(tasks)

    # 8. One clock too few (31 instead of 32) on MSB-1 IDCODE detected by peer and Checker.
    c, (a, b), m, tasks = await setup(dut, two=True)
    await c.reset()
    out = await c.scan(0, 31)
    if out == b.idcode or m.scans[-1][1] == 32:
        missed.append("clock_too_few")
    await stop(tasks)

    assert not missed, f"missed injected mistakes: {missed}"


@cocotb.test()
async def false_alarms(dut):
    """Legal but unusual JTAG traffic at exact timing limits."""
    await settle()
    # Exact asymmetric clock limits: 20 ns high / 35.5 ns low and 35.5 ns high / 20 ns low, delay=15.
    for high in (20, 35.5):
        c, (a,), m, tasks = await setup(dut, period=55.5, high=high, delay=15)
        await c.reset()
        assert await c.scan(0, 32) == a.idcode
        # Back-to-back scans via Update-DR -> Select-DR (without visiting Idle).
        await c.scan(2, 4, ir=True)
        for tms, tdi in [(1, 0), (0, 0), (0, 0)]:  # select_dr -> capture_dr -> shift_dr
            await c.pulse(tms, tdi)
        for i in range(8):
            await c.pulse(int(i == 7), (0xa5 >> i) & 1)
        await c.pulse(1)  # exit1_dr -> update_dr
        await c.pulse(1)  # update_dr -> select_dr directly!
        await c.pulse(0)  # capture_dr
        await c.pulse(0)  # shift_dr
        out = 0
        for i in range(8):
            out |= (await c.pulse(int(i == 7), 0)) << i
        await c.pulse(1)  # update_dr
        await c.pulse(0)  # idle
        assert out == 0xa5
        # Zero-shift scan (Capture-DR -> Exit1-DR -> Update-DR -> Idle).
        for tms in (1, 0, 1, 1, 0):
            await c.pulse(tms)
        await stop(tasks)
        m.report.clean()
