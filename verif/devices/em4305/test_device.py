"""Run directly with Python for the cocotb tests on wires.v."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))

import cocotb
from cocotb.simtime import get_sim_time

from common import Report, Timebase, delay, pin, set_wire, settle
from device import (Checker, Command, Config, DISABLE, ERR, FrameError, LOGIN, OK, PROTECT, READ,
                    Reader, Receiver, Reply, Tag, Transmitter, WRITE)


async def wires(dut):
    for i in range(2):
        set_wire(dut, i, pull=0)
        pin(dut, i, 0).release()
    await settle()
    return pin(dut, 0, 0), pin(dut, 1, 0)


def monitor(dut, cfg, both=False, timeout_ns=20_000_000):
    checker = Checker(pin(dut, 0), Report(), cfg, pin(dut, 1) if both else None, timeout_ns)
    return checker, cocotb.start_soon(checker.run())


@cocotb.test()
async def known_patterns(dut):
    # Fig.10 Read word 0. Table 12 word 0x80000001, independent parity.
    assert Command(READ, 0).bits() == list(map(int, "010010000000"))
    bits = "00101" "1010000" "100000001" "000000000" "000000000" "000000011" "100000010"
    assert Command(WRITE, 5, 0x80000001).bits() == list(map(int, bits))
    mod, _ = await wires(dut)
    rx = cocotb.start_soon(Receiver(pin(dut, 0)).receive(1e6))
    # AN604010 p.1 timings, written directly as field stop lengths.
    for level, clocks in [(0, 4), (1, 32), (0, 17), (1, 15), (0, 49), (1, 15),
                          (0, 17), (1, 15), (0, 49), (1, 15)] + [(0, 17), (1, 15)] * 6:
        mod.drive(level)
        await delay(clocks * 8000)
    mod.drive(0)
    assert await rx == Command(READ, 0)


@cocotb.test()
async def round_trip(dut):
    mod, ret = await wires(dut)
    for hz, enc in [(100_000, "manchester"), (150_000, "biphase")]:
        for divider in (8, 16, 32, 40, 64):
            cfg = Config(hz, divider=divider, encoding=enc, first=100, on=17, off=23)
            reader = Reader(mod, pin(dut, 1), cfg, Timebase(ppm=350, jitter_ns=50))
            tag = Tag(pin(dut, 0), ret, cfg, Timebase(ppm=-250, jitter_ns=100))
            checker, task = monitor(dut, cfg, True)
            cases = [
                (Command(READ, 7), Reply(True, 0x84218f01)),
                (Command(READ, 15), Reply(True, 0)),
                (Command(WRITE, 3, 0x0180ff7f), Reply()),
                (Command(LOGIN, data=0xf09db34e), Reply(False)),
                (Command(PROTECT, data=0x40aa), Reply()),
                (Command(DISABLE, data=0xffffffff), Reply(False)),
                (Command(DISABLE, data=0xffffffff), None),
            ]
            for cmd, reply in cases:
                answer = cocotb.start_soon(tag.answer(reply, 2e6))
                assert await reader.exchange(cmd) == reply
                assert await answer == cmd
                await delay(50_000)
            checker.report.clean()
            assert checker.commands == [cmd for cmd, _ in cases]
            assert checker.replies == [reply for _, reply in cases]
            task.cancel()


CAPTURE = [Command(WRITE, 9, 0x12345678), Command(LOGIN, data=0xa505721c),
           Command(PROTECT, data=0x3800), Command(DISABLE, data=0xffffffff), Command(READ, 9), Command(READ, 8)]


async def _trace(wire, file):
    start = int(get_sim_time("ps"))
    while True:
        await wire.change()
        file.write(f"#{int(get_sim_time('ps')) - start + 1}\n{wire.read()}!\n")


@cocotb.test()
async def gated_carrier(dut):
    rf, _ = await wires(dut)
    cfg = Config(carrier=True)
    tx = Transmitter(rf, cfg, Timebase(ppm=-100, jitter_ns=20))
    rx = Receiver(pin(dut, 0), cfg)
    checker, task = monitor(dut, cfg)
    path = os.getenv("EM4305_VCD")
    if path:
        file = open(path, "w")
        file.write("$timescale 1ps $end\n$scope module em4305 $end\n$var wire 1 ! rf $end\n"
                   "$upscope $end\n$enddefinitions $end\n#0\n0!\n")
        trace = cocotb.start_soon(_trace(pin(dut, 0), file))
    try:
        for cmd in CAPTURE:
            result = cocotb.start_soon(rx.receive(2e6))
            await tx.send(cmd)
            await tx.field(True, 310)
            assert await result == cmd
        checker.report.clean()
        assert checker.commands == CAPTURE
    finally:
        task.cancel()
        if path:
            trace.cancel()
            file.close()


async def rejected(wire, rule):
    try:
        await Receiver(wire).receive(2e6)
    except FrameError as e:
        assert {v.rule for v in e.violations} == {"EM-" + rule}
        return
    raise AssertionError(f"receiver accepted {rule}")


async def negative(dut, rule, bits, cfg=Config()):
    mod, _ = await wires(dut)
    checker, task = monitor(dut, Config())
    result = cocotb.start_soon(rejected(pin(dut, 0), rule))
    await Transmitter(mod, cfg).send_bits(bits)
    await delay(5e6)
    await result
    checker.report.expect("EM-" + rule)
    assert not checker.commands
    task.cancel()


@cocotb.test()
async def bad_carrier(dut):
    rf, _ = await wires(dut)
    cfg = Config(hz=150_000, carrier=True)
    checker, task = monitor(dut, cfg)
    tx = Transmitter(rf, cfg)
    # Forty cycles at 166.7 kHz before the first stop. The rest is in range.
    for _ in range(40):
        rf.drive(1)
        await delay(3000)
        rf.drive(0)
        await delay(3000)
    await tx.send(Command(READ, 0))
    await delay(1e6)
    checker.report.expect("EM-RF")
    task.cancel()


@cocotb.test()
async def bad_timing(dut):
    bits = Command(WRITE, 5, 0x12345678).bits()
    for first in (31, 101):
        await negative(dut, "FIRST", bits, Config(first=first))
    for on in (16, 19):
        await negative(dut, "ON", bits, Config(on=on))
    for off in (13, 24):
        await negative(dut, "OFF", bits, Config(off=off))
    await negative(dut, "LENGTH", bits[:19])


@cocotb.test()
async def bad_fields(dut):
    for rule, positions in [("START", [0]), ("PARITY", [4]), ("RESERVED", [9, 11]),
                            ("ADDRESS", [11]), ("ROW", [20]), ("COLUMN", [52]), ("STOP", [56])]:
        bits = Command(WRITE, 9, 0x12345678).bits()
        for pos in positions:
            bits[pos] ^= 1
        await negative(dut, rule, bits)
    for code in ("0000", "0110", "1111"):
        await negative(dut, "COMMAND", [0] + list(map(int, code)) + [0] * 7)
    bits = Command(DISABLE, data=0xffffffff).bits()
    bits[5:] = Command(PROTECT, data=0x0000ffff).bits()[5:]
    await negative(dut, "DISABLE", bits)


@cocotb.test()
async def bad_replies(dut):
    for rule in ("EDGE", "PREAMBLE", "CODE", "REPLY", "ROW", "COLUMN", "STOP"):
        mod, ret = await wires(dut)
        cfg = Config(encoding="manchester")
        checker, task = monitor(dut, cfg, True, 2e6)
        cmd = Command(READ, 0) if rule in ("ROW", "COLUMN", "STOP") else Command(WRITE, 7, 42)
        await Transmitter(mod, cfg).send(cmd)
        await delay(100_000)
        if rule == "PREAMBLE":
            await Tag(pin(dut, 0), ret, cfg).send_bits(ERR[:6] + [1, 0])
        elif rule in ("CODE", "EDGE"):
            for i, bit in enumerate(OK):
                ret.drive(bit)
                skew = 8000 if i == 3 and rule == "EDGE" else 0
                await delay(128_000 + skew)
                ret.drive(bit if i == 3 and rule == "CODE" else 1 - bit)
                await delay(128_000 - skew)
            ret.drive(0)
        elif rule != "REPLY":
            bits = Reply(True, 0x20).bits()
            bits[{"ROW": 16, "COLUMN": 44, "STOP": 52}[rule]] ^= 1
            await Tag(pin(dut, 0), ret, cfg).send_bits(bits)
        await delay(3e6)
        checker.report.expect("EM-" + rule)
        task.cancel()


@cocotb.test()
async def resynchronize(dut):
    mod, _ = await wires(dut)
    cfg = Config(first=32, off=14)
    checker, task = monitor(dut, cfg)
    tx = Transmitter(mod, cfg)
    await tx.send_bits(Command(WRITE, 0, 0).bits()[:13])
    await tx.send(Command(READ, 10))
    await delay(1e6)
    checker.report.expect("EM-LENGTH")
    assert checker.commands == [Command(READ, 10)]
    task.cancel()


@cocotb.test()
async def all_addresses(dut):
    mod, _ = await wires(dut)
    cfg = Config(hz=134_200, off=14)
    checker, task = monitor(dut, cfg)
    tx = Transmitter(mod, cfg)
    expected = []
    for address in range(16):
        for cmd in (Command(READ, address), Command(WRITE, address, 0x0000fffe)):
            expected.append(cmd)
            await tx.send(cmd)
    await delay(1e6)
    checker.report.clean()
    assert checker.commands == expected
    task.cancel()


@cocotb.test()
async def carrier_exchange(dut):
    rf, ret = await wires(dut)
    cfg = Config(carrier=True, divider=8)
    reader = Reader(rf, pin(dut, 1), cfg)
    tag = Tag(pin(dut, 0), ret, cfg)
    checker, task = monitor(dut, cfg, True)
    commands = [Command(READ, 9), Command(READ, 8), Command(READ, 3)]
    for cmd in commands:
        reply = Reply(True, 0xa1510203)
        answer = cocotb.start_soon(tag.answer(reply, 2e6))
        assert await reader.exchange(cmd) == reply
        assert await answer == cmd
    checker.report.clean()
    assert checker.commands == commands
    task.cancel()


@cocotb.test()
async def timeouts(dut):
    mod, _ = await wires(dut)
    try:
        await Receiver(pin(dut, 0)).receive(1e6)
    except TimeoutError:
        pass
    else:
        raise AssertionError("accepted idle wire")
    checker, task = monitor(dut, Config())
    await delay(1)
    mod.drive(1)
    await delay(1e6)
    checker.report.expect("EM-FIRST")
    task.cancel()


@cocotb.test()
async def lost_carrier(dut):
    rf, _ = await wires(dut)
    cfg = Config(carrier=True)
    checker, task = monitor(dut, cfg)
    await Transmitter(rf, cfg).send_bits(Command(READ, 8).bits()[:-1])
    await delay(1e6)
    checker.report.expect("EM-LENGTH")
    assert not checker.commands
    task.cancel()


def replay(decoder_path, vcd):
    """Supply the VCD edges to unmodified sigrok pd.py without installing libsigrokdecode."""
    import runpy
    from types import SimpleNamespace

    sys.modules["sigrokdecode"] = SimpleNamespace(Decoder=object, SRD_CONF_SAMPLERATE=0, OUTPUT_ANN=0)
    decoder = runpy.run_path(decoder_path)["Decoder"]()
    decoder.options = {option["id"]: option["default"] for option in decoder.options}
    decoder.samplenum = 0
    frames, bits = [], []

    def wait(condition):
        assert condition == {0: "e"}
        for line in stream:
            if line.startswith("#"):
                decoder.samplenum = int(line[1:])
            if line.strip() in ("0!", "1!") and decoder.samplenum:
                return (int(line[0]),)
        raise EOFError

    def put(start, end, output, annotation):
        kind, labels = annotation
        if kind == 0:
            bits.append(int(labels[0]))
        if kind == 3:
            frames.append(bits.copy())
            bits.clear()
        if kind == 5:
            assert "failed" not in labels[0] and "error" not in labels[0]

    decoder.wait, decoder.put, decoder.register = wait, put, lambda kind: 0
    decoder.start()
    decoder.metadata(0, 10**12)
    with open(vcd) as stream:
        try:
            decoder.decode()
        except EOFError:
            pass
    expected = [cmd.bits() for cmd in CAPTURE]
    # The last Read ends in a one. sigrok emits ones only at a subsequent gap.
    assert frames[:-1] == expected[:-1] and frames[-1] == expected[-1][:-1]
    print("sigrok matched five complete bit streams and the first 11 bits of Read 8")


if __name__ == "__main__":
    from common import run_self_test

    if "EM4305_PD" in os.environ:
        os.environ.setdefault("EM4305_VCD", str(HERE / "sim_build" / "em4305.vcd"))
    if "EM4305_VCD" in os.environ:
        os.environ["EM4305_VCD"] = str(Path(os.environ["EM4305_VCD"]).resolve())
    run_self_test(HERE, "test_device")
    if "EM4305_PD" in os.environ:
        replay(os.environ["EM4305_PD"], os.environ["EM4305_VCD"])
