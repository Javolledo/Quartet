"""Adds up the coverage of all the processes and says which bins nobody has hit.

    .venv/bin/python verif/random/report.py            # every protocol that has run
    .venv/bin/python verif/random/report.py uart spi   # only these
    .venv/bin/python verif/random/report.py --bins     # also the hits of every bin

It ends with 1 if a bin is empty and verif/random/<protocol>/reasons.txt does not explain it. A line of that file is

    item | bin | reason

where item and bin may have `*`, as in `uart.frame.rate x stop | highest x * | why`. A reason for a bin that was hit, or
that does not exist, also ends with 1: the file must stay true.
"""
import fnmatch
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def merged(folder):
    """(hits of every bin of every item, seeds that passed and failed by chip)"""
    items, counts = {}, {}
    for path in sorted(folder.glob("*.json")):
        run = json.loads(path.read_text())
        passed, failed = counts.setdefault(run["chip"], ([], []))
        passed += run["passed"]
        failed += run["failed"]
        for name, bins in run["items"].items():
            total = items.setdefault(name, {})
            for label, hits in bins.items():
                total[label] = total.get(label, 0) + hits
    return items, counts


def reasons(protocol):
    path = HERE / protocol / "reasons.txt"
    found = []
    for number, line in enumerate(path.read_text().splitlines() if path.exists() else [], 1):
        if line.strip() and not line.startswith("#"):
            parts = [part.strip() for part in line.split("|", 2)]
            if len(parts) != 3 or not parts[2]:
                raise SystemExit(f"{path}:{number}: item | bin | reason")
            found.append([*parts, number, 0, False])        # line, bins that it explains, wrong
    return found


def report(protocol, show_bins):
    items, counts = merged(HERE / "runs" / protocol)
    known = reasons(protocol)
    print(f"\n{protocol}: " + ", ".join(f"{len(set(p))} sessions passed and {len(set(f))} failed on the {chip}"
                                        for chip, (p, f) in sorted(counts.items())))
    width = max(map(len, items), default=4)
    print(f"{'item':{width}}  bins   hit  empty  with a reason")
    missing, unexplained = [], 0
    for name, bins in items.items():
        empty = [label for label, hits in bins.items() if not hits]
        explained = 0
        for label in empty:
            reason = None
            for entry in known:
                if fnmatch.fnmatchcase(name, entry[0]) and fnmatch.fnmatchcase(label, entry[1]):
                    reason = reason or entry[2]
                    entry[4] += 1
            explained += reason is not None
            missing.append((name, label, reason))
        # a reason that also matches a bin that was hit is wrong, or too wide
        for entry in known:
            if fnmatch.fnmatchcase(name, entry[0]) and any(hits and fnmatch.fnmatchcase(label, entry[1])
                                                           for label, hits in bins.items()):
                entry[5] = True
        unexplained += len(empty) - explained
        print(f"{name:{width}}  {len(bins):4}  {len(bins) - len(empty):4}  {len(empty):5}  {explained:5}")
        if show_bins:
            for label, hits in bins.items():
                print(f"{'':{width}}     {hits:7}  {label}")
    if missing:
        print("empty bins:")
        for name, label, reason in missing:
            print(f"  {name}: {label}  --  {reason or 'NO REASON'}")
    stale = [entry for entry in known if entry[5] or not entry[4]]
    for item, label, _, number, _, wrong in stale:
        print(f"  reasons.txt:{number}: '{item} | {label}' " +
              ("matches a bin that was hit" if wrong else "matches no empty bin"))
    if not items:
        print("  no coverage yet")
    return unexplained + len(stale) + (not items)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    protocols = args or sorted(p.name for p in (HERE / "runs").glob("*") if p.is_dir())
    bad = sum(report(protocol, "--bins" in sys.argv) for protocol in protocols)
    print(f"\n{bad} empty bins without a reason, or reasons that are not true" if bad else "\nevery bin is hit or explained")
    return 1 if bad or not protocols else 0


if __name__ == "__main__":
    raise SystemExit(main())
