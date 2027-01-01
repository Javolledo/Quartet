"""Compares every edge of the staying wires (I2C SDA/SCL, 1-Wire DQ) with and without the live
DHT11 -> NEC IR -> DHT11 replacement, in two simulators side by side.

    .venv/bin/python -B examples/linux_board/edges.py               # model (seconds)
    CHIP=rtl CLUSTERS=2 .venv/bin/python -B examples/linux_board/edges.py   # full RTL
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def differences(one, other):
    """{protocol: first picosecond since start of window where its pins differ}"""
    (begin, before), (begin_other, after) = one, other
    assert begin == begin_other, f"window start differs: {begin} vs {begin_other}"
    result = {}
    for name in before:
        for pin in before[name]:
            if before[name][pin] != after[name][pin]:
                pairs = zip([*before[name][pin], None], [*after[name][pin], None])
                first = next(pair for pair in pairs if pair[0] != pair[1])
                place = min(edge[0] for edge in first if edge) - begin
                result[name] = min(result.get(name, place), place)
    return result


def main():
    here = Path(__file__).resolve().parent
    command = [sys.executable, "-B", str(here.parents[1] / "verif/bench/run.py"), str(here)]
    with tempfile.TemporaryDirectory() as folder:
        files = [Path(folder) / name for name in ("without", "with")]
        runs = [subprocess.Popen(command, env={**os.environ, "COCOTB_TEST_FILTER": "record_edges",
                                               "LINUX_BOARD_EDGES": str(file)})
                for file in files]
        if any(run.wait() for run in runs):
            return 1
        without, replaced = (json.loads(file.read_text()) for file in files)
    found = differences(without, replaced)
    counts = {name: sum(map(len, pins.values())) for name, pins in without[1].items()}
    print(f"NOT THE SAME: {found}" if found else f"{counts} edges identical to the picosecond with and without swap")
    return int(bool(found) or not all(counts.values()))


if __name__ == "__main__":
    sys.exit(main())
