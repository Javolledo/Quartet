"""Structure of the chip, read from the netlist that Yosys makes of src/: clocks, resets, synchronisers, outputs, latches, and
that synthesis does not change the codes of a state machine.

    python verif/structure.py             # part of verif/lint.sh
    python verif/structure.py --broken    # the same on broken copies of src/: each rule has to notice its own

The rules are in docs/coding-rules.md: S-04, S-05, S-07, C-01 to C-06, C-10. A flip-flop is named by the path of its output.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
TOP = "tt_um_javolledo_quartet"
LATCH = "sg13cmos5l_dlhrq_1"
MACRO = "RM_IHPSG13_1P_1024x16_c2_bm_bist"
CELLS = f"""(* blackbox *) module {LATCH} (input D, GATE, RESET_B, output Q); endmodule
(* blackbox *) module {MACRO} (input A_CLK, A_MEN, A_WEN, A_REN, input [9:0] A_ADDR, input [15:0] A_DIN,
   input A_DLY, output [15:0] A_DOUT, input [15:0] A_BM, input A_BIST_CLK, A_BIST_EN, A_BIST_MEN, A_BIST_WEN, A_BIST_REN,
   input [9:0] A_BIST_ADDR, input [15:0] A_BIST_DIN, A_BIST_BM); endmodule
