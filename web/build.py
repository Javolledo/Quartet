# SPDX-License-Identifier: Apache-2.0
"""The parts of the page that come from Python: the files that it loads, and the words of the eFPGA of each example.

    python build.py <folder of the page>        # part of build.sh"""
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "sw"))

from quartet.fabric import compile_file         # noqa: E402

FILES = ["src/lu_fabric.sv", "sw/quartet/*.py", "sw/quartet/fabric/*", "web/py/*.py", "web/py/cocotb/*.py", "web/programs/*.s",
         "examples/uart/uart.*", "examples/can/can.*", "examples/eth10/eth10.*", "examples/i2c/i2c.py",
         "examples/i2c/target*.*", "sw/fabric/ws2812.v", "verif/devices/common.py",
         *(f"verif/devices/{name}/device.py" for name in ("uart", "can", "eth10", "i2c"))]
VERILOG = ["examples/uart/uart.v", "examples/can/can.v", "examples/eth10/eth10.v", "sw/fabric/ws2812.v"]


def image(path):
    """The same that compile.js gives for the Verilog of a visitor."""
    compiled = compile_file(path, prove=True)
    return {"words": compiled.words, "report": compiled.report, "luts": int(compiled.report.split("/")[0])}


def main(out):
    files = {str(path.relative_to(ROOT)): path.read_text() for pattern in FILES for path in sorted(ROOT.glob(pattern))
             if path.is_file()}
    (out / "files.json").write_text(json.dumps(files))
    words = {}
    for name in VERILOG:
        words[hashlib.sha256((ROOT / name).read_bytes()).hexdigest()] = found = image(ROOT / name)
        print(f"{name}: {found['luts']} LUTs, proved", flush=True)
    (out / "words.json").write_text(json.dumps(words))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
