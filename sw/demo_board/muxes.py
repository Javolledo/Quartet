"""What the self-test does to the multiplexers of the eFPGA: the 16 choices of each of the 4 inputs of the 16 elements,
and of count, clear and clock enable. design() gives the part of programs.json that selftest.py runs.

Each of the 1,072 choices is used, and every other input of the same multiplexer in its place, or the input stuck at 0
or 1, changes something that the self-test reads.

Elements. All four selectors of all elements take the same value v, and each element computes the parity of its four
inputs, so a wrong or stuck input shows in every step where it differs from the right one. The flip-flops hold the bits
of a word that the state loaded. Signals of the line unit that do not move by themselves (the transmitter stalled or
frozen, the receive timer held at 0, flags, the counter at its limit) make a state, and in each state the pins and the
tag are free. A search picks the states and the steps that together tell every source from the other 15.

Controls. The elements that a control can take are 1 for one value of {pins 1 to 3, tag[0]} each. Element 11 shows the
counter's q[0] and element 12 is a flip-flop that follows pin 0 while ce is 1. Pin 0 is also what clears the counter.
"""
import random

import efpga
from efpga import SOURCES, output_elements
from quartet import isa

# (sends, element that stalls the transmitter while the word loads, element that holds restart, so the receive timer)
KINDS = ((0, None, None), (1, 6, None), (1, 9, None), (1, 6, 7), (0, None, 10))
PARITY = 0x6996                     # truth table of the parity of the four inputs
INVERTED = 0x00F0                   # elements with the opposite: e and e + 4 read the same sources, so they must differ
SEED = 3
STATE_CLOCKS, PAIR_CLOCKS, STEP_CLOCKS, READ_CLOCKS = 8000, 4000, 400, 350     # what the search pays for each


def selector_of(output, element):
    return output_elements(output).index(element) + 1


def make_state(kind, **values):
    send, stall, restart = KINDS[kind]
    frozen = send and restart is not None
    loaded = values.get("ff", 0)
    for e in (stall if send else None, restart):
        if e is not None:
            loaded |= 1 << e
    one = sum(1 << e for e in (None if frozen else stall if send else None, restart) if e is not None)
    w35 = (selector_of(6, stall) << 8 if send else 0) | (selector_of(7, restart) << 12 if restart is not None else 0)
    state = dict(values, send=send, sync=int(frozen), restart=int(restart is not None), one=one, w35=w35, ff=loaded)
    state["ctrl"] = isa.CTRL_HUNT if state.get("hunt") else 0 if state.get("last") else 1 << isa.CTRL_RXNB_SHIFT
    return state


def inputs(state, pins, tag):
    """Sources 0 to 16 in this state. The timers stand: tc = 0 in the transmitter, rc = 0 in the receiver."""
    tx_end = int(state["send"] and not state["restart"])
    half = int(state["mid"] > 0)
    bits = [pins >> k & 1 for k in range(4)]
    bits += [state["txbit"], tx_end, half, state["send"], 1 - half, 1 - state["restart"]]
    bits += [state.get("crc", 0), state.get("hunt", 0), state.get("last", 0)]
    return bits + [tag >> k & 1 for k in range(4)]


# -- the inputs of the elements ---------------------------------------------
def evaluate(state, v, pins, tag):
    """(values of the 16 elements, sources as the first level sees them, as the second level does) with every input
    selector at v."""
    first = inputs(state, pins, tag) + [pins & 1, pins >> 1 & 1]
    first += [state["ff"] >> e & 1 for e in range(16)] + [state["count"] >> k & 1 for k in range(4)] + [state["tc"]]
    y, second = [0] * 16, list(first)
    for e in range(16):
        seen = first if e < 8 else second
        a, b, c, d = (seen[SOURCES[e][i][v]] for i in range(4))
        y[e] = 1 if state["one"] >> e & 1 else a ^ b ^ c ^ d ^ INVERTED >> e & 1
        if e < 8:
            second[19 + e] = y[e]
    return y, first, second


