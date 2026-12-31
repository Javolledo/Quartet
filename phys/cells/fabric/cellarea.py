"""Cell area of a LibreLane run by kind of cell, from its last netlist and the Liberty areas. Fill and decap
cells are listed apart and left out of the total. Usage: cellarea.py <run dir>"""
import re, sys, glob, os, collections
run = sys.argv[1]
lib = open(os.environ["PDK_ROOT"] + "/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib").read()
area = {m.group(1): float(m.group(2)) for m in re.finditer(r"cell \((\w+)\) \{\s*area : ([\d.]+)", lib)}
area.update(qf_cfgbit=9.072, qf_mux16=107.0496)          # layout/views.py
nl = glob.glob(f"{run}/final/nl/*.v") or sorted(glob.glob(f"{run}/*/*.nl.v"), key=os.path.getmtime)[-1:]
if not nl:
    sys.exit(0)
txt = open(nl[0]).read()
cnt = collections.Counter(re.findall(r"^\s*(sg13cmos5l_\w+|qf_\w+)\s+\S+\s*\(", txt, re.M))
grp = collections.defaultdict(lambda: [0, 0.0])
for c, n in cnt.items():
    k = "fill/decap" if re.search(r"fill|decap", c) else ("antenna diode" if "antenna" in c else ("buffers/inverters" if re.search(r"_(buf|inv|dlygate)", c) else ("latch/bit" if re.search(r"dlh|dll|cfgbit", c) else ("flip-flop" if "df" in c else ("mux" if "mux" in c else "other logic")))))
    grp[k][0] += n; grp[k][1] += n * area[c]
tot = sum(a for k, (n, a) in grp.items() if k != "fill/decap")
print("cells: " + " ".join(f"{k} {n} / {a:.0f} um2;" for k, (n, a) in sorted(grp.items())) + f" total without fill {tot:.0f} um2")
