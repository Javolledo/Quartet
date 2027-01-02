"""Proves the guard again as it is in the bitstream: states in another code, merged flip-flops, LUTs.

    python fpga/acorn/proof/built.py fpga/build/out/quartet-acorn-flash-d40-s1.netlist.json         # Yosys
    python fpga/acorn/proof/built.py fpga/build/vivado/d20-base/quartet-acorn-vivado-d20-base.netlist.v   # Vivado
    python fpga/acorn/proof/built.py --copies fpga/build/copies      # what vivado_copies.tcl has made there

The first file is the netlist that build.sh gives to nextpnr, the second the one that vivado.tcl writes after the route, in the
same run as the bitstream. Starting at the pads, this takes out of it the flip-flops of the guard and the logic before
them, with the models of Yosys for the primitives. Then:

1. The rules of flash_rules.sv. Whatever feeds the guard may have any value in any clock.
2. At the same inputs the pads do in every clock what flash_guard.sv does, for any number of clocks.
3. The whole bench of guard.py, with the chip at 30 and at 60 MHz.
4. Around it: each of the four ports of the flash is driven by its own buffer and nothing else, with the right pull (only Vivado has them in
   the netlist), and every flip-flop of the guard, and each one that feeds it, takes the rising edge of the clock of the chip. The proofs do not
   see that: in them all flip-flops step together, and they begin before the buffers. So it has spoiled copies of its own.
5. Spoiled copies: the output of each LUT inverted, one at a time. The comparison has to reject every one, and each
   rule at least one: else it would prove nothing here.

--copies: the spoiled copies of guard.py, each through the synthesis of Vivado. The same rule has to reject each netlist
that rejects the source, and the good one has to pass: so an error of the guard does not get lost on the way.

What comes after these netlists is not covered: placement, routing (Yosys), and the bits of the FPGA (both)."""
import hashlib
import itertools
import json
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import guard

LOGIC = re.compile(r"LUT[1-6]$|MUXF[78]$|CARRY4$|INV$")
GLBL = "`ifndef GLBL"                           # from here on a netlist of Vivado has its module for the global reset
ROLES = ("cs_n", "sck", "mosi")
PORTS = {"flash_cs_n_o": ("u_obuft_cs", "PULLUP"), "flash_mosi_o": ("u_obuft_mosi", "PULLUP"),
         "flash_wp_n_o": ("u_obuft_wp", "PULLDOWN"), "flash_hold_n_o": ("u_obuft_hold", "PULLUP")}
CLOCK = "u_clock_gen.u_bufg"                    # the buffer of the clock of the chip


def read(path):
    """The module top of a netlist as Yosys writes it in JSON. That of Vivado is only flattened: nothing is optimised."""
    if path.suffix == ".json":
        return json.loads(path.read_text())["modules"]["top"]
    with tempfile.TemporaryDirectory() as work:
        flat, library = Path(work, "flat.json"), models().replace("cells_sim.v", "cells_xtra.v")
        status, text = guard.command("yosys", "-qq", "-p", "read_verilog -lib %s %s; read_verilog -DGLBL %s; hierarchy "
                                     "-check -top top; flatten; select top; write_json -selected %s"
                                     % (models(), library, path, flat))
        if status:
            raise SystemExit("Yosys: " + text[-600:])
        return json.loads(flat.read_text())["modules"]["top"]


