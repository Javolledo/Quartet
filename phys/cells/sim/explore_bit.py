"""Step 2a: choose the topology and the sizes of the configuration bit. Prints one table."""
import os, sys
from common import run_many, CORNERS
import bit_tests as T

CAND = {
    "tg6 all min":            ("tg6", dict(wn=0.3, wp=0.3)),
    "tg6 wp=0.6 fb L=0.40":   ("tg6", dict(wn=0.3, wp=0.6, lfn=0.40, lfp=0.40)),
    "tg6 wp=0.9 fb L=0.40":   ("tg6", dict(wn=0.3, wp=0.9, lfn=0.40, lfp=0.40)),
    "tg6 wp=0.9 fb L=0.50":   ("tg6", dict(wn=0.3, wp=0.9, lfn=0.50, lfp=0.50)),
    "tg6 .3/.9 fb .15/.40":   ("tg6", dict(wn=0.3, wp=0.9, lfn=0.40, lfp=0.40, wfn=0.15, wfp=0.15)),
    "tg6 .3/.6 fb .15/.40":   ("tg6", dict(wn=0.3, wp=0.6, lfn=0.40, lfp=0.40, wfn=0.15, wfp=0.15)),
    "tg6 .3/.6 fb .15/.13":   ("tg6", dict(wn=0.3, wp=0.6, wfn=0.15, wfp=0.15)),
    "n5 fb L=0.40":           ("n5", dict(wn=0.3, wp=0.3, lfn=0.40, lfp=0.40)),
    "n6 all min":             ("n6", dict(wn=0.3, wp=0.3)),
    "n6 wn=0.4 wp=0.3":       ("n6", dict(wn=0.4, wp=0.3)),
}
only = sys.argv[1:] or list(CAND)
# all five corners at both temperatures; QUICK=1 keeps the four that decide
pts = [(c, t) for c in CORNERS for t in (-40, 125)]
if os.environ.get('QUICK') == '1':
    pts = [('ss', -40), ('fs', -40), ('sf', -40), ('ff', 125)]
print(f"{'cell':24s} {'write 1/0 worst ns (corner)':34s} {'trip1':>6s} {'trip0':>6s} {'SNM x=0':>8s} {'SNM x=1':>8s}   (1.08 V; trip and SNM: worst corner, V)")
for name in only:
    top, kw = CAND[name]
    w = run_many([T.write_tran(top, c, t, 1.08, **kw) for c, t in pts])
    ok = lambda r: r.get("tw1") is not None and r.get("tw0") is not None and abs(r.get("x1", 0) - 1.08) < 0.05 and abs(r.get("x0", 1)) < 0.05
    bad = [f"{c}{t}" for (c, t), r in zip(pts, w) if not ok(r)]
    worst1 = max(((r.get("tw1") or 9e9), f"{c}{t}") for (c, t), r in zip(pts, w))
    worst0 = max(((r.get("tw0") or 9e9), f"{c}{t}") for (c, t), r in zip(pts, w))
    wr = "FAILS at " + " ".join(bad) if bad else f"{worst1[0] * 1e9:.2f} ({worst1[1]}) / {worst0[0] * 1e9:.2f} ({worst0[1]})"
    d1 = run_many([T.write_dc(top, c, t, 1.08, 1, **kw) for c, t in pts])
    d0 = run_many([T.write_dc(top, c, t, 1.08, 0, **kw) for c, t in pts])
    s0 = run_many([T.hold_snm(top, c, t, 1.08, 0, **kw) for c, t in pts])
    s1 = run_many([T.hold_snm(top, c, t, 1.08, 1, **kw) for c, t in pts])
    g = lambda rs, k, f: f([r.get(k, float('nan')) for r in rs])
    print(f"{name:24s} {wr:34s} {g(d1, 'trip0', max):6.3f} {g(d0, 'trip0', min):6.3f} {g(s0, 'snm0', min):8.3f} {g(s1, 'snm0', min):8.3f}", flush=True)
