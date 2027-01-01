"""Makes programs.json, what the self-test loads: the programs of programs/*.s, the line unit of programs/loop.v
and the configurations of efpga.py. Needs CPython, the tools in sw/ and Yosys; the board needs only the result.

    python sw/demo_board/build.py
"""
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import efpga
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


def efpga_tests(decoders):
    """(random tests with their expected lines, fixed tests by name, mask of the stuck bits that the self-test
    shows)."""
    covered = efpga.shown_by_hand(decoders)
    fixed = {
        "events": {8: 0, 9: 1},         # ev0 ev1
        "receive": {4: 0, 5: 1, 12: 2},  # rx_bit rx_valid rx_cut
    }
    configs = {}
    for name, wanted in fixed.items():
        configs[name] = efpga.from_pins(wanted)
        static = {"txbit": 0, "crc_msb": 0, "hunt": 0, "last": 0}
        episodes = [[(pins, 0)] for pins in range(8)]
        for _, shown in filter(None, efpga.Test(configs[name], static, episodes, tuple(wanted)).run()):
            covered |= shown
    chosen, covered = efpga.choose(random.Random(1), candidates=220, most=24, covered=covered)
    return chosen, configs, covered


def packed(test, expected):
    """Steps as numbers: 0x1000 FABEN goes up anew, 11:8 pins, 7:4 tag, 3:0 lines."""
    steps = []
    for episode, values in zip(test.episodes, expected):
        for n, ((pins, tag), value) in enumerate(zip(episode, values)):
            steps.append((0 if n else 0x1000) | pins << 8 | tag << 4 | value)
    entry = dict(test.static)
    entry["cfg"] = test.words
    entry["steps"] = steps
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
    decoders = efpga.decoders()
    chosen, configs, covered = efpga_tests(decoders)
    result = {"programs": programs, "loop": list(loop), "efpga": [packed(t, e) for t, e in chosen],
              "outputs": configs, "decoders": decoders}
    text = json.dumps(result, separators=(",", ":"), sort_keys=True)
    (HERE / "programs.json").write_text(text + "\n")
    missed = [fault for m, fault in enumerate(efpga.STUCK) if not covered >> m & 1]
    print("programs.json: %d bytes, %d programs" % (len(text), len(programs)))
    print("eFPGA: %d random configurations, %d steps each cluster unit; %d of %d stuck bits change what the self-test "
          "reads, by the model of efpga.py (tests/cover.py measures it)" %
          (len(chosen), sum(len(x["steps"]) for x in result["efpga"]), len(efpga.STUCK) - len(missed),
           len(efpga.STUCK)))
    for fault in missed:
        print("not shown: bit %d.%d stuck at %d" % fault)


if __name__ == "__main__":
    main()
