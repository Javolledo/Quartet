"""Formal proof that a netlist is its RTL, register by register, from any value of the registers: see README.md.

    python verif/gates/equal.py --netlist FILE                 # against src/
    python verif/gates/equal.py --netlist FILE --rev COMMIT    # against src/ of another commit
    python verif/gates/equal.py --netlist FILE --broken 160    # planted errors: each one is noticed, or proved to change nothing

Each register, memory output and input of the chip is a free variable, the same one on both sides. Then what goes into each
register and memory and out of each pin has to be the same function. The pairs only decide what is compared with what: a wrong one
cannot make the proof pass, because it has to be one to one and every function has to be equal.
"""
import json
import lzma
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aig import ALL, WIDTH, Aig, also_never, never

ROOT = Path(__file__).resolve().parents[2]
TOP, MACRO = "tt_um_javolledo_quartet", "RM_IHPSG13_"
LIBRARY = "sg13cmos5l_stdcell_typ_1p20V_25C.lib"
STATE = re.compile(r"\$_(DFF|DLATCH)_([PN])(?:([PN])([01]))?_")      # kind, edge or level, level of the reset, value of the reset
CODES = 256                                      # largest table of codes of the state machines
sys.setrecursionlimit(1_000_000)


# ---- reading ----

def library():
    places = [os.getenv("IHP_LIB"), ROOT / ".local/ihp"]
    if os.getenv("PDK_ROOT"):
        places.insert(0, Path(os.environ["PDK_ROOT"]) / os.getenv("PDK", "ihp-sg13cmos5l") / "libs.ref/sg13cmos5l_stdcell/lib")
    for place in filter(None, places):
        if (Path(place) / LIBRARY).exists():
            return (Path(place) / LIBRARY).resolve()
    raise SystemExit(f"no {LIBRARY}: set PDK_ROOT, or IHP_LIB to its folder")


def yosys(script, out):
    run = subprocess.run(["yosys", "-q", "-p", f"{script}; write_json {out}"], capture_output=True, text=True)
    if run.returncode:
        raise SystemExit("Yosys: " + run.stderr.strip()[-600:])
    return json.loads(Path(out).read_text())["modules"]


def read(netlist, src, clusters=None):
    """(RTL, netlist, cells of the library) as Yosys writes them. No pass that optimises touches the RTL."""
    lib, config = library(), json.loads((src / "config.json").read_text())
    if clusters is None:
        clusters = next(int(p.split("=")[1]) for p in config["SYNTH_PARAMETERS"] if p.startswith("N_CLUSTER="))
    files = " ".join(str(src / name) for name in (src / "files.f").read_text().split())
    defines = " ".join(f"-D{name}" for name in config["VERILOG_DEFINES"])
    with tempfile.TemporaryDirectory() as work, ThreadPoolExecutor(3) as pool:
        work = Path(work)
        plain = netlist
        if netlist.suffix == ".xz":
            plain = work / "netlist.v"
            plain.write_bytes(lzma.decompress(netlist.read_bytes()))
        box = f"read_liberty -lib -ignore_miss_func {lib}; read_verilog {src}/sram_bb.v"
        rtl = pool.submit(yosys, f"{box}; read_verilog -sv {defines} {files}; chparam -set N_CLUSTER {clusters} {TOP}; "
                          f"hierarchy -check -top {TOP}; proc -noopt -norom; flatten; techmap; simplemap", work / "rtl.json")
        gates = pool.submit(yosys, f"{box}; read_verilog {plain}; hierarchy -check -top {TOP}", work / "gates.json")
        cells = pool.submit(yosys, f"read_liberty -ignore_miss_func {lib}; simplemap", work / "cells.json")
        return rtl.result()[TOP], gates.result()[TOP], cells.result()


class Module:
    def __init__(self, module):
        self.cells, self.ports = module["cells"], module["ports"]
        self.driver = {}
        self.inputs = {bit: (port, i) for port, p in self.ports.items() if p["direction"] != "output"
                       for i, bit in enumerate(p["bits"])}
        for name, cell in self.cells.items():
            for pin, bits in cell["connections"].items():
                if cell["port_directions"][pin] == "output":
                    for i, bit in enumerate(bits):
                        if bit in self.driver or bit in self.inputs or isinstance(bit, str):
                            raise Unusable(f"two drivers in the net of {name}.{pin}")
                        self.driver[bit] = name, pin, i
        self.bits = {}                           # name of each wire -> its net
        for name, net in module.get("netnames", {}).items():
            if not net["hide_name"]:
                for i, bit in enumerate(net["bits"]):
                    self.bits[name if len(net["bits"]) == 1 else f"{name}[{i + net.get('offset', 0)}]"] = bit


