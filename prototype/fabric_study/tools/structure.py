"""One point of the design space: sizes, tables of the crossbar and of the outputs, layout of the configuration, Verilog header."""
import dataclasses
import functools
import math
import random

# crossbar of ../rtl/xbar.vh: four inputs, 16 signals each, the same in every LUT
PROTOTYPE_XT = bytes.fromhex(
    "00020406080a0c0e10121416181a1c1e00030506090b0c0f11121517181b1d1e"
    "01020507080b0d0e11131417191a1d1f01030407090a0d0f10131516191b1c1f")
GROUPS = ((0, 1, 17, 18), (4, 5, 6, 7), (8, 9, 13, 14), (2, 3, 15, 16), (10, 11, 12))      # signals often used together, see pins.py
# offsets of the elements that an output can choose, with the rule: any two outputs share an element, and each one has 3 or 4 of each level
TAPS = {12: (0, 1, 2, 3, 6, 7, 9), 14: (0, 1, 2, 4, 8, 9, 11), 15: (0, 1, 2, 4, 8, 9, 11), 16: (0, 1, 3, 5, 9, 10, 12),
        18: (0, 1, 3, 9, 10, 12, 14), 20: (0, 1, 2, 5, 10, 11, 12), 24: (0, 1, 2, 6, 12, 13, 16)}
OUTS = 13                                           # outputs to the line unit without counting extra lines


