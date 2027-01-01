"""Loopback, programmer/target transactions, and isolated bad wire traces."""
import os
from contextlib import asynccontextmanager

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Report, Timebase, delay, pin, settle
from device import Checker, Programmer, Receiver, SOURCE, Target, frame


async def trace(pins, out):
    clk, data = pins
    out.write("$timescale 1ps $end\n$scope module pdi $end\n")
    out.write("$var wire 1 ! CLK $end\n$var wire 1 ? DATA $end\n")
    out.write("$upscope $end\n$enddefinitions $end\n")
    while True:
        out.write(f"#{int(get_sim_time('ps'))}\n{clk.read()}!\n{data.read()}?\n")
        await First(clk.change(), data.change())


@asynccontextmanager
async def bus(dut, hz=1_000_000, ppm=0, jitter=0, target=True, enable=False, probe=True, capture=None, **options):
    def pins(driver=None):
        return [pin(dut, i, driver) for i in (0, 1)]

    def enabled():
        return [int(dut.pin[1].dev[d].en.value) for d in (0, 1)]

    await settle()
    host = Programmer(pins(0), Timebase(ppm, jitter), hz)
    dev = Target(pins(1), enable=enable) if target else None
    check = Checker(pins(), Report(), enable=enable, enables=enabled if probe else None, **options)
    await settle()
    tasks = [cocotb.start_soon(check.run())]
    if dev:
        tasks.append(cocotb.start_soon(dev.run()))
    if capture:
        out = open(capture, "w")
        tasks.append(cocotb.start_soon(trace(pins(), out)))
    await delay(.001)
    try:
        yield host, dev, check
    finally:
        check.finish()
        for task in tasks:
            task.cancel()
        if capture:
            out.close()
        host.clk.release()
        host.data.release()
        pin(dut, 1, 1).release()
        await settle()


@cocotb.test()
async def all_bytes(dut):
    async with bus(dut, hz=24_000_000, ppm=500, jitter=.25, target=False, commands=False) as (p, _, m):
        rx = Receiver([pin(dut, i) for i in (0, 1)])
        task = cocotb.start_soon(rx.receive(256, timeout_ns=200_000))
        await p.send_break()
        await p.send_break(21)
        await p.send(range(256))
        assert await task == m.bytes == bytes(range(256))
        assert m.breaks == 2
    m.report.clean()


@cocotb.test()
async def instructions(dut):
    async with bus(dut, hz=2_000_000, ppm=-500, jitter=1, enable=True,
                   capture=os.getenv("PDI_VCD")) as (p, t, m):
        await p.enable()
        cases = [
            ("81", "00"), ("c1 59", ""), ("81", "01"), ("c2 06", ""), ("82", "06"),
            ("e0 ff 88 d8 cd 45 ab 89 12", ""), ("80", "02"), ("c0 02", ""), ("80", "00"),
            ("4a 56 34 12 aa bb cc", ""), ("0a 56 34 12", "aa bb cc"),
            ("6b fe ff ff ff", ""), ("a1 01 00", ""), ("65 21 43 65 87", ""),
            ("2b", "02 00 00 00"), ("6b fe ff ff ff", ""), ("a0 01", ""), ("25", "21 43 65 87"),
            ("68 40", ""), ("2b", "40 00 00 00"), ("60 99", ""), ("20", "99"), ("c1 00", ""), ("81", "00"),
        ]
        for request, answer in cases:
            expected = bytes.fromhex(answer)
            reply = await p.transfer(bytes.fromhex(request), len(expected))
            assert reply == expected, (request, reply)
        assert m.transactions == t.transactions
        assert m.bytes == b"".join(bytes.fromhex(req + " " + ans) for req, ans in cases)
        assert t.memory[0x123456] == 0xaa and t.memory[0] == 0x65
    m.report.clean()


@cocotb.test()
async def rates_and_guards(dut):
    for hz, ppm, jitter in [(10_000, 0, 0), (1_000_000, -500, 2), (24_000_000, 500, .25), (25_000_000, 0, 0)]:
        async with bus(dut, hz, ppm, jitter) as (p, t, m):
            for reg, guard in enumerate((128, 64, 32, 16, 8, 4, 2, 2)):
                await p.transfer([0xc2, reg])
                start = get_sim_time("ps")
                assert await p.transfer([0x82], 1) == bytes([reg])
                duration = (get_sim_time("ps") - start) / 1000
                expected = (12 + guard + 12 + 1) * 1e9 / hz / (1 + ppm * 1e-6)
                assert abs(duration - expected) < 2 * jitter + .2, (duration, expected)
            assert m.transactions == t.transactions
        m.report.clean()


