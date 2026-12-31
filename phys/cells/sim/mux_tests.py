"""Test benches for the 16:1 multiplexer. Each function returns one ngspice deck."""
import re
from common import header
from cells import mos, extracted

CY = 3e-15        # wire on the multiplexer output, on top of the input of the buffer that restores it


def mux(path):
    """A netlist of qf_mux16 (schematic or extracted) behind fixed pins: mux16 i0..i15 s0..s3 y vdd vss."""
    txt = open(path).read()
    m = re.search(r"^\.subckt (\w+) ((?:.*\n\+)*.*)$", txt, re.M)
    pins = m.group(2).replace("\n+", " ").split()
    order = " ".join(f"i{k}" for k in range(16)) + " s0 s1 s2 s3 y vdd vss"
    tie = {"s1a": "s1", "s1b": "s1"}            # the two select pins of the split level take the same signal
    return txt + f".subckt mux16 {order}\nXi {' '.join(tie.get(p.lower(), p.lower()) for p in pins)} {m.group(1)}\n.ends\n"


def lib_mux16():
    """The same function with library cells: four mux4_1 and a fifth one. 190.5 um2."""
    s = f".subckt mux16 {' '.join(f'i{k}' for k in range(16))} s0 s1 s2 s3 y vdd vss\n"
    for g in range(4):
        s += f"Xm{g} n{g} i{4 * g} i{4 * g + 1} i{4 * g + 2} i{4 * g + 3} s0 s1 vdd vss sg13cmos5l_mux4_1\n"
    return s + "Xm4 y n0 n1 n2 n3 s2 s3 vdd vss sg13cmos5l_mux4_1\n.ends\n"


def _sel(k, vdd="{vdd}"):
    return "".join(f"vs{b} s{b} 0 {vdd if (k >> b) & 1 else 0}\n" for b in range(4))


def _inst():
    return f"Xm {' '.join(f'i{k}' for k in range(16))} s0 s1 s2 s3 y vdd vss mux16\n"


def data_delay(sub, corner, temp, vdd, k):
    """Input k selected and driven by a buf_1; the others sit at alternating rails. The output goes to a buf_1.
    Delays from the multiplexer pin to its output Y and on to the output of the buffer, both edges."""
    s = header(corner, temp, vdd) + sub + _sel(k)
    s += "vin d 0 pulse(0 {vdd} 1n 0.1n 0.1n 4.9n 10n)\n" + f"Xd i{k} d vdd vss sg13cmos5l_buf_1\n"
    s += "".join(f"vi{j} i{j} 0 {'{vdd}' if j % 2 else 0}\n" for j in range(16) if j != k)
    s += _inst() + f"cy y 0 {CY}\nXo z y vdd vss sg13cmos5l_buf_1\ncz z 0 5f\n"
    h = vdd / 2
    s += ".control\ntran 5p 11n\n"
    s += f"meas tran tyr trig v(i{k}) val={h} rise=1 targ v(y) val={h} rise=1\n"
    s += f"meas tran tyf trig v(i{k}) val={h} fall=1 targ v(y) val={h} fall=1\n"
    s += f"meas tran tzr trig v(i{k}) val={h} rise=1 targ v(z) val={h} rise=1\n"
    s += f"meas tran tzf trig v(i{k}) val={h} fall=1 targ v(z) val={h} fall=1\n"
    s += f"meas tran sr trig v(y) val={0.1 * vdd} rise=1 targ v(y) val={0.9 * vdd} rise=1\n"
    s += f"meas tran sf trig v(y) val={0.9 * vdd} fall=1 targ v(y) val={0.1 * vdd} fall=1\n"
    s += "meas tran yhi find v(y) at=5.9n\nmeas tran ylo find v(y) at=10.9n\n.endc\n.end\n"
    return s


def select_delay(sub, corner, temp, vdd, b):
    """Select bit b driven by a buf_1 and toggling, with different values on the two inputs it chooses between:
    this is how the multiplexer works as the look-up table. Delay from the select pin to the buffered output."""
    s = header(corner, temp, vdd) + sub
    s += "".join(f"vs{j} s{j} 0 0\n" for j in range(4) if j != b)
    s += "vin d 0 pulse(0 {vdd} 1n 0.1n 0.1n 4.9n 10n)\n" + f"Xd s{b} d vdd vss sg13cmos5l_buf_1\n"
    s += "".join(f"vi{j} i{j} 0 {'{vdd}' if j == (1 << b) else 0}\n" for j in range(16))
    s += _inst() + f"cy y 0 {CY}\nXo z y vdd vss sg13cmos5l_buf_1\ncz z 0 5f\n"
    h = vdd / 2
    s += ".control\ntran 5p 11n\n"
    s += f"meas tran tzr trig v(s{b}) val={h} rise=1 targ v(z) val={h} rise=1\n"
    s += f"meas tran tzf trig v(s{b}) val={h} fall=1 targ v(z) val={h} fall=1\n.endc\n.end\n"
    return s


def static(sub, corner, temp, vdd, k, value):
    """DC: input k selected and at 'value', all the others at the opposite rail. The output must sit at the
    rail and the supply of the buffer that reads it must carry leakage only."""
    s = header(corner, temp, vdd) + sub + _sel(k)
    s += "".join(f"vi{j} i{j} 0 {'{vdd}' if (j == k) == bool(value) else 0}\n" for j in range(16))
    s += _inst() + "vb vddb vdd 0\nXo z y vddb vss sg13cmos5l_buf_1\n"
    s += ".control\nop\nlet ibuf=abs(i(vb))\nlet itot=abs(i(vvdd))\nlet vy=v(y)\nprint ibuf itot vy\n.endc\n.end\n"
    return s


