"""Random short programs exercising waite, teste, RXD, SYS.FLAGS, calls, loops, branches, and register/flag liveness."""

TRACKED = ("LU.RXF", "LU.EV0", "LU.EV1", "LUX.RXF", "LUX.EV0", "LUX.EV1", "MAIL0", "MAIL1")
LU_FLAGS = ("LU.TXE", "LU.RXF", "LU.EV0", "LU.EV1", "LUX.TXE", "LUX.RXF", "LUX.EV0", "LUX.EV1")
MAIL_FLAGS = ("MAIL0", "MAIL1")


class Writer:
    def __init__(self, rng):
        self.rng = rng
        self.lines = []
        self.count = 0
        self.subs = []

    def label(self):
        self.count += 1
        return "l%d" % self.count

    def put(self, text):
        self.lines.append("        " + text)

    def place(self, name):
        self.lines.append(name + ":")

    def mask(self, unit=None):
        rng = self.rng
        if unit is None:
            unit = rng.choice(("lu", "mail"))
        pool = LU_FLAGS if unit == "lu" else MAIL_FLAGS
        max_k = min(len(pool), 4 if unit == "lu" else 2)
        k = rng.randrange(1, max_k + 1)
        picked = rng.sample(pool, k)
        return " | ".join(picked), picked

    def wait_instr(self, kind=None, force_get=None, force_unit=None):
        rng = self.rng
        if kind is None:
            kind = rng.choice(("waite", "teste"))
        mask_text, picked = self.mask(force_unit)
        opts = []
        if force_get is True or (force_get is None and rng.randrange(2)):
            opts.append("get")
        if kind == "waite" and rng.randrange(3) == 0:
            opts.append("to")
        if len(opts) == 2 and rng.randrange(2):
            opts.reverse()
        suffix = (", " + ", ".join(opts)) if opts else ""
        self.put("%s %s%s" % (kind, mask_text, suffix))
        return kind, picked, ("get" in opts)

    def drain(self):
        rng = self.rng
        style = rng.randrange(5)
        if style == 0:
            self.put("teste LU.RXF | LU.EV0 | LU.EV1 | LUX.RXF | LUX.EV0 | LUX.EV1")
            self.put("teste MAIL0 | MAIL1")
        elif style == 1:
            self.put("ld r0, LU.RXD")
            self.put("ld r1, LUX.RXD")
            self.put("teste LU.EV0 | LU.EV1 | LUX.EV0 | LUX.EV1")
            self.put("teste MAIL0 | MAIL1")
        elif style == 2:
            self.put("teste LU.TXE | LU.RXF | LU.EV0 | LU.EV1 | LUX.TXE | LUX.RXF | LUX.EV0 | LUX.EV1, get")
            self.put("teste MAIL0 | MAIL1, get")
            self.put("ldi r7, 0")
        elif style == 3:
            self.put("teste MAIL0 | MAIL1")
            self.put("teste LU.RXF | LU.EV0 | LU.EV1")
            self.put("teste LUX.RXF | LUX.EV0 | LUX.EV1")
            self.put("nop")
        else:
            self.put("teste LU.EV0 | LU.EV1 | LUX.EV0 | LUX.EV1 | LU.RXF | LUX.RXF, get")
            self.put("teste MAIL0 | MAIL1")
            self.put("ld r7, [12]")

    def partial_drain(self):
        rng = self.rng
        choice = rng.randrange(4)
        if choice == 0:
            self.put("ld r%d, %s" % (rng.randrange(4), rng.choice(("LU.RXD", "LUX.RXD"))))
        elif choice == 1:
            self.wait_instr("teste")
        elif choice == 2:
            self.put("teste MAIL0")
        else:
            self.put("teste LU.RXF | LU.EV0")

    def kill_zn(self):
        rng = self.rng
        self.put(rng.choice(["addi r3, 1", "andi r3, 7", "cmpi r3, 5", "tsti r3, 3",
                             "add r3, r0", "sub r3, r0", "and r3, r0", "or r3, r0",
                             "xor r3, r3", "not r3, r0", "shl r3, r0", "shr r3, r0",
                             "par r3, r0", "cmp r3, r0", "waitp uio0, 1", "tstp uio0, 0"]))

    def keep_zn_work(self):
        rng = self.rng
        self.put(rng.choice(["nop", "ldi r3, %d" % rng.randrange(16), "ldih r3, 1",
                             "mov r2, r3", "st r3, [40]", "ld r3, [41]",
                             "now r2", "nowh r2", "swap r2, r3", "own r2, r3",
                             "ror4 r2, r3", "hi uo4", "lo uo4", "z uo4",
                             "out uo4", "signal PAIR0", "notify 1", "sync r0", "at r0"]))

    def kill_r7(self):
        rng = self.rng
        self.put(rng.choice(["ldi r7, %d" % rng.randrange(16), "mov r7, r0",
                             "ld r7, [15]", "ld r7, PAIR.0", "ld r7, SYS.TIMEL",
                             "now r7", "nowh r7", "not r7, r0", "shl r7, r0",
                             "shr r7, r0", "swap r7, r0", "par r7, r0",
                             "own r7, r0", "ror4 r7, r0", "ld r7, LU.RXD"]))

    def use_r7(self):
        rng = self.rng
        choice = rng.choice(["st r7, [40]", "mov r2, r7", "addi r7, 1", "andi r7, 3",
                             "ldih r7, 3", "cmpi r7, 1", "tsti r7, 2", "add r3, r7",
                             "add r7, r0", "sub r7, r0", "and r7, r0", "or r7, r0",
                             "xor r7, r0", "not r7, r7", "swap r7, r7", "cmp r7, r0",
                             "in uio0", "waitt r7", "sync r7", "at r7", "djnz"])
        if choice == "djnz":
            target = self.label()
            self.put("djnz r7, " + target)
            self.place(target)
        else:
            self.put(choice)

    def use_zn(self):
        target, end = self.label(), self.label()
        br = self.rng.choice(("bz", "bnz", "bn", "bnn"))
        self.put("%s %s" % (br, target))
        self.put("addi r2, 1")
        self.put("jmp " + end)
        self.place(target)
        self.put("addi r2, 2")
        self.place(end)

    def maybe_rxd_or_sys(self):
        rng = self.rng
        pick = rng.randrange(20)
        if pick < 3:
            self.put("ld r%d, %s" % (rng.randrange(4), rng.choice(("LU.RXD", "LUX.RXD"))))
        elif pick == 3:
            self.put("ld r%d, %s" % (rng.randrange(4), rng.choice(("LU.STAT", "LU.RXS", "LU.CAP"))))
        elif pick == 4:
            self.put("st r%d, %s" % (rng.randrange(4), rng.choice(("LU.RXD", "LUX.RXD"))))
        elif pick == 5:
            base, off = rng.choice(((0x400, 2), (0x500, 2)))
            reg = rng.randrange(4)
            self.put("li r%d, %d" % (reg, base))
            self.put("ld r%d, [r%d+%d]" % (rng.randrange(4), reg, off))
        elif pick == 6:
            self.put(rng.choice(["signal SELF0", "signal SELF1", "signal PAIR0", "signal PAIR1"]))
        elif pick == 7 and rng.randrange(5) == 0:
            if rng.randrange(2):
                self.put("ld r%d, SYS.FLAGS" % rng.randrange(4))
            else:
                reg = rng.randrange(4)
                self.put("li r%d, 1536" % reg)
                self.put("ld r%d, [r%d+4]" % (rng.randrange(4), reg))

    def emit_sub(self, name, link="r5", drain_inside=False):
        rng = self.rng
        self.place(name)
        if drain_inside:
            self.drain()
        kind = rng.randrange(5)
        if kind == 0:
            self.wait_instr("teste")
            if rng.randrange(2):
                self.kill_r7()
            if rng.randrange(2):
                self.kill_zn()
        elif kind == 1:
            self.wait_instr("waite")
        elif kind == 2:
            self.put("ld r%d, %s" % (rng.randrange(4), rng.choice(("LU.RXD", "LUX.RXD"))))
            self.keep_zn_work()
        elif kind == 3:
            if rng.randrange(2):
                self.use_r7()
            else:
                self.use_zn()
        else:
            self.keep_zn_work()
            if rng.randrange(2):
                self.kill_zn()
            if rng.randrange(2):
                self.kill_r7()
        if rng.randrange(4) == 0:
            other = self.label()
            self.put("tstp uio1, 1")
            self.put("bz " + other)
            self.put("jr " + link)
            self.place(other)
            self.put("addi r2, 1")
        self.put("jr " + link)

    def body(self, clean_bias):
        rng = self.rng
        if clean_bias:
            self.drain()
            self.kill_zn()
        else:
            if rng.randrange(2):
                self.partial_drain()
            self.maybe_rxd_or_sys()

        style = rng.randrange(14)
        if style == 0:
            # Straight-line wait/test with optional r7/z use or clobber
            kind, _, got = self.wait_instr()
            if rng.randrange(2):
                self.keep_zn_work()
            if kind == "teste" and not rng.randrange(3):
                if got:
                    self.kill_r7()
                self.kill_zn()
            else:
                if got and rng.randrange(2):
                    self.use_r7()
                if rng.randrange(2):
                    self.use_zn()
        elif style == 1:
            # Branch where one side drains or uses the result
            other, end = self.label(), self.label()
            self.put("tstp uio0, %d" % rng.randrange(2))
            self.put("%s %s" % (rng.choice(("bz", "bnz")), other))
            if rng.randrange(2):
                self.wait_instr("teste")
                if rng.randrange(2):
                    self.kill_zn()
            else:
                self.partial_drain()
            self.put("jmp " + end)
            self.place(other)
            self.keep_zn_work()
            self.place(end)
            self.wait_instr()
            self.use_zn()
        elif style == 2:
            # Polling loop on teste
            loop, done = self.label(), self.label()
            self.place(loop)
            _, _, got = self.wait_instr("teste")
            if got and rng.randrange(2):
                self.put("tsti r7, %d" % rng.choice((1, 2, 4, 8, 16, 32, 64, 128)))
            self.put("%s %s" % (rng.choice(("bz", "bnz")), loop))
            self.place(done)
            self.keep_zn_work()
        elif style == 3:
            # Counted loop with optional use before teste so the djnz back-edge carries live state.
            loop = self.label()
            self.put("ldi r1, %d" % rng.randrange(2, 5))
            self.place(loop)
            if rng.randrange(2):
                self.use_r7() if rng.randrange(2) else self.use_zn()
                self.wait_instr("teste")
            else:
                self.maybe_rxd_or_sys()
                self.wait_instr()
            self.put("djnz r1, " + loop)
        elif style == 4:
            # Call/ret using r5 with 1 or 2 call sites and mixed post-call reads/clobbers
            sub = self.label()
            self.put("call " + sub)
            self.keep_zn_work()
            if rng.randrange(2):
                self.use_zn()
            if rng.randrange(2):
                self.use_r7()
            if rng.randrange(2):
                self.put("call " + sub)
            self.wait_instr()
            self.subs.append((sub, "r5", clean_bias and rng.randrange(2) == 0))
        elif style == 5:
            # Custom link register via jal/jr (including r0, r3, r4)
            link = rng.choice(("r0", "r3", "r4"))
            sub = self.label()
            self.put("jal %s, %s" % (link, sub))
            self.wait_instr()
            self.subs.append((sub, link, False))
        elif style == 6:
            # Nested call where inner or outer touches flags
            outer, inner, done = self.label(), self.label(), self.label()
            self.put("call " + outer)
            self.wait_instr("teste")
            if rng.randrange(2):
                self.use_zn()
            else:
                self.kill_zn()
            self.put("jmp " + done)
            self.place(outer)
            self.put("mov r4, r5")
            self.put("call " + inner)
            self.partial_drain()
            self.put("jr r4")
            self.place(inner)
            self.keep_zn_work()
            self.put("ret")
            self.place(done)
        elif style == 7:
            # teste with get followed by non-get teste and r7 kill or use
            self.wait_instr("teste", force_get=True)
            self.keep_zn_work()
            self.wait_instr("teste", force_get=False)
            if rng.randrange(2):
                self.use_r7()
            else:
                self.kill_r7()
            if rng.randrange(2):
                self.use_zn()
            else:
                self.kill_zn()
        elif style == 8:
            # teste followed by call to sub that reads or kills z/r7
            sub = self.label()
            self.wait_instr("teste")
            self.keep_zn_work()
            self.put("call " + sub)
            self.keep_zn_work()
            self.subs.append((sub, "r5", False))
        elif style == 9:
            # Tail call or jump into another subroutine
            f1, f2, done = self.label(), self.label(), self.label()
            self.put("call " + f1)
            self.wait_instr("teste")
            self.use_zn()
            self.put("jmp " + done)
            self.place(f1)
            self.partial_drain()
            self.put("jmp " + f2)
            self.place(f2)
            self.keep_zn_work()
            self.put("ret")
            self.place(done)
        elif style == 10:
            # teste inside a branch, then join where z/r7 may be read or killed
            other, end = self.label(), self.label()
            self.wait_instr("teste")
            self.put("tstp uio0, %d" % rng.randrange(2))
            # tstp kills z/n, not r7!
            self.put("%s %s" % (rng.choice(("bz", "bnz")), other))
            self.kill_r7()
            self.put("jmp " + end)
            self.place(other)
            if rng.randrange(2):
                self.use_r7()
            else:
                self.keep_zn_work()
            self.place(end)
            self.keep_zn_work()
        elif style == 11:
            # Drain all flags except one RXF, clear that one via RXD, then wait on it.
            unit = rng.choice(("LU", "LUX"))
            other = "LUX" if unit == "LU" else "LU"
            self.put("teste MAIL0 | MAIL1")
            self.put("teste %s.EV0 | %s.EV1 | %s.RXF | %s.EV0 | %s.EV1" % (unit, unit, other, other, other))
            self.put("ld r0, %s.RXD" % unit)
            self.wait_instr("waite", force_unit="lu") if rng.randrange(4) == 0 else self.put("waite %s.RXF" % unit)
        elif style == 12:
            # Single teste with get followed directly by an r7/z consumer (no trailing waite).
            self.wait_instr("teste", force_get=True)
            if rng.randrange(2):
                self.use_r7()
            else:
                self.put("mov r2, r3")
                self.use_zn()
        else:
            # Repeated teste/waite with SYS.FLAGS or RXD read and mixed clobbers
            self.wait_instr("teste")
            if rng.randrange(2):
                self.kill_r7()
            if rng.randrange(2):
                self.kill_zn()
            else:
                self.use_zn()
            self.maybe_rxd_or_sys()
            self.wait_instr("waite")
            if rng.randrange(2):
                self.use_r7()

        # Also include a few direct SYS.FLAGS reads outside maybe_rxd_or_sys.
        if rng.randrange(200) == 0:
            self.put("ld r%d, SYS.FLAGS" % rng.randrange(4))

        # Constant jr to a label in a few programs
        if rng.randrange(10) == 0:
            tgt = self.label()
            self.put("li r3, " + tgt)
            self.put("jr r3")
            self.put("waite MAIL0")
            self.place(tgt)

        end = self.label()
        self.place(end)
        self.put("nop")
        self.put("jmp " + end)

        for name, link, drain_inside in self.subs:
            self.emit_sub(name, link, drain_inside)


def generate(rng):
    """Returns source text for one random program."""
    w = Writer(rng)
    clean_bias = rng.randrange(100) < 30
    w.body(clean_bias)
    return "\n".join(w.lines) + "\n"
