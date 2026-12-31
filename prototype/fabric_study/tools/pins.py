"""Numbers of the signals between the line unit and the LUT block: the order of fab_in_t and fab_out_t, from bit 0."""
INPUTS = {**{("pin", i): i for i in range(4)}, ("tx_bit", 0): 4, ("tx_end", 0): 5, ("tx_half", 0): 6, ("tx_act", 0): 7,
          ("rx_mid", 0): 8, ("rx_end", 0): 9, ("crc_msb", 0): 10, ("rx_hunt", 0): 11, ("rx_last", 0): 12,
          **{("tag", i): 13 + i for i in range(4)},
          **{("pin_q", i): 17 + i for i in range(2)}}           # made inside the block
OUTPUTS = {**{("line", i): i for i in range(4)}, ("rx_bit", 0): 4, ("rx_valid", 0): 5, ("tx_stall", 0): 6, ("restart", 0): 7,
           ("ev", 0): 8, ("ev", 1): 9, ("crc_bit", 0): 10, ("crc_valid", 0): 11, ("rx_cut", 0): 12,
           ("line", 4): 13}                                     # does not exist in the chip, see the structure option lines=5
NAMES = {n: f"{p}[{i}]" if p in ("pin", "tag", "pin_q") else p for (p, i), n in INPUTS.items()}


def _instance(ports, name, reset, x):
    connections = [f".{p}({x}[{INPUTS[(p, w - 1)]}:{INPUTS[(p, 0)]}])" for p, (out, w) in ports.items() if not out and p not in ("clk", "rst_n")]
    connections += [f".{p}({p})" for p, (out, _) in ports.items() if out]
    return f"{name} u (.clk(clk), .rst_n({reset}), {', '.join(connections)});"


def _outputs(ports, gate=""):
    used = {OUTPUTS[(p, i)]: f"{p}[{i}]" for p, (out, w) in ports.items() if out for i in range(w)}
    wires = " ".join(f"wire [{w - 1}:0] {p};" for p, (out, w) in ports.items() if out)
    return wires + " " + " ".join(f"assign s[{j}] = {gate + used[j] if j in used else chr(49) + chr(39) + 'b0'};" for j in range(14))


def wrapper(ports):
    """Verilog that puts a function in the place of the whole block. ports: name -> (is_output, width)."""
    return (f"module lu_block #(parameter CFG = 1) (input clk, rst_n, en, input [16:0] x, output [13:0] s, "
            f"input [15:0] cfg_d, input [CFG-1:0] cfg_we);\nreg [1:0] pin_q;  always @(posedge clk or negedge rst_n) "
            f"if (!rst_n) pin_q <= 0; else pin_q <= x[1:0];\nwire [18:0] y = {{pin_q, x}};\n{_outputs(ports, 'en & ')}\n"
            f"{_instance(ports, 'fab', 'rst_n & en', 'y')}\nendmodule\n")


def core(ports):
    """The function with the ports of lu_core, for the proof."""
    return (f"module source_block (input clk, rst_n, input [18:0] x, output [13:0] s);\n{_outputs(ports)}\n"
            f"{_instance(ports, 'fab', 'rst_n', 'x')}\nendmodule\n")
