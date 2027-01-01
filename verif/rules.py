"""The coding rules that no lint knows and a program can read: layout, names and headers. docs/coding-rules.md has the rest.

    python verif/rules.py            # part of verif/lint.sh

A line with `waive <ID>: <reason>` may break that rule.
"""
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
WIDTH = 120
STATEMENT = r"\s*(always_ff|always_comb|assign|if|end|begin|case|for|logic|localparam)\b"
LITERAL = re.compile(r"\b\d+'([bdh])([0-9a-fA-F_]+)")
BASE = {"b": 2, "d": 10, "h": 16}
BROKEN = {                              # the negative control: one line for each rule, that has to be noticed
    "F-01": "  assign a = b;", "F-02": "   if (a) b = c;", "L-02": "   initial a = 0;", "L-08": "   if (a == 4'd7) begin",
    "N-04": "   input  logic       load,", "N-05": "   ) fabric (", "N-06": "   always_comb begin", "N-07": "      state <= next;",
}


def line_rules(line, code, package, wrapper):
    """IDs that this line breaks. code: the line without its comment."""
    if len(line) > WIDTH or "\t" in line:
        yield "F-01"
    if re.match(STATEMENT, code) and (len(line) - len(line.lstrip())) % 3:
        yield "F-01"
    if re.match(r"\s*(end )?(if|else|for)\b.*;\s*$", code) and "begin" not in code:
        yield "F-02"
    if re.search(r"\b(initial|casex|casez)\b|always\s*@|#\d|'[bhd]?\d*[xz]\b|import\s+\w+::\*", code):
        yield "L-02"
    if re.search(r"\balways_(ff|comb)\b", code) and not re.search(r"begin : p_\w+", code):
        yield "N-06"
    register = re.match(r"\s*(\w+)(\[[^=]*\])?\s*<=", code)
    if register and not re.search(r"_q\d?$", register[1]):
        yield "N-07"
    port = re.match(r"\s*(input|output)\s.*?(\w+)\s*,?\s*$", code)
    if port and not wrapper and not re.search(r"(_i|_o|^clk|^rst_n)$", port[2]):
        yield "N-04"
    instance = re.match(r"   +(?:\)|(?!else|function)\w+) (\w+) \($", code)
    if instance and not instance[1].startswith("u_"):
        yield "N-05"
    if not package and "localparam" not in code and "parameter" not in code:
        if any(int(digits.replace("_", ""), BASE[base]) > 1 and not re.search(r"(?<![=!<>])[-+=]\s*$", code[:m.start()])
               for m in LITERAL.finditer(code) for base, digits in [m.groups()]):
            yield "L-08"


def check(path):
    text = path.read_text()
    package, wrapper = path.stem.endswith("_pkg"), path.stem.startswith("tt_um_")
    names = re.findall(r"^(?:module|package) (\w+)", text, re.M)
    if names != [path.stem]:
        yield 1, "S-01"
    for word in ("Module", "Purpose") if package else ("Module", "Purpose", "Interface", "Latency"):
        if not re.search(rf"^// (Package|{word}) *:" if word == "Module" else rf"^// {word} *:", text, re.M):
            yield 1, "F-03"
    for number, line in enumerate(text.splitlines(), 1):
        for rule in line_rules(line, line.split("//")[0].rstrip(), package, wrapper):
            if f"waive {rule}:" not in line:
                yield number, rule


def main():
    for rule, line in BROKEN.items():
        if rule not in line_rules(line, line, False, False):
            sys.exit(f"{rule} is not noticed in: {line}")
    found = [f"{path.relative_to(SRC.parent)}:{number}: {rule}" for path in sorted(SRC.rglob("*.sv")) if path.name != "sram_bb.v"
             for number, rule in check(path)]
    print("\n".join(found) or "- every file keeps the rules")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
