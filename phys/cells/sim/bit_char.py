"""Step 2b: characterise the configuration bit that is drawn (qf_cfgbit), schematic and extracted netlist.

Usage: python3 bit_char.py <extracted netlist>          prints the tables; exits 1 if a check fails
Environment: MC = cells per Monte Carlo deck (default 200), JOBS = parallel ngspice runs (default 4).

Checks, with the limits used to call a pass:
  write      1.08 V, all corners, -40 and 125 C: both values written through real buffers, < 3 ns
  trip       bit-line voltage that flips the cell (DC). Margin = distance to the rail the driver reaches
  SNM        hold static noise margin at 1.08 V (all corners) and at 1.32 V fast 125 C
  mismatch   the two above with the mismatch models, as slow transient ramps (bit_tests.write_ramp says why):
             mean - 6 sigma must stay positive
  leakage    1.32 V fast 125 C, bit line at the opposite value: nodes within 20 mV of the rails
  disturb    word line closed, bit line toggling rail to rail with 50 ps edges: nodes move < 150 mV, state kept
  power-up   supply ramps with mismatch: every cell ends within 20 mV of a rail
"""
import os, sys, statistics as st
from common import run_many, CORNERS
from cells import FINAL
import bit_tests as T

PEX = sys.argv[1]
MC = int(os.environ.get("MC", "200"))
NETS = {"schematic": ("tg6", FINAL), "extracted": ("pex", dict(path=PEX))}
PTS = [(c, t) for c in CORNERS for t in (-40, 125)]
fails = []


def check(ok, what):
    if not ok:
        fails.append(what)
    return "ok" if ok else "FAIL"


def worst(rs, key, f):
    v = [(r.get(key, float("nan")), f"{c}{t:+d}") for (c, t), r in zip(PTS, rs)]
    return f(v)


print("== write, 1.08 V, buf_2 drivers, 30 fF bit line, 16 fF on Q ==")
print(f"{'netlist':10s} {'corner':7s} {'write 1 ns':>10s} {'write 0 ns':>10s}  X/Q after 1      X/Q after 0")
for net, (top, kw) in NETS.items():
    rs = run_many([T.write_tran(top, c, t, 1.08, **kw) for c, t in PTS])
    for (c, t), r in zip(PTS, rs):
        good = (r.get("tw1") is not None and r.get("tw0") is not None and r["tw1"] < 3e-9 and r["tw0"] < 3e-9
                and abs(r.get("x1", 0) - 1.08) < 0.02 and abs(r.get("q1", 1)) < 0.02
                and abs(r.get("x0", 1)) < 0.02 and abs(r.get("q0", 0) - 1.08) < 0.02)
        tag = check(good, f"write {net} {c}{t:+d}")
        if c == "ss" or not good:
            print(f"{net:10s} {c}{t:+4d}  {r.get('tw1', float('nan')) * 1e9:10.2f} {r.get('tw0', float('nan')) * 1e9:10.2f}  "
                  f"{r.get('x1', float('nan')):.3f}/{r.get('q1', float('nan')):.3f}      {r.get('x0', float('nan')):.3f}/{r.get('q0', float('nan')):.3f}  {tag}")
    w1, w0 = worst(rs, "tw1", max), worst(rs, "tw0", max)
    print(f"{net:10s} worst   {w1[0] * 1e9:10.2f} {w0[0] * 1e9:10.2f}  ({w1[1]} / {w0[1]})")

