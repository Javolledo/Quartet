import cocotb
from cocotb.triggers import Timer

from common import Report, Timebase, pin, settle
from device import Checker, Controller, Flash, Format, LIS3DH, Sensor, Target, W25Q64


async def setup(dut, fmt=Format(), timing=LIS3DH, model=Target, ppm=0, jitter=0, target=None,
                probe=True, **kw):
    def pins(d):
        return [pin(dut, i, d) for i in range(4)]
    ctrl = Controller(pins(0), Timebase(ppm, jitter), fmt, **kw)
    slave = model(pins(1), Timebase(-ppm, jitter, 2), fmt=fmt, **(target or {}))
    slave.so.release()
    await settle()
    ckw = dict(so_driven=dut.pin[3].used) if probe else {}
    check = Checker(pins(None), Report(), fmt, timing, **ckw)
    tasks = [cocotb.start_soon(x.run()) for x in (check, slave)]
    return ctrl, slave, check, tasks


async def stop(tasks):
    await Timer(60, "ns")
    for task in tasks:
        task.cancel()
    await settle()


@cocotb.test()
async def formats(dut):
    await settle()
    for mode in range(4):
        for width in range(4, 33):
            for lsb in (False, True):
                fmt = Format(mode, width, lsb)
                ppm = 500 if lsb else -500
                c, s, m, tasks = await setup(dut, fmt, ppm=ppm, jitter=.1, period=101)
                mask = (1 << width) - 1
                tx = [0x93f1c35a & mask, mask, 1]
                rx = await c.transfer(tx)
                await stop(tasks)
                assert rx == [0] + tx[:-1]
                assert s.transactions == [tx]
                assert m.transactions == [list(zip(tx, rx))]
                m.report.clean()


@cocotb.test()
async def profiles(dut):
    await settle()
    c, s, m, tasks = await setup(dut, model=Sensor, period=100, lead=5, lag=20)
    assert (await c.transfer([0x8f, 0]))[-1] == 0x33
    await c.transfer([0x60, 0x52, 0x97])
    assert (await c.transfer([0xe0, 0, 0]))[1:] == [0x52, 0x97]
    await stop(tasks)
    m.report.clean()
    for mode in (0, 3):
        c, s, m, tasks = await setup(dut, Format(mode), W25Q64, Flash, period=20,
                                     high=9, idle=50, lead=10, lag=4)
        assert (await c.transfer([159, 0, 0, 0]))[1:] == [239, 64, 23]
        addr = [0, 1, 255]
        await c.transfer([2] + addr + [0])
        assert (await c.transfer([3] + addr + [0]))[-1] == 255
        for op, payload, expected in [(2, [0x33, 4], 0x33), (2, [0x55], 0x11), (32, [], 255)]:
            await c.transfer([6])
            assert (await c.transfer([5, 0]))[-1] == 2
            await c.transfer([op] + addr + payload)
            assert (await c.transfer([5, 0]))[-1] & 1
            await Timer(s.duration[op], "ns")
            assert (await c.transfer([5, 0]))[-1] == 0
            assert (await c.transfer([3] + addr + [0]))[-1] == expected
            assert (await c.transfer([3, 0, 1, 0, 0]))[-1] == (255 if op == 32 else 4)
        await stop(tasks)
        m.report.clean()


@cocotb.test()
async def fast_flash(dut):
    await settle()
    # Legal input timing with output delay exceeding the sampling budget.
    # A slow MISO path must not lose the MOSI command or address.
    c, s, m, tasks = await setup(dut, Format(3), W25Q64, Flash, period=8,
                                 target=dict(delay=6))
    await c.transfer([6])
    await c.transfer([2, 0, 0, 0, 0x55])
    assert s.busy
    await Timer(s.duration[2], "ns")
    assert s.mem[0] == 0x55
    await stop(tasks)
    m.report.clean()
    for period, ppm in [(7.52, 0), (7.53, 500), (10, -500)]:
        c, s, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=period,
                                     ppm=ppm, target=dict(delay=2), idle=11)
        for _ in range(2):
            assert (await c.transfer([159, 0, 0, 0]))[1:] == [239, 64, 23]
        await stop(tasks)
        m.report.clean()


@cocotb.test()
async def callable_release(dut):
    await settle()
    for disable in (50, 51):
        c, s, m, tasks = await setup(dut, target=dict(disable=disable, initial=0xff))
        # A release at the pull level changes only the enable.
        m.so_driven = lambda: int(s.so.driver.en.value)
        assert await c.transfer([0]) == [0xff]
        await stop(tasks)
        if disable == 50:
            m.report.clean()
        else:
            m.report.expect("SO-Z")


