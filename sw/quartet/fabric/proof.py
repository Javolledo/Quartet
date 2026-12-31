"""Inductive equivalence of the source and a configured, enabled chip block."""
import json
from functools import lru_cache

from .frontend import HERE
from .pins import INPUTS, OUTPUTS


from tempfile import TemporaryDirectory
from pathlib import Path
from .frontend import Source


@lru_cache(maxsize=1)
def elaborate(tool, rtl, interface):
    with TemporaryDirectory(dir=HERE) as folder:
        folder = Path(folder)
        (folder / "lu_fabric.sv").write_bytes(rtl)
        (folder / "interface.sv").write_bytes(interface)
        source = Source("lu_fabric.sv", "", folder)
        source.run("read_verilog -sv interface.sv lu_fabric.sv; hierarchy -top lu_fabric; "
                   "proc; write_json block.json")
        return (folder / "block.json").read_text()


def configured(source, words):
    raw = elaborate(source.tool, (HERE.parents[2] / "src/lu_fabric.sv").read_bytes(),
                    (HERE / "interface.sv").read_bytes())
    design = json.loads(raw)
    block = design["modules"]["lu_fabric"]
    ports = block["ports"]
    # Follow the elaborated write enables and data slices, independently of
    # the compiler's packing tables. Only replace cfg_word cells.
    used = set()
    for c in block["cells"].values():
        if c["type"] != "cfg_word":
            continue
        p = c["connections"]
        index = ports["cfg_we_i"]["bits"].index(p["we_i"][0])
        offsets = [ports["cfg_data_i"]["bits"].index(b) for b in p["data_i"]]
        used.update((index, i) for i in offsets)
        value = [str(words[index] >> i & 1) for i in offsets]
        width = f"{len(value):032b}"
        c.update(type="$pos", parameters=dict(A_WIDTH=width, Y_WIDTH=width, A_SIGNED="0"*32),
                 connections=dict(A=value, Y=p["word_o"]), port_directions=dict(A="input", Y="output"))
    if len(used) != 609:
        source.fail("fabric", "expected 609 configuration bits in the RTL")
    for name in ("elem_q", "cnt_q", "pin_q"):
        ports[name] = dict(direction="output", bits=block["netnames"][name]["bits"])
    del design["modules"]["cfg_word"]
    (source.folder / "configured.json").write_text(json.dumps(design))


def miter(source, mapping, where):
    wires, connections, bits = [], [], ["1'b0"] * 13
    for name, (output, width) in mapping["ports"].items():
        if output:
            wires.append(f"wire [{width-1}:0] {name};")
            for i in range(width):
                bits[OUTPUTS[name, i]] = f"{name}[{i}]"
            value = name
        elif name in ("clk", "rst_n"):
            value = name
        else:
            value = f"x[{INPUTS[name, width-1]}:{INPUTS[name, 0]}]"
        connections.append(f".{name}({value})")
    limit = mapping["counters"][0]["LIMIT"] if mapping["counters"] else 0
    body = f"""module miter(input clk, rst_n, input [16:0] pins, output [12:0] gold, chip);
    reg [1:0] delayed;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) delayed <= 0; else delayed <= pins[1:0];
    wire [18:0] x = {{delayed,pins}};
    {' '.join(wires)}
    fabric user ({', '.join(connections)});
    assign gold = {{{', '.join(reversed(bits))}}};
    wire [15:0] state, complement;
    wire [3:0] count;
    wire [1:0] history;
    wire in_range = count <= 4'd{limit};
    assign complement = ~state;
    lu_fabric dut (.clk(clk), .rst_n(rst_n), .en_i(1'b1), .in_i(pins), .out_o(chip),
        .cfg_we_i(39'b0), .cfg_data_i(16'b0), .elem_q(state), .cnt_q(count), .pin_q(history));
endmodule
"""
    (source.folder / "miter.v").write_text(body)
    goals = ["-prove gold chip", "-prove delayed history", "-prove in_range 1"]
    slots = {e["ff"]: s for e, s in zip(mapping["elements"], where["slot"]) if e["reg"]}
    for i, (name, bit, inverse) in enumerate(mapping["states"]):
        if name:
            goals.append(f"-prove user.{name}[{bit}] {'complement' if inverse else 'state'}[{slots[i]}]")
    if mapping["counter_names"]:
        if source.inferred:
            name, n = source.inferred
            goals.append(f"-prove user.{name} count[{n-1}:0]")
        else:
            goals.append(f"-prove user.{mapping['counter_names'][0]}.q count")
    return " ".join(goals)


def prove(source, mapping, where, words):
    configured(source, words)
    goals = miter(source, mapping, where)
    text = source.run("read_verilog -sv -noautowire counter.v user.v miter.v; read_json configured.json; "
                      "hierarchy -check -top miter; proc -norom; flatten; opt_expr; async2sync; opt_expr; "
                      f"sat -tempinduct -tempinduct-baseonly -seq 1 -maxsteps 4 -set-at 1 rst_n 0 {goals} miter; "
                      f"sat -tempinduct -tempinduct-inductonly -maxsteps 3 {goals} miter")
    if "proved base case" in text and "Induction step proven: SUCCESS!" in text:
        return True
    if "model found" in text:
        return False
    source.fail("fabric", "proof inconclusive; simplify the state or check the tool version")