@dataclasses.dataclass(frozen=True)
class Structure:
    n: int = 16                                     # LUTs, each one with its flip-flop
    first: int = 8                                  # how many are of the first level: only they can feed another LUT without a flip-flop
    k: int = 4                                      # inputs per LUT
    w: int = 16                                     # signals that each LUT input can choose from, 0 = all
    outs: int = 3                                   # elements that each output can choose from
    dual: bool = False                              # the second level sees the LUT and the flip-flop of a first-level element, not one of them
    out2: bool = False                              # an output may come from a second-level LUT without its flip-flop
    inv: str = "none"                               # outputs with a programmable inversion: none, lines, all
    ce: int = 0                                     # shared clock enables that a flip-flop can choose
    cnt: int = 0                                    # hard counters of 4 bits
    bypass: bool = False                            # the received bit may be pin_q, the delayed pin, without using a LUT
    pinq: bool = True                               # the block has pins 0 and 1 one clock later among its inputs
    lines: int = 4                                  # outputs that go to pins
    cw: int = 16                                    # signals that a control input (enable, clear) can choose from
    flat: bool = False                              # a crossbar that treats all the signals the same
    fixed: bool = False                             # the crossbar and the output table of the prototype
    rule: bool = False                              # tables that follow the rules of PROPOSAL.md instead of balanced random ones
    seed: int = 1

    @property
    def nx(self):
        """Inputs: the 17 of the line unit, and pin_q."""
        return 19 if self.pinq else 17

    @property
    def outputs(self):
        return list(range(OUTS)) + list(range(OUTS, OUTS + self.lines - 4))

    def inverted(self, j):
        return self.inv == "all" or (self.inv == "lines" and (j < 4 or j >= OUTS))

    def direct(self, j):
        """Inputs of the block that output j can take without a LUT."""
        return [17, 18] if self.bypass and self.pinq and j == 4 else []

    @property
    def mapping_key(self):
        return (self.k, self.first, self.n - self.first, self.dual, self.out2, self.inv, self.ce, self.cnt, self.bypass, self.pinq)

    # ------------------------------------------------ sources: x, flip-flops, first-level LUTs (only if dual), counters
    @property
    def sources(self):
        return self.nx + self.n + (self.first if self.dual else 0) + 5 * self.cnt

    def source(self, kind, i):
        """Number of a source. kind: x, q (flip-flop of slot i), l (LUT of slot i), c (counter output)."""
        base = self.nx + self.n
        return {"x": i, "q": self.nx + i, "l": (base if self.dual else self.nx) + i,
                "c": base + (self.first if self.dual else 0) + i}[kind]

    def _seen(self, slot):
        """Sources that exist for a slot. A first-level LUT must never see another LUT, so that no loop can exist."""
        base = self.nx + self.n
        lut = set(range(base, base + self.first)) if self.dual else set()
        return [s for s in range(self.sources) if slot >= self.first or s not in lut]

    @functools.cached_property
    def width(self):
        return self.sources if self.w == 0 or self.w >= self.sources else self.w

    @functools.cached_property
    def crossbar(self):
        """table[slot][input] = list of sources.
        A signal of the line unit has a fixed place, so it reaches two inputs of every LUT, and the four signals of a group take the
        pairs (0,1) (1,2) (2,3) (3,0): any set of signals of one group can always be routed. The order in the group changes from slot to slot.
        The outputs of elements can be moved by the placer, so one input is enough for them. The input changes from slot to slot too,
        and if there is no room each slot misses different ones."""
        if self.fixed:                              # it had 16 inputs: no rx_last, a zero in the place of rx_hunt, and then the tag
            move = lambda s: s if s < 12 else s + 1 if s < 16 else s - 16 + self.nx
            return [[[move(s) for s in PROTOTYPE_XT[16 * i:16 * i + 16]] for i in range(4)]] * self.n
        if self.rule:
            return [[self._rule(slot, i) for i in range(self.k)] for slot in range(self.n)]
        rng = random.Random(self.seed)
        table, missed = [], {s: 0 for s in range(self.sources)}
        for slot in range(self.n):
            seen = self._seen(slot)
            blind = [s for s in range(self.sources) if s not in seen]   # they read as 0 in this level, and synthesis removes them
            if self.width >= len(seen):
                table.append([sorted(seen + blind[:self.width - len(seen)]) for _ in range(self.k)])
                continue
            rows = [set() for _ in range(self.k)]

            def add(s, wanted):
                free = [i for i in range(self.k) if len(rows[i]) < self.width and s not in rows[i]]
                for i in sorted(free, key=lambda i: (i not in wanted, len(rows[i]), rng.random()))[:max(1, len(wanted))]:
                    rows[i].add(s)
            if not self.flat and self.width * self.k >= 2 * self.nx + self.n:
                for group in ([s for s in g if s < self.nx] for g in GROUPS):
                    turn = rng.randrange(self.k)
                    for p, s in enumerate(rng.sample(group, len(group))):
                        add(s, {(p + turn) % self.k, (p + turn + 1) % self.k})
            else:                                   # too narrow for that: one input for everything
                for s in rng.sample(range(self.nx), self.nx):
                    add(s, set())
            room = sum(self.width - len(r) for r in rows)
            movable = sorted((s for s in seen if s >= self.nx), key=lambda s: (s < self.nx + self.n, -missed[s], rng.random()))
            for s in movable[:room]:
                add(s, set())
            for s in movable[room:]:
                missed[s] += 1
            for i in range(self.k):                 # what is left gives a second input to some of them
                spare = [s for s in seen if s not in rows[i]]
                rows[i] |= set(rng.sample(spare, self.width - len(rows[i])))
            table.append([sorted(r) for r in rows])
        return table

    @property
    def turning(self):
        """The signals that reach one input of each element: counter outputs, three seldom used ones, and elements."""
        return [self.nx + self.n + c for c in range(5 * self.cnt)] + list(GROUPS[4]) + [self.nx + e for e in range(self.n)]

    def _rule(self, slot, i):
        """The other 16 signals of the line unit have two inputs in every element, and the groups move against each other every four elements.
        A turning signal has input (t + slot) mod 4, and what is left of the selector gives some of them a second input."""
        fixed = [s for g, group in enumerate(GROUPS[:4]) for p, s in enumerate(group)
                 if s < self.nx and (i - p - g * (slot // self.k)) % self.k < 2]
        turn = [s for t, s in enumerate(self.turning) if (t + slot) % self.k == i]
        again = [s for t, s in enumerate(self.turning) if (t + slot) % self.k == (i + 2) % self.k]
        spare = self.width - len(fixed) - len(turn)
        assert spare >= 0, "the rule needs a wider crossbar"
        return fixed + turn + [again[(slot // self.k * spare + m) % len(again)] for m in range(spare)]

    @functools.cached_property
    def taps(self):
        """taps[j] = slots that output j can choose from. At least one of each level, and every slot serves as many outputs as the others."""
        if self.fixed:
            return [[4 + j % 4, 8 + j % 4, 12 + j % 4] for j in self.outputs]    # the prototype
        if self.rule:
            return [sorted((j + a) % self.n for a in TAPS[self.n]) for j in self.outputs]
        rng = random.Random(self.seed + 100)
        load, out = [0] * self.n, []
        for j in self.outputs:
            chosen = []
            for c in range(min(self.outs, self.n)):
                level = range(self.first) if c % 2 == 0 or self.first == self.n else range(self.first, self.n)
                free = [s for s in level if s not in chosen] or [s for s in range(self.n) if s not in chosen]
                s = min(free, key=lambda s: (load[s], rng.random()))
                load[s] += 1
                chosen.append(s)
            out.append(sorted(chosen))
        return out

    @functools.cached_property
    def control_sources(self):
        """Sources of the control inputs: enables of the counters and shared clock enables. Position 0 is the constant 0."""
        if self.rule:                               # 15 sources: signals of the line unit, every first-level element, and some of the second level
            out = []
            for c in range(2 * self.cnt + self.ce):
                keep = [0, 4, 7, 17] if c < 2 * self.cnt and c % 2 else [5, 7, 8, 9]
                elements = [*range(self.first), *range(self.first, self.n)]
                out.append(keep + [self.nx + e for e in elements][:15 - len(keep)])
            return out
        rng, out = random.Random(self.seed + 200), []
        everything = [s for s in range(self.sources)]
        for c in range(2 * self.cnt + self.ce):
            size = min(self.cw or 999, len(everything) + 1) - 1
            lut = [self.source("l", i) for i in range(self.first)]
            keep = [0, 4, 7, 17] if c < 2 * self.cnt and c % 2 else [5, 8, 9]     # clear: pin 0, tx_bit, tx_act, pin_q[0]. enable: tx_end, rx_mid, rx_end
            keep = [s for s in keep if s < self.nx]
            keep += rng.sample(lut, min(len(lut), (size - len(keep) + 1) // 2))
            flops = [self.source("q", i) for i in range(self.n) if self.dual or i >= self.first]
            keep += rng.sample(flops, min(len(flops), max(0, size - len(keep))))
            keep += rng.sample([s for s in everything if s not in keep], max(0, size - len(keep)))
            out.append(sorted(keep[:size]))
        return out

    # ------------------------------------------------ configuration
    @property
    def sel(self):
        return math.ceil(math.log2(self.width))

    def out_sel(self, j):
        return math.ceil(math.log2(min(self.outs, self.n) + 1 + len(self.direct(j))))

    @property
    def ctl_sel(self):
        return math.ceil(math.log2(len(self.control_sources[0]) + 1)) if self.control_sources else 0

    @property
    def ce_sel(self):
        return math.ceil(math.log2(self.ce + 1))

    @property
    def table_bits(self):
        return (1 << self.k) + self.k * self.sel    # truth table, then the selectors of the inputs

    @functools.cached_property
    def layout(self):
        """Position of every field. No field crosses a word, and the bits in between do not exist.
        The words of the elements come first, then one bit per element: LUT or flip-flop, then the clock enables, outputs, counters, controls."""
        def up(p):
            return -(-p // 16) * 16

        def pack(at, widths):
            out = []
            for w in widths:
                at = at if at % 16 + w <= 16 else up(at)
                out.append(at)
                at += w
            return out, at
        stride = up(self.table_bits)
        p = {"element": [i * stride for i in range(self.n)], "comb": self.n * stride}
        p["ce"] = up(p["comb"] + self.n)
        at = up(p["ce"] + self.n * self.ce_sel)
        field = max(self.out_sel(j) + self.inverted(j) for j in self.outputs)
        p["out"], at = pack(at, [4 if field <= 4 else 8] * len(self.outputs))
        p["cnt"], at = pack(at, [6] * self.cnt)
        p["ctl"], at = pack(up(at), [self.ctl_sel + 1] * len(self.control_sources))
        p["words"] = up(at) // 16
        return p

    @functools.cached_property
    def used(self):
        """Mask of the configuration bits that exist."""
        p = self.layout
        fields = [(a, self.table_bits) for a in p["element"]] + [(p["comb"], self.n), (p["ce"], self.n * self.ce_sel)]
        fields += [(a, self.out_sel(j) + self.inverted(j)) for a, j in zip(p["out"], self.outputs)]
        fields += [(a, 6) for a in p["cnt"]] + [(a, self.ctl_sel + 1) for a in p["ctl"]]
        return sum((1 << w) - 1 << a for a, w in fields)

    @property
    def bits(self):
        return bin(self.used).count("1")

    @property
    def words(self):
        return self.layout["words"]

    def header(self):
        """Constants for rtl/block.v. Tables of sources are packed with 8 bits per number, and positions with 16."""
        def pack(numbers, width=8):
            numbers = numbers or [0]
            return f"{width * len(numbers)}'h" + "".join(f"{v:0{width // 4}x}" for v in reversed(numbers))
        rows = [self.crossbar[s][i][p] for s in range(self.n) for i in range(self.k) for p in range(self.width)]
        taps = [t for j in self.outputs for t in self.taps[j]]
        ctl = [s for c in self.control_sources for s in c]
        inv = sum(1 << j for j in self.outputs if self.inverted(j))
        at = self.layout
        p = {"N": self.n, "FIRST": self.first, "K": self.k, "W": self.width, "SEL": self.sel, "NX": self.nx, "NS": self.sources,
             "NO": len(self.outputs), "OC": min(self.outs, self.n), "OSEL": self.out_sel(0), "OSEL4": self.out_sel(4),
             "BYPASS": int(self.bypass and self.pinq), "DUAL": int(self.dual), "OUT2": int(self.out2), "CE": self.ce, "CESEL": self.ce_sel,
             "CNT": self.cnt, "CTL": len(self.control_sources), "CC": len(self.control_sources[0]) if self.control_sources else 1,
             "CSEL": self.ctl_sel, "STRIDE": at["element"][1], "COMB": at["comb"], "CEAT": at["ce"], "WORDS": self.words}
        text = "".join(f"localparam {k} = {v};\n" for k, v in p.items())
        for name, positions in (("OAT", at["out"]), ("KAT", at["cnt"]), ("LAT", at["ctl"])):
            text += f"localparam [{16 * max(1, len(positions)) - 1}:0] {name} = {pack(positions, 16)};\n"
        text += f"localparam [{len(self.outputs) - 1}:0] INV = {len(self.outputs)}'h{inv:x};\n"
        text += f"localparam [{16 * self.words - 1}:0] USED = {16 * self.words}'h{self.used:x};\n"
        for name, table in (("XT", rows), ("OT", taps), ("CT", ctl)):
            text += f"localparam [{8 * max(1, len(table)) - 1}:0] {name} = {pack(table)};\n"
        return text


def parse(text):
    """Structure from text such as n=20,first=12,dual=1."""
    fields = {f.name: f.type for f in dataclasses.fields(Structure)}
    values = {}
    for item in filter(None, text.split(",")):
        name, value = item.split("=")
        values[name] = value if fields[name] in (str, "str") else bool(int(value)) if fields[name] in (bool, "bool") else int(value)
    return Structure(**values)
