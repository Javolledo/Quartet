"""The eFPGA of section 10 of docs/spec.md, and the configurations that the self-test loads into it.

Everything here comes from the text of the specification. The model runs one good machine and one machine for each
configuration bit stuck at 0 and at 1, all at once: bit m of every signal is the signal of machine m. So the choice of
configurations and of inputs can ask which stuck bits each of them would show.
"""
import random
from itertools import permutations, product

N_CFG = 39
N_STEP_LIMIT = 40                   # clocks to wait for the flip-flops and the counter to rest

GROUPS = ((0, 1, 17, 18), (4, 5, 6, 7), (8, 9, 13, 14), (2, 3, 15, 16))
T = [35, 36, 37, 38, 39, 10, 11, 12] + [19 + e for e in range(16)]
OFFSETS = (0, 1, 3, 5, 9, 10, 12)


def source(e, i, v):
    """Number of the source that input i of element e takes with selector v."""
    d = e // 4
    if v < 8:
        h = v // 2
        positions = sorted(((i - h * d) % 4, (i - h * d - 1) % 4))
        return GROUPS[h][positions[v % 2]]
    if v < 14:
        return [T[t] for t in range(24) if (t + e) % 4 == i][v - 8]
    a = [T[t] for t in range(24) if (t + e) % 4 == (i + 2) % 4]
    return a[(2 * d + v - 14) % 6]


SOURCES = [[[source(e, i, v) for v in range(16)] for i in range(4)] for e in range(16)]


def output_elements(j):
    """Elements that selectors 1 to 7 of output j take."""
    return sorted((j + a) % 16 for a in OFFSETS)


def output_field(j):
    """(word, lowest bit, width) of the selector of output j. Lines: 3 bits and then the inversion."""
    if j == 12:
        return 37, 0, 3
    return 34 + j // 4, 4 * (j % 4), 4 if j == 4 else 3


def config_bits():
    """(word, bit) of every configuration bit that exists."""
    bits = [(w, b) for w in range(34) for b in range(16)]
    for j in range(13):
        word, low, width = output_field(j)
        bits += [(word, low + b) for b in range(width + (j < 4))]      # a line has its inversion on top
    bits += [(37, b) for b in range(4, 10)]
    bits += [(38, b) for b in range(15)]
    return sorted(set(bits))


BITS = config_bits()
assert len(BITS) == 609
STUCK = [(w, b, value) for w, b in BITS for value in (0, 1)]