class Unusable(Exception):
    """The netlist cannot be compared at all: that is also an answer."""


class Side:
    """The logic of the RTL or of the netlist, built in `aig` as it is asked for. `cut` gives the literal of ("register", name),
    ("memory", name, pin, bit) and ("input", port, bit)."""

    def __init__(self, module, cells, aig, cut):
        self.module, self.cells, self.aig, self.cut = module, cells, aig, cut
        self.known, self.free = {}, Counter()

    def unknown(self, why):
        self.free[why] += 1
        return self.aig.variable()

    def literal(self, bit, inside=None):
        """Of a net of the chip, or of one inside a cell of the library."""
        if bit in ("0", "1"):
            return int(bit)
        if bit in ("x", "z"):
            return self.unknown("x")             # not a value that suits: nothing may depend on it
        key = inside, bit
        if key not in self.known:
            self.known[key] = None
            self.known[key] = self.find(bit, inside)
        if self.known[key] is None:
            raise Unusable(f"a loop of logic through {inside or bit}")
        return self.known[key]

    def find(self, bit, inside):
        module = self.cells[self.module.cells[inside]["type"]] if inside else self.module
        if bit in module.inputs:
            port, i = module.inputs[bit]
            return self.literal(self.module.cells[inside]["connections"][port][i]) if inside else self.cut(("input", port, i))
        if bit not in module.driver:
            return self.unknown("no driver")
        name, pin, i = module.driver[bit]
        kind, wires = module.cells[name]["type"], module.cells[name]["connections"]
        if STATE.fullmatch(kind):
            return self.cut(("register", inside or name))
        if kind in self.cells:
            return self.literal(self.cells[kind].ports[pin]["bits"][i], name)
        if kind.startswith(MACRO):
            return self.cut(("memory", name, pin, i))
        of = lambda pin: self.literal(wires[pin][0], inside)
        if kind == "$_NOT_":
            return of("A") ^ 1
        if kind == "$_AND_":
            return self.aig.both(of("A"), of("B"))
        if kind == "$_OR_":
            return self.aig.either(of("A"), of("B"))
        if kind == "$_XOR_":
            return self.aig.differ(of("A"), of("B"))
        if kind == "$_MUX_":
            return self.aig.choose(of("S"), of("B"), of("A"))
        raise SystemExit(f"cell {kind} is not known here")

    def register(self, name):
        """(kind, clock or gate, next value or data, reset, value of the reset). The clock counts when it rises and the gate and
        the reset when they are 1, whatever the cell does: an inverter in front of its pin is then part of the function."""
        cell, inside = self.module.cells[name], None
        if cell["type"] in self.cells:           # one that also has Q_N is two of these with the same inputs
            inside, (cell, *more) = name, states(self.cells[cell["type"]])
            same = lambda c: (c["type"], {p: b for p, b in c["connections"].items() if p != "Q"})
            assert all(same(c) == same(cell) for c in more), name
        kind, active, low, value = STATE.fullmatch(cell["type"]).groups()
        of = lambda pin: self.literal(cell["connections"][pin][0], inside)
        reset = of("R") ^ (low == "N") if low else 0
        return kind, of("C" if kind == "DFF" else "E") ^ (active == "N"), of("D"), reset, int(value or 0)


def states(module):
    return [c for c in module.cells.values() if STATE.fullmatch(c["type"])]


def registers(module, cells):
    return [n for n, c in module.cells.items() if STATE.fullmatch(c["type"]) or c["type"] in cells and states(cells[c["type"]])]


def cutter(aig, chosen, shared):
    """Inputs and memories are the same variable on both sides. A register is what `chosen` says, or a variable of its own."""
    def cut(key):
        place = chosen if key[0] == "register" else shared
        if key not in place:
            place[key] = aig.variable()
        return place[key]
    return cut


# ---- comparing ----

