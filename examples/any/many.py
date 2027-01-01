"""Draws protocols, compiles each one, and runs what the compiler accepts against the device of the drawing engine.

    many.py SEED N [-j J] [-m MODE] [-o FILE] [--ids 1,2,3]

One line for each protocol: speaks, no fit (with the reason), or fails. A protocol only speaks if it ran and every check passed.
The results go to FILE, one JSON line each. The same command goes on after a stop.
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

LIMIT = 2400                        # seconds for one protocol: at 10 kbit/s the simulation is long
CASES = {"only_speak": 2, "only_listen": 2, "cmd_resp": 2}


def test(seed, count, spec):
    """Runs protocol.py for one protocol in a process of its own."""
    env = os.environ | {"ANY_SEED": seed, "ANY_COUNT": str(count), "ANY_IDS": str(spec["id"])}
    command = [sys.executable, "-B", str(ROOT / "verif" / "bench" / "run.py"), str(HERE)]
    try:
        text = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=LIMIT).stdout
    except subprocess.TimeoutExpired:
        return "fails", f"more than {LIMIT} s"
    refused = re.search(r"\d+ no fit: (.*)", text)
    if refused:
        return "no fit", refused[1]
    mode = spec["conversation"]["mode"]
    verdicts = re.findall(rf"\*\* protocol\.{mode}\S*\s+(PASS|FAIL)", text)
    ran = 1 if mode == "only_listen" and spec["wires"]["kind"] != "clk_dev" else 2
    if verdicts == ["PASS"] * CASES[mode] and text.count(f" {spec['id']} speaks") == ran:
        return "speaks", ""
    errors = re.findall(r"^\s+(\w*(?:Error|Exception): .*)", text, re.M)
    return "fails", (errors or ["it did not run to its end"])[0][:200]


def describe(spec):
    return (f"{spec['id']:4} {spec['conversation']['mode']:11} {spec['wires']['kind']:10} {spec['line_code']['kind']:13} "
            f"{spec['frame']['length_mode']:14} {spec['check']['kind']:6} {spec['rate_bps']:8}")


def tables(rows, specs):
    total = Counter(row["result"] for row in rows)
    print(f"\n{len(rows)} protocols: " + ", ".join(f"{total[key]} {key}" for key in ("speaks", "no fit", "fails")))
    for title, key in (("conversation", lambda s: s["conversation"]["mode"]), ("wires", lambda s: s["wires"]["kind"]),
                       ("line code", lambda s: s["line_code"]["kind"]), ("end of the frame", lambda s: s["frame"]["length_mode"])):
        table = {}
        for row in rows:
            table.setdefault(key(specs[row["id"]]), Counter())[row["result"]] += 1
        print(f"\n| {title} | speaks | no fit | fails |\n|---|---|---|---|")
        for name, line in sorted(table.items()):
            print(f"| {name} | {line['speaks']} | {line['no fit']} | {line['fails']} |")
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
    done = {row["id"]: row for row in map(json.loads, out.read_text().splitlines())} if out.exists() else {}
    wanted = [int(i) for i in args.ids.split(",")] if args.ids else list(specs)
    wanted = [i for i in wanted if (not args.mode or specs[i]["conversation"]["mode"] == args.mode)
              and (not args.wires or specs[i]["wires"]["kind"] in args.wires.split(","))]

    def one(number):
        result, why = test(args.seed, args.count, specs[number])
        return {"id": number, "result": result, "why": why}
    with ThreadPoolExecutor(args.j) as pool, out.open("a") as file:
        todo = sorted((i for i in wanted if i not in done), key=lambda i: specs[i]["rate_bps"])       # the long simulations first
        for task in as_completed([pool.submit(one, i) for i in todo]):
            row = task.result()
            file.write(json.dumps(row) + "\n")
            file.flush()
            print(describe(specs[row["id"]]), row["result"], row["why"], flush=True)
            done[row["id"]] = row
    tables([done[i] for i in wanted], specs)
    return any(done[i]["result"] == "fails" for i in wanted)


if __name__ == "__main__":
    sys.exit(main())
