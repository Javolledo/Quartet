"""Proves that no state of the chip is a trap: see README.md.

    python verif/recovery/recovery.py             # every block, 10 seconds
    python verif/recovery/recovery.py --broken    # the same on broken copies of src/: each one has to fail
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
LIMIT = 100                                        # seconds for one proof

# Name: module, its parameters, clocks. With "always", also by induction: for any number of clocks.
# Then a start of BASE clocks is enough, and the clocks are those that the faults of a broken copy need to show.
BASE = 40
PROOFS = {
    "host, reads ID": ("recover_host", "-set HOST_READ 1'b1", 99, ""),
    "host, stops the threads": ("recover_host", "-set HOST_READ 1'b0", 68, ""),
    "sequencer": ("recover_seq", "", 14, ""),
    "receiver": ("recover_rx", "", 24, ""),
    "transmitter": ("recover_tx", "", 8, "always"),
    "eFPGA": ("recover_fabric", "", 5, "always"),
    "latches, data of the host": ("still_req", "", 20, "always"),
    "events of the SPI": ("spi_events", "", 36, "always"),
    "latches, line unit": ("still_regs", "", 6, "always"),
}
# Registers that the statements look at and that are not ports: recovery.sv connects them as if they were.
INSIDE = {"lu_tx": "tbuf_q tctl_q tsh_q tpos_q tflip_q cnt_tx_bit_q tmore_q cnt_tx_clk_q", "lu_fabric": "elem_q cnt_q pin_q",
          "host_spi": "cnt_bit_q sck_q", "host_req": "state_q cluster_q",
          "lu_regs": "we_div_q we_mid_q we_sync_q we_psel_q we_polyl_q we_polyh_q we_seedl_q we_seedh_q cfg_busy_q"}

# Proof that has to fail, file, text, what replaces it
BROKEN = [
    ("host, reads ID", "host_spi.sv", "         state_next   = COMMAND;\n      end\n   end", "      end\n   end"),
    ("host, reads ID", "host_spi.sv", "         cnt_bit_next = '0;\n", ""),
    ("host, stops the threads", "host_req.sv", "end else if (cmd_i) begin\n               state_next = IDLE;", "end else if (cmd_i) begin\n               state_next = WAIT;"),
    ("host, stops the threads", "host_req.sv", "         default: begin\n            state_next = IDLE;", "         default: begin\n            state_next = state_q;"),
    ("sequencer", "seq_timed.sv", "assign waiting[t]    = valid_q[t] && run_i[t] && !due[t];", "assign waiting[t]    = valid_q[t] && !due[t];"),
    ("sequencer", "seq.sv", "assign exec         = x_run_q && run_i[thread];", "assign exec         = x_run_q;"),
    ("sequencer", "seq.sv", "assign pc[t] = run_i[t] ? pc_q[t] : PC_START;", "assign pc[t] = pc_q[t];"),
    ("receiver", "lu_rx.sv", "         hunt_next       = hunt_cfg_i;\n         cnt_rx_bit_next = '0;", "         hunt_next       = hunt_cfg_i;"),
    ("receiver", "lu_rx.sv", "         hunt_next       = hunt_cfg_i;\n", "         hunt_next       = hunt_cfg_i || hunt_q;\n"),
    ("transmitter", "lu_tx.sv", "         tact_next  = 1'b0;\n         tfull_next = 1'b0;", "         tact_next  = 1'b0;"),
    ("transmitter", "lu_tx.sv", "(tx_step && !tx_end && !div_we_i) ? cnt_tx_clk_inc : '0;",
     "(tx_step && !tx_end && !div_we_i) ? cnt_tx_clk_inc : cnt_tx_clk_q;"),
    ("eFPGA", "lu_fabric.sv", ": '0;\n\n   // ---- outputs", ": elem_q;\n\n   // ---- outputs"),
    ("eFPGA", "lu_fabric.sv", "if (!en_i || (clear", "if ((clear"),
    ("latches, data of the host", "host_req.sv", "            if (ask) begin\n               state_next = NEXT;", "            if (ask) begin\n               load = 1'b1;"),
    ("latches, data of the host", "host_req.sv", "         HOLD_NEXT: begin\n            state_next = NEXT;", "         HOLD_NEXT: begin\n            load = 1'b1;"),
    ("events of the SPI", "host_spi.sv", "assign rise      = !cs_n_i && sck_i && !sck_q;", "assign rise      = !cs_n_i && sck_i;"),
    ("latches, line unit", "lu_regs.sv", "we_i && is_cfg_addr && !cfg_busy_q;", "we_i && is_cfg_addr;"),
]


def prove(name, src=SRC, cover=True):
    """'' if it is proved and its good end can be reached, or what happened."""
    top, parameters, clocks, always = PROOFS[name]
    files = " ".join(str(src / f) for f in (src / "files.f").read_text().split())
    with tempfile.TemporaryDirectory() as work:
        smt2 = Path(work) / "block.smt2"
        change = f"chparam {parameters} {top}; " if parameters else ""
        # No other optimisation: Yosys would give a value to a register without an initial one.
        out = "; ".join(f"expose {module}/{wire}" for module, wires in INSIDE.items() for wire in wires.split())
        script = (f"read_verilog -sv {files}; chparam -set N_CLUSTER 2 host host_req; proc; {out}; "
                  f"read_verilog -sv -formal {HERE}/recovery.sv; {change}hierarchy -check -top {top}; proc; flatten; "
                  f"async2sync; dffunmap; opt_clean; write_smt2 -wires {smt2}")
        made = subprocess.run(["yosys", "-q", "-p", script], capture_output=True, text=True)
        if made.returncode:
            return "Yosys: " + made.stderr.strip()[-400:]
        start = min(clocks, BASE) if always and cover else clocks
        for what, options in [("proof", ["-t", str(start)])] + [("induction", ["-i", "-t", str(start)])] * bool(always) \
                + [("cover", ["-c", "-t", str(start)])] * cover:
            try:
                run = subprocess.run(["yosys-smtbmc", "-s", "z3", "--presat", *options, str(smt2)],
                                     capture_output=True, text=True, timeout=LIMIT)
            except subprocess.TimeoutExpired:
                return f"{what}: no answer in {LIMIT} s"
            if run.returncode:
                lines = [line for line in run.stdout.splitlines() if "ssert failed" in line or "nreached" in line or "Status" in line]
                return f"{what}: " + "; ".join(line.split("  ", 1)[-1].strip() for line in lines[:3])
    return ""


def broken(case):
    name, file, old, new = case
    with tempfile.TemporaryDirectory() as work:
        src = Path(shutil.copytree(SRC, Path(work) / "src"))
        text = (src / file).read_text()
        assert text.count(old) == 1, (file, old)
        (src / file).write_text(text.replace(old, new))
        return prove(name, src, cover=False)


def timed(function, argument):
    start = time.time()
    return function(argument), time.time() - start


def main():
    with ThreadPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as pool:
        if "--broken" in sys.argv:
            good = True
            for case, (answer, seconds) in zip(BROKEN, pool.map(lambda c: timed(broken, c), BROKEN)):
                seen = "ssert failed" in answer
                good &= seen
                print(f"{'noticed' if seen else 'NOT NOTICED'} {case[0]:26} {case[1]:14} {seconds:4.0f} s  {answer[:110]}", flush=True)
            return not good
        good = True
        for name, (answer, seconds) in zip(PROOFS, pool.map(lambda n: timed(prove, n), PROOFS)):
            good &= not answer
            print(f"{'proved' if not answer else 'FAILED'} {name:26} {PROOFS[name][3] or f'{PROOFS[name][2]} clocks':10} {seconds:4.0f} s  {answer[:300]}", flush=True)
        return not good


if __name__ == "__main__":
    sys.exit(main())
