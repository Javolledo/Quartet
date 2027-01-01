"""UART without the eFPGA: receivers and a transmitter for 8 data bits, no parity, 1 stop bit, written for one rate.

A thread looks at a pin every four clocks, so it knows the place of the start edge only to four clocks. What follows is a list
of instructions in fixed places after that look. `weave` puts the looks where they have to be, and the rest of the work between
them. Words of the page as in examples/uart.
"""
from math import ceil, floor

GOOD, TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, LOST = 5, 0, 1, 2, 3, 4
RING, SIZE = 128, 128
SLOW, FAST = 1 / (0.975 * 0.9998), 1 / (1.023 * 1.0002)     # length of a bit of the other end, V.14, and both crystals


def weave(fixed, work, length):
    """Lines of a program of `length` instructions: those of `fixed` in their places, and `work` in order in the others."""
    work, lines = list(work), []
    for slot in range(length):
        lines.append(fixed[slot] if slot in fixed else work.pop(0) if work else "nop")
    if work:
        raise ValueError(f"{len(work)} instructions do not fit: {work}")
    return lines


def looks(clocks, bits=9):
    """Instruction after the one that saw the start edge in which to look at each bit, and if all of them are safe.

    The edge came 0 to 4 clocks before that look. So a look n instructions later falls 4n to 4n + 4 clocks after the edge, and
    the whole of this has to be inside the bit, for the slowest and the fastest sender."""
    result, safe = [], True
    for bit in range(1, bits + 1):
        first, last = bit * clocks * SLOW / 4, (bit + 1) * clocks * FAST / 4 - 1
        slot = ceil(first)
        safe &= slot <= last
        result.append(slot if slot <= last else max(floor((first + last) / 2 + .5), result[-1] + 1 if result else 1))
    return result, safe


def receiver(clocks):
    """Case 1. One thread. Registers: r2 place in the ring, r3 RING, r4 bit 15: every stop bit was high, r5 RX_HEAD."""
    at, _ = looks(clocks)
    stop = at[8]
    fixed = {slot: "in RX" for slot in at[:8]}
    fixed[0] = "waitp RX, 0             ; the start edge"
    end = [slot for slot in range(at[7] + 1, stop)]
    if len(end) < 2:
        raise ValueError("no time to store the byte between its last bit and the stop bit")
    fixed[end[0]] = "st isr, [r2]            ; the byte is in the high half"
    fixed[end[1]] = "st r5, [RX_HEAD]"
    fixed[stop] = "in RX                   ; the stop bit: looked at in the next frame"
    free = [slot for slot in range(1, stop) if slot not in fixed]
    turn = free[8]                                          # the loop closes here, because after the stop bit there is no time
    fixed[turn] = "jmp loop"
    full = free[7]
    fixed[full] = "bz full"
    work = ["and r4, isr             ; the last frame, before its bits move", "st r4, [GOOD]", "own r2, r5", "or r2, r3",
            "ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1", "addi r5, 1"]
    lines = weave(fixed, work, stop + 1)
    rest = stop - full - 1                                  # places between `bz full` and the stop bit
    turns = rest - 5
    wait = [f"ldi r1, {turns}", "self: djnz r1, self"] if turns > 0 else []
    return "\n".join([
        ".pin RX, ui3", f".equ GOOD, {GOOD}", ".equ RX_HEAD, 2", ".equ RX_TAIL, 3", ".equ LOST, 4",
        f"ldi r3, {RING}", "li r4, 0xFFFF", "mov isr, r4", "ld r5, [RX_HEAD]", "waitp RX, 1", "jmp start",
        "loop:", *lines[turn + 1:stop], "stop:", lines[stop], "start:", *lines[:turn + 1],
        "full: ld r1, [LOST]", "addi r1, 1", "st r1, [LOST]", *wait, "jmp stop"])


