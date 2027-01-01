"""The setup paths of the netlist with the delays of one SDF: which flip-flops and memory pins miss a period.

A small static analysis, to name the paths that the analysis of the layout only counts. Longest path, largest of
rise and fall, one clock. Three sets of paths, each with its own worst slack:

  flip-flops     from a flip-flop or memory, with every configuration latch holding its value
  latch by GATE  from the flip-flop that opens a latch, through GATE of the latch, in the clock of a write
  latch by D     from the flip-flop that holds the data, through D of the open latch, in that same clock

The strobe of a configuration word and its data come from flip-flops that change at the same edge, the word is open
for that one clock and the data keeps its value one clock more (src/lu_regs.sv). So a write is a path of one clock
through the latch. Not looked at here: the data against the closing of the gate, which the simulation checks.

--plant NS adds NS to the latch where the worst path through GATE starts, in a copy of the SDF, and fails unless that
set gets NS worse and the set without latches stays as it was."""
import re
import sys
from argparse import ArgumentParser
from collections import Counter

from common import OUT, table
import gate
from netgraph import OUTPUTS, Netlist

WHICH = {"slow": 2, "typ": 1, "fast": 0}
SETS = ((None, "flip-flops"), ("GATE", "latch by GATE"), ("D", "latch by D"))


def plain(name):
    return name.replace("\\", "")


class Delays:
    def __init__(self, sdf_path, which, pick=max):
        self.cell, self.wire, self.setup = {}, {}, {}
        value = r"\((?:(-?[\d.]+):(-?[\d.]+):(-?[\d.]+))?\)"
        instance = None
        with open(sdf_path) as lines:
            for line in lines:
                line = line.strip()
                if line.startswith("(INSTANCE"):
                    instance = plain(line[len("(INSTANCE"):].strip().rstrip(")"))
                elif line.startswith("(INTERCONNECT"):
                    source, target, rest = line[len("(INTERCONNECT "):].split(" ", 2)
                    values = [float(m[which]) for m in re.findall(value, rest) if m[0]]
                    self.wire[plain(target)] = (plain(source), pick(values or [0.0]))
                elif "IOPATH" in line:
                    found = re.search(r"\(IOPATH (\S+) (\S+) (.*)", line)
                    values = [float(m[which]) for m in re.findall(value, found[3]) if m[0]]
                    key = instance, plain(found[2])
                    source = plain(found[1])
                    paths = self.cell.setdefault(key, {})
                    paths[source] = pick([pick(values or [0.0])] + ([paths[source]] if source in paths else []))
                elif line.startswith("(SETUP "):
                    data = re.search(r"([A-Z_]+(?:\\?\[\d+\\?\])?)\)?\)? \((?:COND \w+ )?\(?(?:posedge )?[A-Z_]*CLK", line)
                    number = re.findall(value, line)[-1]
                    if data:
                        key = instance, plain(data[1])
                        self.setup[key] = max(self.setup.get(key, -9e9), float(number[which]))


def pins_of(netlist, name):
    """(pin with its bit, net, is it an output) for every connection of a cell. A bus is written MSB first."""
    for pin, nets in netlist.cells[name][1].items():
        for i, net in enumerate(nets):
            yield (f"{pin}[{len(nets) - 1 - i}]" if len(nets) > 1 else pin), net, pin in OUTPUTS


def analyse(netlist, delays, period, through=None):
    """{(instance, pin): (slack, path)} of every setup check. path: [(instance, pin, arrival)] from its start.

    through: None for the paths that meet no open latch, "GATE" or "D" for those that pass one latch by that pin."""
    pins = {name: list(pins_of(netlist, name)) for name in netlist.cells}
    driver = {net: (name, pin) for name, cell in pins.items() for pin, net, out in cell if out}
    memo = {}

    def wire(target, net, latched):
        """Arrival at an input pin from the driver of its net: (time, (driver, latched) or None)."""
        source = driver.get(net)
        delay = delays.wire.get(target, (None, 0.0))[1]
        if not source:
            return (delay if net == "clk" and not latched else None), None
        found = arrival(*source, latched)
        return (None, None) if found[0] is None else (found[0] + delay, (source, latched))

    def arrival(name, pin, latched):
        """(time at an output pin after the clock edge at the port, (the input pin that sets it, what drives that)).
        latched: only the paths that have already passed a latch."""
        key = name, pin, latched
        if key not in memo:
            memo[key] = (None, None)                      # cuts a loop
            kind = netlist.cells[name][0]
            arcs = delays.cell.get((plain(name), pin), {})
            latch = bool(re.search(r"_dl[hl]", kind))
            sequential = "_df" in kind or "RM_IHPSG" in kind
            best = (None, None)
            if latch or sequential:
                # One latch is open at a time for a path: what comes into it has not passed another one.
                wanted = latched if latch else not latched
            else:
                wanted = "tie" not in kind
            if wanted:
                for source, net, out in pins[name]:
                    delay = arcs.get(source)
                    if out or delay is None or (sequential and not source.endswith("CLK")) or (latch and source != through):
                        continue
                    time, before = wire(f"{plain(name)}.{source}", net, latched and not latch)
                    if time is not None and (best[0] is None or time + delay > best[0]):
                        best = time + delay, (source, before)
            memo[key] = best
        return memo[key]

    def clock_at(name):
        source, net = next((p, n) for p, n, _ in pins[name] if p in ("CLK", "A_CLK"))
        return wire(f"{plain(name)}.{source}", net, False)[0]

    result = {}
    for name in netlist.of_kind(r"_df|RM_IHPSG"):
        capture = clock_at(name)
        for pin, net, out in pins[name]:
            limit = delays.setup.get((plain(name), pin))
            if out or limit is None:
                continue
            time, source = wire(f"{plain(name)}.{pin}", net, through is not None)
            if time is None:
                continue
            path = [(name, pin, time)]
            while source:
                node, latched = source
                at, step = arrival(*node, latched)
                path.append((*node, at))
                if "_df" in netlist.cells[node[0]][0] or "RM_IHPSG" in netlist.cells[node[0]][0] or step is None:
                    break
                source = step[1]
            start = netlist.cells[path[-1][0]][0]
            if len(path) > 1 and ("_df" in start or "RM_IHPSG" in start):
                result[name, pin] = period + capture - limit - time, path[::-1]
    return result


