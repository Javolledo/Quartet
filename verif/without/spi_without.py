"""SPI sensor with 64 registers in one thread alone, modes 0 and 3: the same transfers as examples/spi_target.

A word of the table holds two registers: the even one in the high half, and the odd one in the low half with its bits in the
opposite order. So `out ..., msb` sends the one and `out` the other, from the same word. The thread loads it with A1, and A0
only chooses the instruction: the first data bit leaves three instructions after the look that saw the edge of A0.
SCK may not stop for more than 0.5 us inside a transfer: the thread looks at the select then, and can lose an edge.
Every bit is written out, with the work of a byte (the next address, the store of the byte before) between the looks.
"""
TABLE, SCRATCH = 32, 32                 # place in the page, and the index of a word that nobody reads
WAIT = {0: 72, 3: 120}                  # by mode: clocks without an edge until the thread looks at the select
WHO_PAIR, WHO = 7, 0x33                 # register 15 says who the sensor is


def reverse(byte):
    return int(f"{byte:08b}"[::-1], 2)


def pair(even, odd):
    return even << 8 | reverse(odd)


class Code:
    """Lines, and for each wait with a time limit the piece that looks at the select."""

    def __init__(self, rest):
        self.rest = rest                # the level of SCK between two transfers
        self.lines, self.tails, self.count = [], [], 0

    def add(self, *lines):
        self.lines += lines

    def flush(self):
        """Puts the slow pieces here, after a jump, so that no jump is too long."""
        self.lines += self.tails
        self.tails = []

    def wait(self, level, end, *undo):
        """Waits for SCK. At its level of rest the transfer can end. Returns the jump that has to follow, if any: without an
        edge, and with the select high, to `end`. `undo` repairs what was done in between."""
        if level == self.rest:
            self.add(f"waitp SCK, {level}")
            return []
        self.count += 1
        n = self.count
        self.add(f"again{n}: waitp SCK, {level}, to")
        self.tails += [f"quiet{n}: tstp CS, 1", f"bnz {end}", *undo, "sync r0", f"jmp again{n}"]
        return [f"bz quiet{n}"]


def read_byte(code, name, order, next_order, work, follow):
    """Bits 5 to 0 of a byte whose bits 7 and 6 are out, and bits 7 and 6 of the next one."""
    work = list(work)
    code.add(f"{name}:")
    for bit in range(5, -1, -1):
        code.add("waitp SCK, 1", "waitp SCK, 0", f"out MISO{order}")
        if bit:
            code.add(*(work.pop(0) if work else "nop" for _ in range(2)))
    assert not work and code.lines[-5] == "nop"
    code.lines[-5] = "sync r0"
    code.add("mov osr, r2")
    code.add(*code.wait(1, "over"))
    look = code.wait(0, "over", "mov osr, r2")          # without an edge yet, the bit has to leave again later
    code.add(f"out MISO{next_order}", *(look or ["sync r0"]))
    look = code.wait(1, "over")
    code.add(*look, "waitp SCK, 0", f"out MISO{next_order}", f"jmp {follow}")
    code.flush()


COMMIT_EVEN = ["andi r3, 0xFF", "swap r3, r3", f"ld r2, [r4+{TABLE}]", "andi r2, 0xFF", "or r2, r3", f"st r2, [r4+{TABLE}]"]
COMMIT_ODD = ["swap r3, r3", "andi r3, 0xFF", f"ld r2, [r4+{TABLE}]", "swap r2, r2", "andi r2, 0xFF", "swap r2, r2", "or r2, r3",
              f"st r2, [r4+{TABLE}]"]


def write_byte(code, name, order, work, follow, next_order, end):
    """Bits 6 to 0 of a byte whose bit 7 is in, and bit 7 of the next. The byte before is stored meanwhile: its index is in r4."""
    work = list(work)
    code.add(f"{name}:")
    for bit in range(6, -1, -1):
        code.add("waitp SCK, 1", f"in MOSI{order}")
        if bit:
            code.add("waitp SCK, 0", *(work.pop(0) if work else "nop" for _ in range(2)))
    assert not work
    code.add("mov r3, isr", "sync r0")
    look = code.wait(0, end)
    code.add(*look)
    look = code.wait(1, end)
    code.add(f"in MOSI{next_order}", *look, "waitp SCK, 0", f"jmp {follow}")
    code.flush()


