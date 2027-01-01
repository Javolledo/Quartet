"""Proves the property of docs/spec.md, section 6, on the RTL of src/. See README.md.

    ./run.sh                   every lemma, with 1 and 2 clusters, latches and flip-flops
    ./run.sh --quick           only one cluster with latches
    ./run.sh --broken [word]   the same proof on broken copies of src/, all or those with that word in their name. Each one has to fail
"""
import json
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from broken import BROKEN

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
BUILD = HERE / "build"
LIMIT = 100                                        # seconds for a group of lemmas
SAT, UNSAT = 10, 20
CL = "u_core.g_cluster[{c}].u_cluster."
LU = CL + "g_lu[{u}].u_lu."
PIN = "u_core.u_pins."

# ---- Signals that isolation.sv looks at: name, path in the chip, what it is repeated over ----
PROBES = [
    ("time_q", "u_core.u_timebase.time_q", ""),
    ("group_word", CL + "u_regs.u_group.word_o", "c"),
    ("memgrp_word", CL + "u_regs.u_memgrp.word_o", "c"),
    ("we_group", CL + "u_regs.we_group_q", "c"),
    ("we_memgrp", CL + "u_regs.we_memgrp_q", "c"),
    ("run", CL + "u_regs.run_q", "c"),
    ("x_run", CL + "u_seq.x_run_q", "c"),
    ("x_instr", CL + "u_seq.x_instr_q", "c"),
    ("bus_req", CL + "u_seq.bus_req_o", "c"),
    ("host_req", CL + "host_req_i", "c"),
    ("psel", LU + "psel", "cu"),
    ("prog_addr", CL + "u_prog_mem.addr_i", "c"),
    ("prog_word", CL + "u_prog_mem.u_macro.word", "c"),
    ("data_en", CL + "u_data_mem.en_i", "c"),
    ("data_we", CL + "u_data_mem.we_i", "c"),
    ("data_addr", CL + "u_data_mem.addr_i", "c"),
    ("data_wdata", CL + "u_data_mem.wdata_i", "c"),
    ("data_word", CL + "u_data_mem.u_macro.word", "c"),
    ("pin_word", PIN + "g_cfg[{p}].u_cfg.word_o", "p"),
    ("pin_we", PIN + "cfg_we_i", ""),
    ("pin_addr", PIN + "cfg_addr_i", ""),
    ("pin_data", PIN + "cfg_data_i", ""),
]

# ---- Who owns each flip-flop ----
# Of the whole chip, and equal in both copies always.
COMMON = ["u_reset_sync.settle_q", "u_reset_sync.release_q", "u_input_sync.pin_q1[15:3]", "u_input_sync.pin_q2[15:3]",
          "u_core.u_timebase.time_q", "u_core.u_timebase.high_late_q"]
COMMON_CLUSTER = [CL + "u_regs.u_group.word_o", CL + "u_regs.u_memgrp.word_o"]
# No write to the configuration is on its way.
ZERO = [CL + "u_regs.we_group_q", CL + "u_regs.we_memgrp_q"]
# One slice for each thread, by its number: path and bits per thread.
THREAD = [("u_regs.run_q", 1), ("u_seq.pc_q", 10), ("u_seq.u_timed.valid_q", 1), ("u_seq.u_timed.pin_q", 4),
          ("u_seq.u_timed.level_q", 1), ("u_seq.u_timed.enable_q", 1), ("u_flags.mail_q", 2), ("u_flags.hev_q", 2),
          ("u_regs.err_q", 4)]
