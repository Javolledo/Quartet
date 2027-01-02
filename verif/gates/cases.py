"""Steps 3 and 5 to 7: programs against their device models on the netlist with the delays of a corner.

The tests run at 60 MHz, as written. Another period is made by scaling every number of the SDF by 16.667 / period:
the chip at that period, with every time of the test (devices, host, serial rates) scaled the same way.

  python verif/gates/cases.py --layout DIR                        every case, the three corners
  python verif/gates/cases.py --layout DIR --full -j 8            spi, spi_target, jtag and swd also at their fastest and slowest rates
  python verif/gates/cases.py --layout DIR --case stress --corner slow --period 18
"""
import hashlib
import json
import os
import re
import sys
import time
from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from common import OUT, ROOT, bench, need, table
import gate
import measure
from netgraph import Netlist

HZ = 60e6
PERIOD = 1e9 / HZ


def only(*filters, **env):
    """One simulation for each filter of test names."""
    return [{"COCOTB_TEST_FILTER": f, **env} for f in filters]


# The first four examples, with --full, also at their fastest and slowest rates and with a wrong constant: their other
# tests exercise the handling of a bad neighbour, the same logic at the same rates. The other examples run one test of
# normal use each.
FOUR = ("spi", "spi_target", "jtag", "swd")
EXAMPLE, MORE = r"\.test_complete_use$", (r"\.test_limits$", r"\.test_negative_control$")
CASES = {name: (f"examples/{name}", only(EXAMPLE)) for name in (*FOUR, "spi_flash", "spi_tap")}
CASES.update({name: (f"examples/{name}", only(test)) for name, test in [
    ("uart", r"\.use/"), ("can", r"\.both_directions$"), ("eth10", r"\.both_directions$"),
    ("lin", r"\.both_on_one_chip$"), ("onewire", r"\.read_rom$"), ("ps2", r"\.both_on_one_chip$"),
    ("usb", r"\.complete$"), ("usb_full", r"\.complete$"), ("board", r"\.short$")]})
CASES["i2c"] = ("examples/i2c", only(r"\.use/speed=400000$", r"\.use/speed=1000000$"))
CASES["uart_messages"] = ("examples/uart_messages", only(r"\.use/"))
# A clock from outside at its limit: 0.3 ns are for the flip-flop and for what the tile delays one pin more than another
CASES["external_clock"] = ("examples/external_clock", only(
    r"\.test_i2s_receive/", r"\.test_spi_listen/", r"\.test_gaps$", r"\.test_data_window$",
    *(rf"\.test_{bus}_clock/duty={duty}/jitter={jitter}$" for bus in ("i2s", "spi") for duty in (0.45, 0.35) for jitter in (0, 1))))
CASES.update({name: (f"examples/{name}", only(*[rf"\.{test}" for test in tests])) for name, tests in [
    ("mdio", ("test_station$", "test_phy$", "test_both$")),
    ("xy2_100", ("controller_sends_and_reads$", "head_receives_and_answers$", "both_ends$")),
    ("cjtag", ("test_controller$", "test_device$")),
    ("ir_rc5", ("send$", "receive/", "both_ways$")),
    ("dcf77", ("sends$", "receives$")),
    ("em4305", ("reader_reads$", "tag_answers$")),
    ("sdcard_sd", ("test_host_commands$", "test_host_whole_4$", "test_card_identify$", "test_card_blocks$")),
    ("uart_family", ("dmx_controller$", "sbus_in$", "slow_fabric$"))]})
# Outside the model, ir_rc5 runs with a chip clock of 3.6 MHz, which asks nothing of the setup: one frame at 60 MHz too.
CASES["ir_rc5"][1].append({"COCOTB_TEST_FILTER": r"\.send$", "HZ": "60000000"})
# The self-test of the demo board, in groups of its stages so that they can run at the same time. Each group starts
# with the stage that the others need.
CASES["selftest"] = ("sw/demo_board/tests", [{"STAGES": "host," + more} for more in (
    "registers,memory,sum,groups", "threads", "paths,deadline,pins", "mail,lines", "efpga")])
CASES.update({"reload0": ("test/reload", [{"UNIT": "0"}]), "reload1": ("test/reload", [{"UNIT": "1"}]),
              "powerup": ("test/powerup", [{"QUARTET_SEED": "0"}]),     # memories unknown, not random
              "stress": ("test/stress", [{}]), "longpath": ("test/longpath", [{}])})
# Simulated ms of the longest ones, to start them first.
LONG = {"selftest": 60, "usb": 69, "usb_full": 67, "spi_target": 28, "lin": 18, "i2c": 18}
# Millions of clocks / 60,000 of each simulation of the added examples, for --short-first.
SHORT = {"mdio": (3, 5, 10), "xy2_100": (4, 2, 3), "cjtag": (1, 2), "ir_rc5": (2, 6, 8, 27), "dcf77": (8, 8),
         "em4305": (12, 14), "sdcard_sd": (2, 10, 5, 18), "uart_family": (7, 22, 33), "usb": (11,), "usb_full": (3,)}


