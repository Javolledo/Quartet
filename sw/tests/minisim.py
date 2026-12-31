"""The few instructions of the examples of the manual, clock by clock, to check the times that it promises.

Not a model of the chip: it is written from sections 2 to 8 of the specification, and it knows nothing else.
"""

from quartet import isa


class Thread:
    def __init__(self, number, words, data):
        self.number, self.words = number, words
        self.r = [0] * 8
        self.pc = 0
        self.deadline = 0
        self.pending = None             # (pin, level)
        self.data = {index: value for index, value in data.items()}


class Sim:
    def __init__(self):
        self.threads = {}
        self.time = 0
        self.mail = [0] * isa.N_THREAD      # two flags each
        self.events = 0
        self.level = {}                     # drive pin -> level
        self.edges = {}                     # drive pin -> [(clock in which the new level shows, level)]
        self.late = False

    def load(self, number, program):
        self.threads[number] = Thread(number, program.words, program.data)

    def drive(self, pin, level):
        if self.level.get(pin, 0) != level:
            self.level[pin] = level
            self.edges.setdefault(pin, []).append((self.time + 1, level))

    def run(self, clocks):
        for _ in range(clocks):
            raised = []
            # A pending action has no time of its own: it goes when TIME is the deadline that the register holds
            # in this clock, also if the instruction of this clock moves it.
            now = [other for other in self.threads.values() if other.pending and self.time & 0xFFFF == other.deadline]
            due = [(other, other.pending) for other in now]
            for other, _ in due:
                other.pending = None
            thread = self.threads.get(self.time % 4)
            if thread:
                self.step(thread, raised)
            for _, action in due:
                self.drive(*action)
            for target, mask in raised:     # visible from the next clock
                self.mail[target] |= mask
            self.time += 1

    def step(self, thread, raised):
        name, values, options = isa.decode(thread.words[thread.pc])
        r = thread.r
        behind = ((self.time - thread.deadline + 0x8000) & 0xFFFF) - 0x8000       # D
        after = thread.pc + 1
        if name == "ldi":
            r[values[0]] = values[1]
        elif name == "ldih":
            r[values[0]] = values[1] << 8 | r[values[0]] & 0xFF
        elif name == "sync":
            thread.deadline = (self.time + r[values[0]]) & 0xFFFF
        elif name == "waitt":
            if behind >= 0:
                thread.deadline = (thread.deadline + r[values[0]]) & 0xFFFF
            else:
                after = thread.pc
        elif name in ("hi", "lo"):
            action = (values[0], 1 if name == "hi" else 0)
            self.action(thread, action, "t" in options, behind)
        elif name == "out":
            assert "msb" not in options
            action = (values[0], r[6] & 1)
            r[6] >>= 1
            self.action(thread, action, "t" in options, behind)
        elif name == "djnz":
            r[values[0]] = (r[values[0]] - 1) & 0xFFFF
            if r[values[0]]:
                after = thread.pc + values[1]
        elif name == "jmp":
            after = thread.pc + values[0]
        elif name == "ld":
            assert values[1] >> 6 == isa.BASE_PAGE
            r[values[0]] = thread.data[values[1] & 0x3F]
        elif name == "signal":
            for k in range(4):
                if values[0] >> (2 * k) & 3:
                    raised.append((thread.number ^ k, values[0] >> (2 * k) & 3))
        elif name == "waite":
            assert not values[0] >> 8 and not options
            found = self.mail[thread.number] & values[0]
            if found:
                self.mail[thread.number] &= ~found
            else:
                after = thread.pc
        elif name == "notify":
            self.events |= values[0] << (2 * thread.number)
        else:
            raise AssertionError("minisim does not know " + name)
        thread.pc = after

    def action(self, thread, action, timed, behind):
        if not timed:
            self.drive(*action)
        elif behind < 0:
            assert thread.pending is None, "lost"
            thread.pending = action
        else:
            self.late = self.late or behind > 0
            self.drive(*action)
