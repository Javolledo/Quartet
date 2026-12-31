"""Content-addressed, process-safe native builds. No build products in sources."""
from pathlib import Path
from subprocess import check_call, check_output
import hashlib
import json
import os
import sys
import tempfile

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent / "model"
BUILD = HERE / "sim_build"
CXX = os.environ.get("CXX", "c++")
FLAGS = [CXX, "-std=c++17", "-O3", "-fPIC", "-dynamiclib" if sys.platform == "darwin" else "-shared"]


def cached(kind, sources, compile_fn):
    h = hashlib.sha256(check_output([CXX, "--version"]))
    for src in [Path(__file__), *sources]:
        h.update(src.read_bytes())
        h.update(b"\0")
    if kind == "fabric":
        h.update(check_output(["yosys", "-V"]))
    dest = BUILD / (kind + "-" + h.hexdigest()[:24])
    if not dest.exists():
        BUILD.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            compile_fn(Path(tmp))
            try:
                Path(tmp).rename(dest)
            except OSError:
                if not dest.is_dir():
                    raise
    return dest


def native():
    cpp = [MODEL / "model.cpp", MODEL / "generate.cpp", HERE / "ahead.cpp"]
    def compile_fn(tmp):
        check_call([*FLAGS, "-I", MODEL, *cpp, "-o", tmp / "model.so"], cwd=tmp)
    return cached("model", [*cpp, MODEL / "model.hpp", MODEL / "quartet.h"], compile_fn) / "model.so"


def logic():
    """The eFPGA that reads its configuration, for every slot without Verilog of its own."""
    sources = [HERE / "logic.cpp", HERE.parent / "lockstep/fabric.h"]
    def compile_fn(tmp):
        check_call([*FLAGS, sources[0], "-o", tmp / "logic.so"], cwd=tmp)
    return cached("logic", sources, compile_fn) / "logic.so"


def lut_metrics(mod):
    # A primary input or a flop output starts a new path.
    drivers = {c["connections"]["Y"][0]: c["connections"]["A"]
               for c in mod["cells"].values() if c["type"] == "$lut"}
    levels = {}
    def depth(bit):
        if bit not in drivers:
            return 0
        if bit not in levels:
            levels[bit] = 1 + max(map(depth, drivers[bit]), default=0)
        return levels[bit]
    return len(drivers), max(map(depth, drivers), default=0)


def fabric(path):
    def compile_fn(tmp):
        (tmp / "fabric.v").write_bytes(path.read_bytes())
        check_call(["yosys", "-q", "-p",
                    "read_verilog fabric.v; hierarchy -check -top fabric; flatten; proc; opt; "
                    "memory_map; opt; dffunmap; check -assert; write_json flat.json; "
                    "synth -top fabric -lut 4; "
                    "write_json mapped.json"], cwd=tmp)
        mod = json.loads((tmp / "mapped.json").read_text())["modules"]["fabric"]
        # Make all DFF inputs and outputs explicit, keeping CXXRTL's
        # noncopyable module and evaluation temporaries out of checkpoints.
        net = json.loads((tmp / "flat.json").read_text())
        flat = net["modules"]["fabric"]
        inputs = "clk pin tx_bit tx_end tx_half tx_act rx_mid rx_end crc_msb rx_hunt rx_last tag".split()
        outputs = "line rx_bit rx_valid tx_stall restart ev crc_bit crc_valid rx_cut".split()
        widths = {"pin": 4, "tag": 4, "line": 4, "ev": 2}
        expected = {k: ("input" if k in inputs else "output", widths.get(k, 1))
                    for k in inputs + outputs}
        actual = {k: (v["direction"], len(v["bits"])) for k, v in flat["ports"].items()}
        if actual != expected:
            raise ValueError(f"section 9 fabric port mismatch: {actual.items() ^ expected.items()}")
        d, q = [], []
        for name, cell in list(flat["cells"].items()):
            if "ff" in cell["type"] or "latch" in cell["type"]:
                if (cell["type"] != "$dff" or int(cell["parameters"]["CLK_POLARITY"], 2) != 1
                        or cell["connections"]["CLK"] != flat["ports"]["clk"]["bits"]):
                    raise ValueError(f"fabric needs positive-edge clk flops, found {cell['type']}")
                d.extend(cell["connections"]["D"])
                q.extend(cell["connections"]["Q"])
                del flat["cells"][name]
        if q:
            flat["ports"]["stateIn"] = {"direction": "input", "bits": q}
            flat["ports"]["stateOut"] = {"direction": "output", "bits": d}
        (tmp / "comb.json").write_text(json.dumps(net))
        check_call(["yosys", "-q", "-p", "read_json comb.json; check -assert; "
                    "write_cxxrtl -g0 fabric.cc"], cwd=tmp)
        (tmp / "cost").write_text("%d LUT4, %d levels" % lut_metrics(mod))
        inc = Path(check_output(["yosys-config", "--datdir"], text=True).strip()) / "include"
        check_call([*FLAGS, f"-DSTATE_BITS={len(q)}", "-isystem", inc / "backends/cxxrtl/runtime", "-I", inc,
                    "-I", tmp, "-I", MODEL, HERE / "fabric.cpp", "-o", "fabric.so"], cwd=tmp)
    dest = cached("fabric", [path, HERE / "fabric.cpp", MODEL / "quartet.h"], compile_fn)
    print(f"{path.name}: {(dest / 'cost').read_text()}", flush=True)
    return dest / "fabric.so"