def fault_bit(e, i, what):
    """What: 0 to 15, the input that is there in place of the right one. 16, 17: the input stuck at 0, at 1."""
    return 1 << 18 * (4 * e + i) + what


def faults_of(v):
    return sum(fault_bit(e, i, what) for e in range(16) for i in range(4) for what in range(18) if what != v)


def shown(state, v, pins, tag):
    """Mask of the faults of the selectors at value v that this step shows."""
    _, first, second = evaluate(state, v, pins, tag)
    mask = 0
    for e in range(16):
        if state["one"] >> e & 1:
            continue
        seen = first if e < 8 else second
        for i in range(4):
            values = [seen[source] for source in SOURCES[e][i]]
            bits = 2 << 16 >> values[v]             # stuck at the other level
            for w in range(16):
                if values[w] != values[v]:
                    bits |= 1 << w
            mask |= bits << 18 * (4 * e + i)
    return mask


def random_state(rng, kind):
    flags = rng.randrange(3)
    return make_state(kind, mid=rng.randrange(2), txbit=rng.randrange(2), crc=rng.randrange(2), hunt=int(flags == 1),
                      last=int(flags == 2), tag=rng.randrange(16), ff=rng.getrandbits(16), count=rng.randrange(16),
                      tc=rng.randrange(2))


def base_states(rng):
    """One state of each kind, with flags, flip-flops and counters changed bit by bit until every two signals that
    stand still and share a multiplexer differ in some state, and none is the same in all of them."""
    pairs, static = set(), list(range(4, 13)) + list(range(19, 40))
    for e in range(16):
        # the second level sees the LUTs of the first, which follow the inputs: those are not standing still
        here = [s for s in static if not (e >= 8 and 19 <= s < 27)]
        for i in range(4):
            pairs |= {(a, b) for a in SOURCES[e][i] for b in SOURCES[e][i] if a < b and a in here and b in here}
    names = [("mid", 1), ("txbit", 1), ("crc", 1), ("hunt", 1), ("last", 1), ("ff", 16), ("count", 4), ("tc", 1)]
    moves = [(k, name, b) for k in range(len(KINDS)) for name, width in names for b in range(width)]
    while True:
        params = [dict(mid=rng.randrange(2), txbit=rng.randrange(2), crc=rng.randrange(2), hunt=0, last=0,
                       tag=rng.randrange(16), ff=rng.getrandbits(16), count=rng.randrange(16), tc=rng.randrange(2))
                  for _ in KINDS]

        def cost():
            states = [make_state(k, **p) for k, p in enumerate(params)]
            codes = [0] * 40
            for n, state in enumerate(states):
                _, first, _ = evaluate(state, 0, 0, 0)
                for s in static:
                    codes[s] |= first[s] << n
            full = (1 << len(states)) - 1
            return sum(codes[a] == codes[b] for a, b in pairs) + sum(codes[s] in (0, full) for s in static)

        best, improved = cost(), True
        while best and improved:
            improved = False
            rng.shuffle(moves)
            for k, name, b in moves:
                old = params[k][name]
                params[k][name] = old ^ 1 << b
                new = None if params[k]["hunt"] and params[k]["last"] else cost()
                if new is not None and (new < best or new == best and rng.random() < 0.02):
                    improved, best = improved or new < best, new
                else:
                    params[k][name] = old
        if not best:
            return [make_state(k, **p) for k, p in enumerate(params)]


def line_groups(lines):
    """Per word of "lines": the elements on line 0 to 3."""
    return [[output_elements(j)[(word >> 4 * j & 7) - 1] for j in range(4)] for word in lines]


