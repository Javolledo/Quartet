"""Random programs for the analysis of the time. Every one is a loop with deadlines, and the time between two of them is the
constant P, so that a test can choose it: the shortest one that is proved, and one clock less."""

FAR = 30000


class Writer:
    """Text of a program, with what the inputs have to respect."""

    def __init__(self, rng):
        self.rng = rng
        self.lines = []
        self.count = 0
        self.words, self.pins = {}, {}          # word of the page -> limits, (pin, level) -> longest time
        self.subroutines = []
        self.flags = False

    def label(self):
        self.count += 1
        return "l%d" % self.count

    def put(self, text):
        self.lines.append("        " + text)

    def place(self, name):
        self.lines.append(name + ":")

    # -- pieces without a deadline of their own
    def work(self):
        self.put(self.rng.choice(["nop", "addi r3, 1", "xor r3, r0", "shr r3, r3", "st r3, [40]", "ld r3, [41]",
                                  "in uio3", "teste MAIL1", "lo uo5", "par r3, r3", "notify 1", "signal PAIR0"]))

    def some_work(self, most):
        for _ in range(self.rng.randrange(most + 1)):
            self.work()

    def branch(self, depth):
        """Two ways of different length."""
        rng = self.rng
        other, end = self.label(), self.label()
        pin = "uio%d" % rng.randrange(3)
        kind = rng.randrange(5)
        if kind == 0:
            self.put("tstp %s, %d" % (pin, rng.randrange(2)))
            self.put("%s %s" % (rng.choice(["bz", "bnz"]), other))
        elif kind == 1:
            word = rng.randrange(8, 12)
            low = rng.randrange(100)
            high = low + rng.randrange(100)
            low, high = self.words.setdefault(word, (low, high))
            self.put("ld r3, [%d] ;@ r3 = %d..%d" % (word, low, high))
            self.put("cmpi r3, %d" % rng.randrange(max(0, low - 2), high + 3))
            self.put("%s %s" % (rng.choice(["bz", "bnz", "bn", "bnn"]), other))
        elif kind == 2:
            self.put("teste LU.TXE | LU.RXF, get")
            self.put("tsti r7, %d" % rng.choice((1, 2)))
            self.put("%s %s" % (rng.choice(["bz", "bnz"]), other))
        elif kind == 3:
            self.put("%s %s" % (rng.choice(["bdue", "bndue"]), other))
        else:
            self.put("ld r3, [42]")
            self.put("addi r3, %d" % rng.randrange(-128, 128))
            self.put("%s %s" % (rng.choice(["bz", "bnz", "bn", "bnn"]), other))
        self.piece(depth + 1)
        if rng.randrange(2):
            self.put("jmp " + end)
            self.place(other)
            self.piece(depth + 1)
            self.place(end)
        else:
            self.place(other)

    def count_loop(self):
        name = self.label()
        self.put("ldi r1, %d" % self.rng.randrange(1, 9))
        self.place(name)
        self.some_work(2)
        self.put("djnz r1, " + name)

    def short_wait(self):
        pin, level = self.rng.randrange(4, 8), self.rng.randrange(2)
        longest = self.pins.setdefault((pin, 1 - level), 4 * self.rng.randrange(2, 30))
        self.put("waitp uio%d, %d ;@ wait ..%d" % (pin, level, longest + self.rng.randrange(4)))

    def poll(self):
        """A wait made of a loop: the jump back is taken as often as the pin can keep its level."""
        pin, level, name = self.rng.randrange(4, 8), self.rng.randrange(2), self.label()
        longest = self.pins.setdefault((pin, 1 - level), 4 * self.rng.randrange(2, 30))
        self.place(name)
        self.put("tstp uio%d, %d" % (pin, level))
        self.put("bz %s ;@ turns %d" % (name, (longest + 7) // 8 + self.rng.randrange(2)))

    def call(self):
        if len(self.subroutines) < 2:
            self.subroutines.append(self.label())
        self.put("call " + self.rng.choice(self.subroutines))

    def piece(self, depth=0):
        kind = self.rng.randrange(9 if depth < 2 else 3)
        if kind < 3:
            self.some_work(3)
        elif kind == 3:
            self.count_loop()
        elif kind == 4:
            self.short_wait()
        elif kind == 5:
            self.call()
        elif kind == 6:
            self.poll()
        else:
            self.branch(depth)

    # -- deadlines
    def bounded(self):
        if self.rng.randrange(4) == 0:
            again, got = self.label(), self.label()
            self.place(again)
            self.put("tstp uio%d, %d" % (self.rng.randrange(8), self.rng.randrange(2)))
            self.put("bnz " + got)
            self.put("bndue " + again)
            self.place(got)
            return
        self.put(self.rng.choice(["waitp uio%d, %d, to" % (self.rng.randrange(8), self.rng.randrange(2)),
                                  "waite MAIL0, to", "waite LU.TXE | LU.RXF, to, get"]))

    def action(self):
        self.put(self.rng.choice(["hi uo4, t", "lo uo4, t", "out uo4, t", "z uo4, t", "out uo4, msb, t"]))

    def segment(self):
        """Work, and then the deadline."""
        rng = self.rng
        kind = rng.randrange(6)
        self.piece()
        if kind < 2:
            self.put("waitt r0")
        elif kind == 2:
            self.action()
            self.some_work(2)
            self.put("waitt r0")
        elif kind == 3:
            self.bounded()
            self.some_work(2)
            self.put(rng.choice(["sync r0", "sync r0", "sync r0", "waitt r0"]))
        elif kind == 4:
            name = self.label()
            self.put("ldi r2, %d" % rng.randrange(1, 6))
            self.place(name)
            self.put("waitt r0")
            if rng.randrange(2):
                self.action()
            self.some_work(3)
            self.put("djnz r2, " + name)
            self.put("waitt r0")
        else:
            self.put("waitt r4")

    def start(self):
        rng = self.rng
        kind = rng.randrange(5)
        if kind == 0:
            self.put("waite MAIL0")
        elif kind == 1:
            self.put("waitp uio0, %d" % rng.randrange(2))
        kind = rng.randrange(5)
        if kind < 3:
            self.put("sync r0")
        elif kind == 3:
            self.put("teste LU.EV0")
            self.some_work(2)
            self.put("waite LU.EV0")
            self.some_work(1)
            self.put("ld r5, LU.CAP")
            self.put("add r5, r0")
            self.put("at r5")
        else:
            self.put("now r5")
            self.some_work(1)
            self.put("add r5, r0")
            self.put("at r5")

    def text(self):
        rng = self.rng
        if rng.randrange(2):
            self.put("li r0, P")
        else:
            self.words[0] = ("P", rng.randrange(300))
            self.put("ld r0, [0] ;@ r0 = P..P+%d" % self.words[0][1])
        self.put("li r4, P+%d" % rng.randrange(9))
        self.place("top")
        self.start()
        for _ in range(rng.randrange(1, 5)):
            self.segment()
        if rng.randrange(3):
            self.put("waitt r0")            # a timed action before the start of the next turn is no fault
        self.put("jmp top")
        done = []
        while len(done) < len(self.subroutines):
            name = self.subroutines[len(done)]
            done.append(name)
            self.place(name)
            self.some_work(4)
            self.put("ret")
        return "\n".join(self.lines) + "\n"


def stream(rng):
    """A program that feeds a transmitter: the time of a word is P, and the next one has to be there before it ends."""
    w = Writer(rng)
    slack = rng.randrange(1, 4)
    w.put("teste LU.TXE | LU.RXF")
    w.put("waite LU.TXE")
    w.place("top")
    w.piece(1)
    w.put("st r3, LU.TXD ;@ within P-1 of LU.TXE")
    w.piece(1)
    if rng.randrange(2):
        w.put("waite LU.TXE ;@ LU.TXE every P")
    else:
        again, got = w.label(), w.label()
        w.place(again)
        w.put("teste LU.TXE | LU.RXF, get ;@ LU.TXE every P ;@ LU.RXF every P+%d" % (40 * slack))
        w.put("tsti r7, 1")
        w.put("bnz " + got)
        w.some_work(2)
        w.put("jmp " + again)
        w.place(got)
    w.put("jmp top")
    for name in w.subroutines:
        w.place(name)
        w.some_work(4)
        w.put("ret")
    return w, "\n".join(w.lines) + "\n"


def booked(rng):
    """A program that keeps the time of its deadline in a register too, and takes it from there in every turn."""
    w = Writer(rng)
    for text in ("li r0, P", "li r6, 2*P", "now r4", "add r4, r0", "at r4"):
        w.put(text)
    w.place("top")
    w.put("waitt r0")
    if rng.randrange(2):
        w.action()
    w.put("add r4, r6")
    w.piece(1)
    w.put("waitt r0")
    w.piece(1)
    w.put("at r4")
    w.put("jmp top")
    for name in w.subroutines:
        w.place(name)
        w.some_work(4)
        w.put("ret")
    return w, "\n".join(w.lines) + "\n"


def program(rng):
    """(text, words, pins): the text needs P. words and pins: what the inputs of a random run have to respect."""
    kind = rng.randrange(6)
    if kind == 0:
        w, text = stream(rng)
    elif kind == 1:
        w, text = booked(rng)
    else:
        w = Writer(rng)
        text = w.text()

    def words(p):
        return [(word, p, p + b) if a == "P" else (word, a, b) for word, (a, b) in sorted(w.words.items())]
    return text, words, [(pin, level, time) for (pin, level), time in sorted(w.pins.items())]
