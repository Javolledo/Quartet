# Used by librelane_plugin_sram_ir.py: odb_sram_obs.py <in.odb> <out.odb> <metal.json>
#
# Cuts the Metal4 obstruction of each macro in metal.json to the rectangles given there (nm).
# OpenDB does not edit a loaded master: it is built again. It keeps its name, because the
# power analysis finds the macro's Liberty power by name (a renamed copy would draw nothing).
import json
import sys

import odb

src, dst, cuts = sys.argv[-3:]
db = odb.dbDatabase.create()
odb.read_db(db, src)
block = db.getChip().getBlock()
nm = block.getDbUnitsPerMicron() / 1000


def copy(lib, old, name, metal4):
    new = odb.dbMaster_create(lib, name)
    new.setType(old.getType())
    new.setWidth(old.getWidth())
    new.setHeight(old.getHeight())
    new.setOrigin(*old.getOrigin())
    if old.getSymmetryX():
        new.setSymmetryX()
    if old.getSymmetryY():
        new.setSymmetryY()
    if old.getSymmetryR90():
        new.setSymmetryR90()
    for t in old.getMTerms():
        term = odb.dbMTerm_create(new, t.getName(), t.getIoType(), t.getSigType())
        for p in t.getMPins():
            pin = odb.dbMPin_create(term)
            for b in p.getGeometry():
                assert b.getTechLayer() is not None, "via in a macro pin"
                odb.dbBox_create(pin, b.getTechLayer(), b.xMin(), b.yMin(), b.xMax(), b.yMax())
    n = 0
    for b in old.getObstructions():
        layer = b.getTechLayer()
        assert layer is not None, "via in a macro obstruction"
        boxes = [(b.xMin(), b.yMin(), b.xMax(), b.yMax())]
        if metal4 is not None and layer.getName() == "Metal4":
            boxes = {(max(b.xMin(), round(r[0] * nm)), max(b.yMin(), round(r[1] * nm)),
                      min(b.xMax(), round(r[2] * nm)), min(b.yMax(), round(r[3] * nm))) for r in metal4}
            boxes = [r for r in sorted(boxes) if r[0] < r[2] and r[1] < r[3]]
            n += len(boxes)
        for r in boxes:
            odb.dbBox_create(new, layer, *r)
    new.setFrozen()
    return new, n


for name, metal4 in json.load(open(cuts)).items():
    old = db.findMaster(name)
    insts = [i for i in block.getInsts() if i.getMaster().getName() == name]
    if not insts:
        continue
    lib = old.getLib()
    before = sum(1 for b in old.getObstructions() if b.getTechLayer().getName() == "Metal4")
    tmp, after = copy(lib, old, name + "_tmp", metal4)
    for i in insts:
        assert i.swapMaster(tmp)
    odb.dbMaster_destroy(old)
    new, _ = copy(lib, tmp, name, None)
    for i in insts:
        assert i.swapMaster(new)
        assert all(t.getNet() is not None for t in i.getITerms() if t.getSigType() in ("POWER", "GROUND")), "supply pin lost"
    odb.dbMaster_destroy(tmp)
    print(f"[INFO] {name}: {len(insts)} instances; Metal4 obstruction: {before} rectangles in the LEF, "
          f"{after} after the cut to the GDS")
odb.write_db(db, dst)
