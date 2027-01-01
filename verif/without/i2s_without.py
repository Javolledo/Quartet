"""I2S receivers (24 bits in slots of 32 clocks) without the eFPGA. A frame is four words of the ring, as in examples/i2s.

WS and SD change when SCK falls, and WS one clock of SCK before the first bit. So bit i is on the wire from i + 1 to i + 2
clocks of SCK after the edge of WS, and that edge starts each half of a frame.
"""
from math import ceil, floor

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
    """Case 1 for any clock of SCK below the highest one: it waits for both edges of each bit."""
    lines = []
    for half in (0, 1):
        lines += [f"waitp WS, {half}"]
        for bit in range(BITS):
            lines += ["waitp SCK, 1", "waitp SCK, 0", "in SD, msb"]
            if bit in (15, 23):
                lines += [f"st isr, [r2+{2 * half + bit // 16}]"]
    return "\n".join([NAMES, f"ldi r3, {RING}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3", "waitp WS, 1", "loop:", *lines,
                      "addi r5, 4", *PUBLISH, "jmp loop",
                      *FULL, "waitp WS, 0", "waitp WS, 1", "jmp again", "again: ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1",
                      "bz full", "jmp loop"])


def start(clocks):
    """For `wires`: the instruction after the edge of WS that starts the receiver, and how many bits have passed by then.

    From the clock that samples WS to that of the last rising edge of SCK that does not count there are 4 * slot clocks at most,
    and to the first one that counts 4 * slot + 4 at least. SCK is high from 35 % to 65 % of the time."""
    for slot in range(1, 60):
        for passed in range(1, 15):
            if 4 * slot >= (passed - .35) * clocks + MARGIN and 4 * slot + 4 <= (passed + .35) * clocks - MARGIN:
                return slot, passed - 1
    return 2, 1


def wires(clocks, rxen):
    """Case 2, with the eFPGA as wires: see i2s_wires.v. The line unit takes a bit at each rising edge of SCK, and the thread
    only starts it at the right bit and moves the words. `rxen`: CTRL for words of 16 bits."""
    slot, passed = start(clocks)
    first = rxen & ~0xF00 | (15 - passed) << 8
    return "\n".join([NAMES, f"ldi r3, {RING}", "ld r5, [RX_HEAD]", "own r2, r5", "or r2, r3", f"li r0, {first}", f"li r4, {rxen}",
                      "waitp WS, 1", "waitp WS, 0", *["nop"] * (slot - 1), "st r0, LU.CTRL",
                      *["nop"] * ceil(1.5 * clocks / 4), "st r4, LU.CTRL",
                      *["waite LU.RXF", "ld r1, LU.RXD           ; the first frame is not complete"] * 4,
                      "loop:", *(line for k in range(4) for line in ("waite LU.RXF", "ld r1, LU.RXD", f"st r1, [r2+{k}]")),
                      "addi r5, 4", *PUBLISH, "jmp loop",
                      *FULL, *["waite LU.RXF", "ld r1, LU.RXD"] * 4, "ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1", "bz full", "jmp loop"])
