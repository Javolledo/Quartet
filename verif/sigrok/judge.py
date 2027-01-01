#!/usr/bin/env python3
"""Run a protocol bench test with waveforms and judge the wires with sigrok-cli."""
from argparse import ArgumentParser
from bisect import bisect_right
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pywellen

from cases import CASES, Case

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SIM_BUILD = HERE / "sim_build"
IMAGE = "quartet-sigrok"
CONTAINER = f"quartet-sigrok-{os.getpid()}"      # several judges may run at the same time


def run_bench(case: Case) -> Path:
    """Run one cocotb test with --waves and return the bench.fst path."""
    folder = ROOT / case.folder
    if not folder.exists():
        raise FileNotFoundError(f"folder not found: {case.folder}")
    env = os.environ.copy()
    env["COCOTB_TEST_FILTER"] = case.test
    cmd = [str(ROOT / ".venv/bin/python"), "-B", str(ROOT / "verif/bench/run.py"), str(folder), "--waves"]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"bench failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    match = re.search(r"(\S+bench\.fst)\b", proc.stdout)
    if not match:
        raise RuntimeError(f"bench did not report an FST path:\n{proc.stdout}")
    return Path(match.group(1))


def _pin_chars(val, pin_items: list[tuple[str, int]]) -> list[str]:
    bits24 = format(val, "024b") if isinstance(val, int) else str(val).rjust(24, "0")
    return [bits24[23 - wire].lower() for _, wire in pin_items]


def _find_flip_window(timeline: list[tuple[int, list[int]]], pin_names: list[str], spec: dict) -> tuple[int, int, int]:
    """Return (pin_idx, t_start_ps, t_end_ps) for flipping one single data bit."""
    pin_idx = pin_names.index(spec["pin"])
    if "clk" in spec:
        clk_idx = pin_names.index(spec["clk"])
        edges = []
        prev = None
        for t, bits in timeline:
            if prev is not None and bits[clk_idx] != prev:
                edges.append(t)
            prev = bits[clk_idx]
        if len(edges) <= spec["edge_end"]:
            raise RuntimeError(f"not enough {spec['clk']} edges ({len(edges)}) for bad_bit")
        return pin_idx, edges[spec["edge_start"]], edges[spec["edge_end"]]

    ref_idx = pin_names.index(spec["ref"])
    edges = []
    prev = None
    for t, bits in timeline:
        if prev is not None and bits[ref_idx] != prev:
            edges.append(t)
        prev = bits[ref_idx]
    if len(edges) <= spec["edge"]:
        raise RuntimeError(f"not enough {spec['ref']} edges ({len(edges)}) for bad_bit")
    t_start = edges[spec["edge"]] + spec["offset_ns"] * 1000
    t_end = t_start + spec["duration_ns"] * 1000
    return pin_idx, t_start, t_end


