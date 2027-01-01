"""UART without the logic of the eFPGA, and one receiver with it. 8 data bits, no parity, 1 stop bit, for a known rate.

A thread looks at a pin every four clocks, so it knows the place of the start edge only to four clocks. What follows is a list
of instructions in fixed places after that look. `weave` puts the looks where they have to be, and the rest of the work between
them. Words of the page as in examples/uart.
"""
from math import ceil, floor

from spare import STEP

GOOD, TX_HEAD, TX_TAIL, RX_HEAD, RX_TAIL, LOST = 5, 0, 1, 2, 3, 4
RING = 128                              # first word of the ring, and how many it has
SLOW, FAST = 1 / (0.975 * 0.9998), 1 / (1.023 * 1.0002)     # length of a bit of the other end, V.14, and both crystals
NAMES = "\n".join([".pin RX, ui3", f".equ GOOD, {GOOD}", ".equ RX_HEAD, 2", ".equ RX_TAIL, 3", ".equ LOST, 4"])
ROOM = ["ld r1, [RX_TAIL]", "add r1, r3", "cmp r5, r1", "bz full"]
NEXT = ["own r2, r5", "or r2, r3", "addi r5, 1", "st r5, [RX_HEAD]"]


def weave(fixed, work, length):
    """Lines of a program of `length` instructions: those of `fixed` in their places, and `work` in order in the others."""
    work, lines = list(work), []
    for slot in range(length):
        lines.append(fixed[slot] if slot in fixed else work.pop(0) if work else "nop")
    if work:
        raise ValueError(f"{len(work)} instructions do not fit: {work}")
    return lines


def looks(clocks, bits=8):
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


def turn(clocks):
    """Instructions from the look at a start edge to the first look for the next one, which the fastest sender has not sent yet."""
    return floor(10 * clocks * FAST / 4)


def lost(places, back):
    """The ring is full: counts the byte and is at `back` after `places` instructions."""
    return ["full: ld r1, [LOST]", "addi r1, 1", "st r1, [LOST]", f"ldi r1, {places - 5}", "self: djnz r1, self", f"jmp {back}"]


def receiver(clocks):
    """Case 1. One thread. Registers: r2 place in the ring, r3 RING, r4 bit 15: every stop bit was high, r5 RX_HEAD.

    Fast, because no single look has to hit the stop bit. The last look of a turn may come before the stop bit of a slow sender.
    The next instruction waits for a low level. If it had to wait, the line was high and the stop bit was right. Only if it did
    not wait does the look count. The deadline of the thread tells the two cases apart. What is lost: if the stop bit of a fast
    sender is low and the line is high right after it, the thread may not see the fault.

    RX_HEAD moves up to five instructions before the byte is in the ring. The host needs 96 clocks to ask for it."""
    at, _ = looks(clocks)
    length = turn(clocks)
    stop, merge = length - 1, at[0] + 1
    if at[7] + 2 > stop:
        raise ValueError("no time to store the byte")
    sure = 4 * stop >= 9 * clocks * SLOW                    # slower: the last look is always in the stop bit
    first = {slot: "in RX" for slot in at}
    fixed = {**first, 0: "waitp RX, 0             ; the start edge", 1: "nop" if sure else "bdue waited", 2: "and r4, isr",
             **{slot: "nop" for slot in range(3, merge) if slot not in first}, merge: "st r4, [GOOD]", at[7] + 1: "st isr, [r2]            ; the byte is in the high half", stop: "in RX"}
    lines = weave(fixed, ["sync r0", *ROOM, "jmp loop", *NEXT], length)
    lines[merge + 1] = "on: " + lines[merge + 1]
    sync = next(slot for slot, line in enumerate(lines) if line.endswith("sync r0"))
    close, full = lines.index("jmp loop") + 1, lines.index("bz full")
    return "\n".join([
        NAMES, f"ldi r0, {4 * (length + 1 - sync) + 2}      ; due at `bdue` only if the wait took a turn",
        f"ldi r3, {RING}", "li r4, 0xFFFF", "st r4, [GOOD]", "mov isr, r4", "ld r5, [RX_HEAD]", "waitp RX, 1", "jmp start",
        "loop:", *lines[close:stop], "stop:", lines[stop], "start:", *lines[:close],
        "waited:", *weave(first, [], merge)[2:], "jmp on", *lost(stop - full - 1, "stop")])


