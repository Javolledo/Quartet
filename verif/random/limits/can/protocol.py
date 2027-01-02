"""How late the bus may answer the CAN controller, for its README. Not a test: it prints what it measures.

    .venv/bin/python -B verif/bench/run.py verif/random/limits/can
"""
import importlib.util
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parents[2] / "can"
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location("random_can", HERE / "protocol.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)


@cocotb.test()
@cocotb.parametrize(rate=(1_000_000, 500_000, 125_000), ppm=(0, 100, -100, -500, -2000, 6250, -6250))
async def delay(dut, rate, ppm):
    """From the transmit pin to the bus and back to the receive pin. The chip and another node send at the same time, lose and win the
    arbitration, and give the acknowledge. Without any error on both sides the delay is good. The chip has its clock 100 ppm the other way."""
    good, worst = [], []
    for percent in (0, 5, 10, 15, 20, 25, 30, 40, 50, 55, 60, 65, 70, 75):
        s = sessions.sessions.Session("can limits", percent)
        c = dict(rate=rate, pins="two", thread=0, neighbours=0, chip_ppm=-100 if ppm > 0 else 100 if ppm else 0, nodes=1, node_ppm=[ppm, 0, 0], jitter=0,
                 delay=percent / 100, tec=0, rec=0, errors=0, load=1, slow_host=500, lonely=False, frames=0, rounds=0)
        async with sessions.Rig(dut, s, c) as rig:
            rig.watch.cancel()                          # only the counters of both ends count here
            node, bit = rig.nodes[0], rig.bit
            for i in range(12):
                ours = sessions.Message(0x2AA ^ 1 << i % 11 if i % 3 else 0x155, bytes([i, 0, 255, 85, 0, 0, 255, 255]), dlc=8)
                theirs = sessions.Message(0x2AA, bytes([255, 0, i, 170, 255, 255, 0, 0]), dlc=8)
                await rig.chip.host(lambda link: sessions.can.Can(link, rig.port).start(ours.identifier, ours.data))
                for _ in range(2 + 2 * (i % 2)):
                    try:
                        await node.attempt(theirs if i % 2 else None, timeout_ns=40 * bit)
                    except (TimeoutError, sessions.FalseStart):
                        pass
                await rig.chip.host(lambda link: sessions.can.Can(link, rig.port).cancel())
                await sessions.delay(200 * bit)
                while await rig.chip.host(lambda link: sessions.can.Can(link, rig.port).receive()):
                    pass
            status = await rig.chip.host(lambda link: sessions.can.Can(link, rig.port).status())
            # One missing acknowledge can be from before the other node listened
            bad = node.errors or status.errors > 1 or status.errors and status.last_error != "acknowledge"
            (worst if bad else good).append(percent)
    limit = min(worst, default=75)
    print(f"RESULT {rate} bit/s, other node {ppm} ppm: no error up to {max((p for p in good if p < limit), default=None)} % of a bit, first error at {limit} %")
