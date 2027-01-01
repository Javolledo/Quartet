# SPDX-License-Identifier: Apache-2.0
"""The chip of the page against the model that the tests of the repository use, compiled for this computer.

    python native.py record.json            # written by page.mjs

The page gives what went into its chip (levels of the inputs, words of the host and their clocks) and what came out. Here
the native model gets the same, and every pin has to have the same level and enable in every clock. The words of the first
load have to be those of the native assembler and compiler too. Then one bit of one word is changed, and the comparison
has to notice."""
import ctypes as ct
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
for folder in ("verif/bench", "sw", "web/py", "examples/uart", "examples/can", "examples/eth10", "examples/i2c"):
    sys.path.insert(0, str(ROOT / folder))

import build                                    # noqa: E402  of verif/bench
import parts                                    # noqa: E402
from quartet import fabric, isa                 # noqa: E402

build.BUILD = ROOT / "web/build.cache/native"   # nothing is written outside web/
CLOCKS = 100_000                                # at least, after the first load
SEED = 1                                        # as in worker.js
EFPGA = 0x400 + isa.LU_CFG


class Input(ct.Structure):
    _fields_ = [(k, ct.c_uint16) for k in ("pins", "address", "data")] + [
        (k, ct.c_uint8) for k in ("valid", "write", "cluster", "dropped")]


class Output(ct.Structure):
    _fields_ = [(k, ct.c_uint16) for k in ("level", "enable", "data")] + [(k, ct.c_uint8) for k in ("grant", "irq")]


class Ops(ct.Structure):
    _fields_ = [(name, ct.c_void_p) for name in ("clone_state", "copy_state", "drop")]


def chip():
    model, logic = ct.CDLL(str(build.native())), ct.CDLL(str(build.logic()))
    model.q_create.restype = logic.create.restype = ct.c_void_p
    model.q_scramble.argtypes = [ct.c_void_p, ct.c_uint32]
    model.q_step.argtypes = [ct.c_void_p, ct.POINTER(Input), ct.POINTER(Output)]
    model.q_attach_stateful.argtypes = [ct.c_void_p, ct.c_uint, ct.c_uint, ct.c_void_p, ct.c_void_p, Ops]
    handle = model.q_create(2, 16, 39)
    model.q_scramble(handle, SEED)
    ops = Ops(*(ct.cast(getattr(logic, name), ct.c_void_p) for name, _ in Ops._fields_))
    for cluster in (0, 1):
        for unit in (0, 1):
            tick = ct.cast(logic.tick, ct.c_void_p)
            assert model.q_attach_stateful(handle, cluster, unit, tick, logic.create(), ops)
    return model, handle


def compare(record, requests):
    """(clocks, moves of the pins, clocks that differ)."""
    model, handle = chip()
    senses, outputs = dict(pairs(record["senses"], 2)), dict(pairs(record["outputs"], 2))
    queue = iter(requests)
    following = next(queue, None)
    given, out = Input(), Output()
    raw = first = second = senses[0]
    want = different = 0
    for clock in range(record["clock"]):
        raw = senses.get(clock, raw)
        if not given.valid and following and following[0] <= clock:
            _, command, data = following
            given = Input(0, command & 4095, data, 1, command >> 15, command >> 12 & 7, 0)
            following = next(queue, None)
        given.pins = second
        model.q_step(handle, given, out)
        first, second = raw, first
        if out.grant:
            given.valid = 0
        want = outputs.get(clock + 1, want)
        different += out.level | out.enable << 16 != want
    return record["clock"], len(outputs), different


def pairs(flat, size):
    return [tuple(flat[i:i + size]) for i in range(0, len(flat), size)]


def first_load():
    """(command, word) of each write of the first load, from the native assembler and compiler."""
    fabric.cached_words = lambda path: fabric.compile_file(path).words
    board, _ = parts.build(["terminal", "strip", "can", "i2c"])
    return [((0x8000 | write.cluster << 12 | write.address) + i, word) for write in board.plan().writes()
            for i, word in enumerate(write.words)]


def main(path):
    record = json.loads(Path(path).read_text())
    requests = [(clock, command, data) for clock, command, data, _ in pairs(record["requests"], 4)]
    load = [(clock, command, data) for clock, command, data, loading in pairs(record["requests"], 4)
            if loading and command & 0x8000]
    wanted = first_load()
    if [(command, data) for _, command, data in load] != wanted:
        sys.exit("the words of the first load are not those of the native assembler and compiler")
    print(f"- the {len(wanted)} words of the first load are those of the native assembler and compiler")
    if record["clock"] - load[-1][0] < CLOCKS:
        sys.exit(f"the record has less than {CLOCKS:,} clocks after the load")
    clocks, moves, different = compare(record, requests)
    if different:
        sys.exit(f"the pins differ in {different:,} of {clocks:,} clocks")
    print(f"- the same level and enable of every pin in {clocks:,} clocks, with {moves:,} moves")
    at = next(i for i, (_, command, data) in enumerate(requests) if command & 0x8000 and command >> 12 & 7 == 0
              and 0 <= (command & 0xFFF) - EFPGA - 0x100 < 39 and data)     # the first LUT of the strip
    clock, command, data = requests[at]
    for bit in range(16):
        spoiled = requests[:at] + [(clock, command, data ^ 1 << bit)] + requests[at + 1:]
        different = compare(record, spoiled)[2]
        if different:
            print(f"- with bit {bit} of one word of an eFPGA changed, {different:,} clocks differ: noticed")
            return
    sys.exit("an error on purpose was not noticed")


if __name__ == "__main__":
    os.chdir(ROOT)
    main(sys.argv[1])