def element_tests(rng, lines):
    """The states, each with "tests": [[v, [step]]]. A step is a number: bits 3:0 pins, 7:4 tag, 11:8 the words of
    "lines" to read, then 4 bits of the expected lines for each of them."""
    states = base_states(rng)
    states += [random_state(rng, 0) for _ in range(20)] + [random_state(rng, 4) for _ in range(6)]
    groups = line_groups(lines)
    group_faults = [sum(fault_bit(e, i, w) for e in group for i in range(4) for w in range(18)) for group in groups]
    candidates = [(n, pins, tag) for n, state in enumerate(states)
                  for tag in ([state["tag"]] if state["send"] else range(16)) for pins in range(16)]
    masks = [[shown(states[n], v, pins, tag) for n, pins, tag in candidates] for v in range(16)]
    left = [faults_of(v) for v in range(16)]
    opened, pairs, chosen = set(), set(), []
    while any(left):
        best, score = None, 0
        for v in range(16):
            if not left[v]:
                continue
            for k, (n, _, _) in enumerate(candidates):
                new = masks[v][k] & left[v]
                if not new:
                    continue
                cost = (STEP_CLOCKS + (0 if n in opened else STATE_CLOCKS) + (0 if (n, v) in pairs else PAIR_CLOCKS)
                        + READ_CLOCKS * sum(1 for g in group_faults if new & g))
                if bin(new).count("1") / cost > score:
                    best, score = (v, k), bin(new).count("1") / cost
        if best is None:
            raise ValueError("no step shows the rest of the faults of the element inputs")
        v, k = best
        opened.add(candidates[k][0])
        pairs.add((candidates[k][0], v))
        chosen.append(best)
        left[v] &= ~masks[v][k]
    for v, k in list(reversed(chosen)):                     # drop what later steps made useless
        rest = 0
        for v2, k2 in chosen:
            if v2 == v and k2 != k:
                rest |= masks[v][k2]
        if not faults_of(v) & ~rest:
            chosen.remove((v, k))
    result = []
    left = [faults_of(v) for v in range(16)]
    for n, state in enumerate(states):
        tests = []
        for v in range(16):
            steps = []
            for _, k in sorted((candidates[k][2], k) for w, k in chosen if w == v and candidates[k][0] == n):
                _, pins, tag = candidates[k]
                y, _, _ = evaluate(state, v, pins, tag)
                step, reads, expected = pins | tag << 4, 0, []
                for g, group in enumerate(groups):
                    if masks[v][k] & left[v] & group_faults[g]:
                        left[v] &= ~(masks[v][k] & group_faults[g])
                        reads |= 1 << g
                        expected.append(sum(y[e] << j for j, e in enumerate(group)))
                if reads:
                    steps.append(step | reads << 8 | sum(value << 12 + 4 * m for m, value in enumerate(expected)))
            if steps:
                tests.append([v, steps])
        if tests:
            entry = {name: state[name] for name in ("send", "sync", "restart", "one", "w35", "ctrl", "ff", "mid",
                                                    "txbit", "crc", "tag")}
            entry["count"] = state["count"]
            entry["w37"] = 0x100 | (state["count"] ^ 1 ^ state["tc"]) << 4      # SAT, and LIMIT: tc is q == LIMIT
            entry["tests"] = tests
            result.append(entry)
    if any(left):
        raise ValueError("faults of the element inputs are left")
    return result


# -- the controls -------------------------------------------------------------
def passthrough(element, source):
    """(truth table, selectors) of an element that follows this source."""
    i, v = next((i, v) for i in range(4) for v in range(16) if SOURCES[element][i][v] == source)
    return sum(1 << a for a in range(16) if a >> i & 1), v << 4 * i


def control_config(decoding):
    """Elements 0 to 10 as the decoders, element 11 shows q[0], element 12 is the flip-flop that follows pin 0."""
    words = list(decoding)
    words[22:24] = passthrough(11, 35)
    words[24:26] = passthrough(12, 0)
    words[26:32] = [0] * 6
    words[32], words[33] = 0xFFFF & ~(1 << 12), 1 << 12
    words[34] = selector_of(0, 12) | selector_of(1, 11) << 4           # line 0: the flip-flop, line 1: q[0]
    words[37] = 0x110                                                   # LIMIT 1, SAT: q[0] = count was ever 1
    return words


