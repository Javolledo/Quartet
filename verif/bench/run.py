"""Compile once, then one isolated Icarus process per case."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import shutil
import tempfile
from xml.etree import ElementTree
from cocotb_tools.runner import get_runner
from cocotb_tools.check_results import get_results
from build import HERE, BUILD, native, fabric

ROOT = HERE.parents[1]
DEV = HERE.parent / "devices"
TOP = ROOT / "src/tt_um_quartet.sv"


def main():
    parser = ArgumentParser()
    parser.add_argument("folders", nargs="*", type=Path)
    parser.add_argument("-j", type=int, default=1)
    parser.add_argument("--waves", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--bad", action="store_true", help="run the broken examples as ordinary tests")
    args = parser.parse_args()
    chip = os.environ.get("CHIP", "model")
    if args.smoke and args.folders:
        parser.error("--smoke selects its own port tests")
    if chip not in ("model", "rtl", "gates") or args.j < 1:
        parser.error("CHIP=model|rtl|gates and -j >= 1")
    BUILD.mkdir(exist_ok=True)
    env = {"PYTHONDONTWRITEBYTECODE": "1", "BAD": str(int(args.bad))}
    sources = [DEV / "wires.v"]
    defines = {}
    if chip == "model":
        env["QUARTET_MODEL"] = str(native())
    else:
        defines["HARDWARE"] = 1
        if chip == "gates":
            defines.update(GATES=1, USE_POWER_PINS=1)
        if args.smoke:
            if chip == "rtl":
                sources += [HERE / "tests/stubs.sv", TOP]
            else:
                sources += [HERE / "tests/power.v"]
        else:
            key = "RTL_SOURCES" if chip == "rtl" else "GATE_SOURCES"
            extra = shlex.split(os.getenv(key, ""))
            if not extra:
                parser.error(f"provide {key} or use --smoke for the port fixture")
            sources.extend(Path(f).resolve() for f in extra)
            if chip == "rtl" and TOP not in sources:
                sources.append(TOP)
    sources.append(HERE / "top.sv")
    run = Path(tempfile.mkdtemp(prefix=chip+"-", dir=BUILD))
    try:
        return run_tests(args, chip, env, sources, defines, run)
    finally:
        if not args.waves:
            shutil.rmtree(run)


def run_tests(args, chip, env, sources, defines, run):

    def compile_top(dest):
        get_runner("icarus").build(sources=sources, hdl_toplevel="bench", build_dir=dest,
                                   defines=defines, waves=args.waves, timescale=("1ns", "1ps"))
    if not args.waves:
        compile_top(run)
    jobs = []
    folders = args.folders or ([HERE / "tests"] if args.smoke else sorted((HERE / "examples").iterdir()))
    for index, folder in enumerate(folders):
        folder = folder.resolve()
        dest = run / f"{index}-{folder.name}"
        dest.mkdir()
        if args.waves:
            compile_top(dest)
        job = env.copy()
        job["QUARTET_PATH"] = os.pathsep.join(map(str, (folder, HERE, DEV, ROOT / "sw")))
        if chip == "model":
            paths = []
            for path in sorted(folder.glob("fabric*.v")):
                if path.stem == "fabric":
                    c, u = 0, 0
                else:
                    c, u = map(int, path.stem.split("_")[1:])
                if c not in (0, 1) or u not in (0, 1) or any(row[:2] == (c, u) for row in paths):
                    raise ValueError(f"invalid or duplicate fabric slot in {path.name}")
                paths.append((c, u, str(fabric(path))))
            job["QUARTET_FABRICS"] = json.dumps(paths)
        jobs.append((job, dest))

    def test(pair):
        job, dest = pair
        sim = get_runner("icarus")
        result = sim.test(hdl_toplevel="bench", hdl_toplevel_lang="verilog", test_module="discover",
                          build_dir=dest if args.waves else run, test_dir=dest, extra_env=job,
                          waves=args.waves,
                          results_xml=str(dest / "results.xml"))
        tests, failed = get_results(result)
        tests -= len(ElementTree.parse(result).findall(".//testcase/skipped"))
        print(f"{dest.name}: {tests-failed}/{tests} passed" +
              (f"  {dest / 'bench.fst'}" if args.waves else ""), flush=True)
        return bool(tests and not failed)

    with ThreadPoolExecutor(max_workers=min(args.j, 3)) as pool:
        return int(not all(list(pool.map(test, jobs))))


if __name__ == "__main__":
    raise SystemExit(main())
