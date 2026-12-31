"""Exact placement with a SAT solver: gives every element a position and every net a LUT input, or proves that it cannot be done."""
import time

from pysat.card import CardEnc
from pysat.formula import IDPool
from pysat.solvers import Solver


class Unplaceable(Exception):
    """There is no placement. This is a proof, not a search that gave up."""


class TimedOut(Exception):
    pass


def place(mapping, st, seconds=20):
    elements, n, k = mapping["elements"], len(mapping["elements"]), st.k
    if n > st.n:
        raise Unplaceable(f"{n} elements in {st.n} LUTs")
    ids, clauses = IDPool(), []
    at = lambda e, s: ids.id(("at", e, s))
    pin = lambda e, j, i: ids.id(("pin", e, j, i))
    feeds = {src[1] for e in elements for src in e["leaves"] if src[0] == "l"}
    feeds |= {src[0][1] for _, src in mapping["controls"] if src[0] is not None and src[0][0] == "l"}
    if not st.out2:
        feeds |= {e for e, kind, _ in mapping["outputs"].values() if kind == "l"}
    slots = []
    for i, e in enumerate(elements):
        first, second = i in feeds, any(src[0] == "l" for src in e["leaves"])
        if first and second:
            raise Unplaceable("an element of the second level feeds another one")
        slots.append(range(st.first) if first else range(st.first, st.n) if second else range(st.n))
    for i in range(n):
        clauses += CardEnc.equals([at(i, s) for s in slots[i]], 1, vpool=ids).clauses
    for s in range(st.n):
        here = [at(i, s) for i in range(n) if s in slots[i]]
        if len(here) > 1:
            clauses += CardEnc.atmost(here, 1, vpool=ids).clauses
    # hard counters: which one takes which position
    m = len(mapping["counters"])
    if m > st.cnt:
        raise Unplaceable(f"{m} counters in {st.cnt}")
    cat = lambda c, p: ids.id(("cat", c, p))
    for c in range(m):
        clauses += CardEnc.equals([cat(c, p) for p in range(st.cnt)], 1, vpool=ids).clauses
    for p in range(st.cnt):
        clauses += [[-cat(a, p), -cat(b, p)] for a in range(m) for b in range(a)]
    enables = sum(w[0] == "ce" for w, _ in mapping["controls"])
    gat = lambda g, p: ids.id(("gat", g, p))
    for g in range(enables):
        clauses += CardEnc.equals([gat(g, p) for p in range(st.ce)], 1, vpool=ids).clauses
    for p in range(st.ce):
        clauses += [[-gat(a, p), -gat(b, p)] for a in range(enables) for b in range(a)]

    def reach(condition, src, visible):
        """If the condition holds, the source must be in a position that is visible."""
        kind, v = src
        if kind == "x":
            if v not in visible:
                clauses.append(condition)
        elif kind == "c":
            clauses.append(condition + [cat(v // 5, p) for p in range(st.cnt) if st.source("c", 5 * p + v % 5) in visible])
        else:
            clauses.append(condition + [at(v, t) for t in slots[v] if st.source(kind, t) in visible])

    sets = [[frozenset(row) for row in rows] for rows in st.crossbar]
    for i, e in enumerate(elements):
        for j, src in enumerate(e["leaves"]):
            clauses += CardEnc.equals([pin(i, j, x) for x in range(k)], 1, vpool=ids, encoding=0).clauses
            for x in range(k):
                clauses += [[-pin(i, j, x), -pin(i, j2, x)] for j2 in range(j)]
                for s in slots[i]:
                    reach([-pin(i, j, x), -at(i, s)], src, sets[s][x])
    for j, (e, kind, _) in mapping["outputs"].items():
        if j not in st.outputs:
            raise Unplaceable("more lines than the block has")
        if kind == "x":                             # straight from the line unit
            continue
        clauses.append([at(e, s) for s in st.taps[j] if s in slots[e]])
    for what, (src, _) in mapping["controls"]:
        if src is None:
            continue
        if what[0] == "cnt":
            for p in range(st.cnt):
                reach([-cat(what[1], p)], src, set(st.control_sources[2 * p + (what[2] == "clr")]))
        else:
            for p in range(st.ce):
                reach([-gat(what[1], p)], src, set(st.control_sources[2 * st.cnt + p]))
    start = time.time()
    with Solver(name="cadical153" if seconds is None else "glucose4", bootstrap_with=clauses) as solver:
        if seconds is None:
            ok = solver.solve()
        else:                                       # the solver runs in short steps, so the limit needs no thread
            ok = None
            while ok is None and time.time() - start < seconds:
                solver.conf_budget(20000)
                ok = solver.solve_limited()
        if ok is None:
            raise TimedOut(f"no answer in {seconds} s")
        if not ok:
            raise Unplaceable("proved: no placement exists")
        on = set(v for v in solver.get_model() if v > 0)
    return {"slot": [next(s for s in slots[i] if at(i, s) in on) for i in range(n)],
            "pins": [[next(x for x in range(k) if pin(i, j, x) in on) for j in range(len(e["leaves"]))] for i, e in enumerate(elements)],
            "counter": [next(p for p in range(st.cnt) if cat(c, p) in on) for c in range(m)],
            "group": [next(p for p in range(st.ce) if gat(g, p) in on) for g in range(enables)]}


def configuration(mapping, where, st):
    """The configuration as one integer. Bit 0 is bit 0 of word 0."""
    config, at = 0, st.layout

    def number(src):
        kind, v = src
        if kind == "c":
            return st.source("c", 5 * where["counter"][v // 5] + v % 5)
        return v if kind == "x" else st.source(kind, where["slot"][v])
    comb = {e for e, kind, _ in mapping["outputs"].values() if kind == "l"}
    if not st.dual:                                 # one signal per element: a LUT that is not registered shows its output
        comb |= {i for i, e in enumerate(mapping["elements"]) if not e["reg"]}
    for i, e in enumerate(mapping["elements"]):
        slot, pins, word = where["slot"][i], where["pins"][i], 0
        for address in range(1 << st.k):
            word |= (e["table"] >> sum((address >> p & 1) << j for j, p in enumerate(pins)) & 1) << address
        for j, src in enumerate(e["leaves"]):
            word |= st.crossbar[slot][pins[j]].index(number(src)) << ((1 << st.k) + pins[j] * st.sel)
        config |= word << at["element"][slot] | (i in comb) << (at["comb"] + slot)
        if e["group"] is not None:
            config |= (where["group"][e["group"]] + 1) << (at["ce"] + slot * st.ce_sel)
    for j, base in zip(st.outputs, at["out"]):
        if j in mapping["outputs"]:
            e, kind, inv = mapping["outputs"][j]
            tap = len(st.taps[j]) + st.direct(j).index(e) if kind == "x" else st.taps[j].index(where["slot"][e])
            config |= (tap + 1 | inv << st.out_sel(j)) << base
    for what, (src, inv) in mapping["controls"]:
        p = 2 * where["counter"][what[1]] + (what[2] == "clr") if what[0] == "cnt" else 2 * st.cnt + where["group"][what[1]]
        select = 0 if src is None else st.control_sources[p].index(number(src)) + 1
        config |= (select | inv << st.ctl_sel) << at["ctl"][p]
    for c, d in enumerate(mapping["counters"]):
        config |= (d["LIMIT"] | d["SAT"] << 4 | d["CLR_EN"] << 5) << at["cnt"][where["counter"][c]]
    assert not config & ~st.used
    return config
