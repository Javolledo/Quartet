"""Transistor-level netlists of the candidate cells (pre-layout: drain and source areas from the model defaults),
and wrappers that give the extracted netlists of the drawn cells the same pins."""
import re

FINAL = dict(wn=0.3, wp=0.9, lfn=0.40, lfp=0.40, wfn=0.15, wfp=0.15)     # the sizes drawn in layout/bit.py

def mos(name, typ, d, g, s, b, w, l=0.13, mm=0):
    return f"X{name} {d} {g} {s} {b} sg13_lv_{typ}mos w={w}u l={l}u ng=1 m=1" + (" mm_ok=1" if mm else "") + "\n"


def bit(topology, wn=0.3, wp=0.3, lfn=0.13, lfp=0.13, wan=None, wap=None, wfn=None, wfp=None, mm=0, name="bit"):
    """Configuration bit. Pins: bl blb wl wlb x q vdd vss xg qg.
    x  : storage node on the bit-line side (holds the data as written)
    q  : output of the forward inverter (the inverse of x)
    xg, qg : gates of the forward and of the feedback inverter. Tie them to x and q, or put a
             noise source in between to measure the static noise margin.
    tg6 : transmission-gate access, one bit line, WL and WLB           (6 transistors)
    n5  : one NMOS access, one bit line                                 (5 transistors)
    n6  : classic SRAM, two NMOS accesses, BL and BLB                   (6 transistors)
    lfn, lfp : channel length of the feedback inverter (weakened so that the write wins)
    wfn, wfp : its widths, when they differ from the rest of the strip (the Activ has a neck under that gate)
    """
    wan = wan or wn; wap = wap or wp; wfn = wfn or wn; wfp = wfp or wp
    s = f".subckt {name} bl blb wl wlb x q vdd vss xg qg\n"
    s += mos("nf", "n", "q", "xg", "vss", "vss", wn, 0.13, mm) + mos("pf", "p", "q", "xg", "vdd", "vdd", wp, 0.13, mm)
    s += mos("nb", "n", "x", "qg", "vss", "vss", wfn, lfn, mm) + mos("pb", "p", "x", "qg", "vdd", "vdd", wfp, lfp, mm)
    s += mos("na", "n", "bl", "wl", "x", "vss", wan, 0.13, mm)
    if topology == "tg6":
        s += mos("pa", "p", "bl", "wlb", "x", "vdd", wap, 0.13, mm)
    elif topology == "n6":
        s += mos("na2", "n", "blb", "wl", "q", "vss", wan, 0.13, mm)
    elif topology != "n5":
        raise ValueError(topology)
    return s + ".ends\n"


def extracted(path, mm=0, name="bit"):
    """The Magic netlist of qf_cfgbit behind the pins of bit(). xg and qg stay open: no noise source fits inside."""
    txt = open(path).read()
    if mm:
        txt = re.sub(r"^(X\d+ .*sg13_lv_[np]mos .*)$", r"\1 mm_ok=1", txt, flags=re.M)
    cell, pins = re.search(r"^\.subckt (\w+) (.*)$", txt, re.M).groups()
    return txt + f".subckt {name} bl blb wl wlb x q vdd vss xg qg\nXi {pins.lower()} {cell}\n.ends\n"


def any_bit(top, mm=0, **kw):
    """top is a topology of bit(), or 'pex' with path=<extracted netlist>."""
    return extracted(kw["path"], mm) if top == "pex" else bit(top, mm=mm, **kw)
