"""How long a signal takes from a pad of the chip to our tile and back, in Tiny Tapeout on IHP SG13CMOS5L.

    phys/flow/pads/fetch.sh DIR                  the public files, into a new folder
    python3 phys/flow/pads/pads.py DIR           needs `sta` (OpenSTA) and `klayout` on the PATH

Stages, each with its own delay: input pad (Liberty) - wire to the controller (from the layout, RC of our own) - the
controller (OpenSTA, their netlist and parasitics) - the spine - the multiplexer (the same) - our tile - and back.
The chip's own flip-flops are not in it. Ranges are over the pins, the places of a tile and the two edges.
"""
import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path

CORNERS = {"slow": ("slow_1p08V_125C", "slow_1p08V_3p0V_125C"), "typical": ("typ_1p20V_25C", "typ_1p2V_3p3V_25C"),
           "fast": ("fast_1p32V_m40C", "fast_1p32V_3p6V_m40C")}
PAD = "sg13cmos5l_IOPad"
UI = range(2, 10)                   # pad_ui_in[0] is clk and [1] is rst_n
MUXES = {"bot": 11, "top": 13}      # multiplexers on each half of the spine
SPINE = {("bot", "iw"): 3.075, ("top", "iw"): 3.15, ("bot", "ow"): 3.07, ("top", "ow"): 3.20}      # mm of wire
PIN_CAP = 0.008                     # pF, the gates on a spine net of one multiplexer: guess
INPUT_EDGE = 1.2                    # ns, edge at an input pad: guess
TILE_EDGE, TILE_CAP = 0.2, 0.006    # ns and pF at the pins of our tile: guess
OUTPUTS = ([("uo_out", f"pad_uo_out[{i}]") for i in range(8)] + [("uio_out", f"pad_uio_out[{i}]") for i in range(8)]
           + [("uio_oe", f"pad_uio_oex[{i}]") for i in range(8)])
EDGES = ("rise", "fall")


# ---- Liberty: enough to read the tables of the pads ------------------------------------------------------------------
def liberty(path):
    """A Liberty file as nested lists: (name, value or arguments, statements or None)."""
    text = re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S).replace("\\\n", "")
    words = iter(re.findall(r'"[^"]*"|[{}();:,]|[^\s{}();:,"]+', text))

    def group():
        statements = []
        for name in words:
            if name == "}":
                break
            if name == ";":
                continue
            mark = next(words)
            if mark == ":":
                value = []
                while (word := next(words)) != ";":
                    value.append(word)
                statements.append((name, " ".join(value).strip('"'), None))
            elif mark == "(":
                arguments = []
                while (word := next(words)) != ")":
                    if word != ",":
                        arguments.append(word.strip('"'))
                follows = next(words)
                statements.append((name, arguments, group() if follows == "{" else None))
        return statements
    return group()[0][2]


class Pads:
    def __init__(self, path):
        self.templates, self.cells = {}, {}
        for name, args, body in liberty(path):
            if name == "lu_table_template":
                d = {k: v for k, v, _ in body}
                self.templates[args[0]] = (d["variable_1"], d["index_1"][0], d.get("index_2", ["0"])[0])
            elif name == "cell":
                self.cells[args[0]] = body

    def table(self, group, slew, load):
        """Linear between the points and beyond the last ones."""
        _, args, body = group
        first, default_1, default_2 = self.templates[args[0]]
        d = {k: v for k, v, _ in body}
        x = [float(v) for v in d.get("index_1", [default_1])[0].split(",")]
        y = [float(v) for v in d.get("index_2", [default_2])[0].split(",")]
        values = [[float(v) for v in row.split(",")] for row in d["values"]]
        a, b = (slew, load) if "transition" in first else (load, slew)

        def place(axis, at):
            k = 0
            while k < len(axis) - 2 and at > axis[k + 1]:
                k += 1
            return k, (at - axis[k]) / (axis[k + 1] - axis[k])
        (k, f), (m, h) = place(x, a), place(y, b)
        return sum(values[k + i][m + j] * (f if i else 1 - f) * (h if j else 1 - h) for i in (0, 1) for j in (0, 1))

    def arc(self, cell, pin, source, edge, slew, load, kind="combinational"):
        """(delay, output edge time) in ns of one timing arc of a pad."""
        for name, args, body in self.cells[PAD + cell]:
            if name != "pin" or args[0] != pin:
                continue
            for group, _, statements in body:
                if group != "timing":
                    continue
                d = {k: v for k, v, sub in statements if sub is None}
                if d.get("related_pin") == source and d.get("timing_type", "combinational") == kind:
                    tables = {k: (k, v, sub) for k, v, sub in statements if sub is not None}
                    return (self.table(tables[f"cell_{edge}"], slew, load),
                            self.table(tables[f"{edge}_transition"], slew, load))
        raise KeyError((cell, pin, source, kind))


