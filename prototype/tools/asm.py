#!/usr/bin/env python3
"""Assembler for the sequencer prototype.

Usage: asm.py out.hex program.s[@address] [program.s@address ...]
Writes 1024 words, one hexadecimal word per line, ready for $readmemh.
"""
import re
import sys

REG = {f"r{i}": i for i in range(8)} | {"osr": 6, "isr": 7}
ALU = {"add": 0, "sub": 1, "and": 2, "or": 3, "xor": 4, "mov": 5, "shl": 6, "shr": 7}
BRANCH = {"jmp": 0, "bz": 1, "bnz": 2, "bdue": 3}
DEPTH = 1024


class AsmError(Exception):
    pass


def number(text, lo, hi):
    value = int(text, 0)
    if not lo <= value <= hi:
        raise AsmError(f"{text} is outside {lo}..{hi}")
    return value


def encode(op, args, pc, labels):
    """Returns the 16-bit word of one instruction."""
    flags = set()
    while args and args[-1] in ("t", "msb", "od", "to"):
        flags.add(args.pop())

    def allow(*names):
        if flags - set(names):
            raise AsmError(f"{op} does not take {sorted(flags - set(names))}")
        return flags

    def rel(label):
        if label not in labels:
            raise AsmError(f"unknown label {label}")
        distance = labels[label] - pc
        if not -256 <= distance <= 255:
            raise AsmError(f"label {label} is too far ({distance})")
        return distance & 0x1FF

    def reg(text):
        if text not in REG:
            raise AsmError(f"{text} is not a register")
        return REG[text]

    if op == "nop":
        return 0x0000
    if op == "signal":
        return 0x0200 | number(args[0], 0, 255)
    if op in ("ldi", "ldih"):
        return 0x1000 | (op == "ldih") << 8 | reg(args[0]) << 9 | number(args[1], 0, 255)
    if op == "addi":
        return 0x2000 | reg(args[0]) << 9 | number(args[1], -128, 127) & 0xFF
    if op in ALU:
        source = reg(args[1]) if len(args) > 1 else 0
        return 0x3000 | reg(args[0]) << 9 | source << 6 | ALU[op]
    if op == "now":
        return 0x3008 | reg(args[0]) << 9
    if op in BRANCH:
        return 0x4000 | BRANCH[op] << 9 | rel(args[0])
    if op == "djnz":
        return 0x5000 | reg(args[0]) << 9 | rel(args[1])
    if op == "out":
        f = allow("msb", "t", "od")
        return 0x6000 | number(args[0], 0, 15) << 8 | ("msb" in f) << 7 | ("t" in f) << 6 | ("od" in f) << 4
    if op == "in":
        return 0x7000 | number(args[0], 0, 15) << 8 | ("msb" in allow("msb")) << 7
    if op in ("hi", "lo", "z"):
        level = {"hi": 0xC0, "lo": 0x40, "z": 0x80}[op]
        return 0x8000 | number(args[0], 0, 15) << 8 | level | ("t" in allow("t")) << 5
    if op == "waitp":
        return 0x9000 | number(args[0], 0, 15) << 8 | number(args[1], 0, 1) << 7 | ("to" in allow("to")) << 6
    if op == "waitt":
        return 0xA000 | reg(args[0]) << 9
    if op in ("ld", "st"):
        return (0xB000 if op == "ld" else 0xC000) | reg(args[0]) << 9 | reg(args[1]) << 6 | number(args[2], 0, 63)
    if op == "sync":
        return 0xE000 | reg(args[0]) << 9
    if op == "waite":
        return 0xF000 | ("to" in allow("to")) << 8 | number(args[0], 1, 255)
    raise AsmError(f"unknown instruction {op}")


def assemble(path, origin):
    """Returns {address: word} for one program."""
    labels, code = {}, []
    for n, line in enumerate(open(path), 1):
        line = line.split(";")[0].strip()
        if not line:
            continue
        if line.endswith(":"):
            labels[line[:-1]] = origin + len(code)
        else:
            code.append((n, re.split(r"[\s,]+", line)))
    words = {}
    for k, (n, (op, *args)) in enumerate(code):
        try:
            words[origin + k] = encode(op, args, origin + k, labels)
        except (AsmError, IndexError, ValueError) as error:
            raise SystemExit(f"{path}:{n}: {error}")
    return words


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    memory = {}
    for item in sys.argv[2:]:
        path, _, address = item.partition("@")
        words = assemble(path, int(address or "0", 0))
        if memory.keys() & words.keys() or max(words) >= DEPTH:
            raise SystemExit(f"{path}: overlaps another program or runs past word {DEPTH - 1}")
        memory |= words
        print(f"{path}: {len(words)} words at {min(words):#05x}")
    with open(sys.argv[1], "w") as out:
        out.writelines(f"{memory.get(a, 0):04x}\n" for a in range(DEPTH))


if __name__ == "__main__":
    main()
