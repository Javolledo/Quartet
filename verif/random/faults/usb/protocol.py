"""Regressions for faults found by the random sessions in examples/usb.

    COCOTB_TEST_FILTER=turn_around .venv/bin/python -B verif/bench/run.py verif/random/faults/usb
"""
import importlib.util
import os
import sys
from pathlib import Path

import cocotb

PHASE = os.getenv("QUARTET_PHASE")

HERE = Path(__file__).resolve().parents[2] / "usb"
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("random_usb", HERE / "protocol.py")
usb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usb)

DEVICE = usb.setup_bytes(0x80, 6, 0x0100, 0, 18)


def rig(dut, **changes):
    """The chip and the host of the sessions, without any error: only what `changes` says."""
    s = usb.sessions.Session("usb fault", 1)
    if PHASE is not None:
        os.environ["QUARTET_PHASE"] = PHASE
    settings = dict(thread=0, neighbours=0, hz=60_000_000, wires=("uio0", "uio1"), chip_ppm=0, host_ppm=0, jitter="none", ends=False, edges=False, errors=0,
                    frame=1_000_000, vendor=0x1209, product=1, release=0x0100, name="Quartet", interval=10, self_powered=True, milliamps=100, steps=0)
    return usb.Rig(dut, s, {**settings, **changes})


async def reset(r):
    """Short, for the RTL: the chip takes both lines low as a reset from 2.5 us on."""
    await r.wire.low(20_000)
    await usb.delay(20_000)


async def answer(r, bits, pause=2, **how):
    """Sends these bits, and gives (our answer, bits from the end of the packet to it)."""
    wire = r.wire
    await wire.until(wire.end + pause * usb.BIT)
    await wire.packet(usb.SYNC + usb.stuffed(bits)[0], **how)
    end, r.listening = wire.end, True
    event = await usb.dev.receive(r.pair, r.chip.report, timeout=end + 18 * usb.BIT - usb.ns(), dribble=False)
    await usb.delay(2 * usb.BIT)
    r.listening = False
    if event:
        wire.end = event.end
    return (event.raw, (event.start - end) / usb.BIT) if event else (None, None)


@cocotb.test()
@cocotb.parametrize((("hz", "limit"), [(60_000_000, 6.5), (58_500_000, 6.5), (51_000_000, 7.5)]), width=(670, 1000, 1250), ppm=(0, -14900))
async def turn_around(dut, hz, limit, width, ppm):
    """The answer to an IN of the keys, 6.5 bits after the end of the packet at the latest, or 7.5 with a fixed cable (7.1.18.1), also if the
    end is as short as a receiver has to take it: 670 ns (table 7-9). It was USB-1, and is corrected."""
    worst = {}
    async with rig(dut, hz=hz, chip_ppm=ppm, neighbours=3) as r:
        await reset(r)
        for bits in (usb.token_bits(usb.SETUP, 0, 0), usb.data_bits(usb.DATA0, usb.setup_bytes(0, 9, 1, 0, 0)), usb.token_bits(usb.IN, 0, 0), usb.octets([usb.ACK])):
            await answer(r, bits, 2 if len(bits) < 9 or len(bits) > 24 else 18)
        for given in (False, True):
            if given:
                await r.offer()
                await usb.delay(300_000)
            for i in range(16):
                raw, turn = await answer(r, usb.token_bits(usb.IN, 0, 1), 18 + i / 16, width=width)
                worst[raw[0]] = max(worst.get(raw[0], 0), turn)
    print(f"RESULT width {width} hz {hz} ppm {ppm}: " + ", ".join(f"{usb.NAMES[k]} {v:.2f}" for k, v in worst.items()))
    assert max(worst.values()) <= limit, worst


@cocotb.test()
@cocotb.parametrize(name=["x" * n for n in range(8)] + ["Quartet"])
async def report_at_the_end_of_the_page(dut, name):
    """The host asks for the report with a longer length than its 8 bytes. After them comes an empty packet (8.5.3.2), wherever the driver has
    put the report."""
    async with rig(dut, name=name) as r:
        await reset(r)
        where = [block & 0xFF for block in r.device.reports]
        for bits in (usb.token_bits(usb.SETUP, 0, 0), usb.data_bits(usb.DATA0, usb.setup_bytes(0, 9, 1, 0, 0)), usb.token_bits(usb.IN, 0, 0), usb.octets([usb.ACK])):
            await answer(r, bits, 2 if len(bits) < 9 or len(bits) > 24 else 18)
        await r.offer()                                             # the first report, which goes to the second buffer
        await usb.delay(300_000)
        report, _ = await answer(r, usb.token_bits(usb.IN, 0, 1), 18)
        await answer(r, usb.octets([usb.ACK]), 2)
        await usb.delay(300_000)
        for bits in (usb.token_bits(usb.SETUP, 0, 0), usb.data_bits(usb.DATA0, usb.setup_bytes(0xA1, 1, 0x0100, 0, 64))):
            await answer(r, bits, 2 if len(bits) > 24 else 18)
        got = []
        for _ in range(2):
            raw, _ = await answer(r, usb.token_bits(usb.IN, 0, 0), 18)
            got.append(raw[1:-2].hex())
            await answer(r, usb.octets([usb.ACK]), 2)
        print(f"RESULT name of {len(name)} letters, reports at {where}: {got}")
        assert got == [report[1:-2].hex(), ""], got