def scaled(sdf, factor):
    """A copy of the SDF with every delay and limit multiplied by factor."""
    if abs(factor - 1) < 1e-9:
        return sdf
    source = hashlib.sha1(f"{sdf.resolve()} {sdf.stat().st_mtime_ns}".encode()).hexdigest()[:8]
    out = OUT / "gates/sdf" / f"{sdf.stem}-{source}-x{factor:.5f}.sdf"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        text = re.sub(r"\((-?[\d.]+):(-?[\d.]+):(-?[\d.]+)\)",
                      lambda m: "(" + ":".join(f"{float(v) * factor:.3f}" for v in m.groups()) + ")", sdf.read_text())
        part = out.with_suffix(f".{os.getpid()}")
        part.write_text(text)
        part.replace(out)
    return out


def signature(text, log):
    found = re.search(r"SIGNATURE (\w+)", text)
    if not found:
        raise SystemExit(f"test/stress gives no signature, see {log}")
    return found[1]


def reference(build, layout, off):
    """(the signature of test/stress that every corner has to give, does the RTL give the same one). It is the one of
    the netlist without delays, so that a netlist that is not of this RTL does not hide what the delays do."""
    log = OUT / "gates/reference.log"
    code, _, text = bench(log, [ROOT / "test/stress"], env={"CHIP": "rtl", "SIM": "questa", "CHIP_HZ": str(HZ)})
    if code:
        raise SystemExit(f"test/stress does not pass on the RTL, see {log}")
    rtl = signature(text, log)
    case = OUT / "gates/cases/stress-no-delays"
    result = gate.run(build, case, ROOT / "test/stress", None, layout, off, env={"CHIP_HZ": str(HZ)})
    netlist = signature(result.text, case / "sim.log")
    if netlist != rtl:
        print(f"DIFFERENCE: test/stress gives {rtl} on the RTL and {netlist} on the netlist without delays. The netlist "
              f"does not do what this RTL does (other sources, or synthesis). Corners are compared with {netlist}.")
    return netlist, netlist == rtl


def run_case(job):
    """One simulation: (case, corner, period, result, seconds, folder). job: name, number of the simulation, corner,
    period, library, layout, cells without checks, file with the state, signature of test/stress, resume."""
    name, part, corner, period, build, layout, off, state, expect, resume = job
    folder, parts = CASES[name]
    env = {"CHIP_HZ": str(HZ), "STATE": str(state), "EXPECT": expect, "CLUSTERS": str(clusters(layout)), **parts[part]}
    tag = corner if abs(period - PERIOD) < 0.001 else f"{corner}-{period:g}ns"
    case = OUT / "gates/cases" / (f"{name}-{tag}" + (f"-{part}" if len(parts) > 1 else ""))
    what = {"netlist": f"{layout.netlist} {layout.netlist.stat().st_mtime_ns}", "env": parts[part], "period": period}
    saved = case / "result.json"
    if resume and saved.is_file() and json.loads(saved.read_text())["what"] == what:
        old = json.loads(saved.read_text())
        result = gate.Result(case, old["passed"], old["total"], (case / "sim.log").read_text(errors="replace"))
        return name, corner, period, result, old["seconds"], case
    saved.unlink(missing_ok=True)
    start = time.time()
    result = gate.run(build, case, ROOT / folder, corner, layout, off, env=env,
                      sdf=scaled(layout.sdf(corner), PERIOD / period), watch=measure.probes(name))
    seconds = time.time() - start
    saved.write_text(json.dumps({"what": what, "passed": result.passed, "total": result.total, "seconds": seconds}))
    print(f"{name} {tag} {case.name}: {result.passed}/{result.total}, {len(result.violations)} violations, "
          f"{seconds:.0f} s", flush=True)
    return name, corner, period, result, seconds, case


def clusters(layout):
    """Each cluster has two memory macros."""
    return layout.netlist.read_text().count("RM_IHPSG13_1P_1024x16_c2_bm_bist ") // 2


