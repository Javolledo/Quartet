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
@cocotb.parametrize(ppm=(0, 14900, -14900), hz=(60_000_000, 54_000_000))
async def jitter(dut, ppm, hz):
    """Tables 7-5 and 7-9 ask for 75 ns from one edge to the next and 45 ns for pairs. Here both grow together, every edge at one of its ends,
    until one of 60 requests is not understood."""
    rng, good = random.Random(5), 0
    async with rig(dut, chip_ppm=ppm, hz=hz) as r:
        await r.reset()
        for tenths in range(0, 60, 2):
            r.wire.jitter, missed = tenths / 10, 0
            for _ in range(60):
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
              f"with {tenths / 10:.1f} times the limits {missed} of 60 are lost")