top, kw = NETS["schematic"]
print("\n== write trip point and hold noise margin, schematic, no mismatch (V) ==")
print(f"{'vdd':5s} {'trip1 max':>10s} {'margin':>7s} {'trip0 min':>10s} {'margin':>7s} {'SNM x=0 min':>12s} {'SNM x=1 min':>12s}")
trip_worst = {}
for vdd, pts in ((1.08, PTS), (1.32, [("ff", 125)])):
    d1 = run_many([T.write_dc(top, c, t, vdd, 1, **kw) for c, t in pts])
    d0 = run_many([T.write_dc(top, c, t, vdd, 0, **kw) for c, t in pts])
    s0 = run_many([T.hold_snm(top, c, t, vdd, 0, **kw) for c, t in pts])
    s1 = run_many([T.hold_snm(top, c, t, vdd, 1, **kw) for c, t in pts])
    pick = lambda rs, k, f: f((r.get(k, float("nan")), f"{c}{t:+d}", (c, t)) for (c, t), r in zip(pts, rs))
    a, b, e, g = pick(d1, "trip0", max), pick(d0, "trip0", min), pick(s0, "snm0", min), pick(s1, "snm0", min)
    if vdd == 1.08:
        trip_worst = dict(t1=a[2], t0=b[2], s0=e[2], s1=g[2])
    print(f"{vdd:<5} {a[0]:6.3f} {a[1]:>6s} {vdd - a[0]:7.3f} {b[0]:6.3f} {b[1]:>6s} {b[0]:7.3f} {e[0]:6.3f} {e[1]:>6s} {g[0]:6.3f} {g[1]:>6s}")
    check(vdd - a[0] > 0.1 and b[0] > 0.1 and e[0] > 0.15 and g[0] > 0.15, f"trip/SNM at {vdd} V")

print(f"\n== the same with device mismatch, {2 * MC} cells per line (V) ==")
print(f"{'quantity':28s} {'corner':7s} {'mean':>6s} {'sigma':>6s} {'worst':>6s} {'mean-6s':>8s} {'missing':>7s}")


def mc(label, mk, key, corner, vdd, margin):
    """margin(v) turns the measured value into a margin that must stay positive."""
    rs = run_many([mk(seed) for seed in (11, 12)])
    for r in rs:
        if r["_errors"]:
            print("   ngspice:", r["_errors"][0].strip())
    v = [margin(r[f"{key}{i}"]) for r in rs for i in range(MC) if f"{key}{i}" in r]
    miss = 2 * MC - len(v)
    m, s = st.mean(v), st.pstdev(v)
    tag = check(miss == 0 and m - 6 * s > 0, f"mismatch {label} {corner}")
    print(f"{label:28s} {corner[0]}{corner[1]:+4d}  {m:6.3f} {s:6.3f} {min(v):6.3f} {m - 6 * s:8.3f} {miss:7d}  {tag}")


c1, c0, cs0, cs1 = (trip_worst[k] for k in ("t1", "t0", "s0", "s1"))
mc("write 1 margin (1.08-trip)", lambda sd: T.write_ramp(top, *c1, 1.08, 1, n=MC, mm=1, seed=sd, **kw), "trip", c1, 1.08, lambda x: 1.08 - x)
mc("write 0 margin (trip)", lambda sd: T.write_ramp(top, *c0, 1.08, 0, n=MC, mm=1, seed=sd, **kw), "trip", c0, 1.08, lambda x: x)
mc("hold SNM x=0, 1.08 V", lambda sd: T.snm_ramp(top, *cs0, 1.08, 0, n=MC, mm=1, seed=sd, **kw), "snm", cs0, 1.08, lambda x: x)
mc("hold SNM x=1, 1.08 V", lambda sd: T.snm_ramp(top, *cs1, 1.08, 1, n=MC, mm=1, seed=sd, **kw), "snm", cs1, 1.08, lambda x: x)
mc("hold SNM x=0, 1.32 V", lambda sd: T.snm_ramp(top, "ff", 125, 1.32, 0, n=MC, mm=1, seed=sd, **kw), "snm", ("ff", 125), 1.32, lambda x: x)
mc("hold SNM x=1, 1.32 V", lambda sd: T.snm_ramp(top, "ff", 125, 1.32, 1, n=MC, mm=1, seed=sd, **kw), "snm", ("ff", 125), 1.32, lambda x: x)

