"""Negative test: copy a cell with one source/drain contact moved by 60 nm. The DRC must report it;
a deck that finds nothing here would prove nothing when it finds nothing on the real cell.
Usage: python3 negative.py <in.gds> <out.gds>"""
import sys
import klayout.db as kdb

ly = kdb.Layout()
ly.read(sys.argv[1])
top = ly.top_cell()
shapes = top.shapes(ly.layer(6, 0))                       # Cont.drawing
# a contact of a transistor: not one of the tie contacts on the rails
victim = next(s for s in shapes.each() if 500 < s.box.center().y < 3300)
box = victim.box.moved(60, 0)
shapes.erase(victim)
shapes.insert(box)
top.name = "neg_" + top.name
ly.write(sys.argv[2])
print("moved one contact by 60 nm:", sys.argv[2])
