"""Breaks timing.py on purpose, one place at a time. The directed tests or the random programs have to notice every one.

    python -B verif/timing/mutants.py [--programs 80] [--seed 1] [names]
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import model

HERE = Path(__file__).resolve().parent
SW = HERE.parents[1] / "sw"

# name: (text that is in timing.py once, what goes in its place)
MUTANTS = {
    "a turn of 3 clocks": ("self.low, self.high = plus(self.low, TURN), plus(self.high, TURN)",
                           "self.low, self.high = plus(self.low, TURN), plus(self.high, TURN - 1)"),
    "waitt may be 4 late": ('kinds = [("wait", TURN - 1)]', 'kinds = [("wait", TURN)]'),
    "an action may be 1 late": ('kinds = [("action", 0), ("lost", 0)]', 'kinds = [("action", 1), ("lost", 0)]'),
    "sync forgets a pending action": ('tell("lost", state, int(state.pending), None)\n            new = state.copy()\n            new.p',
                                      'tell("lost", state, 0, None)\n            new = state.copy()\n            new.p'),
    "a pending action ends too soon": ("        if self.low >= 0:\n            self.pending",
                                       "        if self.low >= -TURN:\n            self.pending"),
    "waitt ends at the deadline": ("last = TURN - 1 if state.rem is None else state.rem\n            if state.high < last",
                                   "last = 0\n            if state.high < last"),
    "no stale deadline": ("STALE = 0x7FFC ", "STALE = 0x7FFFF"),
    "a sum never wraps": ('high + turn, why\n    return "i", 0, WORD, why',
                          'high + turn, why\n    return "i", min(max(low, 0), WORD), min(high, WORD), why'),
    "cmp: equal is lower": ("n = 1 if a[2] < b[1] else", "n = 1 if a[2] <= b[1] else"),
    "bnz takes one more from the range": ("high - (high == k)", "high - 1"),
    "a join keeps the last limit": ("new.low, new.high = min(self.low, other.low), max(self.high, other.high)",
                                    "new.low, new.high = min(self.low, other.low), other.high"),
    "a join keeps D mod 4": ("new.rem = self.rem if self.rem == other.rem else None", "new.rem = self.rem"),
    "registers do not count in a repeated state": ("if a is not b and (a[1] < b[1] or a[2] > b[2]):", "if False:"),
    "flags do not count in a repeated state": ("if self.looks and not all(", "if False and not all("),
    "a pending action does not count in a repeated state": ("self.about, self.pending, self.turns",
                                                            "self.about, self.turns"),
    "waitt forgets its register": ("        elif op == 0xA:\n            uses = d", "        elif op == 0xA:\n            uses = 0"),
    "a flag is found too young": ("                    news[index] = since\n", "                    news[index] = since - 1\n"),
    "every: one clock too long": ("-every.get(self.flags[index], 1))", "-every.get(self.flags[index], 1) - 1)"),
    "turns: one less": ("if count > self.notes.turns[pc]:", "if count >= self.notes.turns[pc]:"),
    "turns: the count never starts again": ("0 if target == start and pc != jump or target not in inside else count", "count"),
    "out: a range keeps its size": ("low, high = (x << count & WORD if word", "low, high = (x << 2 * count & WORD if word"),
    "kept: the first address stays": ("tuple(at if index == imm & 0x3F else old", "tuple(at if index == imm & 0x3F and old is None else old"),
    "kept: a range is its lowest number": ('r[d][0] == "i" and r[d][1] == r[d][2] else None', 'r[d][0] == "i" else None'),
    "kept: a number is an address": ("at = (*r[d][:3], NOTHING)", 'at = ("c", *r[d][1:3], NOTHING)'),
    "kept: states with other addresses are one": ("self.pending, self.turns, self.kept\n", "self.pending, self.turns\n"),
    "or: a range is its lowest number": ("alone = kind == \"i\" and len(ranges) > 1 and low == high", "alone = kind == \"i\" and len(ranges) > 1"),
    "or: only the first range counts": ("for _ in ranges[1:]:", "for _ in ranges[1:0]:"),
    "late by more than the source allows": ("self.notes.accepted.get(check.pc, 0)) and", "NEVER * (check.pc in self.notes.accepted)) and"),
    "a wait with `to` ends one turn early": ("new.high = max(state.high, last)\n",
                                             "new.high = max(state.high, last) - TURN\n"),
    "the tie ignores a sum": ("new.tie = d, state.tie[1] + (r[s][1] if fn else -r[s][1])", "new.tie = d, state.tie[1]"),
    "an assumption is not told": ("check.status = ASSUME if check.reasons else OPEN",
                                  "check.status = PROVED if check.reasons else OPEN"),
}


def caught(name, programs, seed, runner):
    """(by the directed tests, by the random programs): the first fault, or None. name None: a copy that is not broken."""
    old, new = MUTANTS.get(name, ("", ""))
    source = (SW / "quartet" / "timing.py").read_text()
    if old and source.count(old) != 1:
        raise SystemExit("%s: its text is %d times in timing.py" % (name, source.count(old)))
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder)
        shutil.copytree(SW / "quartet", copy / "quartet", ignore=shutil.ignore_patterns("__pycache__"))
        (copy / "tests").mkdir()
        for file in ("conftest.py", "test_timing.py"):
            shutil.copy(SW / "tests" / file, copy / "tests")
        (copy / "quartet" / "timing.py").write_text(source.replace(old, new) if old else source)
        env = dict(os.environ, QUARTET_SW=folder, PYTHONPATH=folder, QUARTET_RUNNER=runner)
        commands = ([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "tests/test_timing.py"],
                    [sys.executable, "-B", HERE / "check.py", "--programs", programs, "--seed", seed, "--jobs", "1", "--stop"])
        out = []
        for command in commands:
            try:
                done = subprocess.run([str(part) for part in command], cwd=folder, env=env, capture_output=True, text=True,
                                      timeout=200)
                text = (done.stdout + done.stderr).strip().splitlines()
                fault = [line for line in text if line.startswith(("FAULT", "FAILED"))]
                if done.returncode and not fault:
                    fault = ["stops: " + (text[-1] if text else "")]
                out.append(fault[0] if done.returncode else None)
            except subprocess.TimeoutExpired:
                out.append("no end in 200 s")
        return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="only those with this text in their name")
    parser.add_argument("--programs", type=int, default=80)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("-v", action="store_true", help="show the first fault")
    args = parser.parse_args()
    names = [name for name in MUTANTS if not args.names or any(part in name for part in args.names)]
    missed = 0
    runner = model.compiled()
    whole = caught(None, args.programs, args.seed, runner)
    if any(whole):
        raise SystemExit("the copy that is not broken fails too, so this would say nothing: %s" % whole)
    with ThreadPoolExecutor(args.jobs) as pool:
        for name, (tests, random) in zip(names, pool.map(lambda n: caught(n, args.programs, args.seed, runner), names)):
            missed += not (tests or random)
            print("%-52s %-15s %-17s%s" % (name, "tests" if tests else "-", "random programs" if random else "-",
                                           "" if tests or random else "  MISSED"), flush=True)
            if args.v:
                print("    %s\n    %s" % (tests, random))
    print("%d of %d broken copies caught, with seeds from %d" % (len(names) - missed, len(names), args.seed))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
