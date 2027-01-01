"""Breaks the JTAG target on purpose, one place at a time. Its tests have to notice every one.

    .venv/bin/python -B examples/jtag_target/mutants.py [words of a name]
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
V, S, LONG, BOX, TRST = "jtag_target.v", "jtag_target.s", "long.s", "mailbox.s", "trst.s"
PY, TEST = "jtag_target.py", "protocol.py"
GUARD = """        tstp  LU.LINE3, 1
        bz    idle
        st    r1, LU.SEEDH"""
LOOK = "        teste LU.EV0 | LU.EV1 | LU.TXE, get\n        bnz   event\n"

# name: (test, file, text that is there once, what goes in its place). Or several of each
MUTANTS = {
    "Exit2-DR goes back to Pause": ("walk", V, "UPDATE_DR : SHIFT_DR;", "UPDATE_DR : PAUSE_DR;"),
    "Exit1-IR goes back to Shift": ("walk", V, "UPDATE_IR : PAUSE_IR;", "UPDATE_IR : SHIFT_IR;"),
    "Update-DR goes always to Idle": ("walk", V, "UPDATE_DR:  next = tms ? SELECT_DR : IDLE;", "UPDATE_DR:  next = IDLE;"),
    "Select-IR never resets": ("walk", V, "tms ? RESET     : CAPTURE_IR", "CAPTURE_IR"),
    "TDO changes at the rising edge": ("chain", V, "if (!pin[0]) begin", "if (pin[0]) begin"),
    "TDO is never released": ("walk", V, "drive <= shift;", "drive <= drive | shift;"),
    "the controller holds TMS and TDI for 10 ns only": ("inputs", TEST, "SETUP, HOLD = 17, 17", "SETUP, HOLD = 17, 10"),
    "the controller sets TMS and TDI only 10 ns before": ("inputs", TEST, "SETUP, HOLD = 17, 17", "SETUP, HOLD = 10, 17"),
    "TMS and TDI at the falling edge": ("complete", V, "rise = pin[0] & ~pin_q[0]", "rise = ~pin[0] & pin_q[0]"),
    "Capture-IR gives 0": ("walk", S, "select: st    r5, LU.SEEDH", "select: st    r4, LU.SEEDH"),
    "the instruction is not compared": ("walk", S, "        bz    found + LONG_IR * (half - found)\n",
                                        "        jmp   found + LONG_IR * (half - found)\n"),
    "the upper half of the instruction is not compared": ("walk", S, "        cmp   r2, r7\n        bz    found\n", "        jmp   found\n"),
    "the thread does not look at the flags while it serves the host": (
        "new_values", S, ("        bnz   unseen\n" + LOOK, "        ld    r2, [NEWL]\n" + LOOK),
        ("        bnz   unseen\n", "        ld    r2, [NEWL]\n")),
    "a reset selects the last register": ("walk", S, "        ldi   r0, ID_ROW\n        own   r0, r0\n", ""),
    "the instruction counts at Exit1-IR": ("walk", S, "        cmpi  r7, EV1\n        bnz   not_yet\n", ""),
    "the number comes long before its value": (
        "torn", S, "        st    r3, [r0+BEFORE]\n        st    r1, [r0+VALUEH]\n",
        "        st    r3, [r0+BEFORE]\n        st    r3, [r0+AFTER]\n        ldi   r7, 60\nwaits:  djnz  r7, waits\n        st    r1, [r0+VALUEH]\n"),
    "the host does not compare the two numbers": ("torn", PY, "if before == after:", "if True:"),
    "keep does not keep": ("walk", S, "keep:   st    r1, [r0+SEEDH]", "keep:   st    r1, [r0+VALUEH]"),
    "the value of the host comes in the middle of a scan": ("new_values", S, GUARD, GUARD.replace("bz    idle", "nop")),
    "half a value of the host": ("walk", S, "        st    r2, [r4+SEEDL]\n", ""),
    "Select-IR and a reset at once count as late": ("walk", S, "        jmp   reset                 ; Select-IR", "        jmp   late                  ; Select-IR"),
    "the two words on their way are mixed up": ("walk", LONG, "        mov   r1, r2\n", ""),
    "the transmitter keeps an old word": ("walk", LONG, "        st    r4, LU.CTRL           ; the transmitter forgets what it had\n", ""),
    "the last word is always whole": ("walk", LONG, "        st    r7, PAIR.8 ", "        st    r4, PAIR.8 "),
    "a long value of the host comes in the middle of a scan": (
        "new_values", LONG, ("        bz    long_idle\n", "        bz    restore\n"), ("", "")),
    "the mailbox takes a word without room": ("mailbox", BOX, "        cmpi  r1, 32\n", "        cmpi  r1, 40\n"),
    "an answer counts without its flag": ("mailbox", BOX, "        and   r2, r7\n", ""),
    "the mailbox shows a word twice": ("mailbox", BOX, "        st    r1, [OUT_TAIL]\n", ""),
    "TRST looks like an Update": ("trst", LONG, "        bz    long_update\n", "        jmp   long_update\n"),
    "nobody is told of TRST": ("trst", TRST, "        st    r2, LU.TXD\n", ""),
    "the receiver keeps a word when the thread stops": ("restart", S, "        ld    r1, LU.RXD\n", ""),
}


def caught(name):
    """(caught, the message of the test that noticed it)."""
    test, file, old, new = MUTANTS[name]
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work) / "jtag_target"
        shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("__pycache__"))
        text = (folder / file).read_text()
        for before, after in zip(old, new) if isinstance(old, tuple) else ((old, new),):
            if text.count(before) != 1:
                return False, f"the text to break is {text.count(before)} times in {file}"
            text = text.replace(before, after)
        (folder / file).write_text(text)
        env = {**os.environ, "COCOTB_TEST_FILTER": test, "WALKS": "8", "STEPS": "2500"}
        run = subprocess.run([sys.executable, "-B", ROOT / "verif/bench/run.py", folder], env=env, capture_output=True, text=True)
    out = run.stdout + run.stderr
    if "0/1 passed" not in out:
        return False, "the tests pass" if "1/1 passed" in out else out[-300:]
    reasons = [line.strip() for line in out.splitlines() if "Error:" in line]
    if not reasons or "FabricError" in out or "AsmError" in out or "BoardError" in out:
        return False, f"it does not build: {reasons[:1]}"
    return True, reasons[0][:110]


def main():
    names = [name for name in MUTANTS if all(word in name for word in sys.argv[1:])]
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(caught, names))
    for name, (good, text) in zip(names, results):
        print(f"{'caught' if good else 'NOT CAUGHT'}: {name}. {text}")
    missed = sum(not good for good, _ in results)
    print(f"{len(names) - missed} of {len(names)} caught")
    return missed != 0


if __name__ == "__main__":
    raise SystemExit(main())
