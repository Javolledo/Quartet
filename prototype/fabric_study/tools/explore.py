#!/usr/bin/env python3
"""Compiles every function for many structures, measures each structure, and writes results/<set>.json and results/<set>.md.

Usage: LIB=<folder with the Liberty files> explore.py [set ...]        sets: see SETS. Without LIB there is no area and no delay
"""
import concurrent.futures
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compile as compiler
import mapper
import measure
import placer
import structure

CENTRE = {"n": 16, "first": 8, "w": 16, "outs": 7, "out2": 1, "cnt": 1, "ce": 1, "inv": "lines", "bypass": 1, "rule": 1}


def around(**change):
    """The recommended structure with some fields changed. A value of None leaves the field at its default."""
    return ",".join(f"{k}={v}" for k, v in {**CENTRE, **change}.items() if v is not None)


def free(**change):
    """The same with balanced random tables, for the points where the rule of the recommended one does not exist."""
    return around(rule=None, **change)


NO_HELPERS = {"cnt": 0, "ce": 0}
SETS = {
    # the block of the prototype, and the recommended one without each of its parts and with more of them
    "parts": ["fixed=1,pinq=0", around(), free(), around(cnt=0), around(ce=0), around(**NO_HELPERS), around(out2=0), around(inv="none"),
              around(bypass=0), around(pinq=0, bypass=0), free(dual=1), around(cnt=2), around(ce=2)],
    "size": [around(n=n, first=f) for n, f in ((12, 6), (14, 7), (15, 8), (16, 8), (18, 9), (20, 10), (24, 12))] + [free(n=32, first=16)]
            + [around(n=n, first=f, **NO_HELPERS) for n, f in ((16, 8), (18, 9), (20, 10), (24, 12))] + [free(n=32, first=16, **NO_HELPERS)],
    "levels": [free(n=n, first=f) for n, fs in ((14, (5, 7, 9)), (16, (4, 6, 8, 10, 12))) for f in fs],
    "crossbar": [free(w=w) for w in (8, 12, 14, 16, 24, 0)] + [free(n=20, first=10, w=w) for w in (12, 16, 24)],
    "outputs": [free(outs=o) for o in (2, 3, 5, 7, 16)] + [free(cw=c) for c in (8, 32)],
    "lut": [free(k=3, n=n, first=n // 2, w=w) for n, w in ((16, 16), (24, 24), (32, 0))]
           + [free(k=5, n=n, first=n // 2) for n in (12, 14, 16)] + [free(k=5, n=n, first=n // 2, **NO_HELPERS) for n in (14, 16, 20)],
}
SEEDS = (1, 2, 3)


def fit(job):
    """One function in many structures. Keeping the function in one process lets it reuse the mapping."""
    name, points = job
    out = []
    for text in points:
        for seed in SEEDS if "fixed" not in text and "rule" not in text else (1,):
            st = structure.parse(f"{text},seed={seed}")
            try:
                m, _ = compiler.compile_function(name, st, 4)
                out.append((text, seed, len(m["elements"]), ""))
            except (mapper.NoFit, placer.Unplaceable) as e:
                out.append((text, seed, None, str(e)))
            except placer.TimedOut:
                out.append((text, seed, None, "unknown"))
    return name, out


def size(text):
    st = structure.parse(text)
    logic, delay = measure.measure(st)
    return text, {"logic": logic, "delay": delay, **measure.areas(st, logic)}


def explore(name, pool):
    points = SETS[name]
    result = {p: {"bits": structure.parse(p).bits, "words": structure.parse(p).words, "fit": {}} for p in points}
    if os.environ.get("LIB"):
        sizes = [pool.submit(size, p) for p in points]
    else:
        sizes = []
    for f, rows in pool.map(fit, [(f, points) for f in compiler.functions()]):
        for text, seed, used, why in rows:
            result[text]["fit"].setdefault(str(seed), {})[f] = used if used else why
    for s in sizes:
        text, values = s.result()
        result[text].update(values)
    return result


def summary(point):
    """Functions that fit with every table, with at least one, and the ones that never do."""
    runs = list(point["fit"].values())
    names = sorted(runs[0])
    ok = {f: sum(isinstance(r[f], int) for r in runs) for f in names}
    return ([f for f in names if ok[f] == len(runs)], [f for f in names if 0 < ok[f] < len(runs)], [f for f in names if ok[f] == 0],
            sum(r[f] == "unknown" for r in runs for f in names))


def short(text):
    """Only what differs from the recommended structure."""
    fields = dict(f.split("=") for f in text.split(","))
    if "fixed" in fields:
        return "prototype"
    centre = {k: str(v) for k, v in CENTRE.items()}
    changes = " ".join(f"{k}={v}" for k, v in fields.items() if centre.get(k) != v)
    return changes + " (random tables)" * ("rule" not in fields) if changes or "rule" not in fields else "recommended"


def listed(names):
    return "-" if not names else f"{len(names)} functions" if len(names) > 11 else "`" + " ".join(names) + "`"


def table(result):
    lines = ["| Change | Fit always | Sometimes | Never | Bits | Delay, ns | Flip-flop, um2 | Latch, um2 | Own cell, um2 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for text, p in result.items():
        always, some, never, unknown = summary(p)
        area = [f"{p[k]:,.0f}" if k in p else "" for k in ("flip-flop", "latch", "own cell")]
        lines.append(f"| `{short(text)}` | {len(always)} of {len(always) + len(some) + len(never)} | {listed(some)} | {listed(never)}"
                     f"{f' ({unknown} without an answer)' if unknown else ''} | {p['bits']} | {p.get('delay', 0):.2f} | " + " | ".join(area) + " |")
    return "\n".join(lines) + "\n"


def main():
    names = sys.argv[1:] or list(SETS)
    folder = f"{compiler.HERE}/results"
    with concurrent.futures.ProcessPoolExecutor(5) as pool:
        for name in names:
            start = time.time()
            result = explore(name, pool)
            with open(f"{folder}/{name}.json", "w") as out:
                json.dump(result, out, indent=1)
            with open(f"{folder}/{name}.md", "w") as out:
                out.write(table(result))
            print(f"== {name}, {time.time() - start:.0f} s\n{table(result)}", flush=True)


if __name__ == "__main__":
    main()