# What walks through the pipeline. Place n is the thread that executed n clocks ago, place 3 also the one that executes next.
# With a condition, the register only means something while the condition is 1.
LOADS = "u_seq.w_we_q", "u_seq.w_load_q"
PLACE = [
    *((f"u_seq.u_regs.place{n}_q", n, ()) for n in range(4)),
    *((f"u_seq.lag{n}_q", n, ()) for n in range(4)),
    *((f"u_seq.{r}[{n}]", n, ()) for r in ("z_q", "n_q", "stale_q") for n in range(4)),
    *((f"u_seq.soon{n}_q", n, ()) for n in (0, 2, 3)),
    ("u_seq.d_run_q", 3, ()),
    ("u_prog_mem.u_macro.A_DOUT", 3, ("u_seq.d_run_q",)),
    ("u_seq.x_run_q", 0, ()),
    ("u_seq.x_instr_q", 0, ("u_seq.x_run_q",)),
    ("u_seq.w_we_q", 1, ()),
    ("u_seq.w_load_q", 1, ("u_seq.w_we_q",)),
    ("u_seq.w_sel_q", 1, ("u_seq.w_we_q",)),
    ("u_seq.w_result_q", 1, ("u_seq.w_we_q", "!u_seq.w_load_q")),
    ("u_bus.data_q", 1, LOADS),
    ("u_bus.reg_rdata_q", 1, LOADS),
    ("u_data_mem.u_macro.A_DOUT", 1, (*LOADS, "u_bus.data_q")),
]
# Of a line unit, besides every flip-flop inside it: which bits of the register belong to unit 0. Unit 1 has the bits after them.
LINE_UNIT = [("u_flags.lu_q", (0, 1, 2, 3), 4), ("u_regs.err2_q", (0, 2, 4), 1)]
# All 0 while the host does nothing, besides the two flip-flops of its select, which are 1.
QUIET = ["u_core.u_host.u_req.state_q", "u_core.u_host.u_req.local_we_q", f"{PIN}cfg_we_q"]
# Of the host, which may be different in both copies.
HOST = [r"u_core\.u_host\..*", r"u_input_sync\.pin_q[12]\[[0-2]\]", r".*\.u_bus\.host_prog_q", r".*\.u_regs\.we_irqen_q",
        r".*\.u_regs\.u_irqen\..*"]


def run(cmd, log):
    with open(log, "w") as f:
        return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT).returncode


