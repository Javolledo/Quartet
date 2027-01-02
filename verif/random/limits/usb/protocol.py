"""How much jitter the USB keyboard takes, for its README. Not a test: it prints what it measures.

    .venv/bin/python -B verif/bench/run.py verif/random/limits/usb
"""
import importlib.util
import random
import sys
from pathlib import Path

import cocotb

FAULTS = Path(__file__).resolve().parents[2] / "faults/usb/protocol.py"
spec = importlib.util.spec_from_file_location("faults_usb", FAULTS)
faults = importlib.util.module_from_spec(spec)
spec.loader.exec_module(faults)
usb, rig, answer = faults.usb, faults.rig, faults.answer


@cocotb.test()
@cocotb.parametrize(ppm=(0, 14900, -14900))
async def jitter(dut, ppm, hz=60_000_000):
    """Tables 7-5 and 7-9 ask for 75 ns from one edge to the next and 45 ns for pairs. Here both grow together, every edge at one of its ends,
    until one of 40 requests is not understood."""
    rng, good = random.Random(5), 0
    async with rig(dut, chip_ppm=ppm, hz=hz) as r:
        await faults.reset(r)
        for tenths in range(10, 60, 5):
            r.wire.jitter, missed = tenths / 10, 0
            for _ in range(40):
                await answer(r, usb.token_bits(usb.SETUP, 0, 0), 18 + rng.random())
                body = rng.choice((bytes(8), b"\xff" * 8, bytes([0x80, 6, 0, 1, 0, 0, 0xFC, 0]), rng.randbytes(8)))
                if usb.unspecified(body) or body[1] == 5:
                    continue
                raw, _ = await answer(r, usb.data_bits(usb.DATA0, body), 2 + 5 * rng.random())
                missed += raw is None
            if missed:
                break
            good = tenths / 10
        print(f"RESULT {hz} Hz, clock {ppm} ppm: all understood up to {75 * good:.0f} ns to the next edge and {45 * good:.0f} ns for pairs; "
              f"with {tenths / 10:.1f} times the limits {missed} of 40 are lost")


@cocotb.test()
@cocotb.parametrize(ppm=(0, 14900, -14900), jitter=(0, .5, 1), hz=(60_000_000, 51_000_000))
async def both_low_in_the_edges(dut, ppm, jitter, hz):
    """Each edge has both lines low for a time, up to the 210 ns of table 7-10. The chip takes its bits from D- alone, so its edges come early
    or late by half of that. How long can it be, beside the jitter and the clock?"""
    rng, good = random.Random(6), 0
    async with rig(dut, chip_ppm=ppm, hz=hz) as r:
        await faults.reset(r)
        r.wire.jitter = jitter
        for gap in range(30, 211, 20):
            missed = 0
            for _ in range(60):
                await answer(r, usb.token_bits(usb.SETUP, 0, 0), 18 + rng.random(), gap=gap)
                body = rng.choice((bytes(8), b"\xff" * 8, bytes([0x80, 6, 0, 1, 0, 0, 0xFC, 0]), rng.randbytes(8)))
                if usb.unspecified(body) or body[1] == 5:
                    continue
                raw, _ = await answer(r, usb.data_bits(usb.DATA0, body), 2 + 5 * rng.random(), gap=gap, more=rng.choice((0, .95)))
                missed += raw is None
            if missed:
                break
            good = gap
        print(f"RESULT {hz} Hz, clock {ppm} ppm, jitter {jitter}: all understood with both lines low for {good} ns; with {gap} ns {missed} of 60 are lost")


def ends_in_k(bits):
    return usb.stuffed(bits)[0].count(0) % 2 == 0           # SYNC has 7 edges


BODY = next(body for body in (bytes([0x80, 6, 0, 1, 0, 0, n, 0]) for n in range(8, 64)) if ends_in_k(usb.data_bits(usb.DATA0, body)))


@cocotb.test()
@cocotb.parametrize(ppm=[-14900, -10000, 0, 14900])
async def shortest_end_after_one_bit_more(dut, ppm):
    """A hub may stretch the last bit by up to one more (7.1.9.1), so the end can come at any place between two samples of the chip. The receiver
    has to take both lines low for 670 ns as an end (table 7-10), and with a slow clock a bit of the chip is longer than that. Only after K:
    after J the fall of D- starts the bit of the chip again. So these are data that end in K."""
    rng, lost = random.Random(7), {}
    async with rig(dut, chip_ppm=ppm) as r:
        await faults.reset(r)
        for width in (670, 680, 690):
            for _ in range(500):
                raw, _ = await answer(r, usb.token_bits(usb.SETUP, 0, 0), 18 + rng.random())
                raw, _ = await answer(r, usb.data_bits(usb.DATA0, BODY), 3, width=width, more=rng.uniform(.3, .95))
                lost[width] = lost.get(width, 0) + (raw is None)
    print(f"RESULT clock {ppm} ppm: of 500 ends after a stretched bit are lost, by their length in ns: {lost}")


@cocotb.test()
@cocotb.parametrize(hz=(60_000_000, 59_000_000, 58_500_000, 51_000_000), ppm=(0, -14900))
async def latest_answer(dut, hz, ppm):
    """7.1.18.1: the answer starts 6.5 bits after the end of the packet at most, 7.5 with a fixed cable. With the shortest end, 670 ns, and both
    lines low for some time in each edge."""
    rng = random.Random(8)
    async with rig(dut, chip_ppm=ppm, hz=hz) as r:
        await faults.reset(r)
        for bits in (usb.token_bits(usb.SETUP, 0, 0), usb.data_bits(usb.DATA0, usb.setup_bytes(0, 9, 1, 0, 0)), usb.token_bits(usb.IN, 0, 0), usb.octets([usb.ACK])):
            await answer(r, bits, 2 if len(bits) < 9 or len(bits) > 24 else 18)
        await r.offer()
        await usb.delay(300_000)
        r.wire.jitter, latest = .5, {}
        for gap in (0, 100, 180):
            for _ in range(250):                        # without our ACK the same report comes each time
                raw, turn = await answer(r, usb.token_bits(usb.IN, 0, 1), 18 + rng.random(), gap=gap, width=670)
                latest[gap] = max(latest.get(gap, 0), round(turn or 0, 2))
        assert raw and len(raw) == 11, raw
    print(f"RESULT {hz} Hz, clock {ppm} ppm: latest answer in bits, by the time with both lines low in an edge, in ns: {latest}")
