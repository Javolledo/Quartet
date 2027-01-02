"""A fault of examples/spacewire/receive.s: after an error in the middle of a stream at 10 Mbit/s, ErrorWait is too short.

    .venv/bin/python -B verif/bench/run.py verif/timing/faults/spacewire_wait

The FIFO is cleared after ErrorReset has started, 28 clocks for each character. The test fails while the fault is there."""
import importlib.util
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from common import delay

FOLDER = Path(__file__).resolve().parents[4] / "examples" / "spacewire"
sys.path.insert(0, str(FOLDER))
spec = importlib.util.spec_from_file_location("spacewire_protocol", FOLDER / "protocol.py")
spacewire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spacewire)
STATE = "c0.data%d" % (spacewire.ds.STATUS + 1)            # 0 ErrorReset, 1 ErrorWait, 2 Ready


async def error_wait(dut, stream):
    """Clears the line with one escape error. Returns the time in ErrorReset and in ErrorWait, in us."""
    async with spacewire.Rig(dut, check=False) as rig:
        async def peer():
            for _ in range(6):
                await rig.node.send_packet(bytes(range(200)))

        async def reader():
            while True:
                await rig.host("packets")
                await delay(1000)
        tasks = [rig.chip.spawn(peer()), rig.chip.spawn(reader())] if stream else []
        await delay(60_000)
        rig.chip.spawn(rig.node.inject_escape_error("ESC"))
        times = []
        for state in range(3):
            await rig.chip.until(STATE, state, 0xFFFF, 400_000)
            times.append(get_sim_time("ns") / 1000)
        for task in tasks:
            task.cancel()
    reset, wait = times[1] - times[0], times[2] - times[1]
    print("RESULT ErrorReset %.2f us, ErrorWait %.2f us" % (reset, wait), flush=True)
    return reset, wait


@cocotb.test()
async def error_wait_idle(dut):
    assert 11.64 <= (await error_wait(dut, False))[1] <= 14.33


@cocotb.test()
async def error_wait_stream(dut):
    assert 11.64 <= (await error_wait(dut, True))[1] <= 14.33
