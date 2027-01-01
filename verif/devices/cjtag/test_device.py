"""Loopback and independent wire stimuli on wires.v."""
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, ReadOnly

from common import Report, Timebase, delay, pin, set_wire, settle
from device import Checker, Receiver, SOURCES, Target, Transmitter


async def setup(dut, period=200, high=None, ppm=0, jitter=0, probes=True, online=False, target=True, **kw):
    def pins(driver):
        return [pin(dut, i, driver) for i in (0, 1)]

    set_wire(dut, 0)
    set_wire(dut, 1, rise_ns=10000)  # hold a low level through the high half-cycle
    tx = Transmitter(pins(0), Timebase(ppm, jitter), period, high)
    tap = Target(pins(1), Timebase(-ppm, jitter, 2), online=online, **kw)
    enables = (tx.io.driver.en, tap.io.driver.en) if probes else None
    chk = Checker(pins(None), Report(), enables, online)
    rx = Receiver(pins(None), online)
    await settle()
    tasks = [cocotb.start_soon(x.run()) for x in ([tap] if target else []) + [chk, rx]]
    await settle()
    return tx, tap, chk, rx, tasks


async def stop(tasks):
    for task in tasks:
        task.cancel()
    await settle()


async def capture(ck, io, file):
    """Two resolved pins only. Set CJTAG_VCD to keep the loopback traces."""
    file.write("$timescale 1ps $end\n$scope module cjtag $end\n"
               "$var wire 1 ! TCKC $end\n$var wire 1 \" TMSC $end\n"
               "$upscope $end\n$enddefinitions $end\n")
    while True:
        file.write(f'#{int(get_sim_time("ps"))}\n{ck.read()}!\n{io.read()}"\n')
        await First(ck.change(), io.change())
        await ReadOnly()


@cocotb.test()
async def loopback(dut):
    await settle()
    for period, ppm, jitter, long in [(100, 0, 0, False), (101, 1000, .2, True), (1000, -1000, .4, False)]:
        c, a, m, rx, tasks = await setup(dut, period, ppm=ppm, jitter=jitter, probes=period != 1000)
        file = None
        if os.getenv("CJTAG_VCD"):
            file = Path(f"sim_build/scan-{period}.vcd").open("w")
            tasks.append(cocotb.start_soon(capture(c.ck, c.io, file)))
        first = cocotb.start_soon(rx.receive())
        await c.activate(long)
        assert a.mode == "scan" and a.state == "idle"
        assert await c.scan(0x87654321, 32) == 0x12345001
        assert await c.scan(2, 4, ir=True) == 1
        assert await c.scan(0xa6, 8) == 0
        assert a.data == 0xa6
        assert await c.scan(0x31, 8) == 0xa6
        assert await c.scan(15, 4, ir=True) == 1
        assert await c.scan(0x2d, 6) == 0x1a
        expected = [("dr", 32, 0x87654321, 0x12345001), ("ir", 4, 2, 1),
                    ("dr", 8, 0xa6, 0), ("dr", 8, 0x31, 0xa6), ("ir", 4, 15, 1), ("dr", 6, 0x2d, 0x1a)]
        assert await first == expected[0]
        assert await rx.receive() == expected[1]
        assert rx.scans == m.scans == a.scans == expected
        m.finish()
        m.report.clean()
        await stop(tasks)
        if file:
            file.close()


@cocotb.test()
async def pause_reset_and_reselect(dut):
    await settle()
    c, a, m, rx, tasks = await setup(dut, ir_width=5, data_width=13)
    await c.activate()
    assert await c.scan(2, 5, ir=True, pause_at=2) == 1
    assert await c.scan(0x19a6, 13, pause_at=7) == 0
    assert await c.scan(0, 0) == 0
    assert a.data == 0x19a6
    await c.reset()
    assert await c.scan(0, 32) == a.idcode
    await c.escape(4)
    await c.clock(1)
    assert a.mode == "off"
    await c.escape(7)
    for bit in (0, 0, 1, 1, 0, 0, 0, 1, 0, 0, 0, 0):
        await c.clock(bit)
    assert a.mode == "scan"
    await c.scan(2, 5, ir=True)
    assert await c.scan(0, 13) == 0x19a6
    assert rx.scans == m.scans == a.scans
    assert rx.scans[:3] == [("ir", 5, 2, 1), ("dr", 13, 0x19a6, 0), ("dr", 0, 0, 0)]
    m.finish()
    m.report.clean()
    await stop(tasks)