def control_states():
    """Idle, sending with the transmitter stalled, sending frozen: tx_end, tx_act, rx_mid, rx_end and tx_bit differ.
    While a word is sent, its tag stays, so each of the two sending states reaches the numbers of one tag[0]."""
    states = [make_state(0, mid=0, txbit=1, tag=0), make_state(1, mid=1, txbit=0, tag=0),
              make_state(3, mid=0, txbit=0, tag=1)]
    states[2]["one"] |= 1 << 6                                          # the decoder that stalled stays at 1
    return states


def state_config(words, state):
    words = list(words)
    for e in range(16):
        if state["one"] >> e & 1:
            words[2 * e] = 0xFFFF
    words[35] = state["w35"]
    return words


def control_word(kind, v):
    """CFG word 38. kind 0: count and ce take v, and pin 0 clears. kind 1: clear takes v, and count is 1."""
    return v | 1 << 5 | v << 10 if kind == 0 else 16 | v << 5


class Bench:
    """A Machines as the board sees it: one change of a pin or of the tag at a time."""

    def __init__(self, words, state, faults):
        self.state, self.pins, self.tag = state, 0, state["tag"] if state["send"] else 0
        self.machines = efpga.Machines(words, faults)
        self.shown = 0
        self.out = self.machines.step(inputs(state, self.pins, self.tag))

    def set(self, pins=None, tag=None):
        if tag is not None and tag != self.tag:
            self.tag = tag
            self.machines.step(inputs(self.state, self.pins, tag))
        for k in range(4):
            if pins is not None and (pins ^ self.pins) >> k & 1:
                self.pins ^= 1 << k
                self.out = self.machines.step(inputs(self.state, self.pins, self.tag))

    def read(self, line):
        good = self.out[line] & 1
        self.shown |= self.out[line] ^ (self.machines.all if good else 0)
        return good

    def trial(self, kind, number):
        """The three phases of one number, as selftest.py does them. Returns the two bits that it reads."""
        self.set(tag=number & 1)
        self.set(number & 0xE)
        self.set(number & 0xE | 1)
        a = self.read(kind)
        self.set(number & 0xE)
        return a | self.read(1) << 1


def control_faults():
    """Value 0 of a control is the constant 0, so that input stuck at 0 is no fault."""
    found = [("value", 38, 5 * k, v, w) for k in range(3) for v in range(16) for w in range(16) if w != v]
    return found + [("stuck", k, v, level) for k in range(3) for v in range(16) for level in (0, 1) if v or level]


# Clear by pin 0 and by pin_q[0] differ in one clock only: counter_tests() shows these two.
BY_EDGE = (("value", 38, 5, 1, 4), ("value", 38, 5, 4, 1))


