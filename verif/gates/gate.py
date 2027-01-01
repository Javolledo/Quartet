"""The routed netlist with the delays of one corner, in Questa, with the timing checks of the cells.

The layout folder has the netlist and one SDF file for each corner, as the layout run leaves them (final/nl,
final/sdf) or as the branch `layout` publishes them. Give it with --layout or in the variable LAYOUT."""
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import get_runner

from common import BENCH, GATES, OUT, ROOT, wait_memory
from netgraph import Netlist
import sram
import syncs

sys.path.insert(0, str(BENCH))
from hardware import gate_sources                                           # noqa: E402

DEV = ROOT / "verif/devices"
CORNERS = {"slow": ("-sdfmax", "nom_slow_1p08V_125C"), "typ": ("-sdftyp", "nom_typ_1p20V_25C"),
           "fast": ("-sdfmin", "nom_fast_1p32V_m40C")}
# The models say 10 ps. The delays of the layout have three decimals of a nanosecond.
VLOG = ["-override_timescale", "1ns/1ps"]
VIOLATION = re.compile(r"\*\* Error: [^\n]*?\$(setuphold|setup|hold|recrem|recovery|removal|width|period)\b([^\n]*)\n"
                       r"#\s+Time: (\d+) (\w+)\s+(?:Iteration: \d+\s+)?(?:Instance|Process|Protected): (\S+)")
UNIT_PS = {"fs": 0.001, "ps": 1, "ns": 1000, "us": 1000000}


class Layout:
    def __init__(self, folder=None):
        folder = folder or os.environ.get("LAYOUT")
        if not folder:
            raise SystemExit("give the folder of the layout with --layout or LAYOUT")
        self.folder = Path(folder).resolve()
        found = sorted(self.folder.rglob("*.nl.v"))
        if len(found) != 1:
            raise SystemExit(f"{self.folder}: {len(found)} netlists (*.nl.v), one expected")
        self.netlist = found[0]

    def sdf(self, corner):
        found = sorted(self.folder.rglob(f"*{CORNERS[corner][1]}*.sdf"))
        if not found:
            raise SystemExit(f"{self.folder}: no SDF of the {corner} corner")
        return found[0]


def library(netlist, sdf, name="routed", force=False):
    """Compiles the cell models without FUNCTIONAL, the netlist and the bench, once.

    The wrapper of the SRAM macro is not the one of the PDK: sram.py writes it from one SDF of the layout."""
    if "PDK_ROOT" not in os.environ:
        raise SystemExit("set PDK_ROOT to the installed IHP PDK root")
    build = OUT / "gates" / name
    sources = gate_sources(Path(os.environ["PDK_ROOT"]).resolve(), os.getenv("PDK", "ihp-sg13cmos5l"),
                           Path(netlist).resolve())
    sources += [DEV / "wires.v", BENCH / "top.sv"]
    build.mkdir(parents=True, exist_ok=True)
    wrapper, text = build / f"{sram.MODULE}.v", sram.text(Path(sdf))[0]
    if not wrapper.is_file() or wrapper.read_text() != text:
        wrapper.write_text(text)
        force = True
    stamp, now = build / "netlist.txt", f"{Path(netlist).resolve()} {Path(netlist).stat().st_mtime_ns}"
    if not stamp.is_file() or stamp.read_text() != now:         # another netlist: compile everything again
        force = True
    sources = [wrapper if source.stem == sram.MODULE else source for source in sources]
    wait_memory()
    get_runner("questa").build(sources=sources, hdl_toplevel="bench", build_dir=build, always=force,
                               defines={"HARDWARE": 1, "CHECK_X": 1}, build_args=VLOG,
                               log_file=build / "vlog.log")
    stamp.write_text(now)
    return build


def sync_list(netlist):
    """The instances whose checks go off: the 17 that syncs.py finds, or it stops."""
    chains, _ = syncs.find(Netlist(Path(netlist)))
    names = [c[0] for c in chains]
    if len(names) != syncs.EXPECTED:
        raise SystemExit(f"{len(names)} synchroniser flip-flops, {syncs.EXPECTED} expected")
    return names


