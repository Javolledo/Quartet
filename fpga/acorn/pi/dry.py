"""The logic of the scripts without a board, against fake.py. In a checkout it needs the packages of
sw/requirements.txt; from the archive of pack.py it needs Python 3.11 alone.

    .venv/bin/python -B fpga/acorn/pi/dry.py                 the clean run and every fault of fake.FAULTS
    .venv/bin/python -B fpga/acorn/pi/dry.py --sweep 1       also an error and a Ctrl-C after every change of the Pi

The eFPGA words come from a table, as on the Pi, and the compiler is hidden while the tests run. Logs in a new folder
of /tmp. What the fake cannot show: anything about the card, the Pi or the drivers themselves."""
import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402 - the path above; it finds the folders of the rest
import fake  # noqa: E402
import words  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="quartet-dry-"))
ARGS = argparse.Namespace(bit=None, commit=None, ignore_who=False, dry=True)


class Result:
    """One run of run.py on a fresh fake Pi."""

    def __init__(self, names, faults=(), stop_at=None, stop_with=None, alone=False, small=False):
        self.pi = fake.FakePi(faults=list(faults), stop_at=stop_at, stop_with=stop_with)
        folder = Path(tempfile.mkdtemp(dir=OUT))
        self.log = run.common.Log(folder, quiet=True)
        rig = run.common.Rig(self.pi, self.log, small)
        rig.reference = self.pi.reference
        bitstream = self.pi.bitstream(folder)
        self.before = self.pi.initial()
        with contextlib.redirect_stdout(io.StringIO()):
            self.refused = run.preflight(rig, ARGS)
            if not self.refused:
                if alone:                       # as if T0 to T2 had passed: the card is loaded, unless T0 runs
                    self.pi.chip.loaded = names != ["T0"]
                    digest = run.hashlib.sha256(bitstream.read_bytes()).hexdigest()
                    (folder / "passed.json").write_text(json.dumps([digest, "dry"]))
                self.ok = run.run(rig, names, ARGS, bitstream, folder / "passed.json", "dry")
        self.started = [e["test"] for e in self.log.entries if e["kind"] == "start"]
        self.ends = {e["test"]: e["ok"] for e in self.log.entries if e["kind"] == "end"}
        failed = [e for e in self.log.entries if e["ok"] is False]
        self.failures = ["%s: %s [%s]" % (e["test"], e["text"], e["value"]) for e in failed]

    def wrong(self):
        """What no run may leave behind."""
        found = ["two drivers: %s" % f for f in self.pi.chip.wires.fights[:2]]
        if self.pi.initial() != self.before:
            found.append("the Pi is not as before")
        return found


def check(bad, what, problems):
    print("%-4s %s" % ("FAIL" if problems else "ok", what), flush=True)
    for problem in problems:
        print("       " + str(problem))
    bad += [what] if problems else []


def clean(bad):
    result = Result(list(run.TESTS))
    problems = result.wrong() + ([] if result.ok else result.failures)
    if result.started != list(run.TESTS):
        problems.append("order: %s" % result.started)
    check(bad, "clean run: %d tests pass in order, no two drivers, the Pi as before" % len(result.ends), problems)
    seconds = {e["test"]: e["value"] for e in result.log.entries if e["kind"] == "end"}
    print("       time on the fake, from guesses: %s" % " ".join("%s %s," % item for item in seconds.items()))


def faults(bad, tests):
    for name, (test, text) in fake.FAULTS.items():
        if tests and test not in tests:
            continue
        if test is None:
            result = Result(list(run.TESTS), faults=[name])
            problems = [] if result.refused and not result.pi.changes else ["it started"]
            check(bad, "%-14s refused before any change: %s" % (name, text), problems)
            continue
        names = list(run.FIRST) + ([test] if test not in run.FIRST else [])
        result = Result(list(run.TESTS) if test in run.FIRST else names, faults=[name])
        want = {n: n != test for n in names[:names.index(test) + 1]}
        problems = result.wrong()
        if result.ends != want:
            problems += ["results %s, expected %s" % (result.ends, want)] + result.failures[:4]
        check(bad, "%-14s fails %-3s: %s" % (name, test, text), problems)
        first = next((f for f in result.failures if f.startswith(test)), None)
        print("       %s" % (first and first[:150]))


def sweep(bad, stride, tests):
    for name in tests or run.TESTS:
        names = [name]                  # alone, as if the first three had passed
        total = Result(names, alone=True, small=True).pi.changes
        for error in (fake.Injected, KeyboardInterrupt):
            problems, said = [], 0
            for at in range(1, total + 1, stride):
                result = Result(names, stop_at=at, stop_with=error, alone=True, small=True)
                wrong = result.wrong()
                if wrong and any("as before" in f or "putting back" in f for f in result.failures):
                    said += 1                   # the error hit the cleaning itself, and the log says so
                elif wrong:
                    problems.append("change %d: %s" % (at, wrong))
            check(bad, "%-3s %s after each of %d changes (every %d.): the Pi as before%s"
                  % (name, error.__name__, total, stride,
                     "; %d times it was the cleaning that failed, and the log says so" % said if said else ""),
                  problems[:5])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sweep", type=int, metavar="STRIDE", help="inject after every STRIDE-th change")
    parser.add_argument("--only", choices=("clean", "faults", "sweep"))
    parser.add_argument("--tests", nargs="+", default=[], choices=list(run.TESTS), help="only the faults and the sweep of these tests")
    args = parser.parse_args()
    table = words.TABLE                             # there in the archive of pack.py
    if not table.is_file():
        table = OUT / "words.json"
        words.build(table)
    os.environ["QUARTET_WORDS"] = str(table)
    sys.modules["pysat"] = sys.modules["yowasp_yosys"] = None       # the Pi has neither
    run.signals()
    bad = []
    if args.only in (None, "clean"):
        clean(bad)
    if args.only in (None, "faults"):
        faults(bad, args.tests)
    if args.sweep and args.only in (None, "sweep"):
        sweep(bad, args.sweep, args.tests)
    print("logs: %s" % OUT)
    print("FAILED: %d" % len(bad) if bad else "all passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
