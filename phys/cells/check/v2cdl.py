"""Turn the gate-level netlist of a placed and routed block (Verilog with power pins, as LibreLane writes it
in final/pnl) into a CDL netlist for a transistor-level LVS of the whole block.

The cell definitions come from the CDL files given; this script only writes the top level, with the pins of
every instance in the order of its .SUBCKT line.
Usage: python3 v2cdl.py <netlist.v> <top> <out.cdl> <cells.cdl> ...
"""
import re, sys

src, top, out, cdls = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
pins, body = {}, []
for f in cdls:
    txt = re.sub(r"\n\+", " ", open(f).read())
    body.append(txt)
    for m in re.finditer(r"^\.SUBCKT\s+(\S+)\s+(.*)$", txt, re.M | re.I):
        pins[m.group(1)] = m.group(2).split()

v = re.sub(r"//.*", "", open(src).read())
v = v[v.index("module " + top):]
head, rest = v.split(";", 1)
name = lambda n: n.strip().lstrip("\\").strip()
ports, lines, nc = [], [], 0
for st in rest.split(";"):
    st = st.strip()
    m = re.match(r"(input|output|inout)\s*(\[(\d+):(\d+)\])?\s*(.+)$", st, re.S)
    if m:
        for p in m.group(5).split(","):
            p = name(p)
            if m.group(2):
                hi, lo = int(m.group(3)), int(m.group(4))
                ports += [f"{p}[{i}]" for i in range(min(hi, lo), max(hi, lo) + 1)]
            else:
                ports.append(p)
        continue
    if not st or st.startswith(("wire", "endmodule")):
        continue
    assert not st.startswith("assign"), "assign statements are not handled: " + st[:60]
    m = re.match(r"(\S+)\s+(\\\S+\s|\S+?)\s*\((.*)\)$", st, re.S)
    assert m, "cannot read: " + st[:80]
    cell, conns = m.group(1), dict((p, name(n)) for p, n in re.findall(r"\.(\w+)\s*\(([^)]*)\)", m.group(3)))
    assert cell in pins, "no .SUBCKT for " + cell
    nets = []
    for p in pins[cell]:
        n = conns.get(p, "")
        if not n:
            nc += 1
            n = f"unconnected_{nc}"
        nets.append(n)
    lines.append(f"X{len(lines)} {' '.join(nets)} {cell}")
with open(out, "w") as f:
    f.write("\n".join(body) + f"\n.SUBCKT {top} {' '.join(ports)}\n" + "\n".join(lines) + "\n.ENDS\n")
print(f"{out}: {len(lines)} instances, {len(ports)} ports, {nc} unconnected pins")
