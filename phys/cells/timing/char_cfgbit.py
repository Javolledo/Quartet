#!/usr/bin/env python3
"""Characterise qf_cfgbit from its extracted netlist and write Liberty files for the three PDK corners.

Measures input capacitances, BL->Q and WL/WLB->Q delay and transition tables, BL setup and hold
around the closing edge of WL (and WLB), minimum pulse width of WL (and WLB), state-dependent
leakage power, and maximum output load of Q. Also benchmarks the exact same method on the library
latch sg13cmos5l_dlhq_1 against the PDK Liberty file.

Usage:
    python3 char_cfgbit.py [--pex ../out/qf_cfgbit.pex.spice] [--out-dir .] [--benchmark]
"""
import argparse
import concurrent.futures as cf
import gzip
import math
import os
import re
import statistics as st
import subprocess
import tempfile

SLEW_7 = [0.0186, 0.0966, 0.174, 0.3294, 0.6408, 1.263, 2.5074]
SLEW_4 = [0.0186, 0.51636, 1.263, 2.5074]
DLHQ_LOAD_7 = [0.001, 0.0234, 0.039, 0.0648, 0.108, 0.18, 0.3]
MAX_TRAN = 2.5074  # ns, matches default_max_transition of the PDK libraries

CORNERS = [
    ("typ_1p20V_25C", "tt", 1.20, 25),
    ("slow_1p08V_125C", "ss", 1.08, 125),
    ("fast_1p32V_m40C", "ff", 1.32, -40),
]

CELL_AREA = 9.072  # um2, 2.40 x 3.78 um


def pdk_paths(pdk_root):
    base = os.path.join(pdk_root, "ihp-sg13cmos5l")
    return dict(
        models=os.path.join(base, "libs.tech", "ngspice", "models"),
        osdi=os.path.join(base, "libs.tech", "ngspice", "osdi"),
        stdcell_sp=os.path.join(base, "libs.ref", "sg13cmos5l_stdcell", "spice", "sg13cmos5l_stdcell.spice"),
        stdcell_lib=os.path.join(base, "libs.ref", "sg13cmos5l_stdcell", "lib"),
    )


def run_ngspice(deck, osdi_dir):
    d = tempfile.mkdtemp(prefix="char_")
    try:
        with open(os.path.join(d, ".spiceinit"), "w") as f:
            for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar"):
                f.write(f"osdi '{os.path.join(osdi_dir, m + '.osdi')}'\n")
        with open(os.path.join(d, "t.sp"), "w") as f:
            f.write(deck)
        p = subprocess.run(["ngspice", "-b", "t.sp"], cwd=d, capture_output=True, text=True)
        out = p.stdout + p.stderr
        res = {}
        for m in re.finditer(r"^\s*([\w.#\[\]()]+)\s+=\s+([-+0-9.eE]+)", out, re.M):
            try:
                res[m.group(1).lower()] = float(m.group(2))
            except ValueError:
                pass
        return res
    finally:
        subprocess.run(["rm", "-rf", d])


def ramp_0_100(slew_ns):
    """Convert 20%-80% transition time (ns) to full 0%-100% linear ramp time (s)."""
    return (slew_ns / 0.6) * 1e-9


def dut_block(cell_kind, pex_txt, stdcell_sp):
    """Return SPICE subcircuit include/text and instantiation line for qf_cfgbit or dlhq_1.
    Standardised pins in testbenches: d (data), en (active-high enable), enb (active-low enable), q (output).
    """
    if cell_kind == "qf_cfgbit":
        # .subckt qf_cfgbit VSS VDD BL X Q WL WLB
        return pex_txt + "\n", "Xdut vss vdd d x_int q en enb qf_cfgbit\n", True
    elif cell_kind == "dlhq_1":
        # .subckt sg13cmos5l_dlhq_1 Q D GATE VDD VSS
        return f".include {stdcell_sp}\n", "Xdut q d en vdd vss sg13cmos5l_dlhq_1\n", False
    else:
        raise ValueError(cell_kind)


def header(models_dir, mos_corner, temp, vdd, sub_txt):
    return (
        f".lib {os.path.join(models_dir, 'cornerMOSlv.lib')} mos_{mos_corner}\n"
        f".option temp={temp}\n"
        f"{sub_txt}"
        f"vvdd vdd 0 {vdd}\n"
        f"vvss vss 0 0\n"
    )