@cocotb.test()
async def partial_pointer_and_sizes(dut):
    async with bus(dut) as (p, t, m):
        await p.send([0x6b, 1, 2, 3, 4])
        await p.send([0x68, 0x80])
        assert await p.transfer([0x2b], 4) == bytes([0x80, 2, 3, 4])
        for a in range(4):
            addr = [0x10, 0x20, 0x30, 0x40][:a+1]
            for b in range(4):
                size = (a << 2) | b
                data = [0x12, 0x34, 0x56, 0x78][:b+1]
                await p.send([0x40 | size, *addr, *data])
                assert await p.transfer([size, *addr], len(data)) == bytes(data)
        assert t.memory[0x04030210] == 0x12
        assert t.memory[0x40302013] == 0x78
        assert m.transactions == t.transactions
    m.report.clean()


@cocotb.test()
async def break_recovery(dut):
    async with bus(dut) as (p, t, m):
        await p.send([0xc2])
        bad = frame(6)
        bad[9] ^= 1
        await p.bits(bad)
        await p.send([0xc2, 5])
        assert t.cs[2] == 0
        await p.send_break()
        await p.send_break(20)
        await p.send([0xa3, 0xff, 0xff, 0xff, 0xff])
        await p.send_break()
        assert await p.transfer([0x82], 1) == b"\x00"
        assert m.transactions == t.transactions
        assert m.breaks == 3
    m.report.expect("PARITY")


@cocotb.test()
async def negatives(dut):
    for rule in [*SOURCE, "STOP2", "SHORT2", "NO-REPLY"]:
        hz = {"FAST": 25_100_000, "SLOW": 9999}.get(rule, 1_000_000)
        enable = rule in ("LEAD", "LATE", "ENABLE")
        async with bus(dut, hz, target=False, enable=enable, probe=rule == "TURN") as (p, _, m):
            if rule in ("LEAD", "LATE"):
                await p.enable(999 if rule == "LEAD" else 101001)
            elif rule == "ENABLE":
                await delay(2000)
                await p.bits([1] * 15 + [0] + [1] * 16)
            elif rule in ("SLOW", "FAST"):
                await p.bits([1, 1])
            elif rule == "EDGE":
                await p.cycle(1)
                p.data.drive(0)
                await delay(100)
                p.data.drive(1)
                await delay(100)
            elif rule == "TURN":
                pin(dut, 1, 1).drive(1)
                await p.cycle(1)
            elif rule in ("PARITY", "STOP", "STOP2"):
                bad = frame(0x82)
                bad[{"PARITY": 9, "STOP": 10, "STOP2": 11}[rule]] ^= 1
                await p.bits(bad)
            elif rule in ("GUARD", "RETURN"):
                await p.send([0xc2, 6, 0x82])
                await p.bits([1] * (1 if rule == "GUARD" else 2))
                await p.send([6])
                if rule == "RETURN":
                    await p.send([0xc1, 0])
            elif rule == "OPCODE":
                await p.send([0x2c])
            elif rule == "REG":
                await p.send([0xc2, 8])
            elif rule == "REPEAT":
                await p.send([0xa0, 1, 0xa0])
            elif rule == "SHORT":
                await p.bits([0] * 11)
            elif rule == "SHORT2":
                await p.send([0x4f, 0])
            elif rule == "NO-REPLY":
                try:
                    await p.transfer([0x81], 1)
                except TimeoutError:
                    pass
                else:
                    assert False, "read without a target succeeded"
            else:
                raise AssertionError(rule)
        m.report.expect({"STOP2": "STOP", "SHORT2": "SHORT", "NO-REPLY": "SHORT"}.get(rule, rule))
        assert all("AU " in v.text or "DS40002058A" in v.text for v in m.report.violations)


@cocotb.test()
async def reserved_encodings(dut):
    # Fig. 32-14: fixed bit 4, reserved ptr mode, CS indexes, REPEAT and KEY suffixes.
    legal = {0xe0}
    for base, count in [(0, 16), (0x20, 12), (0x40, 16), (0x60, 12), (0x80, 3), (0xa0, 4), (0xc0, 3)]:
        legal.update(range(base, base + count))
    async with bus(dut) as (p, t, m):
        for op in sorted(set(range(256)) - legal):
            before = len(m.report.violations)
            await p.send([op])
            assert len(m.report.violations) == before + 1, hex(op)
            await p.send_break()
        assert await p.transfer([0x81], 1) == b"\x00"
        assert m.transactions == t.transactions == [(0x81, b"", b"\x00")]
    m.report.expect("OPCODE")


@cocotb.test()
async def glitch_and_bad_receiver_frame(dut):
    async with bus(dut, target=False, commands=False) as (p, _, m):
        await p.cycle(1)
        p.clk.drive(0)
        await delay(50)
        p.data.drive(0)
        await delay(50)
        p.data.drive(1)
        await delay(400)
        p.clk.drive(1)
        await delay(500)
    m.report.expect("EDGE")
    async with bus(dut, target=False, commands=False) as (p, _, m):
        rx = Receiver([pin(dut, i) for i in (0, 1)])
        bad = frame(0x55)
        bad[-1] = 0
        task = cocotb.start_soon(p.bits(bad))
        try:
            await rx.receive()
        except ValueError as exc:
            assert exc.args == (("STOP",),)
        else:
            assert False, "receiver accepted a missing second stop"
        await task
    m.report.expect("STOP")
