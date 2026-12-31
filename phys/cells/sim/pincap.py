"""Input capacitance of every kind of pin of the extracted cells, for the Liberty file.
A 1 ns ramp on the pin, everything else static; the charge taken from the source divided by the swing.
Usage: python3 pincap.py <extracted bit> <extracted mux>      (tt, 27 C, 1.2 V)"""
import sys
from common import header, run_many
from cells import extracted
import mux_tests as M

BIT, MUX = sys.argv[1:3]
V = 1.2


def deck(body, pin):
    s = header("tt", 27, V, stdcell=False) + body
    s += f"vp {pin} 0 pwl(0 0 1n 0 2n {V})\n.control\ntran 2p 4n\nmeas tran q integ i(vp) from=0.9n to=3.9n\n.endc\n.end\n"
    return s


def bit(pin, x):
    """x: the value stored. The word line is closed unless it is the pin under test."""
    src = dict(bl="vbl bl 0 0\n", wl="vwl wl 0 0\n", wlb=f"vwlb wlb 0 {V}\n")
    src.pop(pin)
    return deck(extracted(BIT) + "".join(src.values()) + f"Xb bl 0 wl wlb x q vdd vss x q bit\n.nodeset v(x)={x * V} v(q)={(1 - x) * V}\n", pin)


def mux(pin, sel):
    """sel: the address applied; the inputs that are not under test sit at 0."""
    body = M.mux(MUX) + M._inst() + "cy y 0 3f\n"
    body += "".join(f"vs{b} s{b} 0 {V if (sel >> b) & 1 else 0}\n" for b in range(4) if pin != f"s{b}")
    body += "".join(f"vi{j} i{j} 0 0\n" for j in range(16) if pin != f"i{j}")
    return deck(body, pin)


cases = [("qf_cfgbit BL  (word line closed)", bit("bl", 0)), ("qf_cfgbit WL", bit("wl", 0)), ("qf_cfgbit WLB", bit("wlb", 0)),
         ("qf_mux16 I0 selected, to Y + 3 fF", mux("i0", 0)), ("qf_mux16 I0 not selected", mux("i0", 15)),
         ("qf_mux16 I15 selected, to Y + 3 fF", mux("i15", 15)),
         ("qf_mux16 S0", mux("s0", 0)), ("qf_mux16 S1A + S1B", mux("s1", 0)), ("qf_mux16 S2", mux("s2", 0)), ("qf_mux16 S3", mux("s3", 0))]
for (name, _), r in zip(cases, run_many([d for _, d in cases])):
    print(f"{name:36s} {abs(r.get('q', float('nan'))) / V * 1e15:6.2f} fF")