def program(mode):
    """Thread 0 only: in another one the address needs one instruction more."""
    c = Code(mode // 3)
    c.add(".pin CS, ui5", ".pin SCK, ui3", ".pin MOSI, ui4", ".pin MISO, uio0", f"ldi r0, {WAIT[mode]}", "waitp CS, 1", "jmp done")
    again, step = f"ld r2, [r1+{TABLE}]", ["addi r1, 1", "andi r1, 31"]
    msb, lsb = ", msb", ""
    write_byte(c, "odd_store_up", lsb, [*COMMIT_EVEN, "mov r4, r1", *step], "even_store_up", msb, "end_odd")
    write_byte(c, "even_store_up", msb, [*COMMIT_ODD, "mov r4, r1"], "odd_store_up", lsb, "end_even")
    for way in ("write", "done", "read"):
        if way == "done":
            c.add("end_even: z MISO", *COMMIT_EVEN, "jmp done", "end_odd: z MISO", *COMMIT_ODD)
            c.add(f"done: ldi r4, {SCRATCH}", "z MISO")
            c.add(f"ld r2, [{TABLE + WHO_PAIR}]", "swap r2, r2", f"ldih r2, {reverse(WHO)}", "swap r2, r2",
                  f"st r2, [{TABLE + WHO_PAIR}]    ; a write to WHO_AM_I has no effect")
            c.add("waitp CS, 0", *["waitp SCK, 0"] * (mode == 3))
            c.add("waitp SCK, 1", "in MOSI, msb", "waitp SCK, 0", "tsti isr, 1", "bz write")
            continue
        c.add(f"{way}: waitp SCK, 1", "in MOSI, msb", "waitp SCK, 0", "mov r5, isr             ; bit 0: the address goes up")
        for bit in range(5, 1, -1):
            c.add("waitp SCK, 1", "in MOSI, msb", "waitp SCK, 0", *["andi isr, 15"] * (bit == 2))
        c.add("waitp SCK, 1", "in MOSI, msb", "mov r1, isr", "waitp SCK, 0")
        if way == "read":
            c.add(f"ld osr, [r1+{TABLE}]", "waitp SCK, 1            ; A0", "tstp MOSI, 1", "bz even")
            for name, order in (("odd", lsb), ("even", msb)):
                c.add(f"{name}: out MISO{order}", "waitp SCK, 0", "waitp SCK, 1", "waitp SCK, 0", f"out MISO{order}",
                      "tsti r5, 1", f"bnz {name}_up")
                read_byte(c, f"{name}_same", order, order, [again], f"{name}_same")
                if name == "odd":
                    c.add("over: jmp done")
            read_byte(c, "even_up", msb, lsb, [again], "odd_up")
            read_byte(c, "odd_up", lsb, msb, [*step, again], "even_up")
        else:
            c.add("waitp SCK, 1            ; A0", "tstp MOSI, 1", "bz even_first")
            for name, order, commit in (("odd", lsb, COMMIT_ODD), ("even", msb, COMMIT_EVEN)):
                c.add(f"{name}_first: waitp SCK, 0", "waitp SCK, 1", f"in MOSI{order}", "waitp SCK, 0", "tsti r5, 1",
                      f"bnz {name}_store_up")
                write_byte(c, f"{name}_store", order, [*commit, "mov r4, r1"], f"{name}_store", order, f"end_{name}")
    return "\n".join(c.lines)


def known(mode):
    """For SCK from 3.5 to 3.7 MHz only, with equal halves. The program above waits for both edges of each bit. This one waits for the
    rising edge, and MISO changes two instructions later: by then SCK is low, but not yet high again. So a bit costs four
    instructions, which are the 16 clocks of a bit, and A0 is read without a wait, four instructions after A1. Nor is there time to
    wait for the select: the thread looks at it after the first edge of SCK. Inside a transfer SCK may stop for 1.1 us.

    The names, the order of the bits and the store of the byte before are those of `program`."""
    order, other, step = {"odd": "", "even": ", msb"}, {"odd": "even", "even": "odd"}, ["addi r1, 1", "andi r1, 31"]
    # SCK rests high in mode 3, so there the end of a transfer is where it does not fall.
    fall, idle, over = ("waitp SCK, 0, to", "waitp SCK, 0", "bdue") if mode == 3 else ("nop", "nop", "bz")
    lines = [".pin CS, ui5", ".pin SCK, ui3", ".pin MOSI, ui4", ".pin MISO, uio0", "ldi r0, 120", "waitp CS, 1", "jmp done"]

    def bit(*work, label=""):
        """A bit of the command."""
        lines.extend([f"{label}waitp SCK, 1", "in MOSI, msb", *work, *["nop"] * (2 - len(work))])

    def byte(label, before, first, each, work, last, end):
        """Eight rising edges, with `work` where there is None. At the first one the transfer may be over."""
        slots = [*first, *each * 6]
        late = work.index("sync r0")
        work = [*work[:late], *["nop"] * (slots.count(None) - len(work)), *work[late:]]
        lines.extend([f"{label}:", *before, f"low_{label}: {fall}", *(part or work.pop(0) for part in slots), *last,
                      f"quiet_{label}: tstp CS, 1", f"bnz {end}", "sync r0", f"jmp low_{label}"])

    def read(name, up):
        label, look = f"read_{name}{up}", f"out MISO{order[name]}"
        byte(label, [look], ["waitp SCK, 1, to", f"{over} quiet_{label}", look, None], ["waitp SCK, 1", None, look, None],
             [*step * (up + name == "_upodd"), f"ld r2, [r1+{TABLE}]", "sync r0", "mov osr, r2"],
             ["waitp SCK, 1", f"jmp read_{other[name] if up else name}{up}"], "done")

    def write(name, up):
        label, look = f"write_{name}{up}", f"in MOSI{order[name]}"
        follow = other[name] if up else name                # also the byte before this one
        byte(label, [], ["waitp SCK, 1, to", look, f"{over} quiet_{label}", None], ["waitp SCK, 1", look, None, None],
             [*(COMMIT_ODD if follow == "odd" else COMMIT_EVEN), "mov r4, r1", *step * (up + name == "_upodd"), "sync r0"],
             [look, "mov r3, isr", f"jmp write_{follow}{up}"], f"end_{follow}")

    def transfer(way, byte_of):
        """From A4 on. Bit 2 of isr says there if the address goes up. A0 chooses between the two bytes that follow."""
        bit("tsti isr, 4", f"bnz {way}_all", label=f"{way}: ")
        for up in ("", "_up"):
            bit(label=f"{way}_all: " * (up != ""))
            bit("andi isr, 15", "sync r0")
            bit("mov r1, isr", f"ld osr, [r1+{TABLE}]")
            lines.extend(["tstp MOSI, 1            ; A0", f"bz {way}_even{up}"])
            byte_of("odd", up)
            byte_of("even", up)

    transfer("write", write)
    lines.extend(["end_even: z MISO", *COMMIT_EVEN, "jmp done", "end_odd: z MISO", *COMMIT_ODD,
                  f"done: ldi r4, {SCRATCH}", "z MISO", f"ld r2, [{TABLE + WHO_PAIR}]", "swap r2, r2", f"ldih r2, {reverse(WHO)}", "swap r2, r2",
                  f"st r2, [{TABLE + WHO_PAIR}]", f"idle: {idle}"])
    bit("tstp CS, 0", "bz idle")
    bit()
    bit("tsti isr, 4             ; the first bit", "bz write")
    transfer("read", read)
    return "\n".join(lines)
