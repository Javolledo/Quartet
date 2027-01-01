"""Read one source file, check registers before optimization and infer simple counters."""
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from .pins import INPUTS, OUTPUTS

HERE = Path(__file__).resolve().parent
PORTS = {"clk": "input", "rst_n": "input", **{p: "input" for p, _ in INPUTS},
         **{p: "output" for p, _ in OUTPUTS}}


class FabricError(ValueError):
    pass


def find_yosys():
    """The Yosys of requirements.txt if it is installed next to this Python, and only then the one on PATH: with the same
    version, the same Verilog gives the same words in every computer."""
    return (shutil.which("yowasp-yosys", path=str(Path(sys.executable).parent)) or shutil.which("yosys")
            or shutil.which("yowasp-yosys"))


class Source:
    def __init__(self, path, text, folder):
        self.path, self.folder = path, folder
        self.code = re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
        self.tool = find_yosys()
        if not self.tool:
            self.fail("fabric", "install requirements.txt or put yosys on PATH")
        (folder / "user.v").write_text(text)
        shutil.copyfile(HERE / "counter.v", folder / "counter.v")

    def fail(self, name, message, line=None):
        token = name.split("[")[0].split(".")[0]
        match = re.search(r"\b" + re.escape(token) + r"\b", self.code)
        line = line or (self.code.count("\n", 0, match.start()) + 1 if match else 1)
        raise FabricError(f"{self.path}:{line}: {name}: {message}")

    def run(self, script):
        try:
            proc = subprocess.run([self.tool, "-Q", "-T", "-p", script], cwd=self.folder,
                                  env=dict(os.environ, TMPDIR=str(self.folder)), timeout=75,
                                  capture_output=True, text=True, errors="replace")
        except subprocess.TimeoutExpired:
            self.fail("fabric", "synthesis or proof timed out; simplify the design")
        if proc.returncode:
            error = next((s for s in proc.stderr.splitlines() if "ERROR:" in s), "")
            match = re.search(r"user.v:(\d+)", error)
            reason = error.partition("ERROR:")[2].strip() or "check the tool installation"
            self.fail("fabric", reason, int(match[1]) if match else None)
        return proc.stdout

    def check_text(self):
        if re.findall(r"\bmodule\s+(\w+)", self.code) != ["fabric"]:
            self.fail("fabric", "define one module named fabric")
        for pattern, reason in [
            (r"`(\w+)", "use plain Verilog without directives"),
            (r"\b(?:reg|wire|logic)\s+(?:\[[^]]+\]\s*)?(\w+)\s*\[", "memory is unavailable; use a packed vector"),
            (r"\b(?:inout|tri)\b\s*(?:\[[^]]+\]\s*)?(\w+)", "tristate belongs in the pin matrix"),
            (r"\bassign\s+(\w+)[^;]*?'[bBhHdDoO]?[zZ]", "tristate belongs in the pin matrix"),
        ]:
            m = re.search(pattern, self.code)
            if m:
                self.fail(m[1], reason, self.code.count("\n", 0, m.start()) + 1)

    def check(self, m):
        ports = m["ports"]
        for name, p in ports.items():
            if name not in PORTS:
                close = difflib.get_close_matches(name, PORTS, n=1, cutoff=0)[0]
                self.fail(name, f"unknown port; did you mean {close}?")
            if p["direction"] != PORTS[name]:
                self.fail(name, f"declare this port as {PORTS[name]}")
            width = {"pin": 4, "tag": 4, "pin_q": 2, "line": 4, "ev": 2}.get(name, 1)
            if p.get("upto") or p.get("offset") or len(p["bits"]) > width:
                self.fail(name, f"use at most {width} bits, descending to bit 0")
            if "z" in p["bits"]:
                self.fail(name, "tristate belongs in the pin matrix")
        if not any(d["direction"] == "output" for d in ports.values()):
            self.fail("fabric", "declare at least one output")
        if m.get("memories"):
            self.fail(next(iter(m["memories"])), "memory is unavailable; use a packed vector")
        clk = ports.get("clk", {}).get("bits")
        rst = ports.get("rst_n", {}).get("bits")
        counter = None
        for inst, c in m["cells"].items():
            t, p, k = c["type"], c["connections"], c["parameters"]
            if t == "fabric_counter":
                if counter:
                    self.fail(inst, f"second counter after {counter}; implement one in registers")
                counter = inst
                if (not clk or not rst or p.get("clk") != clk or p.get("rst_n") != rst
                        or not p.get("en") or not p.get("clr")):
                    self.fail(inst, "connect clk, rst_n, en and clr")
                for key, bits in k.items():
                    if not set(bits) <= set("01") or int(bits, 2) > (15 if key == "LIMIT" else 1):
                        self.fail(inst, "use LIMIT 0 to 15 and SAT and CLR_EN 0 or 1")
            if t == "$tribuf" or any("z" in bits for bits in p.values()):
                self.fail(signal(m, p.get("Y", [])), "tristate belongs in the pin matrix")
            if "latch" in t:
                self.fail(signal(m, p["Q"]), "latch inferred; assign a value in every branch")
            if "dff" in t:
                name = signal(m, p["Q"])
                if p.get("CLK") != clk or int(k["CLK_POLARITY"], 2) != 1:
                    self.fail(name, "negedge or derived clock; use posedge clk")
                if (t != "$adff" or p["ARST"] != rst or int(k["ARST_POLARITY"], 2)
                        or not set(k["ARST_VALUE"]) <= set("01")):
                    self.fail(name, "missing reset value; use negedge rst_n and if (!rst_n) assign a constant")
        return counter

    def synthesize(self):
        self.check_text()
        self.run("read_verilog -sv -noautowire -DMAPPING counter.v user.v; hierarchy -check -top fabric; "
                 "proc -norom; write_json raw.json; opt -full; write_json opt.json")
        raw = json.loads((self.folder / "raw.json").read_text())["modules"]["fabric"]
        counter = self.check(raw)
        opt = json.loads((self.folder / "opt.json").read_text())
        self.inferred = None if counter else infer(opt["modules"]["fabric"])
        # The JSON reader drops module parameter declarations. Keep the
        # counter settings outside the black box until synthesis is done.
        settings = {}
        for inst, c in opt["modules"]["fabric"]["cells"].items():
            if c["type"] == "fabric_counter":
                settings[inst], c["parameters"] = c["parameters"], {}
        (self.folder / "map.json").write_text(json.dumps(opt))
        return self.logic("read_json map.json; hierarchy -top fabric; ", settings)

    def soft_counter(self):
        # The control selectors only see first-level LUTs. Implement the whole
        # counter in elements so its next state can use both levels.
        self.inferred = None
        return self.logic("read_verilog -sv -noautowire counter.v user.v; "
                          "hierarchy -top fabric; proc -norom; flatten; opt -full; ", {})

    def logic(self, read, settings):
        self.run(read + "check -assert; "
                 "synth -top fabric -flatten -run begin:fine; opt -full; techmap; opt -full; "
                 "dfflegalize -cell $_DFF_PN0_ x -cell $_DFFE_PN0P_ x; opt -full; "
                 "simplemap; aigmap; opt_clean -purge; write_json logic.json")
        logic = json.loads((self.folder / "logic.json").read_text())["modules"]["fabric"]
        for inst, c in logic["cells"].items():
            if c["type"] == "fabric_counter":
                c["parameters"] = settings[inst]
        return logic