class Built:
    """The guard inside the netlist of the whole FPGA. A net is its number in the file."""

    def __init__(self, top):
        self.cells = top["cells"]
        self.driver = {}
        for name, cell in self.cells.items():
            for port, nets in cell["connections"].items():
                if cell["port_directions"][port] == "output":
                    self.driver.update((net, name) for net in nets if isinstance(net, int))
        self.ports = {name: entry["bits"][0] for name, entry in top["ports"].items() if len(entry["bits"]) == 1}
        self.names = {name: entry["bits"][0] for name, entry in top["netnames"].items()}
        self.vivado = "u_flash_guard.closed_q_reg" in self.cells
        self.pads()
        self.members()

    def pin(self, cell, port):
        return self.cells[cell]["connections"][port][0]

    def pads(self):
        """What goes to the flash, read at the primitives of the pads."""
        self.out = {"cs_n_o": self.pin("u_obuft_cs", "I"), "mosi_o": self.pin("u_obuft_mosi", "I"),
                    "sck_o": self.pin("u_startup", "USRCCLKO"), "released_o": self.pin("u_startup", "USRCCLKTS"),
                    "closed_o": self.pin("u_flash_guard.closed_q_reg", "Q") if self.vivado else
                    self.names["u_flash_guard.closed_q"]}
        tied = [self.pin("u_obuft_wp", "I"), self.pin("u_obuft_hold", "I"), self.pin("u_startup", "GSR"),
                self.pin("u_startup", "GTS"), self.pin("u_startup", "KEYCLEARB")]
        released = {self.pin("u_obuft_" + pad, "T") for pad in ("cs", "mosi", "wp", "hold")}
        if tied != ["0", "1", "0", "0", "1"] or released != {self.out["released_o"]}:
            raise SystemExit("the pads are not connected as in top.sv: %s %s" % (tied, released))

    def inputs(self, name):
        cell = self.cells[name]
        return [net for port, nets in cell["connections"].items() if cell["port_directions"][port] == "input"
                for net in nets if isinstance(net, int)]

    def before(self, nets):
        """The logic before these nets, and the nets where it begins: flip-flops, mostly."""
        logic, begin, todo = set(), set(), list(nets)
        while todo:
            net = todo.pop()
            name = self.driver.get(net)
            if name is None or not LOGIC.match(self.cells[name]["type"]):
                begin.add(net)
            elif name not in logic:
                logic.add(name)
                todo += self.inputs(name)
        return logic, begin

    def members(self):
        """The flip-flops of the guard: those at the pads, and each one that feeds them and is fed by them in one
        clock, until there are no more. One that were missed would count as an input with any value: the rules would
        be harder to keep, not easier."""
        flops = {self.driver[net] for net in self.out.values()}
        while True:
            self.logic, begin = self.before(net for name in flops for net in self.inputs(name))
            own = {self.pin(name, "Q") for name in flops}
            more = set()
            for net in begin - own:
                name = self.driver.get(net)
                if name and self.cells[name]["type"].startswith("FD") and own & self.before(self.inputs(name))[1]:
                    more.add(name)
            if not more:
                break
            flops |= more
        self.flops = flops
        self.clock = self.pin(next(iter(flops)), "C")
        resets = {self.pin(name, port) for name in flops for port in ("CLR", "PRE") if port in
                  self.cells[name]["connections"]}
        if len(resets) != 1 or {self.pin(name, "C") for name in flops} != {self.clock}:
            raise SystemExit("the guard has more than one clock or reset")
        (self.reset,) = self.before(resets)[1]
        self.free = sorted(begin - own - {self.clock, self.reset})

    def around(self):
        """What is wrong beside the logic: the ports of the flash, and the clock and its edge. Empty if nothing."""
        wrong, on_net = [], {self.ports[port]: [] for port in PORTS}
        for name, cell in self.cells.items():
            for port, nets in cell["connections"].items():
                for net in nets:
                    if net in on_net:
                        on_net[net].append((cell["type"], name if cell["type"] == "OBUFT" else "", port))
        for port, (buffer, pull) in PORTS.items():
            want = [("OBUFT", buffer, "O")] + [(pull, "", "O")] * self.vivado
            if sorted(on_net[self.ports[port]]) != sorted(want):
                wrong.append("%s has %s" % (port, sorted(on_net[self.ports[port]])))
        if self.driver.get(self.clock) != CLOCK or self.cells[CLOCK]["type"] != "BUFG":
            wrong.append("the clock of the guard comes from %s" % self.driver.get(self.clock))
        for name in sorted(self.flops | {self.driver.get(net) for net in self.free}, key=str):
            cell = self.cells.get(name, {"type": "nothing", "parameters": {}})
            if cell["type"] not in ("FDCE", "FDPE", "FDRE", "FDSE") or self.pin(name, "C") != self.clock:
                wrong.append("%s, a %s, is not a flip-flop of that clock" % (name, cell["type"]))
            elif int(str(cell["parameters"].get("IS_C_INVERTED", "0")), 2):
                wrong.append("%s takes the falling edge" % name)
        return wrong

    def chip(self):
        """The inputs by source: the pins of the chip as (value, enable) candidates, and the two levels."""
        found = {"value": [], "enable": []}
        for net in self.free if self.vivado else ():        # the flip-flops have the names of the source
            name = self.driver[net]
            for text, role in (("u_pins.level_q_reg[", "value"), ("u_pins.enable_q_reg[", "enable")):
                if text in name:
                    found[role].append(net)
            if name.startswith("u_jtag_regs.ctrl_q_reg["):
                found["on_i"] = net
            elif name == "u_eos_sync.pin_q2_reg[0]":
                found["eos_i"] = net
        for net in () if self.vivado else self.free:
            cell = self.cells[self.driver[net]]
            source = cell["attributes"].get("src", "")
            if "src/pins.sv" in source:             # only the enable of a pin is held: its CE is not tied to 1
                found["value" if cell["connections"]["CE"] == ["1"] else "enable"].append(net)
            elif "jtag_regs.sv" in source:
                found["on_i"] = net
            elif net == self.names["eos_level"]:
                found["eos_i"] = net
        return found

    def levels(self):
        """The two inputs that do not come from the chip, tied to the ports of their name: the rules look at on_i."""
        chip = self.chip()
        return {chip["on_i"]: "on_i", chip["eos_i"]: "eos_i"}

    def verilog(self, pins=None, inverted=None, name="flash_guard"):
        """The module with the ports of flash_guard.sv. pins: net -> expression; the others may have any value."""
        pins = pins or {}
        lines = ["module %s (input clk, rst_n, on_i, eos_i, cs_n_i, sck_i, mosi_i," % name,
                 "   output cs_n_o, sck_o, mosi_o, released_o, ready_o, closed_o);", "   assign ready_o = 1'b0;"]
        nets = {net for cell in self.logic | self.flops for bits in self.cells[cell]["connections"].values()
                for net in bits if isinstance(net, int)}
        lines += ["   %swire n%d;" % ("(* anyseq *) " if net in self.free and net not in pins else "", net)
                  for net in sorted(nets)]
        lines += ["   assign n%d = clk;" % self.clock, "   assign n%d = rst_n;" % self.reset]
        lines += ["   assign n%d = %s;" % item for item in pins.items()]
        lines += ["   assign %s = n%d;" % item for item in self.out.items()]
        for cell in sorted(self.logic | self.flops):
            lines += self.instance(cell, cell == inverted)
        return "\n".join(lines + ["endmodule", ""])

    def instance(self, name, inverted):
        cell, kind = self.cells[name], self.cells[name]["type"]
        parameters = dict(cell["parameters"])
        if inverted:
            parameters["INIT"] = parameters["INIT"].translate(str.maketrans("01", "10"))
        values = ", ".join(".%s(%d'b%s)" % (key, len(value), value) for key, value in parameters.items())
        ports = ", ".join(".%s({%s})" % (port, ", ".join("n%d" % net if isinstance(net, int) else "1'b" + net
                                                          for net in reversed(nets)))
                          for port, nets in cell["connections"].items() if nets)
        label = "closed_ff" if name == self.driver[self.out["closed_o"]] else \
            "c%d" % cell["connections"]["Q" if "Q" in cell["connections"] else "O"][0]
        return ["   %s %s%s (%s);" % (kind, "#(%s) " % values if values else "", label, ports)]