class Machines:
    """The good configuration (machine 0) and one machine per stuck bit."""

    def __init__(self, words):
        self.all = (1 << 1 + len(STUCK)) - 1
        c = [[self.all if words[w] >> b & 1 else 0 for b in range(16)] for w in range(N_CFG)]
        for m, (w, b, value) in enumerate(STUCK, 1):
            c[w][b] = c[w][b] | 1 << m if value else c[w][b] & ~(1 << m)
        self.c = c
        self.table = [c[2 * e] for e in range(16)]
        self.select = [[self._decode(c[2 * e + 1][4 * i:4 * i + 4]) for i in range(4)] for e in range(16)]
        self.controls = [self._decode(c[38][5 * k:5 * k + 4]) for k in range(3)]
        self.outputs = []
        for j in range(13):
            word, low, width = output_field(j)
            self.outputs.append(self._decode(c[word][low:low + width]))
        self.reset(0)

    def _decode(self, bits):
        """[(value, machines that have that value)] of a selector."""
        out = []
        for v in range(1 << len(bits)):
            mask = self.all
            for b, bit in enumerate(bits):
                mask &= bit if v >> b & 1 else ~bit
            if mask:
                out.append((v, mask))
        return out

    def reset(self, pins):
        """FABEN goes up: flip-flops and counter at 0. pin_q ran all the time."""
        self.ff = [0] * 16
        self.q = [0] * 4
        self.pinq = [self.all if pins >> k & 1 else 0 for k in range(2)]

    def _logic(self, fixed):
        c, q = self.c, self.q
        tc = self.all
        for b in range(4):
            tc &= ~(q[b] ^ c[37][4 + b])
        signal = fixed + [0] * 39                       # sources 0 to 39, then the LUT of each element
        signal[17], signal[18] = self.pinq
        signal[35:40] = q + [tc]
        signal[19:35] = self.ff
        y = [0] * 16
        for level in (range(8), range(8, 16)):
            if level.start:
                for k in range(8):
                    signal[19 + k] = y[k]
            for e in level:
                values = []
                for i in range(4):
                    value = 0
                    table = SOURCES[e][i]
                    for v, mask in self.select[e][i]:
                        value |= signal[table[v]] & mask
                    values.append(value)
                row = self.table[e]
                for value in values:
                    row = [row[k] ^ ((row[k] ^ row[k + 1]) & value) for k in range(0, len(row), 2)]
                lut = row[0]
                comb = c[32][e]
                y[e] = lut & comb | self.ff[e] & ~comb
                signal[40 + e] = lut
        return signal, y, tc

    def step(self, fixed, pins):
        """Runs with these inputs until nothing moves. fixed: sources 0 to 16. Returns (outputs, machines at rest)."""
        c, everything = self.c, self.all
        fixed = list(fixed)
        for _ in range(N_STEP_LIMIT):
            signal, y, tc = self._logic(fixed)
            lut = signal[40:56]
            elements = [y[e] if e < 8 else self.ff[e] for e in range(11)]
            control = []
            for k in range(3):
                first = [0, fixed[5], fixed[7], fixed[8], fixed[9]]
                if k == 1:                              # clear
                    first = [0, fixed[0], fixed[4], fixed[7], self.pinq[0]]
                values = first + elements
                value = 0
                for v, mask in self.controls[k]:
                    value |= values[v] & mask
                control.append(value ^ c[38][5 * k + 4])
            count, clear, ce = control
            clear &= count | ~c[37][9]
            carry = count & ~tc
            wrap = count & tc & ~c[37][8]
            q = []
            for b in range(4):
                q.append((self.q[b] ^ carry) & ~(clear | wrap) & everything)
                carry &= self.q[b]
            ff = []
            for e in range(16):
                load = ~c[33][e] | ce
                ff.append((lut[e] & load | self.ff[e] & ~load) & everything)
            pinq = [fixed[0], fixed[1]]
            moved = 0
            for a, b in zip(ff + q + pinq, self.ff + self.q + self.pinq):
                moved |= a ^ b
            self.ff, self.q, self.pinq = ff, q, pinq
            if not moved:
                break
        signal, y, tc = self._logic(fixed)
        pinq = self.pinq
        out = []
        for j in range(13):
            elements = output_elements(j)
            values = [0] + [y[k] for k in elements]
            if j == 4:
                values += [pinq[0], pinq[1]] + [0] * 6
            value = 0
            for v, mask in self.outputs[j]:
                value |= values[v] & mask
            if j < 4:
                word, low, _ = output_field(j)
                value ^= c[word][low + 3]
            out.append(value & everything)
        return out, ~moved & everything


def fixed_sources(pins, tag, static):
    """Sources 0 to 16 when the line unit is neither sending nor receiving, with DIV = 1 and MID = 1."""
    bits = [pins >> k & 1 for k in range(4)]
    bits += [static["txbit"], 0, 1, 0, 0, 1]            # tx_bit tx_end tx_half tx_act rx_mid rx_end
    bits += [static["crc_msb"], static["hunt"], static["last"]]
    bits += [tag >> k & 1 for k in range(4)]
    return bits


class Test:
    """A configuration, the static state of its line unit, and episodes of (pins, tag) that each start with FABEN."""

    def __init__(self, words, static, episodes, observe=(0, 1, 2, 3)):
        self.words, self.static, self.episodes, self.observe = words, static, episodes, observe

    def run(self):
        """Per episode: (expected observed bits of each step, mask of the stuck bits that it shows), or None if the
        good machine does not come to rest."""
        machines = Machines(self.words)
        results = []
        for episode in self.episodes:
            machines.reset(episode[0][0])
            expected, shown = [], 0
            for pins, tag in episode:
                fixed = [machines.all if b else 0 for b in fixed_sources(pins, tag, self.static)]
                out, rest = machines.step(fixed, pins)
                if not rest & 1:
                    expected = None
                    break
                value = 0
                for n, j in enumerate(self.observe):
                    good = out[j] & 1
                    value |= good << n
                    shown |= (out[j] ^ (machines.all if good else 0)) & rest
                expected.append(value)
            results.append(None if expected is None else (expected, shown >> 1))
        return results


# -- construction of configurations ---------------------------------------
def pack(tables, selects, comb, ce, outputs, invert=(0, 0, 0, 0), limit=15, sat=0, clrcnt=0, controls=(0, 0, 0)):
    words = [0] * N_CFG
    for e in range(16):
        words[2 * e] = tables[e]
        words[2 * e + 1] = sum(v << (4 * i) for i, v in enumerate(selects[e]))
    words[32], words[33] = comb, ce
    for j, value in enumerate(outputs):
        word, low, _ = output_field(j)
        words[word] |= value << low
    for j, bit in enumerate(invert):
        words[34] |= bit << (4 * j + 3)
    words[37] |= limit << 4 | sat << 8 | clrcnt << 9
    words[38] = sum(v << (5 * k) for k, v in enumerate(controls))
    return words


