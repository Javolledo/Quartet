"""Icarus sources for the full tile, per-slot user fabrics and IHP gates."""
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def slots(folder):
    result = {}
    for path in sorted(folder.glob("fabric*.v")):
        match = re.fullmatch(r"fabric(?:_([01])_([01]))?", path.stem)
        if not match:
            raise ValueError(f"{path.name}: use fabric.v or fabric_CLUSTER_UNIT.v")
        key = tuple(map(int, match.groups("0")))
        if key in result:
            raise ValueError(f"duplicate fabric slot {key}")
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(), flags=re.S)
        if not all(re.search(rf"\b{name}\b", code) for name in ("rx_last", "rx_cut")):
            raise ValueError(f"{path.name}: specification 1.0 requires input rx_last and output rx_cut")
        result[key] = path
    return result


def rtl_sources(fabrics, dest):
    sources = [SRC / name for name in (SRC / "files.f").read_text().split()]
    if not fabrics:
        return sources
    # Assign slots at elaboration by hierarchy. All unassigned instances
    # keep SLOT=-1, including those in a second cluster.
    bindings, modules, branches = [], [], []
    for (c, u), path in fabrics.items():
        slot = c*2 + u
        bindings.append(f"defparam chip.u_core.g_cluster[{c}].u_cluster.g_lu[{u}].u_lu.u_fabric.SLOT={slot};")
        text, count = re.subn(r"\bmodule\s+fabric\b", f"module user_fabric_{slot}", path.read_text(), count=1)
        if not count:
            raise ValueError(f"{path.name}: expected module fabric")
        modules.append(text)
        branches.append(f"""
        if (SLOT == {slot}) begin
            user_fabric_{slot} user (
                .clk(clk), .pin(x[3:0]), .tx_bit(x[4]), .tx_end(x[5]), .tx_half(x[6]),
                .tx_act(x[7]), .rx_mid(x[8]), .rx_end(x[9]), .crc_msb(x[10]),
                .rx_hunt(x[11]), .rx_last(x[12]), .tag(x[16:13]),
                .line(y[3:0]), .rx_bit(y[4]), .rx_valid(y[5]), .tx_stall(y[6]),
                .restart(y[7]), .ev(y[9:8]), .crc_bit(y[10]), .crc_valid(y[11]), .rx_cut(y[12])
            );
        end else""")
    wrapper = dest / "user_lu.sv"
    wrapper.write_text("\n".join(modules) + """
module lu_fabric #(parameter N_LUT=16, N_CFG=39, SLOT=-1) (
    input clk, rst_n, en_i, input [16:0] in_i, output [12:0] out_o,
    input [N_CFG-1:0] cfg_we_i, input [15:0] cfg_data_i
);
    wire [16:0] x = rst_n && en_i ? in_i : 17'b0;
    wire [12:0] y;
    generate
    """ + "".join(branches) + """
        begin assign y = 0; end
    endgenerate
    assign out_o = rst_n && en_i ? y : 13'b0;
endmodule
""")
    (dest / "slots.svh").write_text("\n".join(bindings)+"\n")
    sources[sources.index(SRC / "lu_fabric.sv")] = wrapper
    return sources


def gate_sources(root, pdk, netlist):
    prefix = pdk.removeprefix("ihp-")
    ref = root / pdk / "libs.ref"
    std = ref / (prefix+"_stdcell") / "verilog"
    ram = ref / (prefix+"_sram") / "verilog"
    return [*sorted(std.glob(prefix+"_udp.v")), std / (prefix+"_stdcell.v"),
            ram / "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
            ram / "RM_IHPSG13_1P_1024x16_c2_bm_bist.v", netlist]


def spi_image(path):
    # Hand placement of examples/spi/fabric.v per section 10. Refuse to
    # silently test a stale bitstream when the user circuit changes.
    digest = hashlib.sha256(path.read_text().encode()).hexdigest()
    if digest != "d8638015a2fc88ad9084ad6325c389e5f92f55c1298935ea9c64a19ea1e9aa7b":
        raise ValueError(f"{path.name}: no matching gate image. Supply the real CFG through Board instead.")
    cfg = [0]*39
    cfg[:12] = [
        0xaaaa, 0x0002,  # e0 = tx_bit
        0x0f00, 0x3300,  # e1 = tx_act & !tx_half
        0xf000, 0x3300,  # e2.Q = registered tx_act & tx_half
        0xcccc, 0x00a0,  # e3.Q = registered e2.Q
        0xaaaa, 0x0000,  # e4 = pin 0
        0x00aa, 0xa00a,  # e5 = e3.Q & !e2.Q
    ]
    cfg[32] = 0x33
    cfg[34] = 0x11
    cfg[35] = 0x22
    return cfg
