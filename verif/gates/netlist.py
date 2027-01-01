"""Step 2: a netlist without delays, made with Yosys from src/ as VERIFY.md says, in both simulators.

With --netlist it runs that file instead (the routed one), still without delays."""
import os
import re
import subprocess
import sys
from argparse import ArgumentParser
from pathlib import Path

from common import OUT, ROOT, bench, need, table


def synthesise(out):
    pdk = Path(os.environ["PDK_ROOT"]).resolve() / os.getenv("PDK", "ihp-sg13cmos5l")
    lib = next((pdk / "libs.ref").glob("*_stdcell/lib/*typ_1p20V_25C.lib")).as_posix()
    src = ROOT / "src"
    files = [(src / f).as_posix() for f in (src / "files.f").read_text().split()]
    out.parent.mkdir(parents=True, exist_ok=True)
    script = out.parent / "synth.ys"
    script.write_text("\n".join([
        f"read_liberty -lib {lib}",
        f"read_verilog -sv -DSRAM_MACRO -DCFG_LATCH {' '.join(files)} {(src / 'sram_bb.v').as_posix()}",
        "synth -flatten -top tt_um_javolledo_quartet",
        f"dfflibmap -liberty {lib}",
        f"abc -liberty {lib}",
        "hilomap -hicell sg13cmos5l_tiehi L_HI -locell sg13cmos5l_tielo L_LO",
        "opt_clean -purge",
        "check -assert",
        f"write_verilog -noattr {out.as_posix()}",
        "stat"]) + "\n")
    subprocess.run(["yosys", "-q", "-l", str(out.parent / "synth.log"), "-s", str(script)], check=True)


def census(netlist):
    text = netlist.read_text()
    count = lambda cell: len(re.findall(rf"^\s*{cell}\w*\s+\S", text, re.M))
    return count("sg13cmos5l_df"), count("sg13cmos5l_dl[hl]"), count("RM_IHPSG13")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--netlist", type=Path)
    args = parser.parse_args()
    need("vsim", "iverilog", "yosys")
    netlist = args.netlist.resolve() if args.netlist else OUT / "netlist/tt_um_javolledo_quartet.v"
    if not args.netlist:
        synthesise(netlist)
    print("flip-flops %d, latches %d, SRAM macros %d" % census(netlist), flush=True)
    rows, good = [], True
    for flags, label in (([], "examples"), (["--bad"], "negative controls")):
        for sim in ("icarus", "questa"):
            log = OUT / "netlist" / f"{'routed' if args.netlist else 'yosys'}-{label.replace(' ', '_')}-{sim}.log"
            code, cases, _ = bench(log, flags=["--netlist", str(netlist), *flags], env={"CHIP": "gates", "SIM": sim})
            passed, total = (sum(c[i] for c in cases.values()) for i in (0, 1))
            ok = bool(total) and (passed == 0 and code != 0 if flags else passed == total and code == 0)
            good &= ok
            rows.append((label, sim, "ok" if ok else "FAIL", f"{passed}/{total}"))
    table(("case", "simulator", "result", "passed"), rows)
    return int(not good)


if __name__ == "__main__":
    sys.exit(main())
