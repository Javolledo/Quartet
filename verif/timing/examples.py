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


# A deadline is as good as in its worst case.
ORDER = [timing.UNREACHED, timing.PROVED, timing.ACCEPTED, timing.ASSUME, timing.OPEN, timing.LATE]


def read_notes(path):
    """{file: (pins, [(code, which or None, note)], [{name: value} of each case], [(old, new) text that the driver changes])}

    A line `+` is a case. With lines `x` after them, each `+` goes with each `x`. A file can come again with a name for the change: `i2c/controller.s:fast`."""
    out = {}
    for line in path.read_text().splitlines():
        if line.startswith("="):
            name, *pins = line[1:].split()
            notes, cases, changes, plus, times = [], [], [], [], []
            out[name] = dict(pin.split("=") for pin in pins), notes, cases, changes
        elif line.startswith("~"):
            changes.append(tuple(part.strip() for part in line[1:].split("->")))
        elif line.startswith("+"):
            plus += all_cases(line[1:].split())
            cases[:] = plus
        elif line.startswith("x "):
            times += all_cases(line[1:].split())
            cases[:] = [{**one, **other} for one in plus for other in times]
        elif line.strip() and not line.startswith("#"):
            code, _, note = line.rpartition(" | ")
            code, _, which = code.partition("#")
            notes.append((" ".join(code.split()), int(which) if which.strip() else None, note.strip()))
    return out


def all_cases(pairs):
    """[{name: value}] of `name=value` texts. `a=[16:52:2]`: one case for each number. `b=76-a`: the rest.
    `_` is a space."""
    cases = [{}]
    for name, value in (pair.split("=") for pair in pairs):
        numbers, rest = re.fullmatch(r"\[(\d+):(\d+):(\d+)\]", value), re.fullmatch(r"(\d+)-([a-z]\w*)", value)
        if numbers:
            first, last, step = map(int, numbers.groups())
            cases = [{**case, name: str(number)} for case in cases for number in range(first, last + 1, step)]
        else:
            cases = [{**case, name: str(int(rest[1]) - int(case[rest[2]])) if rest else value.replace("_", " ")} for case in cases]
    return cases


def source_of(name, changes=()):
    """The text of an example, as its driver gives it to the assembler."""
    source = (ROOT / "examples" / name.partition(":")[0]).read_text()
    for old, new in changes:
        if old not in source:
            raise ValueError("%s has no `%s`" % (name, old))
        source = source.replace(old, new)
    return source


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


def of_case(notes, case):
    """The notes with the numbers of this case in the place of their {names}."""
    return [(code, which, note.format(**case)) for code, which, note in notes]


def worst(results):
    """(counts, smallest slack) of the same program in several cases: each deadline counts once, as in its worst case."""
    counts, slacks = dict.fromkeys(timing.MEANING, 0), []
    for key in results[0]:
        status = max((result[key][0] for result in results), key=ORDER.index)
        if key[1] == "lost" and status in (timing.PROVED, timing.UNREACHED):
            continue
        counts[status] += 1
        slacks += [slack for have, slack in (result[key] for result in results) if have == timing.PROVED and key[1] != "lost"]
    return counts, min((slack for slack in slacks if slack is not None), default=None)


def run(job):
    """One case of a program, or the program without notes: [name, {deadline: (status, slack)}, good, report]."""
    name, pins, notes, case, changes = job
    analysis = timing.analyse(with_notes(source_of(name, changes), of_case(notes, case)), str(name), pins=pins)
    title = "With %s\n" % ", ".join("%s = %s" % pair for pair in case.items()) if case else ""
    return name, {key: (check.status, check.slack) for key, check in analysis.checks.items()}, analysis.good(), title + analysis.report()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="only files with this in their name, and with the full report")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    notes = read_notes(HERE / "examples.txt")
    files = sorted(str(path.relative_to(ROOT / "examples")) for path in (ROOT / "examples").glob("**/*.s"))
    lost = {name for name in notes if name.partition(":")[0] not in files}
    files = sorted({*files, *notes} - lost)
    files = [name for name in files if not args.names or any(part in name for part in args.names)]
    parts = {name for name in files if name in PARTS}
    for name in parts:
        if TIMED.search("\n".join(map(code_of, (ROOT / "examples" / name).read_text().splitlines()))):
            sys.exit("%s is only a part of a program, and now it has a deadline" % name)
    files = [name for name in files if name not in parts]
    jobs = []
    for name in files:
        pins, known, cases, changes = notes.get(name, ({}, [], [], []))
        jobs.append((name, pins, [], {}, changes))
        jobs += [(name, pins, known, case, changes) for case in cases or [{}] if known]
    with ProcessPoolExecutor(args.jobs) as pool:
        done = list(pool.map(run, jobs, chunksize=4))
    results = []
    for name in files:
        plain, *noted = [result for result in done if result[0] == name]
        noted = noted or [plain]
        shown = [report for _, _, good, report in noted if not good][:5] or [noted[0][3]]
        if len(noted) > len(shown):
            shown.append("%d cases, and these are the first ones that are not proved, or one of them if all are" % len(noted))
        results.append((name, worst([plain[1]])[0], *worst([result[1] for result in noted]), "\n".join(shown)))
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
