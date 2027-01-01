"""The two ends talk to each other, and one mistake on purpose for each rule of the checker.

Wire 0 is MDC and wire 1 is MDIO. With SIGROK_MDIO_PD=<path of decoders/mdio/pd.py of libsigrokdecode> the last test
also runs that decoder on the VCD that it writes, with a stand-in for the module `sigrokdecode`.
"""
import importlib.util
import os
import sys
import types
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Report, Timebase, delay, pin, set_wire, settle
from device import MdioChecker, MdioController, MdioFrame, MdioPhy, MdioReceiver


def pins(dut, device=None):
    return pin(dut, 0, device), pin(dut, 1, device)


async def start(dut, phy=None, rise_ns=0, checker=None, **controller):
    await settle()
    for wire in (0, 1):
        set_wire(dut, wire, pull=wire, rise_ns=rise_ns if wire else 0)
        for device in range(4):
            pin(dut, wire, device).release()
    station = MdioController(*pins(dut, 0), **controller)
    await delay(2000)
    report = Report()
    listener = MdioChecker(*pins(dut), report, **(checker or {}))
    receiver = MdioReceiver(*pins(dut))
    answerer = None if phy is None else MdioPhy(*pins(dut, 1), **phy)
    tasks = [cocotb.start_soon(job.run()) for job in (listener, receiver, answerer) if job is not None]
    await delay(1)
    return station, answerer, receiver, listener, report, tasks


async def stop(listener, tasks):
    await delay(2000)
    listener.finish()
    for task in tasks:
        task.cancel()
    await delay(1)


async def clause22(station, phy, receiver):
    written = await station.write(1, 4, 0xA55A)
    assert written == MdioFrame.write(1, 4, 0xA55A)
    answer = await station.read(1, 4)
    assert answer.data == 0xA55A and answer.answered
    assert (await station.read(1, 2)).data == 0x0007
    assert (await station.read(1, 30)).data == 0, "a register that is not there"
    nobody = await station.read(7, 2)
    assert not nobody.answered and nobody.data == 0xFFFF
    await station.write(31, 31, 0x0000)
    await station.write(1, 0, 0xFFFF)
    await station.write(1, 31, 0x0000)
    assert phy.registers == {2: 0x0007, 4: 0xA55A, 0: 0xFFFF, 31: 0}
    await delay(2000)
    expected = [MdioFrame.write(1, 4, 0xA55A), MdioFrame.read(1, 4, 0xA55A), MdioFrame.read(1, 2, 7),
                MdioFrame.read(1, 30, 0), MdioFrame.read(7, 2, 0xFFFF), MdioFrame.write(31, 31, 0),
                MdioFrame.write(1, 0, 0xFFFF), MdioFrame.write(1, 31, 0)]
    assert receiver.frames == expected
    assert phy.frames == [f for f in expected if f.phy == 1]
    assert [reason for reason, _ in phy.ignored] == ["address", "address"]


@cocotb.test()
async def clause_22_at_every_limit(dut):
    """Shortest period, shortest high or low time, setup and hold of 10 ns, and a PHY as early and as late as allowed."""
    for timing in (dict(), dict(high_ns=160), dict(high_ns=240), dict(high_ns=160, setup_ns=10),
                   dict(hold_ns=10), dict(period_ns=5000)):
        for phy_delay, rise_ns in ((0, 0), (300, 0), (150, 80)):
            station, phy, receiver, listener, report, tasks = await start(
                dut, dict(registers={2: 7}, delay_ns=phy_delay), rise_ns, **timing)
            await clause22(station, phy, receiver)
            await stop(listener, tasks)
            report.clean()
            assert listener.frames == receiver.frames


@cocotb.test()
async def clock_error_and_jitter(dut):
    for ppm in (20_000, -20_000):
        station, phy, receiver, listener, report, tasks = await start(
            dut, dict(registers={2: 7}, delay_ns=290, jitter_ns=50), period_ns=415, timebase=Timebase(ppm, 3.0))
        await clause22(station, phy, receiver)
        await stop(listener, tasks)
        report.clean()


