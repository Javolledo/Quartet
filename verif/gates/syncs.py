"""Step 4: the first flip-flop of each synchroniser, found in the netlist. Only these get their timing checks off.

A first flip-flop takes an input port into the clock: either its D is the port, or (reset) its D is a constant
and its asynchronous reset is the port. The pins are 8 of ui_in, 8 of uio_in, and rst_n: 17."""
import sys
from argparse import ArgumentParser
from pathlib import Path

from common import OUT, table
from netgraph import Netlist

PINS = [f"ui_in[{i}]" for i in range(8)] + [f"uio_in[{i}]" for i in range(8)]
EXPECTED = len(PINS) + 1


def find(net):
    """[(instance, port, instance of the second flip-flop or None)], and whatever else a port reaches."""
    firsts, other = [], []
    flops = net.of_kind(r"_df")
    for name in flops:
        data = net.source(net.pin(name, "D"))
        reset = net.source(net.pin(name, "RESET_B"))
        if data[0] == "port":
            firsts.append((name, data[1]))
        elif data == ("tie", 1) and reset == ("port", "rst_n"):
            firsts.append((name, "rst_n"))
    chains = []
    for name, port in firsts:
        loads = net.reached(net.pin(name, "Q"))
        alone = len(loads) == 1 and loads[0][1] == "D" and loads[0][0] in flops
        chains.append((name, port, loads[0][0] if alone else None))
    memo, first_names = {}, {f[0] for f in firsts}
    for name, (kind, pins) in net.cells.items():
        if "_df" in kind or "_dl" in kind or "RM_IHPSG" in kind:
            for pin, nets in pins.items():
                if pin == "Q" or pin == "A_DOUT" or (pin == "D" and name in first_names):
                    continue
                for n in nets:
                    ports = net.port_cone(n, memo) - {"clk"}
                    if ports and pin != "RESET_B":
                        other.append((name, pin, ",".join(sorted(ports))))
                    elif pin == "RESET_B" and "rst_n" in ports:
                        other.append((name, pin, "rst_n"))
    return chains, other


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("netlist", type=Path)
    parser.add_argument("--list", type=Path, default=OUT / "sync_first.txt")
    args = parser.parse_args()
    net = Netlist(args.netlist)
    chains, other = find(net)
    seconds = {second for _, _, second in chains}
    table(("first flip-flop", "pin", "second flip-flop"), [(a, b, c or "NONE") for a, b, c in sorted(chains, key=lambda c: c[1])])
    good = len(chains) == EXPECTED and sorted(c[1] for c in chains) == sorted(PINS + ["rst_n"]) and None not in seconds
    print(f"{len(chains)} cells to switch off, {EXPECTED} expected: {'ok' if good else 'FAIL'}")
    reset_second = [name for name, pin, _ in other if pin == "RESET_B" and name in seconds]
    reset_first = {c[0] for c in chains}
    rest = [o for o in other if not (o[1] == "RESET_B" and o[0] in seconds | reset_first)]
    print(f"second flip-flops with their reset straight from rst_n (checks left on): {len(reset_second)}")
    print(f"other state that an input pin reaches without a synchroniser: {len(rest)}")
    for item in rest[:20]:
        print("  ", *item)
    args.list.parent.mkdir(parents=True, exist_ok=True)
    args.list.write_text("".join(c[0] + "\n" for c in chains))
    return int(not good)


if __name__ == "__main__":
    sys.exit(main())
