"""10BASE-T receivers without the eFPGA. The words go to a ring, the first bit of the wire in bit 0, and the host finds the end
of the frame with its CRC. A bit changes in its middle: its second half has its value, and the first half the opposite.
"""
from math import ceil

from uart_without import RING, RX_HEAD, weave

FRAMES, END = 6, 7                      # words of the page: how many frames, and RX_HEAD at the end of the last one
OFF = 210e-6                            # both clocks, 100 ppm each
NAMES = f".pin RX, ui3\n.equ RX_HEAD, {RX_HEAD}\n.equ FRAMES, {FRAMES}\n.equ END, {END}"
PUBLISH = ["addi r5, 1", "st r5, [RX_HEAD]", "own r2, r5", "or r2, r3"]
CLOSE = ["st r5, [END]", "ld r1, [FRAMES]", "addi r1, 1", "st r1, [FRAMES]"]


def schedule(clocks):
    """Case 1: for each of the 15 bits after an edge in the middle of a bit, the instruction that looks at it, then the one that
    looks at the first half of the 16th, and the margin in clocks that is left for the jitter of 8 ns at both edges."""
    def place(first, last):                                 # the one in the middle, where 4n to 4n + 4 fits best
        slot = round((first + last - 4) / 8)
        return slot, min(4 * slot - first, last - 4 * slot - 4)
    looks = [place(k * clocks, (k + .5) * clocks) for k in range(1, 16)]
    before = ceil((15.5 * clocks + .48) / 4)
    margin = min([m for _, m in looks] + [4 * before - 15.5 * clocks, 16 * clocks - 4 * before - 8, clocks / 2 - 8])
    return [slot for slot, _ in looks], before, margin - 16 * clocks * OFF


def thread(clocks):
    """Case 1. Once in 16 bits the thread looks at the first half of a bit, which tells the direction of the edge in its middle,
    and waits for that edge. The start pattern ends with two ones: the only time in it that the wire is high for half a bit."""
    at, before, _ = schedule(clocks)
    deadline = ceil(16 * clocks + 12 - 4 * (before - 1))
    fixed = {slot: "in RX" for slot in at}
    fixed |= {before - 1: "sync r4", before: "tstp RX, 1", before + 1: "bz rise"}
    store = ["st isr, [r2]", *PUBLISH]
    free = [slot for slot in range(at[0] + 1, before - 1) if slot not in fixed]
    main = dict(fixed) | {3: "bz end"} | dict(zip(free, store))
    if free[0] > at[1]:
        raise ValueError("no time to store a word between two bits")
    first = {slot: line for slot, line in fixed.items() if slot != at[0]}
    fall = ["waitp RX, 0, to", "in RX", "jmp body"]
    return "\n".join([
        NAMES, f"ldi r3, {RING}", f"ldi r4, {deadline}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3",
        "hunt: waitp RX, 0", "waitp RX, 1             ; the middle of a one", "nop", "nop", "tstp RX, 1", "bz start", "jmp hunt",
        "start:", *weave(first, [], before + 2)[5:], *fall,
        "body:", *weave(main, [], before + 2)[3:],
        *fall, "rise: waitp RX, 1, to", "in RX", "jmp body",
        "end: in RX", "st isr, [r2]", *PUBLISH, *CLOSE, "jmp hunt"])


# Case 2 at 10 Mbit/s: six clocks for a bit, and both line units of the cluster with the eFPGA as wires (uart_wires.v).
#
# The other unit takes a sample in every clock, and its last 16 are in LUX.RXD. The thread runs in turns of 48 or 96 clocks, so
# in every turn it finds the samples in the same place against the bit timer of its own unit, which never stops. There is an
# edge in the middle of every bit. State j: the last one was between the samples j and j + 1. If it is one place later or
# earlier in this turn, the thread moves MID with it. So the unit samples each bit 1 to 2 clocks after the edge.
DIV, TABLE, WAITING, FRAME = 6, 64, 12, 24
STATES = range(1, 7)


class Turn:
    """Lines of a program with the number of the instruction in its turn, so that every way through it lasts the same."""

    def __init__(self):
        self.lines = []

    def piece(self, label, slot, *lines, until=None, jump=None):
        """Lines from `slot` on. With `until`: as many nop as needed, and the jump in that instruction."""
        lines = list(lines)
        if jump:
            room = until - slot - len(lines)
            if room < 0:
                raise ValueError(f"{label} is {-room} instructions too long")
            lines += ["nop"] * room + [f"jmp {jump}"]
        self.lines += [f"{label}:", *lines]


def good_moment(slot, old, new, first):
    """If a write of MID in this instruction of a turn neither repeats nor loses a bit. `first`: the bit timer at slot 0."""
    seen = (first + 4 * slot + 1) % DIV
    return 1 + (seen - 1 - old) % DIV + (new - seen) % DIV == DIV + (1 if (new - old) % DIV == 1 else -1)