def control_tests(decoding):
    """{"cfg": 39 words, "states": [state with "tests": [[CFG word 38, which line to read first, [step]]]]}. A step
    is a number: bits 3:0 the number to apply, 5:4 the two bits expected."""
    states, faults = control_states(), [fault for fault in control_faults() if fault not in BY_EDGE]
    base = control_config(decoding)
    candidates, masks = [], []
    for n, state in enumerate(states):
        words = state_config(base, state)
        for kind in (0, 1):
            for v in range(16):
                words[38] = control_word(kind, v)
                for number in range(16):
                    if state["send"] and number & 1 != state["tag"]:
                        continue
                    bench = Bench(words, state, faults)
                    bench.trial(kind, number)
                    candidates.append((n, kind, v, number))
                    masks.append(bench.shown >> 1)
    left, opened, tests, chosen = (1 << len(faults)) - 1, set(), set(), []
    while left:
        def score(k):
            n, kind, v, _ = candidates[k]
            cost = 1 + (0 if n in opened else 40) + (0 if (n, kind, v) in tests else 5)
            return bin(masks[k] & left).count("1") / cost
        best = max(range(len(candidates)), key=score)
        if not masks[best] & left:
            raise ValueError("no step shows the rest of the faults of the controls")
        opened.add(candidates[best][0])
        tests.add(candidates[best][:3])
        chosen.append(candidates[best])
        left &= ~masks[best]
    result, seen = [], 0
    for n, state in enumerate(states):
        words = state_config(base, state)
        entry = {name: state[name] for name in ("send", "sync", "restart", "one", "w35", "ctrl", "mid", "txbit",
                                                "tag")}
        entry["tests"] = []
        bench = None
        for kind, v in sorted({(kind, v) for m, kind, v, _ in chosen if m == n}):
            words[38] = control_word(kind, v)
            if bench is None:
                bench = Bench(words, state, faults)
            else:
                bench.set(bench.pins & 0xE)
                bench.machines.configure(words)
                bench.machines.ff[12] = 0                       # selftest.py clears it through CE
                bench.machines.step(inputs(state, bench.pins, bench.tag))
            steps = []
            numbers = sorted((x & 1, x) for m, k, w, x in chosen if (m, k, w) == (n, kind, v))
            for _, number in numbers:
                steps.append(number | bench.trial(kind, number) << 4)
            entry["tests"].append([words[38], kind, steps])
        if bench:
            seen |= bench.shown >> 1
            result.append(entry)
    if seen != (1 << len(faults)) - 1:
        raise ValueError("faults of the controls are left")
    return {"cfg": base, "states": result}


# -- what is left of the counter and of the inversions ------------------------
def counter_tests(decoding):
    """{"cfg": 39 words, "runs": [[words 34, 37 and 38, values of pin 0 in turn, the four lines at the end]]}.
    Element 0 is a pulse of one clock at each change of pin 0: pin 0 differs from pin_q[0]."""
    base = control_config(decoding)
    i, j, a, b = next((i, j, a, b) for i in range(4) for j in range(4) for a in range(16) for b in range(16)
                      if i != j and SOURCES[0][i][a] == 0 and SOURCES[0][j][b] == 17)
    base[0] = sum(1 << x for x in range(16) if (x >> i ^ x >> j) & 1)
    base[1] = a << 4 * i | b << 4 * j
    lines = base[34]
    limit15, limit1, sat, clrcnt = 15 << 4, 1 << 4, 1 << 8, 1 << 9
    runs = [(lines, limit15 | clrcnt, 5 | 1 << 5, (1,)),      # clear by pin 0 comes with the pulse
            (lines, limit15 | clrcnt, 5 | 4 << 5, (1,)),      # by pin_q[0] one clock later, and then needs a count
            (lines, limit15, 5 | 4 << 5, (1,)),               # or does not
            (lines, limit1 | sat, 5, (1, 0)),                 # two counts: stays at the limit
            (lines, limit1, 5, (1, 0)),                       # or starts again
            (lines | 0x8888, limit1 | sat, 16 | 16 << 5, ()), # count and clear inverted, and the four lines
            (lines, limit1 | sat, 16 << 10, (1,))]            # ce inverted
    state = control_states()[0]
    result, seen = [], 0
    for w34, w37, w38, values in runs:
        words = list(base)
        words[34], words[37], words[38] = w34, w37, w38
        bench = Bench(words, state, BY_EDGE)
        for value in values:
            bench.set(value)
        result.append([w34, w37, w38, list(values), sum(bench.read(j) << j for j in range(4))])
        seen |= bench.shown >> 1
    if seen != (1 << len(BY_EDGE)) - 1:
        raise ValueError("pin 0 and pin_q[0] on clear are not told apart")
    return {"cfg": base, "runs": result}


def design():
    data = efpga.decoders()
    return {"elements": element_tests(random.Random(SEED), data["lines"]),
            "controls": control_tests(data["cfg"]), "counter": counter_tests(data["cfg"])}
