"""Abutment test: the custom cells in two rows (N and FS) between library cells, in both orientations.
Usage: python3 abut.py <out.gds> <cell.gds> ..."""
import sys, os
import klayout.db as kdb

out, srcs = sys.argv[1], sys.argv[2:]
lib = os.environ["PDK_ROOT"] + "/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/gds/sg13cmos5l_stdcell.gds"
ly = kdb.Layout(); ly.dbu = 0.001
top = ly.create_cell("abut_" + os.path.basename(out).split(".")[0])
std = kdb.Layout(); std.read(lib)
cells = []
for n in ("sg13cmos5l_inv_1", "sg13cmos5l_fill_1", "sg13cmos5l_dfrbp_1", "sg13cmos5l_nand2_1", "sg13cmos5l_decap_4"):
    c = ly.create_cell(n); c.copy_tree(std.cell(n)); cells.append(c)
mine = []
for s in srcs:
    l2 = kdb.Layout(); l2.read(s)
    c = ly.create_cell(l2.top_cell().name); c.copy_tree(l2.top_cell()); mine.append(c)
prb = ly.layer(189, 4)
width = lambda c: c.bbox_per_layer(prb).width()
H = 3780
# every custom cell next to every library cell and next to itself, plain and mirrored, in a row and in the flipped row above
seq = []
for m in mine:
    for s in cells:
        seq += [(s, False), (m, False), (s, False), (m, True)]
    seq += [(m, False), (m, False), (m, True), (m, True), (m, False)]
for row in (0, 1):
    x = 0
    order = seq if row == 0 else seq[len(seq) // 2:] + seq[:len(seq) // 2]
    for c, mx in order:
        w = width(c)
        if row == 0:
            t = kdb.Trans(kdb.Trans.M90, x + w, 0) if mx else kdb.Trans(x, 0)
        else:                                            # FS row: flipped about the x axis, sitting on y = H
            t = kdb.Trans(kdb.Trans.R180, x + w, 2 * H) if mx else kdb.Trans(kdb.Trans.M0, x, 2 * H)
        top.insert(kdb.CellInstArray(c.cell_index(), t))
        x += w
ly.write(out)
print(out, "rows of", x / 1000, "um")