@cocotb.test()
async def clause_45(dut):
    station, phy, receiver, listener, report, tasks = await start(
        dut, dict(address=5, clause=45, registers={(1, 0x8000): 0x1111, (1, 0x8001): 0x2222, (3, 0xFFFF): 3}))
    await station.c45_write(5, 3, 0x1234, 0xBEEF)
    assert (await station.c45_read(5, 3, 0x1234)).data == 0xBEEF
    await station.send(MdioFrame.c45_address(5, 1, 0x8000))
    assert [(await station.send(MdioFrame.c45_read_inc(5, 1))).data for _ in range(2)] == [0x1111, 0x2222]
    assert phy.addresses == {1: 0x8002, 3: 0x1234}, "one address register for each MMD"
    await station.send(MdioFrame.c45_address(5, 3, 0xFFFF))
    assert [(await station.send(MdioFrame.c45_read_inc(5, 3))).data for _ in range(2)] == [3, 3], "it stays at 65535"
    assert not (await station.read(5, 2)).answered, "clause 22 to a clause 45 PHY"
    assert not (await station.c45_read(5, 2, 0)).answered, "an MMD that is not there"
    await stop(listener, tasks)
    report.clean()
    assert receiver.frames[:4] == [MdioFrame.c45_address(5, 3, 0x1234), MdioFrame.c45_write(5, 3, 0xBEEF),
                                   MdioFrame.c45_address(5, 3, 0x1234), MdioFrame.c45_read(5, 3, 0xBEEF)]
    assert receiver.frames[5] == MdioFrame.c45_read_inc(5, 1, 0x1111)


@cocotb.test()
async def preamble_suppression(dut):
    station, phy, _, listener, report, tasks = await start(dut, dict(suppression=True), checker=dict(preamble=1))
    await station.write(1, 4, 1, preamble=32)
    await station.write(1, 5, 2, preamble=0)
    assert (await station.read(1, 5, preamble=0)).data == 2
    assert (await station.read(1, 4, preamble=0, idle=1)).data == 1
    await stop(listener, tasks)
    report.clean()
    assert phy.registers == {4: 1, 5: 2}


@cocotb.test()
async def phy_refuses_what_is_wrong(dut):
    """A short preamble, an operation of no clause and a wrong turnaround change nothing."""
    station, phy, receiver, listener, _, tasks = await start(dut, dict(registers={4: 9}))
    assert not (await station.read(1, 4, preamble=31, idle=0)).answered
    await station.write(1, 4, 0x55, preamble=31, idle=0)
    await station.send(MdioFrame(22, 0, 1, 4, 0x55))
    await station.send(MdioFrame(22, 3, 1, 4, 0x55))
    bits = MdioFrame.write(1, 4, 0x55).bits()
    bits[15] = 1
    await station.send_bits(["z"] + [1] * 32 + bits)
    assert phy.registers == {4: 9} and [reason for reason, _ in phy.ignored] == ["preamble", "preamble", "op", "op", "ta"]
    assert (await station.read(1, 4)).data == 9, "and it is not lost after all that"
    await stop(listener, tasks)
    assert len(receiver.frames) == 6


@cocotb.test()
async def receive_one_frame_or_give_up(dut):
    station, *_, listener, report, tasks = await start(dut)
    receiver = MdioReceiver(*pins(dut))
    assert await receiver.receive(timeout_ns=3000) is None
    frame = cocotb.start_soon(receiver.receive(timeout_ns=100_000))
    await station.write(3, 9, 0x8001)
    assert await frame == MdioFrame.write(3, 9, 0x8001) and frame.result().preamble == 33
    await stop(listener, tasks)
    report.clean()


async def broken(dut, rule, bits=None, phy=None, checker=None, **controller):
    """A write (or the given bits) and then a read, and only `rule` is reported."""
    station, _, _, listener, report, tasks = await start(dut, phy, checker=checker, **controller)
    if bits is None:
        await station.write(1, 4, 0xA55A)
        if phy is not None:
            await station.read(1, 4)
    else:
        await station.send_bits(bits)
    await stop(listener, tasks)
    report.expect(rule)


