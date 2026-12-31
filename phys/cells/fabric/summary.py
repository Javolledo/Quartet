"""One line of results from a LibreLane run directory. Usage: summary.py <run dir> <label> <util>"""
import json, sys, glob, os

run, kind, util = sys.argv[1:4]
m = {}
for f in sorted(glob.glob(f"{run}/*/state_out.json"), key=os.path.getmtime):
    try:
        m.update(json.load(open(f)).get("metrics", {}))
    except Exception:
        pass
steps = sorted(glob.glob(f"{run}/[0-9]*"))
last = os.path.basename(steps[-1]) if steps else "none"
g = lambda *ks: next((m[k] for k in ks if k in m), "?")
print(f"{kind} util {util}%: die {g('design__die__area')} um2, core {g('design__core__area')} um2, "
      f"cells {g('design__instance__area__stdcell', 'design__instance__area')} um2 "
      f"({g('design__instance__count__stdcell', 'design__instance__count')}), "
      f"route DRC {g('route__drc_errors')}, wire {g('route__wirelength')} um, antenna nets {g('antenna__violating__nets')}, "
      f"KLayout DRC {g('klayout__drc_error__count')}, LVS {g('design__lvs_error__count')}, last step {last}")
