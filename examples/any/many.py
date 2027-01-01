"""Draws protocols, compiles each one, and runs what the compiler accepts against the device of the drawing engine.

    many.py SEED N [-j J] [-m MODE] [-o FILE] [--ids 1,2,3]

One line for each protocol: speaks, no fit (with the reason), or fails. A protocol only speaks if it ran and every check passed.
"our error": the compiler made a mistake and noticed it. "not judged": it fits, but the checker of the drawing engine cannot read it.
The results go to FILE, one JSON line each after the command. The same command goes on after a stop.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "verif" / "draw")]

from draw import draw_protocols  # noqa: E402

VERDICTS = ("speaks", "no fit", "fails", "our error", "not judged")
LIMIT = 9000 if os.environ.get("CHIP") == "rtl" else 2400   # seconds for one protocol: at 10 kbit/s the simulation is long
CASES = {"only_speak": 2, "only_listen": 2, "cmd_resp": 2}


def test(seed, count, spec):
    """Runs protocol.py for one protocol in a process of its own."""
    env = os.environ | {"ANY_SEED": seed, "ANY_COUNT": str(count), "ANY_IDS": str(spec["id"])}
    command = [sys.executable, "-B", str(ROOT / "verif" / "bench" / "run.py"), str(HERE)]
    try:
        ran = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=LIMIT)
        text = ran.stdout
    except subprocess.TimeoutExpired:
        return "fails", f"more than {LIMIT} s"
    refused = re.search(r"\d+ no fit: (.*)", text)
    if refused:
        return "no fit", refused[1]
    unjudged = re.search(r"\d+ not judged: (.*)", text)
    if unjudged:
        return "not judged", unjudged[1]
    broken = re.search(r"^\s+(?:\w+\.)?(Fault: .*)", text, re.M)
    if broken:
        return "our error", broken[1][:300]
    mode = spec["conversation"]["mode"]
    verdicts = re.findall(rf"\*\* protocol\.{mode}\S*\s+(PASS|FAIL)", text)
    signs = 1 if mode == "only_listen" and spec["wires"]["kind"] != "clk_dev" else 2
    if verdicts == ["PASS"] * CASES[mode] and text.count(f" {spec['id']} speaks") == signs:
        maker = re.search(r"wave made by the (\w+)", text)
        return ("speaks", "", int(re.search(r"chip at (\d+) Hz", text)[1])) + ((maker[1],) if maker else ())
    errors = re.findall(r"^\s+(\w*(?:Error|Exception): .*)", text, re.M)
    last = (text + ran.stderr).strip().split("\n")[-1]
    return "fails", (errors or [f"it did not run to its end: code {ran.returncode}, {last.strip()}"])[0][:200]


def describe(spec):
    return (f"{spec['id']:4} {spec['conversation']['mode']:11} {spec['wires']['kind']:10} {spec['line_code']['kind']:13} "
            f"{spec['frame']['length_mode']:14} {spec['check']['kind']:6} {spec['rate_bps']:8}")


def tables(rows, specs):
    total = Counter(row["result"] for row in rows)
    print(f"\n{len(rows)} protocols: " + ", ".join(f"{total[key]} {key}" for key in VERDICTS))
    usual = sum(row.get("hz") == 60_000_000 for row in rows)
    print(f"of those that speak, {usual} with the chip at 60 MHz and {total['speaks'] - usual} with a clock of their own")
    sends, chip = (sum(row.get("wave") == who for row in rows) for who in ("host", "chip"))
    print(f"of those that only listen, the chip makes the whole wave for {chip} and the host prepares it for {sends}")
    for title, key in (("conversation", lambda s: s["conversation"]["mode"]), ("wires", lambda s: s["wires"]["kind"]),
                       ("line code", lambda s: s["line_code"]["kind"]), ("end of the frame", lambda s: s["frame"]["length_mode"])):
        table = {}
        for row in rows:
            table.setdefault(key(specs[row["id"]]), Counter())[row["result"]] += 1
        print(f"\n| {title} | " + " | ".join(VERDICTS) + " |\n|---" + "|---" * len(VERDICTS) + "|")
        for name, line in sorted(table.items()):
            print(f"| {name} | " + " | ".join(str(line[key]) for key in VERDICTS) + " |")
    reasons = Counter(row["why"].split(":")[0] for row in rows if row["result"] == "no fit")
    if reasons:
        print("\n| why it does not fit | protocols |\n|---|---|")
        for reason, many in reasons.most_common():
            print(f"| {reason} | {many} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seed")
    parser.add_argument("count", type=int)
    parser.add_argument("-j", type=int, default=2)
    parser.add_argument("-m", "--mode", choices=CASES)
    parser.add_argument("-w", "--wires", help="kinds of wires, with commas")
    parser.add_argument("--ids")
    parser.add_argument("-o", "--out", type=Path)
    args = parser.parse_args()
    out = args.out or Path(f"many-{args.seed}.jsonl")
    specs = {spec["id"]: spec for spec in draw_protocols(args.seed, args.count)[0]}
    if not out.exists():
        out.write_text(f"# examples/any/many.py {args.seed} {args.count}\n")
    done = {row["id"]: row for row in map(json.loads, out.read_text().splitlines()[1:])}
    wanted = [int(i) for i in args.ids.split(",")] if args.ids else list(specs)
    wanted = [i for i in wanted if (not args.mode or specs[i]["conversation"]["mode"] == args.mode)
              and (not args.wires or specs[i]["wires"]["kind"] in args.wires.split(","))]

    def one(number):
        result, why, *more = test(args.seed, args.count, specs[number])
        return {"id": number, "result": result, "why": why} | dict(zip(("hz", "wave"), more))
    with ThreadPoolExecutor(args.j) as pool, out.open("a") as file:
        todo = sorted((i for i in wanted if i not in done), key=lambda i: specs[i]["rate_bps"])       # the long simulations first
        for task in as_completed([pool.submit(one, i) for i in todo]):
            row = task.result()
            file.write(json.dumps(row) + "\n")
            file.flush()
            print(describe(specs[row["id"]]), row["result"], row["why"], flush=True)
            done[row["id"]] = row
    tables([done[i] for i in wanted], specs)
    return any(done[i]["result"] in ("fails", "our error") for i in wanted)


if __name__ == "__main__":
    sys.exit(main())
