"""What the steps share: running the bench, reading its output, printing one table."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

GATES = Path(__file__).resolve().parent
ROOT = GATES.parents[1]
BENCH = ROOT / "verif/bench"
OUT = GATES / "sim_build"                       # ignored by git: logs, netlists, compiled libraries


def bench(log, folders=(), flags=(), env=None):
    """verif/bench/run.py with its output in a log. Returns (exit code, {case: (passed, total)}, text)."""
    log.parent.mkdir(parents=True, exist_ok=True)
    full = os.environ.copy()
    full.update({"PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
    with open(log, "wb") as out:
        code = subprocess.call([sys.executable, "-B", str(BENCH / "run.py"), *map(str, folders), *flags],
                               cwd=ROOT, env=full, stdout=out, stderr=subprocess.STDOUT)
    text = log.read_text(errors="replace")
    cases = {m[1]: (int(m[2]), int(m[3])) for m in re.finditer(r"^\d+-(\S+): (\d+)/(\d+) passed", text, re.M)}
    return code, cases, text


def table(header, rows):
    widths = [max(len(str(r[i])) for r in [header, *rows]) for i in range(len(header))]
    for row in [header, ["-" * w for w in widths], *rows]:
        print("  ".join(str(c).ljust(w) for c, w in zip(row, widths)).rstrip())


def need(*tools):
    missing = [t for t in tools if not shutil.which(t)]
    if missing:
        raise SystemExit("not in PATH: " + " ".join(missing))
