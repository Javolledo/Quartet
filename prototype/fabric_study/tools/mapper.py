"""From the Verilog of a function to logic elements: the exact choice of LUTs, before any position is decided.

Every signal is a truth table over the primary signals (inputs of the block, flip-flops, counter outputs), so two
circuits that compute the same thing are the same object. A LUT of the first level is any function of at most K primaries.
A LUT of the second level may also read LUTs of the first. A MaxSAT solver picks the smallest set of elements.
The result is the smallest one among the candidate first-level functions: the nodes of two synthesised versions of the circuit
and the simple decompositions of every root. It is not a proof that no smaller circuit exists.
"""
import functools
import itertools
import json
import os
import random
import subprocess
import sys

from pysat.card import CardEnc
from pysat.examples.rc2 import RC2
from pysat.formula import WCNF, IDPool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pins import INPUTS, OUTPUTS

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoFit(Exception):
    pass


# ---------------------------------------------------------------- truth tables: (support, bits), support in increasing order
def mask(n):
    return (1 << (1 << n)) - 1


def column(i, n):
    """Truth table of input i of n."""
    block = ((1 << (1 << i)) - 1) << (1 << i)
    width = 2 << i
    while width < (1 << n):
        block |= block << width
        width *= 2
    return block


def spread(f, support):
    """The same function over a larger support."""
    s, bits = f
    if s == support:
        return bits
    n, out = len(support), 0
    index = [support.index(v) for v in s]
    if len(s) == 0:
        return mask(n) if bits & 1 else 0
    cols = [column(i, n) for i in index]
    full = mask(n)
    for m in range(1 << len(s)):
        if bits >> m & 1:
            t = full
            for j, c in enumerate(cols):
                t &= c if m >> j & 1 else full ^ c
            out |= t
    return out


def reduce_support(support, bits):
    support = list(support)
    i = 0
    while i < len(support):
        n = len(support)
        c = column(i, n)
        hi, lo = (bits & c) >> (1 << i), bits & (mask(n) ^ c)
        if hi == lo:                                # input i does not matter: keep the half where it is 0
            out, step = 0, 1 << i
            for block in range(1 << (n - 1 - i)):
                out |= (lo >> (2 * step * block) & ((1 << step) - 1)) << (step * block)
            bits, support = out, support[:i] + support[i + 1:]
        else:
            i += 1
    return tuple(support), bits


def f_and(a, b):
    support = tuple(sorted(set(a[0]) | set(b[0])))
    return reduce_support(support, spread(a, support) & spread(b, support))


def f_not(a):
    return a[0], a[1] ^ mask(len(a[0]))


def f_or(a, b):
    return f_not(f_and(f_not(a), f_not(b)))


def var(p):
    return (p,), 2


ZERO, ONE = ((), 0), ((), 1)


def key(f):
    """One name for a function and its complement: the version that is 0 when every input is 0."""
    return f_not(f) if f[1] & 1 else f


# ---------------------------------------------------------------- synthesis
def netlist(path, hard=False, pinq=True, soft=()):
    """Primary signals are numbered: 0-18 inputs, 100+ flip-flops, 200+ outputs of hard counters.
    hard: keep the counters as cells, except the instances in soft. pinq: the block gives pin_q."""
    define = ("-DHARD_COUNTER " if hard else "") + ("" if pinq else "-DNO_PIN_Q")
    head = (f"read_verilog -sv {define} {HERE}/functions/lib.v {path}; " + "".join(f"chtype -set lu_cnt_soft fab/{s}; " for s in soft) +
            f"hierarchy -top fab; proc -norom; synth -top fab -flatten -run begin:fine; opt -full; "
            f"techmap; opt -full; dfflegalize -cell $_DFF_PN0_ x -cell $_DFFE_PN0P_ x; opt -full; ")
    versions = []
    for recipe in ("simplemap; aigmap; opt_clean -purge", "abc -g AND; opt_clean -purge"):
        text = subprocess.run(["yosys", "-q", "-p", head + recipe + "; write_json /dev/stdout"], check=True, capture_output=True, text=True).stdout
        versions.append(json.loads(text[text.index("{"):])["modules"]["fab"])
    out = [_functions(m, path) for m in versions]
    base = out[0]
    for other in out[1:]:                           # same flip-flops in both versions: only the logic between them differs
        if [n for n, *_ in other["flops"]] == [n for n, *_ in base["flops"]]:
            base["nodes"] |= other["nodes"]
    return base


