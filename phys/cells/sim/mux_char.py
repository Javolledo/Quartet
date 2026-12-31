"""Step 3: characterise the 16:1 multiplexer qf_mux16, schematic and extracted, against five library mux4_1.

Usage: python3 mux_char.py <schematic netlist> <extracted netlist> <extracted netlist of the bit>
Prints the tables; exits 1 if a check fails.

Checks, with the limits used to call a pass:
  static     any input selected at either rail: output within 5 mV of the rail, reading buffer at leakage
  delay      reported, not judged: the budget belongs to the block that uses the cell
  kickback   16 inputs switching together: the bit on the select keeps its state, its storage node moves < 150 mV
  LUT read   16 bits read through the multiplexer at all 16 addresses: right value, every bit keeps its state,
             storage nodes move < 150 mV
  The movement of Q (the output of the bit, not its storage node) is reported and not judged.
"""
import sys
from common import run_many
import mux_tests as T

SCH, PEX, BIT = sys.argv[1:4]
NETS = {"schematic": T.mux(SCH), "extracted": T.mux(PEX), "5 x mux4_1": T.lib_mux16()}
PTS = [("ss", 125, 1.08), ("ss", -40, 1.08), ("tt", 27, 1.20), ("ff", -40, 1.32)]
fails = []
nan = float("nan")


def check(ok, what):
    if not ok:
        fails.append(what)
    return "ok" if ok else "FAIL"


print("== NMOS-only pass tree (4 in series) into an inverter: why the multiplexer uses transmission gates ==")
print(f"{'point':14s} {'keeper':7s} {'level reached V':>15s} {'inverter out V':>15s} {'inverter current uA':>20s}")
cases = [(c, t, v, k) for c, t, v in (("ss", -40, 1.08), ("ss", 125, 1.08), ("tt", 27, 1.2)) for k in (0, 1)]
for (c, t, v, k), r in zip(cases, run_many([T.nmos_pass(c, t, v, k) for c, t, v, k in cases])):
    print(f"{c}{t:+4d} {v:4.2f} V  {'yes' if k else 'no':7s} {r.get('vy', nan):15.3f} {r.get('vz', nan):15.3f} {abs(r.get('ibuf', nan)) * 1e6:20.2f}")

print("\n== static: selected input at a rail, all others at the opposite rail ==")
print(f"{'netlist':11s} {'point':14s} {'worst |V(Y)-rail| mV':>21s} {'worst buffer current nA':>24s} {'worst total nA':>15s}")
for net in ("schematic", "extracted"):
    for c, t, v in (("ss", 125, 1.08), ("ss", -40, 1.08), ("ff", 125, 1.32)):
        cases = [(k, val) for k in (0, 5, 10, 15) for val in (0, 1)]
        rs = run_many([T.static(NETS[net], c, t, v, k, val) for k, val in cases])
        dv = max(abs(r.get("vy", 9) - val * v) for (k, val), r in zip(cases, rs))
        ib = max(r.get("ibuf", 9) for r in rs)
        it = max(r.get("itot", 9) for r in rs)
        tag = check(dv < 0.005 and ib < (2e-6 if t == 125 else 1e-7), f"static {net} {c}{t}")
        print(f"{net:11s} {c}{t:+4d} {v:4.2f} V {dv * 1e3:21.3f} {ib * 1e9:24.3f} {it * 1e9:15.3f}  {tag}")

print("\n== data delay: buf_1 -> input pin -> Y (3 fF) -> buf_1 (5 fF). Times in ps from the input pin ==")
print(f"{'netlist':11s} {'point':14s} {'in':>3s} {'to Y r/f':>12s} {'to buffer out r/f':>18s} {'Y slew r/f':>12s} {'Y high/low V':>14s}")
for net, sub in NETS.items():
    cases = [(c, t, v, k) for c, t, v in PTS for k in (0, 15)]
    for (c, t, v, k), r in zip(cases, run_many([T.data_delay(sub, c, t, v, k) for c, t, v, k in cases])):
        g = lambda key: r.get(key, nan) * 1e12
        print(f"{net:11s} {c}{t:+4d} {v:4.2f} V {k:3d} {g('tyr'):5.0f}/{g('tyf'):<5.0f} {g('tzr'):8.0f}/{g('tzf'):<8.0f} {g('sr'):5.0f}/{g('sf'):<5.0f} "
              f"{r.get('yhi', nan):7.3f}/{r.get('ylo', nan):.3f}")
        if net != "5 x mux4_1":
            check(abs(r.get("yhi", 9) - v) < 0.005 and abs(r.get("ylo", 9)) < 0.005 and r.get("tzr") is not None and r.get("tzf") is not None,
                  f"data {net} {c}{t} in{k}")

