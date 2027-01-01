"""Does the self-test use all of the eFPGA, and would it notice if a part of it did not work?

    .venv/bin/python -B sw/demo_board/tests/cover.py            # -j processes, 4 by default

The two stages that load an eFPGA run against the C++ model of the chip, without a simulator, with the host port as
slow as on the pins. It needs a C++ compiler and nothing else.

1. In each line unit of two clusters, every configuration bit has to be written as 0 and as 1, and every output has to
   take every value of its selector.
2. Errors are planted in one line unit, in the configuration words on their way to the chip: each of the 609 bits stuck
   at 0 and stuck at 1, and each value of each output selector taking each other input instead of its own. The
   self-test has to notice every one. All units get the same words, which is checked, so one unit stands for all.

It ends with an error if a bit or a value is not used, or if a planted error is not noticed.

It also prints, without failing, how far the selectors at the inputs of the LUTs and of the counter are covered: one
wrong input, picked at random, for each of their values that the self-test writes.
"""
import argparse
import ctypes
import multiprocessing
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
# The build.py of the bench, which compiles the model, comes before the one of the demo board.
sys.path[:0] = [str(ROOT / "verif/bench"), str(HERE.parent), str(ROOT / "sw")]

import build
import efpga
import selftest
from quartet import isa
from quartet.link import Link, to_bytes, to_words

CFG_WORDS = 39
OUTPUTS = "line0 line1 line2 line3 rx_bit rx_valid tx_stall restart ev0 ev1 crc_bit crc_valid rx_cut".split()
# (word, lowest bit) of the 4-bit selectors that the planted errors above leave out
INNER = {"inputs of the LUTs": [(2 * e + 1, 4 * i) for e in range(16) for i in range(4)],
         "controls of the counter": [(38, 5 * k) for k in range(3)]}
# Clocks of the chip for half a period and for a word of the host port: 8 MHz against 60 MHz, as in the bench.
SPI_HALF, SPI_WORD = 4, 120
SETTLE = 6                          # clocks from a change of a pin outside to the next thing that the board does


class Ops(ctypes.Structure):
    _fields_ = [(name, ctypes.c_void_p) for name in ("clone_state", "copy_state", "drop")]


def libraries(model_path, logic_path):
    model, logic = ctypes.CDLL(str(model_path)), ctypes.CDLL(str(logic_path))
    pointer, u = ctypes.c_void_p, ctypes.c_uint
    for name, result, *args in (("q_create", pointer, u, u, u), ("q_destroy", None, pointer),
                                ("q_attach_stateful", ctypes.c_int, pointer, u, u, pointer, pointer, Ops),
                                ("engine_new", pointer, pointer), ("engine_free", None, pointer),
                                ("request", None, pointer, u, u), ("change", None, pointer, u, u, u),
                                ("predict", u, pointer, u, ctypes.c_char_p, u, u),
                                ("commit_span", ctypes.c_uint64, pointer, u)):
        function = getattr(model, name)
        function.restype, function.argtypes = result, args
    logic.create.restype = pointer
    logic.drop.restype, logic.drop.argtypes = None, [pointer]
    return model, logic


