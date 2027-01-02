"""What the random sessions of every protocol share: one seed for a whole session, bins, and a file of coverage.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/uart      # the seeds 7 to 26
    .venv/bin/python verif/random/report.py                                            # what has happened so far

A session is one coroutine, `async def session(dut, s)`, in verif/random/<protocol>/protocol.py. It takes every
choice from `s`, which depends on the seed and on nothing else, so one command repeats a failure. It says what really
happened with `s.cover(group, name=value, ...)`. README.md has an example.

This file is loaded by its path, under the name `sessions`: the bench already has a module called `common`.
"""
import hashlib
import json
import math
import os
import random
import time
import traceback
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Timer, ValueChange, with_timeout
from cocotb_coverage.coverage import CoverCross, CoverPoint, coverage_db, coverage_section

RUNS = Path(__file__).resolve().parent / "runs"         # coverage of each process: not in the repository
MODEL = os.environ.get("CHIP", "model") == "model"
PLANT = os.environ.get("QUARTET_PLANT", "")             # name of an error planted on purpose, which a session must find
STOP_AFTER = 5                                          # failures: more of them say nothing new and cost time

# The phase of the outside against the clock: which thread has its turn, and where inside the clock.
TURN = [0, 1, 2, 3]
PART = {"first quarter": (0, 0.25), "second quarter": (0.25, 0.5), "third quarter": (0.5, 0.75), "last quarter": (0.75, 1)}


def open_faults(*names):
    """Faults that the sessions found and that are not corrected yet: the sessions stay away from them, so that they can
    look for the next one. QUARTET_CLOSED=name,name takes names out, to see a fault again or to try its correction."""
    closed = os.environ.get("QUARTET_CLOSED", "").split(",")
    return tuple(name for name in names if name not in closed)


def seeds():
    """QUARTET_RANDOM=seed[:count]. Without it, two short sessions, so that a plain run of the folder says something. An error that was planted has
    up to 20, and the first one that fails ends them."""
    first, _, count = os.environ.get("QUARTET_RANDOM", "1:20" if PLANT else "1:2").partition(":")
    return range(int(first), int(first) + int(count or 1))


def fits(value, bin):
    """A bin is a value, a range (low, high) with both ends, or a frozenset of values."""
    if isinstance(bin, tuple):
        return bin[0] <= value <= bin[1]
    if isinstance(bin, frozenset):
        return value in bin
    return value == bin


class Group:
    """Points that are sampled together, and their crosses.

        FRAME = Group("uart.frame", {"rate": {"low": (7_400, 99_999), "high": (100_000, 5e6)}, "stop": [1, 2]},
                      crosses=[("rate", "stop")])

    A point is a list of values, or names with the value, range or set of each. A value that fits no bin is an error:
    either the session did something that nobody planned, or the bins forgot a case.
    """

    def __init__(self, name, points, crosses=()):
        self.name, self.points = name, {}
        items = []
        for point, bins in points.items():
            bins = bins if isinstance(bins, dict) else {value: value for value in bins}
            bins = {label: frozenset(b) if isinstance(b, (set, list)) else b for label, b in bins.items()}
            self.points[point] = bins
            items.append(CoverPoint(f"{name}.{point}", xf=lambda values, point=point: values[point], rel=fits,
                                    bins=list(bins.values()), bins_labels=list(bins)))
        for cross in crosses:
            items.append(CoverCross(f"{name}.{' x '.join(cross)}", items=[f"{name}.{point}" for point in cross]))
        self.sample = coverage_section(*items)(lambda values: None)

    def check(self, values):
        if values.keys() != self.points.keys():
            raise ValueError(f"{self.name} has the points {sorted(self.points)}, not {sorted(values)}")
        for point, value in values.items():
            if not any(fits(value, b) for b in self.points[point].values()):
                raise ValueError(f"{self.name}.{point}: {value!r} fits no bin")


class Session:
    """Everything that one seed decides. `rng` is the only source of chance that a session may use."""

    def __init__(self, protocol, seed):
        self.protocol, self.seed = protocol, seed
        self.rng = random.Random(f"{protocol} {seed}")
        self.samples, self.notes = [], []
        self.digest = hashlib.sha256()
        # Everything outside moves by this many clocks against the clock of the chip and the turns of its threads,
        # with a part of a clock too. The bench reads it when the chip starts.
        self.phase = self.rng.uniform(0, 4)
        os.environ["QUARTET_PHASE"] = repr(self.phase)
        os.environ["QUARTET_SEED"] = str(self.rng.randrange(1, 1 << 30))       # the memories at power-up

    def choice(self, options):
        return self.rng.choice(list(options))

    def chance(self, probability):
        return self.rng.random() < probability

    def between(self, low, high):
        """A whole number from low to high. The two ends come more often than their share, because faults live there."""
        return self.rng.choice((low, high)) if self.chance(0.2) else self.rng.randint(low, high)

    def spread(self, low, high):
        """A number from low to high in which every decade is as likely as the others."""
        return math.exp(self.rng.uniform(math.log(low), math.log(high)))

    def note(self, text):
        """One line of what the session does. A failure prints the last ones."""
        self.notes.append(text)

    def cover(self, group, /, **values):
        """Checked now, counted only if the whole session passes: a bin is something that happened and was right."""
        group.check(values)
        self.samples.append((group, values))

    def turn(self, chip):
        """(turn, part of the clock) of this moment, for the bins TURN and PART."""
        clocks = (get_sim_time("step") - chip.start_ps) / chip.period
        return int(clocks) % 4, clocks % 1

    async def watch(self, chip):
        """Adds every edge of every wire to the digest, with its time since the chip started."""
        while True:
            await ValueChange(chip.dut.levels)
            self.digest.update(b"%d %s\n" % (get_sim_time("step") - chip.start_ps,
                                             str(chip.dut.levels.value).encode()))


