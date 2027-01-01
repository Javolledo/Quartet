"""Runs the timing analysis on the programs of the examples, as they are and with the notes of examples.txt."""

import argparse
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "sw"))

from quartet import timing  # noqa: E402

COLUMNS = {timing.PROVED: "proved", timing.ACCEPTED: "late on purpose", timing.ASSUME: "needs a note",
           timing.LATE: "can be late", timing.OPEN: "not proved"}

PARTS = {"jtag_target/long.s", "jtag_target/mailbox.s"}         # text that jtag_target.py adds to jtag_target.s
TIMED = re.compile(r"^(waitt|sync|at)\b|,\s*(t|to)\b", re.MULTILINE)


def read_notes(path):
    """{file: (pins, [(code, which or None, note)])}"""
    out = {}
    for line in path.read_text().splitlines():
        if line.startswith("="):
            name, *pins = line[1:].split()
            notes = []
            out[name] = dict(pin.split("=") for pin in pins), notes
        elif line.strip() and not line.startswith("#"):
            code, _, note = line.rpartition(" | ")
            code, _, which = code.partition("#")
            notes.append((" ".join(code.split()), int(which) if which.strip() else None, note.strip()))
    return out


def code_of(line):
    """The instruction of a line, without its labels and its comment."""
    return " ".join(line.split(";")[0].split(":")[-1].split())


def with_notes(source, notes):
    lines = source.splitlines()
    codes = [code_of(line) for line in lines]
    for code, which, note in notes:
        places = [i for i, have in enumerate(codes) if have == code]
        if which:
            places = places[which - 1:which]
        if not places:
            raise ValueError("no line has the code `%s`" % code)
        for i in places:
            lines[i] += " ;@ " + note
    return "\n".join(lines) + "\n"


def run(job):
    """Counts of one program, with and without notes, and the full report with them."""
    name, pins, notes = job
    path = ROOT / "examples" / name
    source = path.read_text()
    plain = timing.analyse(source, str(name), pins=pins)
    noted = timing.analyse(with_notes(source, notes), str(name), pins=pins) if notes else plain
    slack = [check.slack for check in noted.checks.values()
             if check.status == timing.PROVED and check.kind != "lost" and check.slack is not None]
    return name, plain.counts(), noted.counts(), min(slack, default=None), noted.report()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="only files with this in their name, and with the full report")
    args = parser.parse_args()
    notes = read_notes(HERE / "examples.txt")
    files = sorted(str(path.relative_to(ROOT / "examples")) for path in (ROOT / "examples").glob("**/*.s"))
    lost = set(notes) - set(files)
    files = [name for name in files if not args.names or any(part in name for part in args.names)]
    parts = {name for name in files if name in PARTS}
    for name in parts:
        if TIMED.search("\n".join(map(code_of, (ROOT / "examples" / name).read_text().splitlines()))):
            sys.exit("%s is only a part of a program, and now it has a deadline" % name)
    files = [name for name in files if name not in parts]
    with ProcessPoolExecutor(3) as pool:
        results = list(pool.map(run, [(name, *notes.get(name, ({}, []))) for name in files]))
    row = "%-32s" + " %15s" * len(COLUMNS) + " %9s"
    print("Each cell: as the source is > with the notes of examples.txt")
    print(row % ("", *COLUMNS.values(), "smallest"))
    empty, left = [], 0
    for name, plain, noted, slack, report in results:
        if args.names:
            print("\n%s\n%s" % (name, report))
        left += sum(noted[key] for key in (timing.ASSUME, timing.LATE, timing.OPEN))
        if not any(plain[key] or noted[key] for key in COLUMNS):
            empty.append(name)
            continue
        cells = [str(plain[key]) if plain[key] == noted[key] else "%d > %d" % (plain[key], noted[key]) for key in COLUMNS]
        print(row % (name, *(cell if cell != "0" else "-" for cell in cells), "-" if slack is None else slack))
    print("\nWithout deadlines: " + (", ".join(empty) or "none"))
    print("Parts that another program includes, without deadlines: " + (", ".join(sorted(parts)) or "none"))
    for name in sorted(lost):
        print("examples.txt has notes for a file that is not there: " + name)
    return 1 if left or lost else 0


if __name__ == "__main__":
    sys.exit(main())