class Chip:
    """The model with its pins: a pin that the chip does not drive has the level from outside, else its pull."""

    def __init__(self, lib, logic, clusters):
        self.lib, self.logic = lib, logic
        self.handle = lib.q_create(clusters, 16, CFG_WORDS)
        self.contexts = []
        ops = Ops(*(ctypes.cast(getattr(logic, name), ctypes.c_void_p) for name, _ in Ops._fields_))
        for c in range(clusters):
            for u in range(isa.N_LU):
                self.contexts.append(logic.create())
                if not lib.q_attach_stateful(self.handle, c, u, logic.tick, self.contexts[-1], ops):
                    raise ValueError("no eFPGA slot %d/%d" % (c, u))
        self.engine = lib.engine_new(self.handle)
        self.out, self.raw, self.clock = 0, 0, 0
        self.outside, self.pull = {}, {}

    def close(self):
        self.lib.engine_free(self.engine)
        self.lib.q_destroy(self.handle)
        for context in self.contexts:
            self.logic.drop(context)

    def level(self, name):
        if name in isa.DRIVE_PINS:
            bit = isa.DRIVE_PINS.index(name)
            if self.out >> 16 + bit & 1:
                return self.out >> bit & 1
        return self.outside.get(name, self.pull.get(name, 0))

    def step(self, limit):
        """Runs up to limit clocks, fewer if the chip grants a request or moves a pin."""
        raw = 0
        for i, name in enumerate(isa.READ_PINS[:13]):
            raw |= self.level(name) << i
        if raw != self.raw:
            self.lib.change(self.engine, raw, 0, 0)
            self.raw = raw
        n = self.lib.predict(self.engine, limit, None, 0, 0)
        answer = self.lib.commit_span(self.engine, n)
        self.out = answer & (1 << 33) - 1
        self.clock += n
        return answer

    def wait(self, clocks):
        end = self.clock + clocks
        while self.clock < end:
            self.step(min(end - self.clock, 4096))

    def transfer(self, data):
        """One command of the host port, with the clocks of each word as in verif/bench/model.py."""
        command, *words = to_words(data)
        write = command >> 15
        start, values = self.clock + SPI_HALF, []
        for offset, word in enumerate(words):
            self.wait(max(0, start + SPI_WORD * (offset + (2 if write else 1)) - self.clock))
            self.lib.request(self.engine, command & 0xF000 | command + offset & 0xFFF, word)
            for _ in range(1000):
                answer = self.step(64)
                if answer >> 33 & 1:
                    break
            else:
                raise RuntimeError("the model does not grant the host")
            values.append(answer >> 34 & 0xFFFF)
        self.wait(max(0, start + SPI_WORD * (len(words) + 1) + 2 * SPI_HALF - self.clock))
        return bytes(len(data)) if write else bytes(4) + to_bytes(values[:-1])


class Pins:
    def __init__(self, chip):
        self.chip = chip

    def drive(self, name, level):
        self.chip.outside[name] = level
        self.chip.wait(SETTLE)

    def release(self, name):
        self.chip.outside.pop(name, None)
        self.chip.wait(SETTLE)

    def read(self, name, pull=None):
        self.chip.outside.pop(name, None)
        self.chip.pull[name] = 0 if pull == "down" else 1
        self.chip.wait(SETTLE)
        return self.chip.level(name)


class Planted(Link):
    """A link that changes the configuration words of one line unit on their way, or that records those of all."""

    def __init__(self, transfer, unit=None, change=None, record=None):
        Link.__init__(self, transfer)
        self.unit, self.change, self.record = unit, change, record

    def write(self, cluster, address, words):
        words = [words] if isinstance(words, int) else list(words)
        for i, word in enumerate(words):
            for u in range(isa.N_LU):
                index = address + i - isa.ADDR_LU[u] - isa.LU_CFG
                if cluster < isa.MAX_CLUSTER and 0 <= index < CFG_WORDS:
                    if self.record is not None:
                        self.record.setdefault((cluster, u), []).append((index, word))
                    if self.change and (cluster, u) == self.unit:
                        words[i] = self.change(index, word)
        Link.write(self, cluster, address, words)


def stuck(word, bit, value):
    def change(index, written):
        if index != word:
            return written
        return written & ~(1 << bit) | value << bit
    return change


def wrong_field(word, low, width, value, other):
    """The selector in these bits takes the input of `other` where it should take that of `value`."""
    def change(index, written):
        if index != word or written >> low & (1 << width) - 1 != value:
            return written
        return written & ~((1 << width) - 1 << low) | other << low
    return change


def wrong_input(output, value, other):
    return wrong_field(*efpga.output_field(output), value, other)


def values_of(output):
    return range(10 if output == 4 else 8)


def faults():
    """(kind, arguments) of every planted error."""
    found = [("stuck", (word, bit, value)) for word, bit in efpga.BITS for value in (0, 1)]
    found += [("wrong input", (j, value, other)) for j in range(13) for value in values_of(j)
              for other in values_of(j) if other != value]
    return found


class Noticed(Exception):
    pass


class Strict(selftest.Test):
    """Stops at the first check that fails: a planted error is noticed, the rest of the test adds nothing."""

    def expect(self, ok, text, *values):
        if not ok:
            raise Noticed(text % values if values else text)
        return ok

    def equal(self, got, want, what, *values):
        return self.expect(got == want, "%s is 0x%04X instead of 0x%04X", what % values if values else what, got, want)


def start(paths):
    global LIBRARIES
    LIBRARIES = libraries(*paths)


