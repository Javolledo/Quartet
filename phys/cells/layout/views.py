"""Liberty and Verilog views of the cells, so that a digital flow can place them as extra standard cells.

The Liberty file is a placeholder for placement and routing, not a characterisation: areas and pin directions
are exact, pin capacitances are the values measured by sim/pincap.py on the extracted netlists, and the delays
of the multiplexer are single numbers (slow corner, sim/mux_char.py, extracted) instead of tables. The bit has
no timing arcs: its outputs are static once the block is configured.
Usage: python3 views.py <out dir>
"""
import sys

CAP = {  # pF, sim/pincap.py (tt, 27 C, 1.2 V)
    "qf_cfgbit": dict(BL=0.0013, WL=0.0008, WLB=0.0011),
    "qf_mux16": dict(I=0.0210, S0=0.0161, S1A=0.0057, S1B=0.0057, S2=0.0057, S3=0.0040),   # I: a selected input sees the whole tree
}
AREA = dict(qf_cfgbit=9.072, qf_mux16=107.0496)
SEL = ("S0", "S1A", "S1B", "S2", "S3")
D_DATA, D_SEL, SLEW = 0.55, 0.70, 0.60      # ns, input -> Y, select -> Y, and the 20-80 % edge at Y

HEAD = """library (qf_cells) {
  comment : "placeholder timing, see layout/views.py";
  delay_model : table_lookup;
  capacitive_load_unit (1,pf);
  current_unit : "1uA";
  leakage_power_unit : "1pW";
  pulling_resistance_unit : "1kohm";
  time_unit : "1ns";
  voltage_unit : "1V";
  default_cell_leakage_power : 0;
  default_fanout_load : 1;
  default_inout_pin_cap : 0.006;
  default_input_pin_cap : 0.006;
  default_leakage_power_density : 0;
  default_max_capacitance : 0.3;
  default_max_transition : 2.5074;
  default_output_pin_cap : 0;
  input_threshold_pct_fall : 50;
  input_threshold_pct_rise : 50;
  nom_process : 1;
  nom_temperature : 25;
  nom_voltage : 1.2;
  output_threshold_pct_fall : 50;
  output_threshold_pct_rise : 50;
  slew_derate_from_library : 1;
  slew_lower_threshold_pct_fall : 20;
  slew_lower_threshold_pct_rise : 20;
  slew_upper_threshold_pct_fall : 80;
  slew_upper_threshold_pct_rise : 80;
"""


def arc(pins, sense, d):
    t = "".join(f"        {k} (scalar) {{ values (\"{v}\"); }}\n" for k, v in
                (("cell_rise", d), ("rise_transition", SLEW), ("cell_fall", d), ("fall_transition", SLEW)))
    return f"      timing () {{\n        related_pin : \"{pins}\";\n        timing_sense : {sense};\n        timing_type : combinational;\n{t}      }}\n"


def liberty():
    s = HEAD
    c = CAP["qf_cfgbit"]
    s += f"  cell (qf_cfgbit) {{\n    area : {AREA['qf_cfgbit']};\n    dont_use : true;\n    dont_touch : true;\n"
    for p in ("BL", "WL", "WLB"):
        s += f"    pin ({p}) {{\n      direction : \"input\";\n      capacitance : {c[p]};\n    }}\n"
    s += "    pin (Q) {\n      direction : \"output\";\n      max_capacitance : 0.05;\n    }\n"
    s += "  }\n"
    c = CAP["qf_mux16"]
    s += f"  cell (qf_mux16) {{\n    area : {AREA['qf_mux16']};\n    dont_use : true;\n    dont_touch : true;\n"
    for i in range(16):
        s += f"    pin (I{i}) {{\n      direction : \"input\";\n      capacitance : {c['I']};\n    }}\n"
    for p in SEL:
        s += f"    pin ({p}) {{\n      direction : \"input\";\n      capacitance : {c[p]};\n    }}\n"
    s += "    pin (Y) {\n      direction : \"output\";\n      max_capacitance : 0.02;\n"
    s += arc(" ".join(f"I{i}" for i in range(16)), "positive_unate", D_DATA) + arc(" ".join(SEL), "non_unate", D_SEL)
    return s + "    }\n  }\n}\n"


def verilog():
    pw = "\n`ifdef USE_POWER_PINS\n   , VDD, VSS\n`endif\n   );\n`ifdef USE_POWER_PINS\n   inout VDD, VSS;\n`endif\n"
    s = "/// sta-blackbox\n// Functional models of the hand-drawn cells. The line above tells the timing analyser of LibreLane to\n// take the cells from the Liberty file and not to read this one as a netlist.\n`timescale 1ns/10ps\n\n"
    s += "// Configuration bit: a latch that is open while WL is high and WLB low. Q is the inverse of what BL wrote.\n"
    s += "// No reset: Q is unknown until the first write.\n`celldefine\nmodule qf_cfgbit (BL, Q, WL, WLB" + pw
    s += "   input BL, WL, WLB;\n   output Q;\n   reg x;\n   always @(BL or WL or WLB) if (WL && !WLB) x = BL;\n   assign Q = ~x;\nendmodule\n`endcelldefine\n\n"
    s += "// 16:1 multiplexer of transmission gates: Y = I[{S3,S2,S1,S0}]. It does not restore the level and it conducts\n"
    s += "// in both directions; the model is the logic function only. The second level is drawn in two halves with\n"
    s += "// one select pin each: S1A serves I0..I7 and S1B serves I8..I15. Drive both with the same signal.\n"
    s += "`celldefine\nmodule qf_mux16 (S0, S1A, S1B, S2, S3, "
    s += ", ".join(f"I{i}" for i in range(16)) + ", Y" + pw
    s += "   input S0, S1A, S1B, S2, S3, " + ", ".join(f"I{i}" for i in range(16)) + ";\n   output Y;\n"
    s += "   wire [15:0] i = {" + ", ".join(f"I{i}" for i in range(15, -1, -1)) + "};\n"
    s += "   assign Y = i[{S3, S2, S3 ? S1B : S1A, S0}];\nendmodule\n`endcelldefine\n"
    return s


if __name__ == "__main__":
    out = sys.argv[1]
    open(f"{out}/qf_cells.lib", "w").write(liberty())
    open(f"{out}/qf_cells.v", "w").write(verilog())
    print("wrote qf_cells.lib and qf_cells.v")
