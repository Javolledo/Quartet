#!/usr/bin/env python3
"""latch_paths.py <liberty> <output>: the same library with the latches as combinational cells, so that the
STA times D to Q and GATE to Q. latch_paths.tcl uses it; the tables of delays do not change."""
import re
import sys

LATCH = re.compile(r"^  cell \(sg13cmos5l_dl[hl]\w*\) \{$")

out, cell = [], None
for line in open(sys.argv[1]):
    if cell is None:
        if LATCH.match(line):
            cell = [line]
        else:
            out.append(line)
        continue
    cell.append(line)
    if line.rstrip() != "  }":
        continue
    text, cell = "".join(cell), None
    text, n = re.subn(r"^    latch ?\(.*?^    \}\n", "", text, flags=re.M | re.S)
    text = re.sub(r"^ *clock : true;\n", "", text, flags=re.M)
    text, m = re.subn(r"timing_type : (rising|falling)_edge;", "timing_type : combinational;", text)
    value = "(D*GATE)" if 'pin (GATE)' in text else "(D*!GATE_N)"
    text, k = re.subn(r'function : "IQ(N?)";', lambda f: f'function : "{"!" if f[1] else ""}{value}";', text)
    if not (n and m and k):
        sys.exit("latch_paths.py: this latch has another form: " + text.split("\n")[0])
    out.append(text)
open(sys.argv[2], "w").writelines(out)
