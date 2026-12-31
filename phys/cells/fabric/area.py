"""Step 5: area of the block and of one logic element, from the areas of the drawn cells and of the library.

Cell area only, the same measure as prototype/tools/synth.sh (no placement, no wires), so that the numbers
compare with the 32,570 um2 (latches) and 54,265 um2 (flip-flops) of the prototype. The placed and routed
areas, when pnr.txt exists, are printed after it.
Usage: python3 area.py <results dir>      (reads fabric_cells.txt and pnr.txt there, and ../*.lef)
"""
import os, re, sys

res = sys.argv[1]
out = os.path.dirname(os.path.abspath(res))
lib = open(os.environ["PDK_ROOT"] + "/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib").read()
area = {m.group(1): float(m.group(2)) for m in re.finditer(r"cell \((\w+)\) \{\s*area : ([\d.]+)", lib)}
for c in ("qf_cfgbit", "qf_mux16"):
    w, h = re.search(r"SIZE ([\d.]+) BY ([\d.]+)", open(f"{out}/{c}.lef").read()).groups()
    area[c] = float(w) * float(h)
REF_LATCH, REF_FF, NLE = 32570.0, 54265.0, 16

print("== cell against the library cells that do the same job ==")
for mine, what, ref in (("qf_cfgbit", "sg13cmos5l_dlhrq_1 (latch with reset, the prototype's choice)", area["sg13cmos5l_dlhrq_1"]),
                        ("qf_cfgbit", "sg13cmos5l_dlhq_1 (latch without reset)", area["sg13cmos5l_dlhq_1"]),
                        ("qf_mux16", "5 x sg13cmos5l_mux4_1", 5 * area["sg13cmos5l_mux4_1"]),
                        ("qf_mux16 + buf_1", "5 x sg13cmos5l_mux4_1", 5 * area["sg13cmos5l_mux4_1"])):
    a = area["qf_mux16"] + area["sg13cmos5l_buf_1"] if "+" in mine else area[mine]
    print(f"{mine:18s} {a:8.2f} um2   {what:62s} {ref:8.2f} um2   x{ref / a:.2f}")

counts = dict(kv.split(":") for kv in open(f"{res}/fabric_cells.txt").read().split() if ":" in kv)
total = 0.0
print("\n== the block built from the cells (fabric/gen.py), cell area ==")
for c, n in sorted(counts.items(), key=lambda kv: -int(kv[1]) * area[kv[0]]):
    a = int(n) * area[c]
    total += a
    print(f"{c:24s} {int(n):5d} x {area[c]:8.3f} = {a:9.1f} um2")
print(f"{'total':24s} {'':16s}   {total:9.1f} um2    per logic element {total / NLE:7.1f} um2")
print(f"\nprototype, latches      {REF_LATCH:9.0f} um2    per logic element {REF_LATCH / NLE:7.0f} um2    x{REF_LATCH / total:.2f}")
print(f"prototype, flip-flops   {REF_FF:9.0f} um2    per logic element {REF_FF / NLE:7.0f} um2    x{REF_FF / total:.2f}")
need = REF_LATCH / 3
print(f"three times denser than the latch version would need {need:.0f} um2: the bits alone take "
      f"{int(counts['qf_cfgbit']) * area['qf_cfgbit']:.0f} and the multiplexers {int(counts['qf_mux16']) * area['qf_mux16']:.0f}")

if os.path.exists(f"{res}/pnr.txt"):
    print("\n== placed and routed (LibreLane, fabric/pnr.sh) ==")
    print(open(f"{res}/pnr.txt").read().strip())