@cocotb.test()
async def fast_read(dut):
    await settle()
    for mode in (0, 3):
        c, s, m, tasks = await setup(dut, Format(mode), W25Q64, Flash, period=7.52,
                                     idle=9, target=dict(delay=2))
        s.mem[-1], s.mem[0] = 0x12, 0x34
        # The controller adds 1 ns to idle. The second select is exactly 10 ns later.
        for dummy in (0, 0xff):
            assert await c.transfer([0x0b, 0x7f, 255, 255, dummy, 0, 0]) == [255]*5 + [0x12, 0x34]
        await stop(tasks)
        m.report.clean()
    for period, idle, rule in [(7.4, 9, "PERIOD"), (7.52, 8, "IDLE")]:
        c, s, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=period,
                                     idle=idle, target=dict(delay=2))
        for _ in range(2):
            await c.transfer([0x0b, 0, 0, 0, 0, 0])
        await stop(tasks)
        m.report.expect(rule)

    c, s, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=8,
                                 target=dict(delay=2, program_ns=220))
    await c.transfer([6])
    await c.transfer([2, 0, 0, 0, 0x55])
    assert s.busy
    assert (await c.transfer([0x0b, 0, 0, 0, 0, 0]))[-1] == 255
    assert not s.busy
    assert (await c.transfer([0x0b, 0, 0, 0, 0, 0]))[-1] == 0x55
    await stop(tasks)
    m.report.clean()


@cocotb.test()
async def negatives(dut):
    await settle()
    for rule, kw in [
        ("LEAD", dict(lead=4)), ("LAG", dict(lag=19)), ("PERIOD", dict(period=99)),
        ("SI-S", dict(high=116)), ("SI-H", dict(high=10)),
        ("SO-H", dict(target=dict(delay=4))), ("SO-V", dict(target=dict(delay=51))),
        ("SO-Z", dict(target=dict(disable=51))), ("WORD", {}), ("CPOL", {}),
        ("IDLE", dict(idle=45)), ("DUTY", dict(period=20, high=8))]:
        if rule in ("IDLE", "DUTY"):
            kw.update(timing=W25Q64, target=dict(delay=4))
        c, s, m, tasks = await setup(dut, **kw)
        if rule == "CPOL":
            c.ck.drive(0)
            await Timer(5, "ns")
            c.cs.drive(0)
            await Timer(10, "ns")
        else:
            tx = [2, 0, 0, 0, 0xaa] if rule == "IDLE" else ([3, 0, 0, 0, 0] if rule == "DUTY" else [0xaa, 0])
            await c.transfer(tx, truncate=int(rule == "WORD"))
            if rule == "IDLE":
                await c.transfer([0])
        await stop(tasks)
        c.cs.drive(1)
        m.report.expect(rule)


