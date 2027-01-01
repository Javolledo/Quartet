"""What every device model shares: a pin, a clock of its own and a list of broken rules.

The devices know nothing about the chip. They see wires and time in nanoseconds, never the clock of the chip.
"""
import random
from dataclasses import dataclass, field
from pathlib import Path

from cocotb.simtime import get_sim_time
from cocotb.triggers import FallingEdge, First, RisingEdge, Timer, ValueChange


def delay(ns):
    """Trigger after ns, rounded to the picosecond, which is the step of the simulator."""
    return Timer(max(round(ns * 1000), 1), "ps")


@dataclass
class Violation:
    time_ns: float
    rule: str            # short identifier, the same as in the table of the README of the device
    text: str


@dataclass
class Report:
    """Collects the broken rules of a run. A test ends with report.clean() or report.expect(rule)."""
    violations: list = field(default_factory=list)

    def add(self, rule, text):
        self.violations.append(Violation(get_sim_time("ns"), rule, text))

    def at_least(self, rule, measured, limit):
        if measured < limit:
            self.add(rule, f"{measured:.1f} is below the minimum {limit:.1f}")

    def at_most(self, rule, measured, limit):
        if measured > limit:
            self.add(rule, f"{measured:.1f} is above the maximum {limit:.1f}")

    def clean(self):
        assert not self.violations, "\n".join(f"{v.time_ns:.1f} ns {v.rule}: {v.text}" for v in self.violations[:20])

    def expect(self, rule):
        """For negative controls: the rule must have been broken, and no other."""
        rules = {v.rule for v in self.violations}
        assert rules == {rule}, f"expected only {rule}, got {sorted(rules)}"


class Timebase:
    """The oscillator of one device: off by ppm parts per million, every delay moved by up to +-jitter_ns."""

    def __init__(self, ppm=0.0, jitter_ns=0.0, seed=1):
        self.scale = 1.0 / (1.0 + ppm * 1e-6)
        self.jitter_ns = jitter_ns
        self.random = random.Random(seed)
        self.error_ns = 0.0

    def wait(self, ns):
        """Trigger that fires after ns of this oscillator. The jitter does not add up from one wait to the next."""
        error = self.random.uniform(-self.jitter_ns, self.jitter_ns)
        length = ns * self.scale + error - self.error_ns
        self.error_ns = error
        return delay(length)


class Pin:
    """One wire seen by one device. A pin without driver is only listened to.

    `used` is a signal with one bit per device, 1 while that device drives the wire. With it a checker can tell a released
    wire from one that is driven to the level of its resistor.
    """

    def __init__(self, wire, driver=None, used=None):
        self.wire, self.driver, self.used = wire, driver, used

    def read(self):
        """0 or 1. A fight between two drivers, or an unknown value, raises an error."""
        value = self.wire.value
        if not value.is_resolvable:
            who = "" if self.used is None else f", driven by number {[n for n, u in enumerate(str(self.used.value)[::-1]) if u != '0']}"
            raise AssertionError(f"{self.wire._path} is {value} at {get_sim_time('ns')} ns{who}")
        return int(value)

    def drive(self, value):
        self.driver.out.value = int(value)
        self.driver.en.value = 1

    def release(self):
        self.driver.en.value = 0

    def open_drain(self, value):
        """0 pulls the wire down, 1 releases it."""
        if value:
            self.release()
        else:
            self.drive(0)

    def rising(self):
        return RisingEdge(self.wire)

    def falling(self):
        return FallingEdge(self.wire)

    def change(self):
        return ValueChange(self.wire)

    async def wait_level(self, level, timeout_ns=None):
        """Waits until the wire has the level. Returns False if timeout_ns passes first."""
        end = None if timeout_ns is None else get_sim_time("ns") + timeout_ns
        while self.read() != level:
            if end is None:
                await self.change()
            else:
                left = end - get_sim_time("ns")
                if left <= 0:
                    return False
                await First(self.change(), delay(left))
        return True


def pin(dut, wire, device=None):
    """Pin number `wire` of wires.v, driven as device number `device`."""
    group = dut.pin[wire]
    return Pin(group.w, None if device is None else group.dev[device], group.used)


def set_wire(dut, wire, pull=1, rise_ns=0.0):
    """Level of the wire when nobody drives it, and the time that its resistor needs to raise it."""
    dut.pin[wire].pull.value = pull
    dut.pin[wire].rise.value = float(rise_ns)


async def settle():
    """First line of every test. At time 0 the wires go from unknown to their level, and that is not an edge."""
    await delay(1)


def run_self_test(folder, module="test_self"):
    """Runs folder/test_self.py on wires.v with Icarus. Used by run.py of every device."""
    from cocotb_tools.runner import get_runner
    here = Path(__file__).resolve().parent
    build = Path(folder) / "sim_build"
    runner = get_runner("icarus")
    runner.build(sources=[here / "wires.v"], hdl_toplevel="wires", build_dir=build, timescale=("1ns", "1ps"))
    results = runner.test(hdl_toplevel="wires", test_module=module, build_dir=build, test_dir=folder,
                          extra_env={"PYTHONPATH": f"{here}:{folder}"})
    from cocotb_tools.check_results import get_results
    tests, failed = get_results(results)
    if failed or not tests:
        raise SystemExit(f"{failed} of {tests} tests failed")
