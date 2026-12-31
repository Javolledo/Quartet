#!/usr/bin/env python3
"""Compiles a Verilog program for the 16-LUT block into its configuration words.

Usage: fabtool.py program.v out.bit
Yosys maps the program to LUT4 and flip-flops, then a random search with restarts finds a placement
in which the depopulated crossbar can route every net. Writes 35 words of 16 bits.
Every flip-flop of the block runs on the chip clock, so a program with any other clock or reset is rejected.
"""
import itertools
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
N, LUT_BITS, SINKS = 16, 33, 12
INPUT = {**{("pin", i): i for i in range(4)}, ("tx_bit", 0): 4, ("tx_end", 0): 5, ("tx_half", 0): 6,
         ("tx_act", 0): 7, ("rx_mid", 0): 8, ("rx_end", 0): 9, ("crc_msb", 0): 10,
         **{("vpin", i): 12 + i for i in range(4)}}
SINK = {**{("line", i): i for i in range(4)}, ("rx_bit", 0): 4, ("rx_valid", 0): 5, ("tx_stall", 0): 6,
        ("rx_restart", 0): 7, ("ev", 0): 8, ("ev", 1): 9, ("crc_bit", 0): 10, ("crc_valid", 0): 11}

# XT[k][j] = signal that LUT input k sees at multiplexer position j, read from the same table as the RTL
_bits = re.search(r"'b([01]+)", open(f"{ROOT}/rtl/xbar.vh").read()).group(1)[::-1]
XT = [[int(_bits[(k * 16 + j) * 5:(k * 16 + j) * 5 + 5][::-1], 2) for j in range(16)] for k in range(4)]
VISIBLE = [set(row) for row in XT]
PERMS = {n: list(itertools.permutations(range(4), n)) for n in range(5)}


def load(path):
    """Synthesises the program. Returns the logic elements [nets, truth table, registered] and the outputs."""
    with tempfile.TemporaryDirectory() as tmp:
        script = (f"read_verilog -sv {ROOT}/fabric/lib.v {path}; synth -top fab -flatten; "
                  f"dfflegalize -cell $_DFF_PN0_ x; abc -lut 4; opt_clean -purge; write_json {tmp}/net.json")
        subprocess.run(["yosys", "-q", "-p", script], check=True)
        module = json.load(open(f"{tmp}/net.json"))["modules"]["fab"]
    net, luts, flops = {}, {}, {}
    clk, rst_n = (module["ports"][name]["bits"][0] for name in ("clk", "rst_n"))
    for port, d in module["ports"].items():
        if d["direction"] == "input" and port not in ("clk", "rst_n"):
            for i, bit in enumerate(d["bits"]):
                net[bit] = ("x", INPUT[(port, i)])
    for cell in module["cells"].values():
        c = cell["connections"]
        if cell["type"] == "$lut":
            luts[c["Y"][0]] = (c["A"], int(cell["parameters"]["LUT"], 2))
        elif cell["type"] == "$_DFF_PN0_":
            if c["C"][0] != clk or c["R"][0] != rst_n:
                raise SystemExit(f"{path}: every flip-flop must use posedge clk and negedge rst_n")
            flops[c["Q"][0]] = c["D"][0]
        else:
            raise SystemExit(f"{path}: cell {cell['type']} does not exist in the LUT block")
    outputs = [(SINK[(port, i)], bit) for port, d in module["ports"].items() if d["direction"] == "output"
               for i, bit in enumerate(d["bits"])]
    uses = [b for a, _ in luts.values() for b in a] + list(flops.values()) + [b for _, b in outputs]
    fanout = {b: uses.count(b) for b in set(uses)}
    elements, packed = [], set()
    for q, d in flops.items():                    # a LUT that feeds only one flop shares its element
        if d in luts and fanout[d] == 1:
            packed.add(d)
            elements.append([luts[d][0], luts[d][1], True])
        else:
            elements.append([[d], 0b10, True])
        net[q] = ("r", len(elements) - 1)
    for y, (a, table) in luts.items():
        if y not in packed:
            elements.append([a, table, False])
            net[y] = ("l", len(elements) - 1)
    for bit in {b for _, b in outputs if net.get(b, ("x",))[0] == "x"}:   # outputs can only be driven by an element
        if isinstance(bit, str):
            raise SystemExit(f"{path}: constant outputs are not supported, leave the port out")
        elements.append([[bit], 0b10, False])
        net[("copy", bit)] = ("l", len(elements) - 1)
    for e in elements:                            # folds constant inputs into the truth table
        a, table, _ = e
        keep = [i for i, b in enumerate(a) if not isinstance(b, str)]
        ones = sum(1 << i for i, b in enumerate(a) if b == "1")
        folded = 0
        for v in range(1 << len(keep)):
            index = ones + sum(1 << keep[j] for j in range(len(keep)) if v >> j & 1)
            folded |= (table >> index & 1) << v
        e[0], e[1] = [net[a[i]] for i in keep], folded
    return elements, [(j, net.get(("copy", b), net[b])) for j, b in outputs]


