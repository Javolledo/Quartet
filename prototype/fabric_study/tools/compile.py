#!/usr/bin/env python3
"""Compiles functions for one structure and proves that each configuration does what its Verilog says.

Usage: compile.py [-s n=20,first=12,...] [-o folder] [--prove] [--spoil] [function ...]
-o       writes structure.vh and, for each function, NAME.bit (words of 16 bits) and NAME.w.v (the Verilog in the place of the block)
--prove  proof with Yosys, for every input and every state after reset
--spoil  negative control: flips one bit of the truth table that drives the first output, and the proof must fail
"""
import argparse
import concurrent.futures
import functools
import itertools
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mapper
import placer
import structure
from pins import core, wrapper

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRIES = 8                                           # different mappings to try before giving up


# protocols written after the structure was chosen, to see how it does with something that did not influence the choice
HELD_OUT = ("enc4b5b_tx", "iso14443_tx", "onewire_target", "quad_filter", "sent_rx", "spdif_tx", "tdm_slot", "uart_parity")

# protocols written after the block was final, once HELD_OUT had also had a say in it (out2 comes from tdm_slot)
BLIND = ("rz2_rx", "rz2_tx", "i3c_ctrl", "lin", "mlong_rx", "mlong_tx", "nec_rx")


def functions():
    return sorted(f[:-2] for f in os.listdir(f"{HERE}/functions") if f.endswith(".v") and f != "lib.v")


def _later(net, st, limit, options):
    """The same as Mapper.solutions, but the work starts only if somebody asks for the first one."""
    yield from mapper.Mapper(net, st, **options).solutions(limit)


