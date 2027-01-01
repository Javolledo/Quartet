"""Run with the project Python, from the repository root or this directory."""
import os
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))
    from common import run_self_test

    run_self_test(HERE, "test_device")
    sys.exit()

from common import Report, delay, pin, settle
from device import Card, Checker, Host, Receiver, SDHC, command, response


async def bus(dut, mode="default", power_up=False, **kwargs):
    await settle()
    host = Host(pin(dut, 0, 0), pin(dut, 1, 0), **kwargs)
    await delay(1)
    check = Checker(pin(dut, 0), pin(dut, 1), Report(), mode, power_up)
    check.driven = lambda: int(check.cmd.used.value)
    cocotb.start_soon(check.run())
    await delay(1)
    return host, check


async def record(clk, cmd, path):
    with open(path, "w") as out:
        print("$timescale 1ps $end\n$scope module sd $end\n$var wire 1 ! clk $end", file=out)
        print('$var wire 1 " cmd $end\n$upscope $end\n$enddefinitions $end', file=out)
        while True:
            print(f'#{int(get_sim_time("ps"))}\n{cmd.read()}"\n{clk.read()}!', file=out)
            await First(clk.change(), cmd.change())


@cocotb.test()
async def identification(dut):
    host, check = await bus(dut, "ident", True, hz=399_000, ppm=500, jitter_ns=1)
    card = Card(pin(dut, 0), pin(dut, 1, 1), SDHC(rca=0x1234), jitter_ns=0.5)
    cocotb.start_soon(card.run())
    if path := os.getenv("SD_VCD"):
        cocotb.start_soon(record(check.clk, check.cmd, path))
    await host.idle(74)
    addr = 0x12340000
    script = [
        (0, 0, None), (8, 0x1aa, 0x1aa), (55, 0, 0x120), (41, 0x40ff8000, 0xc0ff8000),
        (2, 0, card.reply.cid), (3, 0, addr | 0x500), (9, addr, card.reply.csd),
        (10, addr, card.reply.cid), (7, addr, 0x700), (13, addr, 0x900), (16, 512, 0x900),
        (55, addr, 0x920), (6, 2, 0x920), (55, addr, 0x920), (51, 0, 0x920),
        (55, addr, 0x920), (13, 0, 0x920), (6, 0xffffff, 0x900), (7, 0, None),
    ]
    for index, arg, value in script:
        assert await host.command(index, arg) == value
    await delay(1)
    check.finish()
    check.report.clean()
    assert card.commands == [(i, a) for i, a, _ in script]
    assert not card.rejected
    assert [f for k, f in check.frames if k != "CMD"] == [response(i, v) for i, _, v in script if v is not None]
    assert check.frames[1:3] == [("CMD", bytes.fromhex("48000001aa87")), ("R7", bytes.fromhex("08000001aa13"))]
    assert check.frames[6] == ("R3", bytes.fromhex("3fc0ff8000ff"))
    assert check.frames[8] == ("R2", bytes.fromhex("3f035344544553543110123456780181f1"))


@cocotb.test()
@cocotb.parametrize(case=[("ident", 100_000, 0, 0, 2), ("ident", 400_000, 0, 0, 64),
                          ("default", 25_000_000, 0, 0, 2), ("high", 50_000_000, 0, 0, 64),
                          ("high", 48_000_000, -500, 0.2, 3)])
async def corners(dut, case):
    mode, hz, ppm, jitter, gap = case
    host, check = await bus(dut, mode, hz=hz, ppm=ppm, jitter_ns=jitter)
    card = Card(pin(dut, 0), pin(dut, 1, 1), lambda i, arg: arg ^ 0xffffffff, gap, jitter_ns=jitter, mode=mode)
    cocotb.start_soon(card.run())
    for arg in (0x00000000, 0xffffffff, 0xaaaaaaaa, 0x55555555):
        assert await host.command(13, arg) == arg ^ 0xffffffff
    check.finish()
    check.report.clean()


@cocotb.test()
async def raw_samples_and_crc_examples(dut):
    # All three vectors from Part 1 v6.00 §4.5.
    host, check = await bus(dut)
    assert command(0) == bytes.fromhex("400000000095")
    assert command(17) == bytes.fromhex("510000000055")
    assert response(17, 0x900) == bytes.fromhex("110000090067")
    rx = Receiver(check.clk, check.cmd)
    sample = cocotb.start_soon(rx.receive(timeout_ns=150_000))
    await host.send(command(0))
    assert await sample == command(0)
    await host.idle()
    long = response(2, (1 << 120) - 1)

    async def monitor():
        assert await rx.receive() == command(2)
        return await rx.receive(17)

    sample = cocotb.start_soon(monitor())
    await exchange(dut, host, command(2), long)
    assert await sample == long
    check.finish()
    check.report.clean()


@cocotb.test()
async def bad_crc_then_recovery(dut):
    host, check = await bus(dut)
    card = Card(pin(dut, 0), pin(dut, 1, 1))
    cocotb.start_soon(card.run())
    bad = bytes.fromhex("48000001aa85")
    await host.send(bad)
    await host.idle(70)
    assert card.rejected == [bad] and not card.commands
    assert await host.command(8, 0x155) == 0x155
    check.finish()
    check.report.expect("CRC")


