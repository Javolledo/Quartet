"""The free time of a thread, measured with work that it really does between the instructions of the protocol.

A step of this work adds 7 to a word of the memory: `ld`, `addi`, `st`, and a register to do it in. Its result is known: 7 times the
number of steps. A thread that does nothing else makes one step every 12 clocks, and the free time is the share of that.

`Work` puts the steps into a program where they do not change its timing:
- in the place of a `nop`,
- before a wait, as many instructions as it waited at least in every run of the sweep,
- and where a list says so, in the wait itself: a loop that looks, does a few instructions of the work, and looks again. That does
  change the timing: the program sees an event some instructions later.
A step has to find a register that nobody needs there, and no flag that somebody still wants to read. Half a step is no work. The
program and its steps have the memory of two threads, 512 words.
The program with its steps then has to pass the same sweep, and the sum has to be right at the end of each run.
"""
import re

from bench import Chip
from cocotb.triggers import Timer
from model import ps
from quartet import asm

SUM = 0x100                             # data address: the first word of the page of the partner, which does nothing
STEP = ("ld {0}, PAIR.0", "addi {0}, 7", "st {0}, PAIR.0")
CLOCKS = 4 * len(STEP)                  # of a step
FLAGS = 8                               # in a set of registers: z and n
SPACE = 512                             # words of program for a thread and its partner
EVERYTHING = frozenset(range(9))
LONGEST = 5 * len(STEP)                 # instructions of work before a wait. More is not worth its memory


def effects(word):
    """What an instruction reads and what it changes: registers and FLAGS."""
    op, d, s, fn = word >> 12, word >> 9 & 7, word >> 6 & 7, word & 15
    base = {s} if s <= 5 else set()
    reads, writes = {
        0x1: ({d} if word >> 8 & 1 else set(), {d}),
        0x2: ({d}, {d, FLAGS}),
        0x3: ({0xB: set(), 0xC: set()}.get(fn, {s} if 5 <= fn <= 10 or fn >= 14 else {d, s}),
              {FLAGS} if fn == 13 else {d} if fn in (8, 9, 11, 12, 14, 15) else {d, FLAGS}),
        0x4: ({s} if d == 7 else {FLAGS} if 1 <= d <= 4 else set(), set()),
        0x5: ({d}, {d}),
        0x6: ({6}, {6}), 0x7: ({7}, {7}),
        0x9: (set(), {FLAGS}),
        0xA: ({d}, set()),
        0xB: (base, {d}), 0xC: (base | {d}, set()),
        0xD: ({d}, {FLAGS}),
        0xE: (set(), {d}),
        0xF: (set(), {FLAGS, 7} if word >> 11 & 1 else {FLAGS}),
    }.get(op, (set(), set()))
    return reads, writes


def waits(word):
    """waitp, waitt or waite."""
    return word >> 12 == 9 and not word >> 5 & 1 or word & 0xF180 == 0xA000 or word >> 12 == 15 and not word >> 10 & 1


def loop(name, look, seen, between, free, steps):
    """Lines of a loop that looks with `look`, goes to `seen` if it finds it, and does `between` instructions of work from one look to
    the next, until the deadline. The jump back is in the place of one of them."""
    work = [line.format(free) for line in STEP] * steps
    assert len(work) % between == between - 1, "the last look would be later than the others"
    lines = [f"{name}:"]
    for k in range(0, len(work) + 1, between):
        lines += [look, f"bnz {seen}", *work[k:k + between]]
    return [*lines, f"bndue {name}"]


def place(slot):
    """Item of a slot: before it, or in it, written ~item."""
    return slot if slot >= 0 else ~slot