def idle_and(bits, preamble=32):
    return ["z"] + [1] * preamble + bits


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    await broken(dut, "MDIO-PERIOD", period_ns=395, high_ns=195)
    await broken(dut, "MDIO-HIGH", high_ns=155)
    await broken(dut, "MDIO-LOW", high_ns=245)
    await broken(dut, "MDIO-SETUP", setup_ns=9)
    await broken(dut, "MDIO-HOLD", hold_ns=9)
    await broken(dut, "MDIO-DELAY", phy=dict(delay_ns=310))
    await broken(dut, "MDIO-PRE", idle_and(MdioFrame.write(1, 4, 5).bits(), 30))
    twice = MdioFrame.write(1, 4, 5).bits() * 2                                # suppressed, but without an idle bit
    await broken(dut, "MDIO-PRE", idle_and(twice), checker=dict(preamble=1))
    await broken(dut, "MDIO-ST", idle_and(MdioFrame.c45_write(1, 4, 5).bits()), checker=dict(clauses=(22,)))
    await broken(dut, "MDIO-OP", idle_and(MdioFrame(22, 0, 1, 4, 5).bits()))
    await broken(dut, "MDIO-OP", idle_and(MdioFrame(22, 3, 1, 4, 5).bits()[:14] + [1, 0] + [0] * 16))
    for turnaround in ([1, 1], [0, 0], [0, 1]):
        bits = MdioFrame.write(1, 4, 5).bits()
        bits[14:16] = turnaround
        await broken(dut, "MDIO-TA", idle_and(bits))
    head = MdioFrame.read(1, 4).bits()[:14]
    await broken(dut, "MDIO-TA", idle_and(head + ["z", "z"] + [0] * 16))       # data, but no 0 before it
    await broken(dut, "MDIO-DRIVE", idle_and(head + [1] + ["z"] * 17))
    await broken(dut, "MDIO-FRAME", idle_and(MdioFrame.write(1, 4, 5).bits()[:31]))


@cocotb.test()
async def phy_that_does_not_let_go(dut):
    station, _, _, listener, report, tasks = await start(dut)

    async def stuck():
        for _ in range(1 + 32 + 15):                     # the rising edge of the first turnaround bit
            await pin(dut, 0).rising()
        await delay(100)
        pin(dut, 1, 1).drive(0)
        await pin(dut, 0).rising()
        await delay(100)
        pin(dut, 1, 1).drive(1)                          # the data are all ones, and it stays there

    task = cocotb.start_soon(stuck())
    await station.send_bits(idle_and(MdioFrame.read(1, 4).bits()) + ["z"])
    await stop(listener, tasks + [task])
    report.expect("MDIO-IDLE")


@cocotb.test()
async def two_drivers(dut):
    """A second driver with the same level while the PHY sends, and one with the other level in the preamble."""
    for phase, level, rule in (("data", 0, "MDIO-DRIVE"), ("preamble", 0, "MDIO-CONTENTION")):
        station, _, _, listener, report, tasks = await start(dut, dict(registers={4: 0}))

        async def second():
            for _ in range(10 if phase == "preamble" else 1 + 32 + 20):
                await pin(dut, 0).falling()
            if phase == "preamble":
                await delay(110)                         # MDIO is driven from 100 ns on, and sampled at 200
                pin(dut, 1, 2).drive(level)
                await delay(30)
            else:
                await delay(380)                         # after the PHY has moved, across one rising edge
                pin(dut, 1, 2).drive(level)
                await delay(300)
            pin(dut, 1, 2).release()

        other = cocotb.start_soon(second())
        if phase == "preamble":
            await station.write(1, 4, 5)
        else:
            await station.read(1, 4)
        await stop(listener, tasks + [other])
        report.expect(rule)