async def exchange(dut, host, req, reply, gap=5, tail=8, delay_ns=8, mode="default"):
    card = Card(pin(dut, 0), pin(dut, 1, 1), delay_ns=delay_ns, mode=mode)

    async def once():
        assert await card.receive() == req
        await card.send(reply, gap)

    task = cocotb.start_soon(once())
    await host.send(req)
    await host.idle(gap + len(reply) * 8 + tail)
    await task


@cocotb.test()
@cocotb.parametrize(rule=["DIR", "END", "CRC", "VHS", "APP", "OCR", "ECHO", "R3", "INDEX", "LENGTH",
                          "POWER", "TAIL", "NCC", "NRC", "NID", "NCR", "OUT-H", "OUT-V", "WIDTH", "ACK"])
async def broken_token_or_gap(dut, rule):
    host, check = await bus(dut, "high" if rule == "OUT-H" else "default", rule == "POWER", hz=5_000_000)
    bad = {
        "DIR": response(13, 0), "END": bytes.fromhex("400000000094"), "CRC": bytes.fromhex("400000000097"),
        "VHS": command(8, 0x3aa), "LENGTH": command(0)[:5],
    }
    if rule in bad:
        await host.send(bad[rule])
        if rule != "LENGTH":
            await host.idle()
    elif rule in ("POWER", "TAIL", "NCC"):
        if rule == "POWER":
            await host.idle(73)
        await host.send(command(0))
        await host.idle(8 if rule == "POWER" else 7)
        if rule == "NCC":
            await host.command(0)
    elif rule in ("APP", "R3", "OCR"):
        if rule != "APP":
            await exchange(dut, host, command(55), response(55, 0x120))
        reply = response(41, 0xc0ff8000)
        if rule == "R3":
            reply = reply[:-1] + b"\xfd"
        if rule == "OCR":
            await host.send(command(41, 0x40ff8001))
            await host.idle()
        else:
            await exchange(dut, host, command(41, 0x40ff8000), reply)
    elif rule == "WIDTH":
        await exchange(dut, host, command(55), response(55, 0x920))
        await exchange(dut, host, command(6, 1), response(6, 0x920))
    elif rule == "ACK":
        await exchange(dut, host, command(55), response(55, 0x100))
    elif rule == "NID":
        await exchange(dut, host, command(2), response(2, 0), gap=4)
    elif rule == "INDEX":
        await exchange(dut, host, command(13), response(16, 0))
    elif rule == "ECHO":
        await exchange(dut, host, command(8, 0x1aa), response(8, 0x1ab))
    else:
        await exchange(dut, host, command(13), response(13, 0x900), gap=1 if rule == "NCR" else 5,
                       tail=7 if rule == "NRC" else 8, delay_ns={"OUT-H": 2, "OUT-V": 15}.get(rule, 8),
                       mode="high" if rule == "OUT-H" else "default")
        if rule == "NRC":
            await host.command(0)
    check.finish()
    check.report.expect(rule)
    assert all("§" in v.text for v in check.report.violations)


@cocotb.test()
async def no_response(dut):
    host, check = await bus(dut)
    try:
        await host.command(8, 0x1aa)
    except TimeoutError:
        pass
    else:
        raise AssertionError("host accepted a missing response")
    check.report.expect("NCR")


@cocotb.test()
@cocotb.parametrize(rule=["LOW", "HIGH", "PERIOD", "SETUP", "HOLD"])
async def broken_edge(dut, rule):
    host, check = await bus(dut)
    clk, cmd = host.clk, host.cmd
    await delay(20)
    cmd.drive(0)
    await delay(4 if rule == "SETUP" else 10)
    clk.drive(1)
    await delay(4)
    if rule == "HOLD":
        cmd.drive(1)
    await delay({"HIGH": 5, "PERIOD": 15}.get(rule, 36))
    clk.drive(0)
    await delay({"LOW": 9, "PERIOD": 20}.get(rule, 40))
    clk.drive(1)
    await delay(10)
    check.report.expect(rule)


@cocotb.test()
async def turnaround_driven_high(dut):
    host, check = await bus(dut)
    card = Card(pin(dut, 0), pin(dut, 1, 1), lambda index, arg: 0x900)
    cocotb.start_soon(card.run())
    await host.send(command(13))
    host.cmd.drive(1)
    await host.tick()
    await host.idle(4 + 48 + 8)
    check.finish()
    check.report.expect("TURN")


@cocotb.test()
async def corrupt_register(dut):
    host, check = await bus(dut)
    card = Card(pin(dut, 0), pin(dut, 1, 1))

    async def once():
        assert await card.receive() == command(2)
        frame = bytearray(response(2, 0))
        frame[1] ^= 0x80
        await card.send(frame, 5)

    task = cocotb.start_soon(once())
    try:
        await host.command(2)
    except ValueError as exc:
        assert "CRC" in str(exc)
    else:
        raise AssertionError("corrupt CID returned as good")
    await task
    check.finish()
    check.report.expect("CRC")


@cocotb.test()
async def unsupported_voltage(dut):
    host, check = await bus(dut, "ident")
    card = Card(pin(dut, 0), pin(dut, 1, 1))
    cocotb.start_soon(card.run())
    assert await host.command(8, 0x2aa) is None
    assert await host.command(8, 0x1aa) == 0x1aa
    assert card.commands == [(8, 0x2aa), (8, 0x1aa)]
    check.finish()
    check.report.clean()