"""
STILL = ("u_req.req_data_q", "u_regs.cfg_data_q")       # recovery.py proves that they keep still while a latch closes
FIRST, SECOND, RESET = "u_input_sync.pin_q1", "u_input_sync.pin_q2", "u_reset_sync."

# Rule, file, text, what replaces it
BROKEN = [
    ("S-04", "tt_um_javolledo_quartet.sv", ".host_mosi_i(pin_sync[2])", ".host_mosi_i(pin_raw[2])"),
    ("S-04", "input_sync.sv", "assign level_o = pin_q2;", "assign level_o = pin_q2 | pin_q1;"),
    ("S-05", "pins.sv", "assign level_o   = level_q;", "assign level_o   = level_next;"),
    ("S-05", "host_regs.sv", "assign irq_o = irq_q;", "assign irq_o = irq_q && !herr_q;"),
    ("S-07", "timebase.sv", "logic [15:0]                    high_late_q;",
     "logic [15:0]                    high_late_q;\n   logic spare_q;\n   always_ff @(posedge clk or negedge rst_n) begin\n"
     "      if (!rst_n) spare_q <= 1'b0; else spare_q <= !spare_q;\n   end"),
    ("C-01", "lu_crc.sv", "always_ff @(posedge clk or", "always_ff @(negedge clk or"),
    ("C-01", "lu_crc.sv", "always_ff @(posedge clk or", "always_ff @(posedge crc_valid_i or"),
    ("C-02", "lu_crc.sv", "assign crc_msb_o = crc_q[MSB_I];", "assign crc_msb_o = crc_q[MSB_I] && clk;"),
    ("C-03", "core.sv", "module core", None),
    ("C-04", "lu_tx.sv", "         tag_q        <= '0;\n", ""),
    ("C-04", "seq.sv", "         x_run_q   <= 1'b0;\n", ""),
    ("C-05", "timebase.sv", "assign high_late_o = high_late_q;", "assign high_late_o = rst_n ? high_late_q : '0;"),
    ("C-06", "tech/cfg_word.sv", ".GATE(we_i)", ".GATE(we_i && data_i[0])"),
    ("C-06", "cluster_regs.sv", ".data_i(wdata_i),", ".data_i(wdata_i ^ err_q),"),
    ("C-06", "lu_regs.sv", "assign cfg_data_o   = cfg_data_q;", "assign cfg_data_o   = cfg_data_next;"),
    ("C-10", "host_req.sv", '(* fsm_encoding = "none" *)', ""),
    ("C-10", "host_spi.sv", '(* fsm_encoding = "none" *)', ""),
]


def netlist(src, clusters):
    """The flat chip, the same without what drives nothing, and then with the state machines that synthesis would give a new
    code to. Each one as the JSON of Yosys."""
    files = " ".join(str(src / name) for name in (src / "files.f").read_text().split())
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        (work / "cells.v").write_text(CELLS)
        script = (f"read_verilog -sv -DCFG_LATCH -DSRAM_MACRO {work}/cells.v {files}; chparam -set N_CLUSTER {clusters} {TOP}; "
                  f"hierarchy -check -top {TOP}; proc; flatten; write_json {work}/all.json; opt_clean; write_json {work}/used.json; "
                  f"opt_expr; opt_clean; opt -nodffe -nosdff; fsm_detect; fsm_extract; write_json {work}/fsm.json")
        run = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
        if run.returncode:
            return None, run.stderr.strip()[-300:]
        return [json.loads((work / f"{name}.json").read_text())["modules"][TOP] for name in ("all", "used", "fsm")], ""


class Chip:
    def __init__(self, module):
        self.ports, self.cells = module["ports"], module["cells"]
        self.name = {}
        for name, net in sorted(module["netnames"].items(), key=lambda n: n[1]["hide_name"]):
            for i, bit in enumerate(net["bits"]):
                text = f"{name}[{i}]" if len(net["bits"]) > 1 else name
                best = self.name.get(bit)
                # The name that the RTL gives to the flip-flop itself, not the ones of the ports it goes through.
                if best is None or (not net["hide_name"] and not re.search(r"_q\d?(\[|$)", best) and re.search(r"_q\d?(\[|$)", text)):
                    self.name[bit] = text
        self.driver, self.loads = {}, {}
        for name, cell in self.cells.items():
            for port, bits in cell["connections"].items():
                for bit in bits:
                    if cell["port_directions"][port] == "output":
                        self.driver[bit] = (name, port)
                    else:
                        self.loads.setdefault(bit, []).append((name, port))
        self.flops = {n: c for n, c in self.cells.items() if re.fullmatch(r"\$_?(a|al|s|sd)?dff\w*", c["type"]) or c["type"] == "$dffsr"}

    def bit(self, port):
        return self.ports[port]["bits"][0]

    def label(self, cell):
        out = self.cells[cell]["connections"].get("Q", ["?"])
        return re.sub(r"\[\d+\]$", "", self.name.get(out[0], cell)) if out else cell


def rules(everything, used, recoded):
    """[(rule, text)] of what breaks a rule, and the count of what was looked at."""
    chip, bad = Chip(used), []
    clk, rst_pin = chip.bit("clk"), chip.bit("rst_n")
    chosen = [c for n, c in chip.flops.items() if chip.label(n) == RESET + "release_q"]
    reset = chosen[0]["connections"]["Q"][0] if chosen else None
    count = Counter()

    for name, cell in chip.flops.items():
        label, wires = chip.label(name), cell["connections"]
        count["flip-flops"] += len(wires["Q"])
        if wires["CLK"] != [clk] or int(cell["parameters"]["CLK_POLARITY"], 2) != 1:
            bad.append(("C-01", f"{label} does not move with the rising edge of clk"))
        if label in (FIRST, SECOND):
            continue
        if cell["type"] != "$adff":
            bad.append(("C-04", f"{label} has no reset value ({cell['type']})"))
        else:
            wanted = rst_pin if label.startswith(RESET) else reset
            if wires["ARST"] != [wanted] or int(cell["parameters"]["ARST_POLARITY"], 2) != 0:
                bad.append(("C-03", f"{label} is not reset by the synchroniser"))

    for bit, rule, allowed, what in [(clk, "C-02", {"CLK", "A_CLK"}, "clk"), (reset, "C-05", {"ARST", "RESET_B"}, "the reset"),
                                     (rst_pin, "C-05", {"ARST"}, "the reset pin")]:
        for cell, port in chip.loads.get(bit, []):
            if port not in allowed:
                bad.append((rule, f"{what} enters the logic in {cell.replace('$flatten', '').replace(chr(92), '').split('.$')[0]}"))

    # An input goes to one flip-flop, and that one only to another one.
    for port in ("ui_in", "uio_in"):
        for bit in chip.ports[port]["bits"]:
            for stage, wanted in (("first", FIRST), ("second", SECOND)):
                loads = chip.loads.get(bit, [])
                if len(loads) != 1 or loads[0][1] != "D" or chip.label(loads[0][0]) != wanted:
                    bad.append(("S-04", f"{port}: its {stage} load is not {wanted} alone"))
                    break
                flop = chip.cells[loads[0][0]]["connections"]
                bit = flop["Q"][flop["D"].index(bit)]
            count["inputs"] += 1

    for port in ("uo_out", "uio_out", "uio_oe"):
        for i, bit in enumerate(chip.ports[port]["bits"]):
            source = chip.driver.get(bit, ("", ""))
            if source[0] not in chip.flops or source[1] != "Q":
                bad.append(("S-05", f"{port}[{i}] does not come straight from a flip-flop"))
            count["outputs"] += 1

    for name, cell in chip.cells.items():
        if cell["type"] == LATCH:
            count["latches"] += 1
            if chip.driver.get(cell["connections"]["GATE"][0], ("",))[0] not in chip.flops:
                bad.append(("C-06", f"the gate of {chip.label(name)} does not come straight from a flip-flop"))
            data = chip.driver.get(cell["connections"]["D"][0], ("",))[0]
            if data not in chip.flops or not chip.label(data).endswith(STILL):
                bad.append(("C-06", f"the data of {chip.label(name)} does not come straight from a register that keeps still"))
            if cell["connections"]["RESET_B"] != [reset]:
                bad.append(("C-03", f"{chip.label(name)} is not reset by the synchroniser"))
        elif "latch" in cell["type"] or cell["type"] == "$sr":
            bad.append(("C-06", f"{chip.label(name)} is a latch"))

    # recovery.py proves that no code of a state machine is a trap. That says nothing about other codes.
    for cell in recoded["cells"].values():
        if cell["type"] == "$fsm":
            name = cell["parameters"]["NAME"].lstrip(chr(92))
            bad.append(("C-10", f"synthesis gives a new code to {name}"))

    before = Chip(everything)
    bad += [("S-07", f"nobody uses {before.label(name)}") for name in before.flops if name not in chip.flops]
    return sorted(set(bad)), count


def check(src, clusters):
    modules, error = netlist(src, clusters)
    return rules(*modules) if modules else ([("Yosys", error)], Counter())


def broken(case):
    rule, name, old, new = case
    with tempfile.TemporaryDirectory() as work:
        src = Path(shutil.copytree(SRC, Path(work) / "src"))
        path = src / name
        text = path.read_text()
        if rule == "C-03":                         # one block with the reset pin itself
            path, old, new = src / "tt_um_javolledo_quartet.sv", ".rst_n(rst_sync_n),", ".rst_n(rst_n),"
            text = path.read_text()
        assert text.count(old) == 1, (name, old)
        path.write_text(text.replace(old, new))
        found, _ = check(src, 1)
        return rule, name, rule in {r for r, _ in found}, found[:2]


def main():
    with ThreadPoolExecutor(4) as pool:
        if "--broken" in sys.argv:
            results = list(pool.map(broken, BROKEN))
            for rule, name, seen, found in results:
                print(f"{rule} {name:18} {'noticed' if seen else 'NOT NOTICED'}: {'; '.join(t for _, t in found)[:110]}")
            return not all(r[2] for r in results)
        bad = False
        for clusters, (found, count) in zip((1, 2), pool.map(lambda n: check(SRC, n), (1, 2))):
            for rule, text in found:
                print(f"{rule} with {clusters} cluster(s): {text}")
            bad |= bool(found)
            print(f"- {clusters} cluster(s): " + ", ".join(f"{n} {what}" for what, n in count.items()))
        return bad


if __name__ == "__main__":
    sys.exit(main())
