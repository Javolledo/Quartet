"""Compile once, then one isolated simulator process per case. SIM=icarus (default) or questa."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
from pathlib import Path
from hardware import gate_sources, rtl_sources, slots
import shutil
import tempfile
from xml.etree import ElementTree
from cocotb_tools.runner import get_runner
from cocotb_tools.check_results import get_results
from build import HERE, BUILD, native, fabric, logic

ROOT = HERE.parents[1]
DEV = HERE.parent / "devices"
TOP = ROOT / "src/tt_um_javolledo_quartet.sv"
SIM = os.environ.get("SIM", "icarus")


def main():
    parser = ArgumentParser()
    parser.add_argument("folders", nargs="*", type=Path)
    parser.add_argument("-j", type=int, default=1)
    parser.add_argument("--waves", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--bad", action="store_true", help="run the broken examples as ordinary tests")
    parser.add_argument("--results", type=Path)
    parser.add_argument("--netlist", type=Path, default=ROOT / "test/gate_level_netlist.v")
    args = parser.parse_args()
    if args.results:
        args.results.unlink(missing_ok=True)
    chip = os.environ.get("CHIP", "model")
    if args.smoke and args.folders:
        parser.error("--smoke selects its own port tests")
    if chip not in ("model", "rtl", "gates") or args.j < 1:
        parser.error("CHIP=model|rtl|gates and -j >= 1")
    if SIM not in ("icarus", "questa"):
        parser.error("SIM=icarus|questa")
    BUILD.mkdir(exist_ok=True)
    env = {"PYTHONDONTWRITEBYTECODE": "1", "BAD": str(int(args.bad))}
    sources = [DEV / "wires.v"]
    defines = {}
    if chip == "model":
        env["QUARTET_MODEL"] = str(native())
        env["QUARTET_LOGIC"] = str(logic())
    else:
        defines["HARDWARE"] = 1
        if chip == "rtl":
            defines["N_CLUSTER"] = int(os.getenv("CLUSTERS", "1"))
        if args.smoke:
            if chip == "rtl":
                sources += [HERE / "tests/stubs.sv", TOP]
            else:
                defines["POWER_FIXTURE"] = 1
                sources += [HERE / "tests/power.v"]
        else:
            defines["CHECK_X"] = 1
            if chip == "gates":
                defines.update(GL_TEST=1, FUNCTIONAL=1, SIM=1)
                if "PDK_ROOT" not in os.environ:
                    parser.error("set PDK_ROOT to the installed IHP PDK root")
                sources += gate_sources(Path(os.environ["PDK_ROOT"]).resolve(),
                                        os.getenv("PDK", "ihp-sg13cmos5l"), args.netlist.resolve())
    sources.append(HERE / "top.sv")
    run = Path(tempfile.mkdtemp(prefix=chip+"-", dir=BUILD))
    try:
        return run_tests(args, chip, env, sources, defines, run)
    finally:
        if not args.waves:
            shutil.rmtree(run)


def run_tests(args, chip, env, sources, defines, run):

    def compile_top(dest, fabrics):
        extra, flags = [], defines.copy()
        if chip == "rtl" and not args.smoke:
            extra = rtl_sources(fabrics, dest)
            if fabrics:
                flags["USER_SLOTS"] = 1
        # Questa takes the time scale and more options of vlog as arguments, from SIM_BUILD_ARGS.
        options = ({"timescale": ("1ns", "1ps")} if SIM == "icarus" else
                   {"build_args": ["-timescale", "1ns/1ps", *shlex.split(os.getenv("SIM_BUILD_ARGS", ""))]})
        get_runner(SIM).build(sources=extra + sources, hdl_toplevel="bench", build_dir=dest,
                              includes=[dest], defines=flags, waves=args.waves, **options)
    shared = False
    jobs = []
    folders = args.folders or ([HERE / "tests"] if args.smoke else sorted((HERE / "examples").iterdir()))
    for index, folder in enumerate(folders):
        folder = folder.resolve()
        dest = run / f"{index}-{folder.name}"
        dest.mkdir()
        fabrics = slots(folder)
        per_case = args.waves or (chip == "rtl" and fabrics and not args.smoke)
        build_dir = dest if per_case else run
        if per_case or not shared:
            compile_top(build_dir, fabrics)
            if not per_case:
                shared = True
        job = env.copy()
        job["QUARTET_PATH"] = os.pathsep.join(map(str, (folder, HERE, DEV, DEV.parent, ROOT / "sw")))
        if chip == "model":
            job["QUARTET_FABRICS"] = json.dumps([(c,u,str(fabric(path))) for (c,u),path in fabrics.items()])
        elif chip == "gates" and fabrics:
            parser_error = f"{folder.name}: a netlist has its own eFPGA. Give the Verilog to the board with fabric="
            raise SystemExit(parser_error)
        jobs.append((job, dest, build_dir))

    def test(pair):
        job, dest, build_dir = pair
        sim = get_runner(SIM)
        options = {}
        if SIM == "questa":
            # It runs in the folder of the case: map the library of the build there. cocotb needs
            # to see and drive the signals that Questa would optimise away, hence +acc.
            (dest / "modelsim.ini").write_text("[Library]\nothers = $MODEL_TECH/../modelsim.ini\n"
                                               f"top = {(build_dir / 'top').as_posix()}\n")
            options["test_args"] = ["-voptargs=+acc", *shlex.split(os.getenv("SIM_TEST_ARGS", ""))]
        try:
            result = sim.test(hdl_toplevel="bench", hdl_toplevel_lang="verilog", test_module="discover",
                              build_dir=build_dir, test_dir=dest, extra_env=job,
                              waves=args.waves,
                              results_xml=str(dest / "results.xml"), **options)
            tests, failed = get_results(result)
        except (RuntimeError, OSError, ElementTree.ParseError) as error:
            # $fatal (including an unknown output) can end vvp before
            # cocotb writes XML. Preserve a failing case in the CI report.
            print(f"{dest.name}: {error}", flush=True)
            suite = ElementTree.Element("testsuite", tests="1", failures="1")
            case = ElementTree.SubElement(suite, "testcase", name="simulation")
            ElementTree.SubElement(case, "failure", message="Simulator failed. See console output.")
            ElementTree.ElementTree(suite).write(dest / "results.xml")
            return False
        tests -= len(ElementTree.parse(result).findall(".//testcase/skipped"))
        print(f"{dest.name}: {tests-failed}/{tests} passed" +
              (f"  {dest / 'bench.fst'}" if args.waves else ""), flush=True)
        return bool(tests and not failed)

    with ThreadPoolExecutor(max_workers=min(args.j, 3)) as pool:
        outcomes = list(pool.map(test, jobs))
    if args.results:
        suites = ElementTree.Element("testsuites")
        for _, dest, _ in jobs:
            for suite in ElementTree.parse(dest / "results.xml").iter("testsuite"):
                suite.set("name", dest.name)
                suite.attrib.pop("hostname", None)
                for prop in suite.findall(".//property[@name='file']"):
                    prop.set("value", Path(prop.get("value")).name)
                suites.append(suite)
        ElementTree.ElementTree(suites).write(args.results, encoding="utf-8", xml_declaration=True)
    return int(not outcomes or not all(outcomes))


if __name__ == "__main__":
    raise SystemExit(main())
