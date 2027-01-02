"""Runs quartet.flags on every program of the examples. It fails if one has a finding that nobody has judged.

    .venv/bin/python -B verif/flags/examples.py > verif/flags/examples.txt"""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXAMPLES = ROOT / "examples"
sys.path.insert(0, str(ROOT / "sw"))

from quartet import asm, flags  # noqa: E402

spec = importlib.util.spec_from_file_location("timing_examples", HERE.parent / "timing" / "examples.py")
timing_examples = importlib.util.module_from_spec(spec)
spec.loader.exec_module(timing_examples)                        # its notes have the pins that a driver gives

JOINED = {"jtag_target/jtag_target.s": ("jtag_target/mailbox.s", "jtag_target/long.s")}         # as jtag_target.py does


def programs():
    """(name, source) of every program. One that can get parts comes alone and with them."""
    parts = {part for joined in JOINED.values() for part in joined}
    for path in sorted(EXAMPLES.rglob("*.s")):
        name = path.relative_to(EXAMPLES).as_posix()
        if name in parts:
            continue
        source = path.read_text()
        yield name, source
        if name in JOINED:
            yield name + " with its parts", source + "".join((EXAMPLES / part).read_text() for part in JOINED[name])


def main():
    notes = timing_examples.read_notes(HERE.parent / "timing" / "examples.txt")
    rows, bad, harmless = [], 0, 0
    for name, source in programs():
        try:
            result = flags.analyse(source, name, pins=notes[name][0] if name in notes else {})
        except asm.AsmError as problem:
            rows.append(f"{name}: does not assemble: {problem.errors[0]}")
            bad += 1
            continue
        bad += not result.good()
        harmless += len(result.accepted)
        rows.append(result.report().rstrip() or f"{name}: nothing")
    print(f"# Old event flags in the {len(rows)} programs of the examples. Made by verif/flags/examples.py.")
    print(f"# Programs with a finding that nobody has judged: {bad}. Findings accepted with a reason: {harmless}.\n")
    print("\n".join(rows))
    return bad != 0


if __name__ == "__main__":
    sys.exit(main())