def signal(m, bits):
    return min((n for n, d in m["netnames"].items() if not d["hide_name"] and set(d["bits"]) & set(bits)),
               key=lambda n: (len(n), n), default="fabric")


def infer(m):
    """Match the entire register feedback path. Leave other arithmetic in LUTs."""
    cells = m["cells"]
    drivers = {p["Y"][0]: (c["type"], p) for c in cells.values()
               if (p := c["connections"]).get("Y")}

    def driver(bits, kind):
        t, p = drivers.get(bits[0], (None, {}))
        return p if t == kind and p["Y"][:len(bits)] == bits else None

    for inst, cell in sorted(cells.items()):
        if cell["type"] not in ("$adff", "$adffe"):
            continue
        p, k = cell["connections"], cell["parameters"]
        q, d = p["Q"], p["D"]
        n = len(q)
        if not 2 <= n <= 4 or int(k["ARST_VALUE"], 2) or not int(k.get("EN_POLARITY", "1"), 2):
            continue
        name = signal(m, q)
        if name == "fabric" or m["netnames"][name]["bits"] != q:
            continue
        limit = (1 << n) - 1
        mux = driver(d, "$mux")
        if mux:
            eq = driver(mux["S"], "$eq")
            if not eq or eq["A"] != q or set(eq["B"]) - set("01") or mux["B"][:n] != ["0"] * n:
                continue
            limit = int("".join(reversed(eq["B"])), 2)
            if limit >= 1 << n:
                continue
            d = mux["A"][:n]
        add = driver(d, "$add")
        if not add or add["A"] != q or add["B"] != ["1"] + ["0"] * (len(add["B"]) - 1):
            continue
        cell.update(type="fabric_counter", parameters={"LIMIT": f"{limit:032b}"},
                    port_directions=dict(clk="input", rst_n="input", en="input", clr="input", q="output", tc="output"),
                    connections=dict(clk=p["CLK"], rst_n=p["ARST"], en=p.get("EN", ["1"]), clr=["0"], q=q, tc=[]))
        return name, n