def place(elements, outputs, seconds=20):
    """Returns the position of every element and the LUT input used by each of its nets."""
    n = len(elements)
    if n > N:
        raise SystemExit(f"{n} elements do not fit in {N}")
    comb = {i for i, e in enumerate(elements) if not e[2]}
    second = {i for i, e in enumerate(elements) if any(kind == "l" for kind, _ in e[0])}
    if comb & second:
        raise SystemExit("a LUT that reads another LUT must end in a flip-flop: split the logic or register it")
    slots = [range(8) if i in comb else range(8, 16) if i in second else range(16) for i in range(n)]

    def match(i, pos):
        s = [v if kind == "x" else 16 + pos[v] for kind, v in elements[i][0]]
        return next((p for p in PERMS[len(s)] if all(s[j] in VISIBLE[p[j]] for j in range(len(s)))), None)

    def cost(pos):
        return (sum(match(i, pos) is None for i in range(n))
                + sum(pos[v] % 4 != j % 4 or pos[v] < 4 for j, (_, v) in outputs))

    start = time.time()
    while time.time() - start < seconds:
        free = list(range(N))
        random.shuffle(free)
        pos = {}
        for i in sorted(range(n), key=lambda i: len(slots[i])):
            pos[i] = next(s for s in free if s in slots[i])
            free.remove(pos[i])
        current = cost(pos)
        for _ in range(3000):
            if current == 0:
                return pos, {i: match(i, pos) for i in range(n)}
            i = random.randrange(n)
            target = random.choice(slots[i])
            other = next((k for k in pos if pos[k] == target), None)
            if other is not None and pos[i] not in slots[other]:
                continue
            new = dict(pos)
            new[i] = target
            if other is not None:
                new[other] = pos[i]
            c = cost(new)
            if c <= current or random.random() < 0.02:
                pos, current = new, c
    raise SystemExit("no placement found")


def configuration(elements, outputs, pos, inputs):
    config = 0
    for i, (nets, table, registered) in enumerate(elements):
        p, word = inputs[i], 0
        for address in range(16):
            word |= (table >> sum((address >> p[j] & 1) << j for j in range(len(nets))) & 1) << address
        for j, (kind, v) in enumerate(nets):
            word |= XT[p[j]].index(v if kind == "x" else 16 + pos[v]) << (16 + 4 * p[j])
        if not registered:
            word |= 1 << 32
        config |= word << (LUT_BITS * pos[i])
    for j, (_, v) in outputs:
        config |= (pos[v] // 4) << (N * LUT_BITS + 2 * j)
    return config


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    random.seed(3)
    elements, outputs = load(sys.argv[1])
    pos, inputs = place(elements, outputs)
    config = configuration(elements, outputs, pos, inputs)
    words = (N * LUT_BITS + 2 * SINKS + 15) // 16
    with open(sys.argv[2], "w") as out:
        out.writelines(f"{config >> (16 * i) & 0xFFFF:04x}\n" for i in range(words))
    print(f"{os.path.basename(sys.argv[1])}: {len(elements)} of {N} LUTs, {words} configuration words")


if __name__ == "__main__":
    main()