def measure_input_caps(cell_kind, paths, pex_txt, mos_corner, temp, vdd):
    """Measure input capacitance (pF) by integrating input current over a 100 ps ramp."""
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    tr = 0.1e-9
    t1, t2 = 1.0e-9, 1.0e-9 + tr
    t3, t4 = 3.0e-9, 3.0e-9 + tr

    def cap_of(pin):
        if pin == "d":
            # Measure with latch closed (standard hold condition)
            s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
            s += f"vd d 0 pwl(0 0 {t1} 0 {t2} {vdd} {t3} {vdd} {t4} 0)\n"
            s += f"ven en 0 0\nvenb enb 0 {vdd}\n"
            s += inst + "cq q 0 10f\n"
            s += f".ic v(q)={vdd if inv else 0}\n"
            s += (
                f".control\ntran 2p 5n uic\n"
                f"meas tran qr integ i(vd) from={t1 - 0.1e-9} to={t2 + 0.5e-9}\n"
                f"meas tran qf integ i(vd) from={t3 - 0.1e-9} to={t4 + 0.5e-9}\n"
                f".endc\n.end\n"
            )
            r = run_ngspice(s, paths["osdi"])
            cr = abs(r.get("qr", 0.0)) / vdd * 1e12
            cf_v = abs(r.get("qf", 0.0)) / vdd * 1e12
            return cr, cf_v
        elif pin in ("en", "enb"):
            vals_r, vals_f = [], []
            for d_val in (0.0, vdd):
                s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
                s += f"vd d 0 {d_val}\n"
                if pin == "en":
                    s += f"ven en 0 pwl(0 0 {t1} 0 {t2} {vdd} {t3} {vdd} {t4} 0)\n"
                    s += f"venb enb 0 {vdd}\n"
                    vsrc = "ven"
                else:
                    s += f"ven en 0 0\n"
                    s += f"venb enb 0 pwl(0 0 {t1} 0 {t2} {vdd} {t3} {vdd} {t4} 0)\n"
                    vsrc = "venb"
                s += inst + "cq q 0 10f\n"
                q0 = (vdd - d_val) if inv else d_val
                s += f".ic v(q)={q0}\n"
                s += (
                    f".control\ntran 2p 5n uic\n"
                    f"meas tran qr integ i({vsrc}) from={t1 - 0.1e-9} to={t2 + 0.5e-9}\n"
                    f"meas tran qf integ i({vsrc}) from={t3 - 0.1e-9} to={t4 + 0.5e-9}\n"
                    f".endc\n.end\n"
                )
                r = run_ngspice(s, paths["osdi"])
                vals_r.append(abs(r.get("qr", 0.0)) / vdd * 1e12)
                vals_f.append(abs(r.get("qf", 0.0)) / vdd * 1e12)
            return st.mean(vals_r), st.mean(vals_f)
        raise ValueError(pin)

    caps = {}
    pins = ("d", "en", "enb") if cell_kind == "qf_cfgbit" else ("d", "en")
    for p in pins:
        cr, cf_v = cap_of(p)
        caps[p] = (0.5 * (cr + cf_v), cr, cf_v)
    return caps


def measure_leakage(cell_kind, paths, pex_txt, mos_corner, temp, vdd):
    """Measure DC leakage power (pW) for all 6 valid static states of (D, EN, Q)."""
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    # States: (d_bit, en_bit, q_bit)
    if inv:
        states = [
            (0, 0, 0, "!BL&!WL&!Q"),
            (0, 0, 1, "!BL&!WL&Q"),
            (0, 1, 1, "!BL&WL&Q"),
            (1, 0, 0, "BL&!WL&!Q"),
            (1, 0, 1, "BL&!WL&Q"),
            (1, 1, 0, "BL&WL&!Q"),
        ]
    else:
        states = [
            (0, 0, 0, "!D&!GATE&!Q"),
            (0, 0, 1, "!D&!GATE&Q"),
            (0, 1, 0, "!D&GATE&!Q"),
            (1, 0, 0, "D&!GATE&!Q"),
            (1, 0, 1, "D&!GATE&Q"),
            (1, 1, 1, "D&GATE&Q"),
        ]

    out = []
    for db, eb, qb, when in states:
        s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
        s += f"vd d 0 {db * vdd}\nven en 0 {eb * vdd}\nvenb enb 0 {(1 - eb) * vdd}\n"
        s += inst
        if cell_kind == "qf_cfgbit":
            s += f".nodeset v(x_int)={(1 - qb) * vdd} v(q)={qb * vdd}\n"
        else:
            s += f".nodeset v(q)={qb * vdd} v(xdut.qint)={qb * vdd} v(xdut.qint_b)={(1 - qb) * vdd}\n"
        s += ".control\nop\nlet p_pw = abs(i(vvdd)) * " + str(vdd) + " * 1e12\nprint p_pw\n.endc\n.end\n"
        r = run_ngspice(s, paths["osdi"])
        out.append((when, r.get("p_pw", 0.0)))
    return out