class Chip:
    """The names and the flip-flops of src/, from Yosys."""

    def __init__(self, src, out, clusters, latch):
        self.src, self.out, self.n, self.latch = src, out, clusters, latch
        out.mkdir(parents=True, exist_ok=True)
        files = [str(src / f) for f in (src / "files.f").read_text().split()] + [str(HERE / "cells.sv")]
        self.read = f"read_verilog -sv -formal -DSRAM_MACRO {'-DCFG_LATCH' if latch else ''} -I{out} {' '.join(files)}"
        code = run(["yosys", "-p", f"{self.read}; chparam -set N_CLUSTER {clusters} tt_um_quartet; hierarchy -check -top "
                    f"tt_um_quartet; proc; flatten; write_json {out}/chip.json"], out / "chip.log")
        if code:
            raise SystemExit(f"Yosys does not read the RTL: {out}/chip.log")
        module = json.loads((out / "chip.json").read_text())["modules"]["tt_um_quartet"]
        self.nets = {n: w["bits"] for n, w in module["netnames"].items()}
        self.ffs = [b for c in module["cells"].values() if re.search("ff|latch", c["type"]) for b in c["connections"]["Q"]]

    def bits(self, path):
        """Net and bit numbers of a path such as a.b[3], a.b[7:4] or a.b."""
        if path in self.nets:
            return path, list(range(len(self.nets[path])))
        net, high, low = re.fullmatch(r"(.*)\[(\d+)(?::(\d+))?\]", path).groups()
        return net, list(range(int(low or high), int(high) + 1))

    def ref(self, copy, path):
        """The same as an expression of Verilog, for Yosys: the whole name is one identifier."""
        net, bits = self.bits(path)
        self.used.setdefault(f"{copy}.{net}", len(self.nets[net]))
        part = "" if len(bits) == len(self.nets[net]) else f"[{bits[-1]}:{bits[0]}]"
        return f"\\{copy}.{net} {part}"

    def line_unit_nets(self, c, u):
        """Every flip-flop of a line unit, by name. The configuration words by their output, for both kinds of cell."""
        prefix = LU.format(c=c, u=u)
        ffs = {b for b in self.ffs}
        nets = []
        for net, bits in self.nets.items():
            if net.startswith(prefix) and "$" not in net:
                if net.endswith(".word_o") or (net.endswith("_q") and not net.endswith("word_q") and ffs & set(bits)):
                    nets.append(net)
        return sorted(nets)

    def rows(self):
        """Lemma, condition, path of each fact about both copies."""
        rows = [("common", "1'b1", p) for p in COMMON]
        for c in range(self.n):
            cl = CL.format(c=c)
            rows += [(f"common{c}", "1'b1", p.format(c=c)) for p in COMMON_CLUSTER]
            for path, width in THREAD:
                name = f"{path.split('.')[-1]}_{c}"
                rows += [(name, f"own_thread[{c}][{t}]", f"{cl}{path}[{width*t + width - 1}:{width*t}]") for t in range(4)]
            for path, n, conditions in PLACE:
                name = re.sub(r"\W+", "_", path.removeprefix("u_seq.").replace("u_macro.", "")).strip("_") + f"_{c}"
                own = [f"own_place[{c}][{n}]"]
                own += [("!" if x[0] == "!" else "") + self.ref("a", cl + x.lstrip("!")) for x in conditions]
                rows.append((name, " && ".join(own), cl + path))
            for u in range(2):
                own = f"own_lu[{c}][{u}]"
                for path, bits, step in LINE_UNIT:
                    rows += [(f"{path.split('.')[-1]}_{c}", own, f"{cl}{path}[{b + step*u}]") for b in bits]
                rows += [(f"lu_{c}{u}", own, net) for net in self.line_unit_nets(c, u)]
        for p in range(14):
            rows += [(f"pin_{p}", f"own_pin[A][{p}]", path) for path in
                     (f"{PIN}g_cfg[{p}].u_cfg.word_o", f"{PIN}level_q[{p}]", f"{PIN}enable_q[{p}]")]
        return rows

    def write(self):
        self.used = {}
        rows = [(lemma, f"!({own}) || {self.ref('a', p)} == {self.ref('b', p)}") for lemma, own, p in self.rows()]
        facts = [p for _, _, p in self.rows()]
        for copy in "ab":
            for c in range(self.n):
                rows += [(f"common{c}", f"!{self.ref(copy, p.format(c=c))}") for p in ZERO]
            # The host port keeps the word of a write to PINn for one clock more: true from reset, whatever the host does.
            # A word that waits (codes 1, 4 and 6) is for a cluster, and it arrived less than three bits ago (codes 4 and 6).
            state, local_we, cluster, bits = [self.ref(copy, "u_core.u_host." + r)
                                              for r in ("u_req.state_q", "u_req.local_we_q", "u_req.cluster_q", "u_spi.cnt_bit_q")]
            rows += [("host", f"!{local_we} || ({bits} == 0 && {state} == 0 && !{cluster})"), ("host", f"{state} == 0 || {state} == 2 || {cluster}"),
                     ("host", f"{state} != 6 || {bits} <= 1"), ("host", f"{state} != 4 || {bits} <= 2"),
                     ("host", f"{state} <= 2 || {state} == 4 || {state} == 6")]
            rows += [(f"pin_{p}", f"!own_pin[A][{p}] || !{self.ref(copy, f'{PIN}cfg_we_q[{p}]')}") for p in range(14)]
        rows += [(f"pin_{p}", f"own_pin[A][{p}] == own_pin[B][{p}]") for p in range(14)]
        facts += [p.format(c=c) for p in ZERO for c in range(self.n)] + [f"{PIN}cfg_we_q"]
        self.check_all_owned(facts)

        probes = []
        for name, path, over in PROBES:
            dims = {"c": self.n, "u": 2, "p": 14}
            width = len(self.nets[path.format(c=0, u=0, p=0)])

            def value(copy, left, at):
                if not left:
                    return self.ref(copy, path.format(**at))
                return "{" + ", ".join(value(copy, left[1:], {**at, left[0]: i}) for i in reversed(range(dims[left[0]]))) + "}"
            shape = "".join(f"[{dims[d] - 1}:0]" for d in over) + (f"[{width - 1}:0]" if width > 1 else "")
            probes.append(f"   logic [1:0]{shape} {name};\n   assign {name} = {{{value('b', over, {})}, {value('a', over, {})}}};")
        busy = [self.ref(x, p.format(c=c)) for x in "ab" for p in QUIET + ZERO for c in range(self.n if "{c}" in p else 1)]
        select = [self.ref(x, f"u_input_sync.pin_q{n}[0]") for x in "ab" for n in (1, 2)]
        probes.append(f"   logic quiet;\n   assign quiet = ~|{{{', '.join(busy)}}} && &{{{', '.join(select)}}};")
        self.save("probes.svh", probes, self.used.items())

        self.row_lemma = [lemma for lemma, _ in rows]
        self.lemmas = list(dict.fromkeys(lemma for lemma, _ in rows))
        text = [f"   (* keep *) logic [{len(rows) - 1}:0] rows;"] + [f"   assign rows[{i}] = {r};" for i, (_, r) in enumerate(rows)]
        host = ", ".join(f"rows[{i}]" for i, (lemma, _) in enumerate(rows) if lemma == "host")
        text += [f"   (* keep *) logic host_rows;\n   assign host_rows = &{{{host}}};"]
        text += ["`ifndef WITNESS", "   always_comb begin", "      if (step) begin"]
        for lemma in self.lemmas:
            text.append(f"         {lemma}: assert (&{{{', '.join(f'rows[{i}]' for i, (n, _) in enumerate(rows) if n == lemma)}}});")
        self.save("rows.svh", text + ["      end", "   end", "`endif"])
        self.lemmas += ["write", "out", "quiet_host"]

    def save(self, name, text, names=()):
        """names are the nets inside the chips. Yosys joins them by name when it flattens, Icarus (witness.sv) follows the path."""
        (self.out / "witness").mkdir(exist_ok=True)
        for folder, line in ((self.out, "   (* hierconn *) wire [{w}:0] \\{n} ;"), (self.out / "witness", "   wire [{w}:0] \\{n} = {n};")):
            (folder / name).write_text("\n".join([line.format(w=w - 1, n=n) for n, w in names] + text) + "\n")

    def check_all_owned(self, facts):
        """Every flip-flop is in a row, or belongs to the host. So nothing of the group can be left out."""
        owned = set()
        for path in facts:
            net, bits = self.bits(path)
            owned |= {self.nets[net][b] for b in bits}
            if net.endswith(".word_o"):                    # the flip-flops behind it, in the version without latches
                owned |= set(self.nets.get(net[:-1] + "q", ()))
        for net, bits in self.nets.items():
            for i, b in enumerate(bits):
                if any(re.fullmatch(h, x) for h in HOST for x in (net, f"{net}[{i}]")):
                    owned.add(b)
        lost = set(self.ffs) - owned
        if lost:
            raise SystemExit("flip-flops without an owner: " + ", ".join(n for n, w in self.nets.items() if lost & set(w)))

    def failed(self, text, lemmas):
        """Which lemmas a counterexample breaks, from the table that Yosys prints."""
        value = {(m[1], m[2]): m[3] for m in re.finditer(r"^ +(\d+) \\(\S+) .*?([01]+)$", text, re.M)}
        names = [n for n, x in zip(self.row_lemma, reversed(value["2", "rows"])) if x == "0"]
        names += [n for n, x in (("write", "same_write"), ("out", "same_out")) if "0" in value["1", x]]
        return [n for n in dict.fromkeys(names) if n in lemmas] or ["quiet_host"]

    def prepare(self, out=None, read=None):
        """The two copies and isolation.sv, flat, in out/proof.il."""
        out = out or self.out
        code = run(["yosys", "-p", f"{read or self.read} {HERE}/isolation.sv; chparam -set N {self.n} isolation; hierarchy -check -top isolation; "
                    f"proc; flatten; memory_map; setundef -undriven -anyseq; chformal -lower; async2sync; dffunmap; opt -full; setundef -anyseq; check -assert; write_rtlil {out}/proof.il"],
                   out / "proof.log")
        if code:
            raise SystemExit(f"Yosys does not build the proof: {out}/proof.log")