class Text:
    """A program as a list of items: directives, labels (`name:`) and instructions, and what is known of each one."""

    def __init__(self, source, **options):
        self.items, self.options = [], options
        for line in source.splitlines():
            line = line.split(";")[0].strip()
            while found := re.match(r"(\w+):\s*(.*)", line):
                self.items.append(found[1] + ":")
                line = found[2]
            if line:
                self.items.append(line)
        self.read()

    def read(self):
        self.program = asm.assemble("\n".join(self.items), **self.options)
        self.at = [line - 1 for line in self.program.lines]                 # word -> item
        self.first = {item: pc for pc, item in reversed(list(enumerate(self.at)))}
        self.labels = {item[:-1]: n for n, item in enumerate(self.items) if item.endswith(":")}
        self._live()

    def _live(self):
        """For each word, what somebody may still read: registers and flags."""
        words, names = self.program.words, self.program.names
        plain = " ".join(item for pc, item in ((pc, self.items[n]) for pc, n in enumerate(self.at)) if words[pc] >> 12 not in (4, 5, 14))
        jumps = " ".join(self.items[n] for pc, n in enumerate(self.at) if words[pc] >> 12 in (4, 5, 14))
        used = lambda label, text: re.search(rf"\b{label}\b", text)                                     # noqa: E731
        taken = {names[label]["value"] for label in self.labels if used(label, plain) or not used(label, jumps)}
        follow = []
        for pc, word in enumerate(words):
            op, d, target = word >> 12, word >> 9 & 7, (pc + (word & 255) - (word & 256)) & 1023
            if op == 4 and d == 7:
                follow.append(taken | {k + 1 for k, other in enumerate(words) if other >> 12 == 14 and other >> 9 & 7 == word >> 6 & 7})
            else:
                follow.append({target} if op == 14 or op == 4 and d == 0 else {target, pc + 1} if op in (4, 5) else {pc + 1})
        self.live, changed = [frozenset()] * len(words), True
        while changed:
            changed = False
            for pc in reversed(range(len(words))):
                reads, writes = effects(words[pc])
                after = frozenset().union(*(self.live[k] if k < len(words) else EVERYTHING for k in follow[pc]))
                now = frozenset(reads | after - writes)
                if now != self.live[pc]:
                    self.live[pc], changed = now, True

    def needed(self, item):
        """What may not change just before this item."""
        while item < len(self.items) and item not in self.first:
            item += 1
        return self.live[self.first[item]] if item < len(self.items) else EVERYTHING

    def poll(self, places):
        """Waits that become a loop with work. `places`: label or text of the waits -> instructions of work from one look to the next."""
        for name, between in places.items():
            found = [self.labels[name] + 1] if name in self.labels else [n for n, item in enumerate(self.items) if item == name]
            assert found, f"no {name}"
            for item in reversed(found):
                text = self.items[item]
                look = text.replace("waitp", "tstp").replace("waite", "teste")
                free = min(set(range(8)) - self.needed(item) - ({7} if "get" in text else set()))
                work = [line.format(f"r{free}") for line in STEP] * between
                work = work[:len(STEP) * next(k for k in range(1, between + 1) if len(STEP) * k % between == 0)]
                loop_, seen = (re.sub(r"\W", "", f"{word}_{name}_{item}") for word in ("look", "seen"))
                lines = [f"{loop_}:"]
                for k in range(0, len(work), between):
                    lines += [*work[k:k + between], look, f"bnz {seen}"]
                lines[-1] = f"bz {loop_}"
                self.items[item:item + 1] = [*lines, f"{seen}:"]
                self.read()

    def fill(self, room, often=None):
        """Steps in the place of `nop`, and up to `room[item]` instructions more before some items. If the memory is not enough, first
        where the program comes more `often`."""
        stretches, stretch = [], []
        for item, text in enumerate(self.items):
            stretch += [item] * min(room.get(item, 0), LONGEST)
            if text == "nop":
                stretch.append(~item)
            if text.endswith(":") or text.startswith(("jmp ", "jr ", "ret")):
                stretches.append(stretch)
                stretch = []
        steps = []
        for stretch in stretches:
            while len(stretch) >= len(STEP):
                found = self._step(stretch)
                if not found:
                    stretch = stretch[1:]
                    continue
                more = [slot for slot in found[1] if slot >= 0]
                steps.append((min([often[slot] for slot in more], default=float("inf")), *found))
                for slot in found[1]:
                    stretch.remove(slot)
                stretch = [slot for slot in stretch if place(slot) >= place(found[1][-1])]
        steps.sort(key=lambda step: -step[0])
        before = self.items
        while True:
            new = {}
            for _, free, chosen in sorted(steps, key=lambda step: [place(slot) for slot in step[2]]):
                for line, slot in zip(STEP, chosen):
                    new.setdefault(slot, []).append(line.format(f"r{free}"))
            self.items = []
            for item, text in enumerate(before):
                self.items += [*new.get(item, []), *new.get(~item, [text])]
            try:
                self.read()
                if len(self.program.words) <= SPACE:
                    return
                why = ValueError(f"{len(self.program.words)} words do not fit in {SPACE}")
            except asm.AsmError as error:                   # a jump that is too long
                why = error
            if not steps or steps[-1][0] == float("inf"):
                raise why
            steps.pop()

    def _step(self, slots):
        """A register and three places for a step that starts in the first slot."""
        middle = next((k for k in range(1, len(slots) - 1) if FLAGS not in self.needed(place(slots[k]))), None)
        if middle is None:
            return None
        chosen = [slots[0], slots[middle], slots[middle + 1]]
        busy = set()
        for item in range(place(chosen[0]), place(chosen[2]) + 1):
            busy |= self.needed(item)
            if item in self.first and item < place(chosen[2]):
                busy |= effects(self.program.words[self.first[item]])[1]
        free = sorted(set(range(8)) - busy)
        return (free[0], chosen) if free else None