def transmitter(clocks):
    """Case 1. One thread, one bit every `clocks`, a multiple of 4. No gap between two bytes if the host is in time.

    osr has the frame that is on the wire, r5 how many were taken. A word of the ring: start bit, data, stop bit."""
    step = clocks // 4
    fixed = {bit * step: "out TX" for bit in range(9)}
    fixed[9 * step] = "hi TX                   ; the stop bit"
    work = ["ld r4, [TX_HEAD]", "cmp r5, r4", "bz last", "own r2, r5", "or r2, r3", "addi r5, 1", "st r5, [TX_TAIL]"]
    lines = weave({**fixed, 9 * step - 1: "ld osr, [r2]", 10 * step - 1: "jmp loop"}, work, 10 * step)
    after = lines.index("bz last") + 1
    last = [fixed.get(slot, "nop") for slot in range(after, 10 * step - 1)]
    return "\n".join([
        ".pin TX, uio0", ".equ TX_HEAD, 0", ".equ TX_TAIL, 1", "hi TX", f"ldi r3, {RING}", "ld r5, [TX_TAIL]",
        "idle: ld r4, [TX_HEAD]", "cmp r5, r4", "bz idle", "own r2, r5", "or r2, r3", "addi r5, 1", "st r5, [TX_TAIL]",
        "ld osr, [r2]", "loop:", *lines, "last:", *last, "jmp idle"])


def wires(clocks):
    """Case 2, with the eFPGA as wires: see uart_wires.v. The line unit takes the eight bits, at a distance from the edge that
    has steps of one clock, and the thread says where the frame starts. DIV and MID come from `settings`.

    r4 bit 0: every stop bit was high. The unit has it in RXS until eight more bits come, so after a pause it is not seen."""
    stored = ceil((8 * clocks + settings(clocks)[1] + 11 - clocks) / 4)          # the word is there, without a wait for its flag
    fixed = {0: "waitp RX, 0             ; the start edge",
             1: "st osr, LU.TXC           ; the bit timer and the count of bits stay at 0", 2: "st r0, LU.TXC            ; and go",
             stored: "ld r1, LU.RXD", stored + 1: "st r1, [r2]", stored + 2: "st r5, [RX_HEAD]"}
    length = max(stored + 3, ceil(9 * clocks * SLOW / 4))        # the next look for an edge is after the eighth bit
    fixed[3] = "ld r1, LU.RXS            ; bit 0: the stop bit of the last frame, or a later one if eight more bits have come"
    work = ["teste LU.RXF, get", "shr r7, r7", "or r1, r7", "and r4, r1", "st r4, [GOOD]",
            "ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1", "bz full",
            "own r2, r5", "or r2, r3", "addi r5, 1", "jmp loop"]
    lines = weave(fixed, work, length)
    turn, full = lines.index("jmp loop") + 1, lines.index("bz full")
    return "\n".join([
        ".pin RX, ui3", f".equ GOOD, {GOOD}", ".equ RX_HEAD, 2", ".equ RX_TAIL, 3", ".equ LOST, 4", ".equ HOLD, 0x17",
        ".equ GO, 0x07", f"ldi r3, {RING}", "ldi r4, 1", "ldi osr, HOLD", "ldi r0, GO", "ld r5, [RX_HEAD]", "waitp RX, 1",
        "jmp start", "loop:", *lines[turn:], "start:", *lines[:turn],
        "full: ld r1, [LOST]", "addi r1, 1", "st r1, [LOST]", f"ldi r1, {length - full - 6}", "self: djnz r1, self", "jmp start"])


def settings(clocks, bits=9):
    """DIV and MID for `wires`, and if every look of the line unit is safe. It looks `place` to `place` + 4 clocks after the
    start of a bit, the same for all bits, and `place` is a whole number of clocks."""
    lowest = max(bit * clocks * (SLOW - 1) for bit in range(1, bits + 1))
    highest = min((bit + 1) * clocks * FAST - bit * clocks for bit in range(1, bits + 1)) - 4
    place = ceil(lowest)
    return clocks, max(place + clocks - 10, 0), place <= highest


def wires_transmitter():
    """Case 2, with the eFPGA as wires. The words of the ring are the opposite of the frame, so that the unit idles high."""
    return "\n".join([
        ".equ TX_HEAD, 0", ".equ TX_TAIL, 1", f"ldi r3, {RING}", "ld r5, [TX_TAIL]",
        "loop: ld r4, [TX_HEAD]", "cmp r5, r4", "bz loop", "own r2, r5", "or r2, r3", "ld r1, [r2]", "st r1, LU.TXD",
        "addi r5, 1", "st r5, [TX_TAIL]", "waite LU.TXE", "jmp loop"])
