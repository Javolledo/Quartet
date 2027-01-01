"""The setup paths of the netlist with the delays of one SDF: which flip-flops and memory pins miss a period.

A small static analysis, to name the paths that the analysis of the layout only counts. Longest path, largest of
rise and fall, one clock. Latches are taken as constants (the configuration of the eFPGA does not move while it
runs), so a path that goes through an open latch is not seen."""
import re
import sys
from argparse import ArgumentParser
from collections import Counter

from common import table
import gate
from netgraph import OUTPUTS, Netlist

WHICH = {"slow": 2, "typ": 1, "fast": 0}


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


def analyse(netlist, delays, period):
    """{(instance, pin): (slack, path)} of every setup check. path: [(instance, pin, arrival)] from its start."""
    pins = {name: list(pins_of(netlist, name)) for name in netlist.cells}
    driver = {net: (name, pin) for name, cell in pins.items() for pin, net, out in cell if out}
    memo = {}

    def wire(target, net):
        """Arrival at an input pin from the driver of its net: (time, from a launching element or None, chain)."""
        source = driver.get(net)
        delay = delays.wire.get(target, (None, 0.0))[1]
        if not source:
            return (delay if net == "clk" else None), None
        found = arrival(*source)
        return (None, None) if found[0] is None else (found[0] + delay, source)

    def arrival(name, pin):
        """(time at an output pin after the clock edge at the port, the input pin that sets it)."""
        key = name, pin
        if key not in memo:
            memo[key] = (None, None)                      # cuts a loop
            kind = netlist.cells[name][0]
            best = (None, None)
            if not re.search(r"_dl[hl]|tie", kind):
                arcs = delays.cell.get((plain(name), pin), {})
                sequential = "_df" in kind or "RM_IHPSG" in kind
                for source, net, out in pins[name]:
                    delay = arcs.get(source)
                    if out or delay is None or (sequential and not source.endswith("CLK")):
                        continue
                    time, before = wire(f"{plain(name)}.{source}", net)
                    if time is not None and (best[0] is None or time + delay > best[0]):
                        best = time + delay, (source, before)
            memo[key] = best
        return memo[key]

    def clock_at(name):
        source, net = next((p, n) for p, n, _ in pins[name] if p in ("CLK", "A_CLK"))
        return wire(f"{plain(name)}.{source}", net)[0]

    def launched(name):
        """Does the value start at a flip-flop or memory? A constant or a latch does not."""
        return "_df" in netlist.cells[name][0] or "RM_IHPSG" in netlist.cells[name][0]

    result = {}
    for name in netlist.of_kind(r"_df|RM_IHPSG"):
        capture = clock_at(name)
        for pin, net, out in pins[name]:
            limit = delays.setup.get((plain(name), pin))
            if out or limit is None:
                continue
            time, source = wire(f"{plain(name)}.{pin}", net)
            if time is None:
                continue
            path = [(name, pin, time)]
            while source:
                at, step = arrival(*source)
                path.append((*source, at))
                if launched(source[0]) or step is None:
                    break
                source = step[1]
            if path[-1][0] != name or len(path) > 1:
                if launched(path[-1][0]):
                    result[name, pin] = period + capture - limit - time, path[::-1]
    return result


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


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--corner", choices=list(gate.CORNERS), default="slow")
    parser.add_argument("--period", type=float, default=16.6, help="ns")
    args = parser.parse_args()
    layout = gate.Layout(args.layout)
    netlist = Netlist(layout.netlist)
    found = analyse(netlist, Delays(layout.sdf(args.corner), WHICH[args.corner]), args.period)
    late = sorted((s, key, path) for key, (s, path) in found.items() if s < 0)
    worst = min(s for s, _ in found.values())
    print(f"{args.corner}, period {args.period} ns: {len(found)} setup endpoints, {len(late)} late, "
          f"worst slack {worst:.3f} ns (shortest period {args.period - worst:.3f} ns)")
    ends = Counter((state_of(netlist, key[0]).split("[")[0], key[1].split("[")[0]) for _, key, _ in late)
    table(("late endpoints", "register or memory", "pin"), [(n, *k) for k, n in ends.most_common()])
    starts = Counter(state_of(netlist, path[0][0]).split("[")[0] for _, _, path in late)
    table(("late endpoints", "their path starts at"), [(n, k) for k, n in starts.most_common()])
    if late:
        slack, key, path = late[0]
        print(f"worst path, {slack:.3f} ns:")
        table(("ns", "cell", "pin", "block or register"),
              [(f"{t:.3f}", netlist.cells[n][0].replace("sg13cmos5l_", ""), p,
                state_of(netlist, n) if "_df" in netlist.cells[n][0] else block(n)) for n, p, t in path])
    return 0


if __name__ == "__main__":
    sys.exit(main())