@cocotb.test()
async def limits(dut):
    await settle()
    for high, launch in [(40, 6), (60, 20)]:
        c, a, m, rx, tasks = await setup(dut, 100, high, delay=launch, disable=20)
        await c.activate()
        assert await c.scan(0, 32) == a.idcode
        await c.clock(0, advanced=True, launch=c.low - 7)
        await c.clock(1, advanced=True, launch=2)
        await c.clock(None)
        m.finish()
        m.report.clean()
        await stop(tasks)


def expect(m, rule):
    m.finish()
    m.report.expect(rule)
    assert all(SOURCES[rule] in v.text for v in m.report.violations)


@cocotb.test()
async def timing_errors(dut):
    await settle()
    for rule, kwargs in [
        ("PERIOD", dict(period=99)), ("LOW", dict(high=161)), ("HIGH", dict(high=39)),
        ("VALID", dict(delay=5)), ("VALID", dict(delay=21)), ("DISABLE", dict(disable=21)),
        ("SETUP", {}), ("HOLD", {}),
    ]:
        c, _, m, _, tasks = await setup(dut, **kwargs)
        await c.activate()
        if rule in ("SETUP", "HOLD"):
            await c.clock(0, advanced=True, launch=1 if rule == "HOLD" else c.low - 6)
            await c.clock(0, advanced=True)
            await c.clock(None)
        expect(m, rule)
        await stop(tasks)


@cocotb.test()
async def format_errors(dut):
    await settle()
    for rule, word, width in [
        ("OAC", 0x08d, 12), ("EC", 0x09c, 12), ("CP", 0x18c, 12),
        ("GLOBAL", 0x4000000c, 36), ("GLOBAL", 0x4800010c, 36), ("ACT", 0x08c, 11),
        ("ESC", 0x08c, 12),
    ]:
        c, a, m, _, tasks = await setup(dut)
        await c.escape(2 if rule == "ESC" else 6)
        for i in range(width):
            await c.clock(word >> i & 1)
        assert a.mode != "scan"
        expect(m, rule)
        await c.activate()
        assert await c.scan(0, 32) == a.idcode
        await stop(tasks)
    c, _, m, _, tasks = await setup(dut)
    await c.activate()
    await c.clock(0, advanced=True)
    expect(m, "PACKET")
    await stop(tasks)


@cocotb.test()
async def bad_response(dut):
    await settle()
    c, a, m, _, tasks = await setup(dut, online=True, target=False)
    for bit in (1, 1, 0, 0, 0, 1, 1, 0):
        await c.clock(1, advanced=True)
        await c.clock(bit, advanced=True)
        c.ck.drive(0)
        await delay(12)
        a.io.drive(0)  # wrong Capture-IR
        await delay(88)
        c.ck.drive(1)
        await delay(10)
        a.io.release()
        await delay(90)
    expect(m, "IR-CAP")
    await stop(tasks)

    c, _, m, _, tasks = await setup(dut, online=True)
    await c.clock(1, advanced=True)
    await c.clock(0, advanced=True)
    await c.clock(1, advanced=True)  # both drive one, invisible on the resolved wire
    expect(m, "TURN")
    await stop(tasks)


@cocotb.test()
async def ownership(dut):
    await settle()
    c, _, m, _, tasks = await setup(dut, online=True)
    await c.clock(1)  # probe fails to release between nTDI and TMS
    await c.clock(0, advanced=True)
    await c.clock(None)
    expect(m, "TURN")
    await stop(tasks)

    c, _, m, _, tasks = await setup(dut, online=True, target=False)
    await c.pulse(0)
    expect(m, "TURN")  # no driver in TDO
    await stop(tasks)

    c, a, m, _, tasks = await setup(dut, online=True, target=False)
    tasks[-1].cancel()  # only the checker should see the deliberately unresolved line
    await delay(10)
    a.io.drive(0)
    await delay(10)
    a.io.release()
    await delay(10)
    expect(m, "TURN")
    await stop(tasks)


@cocotb.test()
async def reset_during_packet(dut):
    await settle()
    c, a, m, rx, tasks = await setup(dut)
    await c.activate()
    for bit in (1, 0, 0, 0):
        await c.pulse(bit)
    await c.clock(0, advanced=True)
    await c.activate(long=True)
    assert await c.scan(0, 32) == a.idcode
    assert rx.scans == [("dr", 32, 0, a.idcode)]
    m.finish()
    m.report.clean()
    await stop(tasks)