def command(protocol, seed):
    names = ("CHIP", "CLUSTERS", "QUARTET_PLANT", "QUARTET_CLOSED")
    settings = "".join(f"{name}={os.environ[name]} " for name in names if os.environ.get(name))
    return f"{settings}QUARTET_RANDOM={seed} .venv/bin/python -B verif/bench/run.py verif/random/{protocol}"


def save(protocol, passed, failed):
    items = {}
    for name, item in coverage_db.items():
        if isinstance(item, (CoverPoint, CoverCross)) and name.split(".")[0] == protocol:
            items[name] = {" x ".join(map(str, b)) if isinstance(b, tuple) else str(b): hits
                           for b, hits in item.detailed_coverage.items()}
    folder = RUNS / protocol
    folder.mkdir(parents=True, exist_ok=True)
    chip = os.environ.get("CHIP", "model")
    name = f"{chip}-{seeds().start}-{len(seeds())}.json"
    (folder / name).write_text(json.dumps({"protocol": protocol, "chip": chip, "passed": passed, "failed": failed,
                                           "items": items}))


async def run(dut, protocol, session, limit_ms=200):
    """Runs the sessions of QUARTET_RANDOM one after the other and writes their coverage.

    limit_ms is simulated time for one session. A driver that waits for ever ends by its own patience long before."""
    passed, failed = [], []
    for seed in seeds():
        s = Session(protocol, seed)
        start = time.monotonic()
        try:
            await with_timeout(session(dut, s), limit_ms, "ms")
        except Exception as error:
            failed.append(seed)
            text = str(error).strip().splitlines() or [""]
            print(f"\n{protocol} seed {seed} FAILED: {type(error).__name__}: {text[0][:300]}", flush=True)
            if os.environ.get("QUARTET_TRACE"):
                traceback.print_exception(error)
            for line in s.notes if os.environ.get("QUARTET_TRACE") else s.notes[-int(os.environ.get("QUARTET_NOTES", "12")):]:
                print("   " + line, flush=True)
            print(f"repeat: {command(protocol, seed)}\n", flush=True)
            # After the time limit a task of the host may still be alive. Nothing that follows could be trusted.
            if isinstance(error, cocotb.triggers.SimTimeoutError) or len(failed) == STOP_AFTER or PLANT:
                break
            await Timer(1, "us")
            continue
        passed.append(seed)
        if not PLANT:
            for group, values in s.samples:
                group.sample(values)
        print(f"{protocol} seed {seed} ok, {time.monotonic() - start:.1f} s, digest {s.digest.hexdigest()[:12]}", flush=True)
        if not PLANT and len(passed) % 25 == 0:
            save(protocol, passed, failed)          # a long run that somebody stops keeps what it has seen
    if PLANT:
        # A planted error has to be found. The run is good if a session failed.
        assert failed, f"{protocol}: the planted error '{PLANT}' was not found by the seeds {passed}"
        print(f"{protocol}: the planted error '{PLANT}' was found by seed {failed[0]}, "
              f"after {len(passed)} sessions that passed", flush=True)
        return
    save(protocol, passed, failed)
    assert not failed, f"{protocol}: seeds {failed} failed, {len(passed)} passed"


def busy_neighbours(board, assemble, threads, cluster=0, group=1):
    """The other threads use the bus of the cluster in every instruction, in a group of their own."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in threads:
        board.thread(thread, code, group=group, cluster=cluster)


async def host_reads(chip, s, cluster=0, pause_ns=(2_000, 200_000)):
    """The host reads data memory at moments of its own, for as long as the session lives.

    It draws from a generator of its own: how many reads fit in a session depends on the speed of the wires, and that
    must not change what the session itself draws."""
    rng = random.Random(s.rng.random())
    while True:
        await Timer(round(rng.uniform(*pause_ns) * 1000), "ps")
        count = rng.choice((1, 1, 2, 16))
        try:
            await chip.read(cluster, rng.randrange(0x400 - count), count)
        except AssertionError as error:
            # On the RTL a word that nobody wrote is unknown, and the bench says so. These reads are only there to
            # keep the port of the host busy: what they return is not compared
            if "nobody wrote it" not in str(error):
                raise