def transmitter(clocks):
    """Case 1. One thread, one bit every `clocks`, a multiple of 4 from 8 on. No gap between two bytes of those that the host has given
    together. osr has the frame that is on the wire, r5 how many were taken, r4 how many of them are left. A word of the ring: start
    bit, data, stop bit."""
    step = clocks // 4
    fixed = {bit * step: "out TX" for bit in range(9)} | {9 * step: "hi TX                   ; the stop bit"}
    take = ["own r2, r5", "or r2, r3", "addi r5, 1", "st r5, [TX_TAIL]"]
    more = weave({**fixed, 9 * step - 1: "ld osr, [r2]", 10 * step - 1: "djnz r4, more"}, take, 10 * step)
    return "\n".join([
        ".pin TX, uio0", ".equ TX_HEAD, 0", ".equ TX_TAIL, 1", "hi TX", f"ldi r3, {RING}", "ld r5, [TX_TAIL]",
        "idle: ld r4, [TX_HEAD]", "sub r4, r5", "bz idle", *take[:2], "ld osr, [r2]", *take[2:], "djnz r4, more", "jmp last",
        "more:", *more, "last:", *weave({**fixed, 10 * step - 1: "jmp idle"}, [], 10 * step)])


def wires(clocks):
    """Case 2, with the eFPGA as wires: see uart_wires.v. The line unit takes the eight bits and the stop bit, at a distance from
    the edge that has steps of one clock, and the thread says where the frame starts. DIV and MID come from `settings`.

    r4 bit 8: every stop bit was high. The thread sees it in the next frame, if that comes before the unit has nine more bits. After
    a longer pause, which the deadline tells, RXD has something else, and the stop bit is not looked at."""
    _, mid, _ = settings(clocks)
    length = turn(clocks)
    first = 10 + mid                                        # clocks from the look at the start edge to the first sample
    stored = ceil((first + 7 * clocks + 1) / 4)             # the eighth bit is in the shift register
    fixed = {0: "waitp RX, 0             ; the start edge",
             1: "st osr, LU.TXC           ; the bit timer and the count of bits stay at 0", 2: "st isr, LU.TXC           ; and go",
             3: "bdue paused", 4: "ld r1, LU.RXD            ; the last frame", 5: "and r4, r1", 6: "st r4, [GOOD]",
             stored: "ld r1, LU.RXS", stored + 1: "st r1, [r2]"}
    if stored + 2 > length:
        raise ValueError("no time to store the byte")
    lines = weave(fixed, ["sync r0", *ROOM, "jmp loop", *NEXT], length)
    gone = first + 17 * clocks - 8                          # from one look to the next: the unit may have nine more bits
    wait = gone + 4 * 3 - 4 * lines.index("sync r0")
    lines[7] = "on: " + lines[7]
    close, full = lines.index("jmp loop") + 1, lines.index("bz full")
    return "\n".join([
        NAMES, ".equ HOLD, 0x10", ".equ GO, 0x00", f"li r0, {wait}", f"ldi r3, {RING}", "li r4, 0xFFFF", "st r4, [GOOD]", "ldi osr, HOLD",
        "ldi isr, GO", "ld r5, [RX_HEAD]", "sync r0", "waitp RX, 1", "waitt r0", "jmp start", "loop:", *lines[close:], "start:", *lines[:close],
        "paused: nop", "nop", "jmp on", *lost(length - full - 1, "start")])


def settings(clocks, bits=9):
    """DIV and MID for `wires`, and if every look of the line unit is safe. It looks `place` to `place` + 4 clocks after the
    start of a bit, the same for all bits, and `place` is a whole number of clocks."""
    lowest = max(bit * clocks * (SLOW - 1) for bit in range(1, bits + 1))
    highest = min((bit + 1) * clocks * FAST - bit * clocks for bit in range(1, bits + 1)) - 4
    place = ceil(lowest)
    return clocks, max(place + clocks - 10, 0), place <= highest