def measure_d_to_q_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, slew_ns, load_pf):
    """Measure D->Q rise/fall delay (ns) and output 20-80% transition (ns) with latch open."""
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    tr = ramp_0_100(slew_ns)
    t1 = 2.0e-9
    t2 = t1 + tr
    t3 = t2 + max(6.0e-9, 4.0 * tr)
    t4 = t3 + tr
    tend = t4 + max(6.0e-9, 4.0 * tr)
    step = min(10e-12, max(2e-12, tr / 50.0))
    v20, v50, v80 = 0.2 * vdd, 0.5 * vdd, 0.8 * vdd

    s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
    s += f"vd d 0 pwl(0 0 {t1} 0 {t2} {vdd} {t3} {vdd} {t4} 0)\n"
    s += f"ven en 0 {vdd}\nvenb enb 0 0\n"
    s += inst + f"cq q 0 {load_pf}p\n"
    if cell_kind == "qf_cfgbit":
        s += f".ic v(x_int)=0 v(q)={vdd}\n"
    else:
        s += ".ic v(q)=0\n"
    if inv:
        # d rise -> q fall; d fall -> q rise
        m = (
            f"meas tran dfall trig v(d) val={v50} rise=1 targ v(q) val={v50} fall=1\n"
            f"meas tran tfall trig v(q) val={v80} fall=1 targ v(q) val={v20} fall=1\n"
            f"meas tran drise trig v(d) val={v50} fall=1 targ v(q) val={v50} rise=1\n"
            f"meas tran trise trig v(q) val={v20} rise=1 targ v(q) val={v80} rise=1\n"
        )
    else:
        # d rise -> q rise; d fall -> q fall
        m = (
            f"meas tran drise trig v(d) val={v50} rise=1 targ v(q) val={v50} rise=1\n"
            f"meas tran trise trig v(q) val={v20} rise=1 targ v(q) val={v80} rise=1\n"
            f"meas tran dfall trig v(d) val={v50} fall=1 targ v(q) val={v50} fall=1\n"
            f"meas tran tfall trig v(q) val={v80} fall=1 targ v(q) val={v20} fall=1\n"
        )
    s += f".control\ntran {step} {tend} uic\n{m}.endc\n.end\n"
    r = run_ngspice(s, paths["osdi"])
    return (
        r.get("drise", float("nan")) * 1e9,
        r.get("trise", float("nan")) * 1e9,
        r.get("dfall", float("nan")) * 1e9,
        r.get("tfall", float("nan")) * 1e9,
    )


def measure_en_to_q_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, slew_ns, load_pf):
    """Measure EN->Q rise/fall delay (ns) and output 20-80% transition (ns)."""
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    tr = ramp_0_100(slew_ns)
    t1 = 2.0e-9
    t2 = t1 + tr
    tend = t2 + max(6.0e-9, 4.0 * tr)
    step = min(10e-12, max(2e-12, tr / 50.0))
    v20, v50, v80 = 0.2 * vdd, 0.5 * vdd, 0.8 * vdd

    def one(q_rising):
        # Set initial Q opposite to target, and D to target
        if inv:
            d_val = 0.0 if q_rising else vdd
        else:
            d_val = vdd if q_rising else 0.0
        q_init = 0.0 if q_rising else vdd
        s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
        s += f"vd d 0 {d_val}\n"
        s += f"ven en 0 pwl(0 0 {t1} 0 {t2} {vdd})\n"
        s += f"venb enb 0 pwl(0 {vdd} {t1} {vdd} {t2} 0)\n"
        s += inst + f"cq q 0 {load_pf}p\n"
        if cell_kind == "qf_cfgbit":
            s += f".ic v(x_int)={vdd - q_init} v(q)={q_init}\n"
        else:
            s += f".ic v(q)={q_init} v(xdut.qint)={q_init} v(xdut.qint_b)={vdd - q_init}\n"
        if q_rising:
            m = (
                f"meas tran del trig v(en) val={v50} rise=1 targ v(q) val={v50} rise=1\n"
                f"meas tran trn trig v(q) val={v20} rise=1 targ v(q) val={v80} rise=1\n"
            )
        else:
            m = (
                f"meas tran del trig v(en) val={v50} rise=1 targ v(q) val={v50} fall=1\n"
                f"meas tran trn trig v(q) val={v80} fall=1 targ v(q) val={v20} fall=1\n"
            )
        s += f".control\ntran {step} {tend} uic\n{m}.endc\n.end\n"
        r = run_ngspice(s, paths["osdi"])
        return r.get("del", float("nan")) * 1e9, r.get("trn", float("nan")) * 1e9

    dr, tr_o = one(True)
    df, tf_o = one(False)
    return dr, tr_o, df, tf_o