def nmos_pass(corner, temp, vdd, keeper):
    """What the cheap alternative does: four NMOS pass transistors in series (a 16:1 tree of them) into an
    inverter, with or without a weak PMOS keeper. Level reached and current of the inverter after 20 ns."""
    s = header(corner, temp, vdd)
    s += "vin n0 0 pwl(0 0 1n 0 1.1n {vdd})\n"
    for i in range(4):
        s += mos(f"p{i}", "n", f"n{i}", "vdd", f"n{i + 1}", "vss", 0.3)
        s += mos(f"o{i}", "n", f"n{i + 1}", "vss", "vss", "vss", 0.3)          # the sibling branch, off
    s += f"cy n4 0 {CY}\nvb vddb vdd 0\nXo z n4 vddb vss sg13cmos5l_inv_1\ncz z 0 5f\n"
    if keeper:
        s += mos("k", "p", "n4", "z", "vdd", "vdd", 0.15, 0.40)
    s += ".ic v(n4)=0 v(z)={vdd}\n"
    s += ".control\ntran 10p 21n uic\nmeas tran vy find v(n4) at=20.9n\nmeas tran vz find v(z) at=20.9n\n"
    s += "meas tran ibuf find i(vb) at=20.9n\n.endc\n.end\n"
    return s


def kickback(muxsub, bitpath, corner, temp, vdd, state, drive="ideal"):
    """One extracted configuration bit drives the select of the first level (16 gates and the inverter).
    All 16 inputs switch together, rail to rail: from ideal sources with 50 ps edges, or each from its own
    buf_4. Largest excursion of Q and of X, and their values at the end."""
    s = header(corner, temp, vdd, stdcell=drive != "ideal") + muxsub + extracted(bitpath, name="bit")
    s += "vwl wl 0 0\nvwlb wlb 0 {vdd}\nvbl bl 0 0\n"
    s += "Xb bl 0 wl wlb x s0 vdd vss x s0 bit\n"
    s += "vs1 s1 0 0\nvs2 s2 0 {vdd}\nvs3 s3 0 0\n"
    s += "vin d 0 pulse(0 {vdd} 1n 50p 50p 2n 4n)\n"
    s += "".join(f"ei{j} i{j} 0 d 0 1\n" if drive == "ideal" else f"Xd{j} i{j} d vdd vss sg13cmos5l_buf_4\n" for j in range(16))
    s += _inst() + f"cy y 0 {CY}\n"
    s += f".ic v(x)={{{state}*vdd}} v(s0)={{{1 - state}*vdd}}\n"
    s += ".control\ntran 2p 10n uic\n"
    for n, k in (("x", "x"), ("s0", "q")):
        s += f"meas tran {k}max max v({n}) from=0.5n to=10n\nmeas tran {k}min min v({n}) from=0.5n to=10n\n"
        s += f"meas tran {k}end find v({n}) at=8.9n\n"
    return s + ".endc\n.end\n"


def lut_read(muxsub, bitpath, corner, temp, vdd, table=0x6996):
    """The look-up table as it will be built: 16 extracted bits on the inputs of the extracted multiplexer,
    the four selects counting through all 16 addresses from buffers. Checks the output at every address and
    the largest excursion of every storage node. Bit i holds table[i] at Q, so X holds the inverse."""
    s = header(corner, temp, vdd) + muxsub + extracted(bitpath, name="bit")
    s += "vwl wl 0 0\nvwlb wlb 0 {vdd}\nvbl bl 0 0\n"
    ic = ".ic"
    for i in range(16):
        b = (table >> i) & 1
        s += f"Xb{i} bl 0 wl wlb x{i} i{i} vdd vss x{i} i{i} bit\n"
        ic += f" v(x{i})={{{1 - b}*vdd}} v(i{i})={{{b}*vdd}}"
    T = 3e-9
    for b in range(4):
        s += f"vd{b} d{b} 0 pulse(0 {{vdd}} {T * (1 << b)} 0.1n 0.1n {T * (1 << b) - 1e-10} {2 * T * (1 << b)})\n"
        s += f"Xd{b} s{b} d{b} vdd vss sg13cmos5l_buf_1\n"
    s += _inst() + f"cy y 0 {CY}\nXo z y vdd vss sg13cmos5l_buf_1\ncz z 0 5f\n" + ic + "\n"
    s += f".control\ntran 5p {16 * T} uic\n"
    for a in range(16):
        s += f"meas tran z{a} find v(z) at={(a + 0.95) * T}\n"
    for i in range(16):
        s += f"meas tran xmax{i} max v(x{i}) from=0.5n to={16 * T}\nmeas tran xmin{i} min v(x{i}) from=0.5n to={16 * T}\n"
        s += f"meas tran qmax{i} max v(i{i}) from=0.5n to={16 * T}\nmeas tran qmin{i} min v(i{i}) from=0.5n to={16 * T}\n"
        s += f"meas tran xend{i} find v(x{i}) at={15.95 * T}\n"
    return s + ".endc\n.end\n"
