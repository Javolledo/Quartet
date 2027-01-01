"""Planted errors for equal.py --broken: one change in the netlist at a time, and the whole comparison again."""
import json
import random
import re
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from equal import MACRO, Comparison, Module, Unusable, states


def plant(draw, gates, cells):
    """Changes one thing of the netlist in its JSON. Returns what it did, and a function that undoes it."""
    plain = {n: "sg13cmos5l_buf" if "dlygate" in n else re.sub(r"_\d+$", "", n) for n in cells}      # a delay is a buffer
    shape = lambda kind: tuple(sorted((p, x["direction"]) for p, x in cells[kind].ports.items()))
    used = [n for n, c in gates["cells"].items() if c["type"] in cells and "output" in c["port_directions"].values()]
    hold = {kind for kind, module in cells.items() if states(module)}
    holds = [n for n in used if gates["cells"][n]["type"] in hold]
    logic = [n for n in used if gates["cells"][n]["type"] not in hold
             and "input" in gates["cells"][n]["port_directions"].values()]
    memories = [n for n, c in gates["cells"].items() if c["type"].startswith(MACRO)]
    kind = draw.choice(["another cell", "two nets", "no inverter", "reset value", "clock", "reset", "pin at 0 or 1", "memory",
                        "rare case"])

    def pick(names, pins=None):
        while True:
            name = draw.choice(names)
            cell = gates["cells"][name]
            inputs = [p for p, d in cell["port_directions"].items() if d == "input"]
            pin = draw.choice([p for p in inputs if not pins or p in pins] or [None])
            if pin:
                return name, cell, pin, draw.randrange(len(cell["connections"][pin]))

    def net():
        cell = gates["cells"][draw.choice(used)]
        return next(cell["connections"][p][0] for p, d in cell["port_directions"].items() if d == "output")

    if kind in ("another cell", "no inverter", "reset value"):
        if kind == "another cell":
            while True:
                name = draw.choice(logic)
                old = gates["cells"][name]["type"]
                others = sorted(k for k in cells if shape(k) == shape(old) and plain[k] != plain[old] and "$" not in k)
                if others:
                    new = draw.choice(others)
                    break
        else:
            wanted = (lambda k: "_inv_" in k) if kind == "no inverter" else (lambda k: k + "$1" in cells)
            name = draw.choice([n for n in used if wanted(gates["cells"][n]["type"])])
            old = gates["cells"][name]["type"]
            new = "$wire" if kind == "no inverter" else old + "$1"
        gates["cells"][name]["type"] = new
        return f"{kind}: {name} {old} -> {new}", lambda: gates["cells"][name].update(type=old)
    if kind == "two nets":
        (a, one, p, i), (b, two, q, j) = pick(used), pick(used)
        while one["connections"][p][i] == two["connections"][q][j]:
            b, two, q, j = pick(used)
        x, y = one["connections"][p], two["connections"][q]
        x[i], y[j] = y[j], x[i]

        def undo():
            x[i], y[j] = y[j], x[i]
        return f"{kind}: {a}.{p} and {b}.{q}", undo
    if kind == "rare case":                      # wrong for one value of 32 registers: random values do not see it
        name, cell, pin, i = pick(holds, ("D",))
        tree, new = [gates["cells"][n]["connections"]["Q"][0] for n in draw.sample(holds, 32)], []
        wires, old, free = cell["connections"][pin], cell["connections"][pin][i], draw.getrandbits(60) | 1 << 60
        for gate, pins in [("and4", "ABCD")] * 10 + [("and2", "AB"), ("xor2", "AB")]:
            inputs, tree = (tree + [old])[:len(pins)] if gate == "xor2" else tree[:len(pins)], tree[len(pins):] + [free]
            new.append(f"rare_{len(new)}")
            gates["cells"][new[-1]] = {"type": f"sg13cmos5l_{gate}_1",
                                       "connections": {p: [b] for p, b in zip([*pins, "X"], [*inputs, free])},
                                       "port_directions": {**dict.fromkeys(pins, "input"), "X": "output"}}
            free += 1
        wires[i] = tree[-1]

        def undo():
            wires[i] = old
            for n in new:
                del gates["cells"][n]
        return f"{kind}: {name}.{pin}", undo
    places = {"clock": (holds, ("CLK", "GATE")), "reset": (holds, ("RESET_B",)), "pin at 0 or 1": (used, None),
              "memory": (memories, None)}
    name, cell, pin, i = pick(*places[kind])
    wires, old = cell["connections"][pin], cell["connections"][pin][i]
    wires[i] = draw.choice("01") if kind == "pin at 0 or 1" else net()

    def undo():
        wires[i] = old
    return f"{kind}: {name}.{pin}[{i}]", undo


def with_faults(cells):
    """The library, plus what planted errors need: each flip-flop with a 1 in reset, and a wire in place of an inverter."""
    more = {}
    for name, module in cells.items():
        if any(c["type"].startswith("$_DFF_") and c["type"].endswith("0_") for c in module["cells"].values()):
            copy = json.loads(json.dumps(module))
            for cell in copy["cells"].values():
                cell["type"] = re.sub(r"(\$_DFF_\w\w)0_", r"\g<1>1_", cell["type"])
            more[name + "$1"] = copy
    wire = json.loads(json.dumps(next(m for n, m in cells.items() if "_inv_1" in n and "_inv_16" not in n)))
    wire["cells"], wire["ports"]["Y"]["bits"] = {}, wire["ports"]["A"]["bits"]
    return cells | more | {"$wire": wire}


READ = []                                        # in each process: the two sides and the library


def prepare(path):
    rtl, gates, cells = json.loads(Path(path).read_text())
    READ.extend((Module(rtl), gates, {name: Module(m) for name, m in with_faults(cells).items()}))


def broken(seed):
    rtl, gates, cells = READ
    what, undo = plant(random.Random(seed), gates, cells)
    try:
        *_, outputs, bad = Comparison(rtl, Module(gates), cells).compare(quick=True)
        if not bad:
            return what, "equal", "proved: it changes nothing"
        where = [outputs[i][0] for i in bad]
        more = f" and {len(bad) - 1} more" * (len(bad) > 1)
        return what, "noticed" if any(bad.values()) else "NOT KNOWN", " of ".join(where[0]) + more
    except Unusable as error:
        return what, "noticed", str(error)
    finally:
        undo()


def planted(sides, first, count, jobs):
    with tempfile.TemporaryDirectory() as work:
        (Path(work) / "sides.json").write_text(json.dumps(sides))
        found = defaultdict(Counter)
        with ProcessPoolExecutor(jobs, initializer=prepare, initargs=(f"{work}/sides.json",)) as pool:
            for what, verdict, where in pool.map(broken, range(first, first + count)):
                found[what.split(":")[0]][verdict] += 1
                print(f"{verdict:9} {what}: {where}", flush=True)
    print()
    for kind, verdicts in sorted(found.items()):
        print(f"{kind:14} " + ", ".join(f"{n} {v}" for v, n in sorted(verdicts.items())))
    return int(any("NOT KNOWN" in v for v in found.values()))
