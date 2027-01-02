"""CAN without the logic of the eFPGA: what a thread can do of it. It receives frames of both kinds, checks the CRC and acknowledges
them. It answers a frame with a fault with an error flag of six bits. It sends frames, which the host stuffs, looks at every bit that
it sends, and stops if it loses the arbitration or nobody answers.

Not here: an error flag for a fault in its own frame, error counters, overload flags, and the frame that won the arbitration
against ours, which is lost.

The place in the program says how many equal bits came last, so stuff bits cost nothing. An edge to dominant puts the time
of the next samples right. The CRC register r1 is at the left of its word, without a mask: what leaves the 15 bits goes to bit 15,
where a shift puts it in the flag `n` and the next shift drops it. With `unit` the CRC comes from the line unit, with its eFPGA as
wires (can_wires.v): the thread gives it the bits in pieces.
"""
from quartet import isa
from spare import STEP, loop

PHASE, HEAD, REQUEST, SENT, FLAGS = range(5)    # words of the page
TAB, LIST, SLOTS, SLOT = 16, 96, 128, 16        # a slot: 16 first bits, 16 more if extended, control, 8 bytes at the right
POLY = 0x8000 | 0x4599                          # of CAN, and bit 15 to clear the bit that leaves
NAMES = ".pin BUS, uio0\n" + "\n".join(f".equ {name}, {globals()[name]}" for name in ("PHASE", "HEAD", "REQUEST", "SENT", "FLAGS"))