def changed(top, changes):
    """A copy of the netlist with these cells changed: {name: what replaces parts of it}. A new name is a new cell."""
    cells = dict(top["cells"])
    for name, parts in changes.items():
        old = cells.get(name, {})
        cells[name] = {**old, **{key: {**old.get(key, {}), **value} if isinstance(value, dict) else value for key, value in parts.items()}}
    return {**top, "cells": cells}


def spoil_around(top, built):
    """(what, netlist) for each error that the proofs cannot see, as the second reader planted them."""
    port = {name: [built.ports[name]] for name in PORTS}
    out = {role: built.driver[net] for role, net in built.out.items()}
    tck = next(net for name, cell in top["cells"].items() if cell["type"] == "BSCANE2" for net in cell["connections"]["TCK"])
    chip = next(net for net in built.free if "u_pins" in built.driver[net] or not built.vivado)

    def to(**ports):
        return {"u_obuft_" + name: {"connections": {"O": port[net]}} for name, net in ports.items()}

    def falling(*names):
        return {out[name]: {"parameters": {"IS_C_INVERTED": "1"}} for name in names}

    extra = {"type": "OBUF", "parameters": {}, "attributes": {}, "port_directions": {"I": "input", "O": "output"}}
    cases = [("CS and MOSI exchanged after their buffers", to(cs="flash_mosi_o", mosi="flash_cs_n_o")),
             ("WP and HOLD exchanged after their buffers", to(wp="flash_hold_n_o", hold="flash_wp_n_o")),
             ("a second buffer on CS, from a pin of the chip", {"extra": {**extra, "connections": {"I": [chip], "O": port["flash_cs_n_o"]}}}),
             ("the guard on TCK", {name: {"connections": {"C": [tck]}} for name in built.flops}),
             ("one flip-flop that feeds it on TCK", {built.driver[chip]: {"connections": {"C": [tck]}}}),
             ("the release on the falling edge", falling("released_o")), ("CS and MOSI on the falling edge", falling("cs_n_o", "mosi_o")),
             ("SCK on the falling edge", falling("sck_o"))]
    if built.vivado:
        pull = next(name for name, cell in top["cells"].items() if cell["type"] == "PULLUP" and cell["connections"]["O"] == port["flash_cs_n_o"])
        cases.append(("a pull-down on CS", {pull: {"type": "PULLDOWN"}}))
    return [(what, changed(top, changes)) for what, changes in cases]


