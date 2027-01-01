"""Lengths of the wires that Tiny Tapeout draws at the top level, from its layout. A KLayout script that pads.py runs:

    klayout -b -r wires.py -rd dir=DIR        DIR of fetch.sh; writes DIR/work/wires.json

Only the shapes of the top cell are wire: Metal3, Metal4 and the vias between them. A net is what touches, and its pins
are those of the controller, the multiplexers, the tiles and the pads that it reaches. Length = half the outline of its
polygons, less the width of 0.2 um.
"""
import json
import re

import pya

LAYERS = {"Metal3": 30, "Metal4": 50}


def lef_macros(path):
    """{macro: {pin: [(layer, [x1, y1, x2, y2])]}}"""
    macros, macro, pin, layer = {}, None, None, None
    for line in open(path):
        words = line.split()
        if not words:
            continue
        if words[0] == "MACRO":
            macro = words[1]
            macros[macro] = {}
        elif words[0] == "PIN":
            pin = words[1]
        elif words[0] == "LAYER" and macro:
            layer = words[1]
        elif words[0] == "OBS" or (words[0] == "END" and words[1:] == [pin]):
            pin = None
        elif words[0] == "RECT" and pin and layer in LAYERS:
            macros[macro].setdefault(pin, []).append((layer, [float(x) for x in words[1:5]]))
    return macros


folder = dir                                                    # noqa: F821, given by -rd
layout = pya.Layout()
layout.read(f"{folder}/oas/tt_ihp_wrapper.oas")
top = layout.top_cell()
macros = {}
for name in ("tt_ctrl", "tt_mux", "tt_um_factory_test"):
    macros.update(lef_macros(f"{folder}/ol2/tt_top/lef/{name}.lef"))
macros.update(lef_macros(f"{folder}/pdk/io.lef"))

region = {}
for name, number in LAYERS.items():
    merged = pya.Region(top.shapes(layout.layer(number, 0)))
    merged.merge()
    region[name] = list(merged.each())

parent, grid, CELL = {}, {}, 20_000


def root(a):
    while parent.setdefault(a, a) != a:
        parent[a] = parent[parent[a]]
        a = parent[a]
    return a


def join(a, b):
    parent[root(a)] = root(b)


def squares(box):
    return ((x, y) for x in range(box.left // CELL, box.right // CELL + 1)
            for y in range(box.bottom // CELL, box.top // CELL + 1))


def hit(name, box):
    """The polygons of a layer that touch the box."""
    found, probe = set(), pya.Region(box)
    for x, y in squares(box):
        for i in grid.get((name, x, y), ()):
            if region[name][i].bbox().touches(box) and not pya.Region(region[name][i]).interacting(probe).is_empty():
                found.add((name, i))
    return sorted(found)


for name, polygons in region.items():
    for i, polygon in enumerate(polygons):
        for x, y in squares(polygon.bbox()):
            grid.setdefault((name, x, y), []).append(i)

for instance in top.each_inst():
    if layout.cell(instance.cell_index).name.startswith("VIA_Via3"):
        c = instance.bbox().center()
        box = pya.Box(c.x - 10, c.y - 10, c.x + 10, c.y + 10)
        found = hit("Metal3", box) + hit("Metal4", box)
        for other in found[1:]:
            join(found[0], other)

pins = []
for instance in top.each_inst():
    cell = layout.cell(instance.cell_index).name
    # every tile has its pins where the factory test has them
    macro = cell if cell in macros else "tt_um_factory_test" if cell.startswith("tt_um_") else None
    if macro is None:
        continue
    for pin, rects in macros[macro].items():
        if cell.startswith("sg13") and pin not in ("p2c", "c2p", "c2p_en"):
            continue
        if cell.startswith("tt_um_") and not re.match("ui_in|uo_out|uio_", pin):
            continue
        first = None
        for layer, rect in rects:
            box = instance.trans.trans(pya.Box(*(round(v / layout.dbu) for v in rect)))
            for shape in hit(layer, box):
                if first is None:
                    first = shape
                    pins.append((cell, pin, shape))
                else:
                    join(first, shape)

length = {}
for name, polygons in region.items():
    for i, polygon in enumerate(polygons):
        length[root((name, i))] = length.get(root((name, i)), 0) + (polygon.perimeter() / 2 - 200) / 1000
nets = {}
for cell, pin, shape in pins:
    nets.setdefault(root(shape), []).append((cell, pin))
with open(f"{folder}/work/wires.json", "w") as out:
    json.dump([{"um": round(length[key], 1), "pins": found} for key, found in nets.items()], out)
