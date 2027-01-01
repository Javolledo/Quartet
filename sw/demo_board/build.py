"""Makes programs.json, what the self-test loads: the programs of programs/*.s, the line unit of programs/loop.v and
the configurations of efpga.py and muxes.py. Needs CPython, the tools in sw/ and Yosys; the board needs only the result.

    python sw/demo_board/build.py
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import efpga
import muxes
from quartet.asm import assemble, assemble_file
from quartet.fabric import compile_file

EXPECT = re.compile(r"\bst\s+\w+,\s*\[(?:r0\+)?(\d+)\]\s*;=\s*(\w+)(\s+\+t)?\s+(\S+)")


def program(path):
    result = assemble_file(path)
    expect = []
    for line in path.read_text().splitlines():
        found = EXPECT.search(line)
        if found:
            index, value, per_thread, name = found.groups()
            value = int(value, 0) if value[0].isdigit() else result.names[value]["value"]
            expect.append([int(index), value, 1 if per_thread else 0, name])
    entry = {"words": result.words}
    if result.data:
        entry["data"] = sorted(result.data.items())
    if expect:
        entry["expect"] = expect
    return entry


def main():
    programs = {path.stem: program(path) for path in sorted((HERE / "programs").glob("*.s"))}
    stub = programs["stub"]["words"]
    targets = [0x002, 0x004, 0x008, 0x010, 0x020, 0x040, 0x080, 0x100, 0x200, 0x3FE, 0x3F9]
    programs["paths"]["targets"] = [
        [address, assemble("ldi r3, %d\nret" % (n + 1)).words] for n, address in enumerate(targets)]
    assert programs["paths"]["targets"][0][1][1] == stub[1]
    del programs["stub"]
    loop = compile_file(HERE / "programs" / "loop.v", prove=True).words
    outputs = {"events": efpga.from_pins({8: 0, 9: 1}),                 # ev0 ev1
               "receive": efpga.from_pins({4: 0, 5: 1, 12: 2})}         # rx_bit rx_valid rx_cut
    tests = muxes.design()
    result = {"programs": programs, "loop": list(loop), "outputs": outputs, "decoders": efpga.decoders(),
              "muxes": tests}
    text = json.dumps(result, separators=(",", ":"), sort_keys=True)
    (HERE / "programs.json").write_text(text + "\n")
    print("programs.json: %d bytes, %d programs" % (len(text), len(programs)))
    print("multiplexers of the elements: %d states of the line unit, %d configurations, %d steps" %
          (len(tests["elements"]), sum(len(x["tests"]) for x in tests["elements"]),
           sum(len(steps) for x in tests["elements"] for _, steps in x["tests"])))
    states = tests["controls"]["states"]
    print("multiplexers of the controls: %d states, %d values of CFG word 38, %d numbers applied" %
          (len(states), sum(len(x["tests"]) for x in states),
           sum(len(steps) for x in states for _, _, steps in x["tests"])))


if __name__ == "__main__":
    main()