def fst_to_vcd(
    fst_path: Path,
    vcd_path: Path,
    pins: dict[str, int],
    step_ns: int,
    allow_z: tuple[str, ...] = (),
    bad_bit: dict | None = None,
) -> list[str]:
    """Extract only the selected wire bits from bench.levels into a compact VCD.

    Returns a list of wire-level errors (any 'x' or disallowed 'z' after the first transition).
    """
    wf = pywellen.Waveform(str(fst_path))
    changes = []
    wf.stream_changes(lambda t, _sig, v: changes.append((t, v)), ["bench.levels"])
    if not changes:
        raise RuntimeError("no transitions in bench.levels")

    pin_items = list(pins.items())
    pin_names = [name for name, _ in pin_items]
    wire_errors: list[str] = []
    timeline: list[tuple[int, list[int]]] = []
    initial_chars = None
    started = False

    for t, val in changes:
        chars = _pin_chars(val, pin_items)
        if initial_chars is None:
            initial_chars = chars
        elif not started and chars != initial_chars:
            started = True
        if started:
            for name, ch in zip(pin_names, chars):
                if ch == "x":
                    wire_errors.append(f"{name}=x at {t}ps")
                elif ch == "z" and name not in allow_z:
                    wire_errors.append(f"{name}=z at {t}ps")
        bits = [1 if ch == "1" else 0 for ch in chars]
        timeline.append((t, bits))

    if bad_bit:
        f_idx, t_start, t_end = _find_flip_window(timeline, pin_names, bad_bit)
        levels = dict(timeline)                       # the last levels of each moment
        times = sorted(levels)
        for edge in (t_start, t_end):                 # the flip begins and ends between two transitions
            levels.setdefault(edge, levels[times[max(0, bisect_right(times, edge) - 1)]])
        timeline = [(t, [b ^ 1 if i == f_idx and t_start <= t < t_end else b for i, b in enumerate(levels[t])])
                    for t in sorted(levels)]

    step_ps = step_ns * 1000
    vcd_path.parent.mkdir(parents=True, exist_ok=True)
    with vcd_path.open("w", encoding="ascii") as out:
        out.write(f"$timescale {step_ns}ns $end\n$scope module pins $end\n")
        for idx, name in enumerate(pin_names):
            out.write(f"$var wire 1 {chr(33 + idx)} {name} $end\n")
        out.write("$upscope $end\n$enddefinitions $end\n")

        last_t = None
        last_bits = None
        for t, bits in timeline:
            tbits = tuple(bits)
            if tbits == last_bits:
                continue
            qt = t // step_ps
            if last_t is not None and qt <= last_t:
                qt = last_t + 1
            out.write(f"#{qt}\n")
            for idx, bit in enumerate(tbits):
                out.write(f"{bit}{chr(33 + idx)}\n")
            last_t, last_bits = qt, tbits
        if last_t is not None:
            pad_ticks = max(20, 2_000_000 // step_ns) if step_ns >= 500 else 20
            out.write(f"#{last_t + pad_ticks}\n")
    return wire_errors


def run_sigrok(vcd_path: Path, decoders: list[str], annotations: list[str], jsontrace: bool = True) -> str:
    """Run sigrok-cli inside the quartet-sigrok Docker container."""
    vcd, read = f"/work/{vcd_path.name}", []
    if decoders:
        read += ["-P", ",".join(decoders)]
    if annotations:
        read += ["-A", ",".join(annotations)]
    if jsontrace:
        read += ["--protocol-decoder-jsontrace"]
    docker = ["docker", "run", "--rm", "--name", CONTAINER, "-v", f"{vcd_path.parent.resolve()}:/work:ro"]
    proc = subprocess.run([*docker, IMAGE, "-i", vcd, "-I", "vcd", *read], capture_output=True, text=True)
    if "no attribute 'samplerate'" in proc.stderr:
        # This decoder (swim) asks for the sample rate before sigrok-cli has read it in a VCD. In a file of sigrok it is first.
        script = 'vcd=$1; shift; sigrok-cli -i "$vcd" -I vcd -o /tmp/wires.sr && sigrok-cli -i /tmp/wires.sr "$@"'
        proc = subprocess.run([*docker, "--entrypoint", "sh", IMAGE, "-c", script, "sh", vcd, *read], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"sigrok-cli failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout


def parse_events(raw_json: str) -> list[dict]:
    """Parse sigrok-cli --protocol-decoder-jsontrace output into begin events."""
    raw = raw_json.strip()
    if not raw:
        return []
    data = json.loads(raw)
    events = [e for e in data.get("traceEvents", []) if e.get("ph") == "B"]
    events.sort(key=lambda e: e.get("ts", 0))
    return events


def _hex_bytes(events: list[dict], tid: str) -> list[int]:
    vals = []
    for e in events:
        if e.get("tid") == tid:
            m = re.fullmatch(r"([0-9A-Fa-f]{2})", e["name"].strip())
            if m:
                vals.append(int(m.group(1), 16))
    return vals


def evaluate(case: Case, events: list[dict], wire_errors: list[str]) -> tuple[bool, str, int, list[str]]:
    """Compare complete ordered decoded list against case.expected with ==."""
    errors = list(wire_errors)
    if not events:
        return False, "decoder read nothing", 0, errors or ["empty"]

    for e in events:
        tid = e.get("tid", "")
        name = e.get("name", "")
        low = name.lower()
        if tid in case.error_tids:
            errors.append(f"{tid}: {name}")
        elif any(w in low for w in ("parity error", "frame error", "framing error", "crc error",
                                    "stuff error", "sync error", "invalid", "error", "warning")):
            errors.append(f"{tid}: {name}")

    exp = case.expected
    kind = case.kind

    if kind == "spi":
        mosi = _hex_bytes(events, "MOSI data")
        miso = _hex_bytes(events, "MISO data")
        ok = (mosi == exp["mosi"]) and (miso == exp["miso"])
        total = len(mosi) + len(miso)
        return (ok and not errors), f"{len(mosi)}B MOSI, {len(miso)}B MISO", total, errors

    if kind == "jtag":
        scans = []
        for e in events:
            m = re.search(r"(IR|DR)\s+(TDI|TDO):.*?\(0x([0-9A-Fa-f]+)\),\s*(\d+)\s+bits", e.get("name", ""))
            if m:
                scans.append((m.group(1), m.group(2), int(m.group(4)), int(m.group(3), 16)))
        ok = scans == exp["scans"]
        return (ok and not errors), f"{len(scans)} scans", len(scans), errors

    if kind == "swd":
        names = [e.get("name", "").strip() for e in events]
        for n in names:
            if n in ("NOREPLY", "ERROR") or re.fullmatch(r"[01]{2}", n):
                errors.append(f"SWD: {n}")
        ok = names == exp["events"]
        return (ok and not errors), f"{len(names)} items", len(names), errors

    if kind in ("i2c", "onewire", "ps2", "lin", "usb", "i2s"):
        names = [e.get("name", "").strip() for e in events]
        ok = names == exp["events"]
        return (ok and not errors), f"{len(names)} items", len(names), errors

    if kind == "uart":
        tx = _hex_bytes(events, "TX data")
        rx = _hex_bytes(events, "RX data")
        ok = (tx == exp["tx"]) and (rx == exp["rx"])
        total = len(tx) + len(rx)
        return (ok and not errors), f"{len(tx)}B TX, {len(rx)}B RX", total, errors

    if kind == "can":
        frames = []
        cur_id = None
        cur_ext = False
        cur_data: list[int] = []
        for e in events:
            name = e.get("name", "")
            m_full = re.search(r"Full Identifier:\s*\d+\s*\(0x([0-9A-Fa-f]+)\)", name)
            if m_full:
                cur_id = int(m_full.group(1), 16)
                cur_ext = True
                continue
            m_id = re.search(r"^Identifier:\s*\d+\s*\(0x([0-9A-Fa-f]+)\)", name)
            if m_id:
                if cur_id is not None:
                    frames.append((cur_id, cur_ext, cur_data))
                cur_id = int(m_id.group(1), 16)
                cur_ext = False
                cur_data = []
                continue
            m_d = re.search(r"Data byte \d+:\s*0x([0-9A-Fa-f]{2})", name)
            if m_d:
                cur_data.append(int(m_d.group(1), 16))
        if cur_id is not None:
            frames.append((cur_id, cur_ext, cur_data))
        ok = frames == exp["frames"]
        n_bytes = sum(len(d) for _, _, d in frames)
        return (ok and not errors), f"{len(frames)} frames ({n_bytes}B)", len(frames), errors

    return False, f"unknown kind {kind}", 0, ["unknown kind"]


def judge_case(case: Case, run_bad: bool = False, show_raw: bool = False, keep: bool = False) -> dict:
    """Run bench -> VCD -> sigrok -> exact compare (and optional 1-bit bad control)."""
    fst = run_bench(case)
    bench_run_dir = fst.parents[1]
    vcd = SIM_BUILD / f"{case.name}.vcd"
    bad_vcd = SIM_BUILD / f"{case.name}_bad.vcd"
    try:
        wire_errors = fst_to_vcd(fst, vcd, case.pins, case.step_ns, allow_z=case.allow_z)
        if run_bad:
            fst_to_vcd(fst, bad_vcd, case.pins, case.step_ns, allow_z=case.allow_z, bad_bit=case.bad_bit)
    finally:
        if not keep and bench_run_dir.parent.name == "sim_build" and bench_run_dir.name.startswith("model-"):
            shutil.rmtree(bench_run_dir, ignore_errors=True)

    raw_text = ""
    if show_raw:
        raw_text = run_sigrok(vcd, case.decoders, case.annotations, jsontrace=False)
    events = parse_events(run_sigrok(vcd, case.decoders, case.annotations, jsontrace=True))
    ok, detail, count, errors = evaluate(case, events, wire_errors)

    bad_detected = None
    bad_reason = ""
    if run_bad:
        b_events = parse_events(run_sigrok(bad_vcd, case.decoders, case.annotations, jsontrace=True))
        b_ok, b_detail, _b_cnt, b_errors = evaluate(case, b_events, [])
        bad_detected = not b_ok
        bad_reason = b_errors[0] if b_errors else f"mismatch ({b_detail})"

    if not keep:
        vcd.unlink(missing_ok=True)
        bad_vcd.unlink(missing_ok=True)

    return {
        "name": case.name,
        "decoder": "+".join(d.split(":")[0] for d in case.decoders),
        "ok": ok,
        "detail": detail,
        "count": count,
        "errors": errors,
        "bad_detected": bad_detected,
        "bad_reason": bad_reason,
        "raw": raw_text,
    }


def main():
    parser = ArgumentParser(description="Independent sigrok judge for protocol waveforms.")
    parser.add_argument("protocols", nargs="*", help="Protocol names from cases.py")
    parser.add_argument("--all", action="store_true", help="Run all enabled protocols")
    parser.add_argument("--bad", action="store_true", help="Also run single-bit fault control for each protocol")
    parser.add_argument("--raw", action="store_true", help="Print plain-text sigrok-cli output")
    parser.add_argument("--keep", action="store_true", help="Keep generated VCD files in sim_build/")
    args = parser.parse_args()

    names = [k for k, c in CASES.items() if c.enabled] if args.all else args.protocols
    if not names:
        parser.error("specify protocol name(s) or --all")

    failed = False
    for name in names:
        if name not in CASES:
            print(f"{name}: unknown protocol", file=sys.stderr)
            failed = True
            continue
        case = CASES[name]
        if not case.enabled:
            print(f"{name:12s}  SKIP  ({case.note})")
            continue
        res = judge_case(case, run_bad=args.bad, show_raw=args.raw, keep=args.keep)
        if args.raw and res["raw"]:
            print(f"--- {name} ---")
            print(res["raw"].strip())
        status = "PASS" if res["ok"] else "FAIL"
        bad_str = ""
        if args.bad:
            bad_str = f"  bad={'CAUGHT' if res['bad_detected'] else 'MISSED'}({res['bad_reason']})"
            if not res["bad_detected"]:
                failed = True
        err_str = f"  errors={res['errors'][:2]}" if res["errors"] else ""
        print(f"{res['name']:12s}  {res['decoder']:28s}  {res['detail']:24s}  {status}{err_str}{bad_str}", flush=True)
        if not res["ok"]:
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
