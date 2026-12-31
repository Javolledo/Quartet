"""Test benches for the configuration bit. Each function returns one ngspice deck."""
from common import header
from cells import any_bit as bit

CBL = 30e-15      # bit line: 35 cells and about 100 um of Metal2/Metal3
CSEL = 16e-15     # load on Q: the first-level select of qf_mux16, 16 fF (sim/pincap.py). X drives nothing.


def _drivers(n6):
    s = "Xdbl bl d vdd vss sg13cmos5l_buf_2\ncbl bl 0 {cbl}\n"
    s += ("Xdblb blb dn vdd vss sg13cmos5l_buf_2\ncblb blb 0 {cbl}\n" if n6 else "vblb blb 0 0\n")
    s += "Xdwl wl wli vdd vss sg13cmos5l_buf_2\ncwl wl 0 20f\nXdwlb wlb wlbi vdd vss sg13cmos5l_buf_2\ncwlb wlb 0 20f\n"
    return s


def write_tran(top, corner, temp, vdd, **kw):
    """Write 1, then 0, through real buffers. Times from the word line crossing 50 %."""
    s = header(corner, temp, vdd) + bit(top, **kw) + f".param cbl={CBL} half={{vdd/2}}\n" + _drivers(top == "n6")
    s += ("vd d 0 pwl(0 0 1n 0 1.1n {vdd} 10n {vdd} 10.1n 0)\n"
          "vdn dn 0 pwl(0 {vdd} 1n {vdd} 1.1n 0 10n 0 10.1n {vdd})\n"
          "vwl wli 0 pulse(0 {vdd} 3n 0.1n 0.1n 3.9n 10n)\n"
          "vwlb wlbi 0 pulse({vdd} 0 3n 0.1n 0.1n 3.9n 10n)\n"
          "Xc bl blb wl wlb x q vdd vss x q bit\n"
          f"cx x 0 1f\ncq q 0 {CSEL}\n"
          ".ic v(x)=0 v(q)={vdd}\n"
          ".control\ntran 5p 20n uic\n"
          f"meas tran tw1 trig v(wl) val={vdd / 2} rise=1 targ v(q) val={vdd / 2} fall=1\n"
          f"meas tran tw0 trig v(wl) val={vdd / 2} rise=2 targ v(q) val={vdd / 2} rise=1\n"
          "meas tran x1 find v(x) at=9.5n\nmeas tran q1 find v(q) at=9.5n\n"
          "meas tran x0 find v(x) at=19.5n\nmeas tran q0 find v(q) at=19.5n\n"
          ".endc\n.end\n")
    return s


def _mc_cells(top, n, mm, kw):
    return bit(top, mm=mm, **kw), "".join(
        f"Xc{i} bl blb wl wlb x{i} q{i} vdd vss xg{i} qg{i} bit\n" for i in range(n))


def write_dc(top, corner, temp, vdd, value, n=1, mm=0, seed=1, **kw):
    """Word line open, ideal bit line swept towards 'value'. The bit-line voltage at which each of the
    n cells flips is the write trip point: the driver must get the bit line beyond it."""
    sub, inst = _mc_cells(top, n, mm, kw)
    s = header(corner, temp, vdd, mm, seed, stdcell=False) + sub
    s += "vwl wl 0 {vdd}\nvwlb wlb 0 0\nvbl bl 0 0\neblb blb 0 vol='" + ("{vdd}-v(bl)" if top == "n6" else "0") + "'\n" + inst
    for i in range(n):
        s += f"vg{i} xg{i} x{i} 0\nvh{i} qg{i} q{i} 0\n"
    x0 = 0 if value else 1
    s += "".join(f".nodeset v(x{i})={{{x0}*vdd}} v(q{i})={{{1 - x0}*vdd}}\n" for i in range(n))
    a, b, st = ("0", "{vdd}", "2m") if value else ("{vdd}", "0", "-2m")
    s += ".control\n" + f"dc vbl {a} {b} {st}\n".replace("{vdd}", str(vdd))
    for i in range(n):
        s += f"meas dc trip{i} when v(q{i})={vdd / 2} {'fall' if value else 'rise'}=1\n"
    return s + ".endc\n.end\n"


