"""How short the preamble can be for the 10BASE-T port, for its README. Not a test: it prints what it measures.

    .venv/bin/python -B verif/bench/run.py verif/random/limits/eth10

802.3, 4.2.9: the receiver drops the bits until the start pattern, and does not ask for a number of them. A transceiver may lose 5 (14.2.1.2).
"""
import importlib.util
import os
import random
from pathlib import Path

import cocotb

PHASE = os.getenv("QUARTET_PHASE")

SESSIONS = Path(__file__).resolve().parents[2] / "eth10/protocol.py"
spec = importlib.util.spec_from_file_location("sessions_eth10", SESSIONS)
eth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eth)


@cocotb.test()
@cocotb.parametrize((("gap", "sending"), [(96, True), (96, False), (47, False)]), preamble=(51, 49, 47, 45, 43, 40, 32, 24, 16, 8))
async def shortest_preamble(dut, gap, sending, preamble, ppm=-100):
    """Bursts of 12 frames of 64 to 67 bytes with the shortest gap. How many are lost?"""
    came, total = await bursts(dut, gap, sending, preamble, ppm)
    print(f"RESULT gap {gap}, {'sending' if sending else 'quiet'}, preamble {preamble} bits: {total - came} of {total} frames are lost")


async def bursts(dut, gap, sending, preamble, ppm, count=6):
    rng = random.Random(preamble)
    sessions = eth.sessions
    s = sessions.Session("eth10", 3)
    if PHASE is not None:
        os.environ["QUARTET_PHASE"] = PHASE
    c = dict(thread=0, pages=3, longest_send=128, longest_receive=128, neighbours=0, chip_ppm=ppm, ppm=-ppm, jitter=4, repeater=gap < 96)
    async with eth.Rig(dut, s, c) as rig:
        came = total = 0
        for _ in range(count):
            if sending:
                async def talk():
                    for _ in range(9):
                        await rig.host(lambda net: net.send(rng.randbytes(rng.choice((60, 61, 100, 124)))))
                task = rig.spawn(talk())
                await eth.delay(rng.uniform(5_000, 90_000))
            for _ in range(12):
                data = rng.randbytes(60 + rng.randrange(4))
                frame = data + eth.device.fcs(data)
                lead = [(preamble - 1 - i) % 2 for i in range(preamble)]
                await rig.line.send(eth.Item(frame, lead + eth.bits_of(b"\xd5" + frame), preamble, gap + rng.choice((0, 0, rng.random()))))
                total += 1
            if sending:
                await task
            await eth.delay(150_000)
            while await rig.host(lambda net: net.receive()) is not None:
                came += 1
    return came, total