@cocotb.test()
@cocotb.parametrize((("pause", "payload"), [(30, "800600030000ffff"), (60, "ff" * 8)]))
async def no_reset_after_a_lost_end(dut, pause, payload):
    """The bits of a token stop in the middle, and no end comes. The data packet after it is lost with it, which is right (8.7.4). But D- is
    low for 6 bits in it, with D+ high, and that is not a reset, which needs both lines low for 2.5 us (7.1.7.5). So the device still has
    its configuration, and answers an IN of the keys with NAK."""
    lost = []
    async with rig(dut) as r:
        await reset(r)
        for cut in (12, 26, 28, 29):
            for bits in (usb.token_bits(usb.SETUP, 0, 0), usb.data_bits(usb.DATA0, usb.setup_bytes(0, 9, 1, 0, 0)), usb.token_bits(usb.IN, 0, 0), usb.octets([usb.ACK])):
                await answer(r, bits, 2 if len(bits) < 9 or len(bits) > 24 else 18)
            await answer(r, usb.token_bits(usb.SETUP, 0, 0), 18, cut=(cut, False))
            await answer(r, usb.data_bits(usb.DATA0, bytes.fromhex(payload)), pause)
            raw, _ = await answer(r, usb.token_bits(usb.IN, 0, 1), 18)
            if raw != bytes([usb.NAK]):
                lost.append(cut)
    print(f"RESULT pause {pause}, {payload}: lost after {lost}")
    assert not lost, lost


@cocotb.test()
@cocotb.parametrize(ppm=(0, 14900))
async def stuffing_before_the_last_bit(dut, ppm):
    """The data of a request end in six ones, the stuffed zero and a one. The stuffed bit is a one too. That is an error of the stuffing, and the
    device does not answer (8.7.1, table 8-10)."""
    body = bytes.fromhex("434706cfbc3b0000")
    async with rig(dut, chip_ppm=ppm) as r:
        await reset(r)
        wired, places = usb.stuffed(usb.data_bits(usb.DATA0, body))
        assert places[-1] == len(wired) - 2 and wired[-1] == 1
        wired[places[-1]] = 1
        await answer(r, usb.token_bits(usb.SETUP, 0, 0), 18)
        await r.wire.until(r.wire.end + 3 * usb.BIT)
        await r.wire.packet(usb.SYNC + wired)
        r.listening = True
        event = await usb.dev.receive(r.pair, r.chip.report, timeout=18 * usb.BIT, dribble=False)
        r.listening = False
        assert event is None, event.raw.hex()


@cocotb.test()
async def short_end_after_k(dut):
    """Table 7-10. Move a 670 ns end across a sample of the slowest clock."""
    bits = usb.data_bits(usb.DATA0, usb.setup_bytes(0x80, 6, 0x0100, 0, 8))
    assert usb.stuffed(bits)[0].count(0) % 2 == 0       # SYNC ends in K
    async with rig(dut, chip_ppm=-14900) as r:
        await reset(r)
        for i in range(80):
            await answer(r, usb.token_bits(usb.SETUP, 0, 0), 18 + i / 80)
            raw, _ = await answer(r, bits, 3, width=670, more=i / 80)
            assert raw == bytes([usb.ACK]), i


@cocotb.test()
@cocotb.parametrize((("hz", "limit"), [(58_500_000, 6.5), (51_000_000, 7.5)]))
async def report_after_slow_edges(dut, hz, limit):
    """7.1.18.1. Check the start of the report with a short end and slow edges."""
    async with rig(dut, hz=hz, chip_ppm=-14900) as r:
        await reset(r)
        for bits in (usb.token_bits(usb.SETUP, 0, 0), usb.data_bits(usb.DATA0, usb.setup_bytes(0, 9, 1, 0, 0)), usb.token_bits(usb.IN, 0, 0), usb.octets([usb.ACK])):
            await answer(r, bits, 2 if len(bits) < 9 or len(bits) > 24 else 18)
        await r.offer()
        await usb.delay(300_000)
        r.wire.jitter = .5
        for i in range(32):
            raw, turn = await answer(r, usb.token_bits(usb.IN, 0, 1), 18 + i / 32, gap=180, width=670)
            assert raw and len(raw) == 11 and 2 <= turn <= limit, (raw, turn)
