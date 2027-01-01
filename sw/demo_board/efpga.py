"""The eFPGA of section 10 of docs/spec.md, and the configurations that the self-test loads into it.

Everything here comes from the text of the specification. The model runs one good machine and one machine for each
fault of a selector, all at once: bit m of every signal is the signal of machine m. So muxes.py can ask which faults a
sequence of inputs would show.
"""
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


class Machines:
    """The good configuration (machine 0) and one machine per fault. A fault is ("value", word, low, value, other):
    the 4-bit selector at bit low of that word takes the input of `other` where it should take that of `value`. Or
    ("stuck", k, value, level): input `value` of the selector of control k is stuck at that level. Flip-flops, counter
    and pin_q start at 0, and configure() keeps them."""

    def __init__(self, words, faults=()):
        self.faults, self.all = faults, (1 << 1 + len(faults)) - 1
        self.ff, self.q, self.pinq = [0] * 16, [0] * 4, [0] * 2
        self.configure(words)

    def configure(self, words):
        c = [[self.all if words[w] >> b & 1 else 0 for b in range(16)] for w in range(N_CFG)]
        self.stuck = [[0, 0] for _ in range(3)]         # per control: machines with its value stuck at 0, at 1
        for m, fault in enumerate(self.faults, 1):
            if fault[0] == "stuck":
                _, k, value, level = fault
                if words[38] >> 5 * k & 15 == value:
                    self.stuck[k][level] |= 1 << m
            else:
                _, word, low, value, other = fault
                if words[word] >> low & 15 == value:
                    for b in range(4):
                        c[word][low + b] = c[word][low + b] & ~(1 << m) | (other >> b & 1) << m
        self.c = c
        self.table = [c[2 * e] for e in range(16)]
        self.select = [[self._decode(c[2 * e + 1][4 * i:4 * i + 4]) for i in range(4)] for e in range(16)]
        self.controls = [self._decode(c[38][5 * k:5 * k + 4]) for k in range(3)]
        self.outputs = []
        for j in range(13):
            word, low, width = output_field(j)
            self.outputs.append(self._decode(c[word][low:low + width]))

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

    def step(self, sources):
        """Runs with these inputs until nothing moves. sources: numbers 0 to 16, each 0 or 1. Returns the 13
        outputs."""
        c, everything = self.c, self.all
        fixed = [everything if bit else 0 for bit in sources]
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
                value = (value | self.stuck[k][1]) & ~self.stuck[k][0]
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
        return out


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