def hold_snm(top, corner, temp, vdd, state, n=1, mm=0, seed=1, **kw):
    """Static noise margin in hold: the same DC noise, with opposite signs, in series with both gates.
    The noise that flips the cell is the margin. The bit line sits at the opposite value (worst leakage)."""
    sub, inst = _mc_cells(top, n, mm, kw)
    s = header(corner, temp, vdd, mm, seed, stdcell=False) + sub
    sg = 1 if state == 0 else -1          # state = value of x
    s += "vwl wl 0 0\nvwlb wlb 0 {vdd}\nvbl bl 0 {" + ("vdd" if state == 0 else "0") + "}\n"
    s += "vblb blb 0 {" + ("0" if state == 0 else "vdd") + "}\nvn nn 0 0\n" + inst
    for i in range(n):
        s += f"eg{i} xg{i} x{i} nn 0 {sg}\neh{i} q{i} qg{i} nn 0 {sg}\n"
    s += "".join(f".nodeset v(x{i})={{{state}*vdd}} v(q{i})={{{1 - state}*vdd}}\n" for i in range(n))
    s += ".control\ndc vn 0 0.7 1m\n"
    for i in range(n):
        s += f"meas dc snm{i} when v(q{i})={vdd / 2} {'fall' if state == 0 else 'rise'}=1\n"
    return s + ".endc\n.end\n"


def _wire_caps(n):
    """The wiring of the drawn cell on both nodes, about 1 fF each (out/qf_cfgbit.pex.spice). Without it the
    flip of a cell between ideal sources is so abrupt that ngspice gives up ("timestep too small")."""
    return "".join(f"cwx{i} x{i} 0 1f\ncwq{i} q{i} 0 1f\ncwxg{i} xg{i} 0 0.2f\ncwqg{i} qg{i} 0 0.2f\n" for i in range(n))


def write_ramp(top, corner, temp, vdd, value, n=1, mm=0, seed=1, tr=2e-6, **kw):
    """The trip point of write_dc for n cells at once, as a slow transient ramp of the bit line.
    A DC sweep cannot do it: the cells are bistable, and when the first one flips the solver may land
    all the others on their flipped solution too, which hides the spread. A transient keeps each on its own."""
    sub, inst = _mc_cells(top, n, mm, kw)
    a, b = (0, vdd) if value else (vdd, 0)
    s = header(corner, temp, vdd, mm, seed, stdcell=False) + sub
    s += f"vwl wl 0 {{vdd}}\nvwlb wlb 0 0\nvbl bl 0 pwl(0 {a} 10n {a} {10e-9 + tr} {b})\nvblb blb 0 0\n" + inst
    s += "".join(f"vg{i} xg{i} x{i} 0\nvh{i} qg{i} q{i} 0\n" for i in range(n)) + _wire_caps(n)
    s += ".ic " + " ".join(f"v(x{i})={a} v(q{i})={vdd - a}" for i in range(n)) + "\n"
    s += f".control\ntran {tr / 1000} {tr + 20e-9} uic\n"
    for i in range(n):
        s += f"meas tran trip{i} find v(bl) when v(q{i})={vdd / 2} {'fall' if value else 'rise'}=1\n"
    return s + ".endc\n.end\n"


def snm_ramp(top, corner, temp, vdd, state, n=1, mm=0, seed=1, tr=2e-6, **kw):
    """hold_snm for n cells at once, as a slow transient ramp of the noise source (see write_ramp)."""
    sub, inst = _mc_cells(top, n, mm, kw)
    sg = 1 if state == 0 else -1
    s = header(corner, temp, vdd, mm, seed, stdcell=False) + sub
    s += "vwl wl 0 0\nvwlb wlb 0 {vdd}\nvbl bl 0 {" + ("vdd" if state == 0 else "0") + "}\nvblb blb 0 0\n"
    s += f"vn nn 0 pwl(0 0 10n 0 {10e-9 + tr} 0.7)\n" + inst
    s += "".join(f"eg{i} xg{i} x{i} nn 0 {sg}\neh{i} q{i} qg{i} nn 0 {sg}\n" for i in range(n)) + _wire_caps(n)
    s += ".ic " + " ".join(f"v(x{i})={state * vdd} v(q{i})={(1 - state) * vdd}" for i in range(n)) + "\n"
    s += f".control\ntran {tr / 1000} {tr + 20e-9} uic\n"
    for i in range(n):
        s += f"meas tran snm{i} find v(nn) when v(q{i})={vdd / 2} {'fall' if state == 0 else 'rise'}=1\n"
    return s + ".endc\n.end\n"


