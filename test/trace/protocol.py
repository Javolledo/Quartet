"""The three examples with a record of every change at the outputs of the chip, as one hash per example.

Two simulators, or a netlist and the RTL, that give the same hash moved the same pins at the same picoseconds."""
import hashlib
import importlib.util
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, ReadOnly, RisingEdge, ValueChange

from bench import Chip

EXAMPLES = Path(__file__).resolve().parents[2] / "verif/bench/examples"


def example(name):
    spec = importlib.util.spec_from_file_location("example_" + name, EXAMPLES / name / "protocol.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def record(dut, changes):
    signals = (dut.drive, dut.enable, dut.irq, dut.miso, dut.levels)
    start, last = get_sim_time("ps"), None
    # From the first clock edge on. Before it, in the RTL, whether the flip-flops already see the reset
    # depends on how a simulator orders the initial value of rst_n: Icarus does not, Questa does.
    await RisingEdge(dut.clk)
    while True:
        await ReadOnly()                       # the settled value, whatever the order of the delta cycles
        now = " ".join(str(s.value) for s in signals)
        if now != last:
            changes.append(f"{get_sim_time('ps') - start:.0f} {now}")
            last = now
        await First(*(ValueChange(s) for s in signals))


@cocotb.test()
async def trace(dut):
    """One example per simulation, as in the bench: TRACE=uart, i2c or spi. Devices stay on the wires."""
    name = os.environ["TRACE"]
    module, changes = example(name), []
    cocotb.start_soon(record(dut, changes))            # it ends with the test
    if name == "uart":
        async with Chip(dut, {"uio0": 0, "ui3": 1}, ppm=-100) as chip:
            await module.exercise(chip, False, 4)
    else:
        await module.exercise(dut, False)
    digest = hashlib.sha256("\n".join(changes).encode()).hexdigest()[:16]
    print(f"TRACE {name} {len(changes)} {digest}", flush=True)
    if os.environ.get("TRACE_FILE"):
        Path(os.environ["TRACE_FILE"]).write_text("\n".join(changes) + "\n")