def noticed(fault):
    """The first check of the self-test that fails with this error in line unit 0 of cluster 0, or None."""
    kind, arguments = fault if fault else (None, ())
    change = {"stuck": stuck, "wrong input": wrong_input, "wrong field": wrong_field}.get(kind)
    chip = Chip(*LIBRARIES, clusters=1)
    try:
        link = Planted(chip.transfer, (0, 0), change(*arguments) if change else None)
        test = Strict(link, Pins(chip), True, 60000000)
        try:
            test.loop(0, 0)                 # the order of the stages
            test.fabric(0, 0)
        except Noticed as error:
            return str(error)
        return None
    finally:
        chip.close()


def use():
    """Runs the two stages as the board does, on two clusters, and returns the words written to each unit."""
    record = {}
    chip = Chip(*LIBRARIES, clusters=2)
    try:
        results = selftest.run(Planted(chip.transfer, record=record), Pins(chip), quick=True,
                               stages=("lines", "efpga"), log=lambda line: None)
        clocks = chip.clock
    finally:
        chip.close()
    for name, entry in results.items():
        if not entry["ok"]:
            raise SystemExit("the self-test fails without any error planted: %s: %s" % (name, entry["errors"][:3]))
    return record, clocks


def check_use(record):
    """Prints what is used and returns the number of things that are missing."""
    missing = 0
    for unit in ((c, u) for c in range(2) for u in range(isa.N_LU)):
        words = record.get(unit, [])
        bits = [(w, b, value) for w, b in efpga.BITS for value in (0, 1)
                if not any(index == w and word >> b & 1 == value for index, word in words)]
        values = []
        for j in range(13):
            index_of, low, width = efpga.output_field(j)
            used = {word >> low & (1 << width) - 1 for index, word in words if index == index_of}
            values += ["%s=%d" % (OUTPUTS[j], v) for v in values_of(j) if v not in used]
        print("cluster %d unit %d: %d of %d configuration bits written as 0 and as 1, %d of %d output selector values"
              % (unit + (609 - len({(w, b) for w, b, _ in bits}), 609,
                         sum(len(values_of(j)) for j in range(13)) - len(values),
                         sum(len(values_of(j)) for j in range(13)))))
        for w, b, value in bits:
            print("    never written: bit %d.%d as %d" % (w, b, value))
        if values:
            print("    never used:", " ".join(values))
        missing += len(bits) + len(values)
    first = record.get((0, 0))
    if any(words != first for words in record.values()):
        print("the units do not get the same configuration words")
        missing += 1
    return missing


def inner_faults(words):
    """(name, selector values there are, planted errors) of the selectors of INNER, from the words of one unit."""
    rng = random.Random(1)
    for name, fields in INNER.items():
        planted = [("wrong field", (word, low, 4, value, rng.choice([v for v in range(16) if v != value])))
                   for word, low in fields for value in range(16)
                   if any(index == word and written >> low & 15 == value for index, written in words)]
        yield name, 16 * len(fields), planted


def describe(fault):
    kind, arguments = fault
    if kind == "stuck":
        return "bit %d.%d stuck at %d" % arguments
    return "%s: selector value %d takes input %d" % ((OUTPUTS[arguments[0]],) + arguments[1:])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-j", type=int, default=4, help="processes")
    parser.add_argument("--use-only", action="store_true", help="only what is used, no planted errors")
    args = parser.parse_args()
    paths = (build.native(), build.logic())
    start(paths)
    record, clocks = use()
    print("stages lines and efpga on two clusters: %.1f ms of the chip" % (clocks / 60000))
    failed = check_use(record) > 0
    if args.use_only:
        return int(failed)
    if noticed(None) is not None:
        raise SystemExit("the self-test fails without any error planted")
    planted = faults()
    with multiprocessing.Pool(args.j, initializer=start, initargs=(paths,)) as pool:
        answers = pool.map(noticed, planted, chunksize=4)
        inner = [(name, total, pool.map(noticed, errors, chunksize=4))
                 for name, total, errors in inner_faults(record[(0, 0)])]
    for kind in ("stuck", "wrong input"):
        group = [(fault, answer) for fault, answer in zip(planted, answers) if fault[0] == kind]
        seen = sum(answer is not None for _, answer in group)
        print("%s: %d of %d planted errors noticed (%.1f %%)" % (kind, seen, len(group), 100 * seen / len(group)))
    for fault, answer in zip(planted, answers):
        if answer is None:
            print("    not noticed:", describe(fault))
            failed = True
    for name, total, found in inner:
        print("not required: %s: %d of %d selector values written, a wrong input noticed for %d of them"
              % (name, len(found), total, sum(answer is not None for answer in found)))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