def _functions(module, path):
    driver, flops, counters, value = {}, [], [], {"0": ZERO, "1": ONE, "x": ZERO}
    names = {}
    for name, d in module["netnames"].items():
        for i, bit in enumerate(d["bits"]):
            if not d.get("hide_name") and (bit not in names or len(name) < len(names[bit][0])):
                names[bit] = (name, i)
    ports = {p: (d["direction"] == "output", len(d["bits"])) for p, d in module["ports"].items()}
    clk, rst_n = (module["ports"][n]["bits"][0] for n in ("clk", "rst_n"))
    for p, d in module["ports"].items():
        if d["direction"] == "input" and p not in ("clk", "rst_n"):
            for i, bit in enumerate(d["bits"]):
                value[bit] = var(INPUTS[(p, i)])
    cells = sorted(module["cells"].items())
    for name, c in cells:
        t, pin = c["type"], c["connections"]
        if t in ("$_AND_", "$_NOT_"):
            driver[pin["Y"][0]] = (t, pin)
        elif t in ("$_DFF_PN0_", "$_DFFE_PN0P_"):
            if pin["C"][0] != clk or pin["R"][0] != rst_n:
                raise NoFit("every flip-flop must use posedge clk and negedge rst_n")
            flops.append((pin["Q"][0], pin["D"][0], pin["E"][0] if "E" in pin else None))
        elif t == "lu_cnt":
            counters.append((pin, {"LIMIT": 15, "SAT": 0, "CLR_EN": 0} | {k: int(v, 2) if isinstance(v, str) else v for k, v in c["parameters"].items()}))
        else:
            raise NoFit(f"{path}: cell {t} does not exist in the block")
    # a flip-flop with reset value 1 is stored inverted, and then the name of the register belongs to the inverter after it
    inverter = {pin["A"][0]: pin["Y"][0] for t, pin in driver.values() if t == "$_NOT_" and pin["Y"][0] in names}
    label = {q: (*names[q], False) if q in names else (*names[inverter[q]], True) if q in inverter else ("", q, False) for q, _, _ in flops}
    flops.sort(key=lambda f: label[f[0]])
    for i, (q, _, _) in enumerate(flops):
        value[q] = var(100 + i)
    for i, (pin, _) in enumerate(counters):
        for j, bit in [*enumerate(pin["q"]), *((4, bit) for bit in pin["tc"])]:      # an output that the function leaves open is not in the list
            value[bit] = var(200 + 5 * i + j)
    nodes = set()

    def get(bit):
        if bit not in value:
            t, pin = driver[bit]
            value[bit] = f_not(get(pin["A"][0])) if t == "$_NOT_" else f_and(get(pin["A"][0]), get(pin["B"][0]))
            nodes.add(key(value[bit]))
        return value[bit]
    result = {
        "ports": ports,
        "flops": [(label[q], get(d), ONE if e is None else get(e)) for q, d, e in flops],
        "counters": [{"en": get(p["en"][0]), "clr": get(p["clr"][0]), **k} for p, k in counters],
        "counter_names": [name for name, c in cells if c["type"] == "lu_cnt"],
        "outputs": [(OUTPUTS[(p, i)], get(bit)) for p, d in module["ports"].items() if d["direction"] == "output"
                    for i, bit in enumerate(d["bits"])],
        "nodes": nodes,
    }
    return result


