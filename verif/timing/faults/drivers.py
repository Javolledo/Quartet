"""Settings that a driver accepts and with which its program is late, on the C++ model of the chip.

    .venv/bin/python -B verif/timing/faults/drivers.py

For each one: refused by the driver, in time, or late. Exit code 1 while one is late.
D is TIME minus the deadline: a timed action is late over 0, and a `waitt` over 3."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE.parent), str(ROOT / "examples/coded_family")]

import model                            # noqa: E402  verif/timing, and it adds sw
from quartet import timing              # noqa: E402
from quartet.board import Board         # noqa: E402
import coded_family                     # noqa: E402


def page(board):
    return dict(board._threads[0, 0]["data"])


def lamp(rate):
    board = Board()
    coded_family.add_dsi_lamp(board, rate=rate)
    return page(board)


def swim(hz):
    board = Board()
    coded_family.add_swim_device(board, thread=0, hz=hz)
    return page(board)


LAMP, SWIM = "pulse_family/pulse_in.s", "coded_family/swim_device.s"
ALLOWED = {LAMP: 19}                    # its `waitt` is always due, and only moves the deadline on
CASES = [
    ("DSI lamp at 1,200 bit/s", LAMP, lambda: lamp(1_200)),
    ("DSI lamp at 60,000 bit/s", LAMP, lambda: lamp(60_000)),
    ("SWIM device with a clock of 60 MHz", SWIM, lambda: swim(60_000_000)),
    ("SWIM device with a clock of 45 MHz", SWIM, lambda: swim(45_000_000)),
]


def measure(runner, name, words, clocks=400_000):
    """(the flag `late`, {line: highest D} of the deadlines that are late)"""
    source = (ROOT / "examples" / name).read_text()
    pins = []
    if name == SWIM:                    # from the answer to a read on: random levels never give a good command
        source = source.replace("ldi r1, 0", "jmp read", 1)
        pins = [(0, 0, 60), (0, 1, 5000)]
    analysis = timing.analyse(source, name, pins={}, examples=False)
    runner.load(analysis)
    flag, late = 0, {}
    for seed in (1, 5, 9):
        errors, seen = runner.random(analysis, seed, 1, clocks, [(i, words.get(i, 0), words.get(i, 0)) for i in range(256)], pins)
        flag |= errors & 1
        for check in analysis.checks.values():
            value = seen.get((check.pc, None, None), (0, -1))[1]
            if check.kind != "lost" and value > max(check.limit, ALLOWED.get(name, 0)):
                late[check.line] = max(value, late.get(check.line, value))
    return flag, late


def main():
    runner, bad = model.Runner(), 0
    for title, name, words in CASES:
        try:
            words = words()
        except ValueError as problem:
            print("%-62s refused: %s" % (title, problem))
            continue
        flag, late = measure(runner, name, words)
        bad += bool(late)
        text = ", ".join("line %d: D = %d" % item for item in sorted(late.items()))
        print("%-62s %s%s" % (title, "LATE  " + text if late else "in time", "  (flag `late`)" if flag else ""))
    runner.close()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