# ---- OpenSTA on the controller and on a multiplexer ------------------------------------------------------------------
def sta(folder, name, corner, module, lines, paths):
    """paths: {tag: (from port, to port)}. Returns {(tag, edge): (delay, edge time at the end)}."""
    spef = folder / "ol2/tt_top"
    script = [f"read_liberty {folder}/pdk/std_{corner}.lib", f"read_verilog {spef}/verilog/{module}.nl.v",
              f"link_design {module}", f"read_spef {spef}/spef/{module}.nom.spef", *lines]
    for tag, (source, sink) in paths.items():
        for edge in EDGES:
            script += [f'puts "@@{tag} {edge}"', f"report_checks -unconstrained -path_delay max -through [get_ports {{{source}}}]"
                       f" -{edge}_to [get_ports {{{sink}}}] -fields {{slew}} -digits 3"]
    path = folder / "work" / f"{name}.tcl"
    path.write_text("\n".join(script + ["exit"]) + "\n")
    run = subprocess.run(["sta", "-no_splash", str(path)], capture_output=True, text=True, check=True)
    found, tag, slew = {}, None, 0.0
    for line in (run.stdout + run.stderr).splitlines():
        words = line.split()
        if line.startswith("Error"):
            sys.exit(f"{path}: {line}")
        if line.startswith("@@"):
            tag = (words[0][2:], words[1])
        elif tag and "data arrival time" in line:
            found.setdefault(tag, (float(words[0]), slew))
        elif tag and "(" in line and len(words) >= 4 and re.fullmatch(r"[\d.]+", words[0]):
            slew = float(words[0])
    if len(found) != 2 * len(paths):
        sys.exit(f"{path}: {2 * len(paths) - len(found)} paths without a result")
    return found


def port_cap(spef, port):
    """Capacitance of the net of a port, from the parasitics."""
    text = spef.read_text()
    number = {name: key for key, name in re.findall(r"^(\*\d+) (\S+)$", text, re.M)}.get(port, port)
    for m in re.finditer(r"^\*D_NET \S+ (\S+)\n\*CONN\n(.*?)^\*CAP", text, re.M | re.S):
        if any(re.search(rf"^\*P {re.escape(x)} ", m[2], re.M) for x in (port, number)):
            return float(m[1])
    sys.exit(f"{spef}: no net for {port}")