# ---------------------------------------------------------------- ways to build a function with a second-level LUT
def decompositions(f, k):
    """First-level functions that are useful to build f: for a subset of its inputs, f only needs to know in which of a few classes
    the subset is. Two classes need one function and up to four need two. One input of the subset may also go straight to the second LUT."""
    support, bits = f
    n, found = len(support), set()
    if n <= k or n > 11:
        return found
    for size in range(2, k + 1):
        for bound in itertools.combinations(range(n), size):
            free = [i for i in range(n) if i not in bound]
            others = [sum(1 << b for j, b in enumerate(free) if o >> j & 1) for o in range(1 << len(free))]
            columns = [sum((bits >> (sum(1 << b for j, b in enumerate(bound) if m >> j & 1) + o) & 1) << i for i, o in enumerate(others))
                       for m in range(1 << size)]
            names = tuple(support[b] for b in bound)
            groups = sorted(set(columns))
            if len(groups) == 2:
                found.add(key(reduce_support(names, sum(1 << m for m, c in enumerate(columns) if c == groups[1]))))
            elif len(groups) in (3, 4):
                for pair in ((0, 1), (0, 2), (1, 2)):
                    ones = {groups[g] for g in pair if g < len(groups)}
                    found.add(key(reduce_support(names, sum(1 << m for m, c in enumerate(columns) if c in ones))))
            if len(groups) > 2 and len(free) + 2 <= k:
                for shared in range(size):
                    half = [sorted({c for m, c in enumerate(columns) if m >> shared & 1 == v}) for v in (0, 1)]
                    if max(map(len, half)) > 2:
                        continue
                    for flip in (0, 1):
                        ones = [half[0][-1:] if len(half[0]) == 2 else [], (half[1][:1] if flip else half[1][-1:]) if len(half[1]) == 2 else []]
                        found.add(key(reduce_support(names, sum(1 << m for m, c in enumerate(columns) if c in ones[m >> shared & 1]))))
    return {h for h in found if len(h[0]) >= 2}


def determined(bits, leaves, n):
    """True if a function (bits over n inputs) depends only on the leaves (their bits over the same inputs)."""
    cells = [mask(n)]
    for leaf in leaves:
        cells = [c for x in cells for c in (x & leaf, x & ~leaf) if c]
    return all(bits & c in (0, c) for c in cells)


def separators(bits, n, count=2048):
    """Pairs of input values where the function is 1 and 0. A set of leaves computes it only if every pair differs in some leaf.
    All the pairs if they are few, or a random part of them: a quick filter before determined()."""
    ones = [m for m in range(1 << n) if bits >> m & 1]
    zeros = [m for m in range(1 << n) if not bits >> m & 1]
    if len(ones) * len(zeros) <= count:
        return [(a, b) for a in ones for b in zeros]
    rng = random.Random(1)
    return [(rng.choice(ones), rng.choice(zeros)) for _ in range(count)]


