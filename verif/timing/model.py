"""The runner of run.cpp, compiled once into a temporary folder, and what its answers say of an analysis."""

import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, os.environ.get("QUARTET_SW", str(HERE.parents[1] / "sw")))      # mutants.py gives a broken copy

from quartet import isa, timing  # noqa: E402

KINDS = {"load": 0, "wait": 1, "in": 2}
STALE = 1 << 30                 # D of a stale deadline, in the answers of run.cpp
LATE_OR_LOST = 3                # bits of ERR
_program = os.environ.get("QUARTET_RUNNER")


def compiled():
    """Path of the runner."""
    global _program
    if _program is None:
        folder = tempfile.mkdtemp()
        atexit.register(shutil.rmtree, folder, True)
        _program = os.path.join(folder, "run")
        model = HERE.parent / "model"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-o", _program,
                        HERE / "run.cpp", model / "model.cpp", model / "generate.cpp"], check=True)
    return _program


class Runner:
    """One process with the model, for one program after another."""

    def __init__(self, path=None):
        self.process = subprocess.Popen([path or compiled()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def close(self):
        self.process.stdin.close()
        self.process.wait()
        self.process.stdout.close()

    def ask(self, *numbers):
        print(*numbers, file=self.process.stdin, flush=True)
        return self.process.stdout.readline().split()

    def load(self, analysis):
        """The program, and the ages that its comments ask for."""
        names = list(isa.WAIT_FLAGS)
        self.ages = [(pc, name) for pc, _, name in analysis.requirements()]
        places = [names.index(name) if name in names else 100 + analysis.program.names[name]["value"]
                  for _, name in self.ages]
        pairs = [x for (pc, _), place in zip(self.ages, places) for x in (pc, place)]
        print("P", len(analysis.words), *analysis.words, file=self.process.stdin)
        print("W", len(places), *pairs, file=self.process.stdin)

    def values(self, answer):
        """{(pc, kind, name): (lowest, highest)} of the checks."""
        seen = {}
        while answer:
            if answer[0] == "w":
                pc, name = self.ages[int(answer[1])]
                seen[pc, "within", name] = (None, int(answer[2]))
            else:
                seen[int(answer[0]), None, None] = (int(answer[1]), int(answer[2]))
            answer = answer[3:]
        return seen

    def random(self, analysis, seed, runs, clocks, words=(), pins=()):
        """Random inputs. words: (word of the page, low, high), pins: (pin, level, longest time). Returns the errors and
        the values that were seen."""
        names = list(isa.WAIT_FLAGS)
        longest = {}
        for flags in analysis.notes.every.values():
            for name, period in flags.items():
                longest[name] = max(period, longest.get(name, 0))
        periods = [x for name, period in longest.items() for x in (names.index(name), period)]
        answer = self.ask("R", seed, runs, clocks, len(periods) // 2, *periods, len(words), *sum(words, ()),
                          len(pins), *sum(pins, ()))
        return int(answer[0]), self.values(answer[1:])

    def replay(self, example, check):
        """The inputs of an example. Returns the errors, and the value of the check."""
        entries = []
        for pc, kind, hold, value, *ages in example.inputs:
            if kind in KINDS:
                old = ages[0] if ages else {}
                entries.append((pc, KINDS[kind], hold, value) + tuple(old.get(name, 1) for name in list(isa.WAIT_FLAGS)[:6]))
        answer = self.ask("S", *example.registers, example.behind, len(entries), *sum(entries, ()), check.pc, example.again)
        if answer[1] == "none":
            return 0, None
        if check.kind != "within":
            return int(answer[0]), int(answer[1])
        return int(answer[0]), self.values(answer[2:])[check.pc, "within", check.name][1]


def faults(analysis, errors, seen):
    """What the model did and the analysis says that cannot be."""
    out = []
    for check in analysis.checks.values():
        place = seen.get((check.pc, "within", check.name) if check.kind == "within" else (check.pc, None, None))
        if place is None or analysis.broken:
            continue
        value = timing.NEVER if place[1] >= STALE else place[1]
        if check.worst is None:
            out.append("line %d runs, and it says never" % check.line)
        elif check.kind != "lost" and value > check.worst:
            out.append("line %d: %d, and it says %d at most" % (check.line, value, check.worst))
    kinds = {"action": 1, "lost": 2}
    for kind, bit in kinds.items():
        every = [check for check in analysis.checks.values() if check.kind == kind]
        if errors & bit and not analysis.broken and all(check.worst is None or check.worst <= check.limit for check in every):
            out.append("error `%s`, and it says that it cannot be" % ("late" if bit == 1 else "lost"))
    return out