# ----------------------------------------------------------------------------------------------------------------------
def corner_times(folder, corner, wires, cap_mm, ohm_um, loads):
    cells, io = CORNERS[corner]
    pads = Pads(folder / "pdk" / f"io_{io}.lib")

    def length(port):
        return next(w["um"] for w in wires for c, p in w["pins"] if c == "tt_ctrl" and p == port) / 1000

    def elmore(mm, pin_cap):                                    # ns: kohm of the wire times what it charges
        return ohm_um * mm * (mm * cap_mm / 2 + pin_cap)

    mux_spef = folder / "ol2/tt_top/spef/tt_mux.nom.spef"
    mux_iw = sum(port_cap(mux_spef, f"spine_iw[{k}]") for k in range(11, 29)) / 18
    mux_ow = sum(port_cap(mux_spef, f"spine_ow[{k}]") for k in range(1, 25)) / 24
    spine = {(side, way): mm * cap_mm + MUXES[side] * ((mux_iw if way == "iw" else mux_ow) + PIN_CAP)
             for (side, way), mm in SPINE.items()}

    # input pads
    inward = {}
    for k in UI:
        mm = length(f"pad_ui_in[{k}]")
        for edge in EDGES:
            d, slew = pads.arc("In", "p2c", "pad", edge, INPUT_EDGE, mm * cap_mm + 0.01)
            inward[k, edge] = (d + 0.7 * elmore(mm, 0.01), math.hypot(slew, 2.2 * elmore(mm, 0.01)))

    # the controller, inward
    lines = [f"set_load {spine[side, 'iw']:.3f} [get_ports {{spine_{side}_iw[{i}]}}]" for side in MUXES for i in range(30)]
    lines += [f"set_input_transition {max(inward[k, e][1] for e in EDGES):.3f} [get_ports {{pad_ui_in[{k}]}}]" for k in UI]
    paths = {f"{side}_{k}": (f"pad_ui_in[{k}]", f"spine_{side}_iw[{11 + k}]") for k in UI for side in MUXES}
    ctrl_in = sta(folder, f"ctrl_in_{corner}", cells, "tt_ctrl", lines, paths)

    # a multiplexer, both ways, all 16 places
    slew = max(v[1] for v in ctrl_in.values())
    lines = ["set_case_analysis one [get_pins bus_pull_ow_I*/TE_B]", f"set_input_transition {TILE_EDGE} [get_ports um_ow*]",
             f"set_load {TILE_CAP} [get_ports um_iw*]"]
    lines += [f"set_input_transition {slew:.3f} [get_ports -quiet {{spine_iw[{i}]}}]" for i in range(31)]
    lines += [f"set_load {spine['top', 'ow'] - mux_ow:.3f} [get_ports {{spine_ow[{i}]}}]" for i in range(1, 25)]
    paths = {f"in_{s}_{b}": (f"spine_iw[{11 + b}]", f"um_iw[{18 * s + b}]") for s in range(16) for b in UI}
    paths |= {f"out_{s}_{b}": (f"um_ow[{24 * s + b}]", f"spine_ow[{1 + b}]") for s in range(16) for b in range(16)}
    mux = sta(folder, f"mux_{corner}", cells, "tt_mux", lines, paths)
    mux_in = {e: [v[0] for (t, f), v in mux.items() if f == e and t.startswith("in_")] for e in EDGES}
    mux_out = {e: [v[0] for (t, f), v in mux.items() if f == e and t.startswith("out_")] for e in EDGES}

    # the spine, from the nearest and to the farthest multiplexer
    near_in, far_in = (0.7 * ohm_um * mm * spine["top", "iw"] * share for mm, share in ((0.3, 1), (3.15, 0.5)))
    near_out, far_out = (0.7 * ohm_um * mm * spine["top", "ow"] * share for mm, share in ((0.3, 1), (3.2, 0.5)))
    slew = math.hypot(max(v[1] for (t, _), v in mux.items() if t.startswith("out_")), 2.2 * ohm_um * 3.2 * spine["top", "ow"] / 2)

    # the controller, outward
    lines = ["set_case_analysis one [get_pins *tbuf_spine_ow_I*/TE_B]"]
    lines += [f"set_input_transition {slew:.3f} [get_ports -quiet {{spine_{side}_ow[{i}]}}]" for side in MUXES for i in range(26)]
    lines += [f"set_load {length(port) * cap_mm + 0.035:.3f} [get_ports {{{port}}}]" for _, port in OUTPUTS]
    paths = {f"{side}_{n}": (f"spine_{side}_ow[{1 + n}]", port) for n, (_, port) in enumerate(OUTPUTS) for side in MUXES}
    ctrl_out = sta(folder, f"ctrl_out_{corner}", cells, "tt_ctrl", lines, paths)

    result = {"input": []}
    for edge in EDGES:
        for k in UI:
            through = [ctrl_in[f"{side}_{k}", edge][0] for side in MUXES]
            result["input"] += [inward[k, edge][0] + min(through) + near_in + min(mux_in[edge]),
                                inward[k, edge][0] + max(through) + far_in + max(mux_in[edge])]
    for load in loads:
        for edge in EDGES:
            for n, (kind, port) in enumerate(OUTPUTS):
                through = [ctrl_out[f"{side}_{n}", edge] for side in MUXES]
                mm = length(port)
                at_pad = math.hypot(max(v[1] for v in through), 2.2 * elmore(mm, 0.035))
                before = (min(v[0] for v in through) + min(mux_out[edge]) + near_out + 0.7 * elmore(mm, 0.035),
                          max(v[0] for v in through) + max(mux_out[edge]) + far_out + 0.7 * elmore(mm, 0.035))
                if kind == "uo_out":
                    arcs = {f"output {load} pF": pads.arc("Out30mA", "pad", "c2p", edge, at_pad, load)}
                elif kind == "uio_out":
                    arcs = {f"output {load} pF": pads.arc("InOut30mA", "pad", "c2p", edge, at_pad, load)}
                else:
                    arcs = {f"enable {way} {load} pF": pads.arc("InOut30mA", "pad", "c2p_en", edge, at_pad, load,
                                                                f"three_state_{state}")
                            for way, state in (("on", "enable"), ("off", "disable"))}
                for key, (d, _) in arcs.items():
                    result.setdefault(key, []).extend(b + d for b in before)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path, help="the folder of fetch.sh")
    parser.add_argument("--ff-um", type=float, default=0.175, help="capacitance of the top wires: guess")
    parser.add_argument("--ohm-um", type=float, default=0.8, help="resistance of the top wires: guess")
    parser.add_argument("--load", type=int, nargs="+", default=[15, 30, 40], help="pF on an output")
    parser.add_argument("--pins", action="store_true", help="also ui0 to ui7 one by one, in the nearest and the farthest tile")
    args = parser.parse_args()
    folder = args.folder.resolve()
    (folder / "work").mkdir(exist_ok=True)
    subprocess.run(["klayout", "-b", "-r", str(Path(__file__).with_name("wires.py")), "-rd", f"dir={folder}"], check=True)
    wires = json.loads((folder / "work/wires.json").read_text())
    table = {corner: corner_times(folder, corner, wires, args.ff_um, args.ohm_um, args.load) for corner in CORNERS}
    print(f"ns, outside the tile, wires of {args.ff_um} fF/um and {args.ohm_um} ohm/um")
    print(f"{'':20}" + "".join(f"{corner:>14}" for corner in CORNERS))
    for key in table["slow"]:
        print(f"{key:20}" + "".join(f"{f'{min(t[key]):.1f}-{max(t[key]):.1f}':>14}" for t in table.values()))
    if args.pins:
        print("\nui0 to ui7, rising edge / falling edge. In one tile only the difference between two pins counts")
        for corner, times in table.items():
            for place, way in enumerate(("nearest", "farthest")):
                rise, fall = (times["input"][2 * len(UI) * edge + place:2 * len(UI) * (edge + 1):2] for edge in range(2))
                print(f"{corner + ', ' + way:20}" + "  ".join(f"{r:.2f}/{f:.2f}" for r, f in zip(rise, fall)))


if __name__ == "__main__":
    main()