def around(netlist):
    try:
        return Built(netlist).around()
    except SystemExit as error:                 # it does not get so far: seen too
        return [str(error)]


def models():
    return guard.command("yosys-config", "--datdir")[1].strip() + "/xilinx/cells_sim.v"


def bench(text, first=0, last=255, mhz=30, closed="dut.closed_ff.Q"):
    """The bench of guard.py on this netlist. closed: where it has the flip-flop that only a load clears, None if it has none."""
    where = "-DCLOSED=" + closed if closed else "-DNEVER_CLOSED"
    with tempfile.TemporaryDirectory() as work:
        cells = Path(work, "built.v")
        cells.write_text(text)
        return guard.simulate(cells, first, last, "-DBUILT", where, "-s", "guard_tb", models(), mhz=mhz)


def find_pins(built):
    """Which flip-flop of the chip is which wire. Only with the right answer does a good order go through whole."""
    chip, right = built.chip(), []
    for values in itertools.permutations(chip["value"]):
        for enables in itertools.permutations(chip["enable"]):
            pins = built.levels()
            pins.update(zip(values, (role + "_i" for role in ROLES)))
            pins.update((net, "1'b1") for net in enables)
            if bench(built.verilog(pins), 0x9F, 0x9F).startswith("ok:"):
                right.append(pins)
            break                                   # all enables are 1: their order does not matter
    if len(chip["enable"]) != 3 or len(right) != 1 or set(right[0]) != set(built.free):
        raise SystemExit("the pins of the chip were not found: %s" % chip)
    return right[0]


SAME = """module flash_rules (input clk, rst_n, on, eos, cs_n_in, sck_in, mosi_in, output bad_o);
   logic [4:0] a, b;
   flash_guard u_rtl (.clk(clk), .rst_n(rst_n), .on_i(on), .eos_i(eos), .cs_n_i(cs_n_in), .sck_i(sck_in),
      .mosi_i(mosi_in), .cs_n_o(a[0]), .sck_o(a[1]), .mosi_o(a[2]), .released_o(a[3]), .closed_o(a[4]));
   guard_built u_built (.clk(clk), .rst_n(rst_n), .on_i(on), .eos_i(eos), .cs_n_i(cs_n_in), .sck_i(sck_in),
      .mosi_i(mosi_in), .cs_n_o(b[0]), .sck_o(b[1]), .mosi_o(b[2]), .released_o(b[3]), .closed_o(b[4]));
   assign bad_o = (a != b);
endmodule
"""


def prove(text, rule, same=False, bound=None):
    with tempfile.TemporaryDirectory() as work:
        cells, top = Path(work, "built.v"), Path(work, "same.sv")
        cells.write_text(text)
        top.write_text(SAME)
        files = [models(), cells] + ([guard.GUARD, top] if same else [guard.HERE / "flash_rules.sv"])
        return guard.prove(files, None if same else rule, work, bound)


def rejects(built, luts, rule):
    """The first copy with one LUT inverted that breaks this rule within 120 clocks."""
    for name in luts:
        answer = prove(built.verilog(built.levels(), inverted=name), rule, bound=120)
        if answer.startswith("broken"):
            return answer
    return None


def copy(path, rules, in_simulation):
    """What the rules and the bench at both clocks say of one netlist of vivado_copies.tcl."""
    text = path.read_text().split(GLBL)[0]
    with tempfile.TemporaryDirectory() as work:
        cells = Path(work, "copy.v")
        cells.write_text(text)
        answers = [guard.prove([models(), cells, guard.HERE / "flash_rules.sv"], rule, work) for rule in rules]
    closed = "dut.closed_q_reg.Q" if "closed_q_reg" in text else None
    if not closed and "assign closed_o = \\<const0> ;" not in text:     # a copy that never closes has a constant there
        raise SystemExit("%s: no closed_q_reg, and closed_o is not 0" % path.name)
    return answers, [bench(text, mhz=mhz, closed=closed) for mhz in guard.CLOCKS] if in_simulation else []


