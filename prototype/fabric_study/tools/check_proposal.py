#!/usr/bin/env python3
"""Builds the tables and the positions again from the text of PROPOSAL.md, without the code of structure.py, and compares both.
With a folder, it writes there structure_N.vh for each size.

Usage: check_proposal.py [folder]
"""
import sys

import explore
import structure

TAPS16 = (0, 1, 3, 5, 9, 10, 12)
GROUPS = ((0, 1, 17, 18), (4, 5, 6, 7), (8, 9, 13, 14), (2, 3, 15, 16))


def inputs(n, e, i):
    t_list = [19 + n + b for b in range(5)] + [10, 11, 12] + [19 + x for x in range(n)]
    d, out = e // 4, []
    for h in range(4):
        out += [GROUPS[h][p] for p in sorted({(i - h * d) % 4, (i - h * d - 1) % 4})]
    out += [s for t, s in enumerate(t_list) if (t + e) % 4 == i]
    a = [s for t, s in enumerate(t_list) if (t + e) % 4 == (i + 2) % 4]
    s = 16 - len(out)
    return out + [a[(d * s + m) % len(a)] for m in range(s)]


def positions(n):
    marks = 1 if n <= 16 else 2                     # words of COMB, and of CE
    word = 2 * n + 2 * marks
    return {"element": [32 * e for e in range(n)], "comb": 32 * n, "ce": 32 * n + 16 * marks, "out": [16 * word + 4 * j for j in range(13)],
            "cnt": [16 * (word + 3) + 4], "ctl": [16 * (word + 4) + 5 * c for c in range(3)], "words": word + 5}


def main():
    for n in (12, 14, 16, 18, 20):
        st = structure.parse(explore.around(n=n, first=n // 2))
        assert st.crossbar == [[inputs(n, e, i) for i in range(4)] for e in range(n)], f"{n}: inputs of the elements"
        assert st.layout == positions(n), f"{n}: positions of the fields"
        assert st.control_sources == [[*head, *range(19, 30)] for head in ((5, 7, 8, 9), (0, 4, 7, 17), (5, 7, 8, 9))], f"{n}: controls"
        if n == 16:
            assert st.taps == [sorted((j + a) % 16 for a in TAPS16) for j in range(13)], "outputs"
        if len(sys.argv) > 1:
            with open(f"{sys.argv[1]}/structure_{n}.vh", "w") as out:
                out.write(f"// eFPGA of {n} LUTs, made by tools/check_proposal.py. The rules are in PROPOSAL.md\n" + st.header())
    print("  tables and positions of 12, 14, 16, 18 and 20 LUTs are the ones of the text")


if __name__ == "__main__":
    main()