STEP = "-seq 2 -set-at 1 step 0 -set-at 2 step 1 -set-assumes"


def solve(chip, out, name, lemmas, options=STEP, quick=1, again=False):
    """True if the lemmas are proved, else the list of those that fail. The solver of Yosys tries first, and then CaDiCaL."""
    log, cnf = out / f"{name}.log", out / f"{name}.cnf"
    keep = " ".join(f"c:{x}" for x in lemmas)
    run(["yosys", "-p", f"read_rtlil {out}/proof.il; select -set keep {keep}; select -assert-count {len(lemmas)} @keep; "
         f"select -set rest t:$assert @keep %d; delete @rest; opt_clean; sat {options} -prove-asserts -timeout {quick} "
         f"-dump_cnf {cnf} -show rows,same_write,same_out"], log)
    text = log.read_text()
    if "SUCCESS!" in text:
        result = True
    elif "FAIL!" in text:
        result = chip.failed(text, lemmas)
    elif again:
        result = ["found by CaDiCaL"]
    elif "TIMEOUT" in text or "Interrupted" in text:
        try:
            code = subprocess.run([sys.executable, __file__, "--cnf", cnf], timeout=LIMIT).returncode
        except subprocess.TimeoutExpired:
            code = None
        if code == SAT:                                    # once more, to know which lemmas
            result = solve(chip, out, name, lemmas, options, 30, True)
        else:
            result = {UNSAT: True, None: ["no answer in time"]}.get(code, ["error of CaDiCaL"])
    else:
        result = [f"error of Yosys, {log}"]
    cnf.unlink(missing_ok=True)
    return result


