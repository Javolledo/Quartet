"""stripes.py <run folder>: the power stripes over the memories, on the real shapes of the final GDS.
Run it with phys/tools/venv-tt/bin/python.

The LEF of a memory calls almost all its Metal4 an obstruction, so the flow reports the stripes on it as overlaps, and LVS, which
sees the memory as a black box, cannot tell if one shorts something. Here, in each memory:
  1. each Metal4 column that a stripe touches has the label of the net of the stripe: VDD! or VDDARRAY! for VPWR, VSS! for VGND
  2. each stripe is the one of the DEF, no other Metal4 of the tile is over it, and each of the three nets has a stripe
  3. inside, from Metal1 to Metal4, each label is one net, and no supply is joined to the ground
Then one stripe is moved by one column, and check 1 has to find it. Exit code 1 if something fails."""
import glob
import re
import sys

import klayout.db as db

WANT = {"VDD!": "VPWR", "VDDARRAY!": "VPWR", "VSS!": "VGND"}
M4, TEXT = (50, 0), (50, 25)
STACK = [(8, 0), (19, 0), (10, 0), (29, 0), (30, 0), (49, 0), M4]          # Metal1, Via1, ... Metal4

ly = db.Layout()
ly.read(glob.glob(sys.argv[1] + "/runs/wokwi/final/gds/*.gds")[0])
top = ly.top_cell()
memories = [i for i in top.each_inst() if i.cell.name.startswith("RM_IHPSG13_")]
if not memories:
    print("  no memories, nothing to check")
    sys.exit(0)


def texts(cell):
    it, found = cell.begin_shapes_rec(ly.layer(*TEXT)), []
    while not it.at_end():
        if it.shape().is_text():
            p = it.trans() * it.shape().text.trans.disp
            found.append((it.shape().text.string, db.Point(p.x, p.y)))
        it.next()
    return found


def named(region, labels):
    return [(p, {s for s, at in labels if p.inside(at)}) for p in region.merged().each()]


# The stripes of each net in the DEF, and the Metal4 of the tile in the GDS, without the memories
stripes, net = {n: db.Region() for n in set(WANT.values())}, None
text = open(glob.glob(sys.argv[1] + "/runs/wokwi/final/def/*.def")[0]).read()
for line in text[text.index("\nSPECIALNETS"):text.index("END SPECIALNETS")].splitlines():
    if m := re.match(r"\s*- (\S+)", line):
        net = m[1]
    if m := re.search(r"Metal4 (\d+) \+ SHAPE \w+ \( (\S+) (\S+) \) \( (\S+) (\S+) \)", line):
        w, x, y, x2, y2 = (m[1], m[2], m[3], m[2] if m[4] == "*" else m[4], m[3] if m[5] == "*" else m[5])
        stripes[net].insert(db.Path([db.Point(int(x), int(y)), db.Point(int(x2), int(y2))], int(w)))
wires = []
for p in db.Region(top.shapes(ly.layer(*M4))).merged().each():
    wires.append((p, {n for n, r in stripes.items() if (db.Region(p) - r).is_empty()}))
columns = {c: named(db.Region(ly.cell(c).begin_shapes_rec(ly.layer(*M4))), texts(ly.cell(c))) for c in {i.cell.cell_index() for i in memories}}


def check(memory, moved=0):
    """(stripes, errors); moved: sideways shift of the first stripe, in database units"""
    errors, used, n = [], set(), 0
    here = [(p.transformed(memory.trans), names) for p, names in columns[memory.cell.cell_index()]]
    for wire, nets in wires:
        if not wire.bbox().overlaps(memory.bbox()):
            continue
        x = wire.bbox().center().x * ly.dbu
        if len(nets) != 1 or not nets <= set(WANT.values()):
            errors.append(f"Metal4 at x = {x:.2f} over the memory that is no stripe of the DEF")
            continue
        net = min(nets)
        shape = db.Region(wire.moved(moved, 0) if n == 0 else wire)
        n += 1
        touched = [names for p, names in here if not (shape & db.Region(p)).is_empty()]
        for names in touched:
            if len(names) != 1 or WANT.get(min(names)) != net:
                errors.append(f"{net} stripe at x = {x:.2f} on a column with the labels {sorted(names)}")
            used |= names
        if not touched:
            errors.append(f"{net} stripe at x = {x:.2f} on no column")
    errors += [f"no stripe on {s}" for s in sorted(WANT.keys() - used)]
    return n, errors


def inside(cell):
    """the three labels are three nets of metal"""
    net = db.LayoutToNetlist(db.RecursiveShapeIterator(ly, cell, []))
    layers = [net.make_layer(ly.layer(*l), "m%d" % l[0]) for l in STACK]
    for l in layers:
        net.connect(l)
    for a, b in zip(layers, layers[1:]):
        net.connect(a, b)
    net.extract_netlist()
    found = {s: {net.probe_net(layers[-1], p).cluster_id for name, p in texts(cell) if name == s} for s in WANT}
    errors = [f"inside the memory {s} is {len(ids)} nets" for s, ids in found.items() if len(ids) != 1]
    if (found["VDD!"] | found["VDDARRAY!"]) & found["VSS!"]:
        errors.append("inside the memory a supply is joined to the ground")
    return errors


total, failed = 0, []
for m in memories:
    n, errors = check(m)
    total += n
    failed += [f"memory at x = {m.dbbox().left:.2f}: {e}" for e in errors]
for c in columns:
    failed += inside(ly.cell(c))
m = memories[0]
lanes = sorted((p.bbox().center().x, min(names)) for p, names in columns[m.cell.cell_index()] if len(names) == 1)
step = min(b[0] - a[0] for a, b in zip(lanes, lanes[1:]) if WANT.get(a[1]) != WANT.get(b[1]))
planted = [e for e in check(m, step)[1] if "on a column with the labels" in e]
if not planted:
    failed.append("the planted error was not found")
print(f"  {len(memories)} memories, {total} stripes over them, {len(failed)} errors; "
      f"planted error, a stripe moved by {step * ly.dbu:.2f} um: " + ("found" if planted else "NOT FOUND"))
print("\n".join("  " + e for e in failed[:10] + planted[:1]))
print("STRIPES " + ("FAILED" if failed else "PASSED"))
sys.exit(bool(failed))