print("\n== hold with leakage: word line closed, bit line at the opposite value ==")
print(f"{'netlist':10s} {'point':14s} {'x':>3s} {'I(VDD) nA':>10s} {'I(BL) nA':>9s} {'V(X)':>7s} {'V(Q)':>7s}")
for net, (tp, k) in NETS.items():
    pts = [("ff", 125, 1.32), ("tt", 27, 1.2)]
    rs = run_many([T.leakage(tp, c, t, v, s, **k) for c, t, v in pts for s in (0, 1)])
    for (c, t, v, s), r in zip([(c, t, v, s) for c, t, v in pts for s in (0, 1)], rs):
        ok = abs(r.get("vx", 9) - s * v) < 0.02 and abs(r.get("vq", 9) - (1 - s) * v) < 0.02
        print(f"{net:10s} {c}{t:+4d} {v:4.2f} V {s:3d} {r.get('ivdd', float('nan')) * 1e9:10.3f} {r.get('ibl', float('nan')) * 1e9:9.3f} "
              f"{r.get('vx', float('nan')):7.4f} {r.get('vq', float('nan')):7.4f}  {check(ok, f'leakage {net} {c}{t} x={s}')}")

print("\n== disturb: word line closed, bit line toggles rail to rail, 50 ps edges, 60 MHz ==")
print(f"{'netlist':10s} {'point':14s} {'x':>3s} {'X min..max':>15s} {'Q min..max':>15s} {'largest move mV':>16s}")
for net, (tp, k) in NETS.items():
    pts = [("ff", 125, 1.32), ("ss", -40, 1.08), ("fs", 125, 1.08), ("sf", 125, 1.08)]
    cases = [(c, t, v, s) for c, t, v in pts for s in (0, 1)]
    rs = run_many([T.disturb(tp, c, t, v, s, **k) for c, t, v, s in cases])
    for (c, t, v, s), r in zip(cases, rs):
        g = lambda key: r.get(key, float("nan"))
        move = max(abs(g("xmax") - s * v), abs(g("xmin") - s * v), abs(g("qmax") - (1 - s) * v), abs(g("qmin") - (1 - s) * v))
        tag = check(move < 0.15, f"disturb {net} {c}{t} x={s}")
        print(f"{net:10s} {c}{t:+4d} {v:4.2f} V {s:3d} {g('xmin'):7.3f}..{g('xmax'):6.3f} {g('qmin'):7.3f}..{g('qmax'):6.3f} {move * 1e3:16.1f}  {tag}")

print("\n== power-up: supply ramp with mismatch, word line closed, 50 cells per line ==")
print(f"{'netlist':10s} {'corner':7s} {'ramp':>6s} {'cells at X=1':>12s} {'not at a rail':>13s} {'I(VDD) end nA/cell':>19s}")
for net, (tp, k) in NETS.items():
    cases = [(c, t, v, tr) for c, t, v in (("tt", 27, 1.2), ("ss", -40, 1.08), ("ff", 125, 1.32)) for tr in (1e-6, 1e-3)]
    rs = run_many([T.powerup(tp, c, t, v, tr, n=50, **k) for c, t, v, tr in cases])
    for (c, t, v, tr), r in zip(cases, rs):
        ones = sum(1 for i in range(50) if r.get(f"xe{i}", -1) > v - 0.02 and abs(r.get(f"qe{i}", 9)) < 0.02)
        zeros = sum(1 for i in range(50) if abs(r.get(f"xe{i}", 9)) < 0.02 and r.get(f"qe{i}", -1) > v - 0.02)
        bad = 50 - ones - zeros
        print(f"{net:10s} {c}{t:+4d}  {tr * 1e6:5.0f}u {ones:12d} {bad:13d} {abs(r.get('iend', float('nan'))) * 1e9 / 50:19.3f}  "
              f"{check(bad == 0, f'power-up {net} {c}{t} {tr}')}")

print("\nRESULT:", "all checks pass" if not fails else "FAILED: " + "; ".join(fails))
sys.exit(1 if fails else 0)