def cadical(path):
    from pysat.formula import CNF
    from pysat.solvers import Solver
    with Solver(name="cadical195", bootstrap_with=CNF(from_file=path)) as solver:
        return SAT if solver.solve() else UNSAT


def possible(out, options):
    """True if some state satisfies all the assumptions: nothing is proved from a contradiction."""
    log = out / "possible.log"
    run(["yosys", "-p", f"read_rtlil {out}/proof.il; delete t:$assert; opt_clean; sat {options} -show step"], log)
    return "model found:" in log.read_text()


def witness(chip):
    """A real run from reset, in Icarus, in which all the assumptions and all the rows hold. See witness.sv."""
    log, program = chip.out / "witness.log", chip.out / "witness" / "run.vvp"
    files = [SRC / f for f in (SRC / "files.f").read_text().split()] + [HERE / f for f in ("cells.sv", "isolation.sv", "witness.sv")]
    latch = ["-DCFG_LATCH"] if chip.latch else []
    code = run(["iverilog", "-g2012", "-DWITNESS", "-DSRAM_MACRO", *latch, "-s", "witness", f"-Pwitness.N={chip.n}",
                f"-I{chip.out}/witness", "-o", program, *files], log)
    if code == 0:
        run(["vvp", "-n", program], log)
    return "WITNESS PASSED" in log.read_text() or [f"see {log}"]


# ---- The proof ----
RESET = "-seq 6 " + " ".join(f"-set-at {n} rst_n {int(n > 3)} -set-at {n} step {int(n == 6)}" for n in range(1, 7))
HOST_FREE = "-seq 2 -set-at 1 step 0 -set-at 2 step 1 -set-at 1 host_rows 1"     # without any of the assumptions
WITHOUT = {0: "g reads no memory, line unit or system register of others", 1: "g reads no line of others with in and waitp",
           2: "g reads no line of others with PSEL", 3: "the mailboxes of g are closed", 4: "the words that g fetches are the same",
           5: "the words of its blocks are the same", 6: "the host leaves the configuration", 7: "the host leaves RUN and the flags of g",
           8: "the host leaves the memory and the line units of g"}


def parts(lemmas):
    """Three groups of about the same work, for three processors."""
    units = [x for x in lemmas if re.match("lu_|err2_", x)]
    pins = [x for x in lemmas if re.match(r"pin_\d|out|write|quiet", x)]
    return {"line units": units, "pins, writes, host": pins, "threads": [x for x in lemmas if x not in units + pins]}