class Comparison:
    """`pairs` is {register of the RTL: (register of the netlist, 1 if it holds the opposite value)}."""

    def __init__(self, rtl, gates, cells):
        self.rtl, self.gates, self.cells = rtl, gates, cells
        self.ours, self.theirs = registers(rtl, cells), registers(gates, cells)
        self.names = defaultdict(list)
        holder = {rtl.cells[name]["connections"]["Q"][0]: name for name in self.ours}
        for name, bit in rtl.bits.items():
            if bit in holder:
                self.names[holder[bit]].append(name)
        self.pairs = {}
        self.pair_by_name()
        self.by_name = len(self.pairs)
        self.pair_by_function()

    def label(self, name):
        """The name that the RTL gives to the register itself, not those of the ports it goes through."""
        own = lambda n: (not re.search(r"_q\d?(\[|$)", n), len(n), n)
        return min(self.names[name], key=own).replace("u_core.", "") if self.names[name] else name

    def alone(self):
        taken = {name for name, _ in self.pairs.values()}
        return [n for n in self.ours if n not in self.pairs], [n for n in self.theirs if n not in taken]

    def pair_by_name(self):
        """The net with the name of the register, back through buffers and inverters."""
        aig, chosen = Aig(), {}
        side = Side(self.gates, self.cells, aig, cutter(aig, chosen, {}))
        nets = self.gates.bits
        found = {name: {side.literal(nets[n]) for n in names if n in nets} for name, names in self.names.items()}
        holder, taken = {literal: key[1] for key, literal in chosen.items()}, set()
        for name, literals in found.items():
            for literal in sorted(literals):
                other = holder.get(literal & ~1)
                if other and other not in taken and name not in self.pairs:
                    self.pairs[name] = other, literal & 1
                    taken.add(other)

    def pair_by_function(self):
        """For the registers that lost their name, as those with a 1 in reset, which the library does not have: synthesis keeps
        the opposite value. With all of them at their reset value, two that are a pair get the same next value. For those that are
        still like another one: what changes in the rest of the chip when that register changes."""
        ours, theirs = self.alone()
        if not ours or not theirs:
            return
        aig, left, right = self.build()
        mine, other = ({n: side.register(n) for n in names} for side, names in ((left, ours), (right, theirs)))
        outputs = self.outputs(left, right)
        values = aig.values(0)
        for side, known in ((left, mine), (right, other)):
            for name, (*_, value) in known.items():
                values[side.cut(("register", name)) >> 1] = ALL * value
        word = aig.simulate(values)
        groups = defaultdict(lambda: ([], []))
        for which, known in enumerate((mine, other)):
            for name, (kind, clock, data, reset, value) in known.items():
                groups[kind, word(clock), word(data) ^ ALL * value, word(reset)][which].append(name)

        def effect(side, which, name):
            node = side.cut(("register", name)) >> 1
            changed = aig.simulate(values | {node: values[node] ^ ALL})
            return tuple(hash(changed(o[which]) ^ word(o[which])) for o in outputs)

        for some, others in groups.values():
            if len(some) > 1 and others or len(others) > 1 and some:
                effects = {}
                for name in others:
                    effects.setdefault(effect(right, 2, name), name)
                some = [(n, effects.pop(e)) for n, e in ((n, effect(left, 1, n)) for n in some) if e in effects]
            else:
                some = list(zip(some, others))
            for name, pair in some:
                self.pairs[name] = pair, mine[name][4] ^ other[pair][4]

    def build(self, codes=None):
        """Both sides in one graph. With `codes`, its registers only take the values of that table: see `reached`."""
        aig, mine, other, shared = Aig(), {}, {}, {}
        if codes:
            names, table = codes
            index = [aig.variable() for _ in range(max(1, (len(table) - 1).bit_length()))]
            for column, (which, name) in enumerate(names):
                literal = table[-1][column]      # an index past the end is the last code
                for row in range(len(table) - 1):
                    here = 1
                    for i, bit in enumerate(index):
                        here = aig.both(here, bit ^ 1 ^ (row >> i & 1))
                    literal = aig.choose(here, table[row][column], literal)
                (mine, other)[which]["register", name] = literal
        for name, (pair, opposite) in self.pairs.items():
            if ("register", name) not in mine and ("register", pair) not in other:
                mine["register", name] = aig.variable()
                other["register", pair] = mine["register", name] ^ opposite
        return (aig, Side(self.rtl, self.cells, aig, cutter(aig, mine, shared)),
                Side(self.gates, self.cells, aig, cutter(aig, other, shared)))

    def outputs(self, left, right, without=()):
        """[(what it is, RTL, netlist)] of everything that has to be equal."""
        found = []
        if {p: (x["direction"], len(x["bits"])) for p, x in left.module.ports.items()} != \
                {p: (x["direction"], len(x["bits"])) for p, x in right.module.ports.items()}:
            raise Unusable("the pins of the chip are not the same")
        for port, x in left.module.ports.items():
            if x["direction"] == "output":
                for i, (a, b) in enumerate(zip(x["bits"], right.module.ports[port]["bits"])):
                    found.append((("pin", f"{port}[{i}]"), left.literal(a), right.literal(b)))
        memories = [{n: c for n, c in side.module.cells.items() if c["type"].startswith(MACRO)} for side in (left, right)]
        if {n: c["type"] for n, c in memories[0].items()} != {n: c["type"] for n, c in memories[1].items()}:
            raise Unusable("the memories are not the same")
        for name, cell in memories[0].items():
            for pin, direction in cell["port_directions"].items():
                if direction != "output":
                    bits = [side.module.cells[name]["connections"].get(pin, []) for side in (left, right)]
                    if len(bits[0]) != len(bits[1]):
                        raise Unusable(f"{name}.{pin} is not connected")
                    for i, (a, b) in enumerate(zip(*bits)):
                        found.append((("memory", f"{name.replace('u_core.', '')}.{pin}[{i}]"), left.literal(a), right.literal(b)))
        for name, (pair, opposite) in self.pairs.items():
            if name in without:
                continue
            a, b, label = left.register(name), right.register(pair), self.label(name)
            if a[0] != b[0]:
                raise Unusable(f"{label} is a {a[0]} in the RTL and a {b[0]} in the netlist")
            what = ("clock", "next value") if a[0] == "DFF" else ("gate", "data")
            found += [((what[0], label), a[1], b[1]), ((what[1], label), a[2], b[2] ^ opposite)]
            if a[3] or b[3]:                     # that of a latch is already in its gate and its data
                found += [(("reset", label), a[3], b[3]), (("reset value", label), a[4], b[4] ^ opposite)]
        return found

    def compare(self, codes=None, quick=False):
        """(graph, both sides, outputs, {number of an output: True if an example shows that it differs, False if nobody knows}).
        With `quick` one difference is enough."""
        aig, left, right = self.build(codes)
        outputs = self.outputs(left, right, {name for which, name in codes[0] if which == 0} if codes else ())
        bad = {}

        def look(values):
            word = aig.simulate(values)
            new = {i: True for i, (_, a, b) in enumerate(outputs) if a != b and not bad.get(i) and word(a) != word(b)}
            bad.update(new)
            return new
        for seed in range(8):
            look(aig.values(seed))
            if quick and bad:
                return aig, left, right, outputs, bad
        apart, proved = {i: aig.differ(a, b) for i, (_, a, b) in enumerate(outputs) if a != b}, []
        while True:
            open_ones = [i for i in apart if i not in bad and i not in proved]
            answers = dict(zip(open_ones, never(aig, [apart[i] for i in open_ones])))
            proved += [i for i, answer in answers.items() if answer == "0"]
            examples, before = [answer for answer in answers.values() if isinstance(answer, dict)], len(bad)
            for example in examples:             # what is near an example shows more differences
                near = aig.values(len(bad))
                look(near | {n: ALL * v for n, v in example.items()})
                few = [random.Random(n).getrandbits(WIDTH) for n in range(len(example) * 5)]
                look(near | {n: ALL * v ^ few[5 * i] & few[5 * i + 1] & few[5 * i + 2] & few[5 * i + 3] & few[5 * i + 4]
                             for i, (n, v) in enumerate(example.items())})
            if quick and bad:
                return aig, left, right, outputs, bad
            if len(bad) == before:
                break
        bad.update({i: False for i in open_ones if i not in bad and i not in proved})
        if not also_never(aig, [apart[i] for i in proved]):
            raise SystemExit("the two programs of ABC do not agree")
        return aig, left, right, outputs, bad

    def reached(self, outputs, bad, left):
        """Only for a netlist that is not equal. Registers that synthesis gave another code to, or took away, and what both sides
        hold in them at the same time, from reset on and with any value in the rest of the chip: ([(side, register)], [code])
        or None."""
        ours, theirs = self.alone()
        seen = left.aig.cone([outputs[i][1] for i in bad])
        word = lambda name: re.sub(r"\[\d+\]$", "", self.label(name))
        words = {word(n) for n in ours if left.cut(("register", n)) >> 1 in seen}
        if theirs:                               # the rest of the same state machine has a name, but not its old meaning
            ours = [n for n in self.ours if word(n) in words]
            theirs += [self.pairs[n][0] for n in ours if n in self.pairs]
        else:
            ours = [n for n in ours if word(n) in words]
        names = [(0, n) for n in ours] + [(1, n) for n in theirs]
        if not ours or len(names) > 64:
            return None
        aig, mine, other = self.build()
        sides = mine, other
        nexts = [sides[which].register(name) for which, name in names]
        nodes = []
        for which, name in names:                # a variable of its own for each one, also for those that had a pair
            literal = sides[which].cut(("register", name))
            nodes.append((literal >> 1, literal & 1))
        if len({node for node, _ in nodes}) != len(nodes):
            kept, self.pairs = self.pairs, {a: b for a, b in self.pairs.items() if (0, a) not in names}
            answer = self.reached(outputs, bad, left)
            self.pairs = kept
            return answer
        table = [tuple(value for *_, value in nexts)]
        for code in table:                       # grows while it is read
            values = aig.values(len(table)) | {node: ALL * (bit ^ odd) for (node, odd), bit in zip(nodes, code)}
            table += sorted(set(after(aig.simulate(values), nexts)) - set(table))
            if len(table) > CODES:
                return None
        return names, table

    def closed(self, codes):
        """Proves that the registers of the table stay in it, and share clock and reset: with it, `compare` holds from reset on.
        A code that the random values of `reached` did not find comes as a counterexample, and goes into the table."""
        names, table = codes
        while len(table) <= CODES:
            aig, left, right = self.build(codes)
            pins = [(left, right)[which].register(name) for which, name in names]
            outside = 1
            for code in table:
                here = 1
                for (_, _, data, _, _), bit in zip(pins, code):
                    here = aig.both(here, data ^ bit ^ 1)
                outside = aig.both(outside, here ^ 1)
            claims = [outside] + [aig.differ(p[i], pins[0][i]) for p in pins for i in (1, 3)]
            first, *others = never(aig, claims)
            if not isinstance(first, dict):
                proved = first == "0" and all(a == "0" for a in others) and also_never(aig, claims)
                return proved and {p[0] for p in pins} == {"DFF"}
            word = aig.simulate(aig.values(len(table)) | {n: ALL * v for n, v in first.items()})
            table += sorted(set(after(word, pins)) - set(table))
        return False