def report(done):
    """The tables: tests and timing violations of each case, and what measure.py finds in the logs."""
    rows = {}
    for name, corner, period, result, seconds, case in done:
        row = rows.setdefault((name, corner, period), Counter())
        row.update(passed=result.passed, total=result.total, seconds=int(seconds))
        row.update("recovery" if check == "removal" else check for check, *_ in result.violations)
    print()
    table(("case", "corner", "period ns", "tests", "setup", "hold", "recovery", "width", "other", "s"),
          [(n, c, f"{p:.3f}", f"{r['passed']}/{r['total']}", r["setup"], r["hold"], r["recovery"], r["width"],
            r["period"] + r["setuphold"] + r["recrem"], r["seconds"]) for (n, c, p), r in rows.items()])
    level, spi, clocked = {}, {}, {}
    for name, corner, _, result, _, case in done:
        if name in measure.OPEN_DRAIN:
            level[name, corner] = [a + b for a, b in
                                   zip(level.get((name, corner), (0, 0)), measure.open_drain(result.text, name))]
        if name in measure.SPI and "running protocol.test_negative_control" not in result.text:   # a wrong program
            count, longest, shortest, high = measure.sck_to_miso(result.text)
            old = spi.get((name, corner), (0, 0.0, 1e12, 0))
            spi[name, corner] = (old[0] + count, max(old[1], longest), min(old[2], shortest), old[3] + high)
    for name, corner, _, result, _, _ in done:
        if name in measure.CLOCKED and any(f"running protocol.{t} " in result.text for t in measure.CLOCKED[name][2]):
            for key, (count, longest, shortest) in measure.clock_to_data(result.text).items():
                old = clocked.get((name, corner, *key), (0, 0.0, 1e12))
                clocked[name, corner, *key] = (old[0] + count, max(old[1], longest), min(old[2], shortest))
    if clocked:
        print("\nOutside clock to the pins at the ports, ns")
        table(("case", "corner", "what", "after the edge", "changes", "longest", "shortest"),
              [(*k, v[0], f"{v[1]:.2f}", f"{v[2]:.2f}") for k, v in clocked.items()])
    if level:
        print("\nOpen-drain pins")
        table(("case", "corner", "drove a 1", "enable moved"), [(*k, *v) for k, v in level.items()])
    if spi:
        print("\nSCK to MISO at the ports, ns")
        table(("case", "corner", "bits", "longest after the falling edge", "shortest before the rising edge",
               "changes while SCK high"),
              [(*k, v[0], f"{v[1]:.2f}", f"{v[2]:.2f}", v[3]) for k, v in spi.items()])
    for name, corner, _, result, _, case in done:
        if result.violations or not result.functional:
            print(f"\n{name} {corner}: {case / 'sim.log'}")
            for why in sorted(set(re.findall(r"AssertionError: ([^\n]{0,150})", result.text)))[:3]:
                print(f"  {why}")
            for (check, instance), count in result.by_instance().most_common(8):
                print(f"  {count:6d} {check:10s} {instance}")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--layout", help="folder with the netlist and the SDF files (or LAYOUT)")
    parser.add_argument("--case", action="append", choices=list(CASES))
    parser.add_argument("--skip", action="append", default=[], choices=list(CASES))
    parser.add_argument("--corner", action="append", choices=list(gate.CORNERS))
    parser.add_argument("--period", type=float, default=PERIOD, help="ns, default 16.667 (60 MHz)")
    parser.add_argument("--full", action="store_true", help=f"{', '.join(FOUR)} with their limits and negative control")
    parser.add_argument("--resume", action="store_true", help="keep the results that this netlist already has")
    parser.add_argument("--short-first", action="store_true", help="the added examples, the shortest simulation first")
    parser.add_argument("-j", type=int, default=3, help="simulations at the same time, about 1 GB of memory each")
    args = parser.parse_args()
    need("vsim")
    if args.full:
        for name in FOUR:
            CASES[name] = (CASES[name][0], only(EXAMPLE, *MORE))
    layout = gate.Layout(args.layout)
    off = gate.sync_list(layout.netlist)
    build = gate.library(layout.netlist, layout.sdf("slow"))
    netlist = Netlist(layout.netlist)
    state = OUT / "gates/state.txt"
    state.write_text("\n".join(netlist.of_kind(r"_df|_dl[hl]")) + "\n")
    names = [n for n in args.case or CASES if n not in args.skip]
    expect, same = reference(build, layout, off) if "stress" in names else ("", True)
    jobs = [(n, part, c, args.period, build, layout, off, state, expect, args.resume)
            for c in args.corner or list(gate.CORNERS) for n in names for part in range(len(CASES[n][1]))]
    # The longest first, so that they do not end up alone; then the others in the order given.
    jobs.sort(key=lambda j: -LONG.get(j[0], 0))
    if args.short_first:
        jobs.sort(key=lambda j: SHORT[j[0]][j[1]] if j[0] in SHORT else LONG.get(j[0], 100))
    with ThreadPoolExecutor(max(1, args.j)) as pool:
        done = list(pool.map(run_case, jobs))
    done.sort(key=lambda d: (list(CASES).index(d[0]), list(gate.CORNERS).index(d[1])))
    report(done)
    return int(not same or any(r.violations or not r.functional for _, _, _, r, _, _ in done))


if __name__ == "__main__":
    sys.exit(main())