def leakage(top, corner, temp, vdd, state, **kw):
    """Supply and bit-line current of one cell in hold, bit line at the opposite value."""
    s = header(corner, temp, vdd, stdcell=False) + bit(top, **kw)
    s += "vwl wl 0 0\nvwlb wlb 0 {vdd}\nvbl bl 0 {" + ("vdd" if state == 0 else "0") + "}\n"
    s += "vblb blb 0 {" + ("0" if state == 0 else "vdd") + "}\nvc vddc vdd 0\n"
    s += "Xc bl blb wl wlb x q vddc vss x q bit\n"
    s += f".nodeset v(x)={{{state}*vdd}} v(q)={{{1 - state}*vdd}}\n"
    s += ".control\nop\nlet ivdd=abs(i(vc))\nlet ibl=abs(i(vbl))\nlet vx=v(x)\nlet vq=v(q)\nprint ivdd ibl vx vq\n.endc\n.end\n"
    return s


def disturb(top, corner, temp, vdd, state, **kw):
    """Word line closed, the bit line toggles rail to rail at 60 MHz with 50 ps edges (a neighbour word is
    being written, or the data bus is simply busy). Largest excursion of both storage nodes."""
    s = header(corner, temp, vdd, stdcell=False) + bit(top, **kw) + f".param cbl={CBL}\n"
    s += ("vwl wl 0 0\nvwlb wlb 0 {vdd}\n"
          "vbl bl 0 pulse(0 {vdd} 1n 50p 50p 8.3n 16.6n)\nvblb blb 0 pulse({vdd} 0 1n 50p 50p 8.3n 16.6n)\n"
          "Xc bl blb wl wlb x q vdd vss x q bit\ncx x 0 1f\ncq q 0 1f\n")
    s += f".ic v(x)={{{state}*vdd}} v(q)={{{1 - state}*vdd}}\n"
    s += ".control\ntran 5p 40n uic\nmeas tran xmax max v(x) from=0.5n to=40n\nmeas tran xmin min v(x) from=0.5n to=40n\n"
    s += "meas tran qmax max v(q) from=0.5n to=40n\nmeas tran qmin min v(q) from=0.5n to=40n\n.endc\n.end\n"
    return s


def powerup(top, corner, temp, vdd, tramp, n=20, mm=1, seed=1, **kw):
    """Supply ramp with mismatch, word line closed (it follows a flip-flop that is in reset), bit line low.
    Every cell must end at a rail, whichever, and the supply current must fall back to leakage."""
    sub, _ = _mc_cells(top, n, mm, kw)
    s = (f".lib {__import__('common').MODELS}/cornerMOSlv.lib mos_{corner}_mismatch\n.option temp={temp} seed={seed}\n"
         f"vvdd vdd 0 pwl(0 0 1n 0 {1e-9 + tramp} {vdd})\nvvss vss 0 0\n" + sub)
    s += "vwl wl 0 0\nvbl bl 0 0\nvblb blb 0 0\newlb wlb 0 vdd 0 1\n"
    s += "".join(f"Xc{i} bl blb wl wlb x{i} q{i} vdd vss x{i} q{i} bit\n" for i in range(n))
    tend = 1e-9 + tramp * 3
    s += f".control\ntran {tend / 2000} {tend}\n"
    for i in range(n):
        s += f"meas tran xe{i} find v(x{i}) at={tend * 0.999}\nmeas tran qe{i} find v(q{i}) at={tend * 0.999}\n"
    s += f"meas tran iend find i(vvdd) at={tend * 0.999}\n.endc\n.end\n"
    return s
