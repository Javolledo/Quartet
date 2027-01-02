"""Settings that a driver accepts and with which its program is late, on the C++ model of the chip.

    .venv/bin/python -B verif/timing/faults/drivers.py

For each one: refused by the driver, in time, or late. Exit code 1 while one is late.
D is TIME minus the deadline: a timed action is late over 0, and a `waitt` over 3."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE.parent), str(ROOT / "examples/pulse_family"), str(ROOT / "examples/clocked_family"),
                str(ROOT / "examples/coded_family")]

import model                            # noqa: E402  verif/timing, and it adds sw
from quartet import timing              # noqa: E402
from quartet.board import Board         # noqa: E402
import clocked_family                   # noqa: E402
import coded_family                     # noqa: E402
import pulse_family                     # noqa: E402


class Memory:
    """What a driver sees of the chip: words that stay as they were written."""

    def __init__(self, words):
        self.words = dict(words)

    def write(self, cluster, address, words):
        for i, word in enumerate([words] if isinstance(words, int) else words):
            self.words[address + i] = word

    def read(self, cluster, address, count=1):
        return [self.words.get(address + i, 0) for i in range(count)]

    def read_word(self, cluster, address):
        return self.read(cluster, address)[0]


def page(board):
    return dict(board._threads[0, 0]["data"])


def reader(hz):
    board = Board()
    clocked_family.Sle4442Reader.add(board, hz=hz)
    return {**page(board), 0: 2, 4: 3}                      # a command, and 3 bytes to read


def lamp(rate):
    board = Board()
    coded_family.add_dsi_lamp(board, rate=rate)
    return page(board)


def swim(hz):
    board = Board()
    coded_family.add_swim_device(board, thread=0, hz=hz)
    return page(board)


def sender(zero, one, bits, **message):
    """Lengths in clocks."""
    us = lambda steps: [(level, clocks / 60) for level, clocks in steps]
    board = Board()
    port = pulse_family.add_sender(board, "uio0", us(zero), us(one))
    memory = Memory(page(board))
    message = {key: us(value) if key in ("head", "tail") else value for key, value in message.items()}
    pulse_family.Sender(memory, port).prepare(bits, **message)
    return memory.words


SHORT, LONG = [(1, 20), (0, 56)], [(1, 56), (0, 20)]
SLE, PULSE = "clocked_family/sle_reader.s", "pulse_family/pulse_out.s"
LAMP, SWIM = "pulse_family/pulse_in.s", "coded_family/swim_device.s"
ALLOWED = {LAMP: 19}                    # its `waitt` is always due, and only moves the deadline on
CASES = [
    ("SLE4442 at 50 kHz", SLE, lambda: reader(50_000)),
    ("SLE4442 at 900 kHz", SLE, lambda: reader(900_000)),
    ("SLE4442 at 900 Hz", SLE, lambda: reader(900)),
    ("pulse_out: bits of 20 + 56 clocks, the limit of the driver", PULSE, lambda: sender(SHORT, LONG, "0110" * 40, gap=300)),
    ("pulse_out: 58 + 20 and 20 + 56 clocks, also over that limit", PULSE,
     lambda: sender([(1, 58), (0, 20)], SHORT, "0110" * 40, gap=300)),
    ("pulse_out: a step of 1 us next to one of 100 ms", PULSE,
     lambda: sender([(1, 60), (0, 6_000_000)], [(1, 120), (0, 6_000_000)], "01", gap=300)),
    ("pulse_out: a head with steps of 16 clocks", PULSE, lambda: sender(SHORT, LONG, "0110", head=[(1, 16), (0, 16)] * 3, gap=300)),
    ("pulse_out: one bit, again and again without a gap", PULSE, lambda: sender(SHORT, LONG, "1", repeat=0)),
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
            # a `waitt` of pulse_out may be late if the action behind it is not, so there only the actions count
            if check.kind != "lost" and value > max(check.limit, ALLOWED.get(name, 0)) and (name != PULSE or check.kind == "action"):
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
