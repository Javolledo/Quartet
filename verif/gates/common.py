"""What the steps share: running the bench, reading its output, printing one table."""
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

GATES = Path(__file__).resolve().parent
ROOT = GATES.parents[1]
BENCH = ROOT / "verif/bench"
OUT = GATES / "sim_build"                       # ignored by git: logs, netlists, compiled libraries


def free_gb():
    if sys.platform != "win32":
        return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) / 1048576
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                    ("free", ctypes.c_ulonglong), ("rest", ctypes.c_ulonglong * 5)]
    status = Status(length=ctypes.sizeof(Status))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.free / 2**30


def wait_memory(gb=float(os.getenv("MIN_FREE_GB", "2"))):
    """No simulation starts with less than this free: other work of the computer goes first."""
    told = False
    while free_gb() < gb:
        if not told:
            print(f"waiting: {free_gb():.1f} GB free, {gb:g} needed", flush=True)
            told = True
        time.sleep(20)


def bench(log, folders=(), flags=(), env=None):
    """verif/bench/run.py with its output in a log. Returns (exit code, {case: (passed, total)}, text)."""
    log.parent.mkdir(parents=True, exist_ok=True)
    full = os.environ.copy()
    full.update({"PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
    wait_memory()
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