async def record(wires, samples):
    while True:
        await First(*[wire.change() for wire in wires])
        await delay(0.001)                               # both wires of this instant
        samples.append((round(get_sim_time("ps")), *[wire.read() for wire in wires]))


def write_vcd(path, samples):
    lines = ["$timescale 1ps $end", "$scope module mdio $end", "$var wire 1 c MDC $end", "$var wire 1 d MDIO $end",
             "$upscope $end", "$enddefinitions $end"]
    for time, clock, data in samples:
        lines += [f"#{time}", f"{clock}c", f"{data}d"]
    path.write_text("\n".join(lines) + "\n")


def sigrok_decode(vcd, decoder_path):
    """Runs the decoder of sigrok on the VCD. Returns its tuples and the texts of its error rows."""
    samples, now, level = [], None, {"c": 0, "d": 1}
    for line in vcd.read_text().splitlines():
        if line.startswith("#"):
            if now is not None:
                samples.append((now, level["c"], level["d"]))
            now = int(line[1:])
        elif line[:1] in "01" and line[1:] in level:
            level[line[1:]] = int(line[0])
    samples.append((now, level["c"], level["d"]))

    class Decoder:
        def register(self, kind):
            return kind

        def put(self, start_sample, end_sample, kind, data):
            if kind == "python":
                found.append(data[0])
            elif data[0] == 4:
                errors.append(data[1][0])

        def wait(self, condition):
            for number, clock, value in edges:
                rising, self.clock = clock and not self.clock, clock
                if rising:
                    self.samplenum = number
                    return clock, value
            raise EOFError

    found, errors, edges = [], [], iter(samples)
    sys.modules["sigrokdecode"] = types.SimpleNamespace(Decoder=Decoder, OUTPUT_ANN="ann", OUTPUT_PYTHON="python")
    spec = importlib.util.spec_from_file_location("sigrok_mdio", decoder_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    decoder = module.Decoder()
    decoder.options, decoder.clock = {"show_debug_bits": "no"}, 0
    decoder.start()
    try:
        decoder.decode()
    except EOFError:
        pass
    return found, errors


@cocotb.test()
async def wires_for_sigrok(dut):
    station, phy, receiver, listener, report, tasks = await start(dut, dict(registers={2: 7}, delay_ns=300))
    samples = [(round(get_sim_time("ps")), 0, 1)]
    tasks.append(cocotb.start_soon(record(pins(dut), samples)))
    await clause22(station, phy, receiver)
    tasks.append(cocotb.start_soon(MdioPhy(*pins(dut, 2), address=5, clause=45).run()))
    await station.c45_write(5, 1, 0x1234, 0xCAFE)
    await station.c45_read(5, 1, 0x1234)
    await station.send(MdioFrame.c45_read_inc(5, 1))
    await stop(listener, tasks)
    report.clean()
    vcd = Path("sim_build/mdio.vcd")
    vcd.parent.mkdir(exist_ok=True)
    write_vcd(vcd, samples)
    decoder = os.environ.get("SIGROK_MDIO_PD")
    if not decoder:
        dut._log.info("SIGROK_MDIO_PD is not set: %s is written and not decoded", vcd.resolve())
        return
    found, errors = sigrok_decode(vcd, decoder)
    # (clause 45, address of the MMD or -1, read, PHYAD, REGAD, data). The decoder gives no tuple for an address frame.
    address, expected = -1, []
    for frame in receiver.frames:
        if frame.clause == 45 and frame.op == 0:
            address = frame.data
            continue
        expected.append((frame.clause == 45, address if frame.clause == 45 else -1, frame.is_read,
                         frame.phy, frame.reg, frame.data))
        address += frame.clause == 45 and frame.op == 2
    # Its only complaint is right: the read that nobody answers has no 0 in the second turnaround bit.
    unanswered = sum(frame.is_read and not frame.answered for frame in receiver.frames)
    assert found == expected and errors == ["TA invalid (bit2)"] * unanswered, (found, expected, errors)
    dut._log.info("sigrok decoded %d frames as the receiver did", len(found))
