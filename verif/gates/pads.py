"""Step 7, second part: the delay from the clock edge at the clk port to each output port, in each corner.

Static: from the clock of a flip-flop to the port, clock tree included, the shortest and the longest path by the
wires and cells of the SDF. 'Without the eFPGA' leaves out every path through a cell that a configuration latch of
the eFPGA selects. These are the ports of this design: what is outside it is not in the SDF."""
import re
import sys
from argparse import ArgumentParser

from common import table
import gate
from netgraph import Netlist
from paths import Delays, WHICH, pins_of, plain

PORTS = [f"{bus}[{i}]" for bus in ("uo_out", "uio_out", "uio_oe") for i in range(8)]


def selected_by_efpga(netlist):
    """The combinational cells with an input that comes straight from a latch of the eFPGA."""
    found = set()
    for name in netlist.of_kind(r"_dl[hl]"):
        for net in netlist.cells[name][1].get("Q", []):
            if ".u_fabric." in net:
                found |= {cell for cell, _ in netlist.reached(net) if not re.search(r"_df|_dl[hl]", netlist.cells[cell][0])}
    return found


def arrivals(netlist, delays, pick, cut):
    """{port: time from the clk port} over the paths that start at a flip-flop."""
    pins = {name: list(pins_of(netlist, name)) for name in netlist.cells}
    driver = {net: (name, pin) for name, cell in pins.items() for pin, net, out in cell if out}
    clock, data = {}, {}

    def clock_at(net, target):
        """Time of the clock edge at an input pin."""
        if net == "clk":
            return delays.wire.get(target, (None, 0.0))[1]
        name, pin = driver[net]
        if (name, pin) not in clock:
            arcs = delays.cell[plain(name), pin]
            clock[name, pin] = pick(clock_at(n, f"{plain(name)}.{p}") + arcs[p]
                                    for p, n, out in pins[name] if not out and p in arcs)
        return clock[name, pin] + delays.wire.get(target, (None, 0.0))[1]

    def at(net, target):
        """Time at an input pin, or None where no path from a flip-flop arrives."""
        if net not in driver:
            return None
        time = output(*driver[net])
        return None if time is None else time + delays.wire.get(target, (None, 0.0))[1]

    def output(name, pin):
        if (name, pin) not in data:
            data[name, pin] = None                            # cuts a loop
            kind = netlist.cells[name][0]
            arcs = delays.cell.get((plain(name), pin), {})
            if "_df" in kind:
                net = next(n for p, n, _ in pins[name] if p == "CLK")
                data[name, pin] = clock_at(net, f"{plain(name)}.CLK") + arcs["CLK"]
            elif not re.search(r"_dl[hl]|tie|RM_IHPSG", kind) and name not in cut:
                times = [at(n, f"{plain(name)}.{p}") for p, n, out in pins[name] if not out and p in arcs]
                used = [t + arcs[p] for t, p in zip(times, [p for p, _, out in pins[name] if not out and p in arcs])
                        if t is not None]
                data[name, pin] = pick(used) if used else None
        return data[name, pin]

    return {port: time for port in PORTS if (time := at(port, port)) is not None}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    args = parser.parse_args()
    layout = gate.Layout(args.layout)
    netlist = Netlist(layout.netlist)
    sys.setrecursionlimit(100000)
    efpga = selected_by_efpga(netlist)
    rows, each = [], {}
    for corner, which in WHICH.items():
        for name, cut in (("without the eFPGA", efpga), ("any path", set())):
            low, high = (arrivals(netlist, Delays(layout.sdf(corner), which, pick), pick, cut) for pick in (min, max))
            first, last = min(low, key=low.get), max(high, key=high.get)
            if not cut:
                for port in high:
                    each.setdefault(port, []).append(f"{low[port]:.3f} {high[port]:.3f}")
            rows.append((corner, name, f"{low[first]:.3f}", first, f"{high[last]:.3f}", last, len(high)))
    print(f"ns from the clock edge at clk to an output port ({len(efpga)} cells selected by the eFPGA)")
    table(("corner", "paths", "smallest", "port", "largest", "port", "ports"), rows)
    print("\nshortest and longest path to each port, ns")
    table(("port", *WHICH), [(port, *each[port]) for port in PORTS if port in each])
    return 0


if __name__ == "__main__":
    sys.exit(main())
