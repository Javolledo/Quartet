"""Copy one cell of a GDS library into its own file. Usage: python3 cellgds.py <library.gds> <cell> <out.gds>"""
import sys
import klayout.db as kdb

lib = kdb.Layout()
lib.read(sys.argv[1])
out = kdb.Layout()
out.dbu = lib.dbu
out.create_cell(sys.argv[2]).copy_tree(lib.cell(sys.argv[2]))
out.write(sys.argv[3])
