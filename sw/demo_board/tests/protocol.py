"""The self-test, unchanged, against the simulated chip: the bench gives it the link, the simulation the pins.

    .venv/bin/python -B verif/bench/run.py sw/demo_board/tests              # the model
    CHIP=rtl .venv/bin/python -B verif/bench/run.py sw/demo_board/tests     # the RTL

Environment: CLUSTERS=1|2 (model only; the default is 1), STAGES=host,pins,... FULL=1 (whole memories and the
slow wave, as on the board), FAULT=name of faults.py, TRACE=file for micropython_check.py, PART=k/n (only the k-th n-th
of the eFPGA configurations: the RTL simulation is slow).
"""
import json
import os
import sys
from pathlib import Path
from time import perf_counter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.task import resume
from cocotb.triggers import SimTimeoutError, with_timeout

import faults
import selftest
from bench import Chip
from common import delay, pin
from quartet import isa


class SimPins:
    """What transport.Pins does on the board, on the wires of the simulation."""

    def __init__(self, chip):
        self.chip = chip
        self.wires = {name: chip.wire(name, 0) for name in isa.READ_PINS[:13] + isa.DRIVE_PINS[8:]}
        self.irq = pin(chip.bus, 22)

    def drive(self, name, level):
        resume(self._drive)(name, level)

    async def _drive(self, name, level):
        self.wires[name].drive(level)
        await delay(100)

    def release(self, name):
        resume(self._release)(name)

    async def _release(self, name):
        self.wires[name].release()
        await delay(100)

    def read(self, name, pull=None):
        return resume(self._read)(name, pull)

    async def _read(self, name, pull):
        if name == "uo2":
            await delay(100)
            return self.irq.read()
        self.wires[name].release()
        self.chip.pull(name, 0 if pull == "down" else 1)
        await delay(100)
        return self.wires[name].read()

    def period_us(self, name, periods):
        return resume(self._period)(name, periods)

    async def _period(self, name, periods):
        edge = self.wires[name]
        try:
            await with_timeout(edge.rising(), 3, "ms")
            start = get_sim_time("ns")
            for _ in range(periods):
                await with_timeout(edge.rising(), 3, "ms")
        except SimTimeoutError:
            return None
        return (get_sim_time("ns") - start) / 1000


def part(load, k, n):
    def loaded():
        images = load()
        images["efpga"] = images["efpga"][k::n]
        return images
    return loaded


@cocotb.test()
async def selftest_on_the_bench(dut):
    hardware = os.getenv("CHIP", "model") != "model"
    fault = os.getenv("FAULT", "")
    stages = tuple(os.getenv("STAGES", ",".join(selftest.STAGES)).split(","))
    trace = os.getenv("TRACE", "")
    if os.getenv("PART"):
        selftest.load_programs = part(selftest.load_programs, *map(int, os.getenv("PART").split("/")))
    async with Chip(dut, {}, clusters=1 if hardware else int(os.getenv("CLUSTERS", 1))) as chip:
        pins = SimPins(chip)
        began, wall = get_sim_time("us"), perf_counter()

        def job(link):
            left, right = faults.apply(fault, link, pins)
            if trace:
                left, right, calls = faults.record(left, right)
            last = [get_sim_time("us")]

            def log(line):              # each stage with the time of the chip that it took
                now = get_sim_time("us")
                print("%s  [%.1f ms]" % (line, (now - last[0]) / 1000), flush=True)
                last[0] = now

            results = selftest.run(left, right, quick=not os.getenv("FULL"), stages=stages, log=log)
            if trace:
                Path(trace).write_text(json.dumps({"quick": not os.getenv("FULL"), "stages": stages,
                                                   "results": results, "calls": calls}))
            return results

        results = await chip.host(job)
        print("self-test: %.1f ms of the chip, %.1f s of simulation" %
              ((get_sim_time("us") - began) / 1000, perf_counter() - wall), flush=True)
    failed = [name for name, entry in results.items() if not entry["ok"] and not entry["skipped"]]
    skipped = [name for name, entry in results.items() if entry["skipped"]]
    for name in failed:
        for error in results[name]["errors"][:int(os.getenv("SHOW", 4))]:
            print("    %s: %s" % (name, error), flush=True)
    print("FAULT %s: failed %s%s" % (fault or "none", ",".join(failed) or "nothing",
                                     ", skipped " + ",".join(skipped) if skipped else ""), flush=True)
    wanted = faults.EXPECTED.get(fault, set()) if fault else set()
    assert set(failed) == wanted, "failed %s, expected %s" % (failed, sorted(wanted))