def wires_transmitter(clocks):
    """Case 2, with the eFPGA as wires. The words of the ring are the opposite of the frame, so that the unit idles high.

    The thread takes all that the host has put in the ring up to now, or up to its end, and only then looks at TX_HEAD again and moves
    TX_TAIL. There the line rests some bits. From 2 clocks for a bit on, a loop of five instructions for each byte is enough. At 1
    clock a byte has two and a half: two to move it, and one left in every two bytes. So there is no loop, but a line for each byte of
    the ring, without a look at the unit: what it writes comes at the pace at which the unit sends, and waits in its buffer."""
    take = [".equ TX_HEAD, 0", ".equ TX_TAIL, 1", f"ldi r3, {RING}", "ld r5, [TX_TAIL]",
            "poll: ld r4, [TX_HEAD]", "sub r4, r5", "bz poll", "own r2, r5", "or r2, r3",
            "li r1, 256", "sub r1, r2               ; up to the end of the ring", "cmp r4, r1", "bn fits", "mov r4, r1", "fits: add r5, r4"]
    if clocks > 1:
        return "\n".join([*take, "next: ld r1, [r2]", "st r1, LU.TXD", "addi r2, 1", "waite LU.TXE", "djnz r4, next",
                          "st r5, [TX_TAIL]", "jmp poll"])
    pairs = []                                              # of 128 words, and it jumps to where there are as many left as it has
    for k in range(0, 128, 2):
        base, at = ("r2", k) if k < 64 else ("r4", k - 64)
        pairs += [f"ld r1, [{base}+{at}]", "st r1, LU.TXD", f"ld r1, [{base}+{at + 1}]", "st r1, LU.TXD", "nop" if k < 126 else "bz done"]
    return "\n".join([
        *take, "mov r6, r4", "shr r1, r4               ; pairs", "shl r4, r1", "add r2, r4", "mov r3, r2               ; the word after them",
        "addi r2, -128", "li r0, last", "sub r0, r1", "shl r1, r4", "sub r0, r1               ; five instructions for each pair",
        "mov r4, r2", "addi r4, 64", "tsti r6, 1               ; one word more", "jr r0",
        *pairs, "last: ld r1, [r3]", "st r1, LU.TXD", "done: st r5, [TX_TAIL]", f"ldi r3, {RING}", "li r0, poll", "jr r0"])


def logic():
    """Case 3, with logic: see uart_logic.v, which finds the start edge itself. A word has the start bit, the byte and the stop bit.

    The thread has 29 clocks for a byte at 20 Mbaud. So it keeps the ring in blocks of eight bytes: five instructions for each
    byte, and the work of a block among them. Without room for a block it drops bytes, and at more than 10 Mbaud LOST does not
    count all of them. RX_HEAD starts at 0."""
    more = {0: ["ld r0, [RX_TAIL]"], 1: ["add r0, r3"], 2: ["sub r0, r5"],
            7: ["own r2, r5", "or r2, r3", "cmpi r0, 13             ; five of this block were still to come, and eight have to fit", "bnn loop"]}
    lines = []
    for k in range(8):
        lines += ["waite LU.RXF", "ld r1, LU.RXD", f"st r1, [r2+{k}]", "addi r5, 1", "st r5, [RX_HEAD]", *more.get(k, [])]
    return "\n".join([NAMES, f"ldi r3, {RING}", "ldi r5, 0", "own r2, r5", "or r2, r3", "loop:", *lines,
                      "full:", *ROOM[:2], "sub r1, r5", "cmpi r1, 8", "bnn loop", "teste LU.RXF", "bz full", "ld r1, LU.RXD",
                      "ld r0, [LOST]", "addi r0, 1", "st r0, [LOST]", "jmp full"])


def example_with_work(source, steps):
    """examples/uart/uart.s for the measure of its free time: in each turn it looks at both directions, and then works."""
    assert source.count("loop:   teste") == 1
    return source.replace("loop:   teste", "\n".join(["loop:", *[line.format("r1") for line in STEP] * steps, "teste"]))