def measure_setup_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, d_slew, e_slew, d_rising):
    """Setup time (ns) of D relative to EN falling (50%-to-50%) using 10% D->Q pushout criterion."""
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    tr_d = ramp_0_100(d_slew)
    tr_e = ramp_0_100(e_slew)
    load_pf = 0.010
    v50 = 0.5 * vdd
    q_rising = (not d_rising) if inv else d_rising

    # Reference D->Q delay with EN staying open
    dr, _, df, _ = measure_d_to_q_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, d_slew, load_pf)
    ref_del = (dr if q_rising else df) * 1e-9

    def sim(t_setup):
        # D crosses 50% at t_d50; EN falls through 50% at t_e50 = t_d50 + t_setup
        t_d50 = max(2.0e-9, tr_d + tr_e + 1.0e-9)
        t_e50 = t_d50 + t_setup
        td0, td1 = t_d50 - 0.5 * tr_d, t_d50 + 0.5 * tr_d
        te0, te1 = t_e50 - 0.5 * tr_e, t_e50 + 0.5 * tr_e
        tend = max(td1, te1) + 4.0e-9
        step = min(10e-12, max(2e-12, min(tr_d, tr_e) / 40.0))
        d0, d1 = (0.0, vdd) if d_rising else (vdd, 0.0)
        q_init = 0.0 if q_rising else vdd
        q_targ = vdd if q_rising else 0.0

        s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
        s += f"vd d 0 pwl(0 {d0} {td0} {d0} {td1} {d1})\n"
        s += f"ven en 0 pwl(0 {vdd} {te0} {vdd} {te1} 0)\n"
        s += f"venb enb 0 pwl(0 0 {te0} 0 {te1} {vdd})\n"
        s += inst + f"cq q 0 {load_pf}p\n"
        if cell_kind == "qf_cfgbit":
            s += f".ic v(x_int)={d0} v(q)={q_init}\n"
        else:
            s += f".ic v(q)={q_init} v(xdut.qint)={q_init} v(xdut.qint_b)={vdd - q_init}\n"
        edge_d = "rise=1" if d_rising else "fall=1"
        edge_q = "rise=1" if q_rising else "fall=1"
        s += (
            f".control\ntran {step} {tend} uic\n"
            f"meas tran dq trig v(d) val={v50} {edge_d} targ v(q) val={v50} {edge_q}\n"
            f"meas tran qend find v(q) at={tend - 0.1e-9}\n"
            f".endc\n.end\n"
        )
        r = run_ngspice(s, paths["osdi"])
        qend = r.get("qend", -9.0)
        dq = r.get("dq", 9.0)
        ok_state = abs(qend - q_targ) < 0.05 * vdd
        ok_del = dq <= ref_del * 1.10 + 15e-12
        return ok_state and ok_del

    lo, hi = -1.0e-9, 1.5e-9
    # Expand hi if needed
    while not sim(hi) and hi < 4.0e-9:
        hi *= 2.0
    for _ in range(10):
        mid = 0.5 * (lo + hi)
        if sim(mid):
            hi = mid
        else:
            lo = mid
    return hi * 1e9


def measure_hold_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, d_slew, e_slew, d_rising):
    """Hold time (ns) of D relative to EN falling (50%-to-50%).
    Latch holds initial value (opposite of new D); D transitions at t_e50 + t_hold.
    Find smallest t_hold where Q does NOT get corrupted by the new D.
    """
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    tr_d = ramp_0_100(d_slew)
    tr_e = ramp_0_100(e_slew)
    load_pf = 0.010

    def sim(t_hold):
        t_e50 = max(2.0e-9, tr_d + tr_e + 1.0e-9)
        t_d50 = t_e50 + t_hold
        td0, td1 = t_d50 - 0.5 * tr_d, t_d50 + 0.5 * tr_d
        te0, te1 = t_e50 - 0.5 * tr_e, t_e50 + 0.5 * tr_e
        tend = max(td1, te1) + 4.0e-9
        step = min(10e-12, max(2e-12, min(tr_d, tr_e) / 40.0))
        d0, d1 = (0.0, vdd) if d_rising else (vdd, 0.0)
        q_keep = (vdd - d0) if inv else d0

        s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
        s += f"vd d 0 pwl(0 {d0} {td0} {d0} {td1} {d1})\n"
        s += f"ven en 0 pwl(0 {vdd} {te0} {vdd} {te1} 0)\n"
        s += f"venb enb 0 pwl(0 0 {te0} 0 {te1} {vdd})\n"
        s += inst + f"cq q 0 {load_pf}p\n"
        if cell_kind == "qf_cfgbit":
            s += f".ic v(x_int)={d0} v(q)={q_keep}\n"
        else:
            s += f".ic v(q)={q_keep} v(xdut.qint)={q_keep} v(xdut.qint_b)={vdd - q_keep}\n"
        s += f".control\ntran {step} {tend} uic\nmeas tran qend find v(q) at={tend - 0.1e-9}\n.endc\n.end\n"
        r = run_ngspice(s, paths["osdi"])
        qend = r.get("qend", -9.0)
        return abs(qend - q_keep) < 0.05 * vdd

    lo, hi = -1.5e-9, 1.5e-9
    while not sim(hi) and hi < 4.0e-9:
        hi *= 2.0
    for _ in range(10):
        mid = 0.5 * (lo + hi)
        if sim(mid):
            hi = mid
        else:
            lo = mid
    return hi * 1e9


