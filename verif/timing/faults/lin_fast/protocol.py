"""A fault of examples/lin/commander.s: over 312,500 bit/s the start bit of a byte that follows another one is short.

    .venv/bin/python -B verif/bench/run.py verif/timing/faults/lin_fast

The driver takes up to 400,000. Between two bytes the program comes late to the deadline of the start edge, and the next edge is
in time again. The test fails while the driver takes a rate with which a bit is more than 4 clocks short."""
import importlib.util
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Edge

FOLDER = Path(__file__).resolve().parents[4] / "examples" / "lin"
sys.path.insert(0, str(FOLDER))
spec = importlib.util.spec_from_file_location("lin_protocol", FOLDER / "protocol.py")
lin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lin)


async def worst_edge(dut, baud):
    """Sends 8 bytes, and returns how far an edge is from a whole number of half bits after the one before, in clocks."""
    half = 30e6 / baud
    async with lin.Chip(dut, {lin.BUS: 0}) as chip:
        bench = lin.Bench(chip, baud=baud, check=False)
        chip.pull(lin.BUS, rise_ns=100)
        times = []

        async def watch():
            last = int(dut.enable.value) & 1
            while True:
                await Edge(dut.enable)
                now = int(dut.enable.value) & 1
                if now != last:
                    times.append(get_sim_time("ns") * 0.06)
                last = now
        await bench.load()
        chip.spawn(watch())
        await bench.host("publish", 0x32, bytes(range(0, 256, 36)))
        await bench.silence()
    gaps = [after - before for before, after in zip(times, times[1:])]
    worst = max(abs(gap - half * round(gap / half)) for gap in gaps)
    print("RESULT %d baud: %d edges, the worst one is %.1f clocks from its place, with a bit of %.1f" % (
        baud, len(times), worst, 2 * half), flush=True)
    return worst


@cocotb.test()
async def at_312_kbit(dut):
    assert await worst_edge(dut, 312_500) <= 4.1


@cocotb.test()
async def at_400_kbit(dut):
    assert await worst_edge(dut, 400_000) <= 4.1