def after(word, pins):
    """What these registers hold in the next clock, for each of the values of a simulation."""
    return zip(*(map(int, format(word(data), f"0{WIDTH}b")) for _, _, data, _, _ in pins))


# ---- what is printed ----

def brief(names):
    """a[0], a[1], a[2], b -> a[0..2], b"""
    words = defaultdict(list)
    for name in names:
        word, _, bit = re.fullmatch(r"(.*?)(\[(\d+)\])?", name).groups()
        words[word] += [int(bit)] if bit else []
    return ", ".join(word + (f"[{','.join(ranges(sorted(bits)))}]" if bits else "") for word, bits in words.items())


def ranges(numbers):
    found = []
    for n in numbers:
        if found and found[-1][1] == n - 1:
            found[-1][1] = n
        else:
            found.append([n, n])
    return [str(a) if a == b else f"{a}..{b}" for a, b in found]


def differences(outputs, bad):
    for shown, text in ((True, "different"), (False, "not proved, and no example")):
        kinds = defaultdict(list)
        for i, example in sorted(bad.items()):
            if example == shown:
                kinds[outputs[i][0][0]].append(outputs[i][0][1])
        for kind, names in kinds.items():
            words = brief(names).split(", ")
            more = f" and {len(words) - 12} words more" * (len(words) > 12)
            print(f"  {text}: {kind} of {len(names)}: {', '.join(words[:12])}{more}")