def measure_mpw_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, e_slew):
    """Minimum high pulse width (ns, 50%-to-50%) of EN that reliably latches both 0 and 1."""
    sub_txt, inst, inv = dut_block(cell_kind, pex_txt, paths["stdcell_sp"])
    tr = ramp_0_100(e_slew)
    load_pf = 0.010

    def sim_both(pw):
        # Pulse with 50%-to-50% width pw: must have flat top >= 0, so pw >= tr for full rail,
        # or triangular pulse if pw < tr. We enforce pw >= 0.6 * tr? Better: construct trapezoidal
        # waveform starting at t0 = 1n: rise from t0 to t0+tr (50% at t0+0.5*tr),
        # fall 50% at t0+0.5*tr+pw -> fall starts at t_f0 = t0+pw, ends at t0+pw+tr.
        # If pw < tr, peak reaches vdd * (pw / tr), which accurately models a clipped pulse!
        t0 = 1.0e-9
        if pw >= tr:
            pts_en = f"0 0 {t0} 0 {t0+tr} {vdd} {t0+pw} {vdd} {t0+pw+tr} 0"
            pts_enb = f"0 {vdd} {t0} {vdd} {t0+tr} 0 {t0+pw} 0 {t0+pw+tr} {vdd}"
            tend = t0 + pw + tr + 4.0e-9
        else:
            vpk = vdd * (pw / tr)
            pts_en = f"0 0 {t0} 0 {t0+pw} {vpk} {t0+2*pw} 0"
            pts_enb = f"0 {vdd} {t0} {vdd} {t0+pw} {vdd-vpk} {t0+2*pw} {vdd}"
            tend = t0 + 2 * pw + 4.0e-9
        step = min(10e-12, max(2e-12, tr / 40.0))

        for d_val in (vdd, 0.0):
            q_targ = (vdd - d_val) if inv else d_val
            q_init = vdd - q_targ
            s = header(paths["models"], mos_corner, temp, vdd, sub_txt)
            s += f"vd d 0 {d_val}\nven en 0 pwl({pts_en})\nvenb enb 0 pwl({pts_enb})\n"
            s += inst + f"cq q 0 {load_pf}p\n"
            if cell_kind == "qf_cfgbit":
                s += f".ic v(x_int)={vdd - d_val} v(q)={q_init}\n"
            else:
                s += f".ic v(q)={q_init} v(xdut.qint)={q_init} v(xdut.qint_b)={vdd - q_init}\n"
            s += f".control\ntran {step} {tend} uic\nmeas tran qend find v(q) at={tend - 0.1e-9}\n.endc\n.end\n"
            r = run_ngspice(s, paths["osdi"])
            if abs(r.get("qend", -9.0) - q_targ) >= 0.05 * vdd:
                return False
        return True

    lo, hi = 0.02e-9, max(2.0e-9, 2.5 * tr)
    while not sim_both(hi) and hi < 10.0e-9:
        hi *= 2.0
    for _ in range(10):
        mid = 0.5 * (lo + hi)
        if sim_both(mid):
            hi = mid
        else:
            lo = mid
    return hi * 1e9


def find_max_cap(paths, pex_txt):
    """Find largest load capacitance (pF) on Q where output slew <= MAX_TRAN at slow corner (1.08V, 125C)."""
    lo, hi = 0.01, 0.30
    for _ in range(10):
        mid = 0.5 * (lo + hi)
        _, tr_o, _, tf_o = measure_d_to_q_point("qf_cfgbit", paths, pex_txt, "ss", 125, 1.08, SLEW_7[-1], mid)
        if max(tr_o, tf_o) <= MAX_TRAN:
            lo = mid
        else:
            hi = mid
    return lo


def fmt_table_2d(mat, idx1, idx2, indent="          "):
    rows = []
    for row in mat:
        rows.append('"' + ", ".join(f"{v:.6g}" for v in row) + '"')
    s = f'{indent}index_1 ("' + ", ".join(f"{v:.6g}" for v in idx1) + '");\n'
    s += f'{indent}index_2 ("' + ", ".join(f"{v:.6g}" for v in idx2) + '");\n'
    s += f"{indent}values ( \\\n"
    for i, r in enumerate(rows):
        sep = ", \\" if i < len(rows) - 1 else " \\"
        s += f"{indent}  {r}{sep}\n"
    s += f"{indent});\n"
    return s


def fmt_table_1d(arr, idx1, indent="          "):
    s = f'{indent}index_1 ("' + ", ".join(f"{v:.6g}" for v in idx1) + '");\n'
    s += f'{indent}values ("' + ", ".join(f"{v:.6g}" for v in arr) + '");\n'
    return s


def char_corner(cell_kind, paths, pex_txt, corner_name, mos_corner, vdd, temp, load_grid, jobs=3):
    caps = measure_input_caps(cell_kind, paths, pex_txt, mos_corner, temp, vdd)
    leak = measure_leakage(cell_kind, paths, pex_txt, mos_corner, temp, vdd)

    # 7x7 delay/transition tables
    pairs_7 = [(s, c) for s in SLEW_7 for c in load_grid]
    with cf.ThreadPoolExecutor(jobs) as ex:
        dq_res = list(ex.map(lambda sc: measure_d_to_q_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, sc[0], sc[1]), pairs_7))
        eq_res = list(ex.map(lambda sc: measure_en_to_q_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, sc[0], sc[1]), pairs_7))

    def unpack_7x7(res):
        mats = [[[0.0] * 7 for _ in range(7)] for _ in range(4)]
        for idx, vals in enumerate(res):
            i, j = divmod(idx, 7)
            for k in range(4):
                mats[k][i][j] = vals[k]
        return mats

    dq_cr, dq_rt, dq_cf, dq_ft = unpack_7x7(dq_res)
    eq_cr, eq_rt, eq_cf, eq_ft = unpack_7x7(eq_res)

    # 4x4 setup/hold tables
    pairs_4 = [(ds, es) for ds in SLEW_4 for es in SLEW_4]
    with cf.ThreadPoolExecutor(jobs) as ex:
        su_r = list(ex.map(lambda x: measure_setup_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, x[0], x[1], True), pairs_4))
        su_f = list(ex.map(lambda x: measure_setup_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, x[0], x[1], False), pairs_4))
        hd_r = list(ex.map(lambda x: measure_hold_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, x[0], x[1], True), pairs_4))
        hd_f = list(ex.map(lambda x: measure_hold_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, x[0], x[1], False), pairs_4))
        mpw = list(ex.map(lambda es: measure_mpw_point(cell_kind, paths, pex_txt, mos_corner, temp, vdd, es), SLEW_4))

    def unpack_4x4(arr):
        return [arr[i * 4 : (i + 1) * 4] for i in range(4)]

    return dict(
        corner=corner_name,
        vdd=vdd,
        temp=temp,
        caps=caps,
        leak=leak,
        load_grid=load_grid,
        dq=(dq_cr, dq_rt, dq_cf, dq_ft),
        eq=(eq_cr, eq_rt, eq_cf, eq_ft),
        setup=(unpack_4x4(su_r), unpack_4x4(su_f)),
        hold=(unpack_4x4(hd_r), unpack_4x4(hd_f)),
        mpw=mpw,
    )