@functools.lru_cache(maxsize=None)
def _mapped(name, key):
    """Returns (reason if it is impossible, list of the mappings found so far, generator of more)."""
    st = _mapped.structure
    path = f"{HERE}/functions/{name}.v"
    net = mapper.netlist(path, st.cnt > 0, st.pinq)
    nets = [net]
    if len(net["counters"]) > st.cnt > 0:           # too many counters: try each way to turn the others into LUTs
        extra = len(net["counters"]) - st.cnt
        nets = [mapper.netlist(path, True, st.pinq, soft) for soft in itertools.combinations(net["counter_names"], extra)]
    found, why = [], ""
    for net in nets:
        try:
            first = mapper.Mapper(net, st)
            others = [{"copies": True}] if first.shared_outputs else []
            others += [{"buffers": True}, {"buffers": True, "copies": bool(others)}] if net["counters"] or any(e != mapper.ONE for *_, e in net["flops"]) and st.ce else []
            each = max(2, TRIES // (1 + len(others)))
            more = itertools.chain(first.solutions(each), *(_later(net, st, each, o) for o in others))
            smallest = next(more)
            found.append((len(smallest["elements"]), len(found), itertools.chain([smallest], more)))
        except mapper.NoFit as e:
            why = str(e)
    return ("", [], itertools.chain(*(f[2] for f in sorted(found)))) if found else (why, None, None)


def mappings(name, st):
    """Mappings from the smallest one. They only depend on part of the structure, so they are kept for the next one."""
    _mapped.structure = st
    why, done, more = _mapped(name, st.mapping_key)
    if why:
        raise mapper.NoFit(why)
    for i in itertools.count():
        if i == len(done):
            m = next(more, None)
            if m is None:
                return
            done.append(m)
        yield done[i]


def compile_function(name, st, seconds=10):
    """Returns (mapping, placement). Raises NoFit, Unplaceable or TimedOut."""
    last = None
    for m in mappings(name, st):
        if any(j not in st.outputs for j in m["outputs"]):
            raise mapper.NoFit("more lines than the block has")
        if len(m["elements"]) > st.n:
            last = last or mapper.NoFit(f"{len(m['elements'])} LUTs")
            continue
        try:
            return m, placer.place(m, st, seconds)
        except (placer.Unplaceable, placer.TimedOut) as e:
            last = last if isinstance(last, placer.TimedOut) else e
    raise last or mapper.NoFit("no mapping")


def prove(name, st, mapping, where, config, folder):
    """Induction. What is proved includes the map between the flip-flops of both sides, so a wrong map can only make it fail.
    Base case: everything holds in the clock after a reset. Step: if it holds in
    one clock (or up to three, for registers that synthesis merged because they are always equal) it holds in the next, for any input."""
    with open(f"{folder}/{name}.miter.v", "w") as out:
        out.write(core(mapping["ports"]))
        out.write(f"module miter (input clk, rst_n, input [18:0] x, output [13:0] sf, sb);\n"
                  f"source_block u_f (.clk(clk), .rst_n(rst_n), .x(x), .s(sf));\n"
                  f"lu_core u_b (.clk(clk), .rst_n(rst_n), .en(1'b1), .x(x[{st.nx - 1}:0]), .s(sb), .c({16 * st.words}'h{config:x}));\nendmodule\n")
    slot = {e["ff"]: s for e, s in zip(mapping["elements"], where["slot"]) if e["reg"]}
    goals = ["-prove sf sb", f"-prove u_b.in_range {max(st.cnt, 1)}'b{'1' * max(st.cnt, 1)}"]
    for i, (reg, bit, inverted) in enumerate(mapping["states"]):
        goals.append(f"-prove u_f.u.{reg}[{bit}] u_b.{'r_n' if inverted else 'r'}[{slot[i]}]")
    for c, inst in enumerate(mapping["counter_names"]):
        p = 5 * where["counter"][c]
        goals += [f"-prove u_f.u.{inst}.q u_b.cq[{p + 3}:{p}]", f"-prove u_f.u.{inst}.tc u_b.cq[{p + 4}]"]
    goals = " ".join(goals)
    script = (f"read_verilog -sv {'' if st.pinq else '-DNO_PIN_Q '}{HERE}/functions/lib.v {HERE}/functions/{name}.v {folder}/{name}.miter.v; read_rtlil {folder}/core.il; "
              f"hierarchy -top miter; proc -norom; flatten; opt_expr; opt_expr -mux_undef; async2sync; opt_expr; "
              f"sat -tempinduct -tempinduct-baseonly -seq 1 -maxsteps 4 -set-at 1 rst_n 0 {goals} miter; "
              f"sat -tempinduct -tempinduct-inductonly -maxsteps 3 {goals} miter")
    log = subprocess.run(["yosys", "-p", script], capture_output=True, text=True)
    text = log.stdout + log.stderr
    if log.returncode or "ERROR" in text:
        raise RuntimeError(f"{name}: yosys failed\n" + "\n".join(text.splitlines()[-4:]))
    return "proved base case" in text and "Induction step proven: SUCCESS!" in text


def elaborate(st, folder):
    """structure.vh and the block for the proofs, read once per structure because its tables are large."""
    with open(f"{folder}/structure.vh", "w") as out:
        out.write(st.header())
    subprocess.run(["yosys", "-q", "-p", f"read_verilog -sv -DPROVE -I{folder} {HERE}/rtl/block.v; hierarchy -top lu_core; proc; "
                    f"write_rtlil {folder}/core.il"], check=True, capture_output=True)


def spoil(st, mapping, where, config):
    """Inverts the truth table of the element that drives the first output."""
    e = mapping["outputs"][min(j for j, o in mapping["outputs"].items() if o[1] != "x")][0]
    return config ^ ((1 << (1 << st.k)) - 1) << st.layout["element"][where["slot"][e]]


def job(name, st, folder, want_proof, want_spoil):
    try:
        m, where = compile_function(name, st)
    except (mapper.NoFit, placer.Unplaceable, placer.TimedOut) as e:
        return name, None, str(e)
    config = placer.configuration(m, where, st)
    size = len(m["elements"])
    second = sum(any(s[0] == "l" for s in e["leaves"]) for e in m["elements"])
    text = f"{size:2d} of {st.n} LUTs, {second} of the second level" + (f", {len(m['counters'])} counters" if st.cnt else "")
    if folder:
        with open(f"{folder}/{name}.bit", "w") as out:
            out.writelines(f"{config >> 16 * i & 0xFFFF:04x}\n" for i in range(st.words))
        bad = spoil(st, m, where, config)
        with open(f"{folder}/{name}.bad.bit", "w") as out:
            out.writelines(f"{bad >> 16 * i & 0xFFFF:04x}\n" for i in range(st.words))
        with open(f"{folder}/{name}.w.v", "w") as out:
            out.write(wrapper(m["ports"]))
    ok = True
    if want_proof:
        ok = prove(name, st, m, where, config, folder)
        text += ", proved equal to its Verilog" if ok else ", PROOF FAILED"
    if want_spoil and prove(name, st, m, where, spoil(st, m, where, config), folder):
        ok, text = False, text + ", NEGATIVE CONTROL FAILED: a wrong configuration was accepted"
    elif want_spoil:
        text += ", a spoiled one is rejected"
    return name, ok, text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-s", "--structure", default="")
    ap.add_argument("-o", "--out")
    ap.add_argument("--prove", action="store_true")
    ap.add_argument("--spoil", action="store_true")
    ap.add_argument("--expect", default="", help="functions that do not fit, separated by commas: any other result is an error")
    ap.add_argument("function", nargs="*")
    a = ap.parse_args()
    st = structure.parse(a.structure)
    names = a.function or functions()
    with tempfile.TemporaryDirectory() as tmp:
        folder = a.out or tmp
        elaborate(st, folder)
        with concurrent.futures.ProcessPoolExecutor(5) as pool:
            results = list(pool.map(job, names, *([v] * len(names) for v in (st, folder, a.prove, a.spoil))))
    print(f"{st.n} LUT{st.k}, {st.first} of the first level, {st.bits} configuration bits in {st.words} words")
    for name, ok, text in results:
        print(f"  {name:12s} {'' if ok else 'DOES NOT FIT: ' if ok is None else 'ERROR: '}{text}")
    out = {name for name, ok, _ in results if ok is None}
    if any(ok is False for _, ok, _ in results) or (a.expect and out != set(a.expect.split(",")) - {"none"}):
        raise SystemExit("compile: not the expected result")


if __name__ == "__main__":
    main()