def program(clocks, sample=None, unit=False, work=0):
    """`clocks`: of a bit, a multiple of 4. `sample`: clocks from the start of a bit to the place where the thread looks. `work`: steps
    of spare.py while nobody sends."""
    sample = sample or clocks // 2
    lines = []
    add = lambda *more: lines.extend(more)                                                  # noqa: E731
    # Where the program goes at the end of this field: in osr, which has the polynomial if the thread makes the CRC.
    then = (lambda name: [f"ldi osr, {name}"]) if unit else (lambda name: [f"ldi r4, {name}", "st r4, [PHASE]"])
    go = ["jr osr"] if unit else ["ld r4, [PHASE]", "jr r4"]

    def phase(name, count, *before):
        """The end of a field: the next one has `count` bits and ends at `name`."""
        return [*before, *then(name), f"ldi r4, {count}", "jr r0"]

    def piece(bits):
        return [f"ldi r4, {bits - 1}", "st r4, LU.TXC", "st isr, LU.TXD"] if unit else []

    def rest(bits, name):
        """Dominant until so many bits after this moment. The deadline is two instructions before."""
        return [f"{name}: li r0, {bits * clocks - 16}", "sync r0"]

    add(NAMES, f"ldi r2, {SLOTS}", f"ldi r3, {clocks}", "jmp bad")
    # The ends of the fields. They come from `jal r0, field`, and may only use r4.
    add("first: st isr, [r2]", "tsti isr, 8             ; IDE", "bnz extended", *phase("control2", 2, *piece(16)))
    add("extended:", *phase("second", 16, *piece(16)))
    add("second: st isr, [r2+1]", *phase("control6", 6, *piece(16)))
    add("control2:", *phase("length", 4, *piece(2), "st isr, [r2+2]"))
    add("control6:", *phase("length", 4, *piece(6), "st isr, [r2+2]"))
    add("length: ld r4, [r2+2]", "andi r4, 0x4F           ; remote, and the number of bytes", f"ld r4, [r4+{TAB}]",
        "mov osr, r4" if unit else "st r4, [PHASE]", "ldi r4, 4", "jr r0")
    for k in range(8):
        add(f"byte{k}:", *phase(f"byte{k + 1}", 8, *piece(8), f"st isr, [r2+{3 + k}]"))
    add("byte8:", *phase("crc", 7, *piece(8)))
    add("crc:", *(piece(7) + ["nop", "nop", "ld r4, LU.CRCH", "or r4, r4"] if unit else ["shl r1, r1"]))
    add("bnz wrong", *phase("answer", 1), "wrong:", *phase("crc_error", 1))
    # After the delimiter of the CRC. Seven bits have to be recessive after the answer, and then the frame is good.
    add("answer: lo BUS", "waitt r3                ; the middle of the slot", *["nop"] * ((clocks - sample) // 4), "tsti isr, 1", "bz extend",
        "z BUS", "ldi r0, 7", "tail: waitt r3", "tstp BUS, 1", "bz tail_error", "djnz r0, tail",
        "ld r4, [HEAD]", "addi r4, 1", "st r4, [HEAD]", f"addi r2, {SLOT}", "andi r2, 127", f"ldi r4, {SLOTS}", "or r2, r4", "jmp idle")
    # The error flag: six bits from the next one on, or the answer and five more. After a wrong CRC it comes after the answer of the others.
    add("crc_error: waitt r3", "waitt r3", "nop", "tail_error: nop", "nop", "mark:", *["nop"] * max(0, (clocks - sample) // 4 - 6), "lo BUS",
        *rest(6, "flag"), "jmp hold", *rest(5, "extend"),
        "hold: waitt r3", "z BUS", "ld r0, [FLAGS]", "addi r0, 1", "st r0, [FLAGS]", "jmp bad")
    # Nothing on the bus. It looks for a start bit, and for a request of the host.
    if unit:                                                # EV0 and CAP have the time of the last edge, so it may look later
        add("idle:", f"li r5, {clocks + sample - 12}", "teste LU.EV0", "tstp BUS, 0", "bnz start")
        add("look:", *["teste LU.EV0", "bnz start", *[line.format("r0") for line in STEP] * 3] * bool(work))
        add("teste LU.EV0", "bnz start", "ld r0, [REQUEST]", "djnz r0, look", "jmp send")
        add("start: ld r0, LU.CAP", "add r0, r5", "addi r0, 4", "at r0", "ldi r1, 0", "st r1, LU.CRCL")
    else:
        add("idle:", f"li r5, {clocks + sample - 12}", f"li osr, {POLY}")
        add("look:", *["tstp BUS, 0", "bnz start", *[line.format("r0") for line in STEP]] * work)
        add("tstp BUS, 0", "bnz start", "ld r0, [REQUEST]", "tstp BUS, 0", "bnz start", "djnz r0, look", "jmp send")
        add("start: sync r5", "ldi r1, 0")
    add(*then("first"), "ldi r4, 16", "jmp D1L")
    add("bad: li r4, " + str(11 * clocks), "quiet: sync r4", "waitp BUS, 0, to", "bz idle", "waitp BUS, 1", "jmp quiet")

    late = clocks * 6 // 10 // 4 * 4                        # where it looks at a bit of its own
    more = ["ld r4, [r5]", "ld osr, [r5+1]", "addi r5, 2"]
    add("send: li r4, " + str(4 * clocks), "sync r4", "waitp BUS, 0, to", "bz free", "jmp start", f"free: ldi r5, {LIST}", f"ldi r1, {late}",
        f"ldi r0, {clocks - late}", *more, "sync r1", "jmp bit",
        "bit: or osr, osr", "waitt r1", "bn one",
        "lo BUS", "shl osr, osr", "djnz r4, zero", *more, "zero: waitt r0", "jmp bit",
        "one: z BUS", "djnz r4, shift", *more, "or r4, r4", "bz last", "look_back: waitt r0", "tstp BUS, 1", "bnz bit", "jmp bad",
        "shift: shl osr, osr", "jmp look_back",
        "last: waitt r0", "waitt r1", "waitt r0", "tstp BUS, 0            ; the answer", "bz none", "ld r4, [SENT]", "addi r4, 1",
        "st r4, [SENT]", "ldi r4, 0", "st r4, [REQUEST]",
        "none: li r4, " + str(11 * clocks), "sync r4", "waitt r3", "jmp idle")

    def count(bit, after):
        """One more bit of the frame: the CRC and the end of the field. Then to the state `after`."""
        late = after + "L"                                  # after a field the edge may have passed already
        end = [f"djnz r4, {after}", f"jal r0, field", f"jmp {late}"]
        if unit:
            return end
        name = f"c{len(lines)}"
        turned = ["xor r1, osr", *end]
        return ["shl r1, r1", f"bnn {name}", *(end if bit else turned), f"{name}:", *(turned if bit else end)]

    for run in range(1, 6):
        if run == 2:                                        # in the middle, because a jump reaches 256 words
            add("field:", *go, "fault: jmp mark")
        if run < 5:
            add(f"D{run}:", f"D{run}L: waitt r3", "in BUS, msb", "tsti isr, 1", f"bnz D{run}_one")
            add(*count(0, f"D{run + 1}"))
            add(f"D{run}_one:")
            add(*count(1, "R1"))
            add(f"R{run}L: tstp BUS, 0", f"bz R{run}", "waitt r3", f"jmp R{run}_zero")
            add(f"R{run}: waitp BUS, 0, to", f"bz R{run}_one", "sync r5", f"R{run}_zero: shl isr, isr")
            add(*count(0, "D1"))
            add(f"R{run}_one: waitt r3", "in BUS, msb")
            add(*count(1, f"R{run + 1}"))
        else:                                               # a stuff bit has to come
            add("D5:", "D5L: waitt r3", "tstp BUS, 1", "bnz R1", "jmp fault")
            add("R5L: tstp BUS, 0", "bz R5", "waitt r3", "jmp D1", "R5: waitp BUS, 0, to", "bz R5_bad", "sync r5", "jmp D1", "R5_bad: nop", "jmp fault")
    return "\n".join(lines)


def table(assembled):
    """Words of the page: where the data start, for each length, and a remote frame has none."""
    places = {}
    for value in range(80):
        size = 0 if value & 64 else min(value & 15, 8)
        places[TAB + value] = assembled.names[f"byte{8 - size}"]["value"]
    return places


def line_unit(board, folder):
    """Only its transmitter works: each clock one bit goes to the CRC. EV0: the bus became dominant."""
    board.line_unit(0, fabric=folder / "can_wires.v", ctrl=isa.CTRL_TXEN | isa.CTRL_MSB | isa.CTRL_FABEN, div=1, mid=0,
                    psel=0xFFF0 | isa.READ_PINS.index("uio0"), poly=0x8B320000, seed=0)


def unpack(words):
    """(identifier, data, extended, remote, dlc) of a slot."""
    first, second, control = words[:3]
    extended, remote, dlc = bool(first & 8), bool(control & 64), control & 15
    identifier = first >> 5
    if extended:
        identifier = identifier << 18 | (first & 7) << 15 | second >> 1
    size = 0 if remote else min(dlc, 8)
    return identifier, bytes(word & 0xFF for word in words[11 - size:11]), extended, remote, dlc


def pack(bits):
    """The list of a frame to send: pairs of a number of bits and the bits, from the highest one on, and then 0."""
    words = []
    for at in range(0, len(bits), 16):
        part = bits[at:at + 16]
        words += [len(part), int("".join(map(str, part)).ljust(16, "0"), 2)]
    return [*words, 0, 0]


def example_with_work(source, between=2, steps=3, bit=60):
    """examples/can/can.s with work in it, for the measure of its free time. In a word the next one cannot be complete before some bits,
    but there can be an error in each of them, and its flag has to follow within the bit. So until then the thread only looks for
    errors, with `between` instructions of work from one look to the next."""
    def early(name, bits, spent, then, error="error"):
        """`spent`: instructions from the last word to here."""
        lines = loop(f"early_{name}", "teste LU.EV1", error, between, "r0", steps)
        clocks = int(bits * bit * .985) - 4 * (spent + len(lines) + 2)
        return [f"li r0, {clocks}", "sync r0", *lines, "teste LU.EV1", f"bnz {error}", f"jmp {then}"]

    def change(old, new):
        nonlocal source
        assert source.count(old) == 1, old
        source = source.replace(old, new)
    change("        call  next\n", "        call  next8\n")
    change("call  enter                 ; 11 bits of identifier, RTR or SRR, IDE", "call  first13")
    change("call  first                 ; 16 bits of identifier", "call  first16")
    change("        jmp   last\n", "        call  resize9\n        jmp   dlc\n")
    change("        ld    r2, LU.RXS\n", "dlc:    ld    r2, LU.RXS\n")
    change("        waite LU.RXF | LU.EV1\n        waitp", "\n".join([*early("crc", 15, 19, "crc_end"), "crc_end: waite LU.RXF | LU.EV1", "waitp"]))
    alone = ["cmpi osr, K_SENDER", "bn {}"]                 # in the arbitration of our frame there is more to do
    ours = ["ldi osr, K_RECEIVER", "or osr, r3"]            # as at `lost`
    change("bnz   join\n", "bnz near_join\n")
    change("bnz   overload\n", "bnz near_overload\n")
    change("low:    call  mix\n        jr    r1\n", "\n".join([              # here, because a jump reaches 256 words
        "low: call mix", "jr r1", "near_overload: jmp overload", ""]))
    change("        jmp   ending\n", "        jmp   ending\nnear_join: jmp join\nnear_error: jmp error\n")
    change("        bnz   error\n        ld    r4, [BODY] ", "        bnz   near_error\n        ld    r4, [BODY] ")
    change("        addi  r2, 2\n        jr    r0\n", "\n".join([
        "addi r2, 2", "jr r0",
        "next8:", *early("8", 8, 16, "next"),
        "first13:", alone[0], alone[1].format("enter"), *ours, *early("13", 10, 24, "next"),
        "first16:", alone[0], alone[1].format("first"), *ours, *early("16", 16, 19, "next"),
        "resize9: st r0, LU.CTRL", alone[0], alone[1].format("resize"), *ours, *early("9", 9, 19, "next"), ""]))
    change("        jal   r1, settle\n        ld    r0, [REQUEST]\n        jmp   look\n", "\n".join([    # nobody sends. A frame has 13 bits for us to come
        "jal r1, settle", *["teste LU.EV0", "bnz others", *[line.format("r0") for line in STEP] * 8] * 3, "ld r0, [REQUEST]", "jmp look", ""]))
    return source