def every_set(netlist, delays, period):
    """{name of the set: analyse()} for the three sets."""
    return {name: analyse(netlist, delays, period, through) for through, name in SETS}


def worst_of(found):
    return min(slack for slack, _ in found.values())


def block(name):
    """The part of the design that an instance name belongs to, where the name still says it."""
    found = re.findall(r"u_\w+", plain(name))
    return ".".join(found[-2:]) if found else "(flattened logic)"


def state_of(netlist, name):
    """The name of the register bit, from the net on Q: flip-flops lose their names, their nets mostly keep them."""
    if "RM_IHPSG" in netlist.cells[name][0]:
        return plain(name)
    for net in netlist.cells[name][1].get("Q", []):
        return plain(net)
    return plain(name)


def show(netlist, slack, path):
    table(("ns", "cell", "pin", "block or register"),
          [(f"{t:.3f}", netlist.cells[n][0].replace("sg13cmos5l_", ""), p,
            state_of(netlist, n) if "_df" in netlist.cells[n][0] else
            plain(n) if "_dl" in netlist.cells[n][0].replace("dlygate", "") else block(n)) for n, p, t in path])


def latch_of(netlist, path):
    return next(n for n, _, _ in path if re.search(r"_dl[hl]", netlist.cells[n][0]))


def planted(sdf, latch, ns):
    """A copy of the SDF where the delays from D and GATE of one latch are ns longer."""
    out, inside, count = [], False, 0
    for line in sdf.read_text().splitlines(keepends=True):
        if line.strip().startswith("(INSTANCE"):
            inside = plain(line.strip()[len("(INSTANCE"):].strip().rstrip(")")) == plain(latch)
        found = re.match(r"(\s*\(IOPATH (?:D|GATE) Q )(.*)", line, re.S) if inside else None
        if found:
            line = found[1] + re.sub(r"-?\d+\.\d+", lambda v: f"{float(v[0]) + ns:.3f}", found[2])
            count += 1
        out.append(line)
    if count != 2:
        raise SystemExit(f"{count} delays of {latch} changed in the SDF, expected 2")
    path = OUT / "gates/sdf/plant-latch.sdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(out))
    return path


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--corner", choices=list(gate.CORNERS), default="slow")
    parser.add_argument("--period", type=float, default=16.6, help="ns")
    parser.add_argument("--plant", type=float, metavar="NS", help="show that a slower latch is seen")
    args = parser.parse_args()
    layout = gate.Layout(args.layout)
    netlist = Netlist(layout.netlist)
    sys.setrecursionlimit(100000)
    sdf, which = layout.sdf(args.corner), WHICH[args.corner]
    sets = every_set(netlist, Delays(sdf, which), args.period)
    print(f"{args.corner}, period {args.period} ns")
    table(("paths", "setup endpoints", "late", "worst slack ns", "shortest period ns"),
          [(name, len(f), sum(s < 0 for s, _ in f.values()), f"{worst_of(f):.3f}", f"{args.period - worst_of(f):.3f}")
           for name, f in sets.items()])
    found = {}
    for one in sets.values():
        for key, value in one.items():
            if key not in found or value[0] < found[key][0]:
                found[key] = value
    late = [(key, path) for key, (s, path) in found.items() if s < 0]
    if late:
        ends = Counter((state_of(netlist, key[0]).split("[")[0], key[1].split("[")[0]) for key, _ in late)
        table(("late endpoints", "register or memory", "pin"), [(n, *k) for k, n in ends.most_common()])
        starts = Counter(state_of(netlist, path[0][0]).split("[")[0] for _, path in late)
        table(("late endpoints", "their path starts at"), [(n, k) for k, n in starts.most_common()])
    for name, one in sets.items():
        slack, path = min(one.values(), key=lambda v: v[0])
        print(f"worst path, {name}, {slack:.3f} ns:")
        show(netlist, slack, path)
    if args.plant is None:
        return 0
    slack, path = min(sets["latch by GATE"].values(), key=lambda v: v[0])
    latch = latch_of(netlist, path)
    changed = every_set(netlist, Delays(planted(sdf, latch, args.plant), which), args.period)
    print(f"planted: {args.plant} ns more in {plain(latch)}")
    table(("paths", "worst slack before", "after"),
          [(name, f"{worst_of(sets[name]):.3f}", f"{worst_of(changed[name]):.3f}") for name in sets])
    seen = (abs(worst_of(sets["latch by GATE"]) - args.plant - worst_of(changed["latch by GATE"])) < 0.002
            and worst_of(sets["flip-flops"]) == worst_of(changed["flip-flops"]))
    print("the slower latch is seen" if seen else "NOT SEEN")
    return int(not seen)


if __name__ == "__main__":
    sys.exit(main())
