"""The wrapper of the SRAM macro with a specify block that the SDF of the layout can annotate.

The model of the PDK has one path and one check for each whole bus, and its bit mask has another condition than the
timing library, so nothing of the SDF reaches its buses or its access time. This writes the same wrapper, around the
same behavioural core, with one path and one check for each entry that the SDF has for the macro."""
import re

MODULE = "RM_IHPSG13_1P_1024x16_c2_bm_bist"
# The conditions of the timing library, with the meaning that the model of the PDK gives them.
CONDITIONS = {"A_MEN": "A_MEN", "A_W_ACCESS": "A_WEN && A_MEN", "A_RW_ACCESS": "(A_WEN || A_REN) && A_MEN",
              "A_BIST_MEN": "A_BIST_MEN", "A_BIST_W_ACCESS": "A_BIST_WEN && A_BIST_MEN",
              "A_BIST_RW_ACCESS": "(A_BIST_WEN || A_BIST_REN) && A_BIST_MEN"}
WIDTHS = {"ADDR": 10, "DIN": 16, "BM": 16}
TERM = r"(?:\(COND (\w+) )?(?:\((posedge|negedge) )?([A-Z_]+(?:\[\d+\])?)\)?\)?"


def entries(sdf_text):
    """(paths, checks, widths) of the first cell of this macro in the SDF. A check: (data, reference), each
    (condition, edge, signal). Setup and hold of the same pair are one check."""
    start = sdf_text.index(f'(CELLTYPE "{MODULE}")')
    cell = sdf_text[start:sdf_text.index("\n (CELL\n", start) if "\n (CELL\n" in sdf_text[start:] else len(sdf_text)]
    paths, checks, widths = [], {}, []
    for line in cell.split("\n"):
        line = line.strip()
        if line.startswith("(IOPATH"):
            paths.append(tuple(line.split()[1:3]))
        elif line.startswith(("(SETUP ", "(HOLD ")):
            found = re.match(rf"\((SETUP|HOLD) {TERM} {TERM} \(", line)
            if not found:
                raise SystemExit(f"SDF line of the SRAM not understood: {line}")
            data, ref = found.group(2, 3, 4), found.group(5, 6, 7)
            checks.setdefault((data, ref), set()).add(found[1])
        elif line.startswith("(WIDTH"):
            widths.append(line.split()[2].strip("()"))
        elif line.startswith("(") and line.split()[0] not in ("(CELLTYPE", "(INSTANCE", "(DELAY", "(ABSOLUTE", "(TIMINGCHECK"):
            raise SystemExit(f"a kind of entry of the SRAM that is not handled: {line}")
    return paths, checks, widths


def event(term):
    condition, edge, signal = term
    return f"{edge + ' ' if edge else ''}{signal}{' &&& ' + condition if condition else ''}"


def delayed(signal):
    name, _, index = signal.partition("[")
    return f"{name}_DELAY" + (f"[{index}" if index else "")


def text(sdf_path):
    """(source of the wrapper, what it has to take from the SDF)."""
    paths, checks, widths = entries(sdf_path.read_text())
    inputs = [(f"A{p}_{n}", w) for p in ("", "_BIST") for n, w in
              [("CLK", 0), ("MEN", 0), ("WEN", 0), ("REN", 0), *WIDTHS.items()]]
    ports = [name for name, _ in inputs] + ["A_DLY", "A_BIST_EN", "A_DOUT"]
    checked = {data[2].partition("[")[0] for data, _ in checks} | {ref[2] for _, ref in checks}
    lines = ["// Written by sram.py from the SDF of the layout. Do not edit.", "`timescale 1ns/1ps", "`celldefine",
             f"module {MODULE} ({', '.join(ports)});", "    output [15:0] A_DOUT;", "    input A_DLY, A_BIST_EN;"]
    for name, width in inputs:
        size = f"[{width - 1}:0] " if width else ""
        lines += [f"    input {size}{name};", f"    wire {size}{name}_DELAY;"]
        if name not in checked:
            lines.append(f"    assign {name}_DELAY = {name};")
    lines.append("    reg notifier;")
    lines += [f"    wire {name} = {expression};" for name, expression in CONDITIONS.items() if name not in ports]
    core = ["ADDR", "DIN", "BM", "MEN", "WEN", "REN", "CLK"]
    connect = [f".A{p}_{n}(A{p}_{n}_DELAY)" for p in ("", "_BIST") for n in core]
    connect += [".A_DLY(A_DLY)", ".A_BIST_EN(A_BIST_EN)", ".A_DOUT(A_DOUT)"]
    lines += ["    SRAM_1P_behavioral_bm_bist #(.P_DATA_WIDTH(16), .P_ADDR_WIDTH(10)) core (",
              "        " + ", ".join(connect) + ");",
              "    integer word;                             // as at power-up: random words, asked for with the plusarg",
              "    initial if ($test$plusargs(\"sram_random\"))",
              "        for (word = 0; word < 1024; word = word + 1) core.memory[word] = $urandom;", "    specify"]
    lines += [f"        ({source} => {target}) = (1.0, 1.0);" for source, target in paths]
    lines += [f"        $width(posedge {signal}, 1.0, 0, notifier);" for signal in widths]
    for data, ref in checks:
        lines.append(f"        $setuphold({event(ref)}, {event(data)}, 1.0, 1.0, notifier,,, "
                     f"{delayed(ref[2])}, {delayed(data[2])});")
    lines += ["    endspecify", "endmodule", "`endcelldefine", ""]
    # The counts are to compare with what the simulator reports.
    return "\n".join(lines), {"paths": len(paths), "checks": sum(map(len, checks.values())), "widths": len(widths)}
