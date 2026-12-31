"""Draw the cells and write GDS, the reference netlist (CDL), the simulation netlist (SPICE) and LEF.
The pin capacitances and the antenna areas of the LEF come from the transistor list of each cell.

Usage: python3 draw.py <out dir> [cell ...]
"""
import os, sys
import klayout.db as kdb
from row import new_layout, H, L
import bit

CELLS = {"qf_cfgbit": lambda ly: bit.draw(ly)}
try:
    import mux
    CELLS.update(mux.CELLS)
except ImportError:
    pass


def netlists(c, out):
    pins = [p for p in c.pins if p not in ("VDD", "VSS")] + ["VDD", "VSS"]
    cdl = [f".SUBCKT {c.name} {' '.join(pins)}"]
    sp = [f".subckt {c.name} {' '.join(pins)}"]
    for i, (typ, d, g, s, b, w, l) in enumerate(c.devices):
        cdl.append(f"M{typ.upper()}{i} {d} {g} {s} {b} sg13_lv_{typ}mos m=1 w={w / 1000:g}u l={l / 1000:g}u ng=1")
        sp.append(f"X{typ}{i} {d} {g} {s} {b} sg13_lv_{typ}mos w={w / 1000:g}u l={l / 1000:g}u ng=1 m=1")
    open(f"{out}/{c.name}.cdl", "w").write("\n".join(cdl) + "\n.ENDS\n")
    open(f"{out}/{c.name}.spice", "w").write(f"* {c.name}: schematic netlist, no parasitics\n" + "\n".join(sp) + "\n.ends\n")


def lef(c, out, obs_layers=("Metal1",)):
    um = lambda v: f"{v / 1000:.3f}"
    s = ["VERSION 5.7 ;", "BUSBITCHARS \"[]\" ;", "DIVIDERCHAR \"/\" ;", "", f"MACRO {c.name}", "  CLASS CORE ;",
         "  ORIGIN 0 0 ;", f"  FOREIGN {c.name} 0 0 ;", f"  SIZE {um(c.w)} BY {um(H)} ;", "  SYMMETRY X Y ;", "  SITE CoreSite ;"]
    for name, (layer, boxes, direction, use) in c.lef_pins.items():
        s += [f"  PIN {name}", f"    DIRECTION {direction} ;", f"    USE {use} ;"]
        if use in ("POWER", "GROUND"):
            s.append("    SHAPE ABUTMENT ;")
        gate, diff = c.antenna.get(name, (0, 0))          # um2 of gate oxide and of diffusion on the pin
        if diff:
            s.append(f"    ANTENNADIFFAREA {diff:.4f} LAYER {layer} ;")
        if gate:
            s += ["    ANTENNAMODEL OXIDE1 ;", f"      ANTENNAGATEAREA {gate:.4f} LAYER {layer} ;"]
        s += ["    PORT", f"      LAYER {layer} ;"]
        s += [f"        RECT {um(x0)} {um(y0)} {um(x1)} {um(y1)} ;" for x0, y0, x1, y1 in boxes]
        s += ["    END", f"  END {name}"]
    # obstructions: every piece of metal that is not a pin of the LEF
    s.append("  OBS")
    for layer in obs_layers:
        reg = kdb.Region(c.c.begin_shapes_rec(c.ly.layer(*L[layer])))
        for pl, boxes, _, _ in c.lef_pins.values():
            if pl == layer:
                reg -= kdb.Region([kdb.Box(*b) for b in boxes])
        reg.merge()
        rects = [b for p in reg.each() for b in kdb.Region(p).decompose_trapezoids_to_region().each()]
        if rects:
            s.append(f"      LAYER {layer} ;")
            s += [f"        RECT {um(b.bbox().left)} {um(b.bbox().bottom)} {um(b.bbox().right)} {um(b.bbox().top)} ;" for b in rects]
    s += ["  END", f"END {c.name}", "", "END LIBRARY", ""]
    open(f"{out}/{c.name}.lef", "w").write("\n".join(s))


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for name in sys.argv[2:] or CELLS:
        ly = new_layout()
        c = CELLS[name](ly)
        ly.write(f"{out}/{name}.gds")
        netlists(c, out)
        lef(c, out, ("Metal1", "Metal2", "Metal3") if any(l != "Metal1" for l, *_ in c.pins.values()) or getattr(c, "metals", 1) > 1 else ("Metal1",))
        bb = c.c.bbox_per_layer(ly.layer(*L["prBoundary"]))
        print(f"{name}: {bb.width() / 1000:.2f} x {bb.height() / 1000:.2f} um = {bb.width() * bb.height() / 1e6:.3f} um2, {len(c.devices)} transistors")