def write_liberty(data, max_cap, out_path):
    cname = data["corner"]
    lib_name = f"qf_cfgbit_{cname}"
    op_name = f"sg13cmos5l_stdcell_{cname}"
    vdd, temp = data["vdd"], data["temp"]
    load_grid = data["load_grid"]
    avg_leak = st.mean(v for _, v in data["leak"])
    dq_cr, dq_rt, dq_cf, dq_ft = data["dq"]
    eq_cr, eq_rt, eq_cf, eq_ft = data["eq"]
    su_r, su_f = data["setup"]
    hd_r, hd_f = data["hold"]
    mpw = data["mpw"]
    c_bl, c_wl, c_wlb = data["caps"]["d"], data["caps"]["en"], data["caps"]["enb"]

    lines = [
        f"library ({lib_name}) {{",
        '  comment : "Characterised from extracted netlist qf_cfgbit.pex.spice";',
        "  delay_model : table_lookup;",
        "  capacitive_load_unit (1,pf);",
        '  current_unit : "1uA";',
        '  leakage_power_unit : "1pW";',
        '  pulling_resistance_unit : "1kohm";',
        '  time_unit : "1ns";',
        '  voltage_unit : "1V";',
        "  default_cell_leakage_power : 0;",
        "  default_fanout_load : 1;",
        "  default_inout_pin_cap : 0.006;",
        "  default_input_pin_cap : 0.006;",
        "  default_leakage_power_density : 0;",
        f"  default_max_capacitance : {max_cap:.4g};",
        f"  default_max_transition : {MAX_TRAN};",
        "  default_output_pin_cap : 0;",
        "  input_threshold_pct_fall : 50;",
        "  input_threshold_pct_rise : 50;",
        "  nom_process : 1;",
        f"  nom_temperature : {temp};",
        f"  nom_voltage : {vdd};",
        "  output_threshold_pct_fall : 50;",
        "  output_threshold_pct_rise : 50;",
        "  slew_derate_from_library : 1;",
        "  slew_lower_threshold_pct_fall : 20;",
        "  slew_lower_threshold_pct_rise : 20;",
        "  slew_upper_threshold_pct_fall : 80;",
        "  slew_upper_threshold_pct_rise : 80;",
        f"  operating_conditions ({op_name}) {{",
        "    process : 1;",
        f"    temperature : {temp};",
        f"    voltage : {vdd};",
        "  }",
        f"  default_operating_conditions : {op_name};",
        "  lu_table_template (TIMING_DELAY_7x7) {",
        "    variable_1 : input_net_transition;",
        "    variable_2 : total_output_net_capacitance;",
        '    index_1 ("' + ", ".join(f"{v:.6g}" for v in SLEW_7) + '");',
        '    index_2 ("' + ", ".join(f"{v:.6g}" for v in load_grid) + '");',
        "  }",
        "  lu_table_template (CONSTRAINT_4x4) {",
        "    variable_1 : constrained_pin_transition;",
        "    variable_2 : related_pin_transition;",
        '    index_1 ("' + ", ".join(f"{v:.6g}" for v in SLEW_4) + '");',
        '    index_2 ("' + ", ".join(f"{v:.6g}" for v in SLEW_4) + '");',
        "  }",
        "  lu_table_template (MPW_4) {",
        "    variable_1 : constrained_pin_transition;",
        '    index_1 ("' + ", ".join(f"{v:.6g}" for v in SLEW_4) + '");',
        "  }",
        "  cell (qf_cfgbit) {",
        f"    area : {CELL_AREA};",
        "    dont_use : true;",
        f"    cell_leakage_power : {avg_leak:.6g};",
    ]
    for when, pval in data["leak"]:
        lines += [
            "    leakage_power () {",
            f"      value : {pval:.6g};",
            f'      when : "{when}";',
            "    }",
        ]
    lines += [
        "    latch (IQ, IQN) {",
        '      data_in : "BL";',
        '      enable : "WL & !WLB";',
        "    }",
        "    pin (Q) {",
        '      direction : "output";',
        '      function : "IQN";',
        "      min_capacitance : 0.001;",
        f"      max_capacitance : {max_cap:.4g};",
        "      timing () {",
        '        related_pin : "BL";',
        "        timing_sense : negative_unate;",
        "        timing_type : combinational;",
        "        cell_rise (TIMING_DELAY_7x7) {",
        fmt_table_2d(dq_cr, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        rise_transition (TIMING_DELAY_7x7) {",
        fmt_table_2d(dq_rt, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        cell_fall (TIMING_DELAY_7x7) {",
        fmt_table_2d(dq_cf, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        fall_transition (TIMING_DELAY_7x7) {",
        fmt_table_2d(dq_ft, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "      }",
        "      timing () {",
        '        related_pin : "WL";',
        "        timing_sense : non_unate;",
        "        timing_type : rising_edge;",
        "        cell_rise (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_cr, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        rise_transition (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_rt, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        cell_fall (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_cf, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        fall_transition (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_ft, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "      }",
        "      timing () {",
        '        related_pin : "WLB";',
        "        timing_sense : non_unate;",
        "        timing_type : falling_edge;",
        "        cell_rise (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_cr, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        rise_transition (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_rt, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        cell_fall (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_cf, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "        fall_transition (TIMING_DELAY_7x7) {",
        fmt_table_2d(eq_ft, SLEW_7, load_grid).rstrip("\n"),
        "        }",
        "      }",
        "    }",
        "    pin (BL) {",
        '      direction : "input";',
        f"      max_transition : {MAX_TRAN};",
        f"      capacitance : {c_bl[0]:.6g};",
        f"      rise_capacitance : {c_bl[1]:.6g};",
        f"      fall_capacitance : {c_bl[2]:.6g};",
        "      timing () {",
        '        related_pin : "WL";',
        "        timing_type : setup_falling;",
        "        rise_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(su_r, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "        fall_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(su_f, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "      }",
        "      timing () {",
        '        related_pin : "WL";',
        "        timing_type : hold_falling;",
        "        rise_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(hd_r, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "        fall_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(hd_f, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "      }",
        "      timing () {",
        '        related_pin : "WLB";',
        "        timing_type : setup_rising;",
        "        rise_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(su_r, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "        fall_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(su_f, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "      }",
        "      timing () {",
        '        related_pin : "WLB";',
        "        timing_type : hold_rising;",
        "        rise_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(hd_r, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "        fall_constraint (CONSTRAINT_4x4) {",
        fmt_table_2d(hd_f, SLEW_4, SLEW_4).rstrip("\n"),
        "        }",
        "      }",
        "    }",
        "    pin (WL) {",
        "      clock : true;",
        '      direction : "input";',
        f"      max_transition : {MAX_TRAN};",
        f"      capacitance : {c_wl[0]:.6g};",
        f"      rise_capacitance : {c_wl[1]:.6g};",
        f"      fall_capacitance : {c_wl[2]:.6g};",
        "      timing () {",
        '        related_pin : "WL";',
        "        timing_type : min_pulse_width;",
        "        rise_constraint (MPW_4) {",
        fmt_table_1d(mpw, SLEW_4).rstrip("\n"),
        "        }",
        "      }",
        "    }",
        "    pin (WLB) {",
        "      clock : true;",
        '      direction : "input";',
        f"      max_transition : {MAX_TRAN};",
        f"      capacitance : {c_wlb[0]:.6g};",
        f"      rise_capacitance : {c_wlb[1]:.6g};",
        f"      fall_capacitance : {c_wlb[2]:.6g};",
        "      timing () {",
        '        related_pin : "WLB";',
        "        timing_type : min_pulse_width;",
        "        fall_constraint (MPW_4) {",
        fmt_table_1d(mpw, SLEW_4).rstrip("\n"),
        "        }",
        "      }",
        "    }",
        "  }",
        "}",
    ]
    with open(out_path, "w") as f:
        f.write("\n".join(lines) + "\n")


def benchmark_dlhq(paths, pex_txt, jobs=3):
    """Compare our characterisation method on sg13cmos5l_dlhq_1 (typ 1.20V 25C) with the PDK Liberty."""
    print("\n=== BENCHMARK: sg13cmos5l_dlhq_1 (typ 1.20V 25C) vs PDK Liberty ===", flush=True)
    # Sample representative points (slew=0.0966 ns, load=0.039 pF; and fast/slow constraint slews)
    caps = measure_input_caps("dlhq_1", paths, pex_txt, "tt", 25, 1.20)
    leak = measure_leakage("dlhq_1", paths, pex_txt, "tt", 25, 1.20)
    dq = measure_d_to_q_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0966, 0.039)
    eq = measure_en_to_q_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0966, 0.039)
    su_r = measure_setup_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0186, 0.0186, True)
    su_f = measure_setup_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0186, 0.0186, False)
    hd_r = measure_hold_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0186, 0.0186, True)
    hd_f = measure_hold_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0186, 0.0186, False)
    mpw0 = measure_mpw_point("dlhq_1", paths, pex_txt, "tt", 25, 1.20, 0.0186)

    # PDK reference values at (slew=0.0966, load=0.039) and (0.0186, 0.0186) from sg13cmos5l_stdcell_typ_1p20V_25C.lib.gz
    ref = dict(
        c_d=0.00228, c_g=0.00228, leak=368.5,
        dq_r=0.3203, dq_tr=0.1653, dq_f=0.2808, dq_tf=0.1241,
        eq_r=0.2943, eq_tr=0.1653, eq_f=0.2862, eq_tf=0.1241,
        su_r=0.1027, su_f=0.0465, hd_r=-0.0954, hd_f=-0.0367, mpw=0.0798,
    )
    avg_leak = st.mean(v for _, v in leak)
    rows = [
        ("C(D) pF", caps["d"][0], ref["c_d"]),
        ("C(GATE) pF", caps["en"][0], ref["c_g"]),
        ("Leakage avg pW", avg_leak, ref["leak"]),
        ("D->Q rise ns (97ps,39fF)", dq[0], ref["dq_r"]),
        ("D->Q r_slew ns", dq[1], ref["dq_tr"]),
        ("D->Q fall ns (97ps,39fF)", dq[2], ref["dq_f"]),
        ("D->Q f_slew ns", dq[3], ref["dq_tf"]),
        ("GATE->Q rise ns", eq[0], ref["eq_r"]),
        ("GATE->Q fall ns", eq[2], ref["eq_f"]),
        ("Setup rise ns (19ps)", su_r, ref["su_r"]),
        ("Setup fall ns (19ps)", su_f, ref["su_f"]),
        ("Hold rise ns (19ps)", hd_r, ref["hd_r"]),
        ("Hold fall ns (19ps)", hd_f, ref["hd_f"]),
        ("MPW ns (19ps)", mpw0, ref["mpw"]),
    ]
    print(f"{'Metric':26s} {'Ours':>10s} {'PDK lib':>10s} {'Diff':>10s}", flush=True)
    for name, ours, libv in rows:
        print(f"{name:26s} {ours:10.4f} {libv:10.4f} {ours - libv:+10.4f}", flush=True)


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--pex", default=os.path.join(script_dir, "..", "out", "qf_cfgbit.pex.spice"))
    ap.add_argument("--out-dir", default=script_dir)
    ap.add_argument("--pdk-root", default=os.environ.get("PDK_ROOT", ""))
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--benchmark", action="store_true")
    args = ap.parse_args()

    if not args.pdk_root:
        raise SystemExit("Set PDK_ROOT or pass --pdk-root")
    paths = pdk_paths(args.pdk_root)
    pex_txt = open(args.pex).read()
    os.makedirs(args.out_dir, exist_ok=True)

    raw_max_cap = find_max_cap(paths, pex_txt)
    # Round down to clean 0.01 pF step
    max_cap = math.floor(raw_max_cap * 100.0) / 100.0
    # 7-point geometric-like load grid from 0.001 pF to max_cap
    load_grid = [round(0.001 * ((max_cap / 0.001) ** (i / 6.0)), 4) for i in range(7)]
    load_grid[0] = 0.001
    load_grid[-1] = max_cap
    print(f"qf_cfgbit max_capacitance at slow 1.08V 125C (slew <= {MAX_TRAN} ns): raw={raw_max_cap:.4f} pF -> {max_cap:.2f} pF", flush=True)
    print(f"load_grid (pF): {load_grid}", flush=True)

    for cname, mos_c, vdd, temp in CORNERS:
        print(f"\n--- Characterising {cname} ({mos_c}, {vdd} V, {temp} C) ---", flush=True)
        data = char_corner("qf_cfgbit", paths, pex_txt, cname, mos_c, vdd, temp, load_grid, jobs=args.jobs)
        out_lib = os.path.join(args.out_dir, f"qf_cfgbit_{cname}.lib")
        write_liberty(data, max_cap, out_lib)
        dq_cr, dq_rt, dq_cf, dq_ft = data["dq"]
        eq_cr, eq_rt, eq_cf, eq_ft = data["eq"]
        avg_l = st.mean(v for _, v in data["leak"])
        print(
            f"Wrote {out_lib} | C(BL/WL/WLB)={data['caps']['d'][0]*1e3:.2f}/{data['caps']['en'][0]*1e3:.2f}/{data['caps']['enb'][0]*1e3:.2f} fF | "
            f"BL->Q(97ps,{load_grid[3]}pF)={dq_cr[1][3]:.3f}/{dq_cf[1][3]:.3f} ns | "
            f"WL->Q={eq_cr[1][3]:.3f}/{eq_cf[1][3]:.3f} ns | "
            f"setup(19ps)={data['setup'][0][0][0]:.3f}/{data['setup'][1][0][0]:.3f} ns | "
            f"hold(19ps)={data['hold'][0][0][0]:.3f}/{data['hold'][1][0][0]:.3f} ns | "
            f"mpw(19ps)={data['mpw'][0]:.3f} ns | leak={avg_l:.1f} pW",
            flush=True,
        )

    if args.benchmark:
        benchmark_dlhq(paths, pex_txt, jobs=args.jobs)


if __name__ == "__main__":
    main()