def wires():
    """The program, its table of places and the first values of the registers come from `wires_board`."""
    setup = [NAMES, f"ldi r3, {RING}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3", "ld osr, [8]             ; CTRL with the receiver off",
             "ld isr, [9]             ; and on", "ld r0, [10]", "ldi r1, 6"]
    go = ["st r1, LU.DIV            ; the bit timer starts here", "st isr, LU.CTRL", "st r0, LUX.CTRL          ; and the samples here"]
    lead = 9                                                # instructions from the write of DIV to the first turn
    start = 4 * lead
    words = (start - 4 * 2 - 2) // 16 - 1                   # the sample 0 of the word that the first turn finds
    sample = 4 * 2 + 2 + 16 * words
    timer = lambda clock: (clock - 1) % DIV                 # noqa: E731
    first = timer(start)
    mid = {j: timer(sample + j + 2) for j in STATES}
    near = lambda j, step: (j - 1 + step) % DIV + 1         # noqa: E731
    c = Turn()
    c.lines += [*setup, *go, *["nop"] * (lead - 3 - 1), "jmp idle"]
    look = ["ld r1, LUX.RXD", "shr r4, r1", "xor r4, r1              ; a one for each edge"]
    bit = lambda j, step: 1 << j + step                     # noqa: E731
    store = ["ld r0, LU.RXD", "st r0, [r2]", *PUBLISH]
    for j in STATES:
        moment = next(slot for slot in (16, 17, 18)
                      if all(good_moment(slot, mid[near(j, -step)], mid[j], first) for step in (1, -1)))
        c.piece(f"frame{j}", 0, *look, f"tsti r4, {bit(j, 0)}", f"bnz frame{j}_same", f"tsti r4, {bit(j, 1)}",
                f"bnz frame{near(j, 1)}_7", f"tsti r4, {bit(j, -1)}", f"bnz frame{near(j, -1)}_9", "jmp end")
        c.piece(f"frame{j}_same", 5, "nop", "nop")
        c.piece(f"frame{j}_7", 7, "nop", "nop")
        c.piece(f"frame{j}_9", 9, f"ldi r1, {mid[j]}", *store, *["nop"] * (moment - 16), "st r1, LU.MID", until=FRAME - 1,
                jump=f"frame{j}")
    c.piece("end", 10, *store, "ldi r1, 4", "pause: djnz r1, pause", *["nop"] * 13)          # up to slot 34 of two turns
    c.piece("last", 34, *store, *CLOSE, "st osr, LU.CTRL", "st isr, LU.CTRL", until=2 * FRAME - 1, jump="idle")
    c.piece("idle", 0, *look, "bz quiet", "andi r4, 63", f"addi r4, {TABLE}", "ld r0, [r4]", "jr r0")
    c.piece("quiet", 4, until=WAITING - 1, jump="idle")
    c.piece("none", 8, until=WAITING - 1, jump="idle")
    for j in STATES:                                        # 80 bits drift 0.1 clocks, so nobody follows the edges here
        c.piece(f"wait{j}", 0, "bdue lost", *["nop"] * 4, "teste LU.RXF", f"bnz frame{j}_7", until=WAITING - 1, jump=f"wait{j}")
    c.piece("lost", 1, "st osr, LU.CTRL", "st isr, LU.CTRL", until=WAITING - 1, jump="idle")
    for j in STATES:
        c.piece(f"found{j}", 8, f"ldi r1, {mid[j]}", "st r1, LU.MID", "st osr, LU.CTRL         ; the bits of before are not in order",
                "teste LU.RXF            ; an old word does not count",
                "st isr, LU.CTRL", "ldi r1, 0xBC", "ldih r1, 2              ; 700 clocks", "sync r1", until=2 * WAITING - 1, jump=f"wait{j}")
    return "\n".join(c.lines)


def wires_board(board, program):
    """Both line units, and the table: from the edges between the first samples to the place of the program."""
    from quartet import isa
    from rivals import HERE
    state = lambda mask: next((j for j in STATES if (mask | (mask & 1) << 6) >> j & 1), 0)    # noqa: E731
    table = [program.names[f"found{state(mask)}" if mask else "none"]["value"] for mask in range(64)]
    off = isa.CTRL_FABEN | isa.CTRL_HUNT | 15 << isa.CTRL_RXNB_SHIFT
    on = off | isa.CTRL_RXEN
    board.thread(0, program, data={word: 0 for word in range(8)} | {8: off, 9: on, 10: on & ~isa.CTRL_HUNT}
                 | {TABLE + k: place for k, place in enumerate(table)})
    pins = 0xFFF0 | isa.READ_PINS.index("ui3")
    board.line_unit(0, fabric=HERE / "uart_wires.v", ctrl=off, div=DIV, mid=0, sync=0xD5, psel=pins)
    board.line_unit(1, fabric=HERE / "uart_wires.v", ctrl=off & ~isa.CTRL_HUNT, div=1, mid=0, psel=pins)