class Search:
    """Sets of leaves (primaries and first-level functions) from which a function can be computed with one LUT."""

    def __init__(self, f, pool, k):
        self.support, self.bits = f
        self.k, self.n = k, len(self.support)
        inside = set(self.support)
        self.usable = [h for h in pool if key(f) != h and set(h[0]) <= inside]
        self.spreads = {h: spread(h, self.support) for h in self.usable}
        self.spreads |= {v: column(i, self.n) for i, v in enumerate(self.support)}
        pairs = separators(self.bits, self.n)
        self.everything = (1 << len(pairs)) - 1
        self.tells = {}                             # which pairs each leaf tells apart
        for leaf, t in self.spreads.items():
            text = t.to_bytes((1 << self.n) // 8 + 1, "little")
            self.tells[leaf] = sum(1 << i for i, (a, b) in enumerate(pairs)
                                   if (text[a >> 3] >> (a & 7) ^ text[b >> 3] >> (b & 7)) & 1)

    def ways(self, m, allowed=None, limit=20000):
        """Ways with exactly m first-level functions, and as few primaries as each of them needs."""
        groups = {}
        for h in self.usable:
            if allowed is None or h in allowed:
                groups.setdefault(h[0], []).append(h)
        out, tells, everything = [], self.tells, self.everything
        for supports in itertools.combinations_with_replacement(sorted(groups), m):
            covered = set().union(*supports)
            free = tuple(v for v in self.support if v not in covered)
            room = self.k - m - len(free)
            if room < 0:
                continue
            base = 0
            for v in free:
                base |= tells[v]
            extras = [[(e, functools.reduce(lambda a, v: a | tells[v], e, 0)) for e in itertools.combinations(sorted(covered), x)]
                      for x in range(room + 1)]
            best = functools.reduce(lambda a, b: a | b, (t for _, t in extras[-1]), 0)
            for hs in itertools.product(*(groups[s] for s in supports)):
                seen = base
                for h in hs:
                    seen |= tells[h]
                if seen | best != everything or len(set(hs)) < m or (m > 1 and list(hs) != sorted(hs)):
                    continue
                for level in extras:
                    good = [e for e, t in level if seen | t == everything
                            and determined(self.bits, [self.spreads[x] for x in (*hs, *free, *e)], self.n)]
                    if good:
                        out += [(free + e, hs) for e in good]
                        break
            if len(out) > limit:
                break
        return out


@functools.lru_cache(maxsize=None)
def all_ways(roots, pool, k, needed, limit=100):
    """For each function: its ways with the smallest number of first-level functions, and the longer ways that only use functions
    that some other root also wants, because those may cost nothing."""
    searches, least, wanted = {}, {}, set(needed)
    for f in roots:
        search = searches[f] = Search(f, pool, k)
        for m in range(1, min(k, 3) + 1):
            found = search.ways(m)
            if found:
                least[f] = (m, found)
                wanted |= {h for _, hs in found for h in hs} if len(found) <= limit else set()
                break
    out = {}
    for f in roots:
        if f not in least:
            out[f] = []
            continue
        m, found = least[f]
        order = lambda w: (-sum(h in needed for h in w[1]), len(w[0]) + len(w[1]), w)
        ways = sorted(found, key=order)[:limit]
        for more in range(m + 1, min(k, 3) + 1):
            ways += sorted(searches[f].ways(more, needed if len(wanted) > 250 else wanted), key=order)[:limit]
        out[f] = ways
    return out


# ---------------------------------------------------------------- choice of the elements
def table_over(f, leaves):
    """Truth table of f seen from its leaves: primaries (int) and functions. Combinations that cannot happen read 0."""
    support = f[0]
    n = len(support)
    cols = [spread(var(v) if isinstance(v, int) else v, support) for v in leaves]
    bits, out = f[1], 0
    for m in range(1 << len(leaves)):
        cell = mask(n)
        for j, c in enumerate(cols):
            cell &= c if m >> j & 1 else mask(n) ^ c
        if cell and bits & cell == cell:
            out |= 1 << m
    return out


class Mapper:
    """One function for one kind of logic element. solutions() gives mappings from the smallest one."""

    def __init__(self, net, st, copies=False, buffers=False):
        """copies: two outputs with the same function get an element each, for when no element can reach both.
        buffers: a control input that is a plain signal goes through a LUT, for when its selector does not have that signal."""
        self.net, self.st, self.copies, self.buffers = net, st, copies, buffers
        k = st.k
        roots = []                                  # (what, function)
        self.enables = []
        for i, (_, d, e) in enumerate(net["flops"]):
            q = var(100 + i)
            full = d if e == ONE else f_or(f_and(e, d), f_and(f_not(e), q))
            roots.append((("ff", i, None), full))
            if st.ce and e != ONE:
                roots.append((("ff", i, e), d))
        for j, f in net["outputs"]:
            roots.append((("out", j), f))
        self.controls = [(("cnt", i, pin), c[pin]) for i, c in enumerate(net["counters"]) for pin in ("en", "clr")]
        pool = {h for h in net["nodes"] if 2 <= len(h[0]) <= k}
        for _, f in roots:
            pool |= decompositions(f, k)
            if 2 <= len(f[0]) <= k:
                pool.add(key(f))
        self.roots = roots
        big = sorted({f for (what, *_), f in roots if len(f[0]) > k and (what == "ff" or st.out2)})
        needed = {key(f) for _, f in roots + self.controls if 2 <= len(f[0]) <= k}
        self.second = all_ways(tuple(big), tuple(sorted(pool)), k, frozenset(needed))
        self.build()

    def build(self):
        st, k, ids, w = self.st, self.st.k, IDPool(), WCNF()
        comb = lambda h, neg: ids.id(("comb", h, neg))      # element of the first level whose LUT output is h, or its complement
        avail = lambda h: ids.id(("avail", h))
        givers, users = {}, {}                              # free outputs of registered elements, by exact function
        level2, elements = [], []
        self.ways = {}
        ff_choices = {}
        for what, f in self.roots:
            if what[0] != "ff":
                continue
            _, i, enable = what
            options = [(tuple(f[0]), ())] if len(f[0]) <= k else self.second[f]
            for n, (prim, hs) in enumerate(options):
                v = ids.id(("way", what, n))
                self.ways[v] = (what, f, prim, hs)
                ff_choices.setdefault(i, []).append(v)
                if hs:
                    level2.append(v)
                elif st.dual and len(f[0]) >= 1:
                    givers.setdefault(f, []).append(v)
                if st.ce and enable is not None:
                    w.append([-v, ids.id(("ce", enable))])
                    if len(enable[0]) >= 1 + (not self.buffers):
                        w.append([-v, avail(key(enable))])
                        users.setdefault(key(enable), []).append(v)
                for h in hs:
                    w.append([-v, avail(h)])
                    users.setdefault(h, []).append(v)
                w.append([-v], weight=len(prim) + len(hs))  # few inputs are easier to route
        for i in range(len(self.net["flops"])):
            if i not in ff_choices:
                raise NoFit("a flip-flop needs three levels of logic")
            for c in CardEnc.equals(ff_choices[i], 1, vpool=ids):
                w.append(c)
        enables = [ids.id(("ce", e)) for e in {what[2] for what, _ in self.roots if what[0] == "ff" and what[2] is not None}]
        if len(enables) > st.ce > 0:
            for c in CardEnc.atmost(enables, st.ce, vpool=ids):
                w.append(c)
        # control inputs of the counters: a primary, a constant or a first-level LUT, in any polarity
        for what, f in self.controls:
            if len(f[0]) > k:
                raise NoFit("a control input of a counter needs two levels of logic")
            if len(f[0]) >= 1 + (not self.buffers):
                w.append([avail(key(f))])
                users.setdefault(key(f), []).append(None)
        # outputs
        self.outs, need, copies = {}, {}, []
        for what, f in self.roots:
            if what[0] != "out":
                continue
            j = what[1]
            if not f[0]:
                raise NoFit("a constant output is not supported, leave the port out")
            if len(f[0]) == 1 and f[1] == 2 and f[0][0] in st.direct(j):
                self.outs[j] = ("x", f[0][0])
                continue
            if self.copies and any(w2[0] == "out" and w2[1] < j and g == f for w2, g in self.roots) and len(f[0]) <= k:
                copies.append(ids.id(("copy", f, j)))
                w.append([copies[-1]])
                self.outs[j] = ("copy", f, [copies[-1]])
                continue
            if f[0][0] >= 100 and f[0][0] < 200 and len(f[0]) == 1 and (f[1] == 2 or st.inverted(j)):
                self.outs[j] = ("q", f[0][0] - 100, f[1] != 2)      # straight from a flip-flop
                continue
            wanted = [f, f_not(f)] if st.inverted(j) else [f]
            options = []
            if len(f[0]) <= k:
                options += [ids.id(("comb", key(g), g != key(g))) for g in wanted]
            for g in wanted:
                for v in givers.get(g, []):
                    q = self.ways[v][0][1]                      # one bit per element chooses between the LUT and the flip-flop
                    options.append(ids.id(("outff", j, v)))
                    w.append([-options[-1], v])
                    need.setdefault(q, []).append(options[-1])
            if len(f[0]) > k and st.out2:
                for n, (prim, hs) in enumerate(self.second[f]):
                    for neg in ((False, True) if st.inverted(j) else (False,)):
                        v = ids.id(("way2", f_not(f) if neg else f, n))
                        self.ways[v] = (("comb2",), f_not(f) if neg else f, prim, hs)
                        options.append(v)
                        level2.append(v)
                        elements.append(v)
                        for h in hs:
                            w.append([-v, avail(h)])
                            users.setdefault(h, []).append(v)
            if not options:
                raise NoFit("an output needs more than one level of logic")
            w.append(options)
            self.outs[j] = ("lut", f, options)
        for j, o in self.outs.items():
            if o[0] == "q":
                for v in need.get(o[1], []):
                    w.append([-v])
        # a first-level function is available if some element computes it
        wanted_comb = {h for h in users} | {key(o[1]) for o in self.outs.values() if o[0] == "lut" and len(o[1][0]) <= k}
        for h in sorted(wanted_comb):
            givers_h = givers.get(h, []) + givers.get(f_not(h), [])
            w.append([-avail(h), comb(h, False), comb(h, True)] + givers_h)
            elements += [comb(h, False), comb(h, True)]
        elements = sorted(set(elements + copies))
        self.comb_elements = [v for v in elements if v not in self.ways]
        for v in elements:
            w.append([-v], weight=100)
        for v in self.comb_elements:
            w.append([-v], weight=len(ids.obj(v)[1][0]) + (ids.obj(v)[0] == "copy"))
        room = st.n - st.first
        level2 = sorted(set(level2))
        if len(level2) > room:
            for c in CardEnc.atmost(level2, room, vpool=ids, encoding=1):
                w.append(c)
        self.ids, self.wcnf = ids, w

    @property
    def shared_outputs(self):
        functions = [f for w, f in self.roots if w[0] == "out"]
        return len(set(functions)) < len(functions)

    def solutions(self, limit):
        with RC2(self.wcnf) as solver:
            for i in range(limit):
                model = solver.compute()
                if model is None:
                    if i == 0:
                        raise NoFit("more second-level LUTs than the block has")
                    return
                on = {v for v in model if v > 0}
                yield self.elements(on)
                solver.add_clause([-v for v in on if v in self.ways or v in self.comb_elements])

    def elements(self, on):
        """List of elements: table, leaves (("p", primary) or ("l", element)), registered, enable; and who drives each output."""
        out, where, by_ff = [], {}, {}
        ways = sorted((v for v in on if v in self.ways), key=lambda v: (bool(self.ways[v][3]), v))
        for v in self.comb_elements:
            if v in on and self.ids.obj(v)[0] == "copy":
                f = self.ids.obj(v)[1]
                where[v] = len(out)
                out.append({"f": f, "prim": f[0], "hs": (), "reg": False, "enable": None})
            elif v in on:
                _, h, neg = self.ids.obj(v)
                f = f_not(h) if neg else h
                where.setdefault(h, len(out))
                where[("exact", f)] = len(out)
                out.append({"f": f, "prim": f[0], "hs": (), "reg": False, "enable": None})
        for v in ways:
            what, f, prim, hs = self.ways[v]
            if what[0] == "ff":
                by_ff[what[1]] = len(out)
                if not hs and self.st.dual:
                    where.setdefault(key(f), len(out))
            where[v] = len(out)
            out.append({"f": f, "prim": prim, "hs": hs, "reg": what[0] == "ff", "enable": what[2] if what[0] == "ff" else None})
        for e in out:
            e["leaves"] = [self.leaf(x, where, by_ff) for x in list(e["prim"]) + list(e["hs"])]
            e["table"] = table_over(e["f"], list(e["prim"]) + [out[where[h]]["f"] for h in e["hs"]])
        outputs = {}
        for j, o in self.outs.items():
            if o[0] == "x":
                outputs[j] = (o[1], "x", False)
                continue
            if o[0] == "q":
                outputs[j] = (by_ff[o[1]], "q", o[2])
                continue
            v = next(v for v in o[2] if v in on)
            name = self.ids.obj(v)
            if name[0] == "copy":
                outputs[j] = (where[v], "l", False)
            elif name[0] == "comb":
                f = f_not(name[1]) if name[2] else name[1]
                outputs[j] = (where[("exact", f)], "l", f != o[1])
            elif name[0] == "outff":
                outputs[j] = (where[name[2]], "l", self.ways[name[2]][1] != o[1])
            else:
                outputs[j] = (where[v], "l", self.ways[v][1] != o[1])
        controls = []
        for (_, i, pin), f in self.controls:
            controls.append((("cnt", i, pin), self.control(f, where, by_ff, out)))
        enables = sorted({e["enable"] for e in out if e["enable"] is not None})
        for g, e in enumerate(enables):
            controls.append((("ce", g, None), self.control(e, where, by_ff, out)))
        for e in out:
            e["group"] = enables.index(e["enable"]) if e["enable"] is not None else None
        for i in by_ff:
            out[by_ff[i]]["ff"] = i
        return {"elements": out, "outputs": outputs, "controls": controls,
                "counters": [{k: c[k] for k in ("LIMIT", "SAT", "CLR_EN")} for c in self.net["counters"]],
                "states": [n for n, *_ in self.net["flops"]], "counter_names": self.net["counter_names"], "ports": self.net["ports"]}

    @staticmethod
    def leaf(x, where, by_ff):
        if not isinstance(x, int):
            return ("l", where[x])
        return ("x", x) if x < 100 else ("q", by_ff[x - 100]) if x < 200 else ("c", x - 200)

    def control(self, f, where, by_ff, out):
        """Source and inversion. A constant has no source."""
        if not f[0]:
            return None, bool(f[1])
        if len(f[0]) == 1 and key(f) not in where:
            return self.leaf(f[0][0], where, by_ff), f[1] == 1
        e = where[key(f)]
        return ("l", e), out[e]["f"] != f