@cocotb.test()
async def blind_spots(dut):
    """Injected mistakes that a buggy chip could make."""
    await settle()
    missed = []

    # 1. Simultaneous launch edge and MISO change in the same delta (0 ns SO-H).
    c, _, m, tasks = await setup(dut, target=dict(delay=10))
    tasks[1].cancel()
    c.cs.drive(0)
    await Timer(20, "ns")
    for b in range(8):
        c.ck.drive(0)
        pin(dut, 3, 1).drive(b & 1)  # changes at exact same delta as launch edge
        c.si.drive(b & 1)
        await Timer(50, "ns")
        c.ck.drive(1)
        await Timer(50, "ns")
    c.cs.drive(1)
    pin(dut, 3, 1).release()
    await stop(tasks)
    if "SO-H" not in {v.rule for v in m.report.violations}:
        missed.append("so_h_zero_delay")

    # 2. Simultaneous SCK return-to-idle and CS rising (0 ns LAG).
    c, _, m, tasks = await setup(dut, Format(3), LIS3DH)
    c.cs.drive(0)
    await Timer(20, "ns")
    for b in range(8):
        c.ck.drive(0)
        c.si.drive(b & 1)
        await Timer(50, "ns")
        c.ck.drive(1)
        if b == 7:
            c.cs.drive(1)  # 0 ns lag on final rising edge
        else:
            await Timer(50, "ns")
    await stop(tasks)
    if "LAG" not in {v.rule for v in m.report.violations}:
        missed.append("lag_zero_simultaneous")

    # 3. MISO never released after deselection (even driving 0 opposite pull).
    c, _, m, tasks = await setup(dut, target=dict(disable=100000), probe=True)
    await c.transfer([0x00, 0x00])
    await stop(tasks)
    pin(dut, 3, 1).release()
    if "SO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("so_never_released")

    # 4. MISO released late (51 ns) when final bit matches pull-up (1).
    c, _, m, tasks = await setup(dut, target=dict(disable=51, initial=0xff), probe=True)
    await c.transfer([0xff])
    await stop(tasks)
    if "SO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("so_z_late_matching_pull")

    # 5. MISO driven while deselected before any CS falling.
    c, _, m, tasks = await setup(dut, probe=True)
    pin(dut, 3, 1).drive(1)
    await Timer(20, "ns")
    pin(dut, 3, 1).release()
    await stop(tasks)
    if "SO-Z" not in {v.rule for v in m.report.violations}:
        missed.append("so_driven_while_deselected")

    # 6. One clock too many (9 clocks for 8-bit word).
    c, _, m, tasks = await setup(dut)
    c.cs.drive(0)
    await Timer(20, "ns")
    for b in range(9):
        c.ck.drive(0)
        c.si.drive(b & 1)
        await Timer(50, "ns")
        c.ck.drive(1)
        await Timer(50, "ns")
    c.cs.drive(1)
    await stop(tasks)
    if "WORD" not in {v.rule for v in m.report.violations}:
        missed.append("extra_clock")

    # 7. Mode 0 missing final falling edge (ends with SCK=1).
    c, _, m, tasks = await setup(dut, Format(0))
    c.cs.drive(0)
    await Timer(20, "ns")
    for b in range(8):
        c.si.drive(b & 1)
        await Timer(50, "ns")
        c.ck.drive(1)
        await Timer(50, "ns")
        if b < 7:
            c.ck.drive(0)
    c.cs.drive(1)
    await stop(tasks)
    if "WORD" not in {v.rule for v in m.report.violations}:
        missed.append("missing_final_idle_edge")

    # 8. W25Q64 03h read too fast (19 ns < 20 ns) and 9Fh too fast (7.4 ns < 7.519 ns).
    for op, per, tag in [(3, 19, "w25_03_period"), (0x9f, 7.4, "w25_9f_period")]:
        c, _, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=per,
                                     lead=5, lag=5, idle=60, target=dict(delay=2))
        await c.transfer([op, 0, 0, 0, 0])
        await stop(tasks)
        if "PERIOD" not in {v.rule for v in m.report.violations}:
            missed.append(tag)

    # 9. W25Q64 03h short high pulse (8 ns < 9 ns) and 9Fh short high pulse (3 ns < 3.383 ns).
    for op, per, hi, tag in [(3, 20, 8, "w25_03_duty"), (0x9f, 8, 3, "w25_9f_duty")]:
        c, _, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=per, high=hi,
                                     lead=5, lag=5, idle=60, target=dict(delay=2))
        await c.transfer([op, 0, 0, 0, 0])
        await stop(tasks)
        if "DUTY" not in {v.rule for v in m.report.violations}:
            missed.append(tag)

    # 10. W25Q64 read idle too short (9 ns < 10 ns; transfer adds 1 ns trailing wait).
    c, _, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=20,
                                 lead=5, lag=5, idle=8, target=dict(delay=2))
    await c.transfer([3, 0, 0, 0, 0])
    await c.transfer([3, 0, 0, 0, 0])
    await stop(tasks)
    if "IDLE" not in {v.rule for v in m.report.violations}:
        missed.append("w25_read_idle")

    # 11. Wrong bit order (LSB-first controller talking to MSB-first Sensor).
    c, s, m, tasks = await setup(dut, Format(3, 8, False), LIS3DH, Sensor)
    c.fmt = Format(3, 8, True)
    rx = await c.transfer([0x8f, 0])
    await stop(tasks)
    if rx[-1] == 0x33:
        missed.append("wrong_bit_order")

    # 12. Flash page program without WREN / read while busy ignored.
    c, s, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=20,
                                 lead=5, lag=5, idle=60, target=dict(delay=2))
    await c.transfer([2, 0, 0, 0, 0x12])
    assert s.mem[0] == 0xff
    await c.transfer([6])
    await c.transfer([2, 0, 0, 0, 0x12])
    assert (await c.transfer([3, 0, 0, 0, 0]))[-1] == 0xff  # busy: read returns pulled high
    await stop(tasks)

    assert not missed, f"missed injected mistakes: {missed}"


@cocotb.test()
async def false_alarms(dut):
    """Legal but unusual SPI traffic at datasheet limits."""
    await settle()
    failures = []
    # 1. W25Q64 slow asymmetric clock: 100 ns period, 20 ns high (>= 9 ns = 45% Pc).
    c, _, m, tasks = await setup(dut, Format(0), W25Q64, Flash, period=100, high=20,
                                 lead=3, lag=3, idle=50, target=dict(delay=4))
    assert (await c.transfer([0x9f, 0, 0, 0]))[1:] == [0xef, 0x40, 0x17]
    assert (await c.transfer([3, 0, 0, 0, 0]))[-1] == 0xff
    await stop(tasks)
    if m.report.violations:
        failures.append(("w25_asymmetric_slow_clock", [v.rule for v in m.report.violations[:3]]))

    # 2. LIS3DH back-to-back selections faster than target disable time (IDLE unspecified).
    c, s, m, tasks = await setup(dut, Format(3), LIS3DH, Sensor, period=100,
                                 lead=5, lag=20, idle=10, target=dict(delay=10, disable=30))
    r1 = (await c.transfer([0x8f, 0]))[-1]
    r2 = (await c.transfer([0x8f, 0]))[-1]
    await stop(tasks)
    if (r1, r2) != (0x33, 0x33) or m.report.violations:
        failures.append(("lis3dh_back_to_back", (r1, r2, [v.rule for v in m.report.violations[:3]])))

    # 3. Empty selection in mode 0 must not crash Controller.
    c, _, m, tasks = await setup(dut, Format(0), LIS3DH)
    try:
        assert await c.transfer([]) == []
    except Exception as exc:
        failures.append(("empty_transfer_mode0", repr(exc)))
    await stop(tasks)
    if m.report.violations:
        failures.append(("empty_transfer_violations", [v.rule for v in m.report.violations[:3]]))

    assert not failures, f"false alarms / failures: {failures}"