def prepare(case, build, off, watch=None):
    """The folder of one simulation. off: the cells whose checks stay off, or None for no check at all.
    watch: {label: signal} whose changes go to the log, one line 'EV label time value' each.

    Checks are on only while rst_n is high. With the reset asserted the chip promises no timing: its flip-flops
    clear in the middle of a clock, and at time zero every cell is leaving its unknown start state."""
    case.mkdir(parents=True, exist_ok=True)
    (case / "modelsim.ini").write_text("[Library]\nothers = $MODEL_TECH/../modelsim.ini\n"
                                       f"top = {(build / 'top').as_posix()}\n")
    every = "tcheck_set -quiet /bench/chip -r ALL"
    lines = [f"{every} OFF"]
    if off is not None:
        on = "; ".join([f"{every} ON"] + [f"tcheck_set -quiet /bench/chip/{n} ALL OFF" for n in off])
        lines += [f"proc checks_on {{}} {{ {on} }}", "when {/bench/rst_n == 1'b1} { checks_on }",
                  f"when {{/bench/rst_n == 1'b0}} {{ {every} OFF }}"]
    for label, signal in (watch or {}).items():
        lines.append(f"when -label {label} {{{signal}'event}} {{ echo EV {label} $now [examine {{{signal}}}] }}")
    (case / "checks_off.do").write_text("\n".join(lines) + "\n")


def sim_args(corner, sdf, case, seed=0):
    """seed: of the random words that the memories start with, as the bench does on the model; 0 leaves them unknown."""
    args = ["-voptargs=+acc", "+transport_int_delays", "+ntc_warn"]
    if seed:
        args += ["+sram_random", "-sv_seed", str(seed)]
    if corner:
        args += [CORNERS[corner][0], f"/bench/chip={Path(sdf).as_posix()}"]
    return args + ["-do", "source checks_off.do"]


def violations(text):
    """[(check, time in ps, instance, message)] of every timing check that fired."""
    found = [(m[1], int(m[3]) * UNIT_PS[m[4]], m[5].rstrip("."), m[2].strip()) for m in VIOLATION.finditer(text)]
    printed = len(re.findall(r"\*\* Error: [^\n]*?\$(?:setup|hold|rec|removal|width|period)", text))
    if printed != len(found):
        raise SystemExit(f"{printed} violations in the log and {len(found)} understood")
    return found


class Result:
    def __init__(self, case, passed, total, text):
        self.case, self.passed, self.total, self.text = case, passed, total, text
        self.violations = violations(text)

    @property
    def functional(self):
        return bool(self.total) and self.passed == self.total

    def by_instance(self):
        return Counter((check, inst.split("/")[-1]) for check, _, inst, _ in self.violations)


def run(build, case, folder, corner, layout, off, env=None, sdf=None, watch=None):
    """One test folder of the bench in one simulation. Returns a Result."""
    prepare(case, build, off if corner else None, watch)
    log = case / "sim.log"
    extra = {"PYTHONDONTWRITEBYTECODE": "1", "BAD": "0", "CHIP": "gates",
             "QUARTET_PATH": os.pathsep.join(map(str, (folder, BENCH, DEV, DEV.parent, ROOT / "sw"))), **(env or {})}
    xml = case / "results.xml"
    xml.unlink(missing_ok=True)
    runner = get_runner("questa")
    wait_memory()
    try:
        runner.test(hdl_toplevel="bench", hdl_toplevel_lang="verilog", test_module="discover", build_dir=build,
                    test_dir=case, extra_env=extra, results_xml=str(xml), log_file=log,
                    test_args=sim_args(corner, sdf or (layout.sdf(corner) if corner else None), case,
                                       int(extra.get("QUARTET_SEED", 1))))
        total, failed = get_results(xml)
    except (RuntimeError, OSError, SystemExit, ValueError, subprocess.CalledProcessError) as error:
        total, failed = 1, 1                      # $fatal, or the simulator did not start
        with open(log, "a") as out:
            out.write(f"\nrunner: {error}\n")
    text = log.read_text(errors="replace")
    if "Error loading design" in text:
        raise SystemExit(f"the simulator did not load the design, see {log.relative_to(GATES)}")
    return Result(case, total - failed, total, text)