def from_pins(wanted):
    """Configuration in which output j is pin k, or with k = "q0" the flip-flop pin_q[0]. wanted: {j: k}."""
    tables, selects = [0] * 16, [[0] * 4 for _ in range(16)]
    comb, outputs, used = 0, [0] * 13, set()
    for j, k in wanted.items():
        if k in ("q0", "q1"):
            outputs[j] = 8 if k == "q0" else 9          # only rx_bit has these
            continue
        for number, e in enumerate(output_elements(j), 1):
            found = [(i, v) for i in range(4) for v in range(16) if SOURCES[e][i][v] == k]
            if e not in used and found:
                i, v = found[0]
                selects[e][i] = v
                tables[e] = sum(1 << a for a in range(16) if a >> i & 1)
                comb |= 1 << e
                outputs[j] = number
                used.add(e)
                break
        else:
            raise ValueError("output %d cannot reach pin %d" % (j, k))
    return pack(tables, selects, comb, 0, outputs)


def random_config(rng):
    tables = [rng.getrandbits(16) for _ in range(16)]
    selects = [[rng.randrange(16) for _ in range(4)] for _ in range(16)]
    comb = rng.getrandbits(16) | rng.getrandbits(16)
    ce = rng.getrandbits(16) & rng.getrandbits(16)
    outputs = [rng.randrange(1, 8) for _ in range(4)] + [0] * 9
    invert = [rng.getrandbits(1) for _ in range(4)]
    controls = []
    for k in range(3):
        controls.append(rng.choice((0, 16, 1, 17, 4, 5 + rng.randrange(11), 21 + rng.randrange(11))))
    return pack(tables, selects, comb, ce, outputs, invert, rng.randrange(16), rng.getrandbits(1),
                rng.getrandbits(1), controls)


def random_test(rng):
    static = {"txbit": rng.getrandbits(1), "crc_msb": rng.getrandbits(1)}
    static["hunt"], static["last"] = rng.choice(((1, 0), (0, 1), (0, 0)))
    episodes = [[(rng.getrandbits(4), rng.getrandbits(4))] for _ in range(20)]
    for _ in range(3):                                  # sequences: one thing changes in each step
        pins, tag = rng.getrandbits(4), rng.getrandbits(4)
        steps = [(pins, tag)]
        for _ in range(9):
            if rng.randrange(4):
                pins ^= 1 << rng.randrange(4)
            else:
                tag = rng.getrandbits(4)
            steps.append((pins, tag))
        episodes.append(steps)
    return Test(random_config(rng), static, episodes)


def directed():
    """Two things that chance seldom builds: a LUT that differs from its flip-flop without any change of the
    inputs, and a counter that is cleared while it does not count."""
    tests, left = [], list(range(16))
    static = {"txbit": 0, "crc_msb": 0, "hunt": 0, "last": 0}
    while left:
        outputs, comb, chosen = [0] * 13, 0, []
        for j in range(4):
            for number, e in enumerate(output_elements(j), 1):
                if e in left and e not in chosen:
                    chosen.append(e)
                    outputs[j] = number
                    comb |= 1 << e
                    break
        left = [e for e in left if e not in chosen]
        tables, selects = [0] * 16, [[0] * 4 for _ in range(16)]
        for e in chosen:
            tables[e] = 0xFFFF                          # the LUT is 1, the flip-flop stays 0: ce is never 1
        tests.append(Test(pack(tables, selects, comb, sum(1 << e for e in chosen), outputs), static,
                          [[(0, 0)]]))
    # Element 0 follows pin 1 and makes the counter count, element 1 follows its tc. pin 0 clears.
    tables, selects, comb = [0] * 16, [[0] * 4 for _ in range(16)], 3
    for e, wanted in ((0, 1), (1, 39)):
        i, v = [(i, v) for i in range(4) for v in range(16) if SOURCES[e][i][v] == wanted][0]
        selects[e][i] = v
        tables[e] = sum(1 << a for a in range(16) if a >> i & 1)
    words = pack(tables, selects, comb, 0, [1, 1] + [0] * 11, limit=2, sat=1, clrcnt=1, controls=(5, 1, 0))
    tests.append(Test(words, static, [[(0, 0), (2, 0), (0, 0), (1, 0), (0, 0), (3, 0)]]))
    # One count for each rising edge of pin 1: element 0 is pin 1 and not yet pin_q[1]. So a counter that neither
    # saturates nor needs count to be cleared rests between two steps.
    selects = [list(row) for row in selects]
    found = next((i, j, v, w) for i, j in permutations(range(4), 2) for v in range(16) for w in range(16)
                 if SOURCES[0][i][v] == 1 and SOURCES[0][j][w] == 18)
    i, j, selects[0][found[0]], selects[0][found[1]] = found
    tables[0] = sum(1 << a for a in range(16) if a >> i & 1 and not a >> j & 1)
    words = pack(tables, selects, comb, 0, [1, 1] + [0] * 11, limit=2, controls=(5, 1, 0))
    tests.append(Test(words, static, [[(0, 0)] + [(2, 0), (0, 0)] * 4 + [(1, 0), (0, 0), (2, 0), (0, 0), (2, 0),
                                                                        (0, 0), (1, 0), (0, 0)]]))
    return tests


