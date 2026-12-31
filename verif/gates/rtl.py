"""Step 1: the RTL in Questa against the RTL in Icarus. Examples, negative controls, port fixtures,
a hash of every pin change, and Questa once more with X propagation."""
import re
import sys
from pathlib import Path

from common import OUT, ROOT, bench, need, table

XPROP = "-voptargs=-xprop,report=info"
QUIET = {"SIM_BUILD_ARGS": "-suppress 13314"}           # port kind defaulted to var


def results(text):
    """Every verdict, broken rule and pin hash, without the decoration of each simulator."""
    found = re.findall(r"([\d.]+)ns \w+\s+cocotb\.regression\s+(\S+) (passed|failed)", text)
    found += re.findall(r"(detected Violation\(.*\))", text)
    found += re.findall(r"(TRACE \w+ \d+ \w+)", text)
    return sorted(map(str, found))


def main():
    need("vsim", "iverilog")
    runs = [("examples", [], [], {}), ("negative controls", [], ["--bad"], {}), ("port fixtures", [], ["--smoke"], {}),
            *((f"pin trace {p}", [ROOT / "test/trace"], [], {"TRACE": p}) for p in ("uart", "i2c", "spi"))]
    rows, good = [], True
    for name, folders, flags, extra in runs:
        seen = {}
        for sim in ("icarus", "questa", "xprop"):
            stem = OUT / "rtl" / f"{name.replace(' ', '_')}-{sim}"
            env = {"CHIP": "rtl", "SIM": "icarus" if sim == "icarus" else "questa", **QUIET, **extra}
            if extra:
                env["TRACE_FILE"] = f"{stem}.pins"
            if sim == "xprop":
                env["SIM_TEST_ARGS"] = XPROP
            code, cases, text = bench(Path(f"{stem}.log"), folders, flags, env)
            passed = sum(p for p, _ in cases.values())
            total = sum(t for _, t in cases.values())
            expected = passed == 0 if flags == ["--bad"] else passed == total
            ok = bool(total) and expected and (code != 0) == (flags == ["--bad"])
            seen[sim] = results(text)
            same = "-" if sim == "icarus" else "yes" if seen[sim] == seen["icarus"] else "NO"
            good &= ok and same != "NO"
            rows.append((name, sim, "ok" if ok else "FAIL", f"{passed}/{total}", same))
    table(("case", "simulator", "result", "passed", "same as icarus"), rows)
    return int(not good)


if __name__ == "__main__":
    sys.exit(main())