def copies(folder):
    good = True
    with ThreadPoolExecutor(4) as pool:
        whole = pool.submit(copy, folder / "good.v", range(len(guard.RULES)), True)
        jobs = [pool.submit(copy, folder / ("%02d.v" % number), () if rule is None else (rule,), in_simulation)
                for number, (_, _, _, rule, in_simulation) in enumerate(guard.BROKEN, 1)]
        answers, lines = whole.result()
        right = all(a == "proved" for a in answers) and all(line.startswith("ok:") for line in lines)
        good &= right
        print("%-11s the good one: %d of %d rules proved; %s" % ("ok" if right else "FAILED", answers.count("proved"),
                                                              len(answers), "; ".join(lines)), flush=True)
        for (what, _, _, rule, _), job in zip(guard.BROKEN, jobs):
            answers, lines = job.result()
            seen = all(a.startswith("broken") for a in answers) and all(line.startswith("FAILED") for line in lines)
            good &= seen
            said = ["%s: %s" % (guard.RULES[rule], a) for a in answers]
            said += ["simulation at 30 and 60 MHz: " + ", ".join(lines)] if lines else []
            print("%-11s spoiled: %-42s %s" % ("rejected" if seen else "NOT NOTICED", what, "; ".join(said)), flush=True)
    return not good


def main():
    if sys.argv[1:2] == ["--copies"] and len(sys.argv) == 3:
        return copies(Path(sys.argv[2]))
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    path, good = Path(sys.argv[1]), True
    top = read(path)
    built = Built(top)
    print("%s, SHA-256 %s" % (path.name, hashlib.sha256(path.read_bytes()).hexdigest()))
    print("its inputs: " + ", ".join("%s = %s" % (built.driver[net], what) for net, what in sorted(
        find_pins(built).items())))
    print("the guard in it: %d flip-flops, %d cells of logic, %d inputs" % (len(built.flops), len(built.logic),
                                                                          len(built.free)), flush=True)
    wrong = built.around()
    good &= not wrong
    print("%-11s around it: four ports with one buffer each%s, one clock, rising edges %s" % (
        "FAILED" if wrong else "ok", " and its pull" * built.vivado, "; ".join(wrong)), flush=True)
    for what, netlist in spoil_around(top, built):
        found = around(netlist)
        good &= bool(found)
        print("%-11s spoiled: %-45s %s" % ("rejected" if found else "NOT NOTICED", what, "; ".join(found)[:150]), flush=True)
    pins = find_pins(built)
    with ThreadPoolExecutor(4) as pool:
        names = list(guard.RULES) + ["the same as flash_guard.sv in every clock"]
        jobs = [pool.submit(prove, built.verilog(built.levels()), rule) for rule in range(len(guard.RULES))]
        jobs.append(pool.submit(prove, built.verilog(pins, name="guard_built"), 0, True))
        benches = [(mhz, pool.submit(bench, built.verilog(pins), first, first + 15, mhz))
                   for mhz in guard.CLOCKS for first in range(0, 256, 16)]
        for name, job in zip(names, jobs):
            good &= job.result() == "proved"
            print("%-11s %s%s" % ("proved" if job.result() == "proved" else "FAILED", name,
                                  "" if job.result() == "proved" else ": " + job.result()), flush=True)
        for clock in guard.CLOCKS:
            said = [job.result() for mhz, job in benches if mhz == clock]
            runs = sum(int(re.search(r"(\d+) runs", line)[1]) for line in said if line.startswith("ok:"))
            whole = all(line.startswith("ok:") for line in said)
            good &= whole
            print("simulation  %d MHz %s: %d runs" % (clock, "ok" if whole else "FAILED", runs), flush=True)
        luts = sorted(name for name in built.logic if "INIT" in built.cells[name]["parameters"])
        lines = pool.map(lambda name: prove(built.verilog(pins, inverted=name, name="guard_built"), 0, True), luts)
        missed = [name for name, line in zip(luts, lines) if not line.startswith("broken")]
        good &= not missed
        print("spoiled     %d of %d copies with one LUT inverted rejected by the comparison %s"
              % (len(luts) - len(missed), len(luts), " ".join(missed)), flush=True)
        answers = pool.map(lambda rule: rejects(built, luts, rule), range(len(guard.RULES)))
        for name, answer in zip(guard.RULES, answers):
            good &= bool(answer)
            print("%-11s by one of those copies: %s: %s" % ("rejected" if answer else "NOT NOTICED", name, answer),
                  flush=True)
    return not good


if __name__ == "__main__":
    sys.exit(main())