DECODED = (13, 1, 2, 3)             # what a decoder reads, as bits 0 to 3 of a number: tag[0] and pins 1 to 3
PARITY = 0x6996                     # truth table of the parity of the four inputs


def decoders():
    """What the self-test writes by hand. "cfg": element e is 1 when tag[0] and pins 1 to 3 read e (no element can
    read all four pins). "lines": words 34 that together take all 16 elements to a line. "tx_end": words 0 and 1
    of an element 0 that follows tx_end."""
    selects, tables = [[0] * 4 for _ in range(16)], [0] * 16
    for e in range(16):
        for inputs in permutations(range(4)):
            found = [[v for v in range(16) if SOURCES[e][i][v] == source] for i, source in zip(inputs, DECODED)]
            if all(found):
                for i, values in zip(inputs, found):
                    selects[e][i] = values[0]
                tables[e] = 1 << sum((e >> k & 1) << i for k, i in enumerate(inputs))
                break
        else:
            raise ValueError("element %d cannot read the four signals" % e)
    lines, left = [], set(range(16))
    while left:
        best = max(product(range(1, 8), repeat=4),
                   key=lambda values: len({output_elements(j)[v - 1] for j, v in enumerate(values)} & left))
        left -= {output_elements(j)[v - 1] for j, v in enumerate(best)}
        lines.append(sum(v << 4 * j for j, v in enumerate(best)))
    i, v = next((i, v) for i in range(4) for v in range(16) if SOURCES[0][i][v] == 5)
    cfg = pack(tables, selects, 0xFFFF, 0, [0] * 13)
    return {"cfg": cfg, "lines": lines, "tx_end": [sum(1 << a for a in range(16) if a >> i & 1), v << 4 * i]}


def shown_by_hand(data):
    """Stuck bits that selftest.py shows without the chosen configurations: truth_tables() here, as it does it, and
    every bit of the output selectors in selectors()."""
    shown = 0
    for table, comb, ce, numbers in ((PARITY, 0xFFFF, 0, range(16)), (PARITY ^ 0xFFFF, 0xFFFF, 0, range(16)),
                                     (PARITY ^ 0xFFFF, 0, 0, (0,)), (0xFFFF, 0xFFFF, 0xFFFF, (15,)),
                                     (0xFFFF, 0, 0xFFFF, (15,))):
        for word in data["lines"]:
            words = list(data["cfg"])
            words[0:32:2] = [table] * 16
            words[32:35] = comb, ce, word
            static = {"txbit": 0, "crc_msb": 0, "hunt": 0, "last": 0}
            for result in Test(words, static, [[(x & 14, x & 1)] for x in numbers]).run():
                shown |= result[1]
    fields = [output_field(j) for j in range(13)]
    selector_bits = {(word, low + b) for word, low, width in fields for b in range(width)}
    for m, (word, bit, _) in enumerate(STUCK):
        if (word, bit) in selector_bits:
            shown |= 1 << m
    return shown


def choose(rng, candidates, most, covered):
    """Greedy: the candidates, and of each the episodes, that show the most stuck bits not yet shown."""
    pool = []
    for test in directed() + [random_test(rng) for _ in range(candidates)]:
        results = test.run()
        keep = [(episode, r) for episode, r in zip(test.episodes, results) if r is not None]
        total = 0
        for _, (_, shown) in keep:
            total |= shown
        pool.append((test, keep, total))
    chosen = []
    while pool and len(chosen) < most:
        best = max(pool, key=lambda item: bin(item[2] & ~covered).count("1"))
        if not best[2] & ~covered:
            break
        pool.remove(best)
        test, keep, _ = best
        episodes, expected = [], []
        while True:
            episode, (values, shown) = max(keep, key=lambda item: bin(item[1][1] & ~covered).count("1"))
            if not shown & ~covered:
                break
            episodes.append(episode)
            expected.append(values)
            covered |= shown
        chosen.append((Test(test.words, test.static, episodes), expected))
    return chosen, covered
