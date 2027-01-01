"""I2S receivers (24 bits in slots of 32 clocks) without the logic of the eFPGA, and one with it. A frame is four words of the ring, as in examples/i2s.

WS and SD change when SCK falls, and WS one clock of SCK before the first bit. So bit i is on the wire from i + 1 to i + 2
clocks of SCK after the edge of WS, and that edge starts each half of a frame.
"""
from math import ceil, floor

from quartet import isa
from uart_without import LOST, RING, RX_HEAD, weave

OFF = 2200e-6                           # both clocks: 2000 ppm of SCK, 100 of the chip, and a little
MARGIN = .1                             # clocks for the jitter
BITS, SLOT = 24, 32
NAMES = f".pin SCK, ui3\n.pin WS, ui4\n.pin SD, ui5\n.equ RX_HEAD, {RX_HEAD}\n.equ RX_TAIL, 3\n.equ LOST, {LOST}"
PUBLISH = ["st r5, [RX_HEAD]", "own r2, r5", "or r2, r3", "ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1", "bz full"]
FULL = ["full: ld r1, [LOST]", "addi r1, 1", "st r1, [LOST]"]


def looks(clocks):
    """Instruction after the one that saw WS in which to look at each bit, and if all of them are safe (see uart.looks)."""
    result, safe = [], True
    for bit in range(BITS):
        first = (bit + 1) * clocks * (1 + OFF) + MARGIN
        last = (bit + 2) * clocks * (1 - OFF) - 4 - MARGIN
        slot = ceil(first / 4)
        safe &= 4 * slot <= last
        result.append(max(slot if 4 * slot <= last else floor((first + last) / 8 + .5), result[-1] + 1 if result else 1))
    return result, safe


def one_rate(clocks):
    """Case 1 for one rate of SCK, `clocks` of the chip, which may be a fraction. It never looks at SCK."""
    at, _ = looks(clocks)
    lines = []
    for half in (0, 1):
        fixed = {slot: "in SD, msb" for slot in at}
        fixed[0] = f"waitp WS, {half}"
        for bit, word in ((15, 0), (23, 1)):
            place = at[bit] + 1
            if place in fixed:
                raise ValueError("no time to store a word between two bits")
            fixed[place] = f"st isr, [r2+{2 * half + word}]"
        work = ["addi r5, 4", *PUBLISH, "jmp loop"]
        length = at[23] + 2
        lines += weave(fixed, [], length)
        if half:
            lines += work
    room = floor((SLOT * clocks * (1 - OFF) - 4) / 4)
    if at[23] + 2 + 9 > room:
        raise ValueError("no time to close a frame")
    return "\n".join([NAMES, f"ldi r3, {RING}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3", "waitp WS, 1", "loop:", *lines,
                      *FULL, "waitp WS, 0", "waitp WS, 1", "jmp again", "again: ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1",
                      "bz full", "jmp loop"])


def any_rate():
    """Case 1 for any clock of SCK below the highest one: it waits for both edges of each bit. It stores a word only after it has
    seen SCK high, where there is time: behind that edge it has until SCK falls, and the next look is for the falling edge."""
    lines = []
    for half in (0, 1):
        lines += [f"waitp WS, {half}"]
        for bit in range(BITS):
            store = [f"st isr, [r2+{2 * half}]"] if bit == 16 else []
            lines += ["waitp SCK, 1", *store, "waitp SCK, 0", "in SD, msb"]
        lines += [f"st isr, [r2+{2 * half + 1}]"]
    return "\n".join([NAMES, f"ldi r3, {RING}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3", "waitp WS, 1", "loop:", *lines,
                      "addi r5, 4", *PUBLISH, "jmp loop",
                      *FULL, "waitp WS, 0", "waitp WS, 1", "jmp again", "again: ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1",
                      "bz full", "jmp loop"])


CTRL = isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
SCK, WS, SD = (isa.READ_PINS.index(name) for name in ("ui3", "ui4", "ui5"))


def words(start, third=(), fourth=()):
    """The line unit has the bits, and the thread moves the words: four for a frame, the first one after `start`. `third` and
    `fourth`: what to do after those words."""
    def frame(keep):
        return [line for k in range(4) for line in ("waite LU.RXF", "ld r1, LU.RXD", *[f"st r1, [r2+{k}]"] * keep,
                                                    *{2: third, 3: fourth}.get(k, ()))]
    return "\n".join([NAMES, f"ldi r3, {RING}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3", *start, "loop:", *frame(True),
                      "addi r5, 4", *PUBLISH, "jmp loop",
                      *FULL, *frame(False), "ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1", "bz full", "jmp loop"])


def wires():
    """Case 2, with the eFPGA as wires (i2s_wires.v), for any clock of SCK. The unit looks for its start pattern, seven ones and a
    zero, and the bits that it gets are first those of WS. So its words start right after the edge of WS. In the first frame the
    thread gives it SD instead of WS, and drops that frame. Nobody looks at WS again."""
    return words([f"li r0, {0xFF00 | SCK << 4 | SD}", "waite LU.RXF", "ld r1, LU.RXD", "st r0, LU.PSEL", *["waite LU.RXF", "ld r1, LU.RXD"] * 3])


def logic():
    """Case 3, with logic (i2s_logic.v), for any clock of SCK. EV0 says that a left half begins: right after the fourth word, and
    not before. If not, the thread does not keep the frame and waits for the next one."""
    return words(["start: waite LU.RXF | LU.EV0, get", "ld r1, LU.RXD            ; what came before", "tsti r7, 4              ; EV0",
                  "bz start"],
                 ["teste LU.EV0", "bnz start"], ["teste LU.EV0", "bz start"])


def line_unit(board, case, folder):
    """Case 2 starts with WS in the place of SD."""
    if case == "wires":
        board.line_unit(0, fabric=folder / "i2s_wires.v", ctrl=CTRL | isa.CTRL_HUNT, div=0, mid=1, sync=0xFE, psel=0xFF00 | SCK << 4 | WS)
    else:
        board.line_unit(0, fabric=folder / "i2s_logic.v", ctrl=CTRL, psel=0xF000 | SD << 8 | WS << 4 | SCK)