def prove(pool, versions):
    def build(config):
        chip = Chip(SRC, BUILD / f"n{config[0]}_{'latch' if config[1] else 'flipflop'}", *config)
        chip.write()
        chip.prepare()
        return chip

    def job(chip, name, call):
        start = time.time()
        result = call()
        return chip, name, result, time.time() - start
    jobs = []
    for chip in pool.map(build, versions):
        rows = chip.lemmas[:-3]
        tasks = {"a real run in which the assumptions hold": lambda c=chip: witness(c),
                 "the assumptions are possible, host idle": lambda c=chip: possible(c.out, f"{STEP} -set any_idle 1 -set without 15"),
                 "after reset every row holds": lambda c=chip, r=rows: solve(c, c.out, "reset", r, RESET, 30),
                 "rows of the host port, any host": lambda c=chip: solve(c, c.out, "host", ["host"], HOST_FREE)}
        for name, lemmas in parts(chip.lemmas).items():
            tasks[f"one step: {name} ({len(lemmas)} lemmas)"] = lambda c=chip, n=name, x=lemmas: solve(
                c, c.out, re.sub(r"\W+", "_", n), x, f"{STEP} -set without 15")
        jobs += [pool.submit(job, chip, name, call) for name, call in tasks.items()]
    chips = []
    good = True
    for done in jobs:
        chip, name, result, seconds = done.result()
        chips += [] if chip in chips else [chip]
        good &= result is True
        word = "FAILED" if result is not True else "shown " if "assumptions" in name else "proved"
        print(f"{word}  {chip.n} cluster{'s' * (chip.n - 1)}, "
              f"{'latch    ' if chip.latch else 'flip-flop'}  {name}, {seconds:.0f} s", "" if result is True else result, flush=True)
    needed = {n: pool.submit(solve, chips[0], chips[0].out, f"without{n}", [x for x in chips[0].lemmas if x != "quiet_host"],
                             f"{STEP} -set without {n}", 10) for n in WITHOUT}
    for n, text in WITHOUT.items():
        result = needed[n].result()
        good &= failure(result)
        print(f"{'needed' if failure(result) else 'NOT NEEDED'}  {text}:", "" if result is True else ", ".join(result[:4]), flush=True)
    return good


def failure(result):
    """True for a counterexample. No answer, or an error of a tool, is neither a proof nor a failure of the RTL."""
    return result is not True and not re.search("no answer|error of", result[0])


def broken(pool):
    """The same lemmas on copies of src/ with one change each."""
    chips = {}
    for n in (1, 2):
        chips[n] = Chip(SRC, BUILD / f"n{n}_latch", n, True)
        chips[n].write()

    def attempt(number, change):
        name, clusters, file, old, new = change
        out = BUILD / "broken" / str(number)
        shutil.rmtree(out, ignore_errors=True)
        shutil.copytree(SRC, out / "src")
        text = (out / "src" / file).read_text()
        if text.count(old) != 1:
            return [f"error of the list: the text is {text.count(old)} times in {file}"]
        (out / "src" / file).write_text(text.replace(old, new))
        chip = chips[clusters]
        chip.prepare(out, chip.read.replace(str(SRC), str(out / "src")))
        result = solve(chip, out, "all", chip.lemmas, f"{STEP} -set without 15", 6)
        (out / "proof.il").unlink()                        # 40 MB each
        return result
    word = sys.argv[sys.argv.index("--broken") + 1:]
    chosen = [change for change in BROKEN if not word or word[0] in change[0]]
    results = [pool.submit(attempt, BROKEN.index(change), change) for change in chosen]
    good = bool(chosen)
    for change, done in zip(chosen, results):
        result = done.result()
        control = change[3] == change[4]                   # an unchanged copy: this one has to be proved
        good &= result is True if control else failure(result)
        word = "caught" if failure(result) else "proved" if control and result is True else "SURVIVES"
        print(f"{word}  {change[0]}:", "" if result is True else ", ".join(result[:4]), flush=True)
    return good


if __name__ == "__main__":
    if sys.argv[1:2] == ["--cnf"]:
        sys.exit(cadical(sys.argv[2]))
    begin = time.time()
    with ThreadPoolExecutor(3) as workers:
        if "--broken" in sys.argv:
            fine = broken(workers)
            print(f"{'every broken copy is caught' if fine else 'A BROKEN COPY SURVIVES'}, {time.time() - begin:.0f} s")
            sys.exit(not fine)
        versions = [(n, latch) for n in (1, 2) for latch in (True, False)]
        fine = prove(workers, versions[:1] if "--quick" in sys.argv else versions)
    print(f"{'everything is proved' if fine else 'NOT PROVED'}, {time.time() - begin:.0f} s")
    sys.exit(not fine)