def report(sides):
    rtl, gates, cells = sides
    cells = {name: Module(m) for name, m in cells.items()}
    try:
        c = Comparison(Module(rtl), Module(gates), cells)
        aig, left, right, outputs, bad = c.compare()
    except Unusable as error:
        print(f"NOT EQUAL: {error}")
        return 1
    for what, side, names in (("RTL", left, c.ours), ("netlist", right, c.theirs)):
        kinds = Counter(side.register(n)[0] for n in names)
        memories = sum(x["type"].startswith(MACRO) for x in side.module.cells.values())
        print(f"{what}: {kinds['DFF']} flip-flops, {kinds['DLATCH']} latches, {memories} memories")
    ours, theirs = c.alone()
    print(f"pairs: {len(c.pairs)}, {c.by_name} by name and {len(c.pairs) - c.by_name} by function; "
          f"{sum(o for _, o in c.pairs.values())} hold the opposite value")
    reason = "free in the proof, and nothing depends on them" if not bad else "free in the proof"
    print(f"RTL registers without a pair, {reason}: {len(ours)}" + f": {brief(map(c.label, ours))}" * bool(ours))
    print(f"netlist registers without a pair: {len(theirs)}" + f": {', '.join(theirs)}" * bool(theirs))
    for side, free in (("RTL", left.free), ("netlist", right.free)):
        for why, n in free.items():
            print(f"{side}: {n} bits with {'the value x' if why == 'x' else why}, {reason}")
    same = sum(a == b for _, a, b in outputs)
    kinds = Counter(kind for (kind, _), _, _ in outputs)
    print(f"compared: {len(outputs)}: " + ", ".join(f"{n} {kind}" for kind, n in kinds.items()))
    print(f"  {same} are the same gates on both sides, {len(outputs) - same - len(bad)} proved by SAT, {len(bad)} not equal")
    if not bad:
        print("EQUAL for any value of the registers, the memories and the inputs. Nothing is assumed.")
        return 0
    differences(outputs, bad)
    codes = c.reached(outputs, bad, left)
    if codes and c.closed(codes):
        *_, again, rest = c.compare(codes)
        names, table = codes
        mine, other = ([n for which, n in names if which == side] for side in (0, 1))
        print(f"The registers that do not have the same code: {brief(map(c.label, mine))} in the RTL, {len(other)} flip-flops "
              f"in the netlist.\nFrom reset on they only hold these {len(table)} codes (RTL / netlist), proved by induction:")
        digits = lambda bits: "".join(map(str, reversed(bits)))
        print("  " + " ".join(f"{digits(code[:len(mine)])}/{digits(code[len(mine):])}" for code in sorted(table)))
        if not rest:
            others = 2 ** len(other) - len({code[len(mine):] for code in table})
            print("NOT EQUAL for any value: equal only if those registers hold one of those codes, as they do from reset on. "
                  + f"Of the other {others} codes of the netlist nothing is proved." * bool(others))
            return 1
        print(f"Also with those codes, {len(rest)} are not equal:")
        differences(again, rest)
    print("NOT EQUAL")
    return 1


def main():
    parser = ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--netlist", type=Path, required=True, help="Verilog without power pins, also .xz")
    parser.add_argument("--src", type=Path, default=ROOT / "src", help="the RTL of that netlist, with files.f and config.json")
    parser.add_argument("--rev", help="take src/ from this commit")
    parser.add_argument("--clusters", type=int, help="default: as config.json says")
    parser.add_argument("--broken", type=int, metavar="N", help="N planted errors in place of the proof")
    parser.add_argument("--seed", type=int, default=0, help="first of the planted errors")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    start = time.time()
    with tempfile.TemporaryDirectory() as work:
        src = args.src.resolve()
        if args.rev:
            files = subprocess.run(["git", "archive", args.rev, "src"], cwd=ROOT, check=True, capture_output=True).stdout
            subprocess.run(["tar", "x", "-C", work], input=files, check=True)
            src = Path(work) / "src"
        sides = read(args.netlist.resolve(), src, args.clusters)
    if args.broken:
        from plant import planted                # it needs this file
        code = planted(sides, args.seed, args.broken, args.jobs)
    else:
        code = report(sides)
    print(f"{time.time() - start:.0f} s")
    return code


if __name__ == "__main__":
    sys.exit(main())
