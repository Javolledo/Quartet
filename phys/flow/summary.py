#!/usr/bin/env python3
"""summary.py <run folder> [--json file]: numbers of a harden.sh run, finished or not.

Prints a short table and writes everything as JSON. Only the standard library.
A check that did not run is reported as "NOT RUN", never as clean.
"""
import argparse
import glob
import json
import os
import re
import xml.etree.ElementTree as ET

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("run")
ap.add_argument("--json")
args = ap.parse_args()
RUN = os.path.abspath(args.run)
LL = os.path.join(RUN, "runs/wokwi")
NOT_RUN = "NOT RUN"


def text(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def seconds(hms):
    h, m, s = hms.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def mib(s):
    m = re.match(r"([\d.]+)\s*([KMGT]?)i?B", str(s))
    return float(m[1]) * {"": 2**-20, "K": 2**-10, "M": 1, "G": 1024, "T": 2**20}[m[2]] if m else 0.0


# ---- steps: time, and peak memory ---------------------------------------------------
# rss: largest single process, as LibreLane measures it (it rounds: "1GiB").
# mem: all the processes of the run together, sampled once a second by harden.sh.
samples = [tuple(map(int, l.split())) for l in text(f"{RUN}/memory.txt").splitlines() if len(l.split()) == 2]
steps, metrics = [], {}
dirs = sorted((d for d in glob.glob(f"{LL}/[0-9]*-*") if os.path.isdir(d)),
              key=lambda d: int(os.path.basename(d).split("-")[0]))
for d in dirs:
    n, name = os.path.basename(d).split("-", 1)
    rt = f"{d}/runtime.txt"
    done = os.path.exists(rt)
    st = {"n": int(n), "step": name, "finished": done}
    if done:
        st["time_s"] = round(seconds(text(rt)), 2)
        end = os.path.getmtime(rt)
        inside = [m for t, m in samples if end - st["time_s"] - 1 <= t <= end]
        st["mem_mib"] = round(max(inside) / 2**20) if inside else None
    peaks = [mib(load(p).get("peak_resources", {}).get("memory_rss", 0))
             for p in glob.glob(f"{d}/**/*process_stats.json", recursive=True)]
    st["rss_mib"] = round(max(peaks)) if peaks else None
    steps.append(st)
    metrics = load(f"{d}/state_out.json").get("metrics") or metrics
metrics = load(f"{LL}/final/metrics.json") or metrics
config = load(f"{LL}/resolved.json")
M = metrics.get


def last(pattern, finished=True):
    """Folder of the last step whose name matches."""
    ok = [d for d, s in zip(dirs, steps) if re.fullmatch(pattern, s["step"]) and (s["finished"] or not finished)]
    return ok[-1] if ok else None


out = {"run": os.path.basename(RUN), "design": config.get("DESIGN_NAME"),
       "clock_period_ns": config.get("CLOCK_PERIOD"), "flow_finished": os.path.exists(f"{LL}/final/metrics.json"),
       "last_step": steps[-1]["step"] if steps else None}

# ---- area ---------------------------------------------------------------------------
core, macros, std = M("design__core__area"), M("design__instance__area__macros", 0), M("design__instance__area__stdcell")
area = {k.split("class:")[1]: v for k, v in metrics.items() if k.startswith("design__instance__area__class:")}
count = {k.split("class:")[1]: v for k, v in metrics.items() if k.startswith("design__instance__count__class:")}
synth = re.findall(r"Chip area for (?:top )?module '\S+': ([\d.]+)",
                   text((last("yosys-synthesis") or "") + "/reports/stat.rpt"))
if core and std is not None:
    out["area_um2"] = {
        "die": M("design__die__area"), "core": core, "macros": macros,
        "synthesis_cells": float(synth[-1]) if synth else None,
        "stdcells": std, "stdcells_utilisation_of_free_core": round(std / (core - macros), 4),
        "total_utilisation": round((std + macros) / core, 4), "by_type": area, "count_by_type": count,
        "hold_buffers": M("design__instance__count__hold_buffer"), "setup_buffers": M("design__instance__count__setup_buffer"),
    }

# ---- timing: only the STA after routing counts as sign-off --------------------------
sta = last("openroad-stapostpnr")
corners = {}
for c in sorted({k.split("corner:")[1] for k in metrics if k.startswith("timing__setup__ws__corner:")}):
    if not sta and c != config.get("DEFAULT_CORNER"):
        continue  # before the sign-off STA only this corner is kept up to date
    g = lambda k: M(f"{k}__corner:{c}")
    corners[c] = {
        "setup_ws_ns": g("timing__setup__ws"), "hold_ws_ns": g("timing__hold__ws"),
        "setup_reg2reg_ws_ns": g("timing__setup_r2r__ws"), "hold_reg2reg_ws_ns": g("timing__hold_r2r__ws"),
        "setup_violations": g("timing__setup_vio__count"), "hold_violations": g("timing__hold_vio__count"),
        "max_slew_violations": g("design__max_slew_violation__count"),
        "max_cap_violations": g("design__max_cap_violation__count"),
        "max_fanout_violations": g("design__max_fanout_violation__count"),
    }
out["timing_source"] = "after routing, extracted wires" if sta else "ESTIMATED: the sign-off STA did not run"
out["timing"] = corners

# ---- checks -------------------------------------------------------------------------
checks = {}


def check(name, step, key, why=""):
    ran = last(step) is not None and M(key) is not None
    checks[name] = {"result": M(key) if ran else NOT_RUN, "note": why}


drt = r"openroad-(detailedrouting|repairantennaspostdrt)"
check("routing DRC", drt, "route__drc_errors")
# The first CheckAntennas step looks at the global route: only the one after routing ("-1") counts
check("antenna nets", r"openroad-checkantennas-\d+", "antenna__violating__nets", "OpenROAD, after routing")
check("LVS errors", "netgen-lvs", "design__lvs_error__count", "Netgen; SRAM macros are black boxes")
lvs = text((last("netgen-lvs") or "") + "/reports/lvs.netgen.rpt")
if lvs:
    checks["LVS errors"]["note"] += "; it says: " + (re.findall(r"Final result:\s*\n?(.*)", lvs) or ["NO FINAL RESULT"])[-1].strip()
check("disconnected pins", "odb-reportdisconnectedpins", "design__critical_disconnected_pin__count", "critical ones")
check("Magic DRC", "magic-drc", "magic__drc_error__count", "off in the TT SRAM example")
check("illegal overlaps", "magic-spiceextraction", "magic__illegal_overlap__count",
      "" if config.get("ERROR_ON_ILLEGAL_OVERLAPS", True) else "WAIVED in config.json")
check("Yosys checks, before opt.", "yosys-synthesis", "synthesis__check_error__count",
      "" if config.get("ERROR_ON_SYNTH_CHECKS", True) else "WAIVED in config.json")
kinds = re.findall(r'feedback add "([^"]+)"', text((last("magic-spiceextraction") or "") + "/feedback.txt"))
if kinds:
    checks["illegal overlaps"]["note"] += "; " + ", ".join(f"{kinds.count(k)} x {k}" for k in sorted(set(kinds)))
chk = re.findall(r"Found and reported (\d+) problems", text((last("yosys-synthesis") or "") + "/reports/chk.rpt"))
checks["Yosys checks, final netlist"] = {"result": int(chk[-1]) if chk else NOT_RUN, "note": ""}
check("lint errors", "verilator-lint", "design__lint_error__count")
# Violations that LibreLane reports at the end and that make harden.sh fail
log = re.sub(r"^\[[\d:]+\] \w+ +|  +\S+\.py:\d+ *$|^ +| +$", "", text(f"{RUN}/harden.log"), flags=re.M)
deferred = re.search(r"One or more deferred errors were\s+encountered:(.*?)LibreLane will now quit", log, re.S)
out["deferred_errors"] = " ".join(deferred[1].split()) if deferred else None
out["hardening_failed"] = "harden failed" in log

pre = {}
try:
    for case in ET.parse(f"{RUN}/precheck_reports/results.xml").getroot().iter("testcase"):
        err = case.find("error")
        pre[case.get("name")] = {"result": "pass" if err is None else "FAIL: " + (err.get("message") or ""),
                                 "time_s": float(case.get("time") or 0)}
except (OSError, ET.ParseError):
    pass
status = text(f"{RUN}/precheck_status.txt").strip()
out["precheck"] = {"result": status if pre and status else NOT_RUN, "checks": pre}
out["checks"] = checks

# ---- wires and congestion -----------------------------------------------------------
drt = load((last("openroad-detailedrouting") or "") + "/or_metrics_out.json")
out["wires"] = {"length_um": M("route__wirelength"), "vias": M("route__vias"),
                "global_route_estimate_um": M("global_route__wirelength"),
                "drc_by_iteration": [drt[f"route__drc_errors__iter:{i}"] for i in range(100)
                                     if f"route__drc_errors__iter:{i}" in drt]}
congestion, grt = {}, last("openroad-globalrouting")
if grt:
    report = text(f"{grt}/openroad-globalrouting.log").split("Final congestion report")[-1]
    for m in re.finditer(r"^(\w+)\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", report, re.M):
        congestion[m[1]] = {"resource": int(m[2]), "demand": int(m[3]), "usage_pct": float(m[4]),
                            "max_h_overflow": int(m[5]), "max_v_overflow": int(m[6]), "total_overflow": int(m[7])}
out["congestion"] = congestion

# ---- IR drop ------------------------------------------------------------------------
ir, d = {}, last("(openroad|project).*irdropreport")
if d:
    for part in text(f"{d}/irdrop.rpt").split("+ analyze_power_grid")[1:]:
        net = re.search(r"Net\s*:\s*(\S+)", part)
        g = lambda k: (lambda m: float(m[1]) if m else None)(re.search(k + r"\s*:\s*([\d.e+-]+)", part))
        if net:
            ir[net[1]] = {"worst_drop_mv": round((g("Worstcase IR drop") or 0) * 1000, 4),
                          "total_power_mw": round((g("Total power") or 0) * 1000, 4),
                          "all_shapes_connected": "are connected" in part,
                          "says": (re.findall(r".*are connected.*", part) or ["NOT CONNECTED"])[0].strip()}
out["ir_drop"] = ir or NOT_RUN

# ---- configuration latches (latch_check.sh) -----------------------------------------
out["latches"] = re.findall(r"^(LATCH .*|latch paths: .*|  (?:slow|typ|fast) +(?:setup|hold) .*below 0 .*)$", text(f"{RUN}/latch.txt"), re.M)

# ---- wires.sh and stripes.py --------------------------------------------------------
out["wires_15_pct"] = text(f"{RUN}/wires.txt").splitlines()
out["stripes"] = text(f"{RUN}/stripes.txt").splitlines()

# ---- time and memory ----------------------------------------------------------------
stamps = dict((l.split()[0], int(l.split()[1])) for l in text(f"{RUN}/times.txt").splitlines() if l.strip())
out["steps"] = steps
out["time_s"] = {"hardening": stamps.get("hardened", 0) - stamps.get("start", 0) if "hardened" in stamps else None,
                 "precheck": stamps["prechecked"] - stamps["hardened"] if "prechecked" in stamps else None}
out["peak_memory_mib"] = round(max(m for _, m in samples) / 2**20) if samples else None

if args.json:
    with open(args.json, "w") as f:
        json.dump(out, f, indent=1)


# ---- table --------------------------------------------------------------------------
def num(v, fmt="{:,.0f}"):
    return "-" if v is None else fmt.format(v)


print(f"== {out['run']}: {out['design']}, clock {out['clock_period_ns']} ns; flow "
      + (f"FAILED: {out['deferred_errors'] or 'last step ' + str(out['last_step'])}" if out["hardening_failed"] else
         "finished" if out["flow_finished"] else f"NOT FINISHED, last step {out['last_step']}"))
a = out.get("area_um2")
if a:
    print(f"area um2: core {num(a['core'])}, macros {num(a['macros'])}, cells after synthesis {num(a['synthesis_cells'])}, "
          f"final cells without fill {num(a['stdcells'])}")
    print(f"utilisation: {a['stdcells_utilisation_of_free_core']:.1%} of the core left by the macros, "
          f"{a['total_utilisation']:.1%} with macros; hold buffers {num(a['hold_buffers'])}")
    for k, v in sorted(area.items(), key=lambda kv: -kv[1]):
        print(f"  {k:32} {v:12,.0f} um2 {count.get(k, 0):8,} cells")
print(f"timing ({out['timing_source']}), ns")
print(f"  {'corner':24}{'setup':>9}{'hold':>9}{'set.vio':>9}{'hold.vio':>9}{'slew':>7}{'cap':>6}{'fanout':>8}")
for c, t in corners.items():
    print(f"  {c:24}{num(t['setup_ws_ns'], '{:.3f}'):>9}{num(t['hold_ws_ns'], '{:.3f}'):>9}{num(t['setup_violations']):>9}"
          f"{num(t['hold_violations']):>9}{num(t['max_slew_violations']):>7}{num(t['max_cap_violations']):>6}"
          f"{num(t['max_fanout_violations']):>8}")
print("configuration latches, which that STA does not time")
if out["latches"]:
    print("\n".join("  " + line.strip() for line in out["latches"]))
else:
    print(f"  {NOT_RUN}: latch_check.sh")
print("timing with the resistance and the capacitance of all wires x 0.85 and x 1.15, ns (information)")
print("\n".join(out["wires_15_pct"]) or f"  {NOT_RUN}: wires.sh")
print("checks")
for k, v in checks.items():
    print(f"  {k:32}{v['result']!s:>9}  {v['note']}")
print(f"  {'Tiny Tapeout precheck':32}{out['precheck']['result']:>9}")
for k, v in pre.items():
    print(f"    {k:40} {v['result']}  ({v['time_s']:.0f} s)")
print("power stripes over the memories, on the shapes of the GDS")
print("\n".join(out["stripes"]) or f"  {NOT_RUN}: stripes.py")
w = out["wires"]
print(f"wires: {num(w['length_um'])} um, {num(w['vias'])} vias; routing DRC by iteration {w['drc_by_iteration']}")
for k, v in congestion.items():
    print(f"  {k:10} {v['usage_pct']:6.2f}% used, overflow H {v['max_h_overflow']} V {v['max_v_overflow']} total {v['total_overflow']}")
if ir:
    for k, v in ir.items():
        print(f"IR drop {k}: worst {v['worst_drop_mv']} mV, power {v['total_power_mw']} mW, "
              + ("all shapes connected" if v["all_shapes_connected"] else "NOT ALL CONNECTED"))
else:
    print(f"IR drop: {NOT_RUN}")
t = out["time_s"]
print(f"time: hardening {num(t['hardening'])} s, precheck {num(t['precheck'])} s; peak memory {num(out['peak_memory_mib'])} MiB")
print(f"  {'slowest steps':36}{'s':>8}{'MiB all':>9}{'MiB 1 proc':>12}")
for s in sorted((s for s in steps if s["finished"]), key=lambda s: -s["time_s"])[:12]:
    print(f"  {s['n']:02d} {s['step']:33}{s['time_s']:8.1f}{num(s['mem_mib']):>9}{num(s['rss_mib']):>12}")
