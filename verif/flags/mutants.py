"""Breaks flags.py on purpose, one line at a time. test_flags.py or check.py has to notice every one.

    python -B verif/flags/mutants.py [--programs 500] [--seed 1] [--jobs 3] [names]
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

# name: (unique text in flags.py, replacement changing one line)
MUTANTS = {
    "LU.RXD clears LUX.RXF": (
        '    if addr == _LU_RXD_ADDR:\n        return FLAG_BIT["LU.RXF"]',
        '    if addr == _LU_RXD_ADDR:\n        return FLAG_BIT["LUX.RXF"]',
    ),
    "LUX.RXD clears LU.RXF": (
        '    if addr == _LUX_RXD_ADDR:\n        return FLAG_BIT["LUX.RXF"]',
        '    if addr == _LUX_RXD_ADDR:\n        return FLAG_BIT["LU.RXF"]',
    ),
    "ld does not clear RXF": (
        'def _cleared_rxf(name, values):\n    if name != "ld":',
        'def _cleared_rxf(name, values):\n    if True:',
    ),
    "teste always taken for a drain": (
        "if ins.is_test and not _result_used(state, instrs, edges):",
        "if ins.is_test:",
    ),
    "waite taken for a drain": (
        "if ins.is_test and not _result_used(state, instrs, edges):",
        "if (ins.is_wait or ins.is_test) and not _result_used(state, instrs, edges):",
    ),
    "join ignores new old flags": (
        "elif (prev | after_old) != prev:",
        "elif False:",
    ),
    "branch skips taken target": (
        "targets = (fall, pc + values[0])",
        "targets = (fall,)",
    ),
    "djnz skips loop back target": (
        "targets = (fall, pc + values[1])",
        "targets = (fall,)",
    ),
    "MAIL flags ignored in wait mask": (
        "if space == h and (raw >> bit & 1) and name in FLAG_BIT:",
        "if space == h and h == 1 and (raw >> bit & 1) and name in FLAG_BIT:",
    ),
    "LUX mask bit confused with LU": (
        "if space == h and (raw >> bit & 1) and name in FLAG_BIT:",
        "if space == h and (raw >> (bit & 3) & 1) and name in FLAG_BIT:",
    ),
    "r7 liveness dropped on teste get": (
        "init_live = 0b111 if ins.has_get else 0b011",
        "init_live = 0b011",
    ),
    "z liveness dropped on teste": (
        "init_live = 0b111 if ins.has_get else 0b011",
        "init_live = 0b110 if ins.has_get else 0b010",
    ),
    "ldih treated as killing r7 without reading": (
        'if name in ("ldih", "addi", "andi", "djnz"):',
        'if name in ("addi", "andi", "djnz"):',
    ),
    "in treated as not reading r7": (
        "return (7,), (7,)",
        "return (), (7,)",
    ),
    "st treated as not reading value reg": (
        "return ((values[0], base) if base < isa.BASE_PAGE else (values[0],)), ()",
        "return ((base,) if base < isa.BASE_PAGE else ()), ()",
    ),
    "mov treated as writing z and n": (
        '"add", "sub", "and", "or", "xor", "not", "shl", "shr", "par",',
        '"add", "sub", "and", "or", "xor", "not", "shl", "shr", "par", "mov",',
    ),
    "start misses MAIL0": (
        "old_in = {start: ALL_OLD}",
        'old_in = {start: ALL_OLD & ~FLAG_BIT["MAIL0"]}',
    ),
    "bz and bnz do not read z": (
        'self.reads_z = self.name in ("bz", "bnz")',
        "self.reads_z = False",
    ),
    "any clear clears all flags": (
        "after_old = old_in[state] & ~ins.clears_mask()",
        "after_old = 0 if ins.clears_mask() else old_in[state]",
    ),
    "jal does not record return address": (
        '    if ins.name == "jal":',
        "    if False:",
    ),
    "SYS.FLAGS read ignored": (
        "kind = _sys_flags_load_kind(ins, val_in[state])",
        "kind = None",
    ),
}


def run_command(command, cwd, env):
    try:
        done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
        text = (done.stdout + done.stderr).strip().splitlines()
        fault = [line for line in text if line.startswith(("FAULT", "FAILED"))]
        if done.returncode and not fault:
            fault = ["exit %d: %s" % (done.returncode, text[-1] if text else "")]
        return fault[0] if done.returncode else None
    except subprocess.TimeoutExpired:
        return "timeout after 120 s"


def caught(name, n_programs, seed, runner):
    """Returns (test_flags_fault, check_fault); None means not caught. name=None checks unmodified copy."""
    old, new = MUTANTS.get(name, ("", ""))
    source = (SW / "quartet" / "flags.py").read_text(encoding="utf-8")
    if old and source.count(old) != 1:
        raise SystemExit("%s: target text occurs %d times in flags.py" % (name, source.count(old)))
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder)
        sw_copy = copy / "sw"
        shutil.copytree(SW / "quartet", sw_copy / "quartet", ignore=shutil.ignore_patterns("__pycache__"))
        (sw_copy / "tests").mkdir()
        for file in ("conftest.py", "test_flags.py"):
            shutil.copy(SW / "tests" / file, sw_copy / "tests")
        # Link repo-root data folders in case test_flags.py resolves paths from __file__.
        root = HERE.parents[1]
        for entry in ("examples", "verif", "docs"):
            target = root / entry
            if target.exists():
                (copy / entry).symlink_to(target)
        (sw_copy / "quartet" / "flags.py").write_text(source.replace(old, new) if old else source, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(sw_copy), QUARTET_FLAG_RUNNER=runner)
        pytest_cmd = [sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                      str(sw_copy / "tests" / "test_flags.py")]
        check_cmd = [sys.executable, "-B", str(HERE / "check.py"),
                     "--programs", str(n_programs), "--seed", str(seed), "--jobs", "1"]
        return (run_command(pytest_cmd, root, env), run_command(check_cmd, root, env))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="run only mutants containing any of these substrings")
    parser.add_argument("--programs", type=int, default=500)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("-v", action="store_true", help="print first failure per mutant")
    args = parser.parse_args()

    names = [name for name in MUTANTS if not args.names or any(part in name for part in args.names)]
    runner = model.compiled()
    baseline = caught(None, args.programs, args.seed, runner)
    if any(baseline):
        raise SystemExit("unmodified flags.py failed: %s" % (baseline,))

    missed = 0
    check_only = []
    check_all = []
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda n: caught(n, args.programs, args.seed, runner), names))
    for name, (tests, check) in zip(names, results):
        missed += not (tests or check)
        if check:
            check_all.append(name)
        if check and not tests:
            check_only.append(name)
        print("%-44s %-12s %-10s%s" % (
            name,
            "test_flags" if tests else "-",
            "check.py" if check else "-",
            "" if (tests or check) else "  MISSED",
        ), flush=True)
        if args.v:
            print("    test_flags: %s\n    check.py:   %s" % (tests, check))

    print("%d of %d mutants caught (check.py catches %d, %d alone); seeds %d..%d"
          % (len(names) - missed, len(names), len(check_all), len(check_only),
             args.seed, args.seed + args.programs - 1))
    if check_only:
        print("check.py alone: " + ", ".join(check_only))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