class Work:
    """The work of thread 0 in all the runs inside `with work:`. First `learn` is true: it only notes how long each wait lasts. Then
    `settle` puts the steps before the waits. While `watch` is true it follows the program, which takes time, and the sum has to be right."""
    now = None

    def __init__(self, polls=None, modules=(), edit=None):
        """`edit`: what to change in the source of a program of examples/ before all this."""
        self.polls, self.modules, self.edit = polls or {}, modules, edit
        self.text, self.learn, self.watch, self.holds, self.steps, self.shares = None, True, True, {}, 0, {}

    # ---- the program
    def assemble(self, source, *_, **options):
        if self.text is None:
            self.text = Text(self.edit(source) if self.edit else source, **options)
            self.text.poll(self.polls)
            self.text.fill({})
            self._pcs()
        return self.text.program

    def _pcs(self):
        text = self.text
        self.stores = {pc for pc, item in enumerate(text.at) if re.fullmatch(r"st r\d, PAIR\.0", text.items[item])}
        self.waits = {pc for pc, word in enumerate(text.program.words) if waits(word)}

    def settle(self):
        """Room before a wait: what the shortest wait lasted, of those that come through that place."""
        text, room, often = self.text, {}, {}
        for pc in {pc for pc, _ in self.holds}:
            item, given = text.at[pc], 0
            if text.program.words[pc] >> 12 != 10:          # an event, which can come earlier another time
                continue
            first = item
            while text.items[first - 1].endswith(":"):
                first -= 1
            for gap in range(item, first - 1, -1):          # before the wait, and before each of its labels
                through = [hold for (wait, entry), hold in self.holds.items() if wait == pc and entry < gap]
                if through:
                    room[gap] = max(0, min(shortest for shortest, _ in through) - given)
                    often[gap] = sum(count for _, count in through)
                    given += room[gap]
        text.fill(room, often)
        self._pcs()
        self.learn = False

    # ---- a run
    async def follow(self, chip):
        """Looks at each instruction of the thread."""
        text, last, hold, entry, clock = self.text, None, 0, None, chip.clock
        self.steps, clock = 0, clock + 4 - clock % 4 + 2
        while True:
            await Timer(round(chip.time_of(clock) + chip.period / 2) - ps(), "ps")
            clock += 4
            pc = chip.transport.history()[0]
            text = self.text
            if text is None or pc < 0:
                last = None
                continue
            self.steps += pc in self.stores
            if self.learn and pc != last:
                if last in self.waits and entry is not None:
                    key = last, entry
                    shortest, count = self.holds.get(key, (hold, 0))
                    self.holds[key] = min(shortest, hold), count + 1
                hold, entry = 0, self._entry(last, pc) if pc in self.waits and last is not None else None
            elif self.learn:
                hold += 1
            last = pc

    def _entry(self, last, pc):
        """The item after which the program came to this wait."""
        text = self.text
        word, item = text.program.words[last], text.at[last]
        if word >> 12 in (4, 5, 14) and pc != last + 1:
            label = text.items[item].split()[-1]
            if label in text.labels:
                return text.labels[label]
            item = text.at[pc]                              # jr: the first of its labels
            while text.items[item - 1].endswith(":"):
                item -= 1
        return item

    async def check(self, chip):
        """The sum has to be that of all the steps."""
        await chip.stop(0)
        await Timer(1, "us")
        total = await chip.read(0, SUM)
        assert total == 7 * self.steps & 0xFFFF, f"the work is wrong: {total}, and not 7 times {self.steps}"

    def __enter__(self):
        Work.now = self
        self.kept = [(asm, "assemble_file", asm.assemble_file)]
        self.kept += [(module, name, getattr(module, name)) for module in self.modules for name in ("assemble_file", "assemble")
                      if hasattr(module, name)]
        self.kept += [(Chip, name, getattr(Chip, name)) for name in ("__aenter__", "__aexit__")]
        enter, leave, work = Chip.__aenter__, Chip.__aexit__, self

        async def start(chip):
            result = await enter(chip)
            if work.watch:
                chip.spawn(work.follow(chip))
            return result

        async def stop(chip, *error):
            try:
                if work.watch and not error[0]:
                    await work.check(chip)
            finally:
                await leave(chip, *error)
        for module, name, _ in self.kept[:-2]:
            if name == "assemble":
                setattr(module, name, lambda source, *_: work.assemble(source))
            else:
                setattr(module, name, lambda path, defines=None, pins=None: work.assemble(path.read_text(), defines=defines, pins=pins))
        Chip.__aenter__, Chip.__aexit__ = start, stop
        return self

    def __exit__(self, *error):
        Work.now = None
        for module, name, value in self.kept:
            setattr(module, name, value)


def make(source):
    """A program of this folder, with the work if there is any."""
    return Work.now.assemble(source) if Work.now else asm.assemble(source)


class Window:
    """Counts from here to `stop` what share of its time the thread has for the steps."""

    def __init__(self, chip, name="busy"):
        self.chip, self.name, self.clock, self.steps = chip, name, chip.clock, Work.now and Work.now.steps

    def stop(self):
        if Work.now and Work.now.watch:
            Work.now.shares[self.name] = 100 * CLOCKS * (Work.now.steps - self.steps) / (self.chip.clock - self.clock)