print("\n== select delay (the cell used as look-up table): buf_1 -> select pin -> Y -> buf_1. ps from the select pin ==")
print(f"{'netlist':11s} {'point':14s} {'sel':>3s} {'to buffer out r/f':>18s}")
for net, sub in NETS.items():
    cases = [(c, t, v, b) for c, t, v in PTS[:3] for b in (0, 3)]
    for (c, t, v, b), r in zip(cases, run_many([T.select_delay(sub, c, t, v, b) for c, t, v, b in cases])):
        print(f"{net:11s} {c}{t:+4d} {v:4.2f} V {b:3d} {r.get('tzr', nan) * 1e12:8.0f}/{r.get('tzf', nan) * 1e12:<8.0f}")

print("\n== kickback: an extracted bit drives the first-level select, all 16 inputs switch together ==")
print("   X is the storage node, Q the output that drives the select. 'ideal': 50 ps edges from ideal sources;")
print("   'buf_4': each input from its own library buffer, all switching at the same instant.")
print(f"{'drive':6s} {'point':14s} {'x':>3s} {'X min..max':>15s} {'Q min..max':>15s} {'X move mV':>10s} {'Q move mV':>10s} {'state kept':>10s}")
cases = [(d, c, t, v, s) for d in ("ideal", "buf_4") for c, t, v in (("ss", -40, 1.08), ("ss", 125, 1.08), ("ff", 125, 1.32), ("ff", -40, 1.32)) for s in (0, 1)]
for (d, c, t, v, s), r in zip(cases, run_many([T.kickback(NETS["extracted"], BIT, c, t, v, s, d) for d, c, t, v, s in cases])):
    g = lambda key: r.get(key, nan)
    mx = max(abs(g("xmax") - s * v), abs(g("xmin") - s * v))
    mq = max(abs(g("qmax") - (1 - s) * v), abs(g("qmin") - (1 - s) * v))
    kept = abs(g("xend") - s * v) < 0.02 and abs(g("qend") - (1 - s) * v) < 0.02
    print(f"{d:6s} {c}{t:+4d} {v:4.2f} V {s:3d} {g('xmin'):7.3f}..{g('xmax'):6.3f} {g('qmin'):7.3f}..{g('qmax'):6.3f} {mx * 1e3:10.1f} {mq * 1e3:10.1f} "
          f"{'yes' if kept else 'NO':>10s}  {check(kept and mx < 0.15, f'kickback {d} {c}{t} x={s}')}")

print("\n== look-up table read: 16 extracted bits -> extracted multiplexer, selects count through 16 addresses (3 ns each) ==")
print(f"{'point':14s} {'table':>7s} {'wrong outputs':>13s} {'largest X move mV':>18s} {'largest Q move mV':>18s} {'bits that lost state':>21s}")
cases = [(c, t, v, tb) for c, t, v in (("ss", -40, 1.08), ("ss", 125, 1.08), ("ff", 125, 1.32), ("ff", -40, 1.32)) for tb in (0x6996, 0xAAAA, 0x8001)]
for (c, t, v, tb), r in zip(cases, run_many([T.lut_read(NETS["extracted"], BIT, c, t, v, tb) for c, t, v, tb in cases])):
    wrong = sum(1 for a in range(16) if abs(r.get(f"z{a}", 9) - ((tb >> a) & 1) * v) > 0.05)
    mx = mq = 0.0
    lost = 0
    for i in range(16):
        b = (tb >> i) & 1
        mx = max(mx, abs(r.get(f"xmax{i}", 9) - (1 - b) * v), abs(r.get(f"xmin{i}", 9) - (1 - b) * v))
        mq = max(mq, abs(r.get(f"qmax{i}", 9) - b * v), abs(r.get(f"qmin{i}", 9) - b * v))
        lost += abs(r.get(f"xend{i}", 9) - (1 - b) * v) > 0.02
    print(f"{c}{t:+4d} {v:4.2f} V  0x{tb:04X} {wrong:13d} {mx * 1e3:18.1f} {mq * 1e3:18.1f} {lost:21d}  "
          f"{check(wrong == 0 and lost == 0 and mx < 0.15, f'LUT read {c}{t} {tb:#x}')}")

print("\nRESULT:", "all checks pass" if not fails else "FAILED: " + "; ".join(fails))
sys.exit(1 if fails else 0)
