"""Proves that a program is never late. Library (analyse, analyse_file) and command:

    python -m quartet.timing program.s [-D NAME=value] [--pin NAME=PIN] [--paths]

A thread executes one instruction every four clocks whatever the others do (docs/spec.md, section 2). So the time of a
path depends only on its own code and on its waits, and this module follows all the paths of one thread. Each state
holds, for every register and for D = TIME - deadline, the lowest and the highest value that they can have. States are
only ever made wider, so a bound that comes out can be loose and never too good.

What the program cannot know (a word of the host, how long a pin takes) is written next to the instruction, in a
comment that starts with `;@`. sw/TIMING.md has the list. The report repeats every one of them.
"""

import argparse
import random
import re
import sys
from collections import deque

from quartet import isa
from quartet.asm import AsmError, _pairs, assemble, evaluate

TURN = isa.CLOCKS_PER_INSTRUCTION
NEVER = 1 << 40                     # no limit. As D: the deadline is stale, which counts as due for ever
STALE = 0x7FFC                      # from this D on the deadline is stale
FARTHEST = -0x8000 - TURN           # lowest D right after `sync`, `at` or `waitt`: one turn later it still fits
WORD = isa.WORD_MASK
NOTHING = frozenset()

MANY = 300                          # states of one place before they are joined into one
PATIENCE = 30, 300                  # times that a joined state may grow before its limits are given up, and once more if that
                                    # lost the limit of a deadline
STEPS = 300000                      # instructions followed before the analysis gives up

PROVED, LATE, ASSUME, OPEN, ACCEPTED, UNREACHED = "proved", "late", "assume", "open", "accepted", "unreached"
MEANING = {PROVED: "proved", LATE: "CAN BE LATE", ASSUME: "needs an assumption", OPEN: "NOT PROVED",
           ACCEPTED: "may be late, as the source says", UNREACHED: "never reached"}

REASONS = {
    "ld": "line {line}: nothing limits the word that `{text}` loads; add `;@ rN = low..high`",
    "wait": "line {line}: nothing limits the wait of `{text}`; add `;@ wait ..clocks`, or the option `to`",
    "reg": "a register is used before anything sets it",
    "start": "there is a way here without `sync` or `at`",
    "at": "line {line}: `{text}` takes a number that does not come from `now` or from a time stamp",
    "in": "line {line}: `{text}` brings any bits",
    "loop": "line {line}: no limit found for a loop that passes here; add `;@ turns n` to the jump back",
    "flag": "nothing says how old {text} is; add `;@ {text} every clocks` where it is found, and look at "
            "it once before",
    "mark": "there is a way here that does not pass {text}",
}


class NoteError(Exception):
    """A `;@` comment that cannot be read, or that can never be true."""


def up(x):
    """The first turn at x clocks or later."""
    return x if x >= NEVER else -(-x // TURN) * TURN


def down(x):
    return x if x >= NEVER else x // TURN * TURN


def plus(x, clocks):
    return NEVER if x >= NEVER or clocks >= NEVER else x + clocks


# ---------------------------------------------------------------------------
# Values of registers: ("i", low, high, why) a number, ("t", low, high, why) a time stamp, TIME - low..high,
# ("c", address, address, NOTHING) an address of this program, ("f", flags, flags, NOTHING) what `get` found, or one of the numbers of a note with `or`. Two states with
# different addresses or flags are never joined. `why` says which unknown things made the limits.
# ---------------------------------------------------------------------------
def number(low, high=None, why=NOTHING):
    return "i", low, low if high is None else high, why


def anything(*why):
    return "i", 0, WORD, frozenset(why)


def plain(v):
    """The value as a number, when its kind does not matter."""
    return v if v[0] == "i" else number(v[1]) if v[0] == "f" else ("i", 0, WORD, v[3])


def wrapped(low, high, why):
    """A range of a sum or a difference, cut to 16 bits."""
    for turn in (0, WORD + 1, -WORD - 1):
        if 0 <= low + turn and high + turn <= WORD:
            return "i", low + turn, high + turn, why
    return "i", 0, WORD, why


def ones(x):
    return (1 << x.bit_length()) - 1


def alu(fn, d, s, same):
    """Result of op 3, except `now`, `nowh` and `cmp`. d and s are values, same: they are one register."""
    d, s = d if d[0] == "t" else plain(d), s if s[0] in "tc" else plain(s)
    if fn in (0, 1) and d[0] == "t" and s[0] == "i":
        low, high = (-s[2], -s[1]) if fn == 0 else (s[1], s[2])
        return "t", plus(d[1], low), plus(d[2], high), d[3] | s[3]
    if fn == 0 and s[0] == "t" and d[0] == "i":
        return "t", plus(s[1], -d[2]), plus(s[2], -d[1]), d[3] | s[3]
    if fn == 8:
        return s
    a, b = plain(d), plain(s)
    why = a[3] | b[3] if fn < 5 else b[3]
    if fn == 1 and same:
        return number(0)
    if (a[1] == a[2] or fn >= 5) and b[1] == b[2]:
        x, y = a[1], b[1]
        exact = {0: x + y, 1: x - y, 2: x & y, 3: x | y, 4: x ^ y, 5: ~y, 6: y << 1, 7: y >> 1, 9: y << 8 | y >> 8,
                 10: bin(y).count("1") & 1, 15: y >> 4 | y << 12}
        if fn in exact:
            return number(exact[fn] & WORD, why=why)
    if fn == 0:
        return wrapped(a[1] + b[1], a[2] + b[2], why)
    if fn == 1:
        return wrapped(a[1] - b[2], a[2] - b[1], why)
    if fn == 2:
        return "i", 0, min(a[2], b[2]), why
    if fn == 3:
        return "i", max(a[1], b[1]), ones(a[2] | b[2]), why
    if fn == 4:
        return "i", 0, ones(a[2] | b[2]), why
    if fn == 5:
        return "i", WORD - b[2], WORD - b[1], why
    if fn == 6:
        return wrapped(2 * b[1], 2 * b[2], why)
    if fn == 7:
        return "i", b[1] >> 1, b[2] >> 1, why
    if fn == 10:
        return "i", 0, 1, why
    return "i", 0, WORD, why                # swap, own, ror4


def flags_of(v):
    """z and n after an operation with the result v. None: not known."""
    z = 1 if v[1] == v[2] == 0 else 0 if v[1] > 0 else None
    n = 0 if v[2] < 0x8000 else 1 if v[1] >= 0x8000 else None
    return z, n


def flags_of_compare(a, b):
    z = 1 if a[1] == a[2] == b[1] == b[2] else 0 if a[2] < b[1] or a[1] > b[2] else None
    n = 1 if a[2] < b[1] else 0 if a[1] >= b[2] else None
    return z, n


# ---------------------------------------------------------------------------
# Comments that start with ;@
# ---------------------------------------------------------------------------
class Notes:
    """What the comments of a source say, by address of the instruction."""

    def __init__(self, source, program):
        self.values = {}            # address -> [(register, "i" or "t", [(low, high)])]
        self.waits = {}             # address -> (low, high)
        self.every = {}             # address -> {flag: clocks}
        self.down = {}              # address -> [flag]
        self.within = {}            # address -> [(clocks, name)]
        self.accepted = {}          # address -> clocks that it may be late
        self.targets = {}           # address -> [address]
        self.kept = {}              # address of a load -> word of the page that still has what this thread stored
        self.turns = {}             # address -> times
        self.said = []              # (line, text) of all of them
        self.program = program
        last = {}
        for address, line in enumerate(program.lines):
            last[line] = address
        for line, text in enumerate(source.splitlines(), 1):
            for part in text.split(";@")[1:]:
                said = " ".join(part.split(";")[0].split())
                if line not in last:
                    raise NoteError("line %d: `;@ %s` is not next to an instruction" % (line, said))
                self.said.append((line, said))
                try:
                    self.read(last[line], said)
                except NoteError as problem:
                    raise NoteError("line %d: `;@ %s`: %s" % (line, said, problem)) from None

    def value(self, text):
        def resolve(name):
            entry = self.program.names.get(name)
            if entry is None or entry["kind"] == "pin":
                raise NoteError("`%s` is not a number" % name)
            return entry["value"]
        try:
            return evaluate(text, resolve)
        except NoteError:
            raise
        except Exception:
            raise NoteError("cannot read `%s`" % text) from None

    def range(self, text):
        low, dots, high = text.partition("..")
        if not dots:
            return self.value(low), self.value(low)
        low = self.value(low) if low.strip() else 0
        high = self.value(high) if high.strip() else NEVER
        if low > high:
            raise NoteError("the range is empty")
        return low, high

    def read(self, address, said):
        word = self.program.words[address]
        op = word >> 12
        match = re.match(r"(r[0-7]) = kept\Z", said)
        if match:
            if op != 0xB or word >> 6 & 7 != isa.BASE_PAGE or word >> 9 & 7 != isa.REGISTERS[match.group(1)]:
                raise NoteError("only for a load of this register from a fixed word of the page")
            self.kept[address] = word & 0x3F
            return
        match = re.match(r"(r[0-7]|osr|isr) = (now - )?(.+)\Z", said)
        if match:
            ranges = [self.range(part) for part in match.group(3).split(" or ")]
            if not match.group(2) and not all(0 <= low <= high <= WORD for low, high in ranges):
                raise NoteError("a register has 0 to 65535")
            kind = "t" if match.group(2) else "i"
            self.values.setdefault(address, []).append((isa.REGISTERS[match.group(1)], kind, ranges))
            return
        match = re.match(r"wait (.+)\Z", said)
        if match:
            if not (op == 9 and not word & 0x20 or op == 15 and not word & 0x400):
                raise NoteError("only for `waitp` and `waite`")
            low, high = self.range(match.group(1))
            if up(low) > down(high):
                raise NoteError("a wait ends a multiple of 4 clocks after its first look: none is in this range")
            self.waits[address] = low, high
            return
        match = re.match(r"(\S+) every (.+)\Z", said)
        if match and match.group(1) in isa.WAIT_FLAGS:
            clocks = self.value(match.group(2))
            if clocks < 1:
                raise NoteError("at least 1 clock")
            h, bit = isa.WAIT_FLAGS[match.group(1)]
            if op != 15 or word >> 9 & 1 != h or not word >> bit & 1:
                raise NoteError("only for a `waite` or `teste` that looks at this flag")
            self.every.setdefault(address, {})[match.group(1)] = clocks
            return
        match = re.match(r"(\S+) is 0\Z", said)
        if match and match.group(1) in isa.WAIT_FLAGS:
            self.down.setdefault(address, []).append(match.group(1))
            return
        match = re.match(r"within (.+) of (\S+)\Z", said)
        if match:
            name = match.group(2)
            if name not in isa.WAIT_FLAGS and self.program.names.get(name, {}).get("kind") != "label":
                raise NoteError("`%s` is neither a flag nor a label" % name)
            self.within.setdefault(address, []).append((self.value(match.group(1)), name))
            return
        match = re.match(r"may be (?:(.+) )?late\Z", said)
        if match:
            self.accepted[address] = self.value(match.group(1)) if match.group(1) else NEVER
            return
        match = re.match(r"to (.+)\Z", said)
        if match:
            if word >> 9 != 0x27:
                raise NoteError("only for `jr` and `ret`")
            places = []
            for part in match.group(1).split(","):
                low, high = self.range(part)
                if not 0 <= low <= high < len(self.program.words):
                    raise NoteError("outside the program")
                places += range(low, high + 1)
            self.targets[address] = places
            return
        match = re.match(r"turns (.+)\Z", said)
        if match:
            if not (op == 4 and word >> 9 & 7 != 7 or op == 5):
                raise NoteError("only for a jump to a label")
            self.turns[address] = self.value(match.group(1))
            return
        raise NoteError("not understood")


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------
FLAGS = 0x100                       # bit of z and n next to those of the registers
UNUSED = anything()


class State:
    """The thread in the clock in which it looks at the instruction `pc` for the first time.

    r       values of the registers          z, n   flags: 0, 1 or None
    about   where z and n come from: ("value", d, 0), ("compare", d, number) or None
    low, high, rem, why     D = TIME - deadline: its limits, D mod 4 or None, and the unknown things behind `high`
    pending a timed action may be waiting, if D < 0
    looks   for each flag that matters, at most: clocks since the raise that was found last, and since one that was not found
            yet: below 0 while there can be none (`every`)
    marks   for each label that matters: clocks since then, at most
    turns   for each jump with a limit: times that it was taken in a row
    kept    for each word with a note `kept`: the address of this program, or the one number, that was stored there last. Or None
    tie     (register, n): this time stamp is as old as the deadline plus n, because `at` took it. Or None
    """
    __slots__ = ("pc", "r", "z", "n", "about", "low", "high", "rem", "why", "pending", "looks", "marks", "turns",
                 "kept", "tie", "parent", "input", "alive")

    def copy(self):
        new = State()
        for name in State.__slots__[:15]:
            setattr(new, name, getattr(self, name))
        new.parent, new.input, new.alive = self, None, True
        return new

    def set(self, register, value):
        r = list(self.r)
        r[register] = value
        self.r = tuple(r)
        if self.about and self.about[1] == register:
            self.about = None
        if self.tie and self.tie[0] == register:
            self.tie = None

    def let_pass(self, low, high):
        """Time for everything except D."""
        if high:
            self.r = tuple(("t", plus(v[1], low), plus(v[2], high), v[3]) if v[0] == "t" else v for v in self.r)
            self.looks = tuple((plus(a, high), plus(b, high)) for a, b in self.looks)
            self.marks = tuple(plus(a, high) for a in self.marks)

    def put_deadline(self, low, high, rem, why):
        """D right after the deadline moved, as a number of 16 bits with sign."""
        for turn in (0, WORD + 1, -WORD - 1):
            if FARTHEST <= low + turn and (high + turn < STALE or turn == 0 and high >= NEVER):
                self.low, self.high, self.rem, self.why = plus(low, turn), plus(high, turn), rem, why
                if turn:
                    self.tie = None
                return
        self.low, self.high, self.rem, self.why, self.tie = FARTHEST, NEVER, rem, why, None

    def next(self, pc):
        """One turn later, at another instruction."""
        self.pc = pc
        self.let_pass(TURN, TURN)
        self.low, self.high = plus(self.low, TURN), plus(self.high, TURN)
        self.settle()
        return self

    def settle(self):
        if self.rem is not None:
            if self.low < STALE:
                self.low += (self.rem - self.low) % TURN
            if self.high < STALE:
                self.high -= (self.high - self.rem) % TURN
        if self.low >= STALE:
            self.low = NEVER
        if self.high >= STALE:
            self.high = NEVER
        if self.low >= 0:
            self.pending = False            # performed in the clock of the deadline, before this instruction
        if self.tie:
            register, more = self.tie
            kind, low, high, why = self.r[register]
            if self.low >= NEVER or abs(more) > WORD:
                self.tie = None
            elif max(low, self.low + more) <= min(high, plus(self.high, more)):
                r = list(self.r)
                r[register] = kind, max(low, self.low + more), min(high, plus(self.high, more)), why
                self.r = tuple(r)

    def key(self):
        kinds = tuple(v[:2] if v[0] in "cf" else v[0] for v in self.r)
        return self.pc, kinds, self.z, self.n, self.about, self.pending, self.turns, self.kept

    def inside(self, other):
        if self.high > other.high or self.low < other.low:
            return False
        if other.rem not in (None, self.rem) or other.tie not in (None, self.tie):
            return False
        for a, b in zip(self.r, other.r):
            if a is not b and (a[1] < b[1] or a[2] > b[2]):
                return False
        if self.looks and not all(a <= b for mine, its in zip(self.looks, other.looks) for a, b in zip(mine, its)):
            return False
        return not self.marks or all(a <= b for a, b in zip(self.marks, other.marks))

    def joined(self, other, give_up):
        """The state that holds both. give_up: what has to grow loses its limit."""
        new = (self if self.high >= other.high else other).copy()
        new.parent = new.parent.parent
        new.why = self.why | other.why
        new.low, new.high = min(self.low, other.low), max(self.high, other.high)
        new.rem = self.rem if self.rem == other.rem else None
        new.tie = self.tie if self.tie == other.tie else None
        r = []
        for a, b in zip(self.r, other.r):
            low, high = min(a[1], b[1]), max(a[2], b[2])
            if give_up and a[0] == "i":
                low, high = low if low == a[1] else 0, high if high == a[2] else WORD
            elif give_up and a[0] == "t":
                low, high = low if low == a[1] else -NEVER, high if high == a[2] else NEVER
            r.append((a[0], low, high, a[3] | b[3]))
        new.r = tuple(r)

        def most(a, b):
            return a if b <= a else NEVER if give_up else b
        new.looks = tuple(tuple(map(most, mine, its)) for mine, its in zip(self.looks, other.looks))
        new.marks = tuple(most(a, b) for a, b in zip(self.marks, other.marks))
        if give_up and (new.high > self.high or new.low < self.low):
            new.low = self.low if new.low == self.low else -0x8000
            new.high = self.high if new.high == self.high else NEVER
            new.why |= {("loop", self.pc)}
        return new


class Check:
    """One thing to prove: kind is "action", "wait", "lost" or "within"."""

    def __init__(self, kind, pc, line, limit, name=None):
        self.kind, self.pc, self.line, self.limit, self.name = kind, pc, line, limit, name
        self.worst = None               # highest value seen
        self.state = None               # the state with it
        self.sure = None                # (value, state), the highest one with limits that are all known
        self.status = UNREACHED
        self.reasons = []
        self.example = None             # Example, if the status is LATE

    @property
    def slack(self):
        """Clocks that are left in the worst case. None without a number."""
        return None if self.worst is None or self.kind == "lost" or self.worst >= NEVER else self.limit - self.worst


class Example:
    """Inputs that take the thread to the worst case: registers and D at the start, and one entry for each instruction
    that takes something from outside: (address, kind, hold, value), and for `waite` and `teste` also the age of every
    flag of `flags` that was found, 0 for the others."""

    def __init__(self, first, last, value):
        self.registers = [v[1] for v in first.r]
        self.behind = first.low
        self.value = value
        self.inputs, self.path = [], []
        self.again = -1                 # times that it has come to the place after the last input, before this one
        state = last
        while state is not None:
            self.path.append(state.pc)
            self.again += not self.inputs and state.pc == last.pc
            if state.input:
                self.inputs.append(state.input)
            state = state.parent
        self.inputs.reverse()
        self.path.reverse()


class Broken(Exception):
    """The analysis does not know where the program goes."""


class Analysis:
    """Result: checks (list of Check), notes, broken (None or why nothing could be proved), steps."""

    def __init__(self, source, program, examples=True):
        self.source, self.program = source.splitlines(), program
        self.words = program.words
        self.notes = Notes(source, program)
        names = [name for _, _, name in self.requirements()]
        every = {flag for flags in self.notes.every.values() for flag in flags}
        self.flags = [flag for flag in isa.WAIT_FLAGS if flag in every or flag in names
                      or flag.endswith(".EV0") and self.reads_capture(flag)]
        self.labels = sorted({name for name in names if name not in isa.WAIT_FLAGS})
        self.label_at = {}
        for index, name in enumerate(self.labels):
            self.label_at.setdefault(program.names[name]["value"], []).append(index)
        # An age over this is as good as no age: it breaks every `within`.
        self.horizon = [WORD if flag.endswith(".EV0") and self.reads_capture(flag) else
                        2 * max([0] + [n for _, n, name in self.requirements() if name == flag]) for flag in self.flags]
        self.slots = sorted(set(self.notes.kept.values()))
        self.jumps = sorted(self.notes.turns)
        self.rows = [self.row(jump) for jump in self.jumps]
        self.needed = self.liveness()
        self.steps = 0
        self.attempt(PATIENCE[0])
        if not self.broken and any(self.gave_up(check) for check in self.checks.values()):
            before = self.checks, self.states
            self.attempt(PATIENCE[1])
            if self.broken:
                self.checks, self.states, self.broken = *before, None
        self.judge(examples)

    def attempt(self, patience):
        self.patience, self.checks, self.states, self.broken = patience, {}, {}, None
        self.make_checks()
        end = self.steps + STEPS
        try:
            self.explore(end)
        except Broken as problem:
            self.broken = str(problem)

    def gave_up(self, check):
        """Nothing limits it, because a joined state lost its limits in a loop."""
        return check.worst is not None and check.worst >= NEVER > self.notes.accepted.get(check.pc, 0) and any(
            kind == "loop" for kind, _ in check.state.why)

    def requirements(self):
        return [(pc, clocks, name) for pc, items in sorted(self.notes.within.items()) for clocks, name in items]

    def row(self, jump):
        """(target of the jump, addresses from which it can come again without a new start there). The count of `turns` is
        for one visit to the loop: it starts again when the thread comes to the target in another way, or leaves."""
        word = self.words[jump]
        target = jump + (word & 0xFF) - (word & 0x100)
        before = {}
        for pc, other in enumerate(self.words):
            for place in self.uses(pc, other)[2]:
                before.setdefault(place, []).append(pc)
        inside, work = {jump}, [jump]
        while work:
            place = work.pop()
            new = [] if place == target else [pc for pc in before.get(place, ()) if pc not in inside]
            inside.update(new)
            work += new
        return target, inside

    def reads_capture(self, flag):
        code = isa.BASE_SHORT << 6 | isa.SHORT_SPACES[flag.split(".")[0]][0] << 4 | isa.LU_CAP
        return any(word >> 12 == 0xB and word & 0x1FF == code for word in self.words)

    def make_checks(self):
        for pc, word in enumerate(self.words):
            kinds = []
            if word >> 12 == 6 and word & 0x40 or word >> 12 == 8 and word & 0x20:
                kinds = [("action", 0), ("lost", 0)]
            elif word >> 12 == 0xA and word >> 7 & 3 == 0:
                kinds = [("wait", TURN - 1)]
            elif word >> 12 == 0xA and word >> 7 & 3 in (1, 2):
                kinds = [("lost", 0)]
            for kind, limit in kinds:
                self.checks[pc, kind, None] = Check(kind, pc, self.program.lines[pc], limit)
        for pc, clocks, name in self.requirements():
            self.checks[pc, "within", name] = Check("within", pc, self.program.lines[pc], clocks, name)

    # -- what matters later ----------------------------------------------
    def uses(self, pc, word):
        """(registers that can change a time, registers that it writes, next addresses), one bit for each register,
        FLAGS for z and n, and one for each word with a note `kept`. What only an address or a data word depends on is not there."""
        op, d, s = word >> 12, 1 << (word >> 9 & 7), 1 << (word >> 6 & 7)
        near = pc + (word & 0xFF) - (word & 0x100)
        uses, writes, after = 0, 0, [pc + 1]
        if op == 1:
            uses, writes = d if word & 0x100 else 0, d
        elif op == 2:
            uses, writes = d, d | FLAGS
        elif op == 3:
            fn = word & 0xF
            uses = d | s if fn < 5 or fn == 13 else 0 if fn in (11, 12) else s
            writes = FLAGS if fn == 13 else d | (FLAGS if fn < 8 or fn == 10 else 0)
        elif op == 4:
            kind = word >> 9 & 7
            if kind == 7:
                returns = [at + 1 for at, other in enumerate(self.words) if other >> 12 == 0xE]
                return s, 0, returns + self.notes.targets.get(pc, [])
            uses, after = FLAGS if 1 <= kind <= 4 else 0, [near] if kind == 0 else [near, pc + 1]
        elif op == 5:
            uses, writes, after = d, 0, [near, pc + 1]
        elif op in (6, 7):
            uses = writes = 1 << op
        elif op == 9:
            writes = FLAGS
        elif op == 0xA:
            uses = d
        elif op == 0xB:
            uses, writes = self.slot_bit(self.notes.kept.get(pc)), d
        elif op == 0xC and s == 1 << isa.BASE_PAGE:
            writes = self.slot_bit(word & 0x3F)
            uses = d if writes else 0
        elif op == 0xD:
            uses, writes = d, FLAGS
        elif op == 0xE:
            writes, after = d, [near]
        elif op == 0xF:
            writes = FLAGS | (0x80 if word & 0x800 else 0)
        return uses, writes, after

    def slot_bit(self, index):
        return 2 * FLAGS << self.slots.index(index) if index in self.slots else 0

    def liveness(self):
        """For each address, what a later jump or deadline can depend on. The rest is forgotten, which only makes a
        state wider."""
        table = [self.uses(pc, word) for pc, word in enumerate(self.words)]
        always = [op >> 12 in (4, 5, 0xA) for op in self.words]
        for pc, items in self.notes.values.items():
            for register, *_ in items:
                table[pc] = table[pc][0] | 1 << register, table[pc][1], table[pc][2]
                always[pc] = True
        needed = [0] * len(table)
        changed = True
        while changed:
            changed = False
            for pc in range(len(table) - 1, -1, -1):
                uses, writes, after = table[pc]
                later = 0
                for place in after:
                    later |= needed[place] if 0 <= place < len(table) else 0
                new = later & ~writes | (uses if always[pc] or later & writes else 0)
                if new != needed[pc]:
                    needed[pc], changed = new, True
        return needed

    def forget(self, state):
        needed = self.needed[state.pc] if 0 <= state.pc < len(self.needed) else 0
        state.r = tuple(v if needed >> i & 1 else UNUSED for i, v in enumerate(state.r))
        if state.tie and not needed >> state.tie[0] & 1:
            state.tie = None
        if not needed & FLAGS:
            state.z = state.n = state.about = None
        state.kept = tuple(at if needed & 2 * FLAGS << i else None for i, at in enumerate(state.kept))
        if self.flags:
            state.looks = tuple((age if age <= most else NEVER, since) for (age, since), most in zip(state.looks, self.horizon))

    # -- all the paths ---------------------------------------------------
    def first(self):
        state = State()
        state.pc = 0
        state.r = (anything(("reg", 0)),) * 8
        state.z = state.n = state.about = state.rem = state.tie = state.parent = state.input = None
        state.low, state.high, state.why = -0x8000, NEVER, frozenset([("start", 0)])
        state.pending, state.alive = False, True
        state.looks = ((NEVER, NEVER),) * len(self.flags)
        state.marks = (NEVER,) * len(self.labels)
        state.turns = (0,) * len(self.jumps)
        state.kept = (None,) * len(self.slots)
        return state

    def explore(self, end):
        self.work = deque()
        self.add(self.first())
        while self.work:
            state = self.work.popleft()
            if not state.alive:
                continue
            self.steps += 1
            if self.steps > end:
                raise Broken("the program has too many different states")
            for new in self.step(state, self.record):
                self.add(new)

    def add(self, state):
        self.forget(state)
        place = self.states.setdefault(state.key(), [[], 0])
        known, grown = place
        low, high = state.low, state.high
        for other in reversed(known):
            if other.high >= high and other.low <= low and state.inside(other):
                return
        if grown or len(known) >= MANY:
            for other in known:
                other.alive = False
                state = other.joined(state, grown > self.patience)
            known.clear()
            place[1] += 1
        known.append(state)
        self.work.append(state)

    def record(self, kind, state, value, name=None):
        check = self.checks[state.pc, kind, name]
        if check.worst is None or value > check.worst or value == check.worst and len(state.why) < len(check.state.why):
            check.worst, check.state = value, state
        sure = value < NEVER if kind == "within" else kind == "lost" or not state.why
        if sure and (check.sure is None or value > check.sure[0]):
            check.sure = value, state

    # -- one instruction -------------------------------------------------
    def step(self, state, tell, pick=None):
        """States after the instruction. tell(kind, state, value, name) gets what has to be checked. With `pick` every
        value is one number, and pick(low, high, step) chooses what comes from outside."""
        pc = state.pc
        if not 0 <= pc < len(self.words):
            raise Broken("the program runs past its end, from line %d" % self.program.lines[state.parent.pc])
        word = self.words[pc]
        op = word >> 12
        result = []

        def done(new, target=pc + 1):
            """End of the instruction, in the clock in which it executes."""
            for clocks, name in self.notes.within.get(pc, ()):
                age = new.looks[self.flags.index(name)][0] if name in self.flags else new.marks[self.labels.index(name)]
                tell("within", state, age, name)
            if pc in self.notes.down:
                new.looks = tuple((age, min(since, 0)) if name in self.notes.down[pc] else (age, since)
                                  for name, (age, since) in zip(self.flags, new.looks))
            if pc in self.label_at:
                new.marks = tuple(0 if i in self.label_at[pc] else age for i, age in enumerate(new.marks))
            news = [new]
            for register, kind, ranges in self.notes.values.get(pc, ()):
                news = [one for new in news for one in self.assume(new, register, kind, ranges, pick)]
            if self.jumps:
                turns = tuple(0 if target == start and pc != jump or target not in inside else count
                                  for count, jump, (start, inside) in zip(new.turns, self.jumps, self.rows))
            for new in news:
                if self.jumps:
                    new.turns = turns
                result.append(new.next(target))

        if op == 4 or op == 5:
            self.jump(state, word, done, pick)
        elif op == 9 or op == 15:
            self.wait(state, word, done, pick)
        elif op == 0xA and word >> 7 & 3 != 3:
            self.deadline(state, word, done, tell)
        else:
            new = state.copy()
            target = self.work_on(new, word, tell, state, pick)
            done(new, pc + 1 if target is None else target)
        return result

    def assume(self, new, register, kind, ranges, pick):
        """The states with what a note says: one for each of its ranges that can be true."""
        value = new.r[register]
        loaded = pick and new.input and new.input[1] == "load" and register == self.words[new.pc] >> 9 & 7
        if loaded and value[0] == "i":
            pass                                # `load` took any number: it is chosen again here
        elif kind == value[0]:
            ranges = [(max(low, value[1]), min(high, value[2])) for low, high in ranges]
        elif value[0] != "i" or value[1] == value[2] and not pick:
            ranges = []
        ranges = [(low, high) for low, high in ranges if low <= high]
        if not ranges:
            if pick:
                raise NoteError("no")
            raise NoteError("line %d: what `;@` says of r%d is not true" % (self.program.lines[new.pc], register))
        if pick:
            low, high = ranges[pick(0, len(ranges) - 1, 1) if len(ranges) > 1 else 0]
            low = high = pick(low, min(high, WORD), 1)
            if loaded:
                new.input = new.input[:3] + ((low,) if kind == "i" else (-low,))
            ranges = [(low, high)]
        news = [new]
        for _ in ranges[1:]:
            other = new.copy()
            other.parent, other.input = new.parent, new.input
            news.append(other)
        for one, (low, high) in zip(news, ranges):
            alone = kind == "i" and len(ranges) > 1 and low == high             # as what `get` found: never joined with others
            one.set(register, ("f" if alone else kind, low, high, NOTHING))
        return news

    def outside(self, new, kind, low, high, why, pick, hold=0):
        """A number that comes from outside."""
        if not pick:
            return "i", low, high, frozenset([why])
        value = pick(low, high, 1)
        new.input = (new.pc, kind, hold, value)
        return number(value)

    def work_on(self, new, word, tell, state, pick):
        """Instructions that take one turn and go on to the next one. Returns the target of `jal`."""
        op, d, s, imm, pc = word >> 12, word >> 9 & 7, word >> 6 & 7, word & 0xFF, new.pc
        r = new.r
        timed = op == 6 and word & 0x40 or op == 8 and word & 0x20
        if timed:
            tell("action", state, state.high, None)
            tell("lost", state, int(state.pending), None)
            new.pending = state.low < 0
        if op == 1:
            old = plain(r[d])
            if not word & 0x100:
                new.set(d, number(imm))
            elif old[1] >> 8 == old[2] >> 8:
                new.set(d, number(imm << 8 | old[1] & 0xFF, imm << 8 | old[2] & 0xFF, old[3]))
            else:
                new.set(d, number(imm << 8, imm << 8 | 0xFF, old[3]))
        elif op == 2:
            if word & 0x100:
                new.set(d, alu(2, r[d], number(imm), False))
            else:
                new.set(d, alu(0, r[d], number(imm), False) if imm < 0x80 else alu(1, r[d], number(0x100 - imm), False))
            self.result(new, d)
        elif op == 3:
            fn = word & 0xF
            if fn == 11:
                new.set(d, ("t", 0, 0, NOTHING))
            elif fn == 12:
                new.set(d, self.outside(new, "high", 0, WORD, ("reg", 0), pick))
            elif fn == 13:
                a, b = plain(r[d]), plain(r[s])
                new.z, new.n = flags_of_compare(a, b)
                new.about = ("compare", d, b[1]) if b[1] == b[2] else None
                if d == s:
                    new.z, new.n, new.about = 1, 0, None
            elif fn == 14:
                low = plain(r[s])
                if low[1] != low[2] or not pick:
                    new.set(d, number(0, isa.MEM_WORDS - 1, low[3]))
                else:
                    new.set(d, number(low[1] & 0xFF))           # thread 0
            else:
                new.set(d, alu(fn, r[d], r[s], d == s))
                if state.tie and state.tie[0] == d and fn < 2 and r[s][0] == "i" and r[s][1] == r[s][2]:
                    new.tie = d, state.tie[1] + (r[s][1] if fn else -r[s][1])       # it is a time stamp, see `at`
                if fn < 8 or fn == 10:
                    self.result(new, d)
        elif op == 6 or op == 7:
            count = 4 if word & 0x10 and not timed else 1
            register = 6 if op == 6 else 7
            old = plain(r[register])
            bits = 0
            if op == 7:
                bits = self.outside(new, "in", 0, (1 << count) - 1, ("in", pc), pick)[1]
            if old[1] == old[2] and (op == 6 or pick):
                x = old[1]
                new.set(register, number((x << count | bits) & WORD if word & 0x80 else
                                         x >> count | bits << 16 - count, why=old[3]))
            elif op == 6 and (not word & 0x80 or old[1] >> 16 - count == old[2] >> 16 - count):
                # the bits that leave are the same in the whole range, or they are the lowest ones
                low, high = (x << count & WORD if word & 0x80 else x >> count for x in old[1:3])
                new.set(register, number(low, high, old[3]))
            else:
                new.set(register, anything(*(old[3] if op == 6 else [("in", pc)])))
        elif op == 0xB:
            at = new.kept[self.slots.index(self.notes.kept[pc])] if pc in self.notes.kept else None
            new.set(d, self.load(new, word, pick) if at is None else at)
        elif op == 0xC and s == isa.BASE_PAGE and imm & 0x3F in self.slots:
            at = (*r[d][:3], NOTHING) if r[d][0] == "c" or r[d][0] == "i" and r[d][1] == r[d][2] else None
            new.kept = tuple(at if index == imm & 0x3F else old for index, old in zip(self.slots, new.kept))
        elif op == 0xD:
            a = plain(r[d])
            if word & 0x100:
                seen = alu(2, a, number(imm), False)
                new.z, new.n = flags_of(seen)
                new.about = None
            else:
                new.z, new.n = flags_of_compare(a, number(imm))
                new.about = ("compare", d, imm)
        elif op == 0xE:
            new.set(d, ("c", pc + 1, pc + 1, NOTHING))
            return pc + (word & 0xFF) - (word & 0x100)
        return None

    @staticmethod
    def result(new, d):
        v = plain(new.r[d])
        new.z, new.n = flags_of(v)
        new.about = ("value", d, 0) if new.r[d][0] == "i" else None

    def load(self, new, word, pick):
        space, register = word >> 4 & 3, word & 0xF
        if word >> 6 & 7 == isa.BASE_SHORT:
            if space == isa.SHORT_SPACES["SYS"][0] and register == isa.SYS_REGS.index("TIMEL"):
                return "t", 0, 0, NOTHING
            flag = {0: "LU.EV0", 1: "LUX.EV0"}.get(space)
            if flag and register == isa.LU_CAP and flag in self.flags:
                age = new.looks[self.flags.index(flag)][0]
                if age < NEVER:
                    if not pick:
                        return "t", 1, age, NOTHING
                    age = pick(1, age, 1)
                    new.input = (new.pc, "load", 0, -age)
                    return "t", age, age, NOTHING
        return self.outside(new, "load", 0, WORD, ("ld", new.pc), pick)

    # -- jumps -----------------------------------------------------------
    def jump(self, state, word, done, pick):
        pc, d = state.pc, word >> 9 & 7
        target = pc + (word & 0xFF) - (word & 0x100)

        def go(new, taken):
            if new is None:
                return
            if pc in self.notes.turns:
                index = self.jumps.index(pc)
                count = new.turns[index] + 1 if taken else 0
                if count > self.notes.turns[pc]:
                    return
                new.turns = new.turns[:index] + (count,) + new.turns[index + 1:]
            done(new, target if taken else pc + 1)

        if word >> 12 == 5:
            old = plain(state.r[d])
            if old[2] > 1 or old[1] == 0:
                new = state.copy()
                low, high = (old[1] - 1, old[2] - 1) if old[1] > 0 else (0, WORD)
                new.set(d, number(max(low, 1), high, old[3]))
                go(new, True)
            if old[1] <= 1 <= old[2]:
                new = state.copy()
                new.set(d, number(0))
                go(new, False)
        elif d == 7:
            value = state.r[word >> 6 & 7]
            if value[0] == "c":
                done(state.copy(), value[1])
            elif pc in self.notes.targets:
                for place in self.notes.targets[pc]:
                    new = state.copy()
                    if pick:
                        new.input = (pc, "jump", 0, place)
                    done(new, place)
            else:
                raise Broken("line %d: nothing says where `%s` goes; add `;@ to label, label`" % self.at(pc))
        elif d == 0:
            go(state.copy(), True)
        elif d in (5, 6):
            go(self.when_due(state, True), d == 5)
            go(self.when_due(state, False), d == 6)
        else:
            for value in (0, 1):
                go(self.when_flag(state, "z" if d in (1, 2) else "n", value), value == (d in (1, 3)))

    @staticmethod
    def when_due(state, due):
        new = state.copy()
        rem = state.rem
        if due:
            if state.high < 0:
                return None
            new.low = max(state.low, 0 if rem is None else rem)
            new.settle()
        else:
            if state.low >= 0:
                return None
            most = -1 if rem is None else rem - TURN
            if state.high > most:
                new.high, new.why = most, NOTHING
        return new

    @staticmethod
    def when_flag(state, name, value):
        """The state if the flag has this value, or None. What it says of the register counts too."""
        known = getattr(state, name)
        if known is not None:
            return state.copy() if known == value else None
        new = state.copy()
        setattr(new, name, value)
        if not state.about:
            return new
        kind, d, k = state.about
        old = state.r[d]
        low, high = old[1], old[2]
        if name == "z":
            if value:
                low, high = max(low, k), min(high, k)
            else:
                low, high = low + (low == k), high - (high == k)
        elif kind == "value":
            low, high = (max(low, 0x8000), high) if value else (low, min(high, 0x7FFF))
        else:
            low, high = (low, min(high, k - 1)) if value else (max(low, k), high)
        if low > high:
            return None
        r = list(state.r)
        r[d] = ("i", low, high, old[3])
        new.r = tuple(r)
        z, n = flags_of(r[d]) if kind == "value" else flags_of_compare(r[d], number(k))
        new.z = z if new.z is None else new.z
        new.n = n if new.n is None else new.n
        return new

    # -- the deadline ----------------------------------------------------
    def deadline(self, state, word, done, tell):
        kind, value = word >> 7 & 3, state.r[word >> 9 & 7]
        if kind:
            tell("lost", state, int(state.pending), None)
            new = state.copy()
            new.pending = False
            if kind == 1:
                d = plain(value)
                rem = -d[1] % TURN if d[1] == d[2] else None
                new.tie = None
                new.put_deadline(-d[2], -d[1], rem, d[3])
            elif value[0] == "t" and value[2] < NEVER and value[1] > -NEVER:
                new.tie = word >> 9 & 7, 0
                new.put_deadline(value[1], value[2], value[1] % TURN if value[1] == value[2] else None, value[3])
            else:
                new.put_deadline(-NEVER, NEVER, None, value[3] | {("at", state.pc)})
            done(new)
            return
        tell("wait", state, state.high, None)
        new = self.until_due(state)
        d = plain(value)
        rem = (new.rem - d[1]) % TURN if new.rem is not None and d[1] == d[2] else None
        why = d[3] | (state.why if state.high >= TURN else NOTHING)
        if new.tie:
            new.tie = (new.tie[0], new.tie[1] + d[1]) if d[1] == d[2] else None
        new.put_deadline(new.low if new.low >= NEVER else new.low - d[2], plus(new.high, -d[1]), rem, why)
        done(new)

    @staticmethod
    def until_due(state):
        """The state in the first turn with D >= 0."""
        new = state.copy()
        if state.low < 0:
            new.let_pass(up(max(0, -state.high)), up(-state.low))
            new.low = 0 if state.rem is None else state.rem
            last = TURN - 1 if state.rem is None else state.rem
            if state.high < last:
                new.high, new.why = last, NOTHING
            new.settle()
        return new

    # -- waits for pins and flags ----------------------------------------
    def wait(self, state, word, done, pick):
        pc, op = state.pc, word >> 12
        poll = bool(word & (0x20 if op == 9 else 0x400))
        gives_up = bool(word & (0x40 if op == 9 else 0x100)) and not poll
        low, high = self.notes.waits.get(pc, (0, NEVER))
        shortest, longest = (0, 0) if poll else (up(low), down(high))
        to_due = up(max(0, -state.low))             # the longest time until the deadline
        groups, others, mask = [None], [], 0
        if op == 15:
            mask = word & (0xFF if word & 0x200 else 3)
            names = [name for name, (h, bit) in isa.WAIT_FLAGS.items() if h == word >> 9 & 1 and mask >> bit & 1]
            others = [name for name in names if name in self.flags]
            if not mask:
                groups = []
            elif (word & 0x800 or others) and len(names) <= 4:
                groups = [set(n for i, n in enumerate(names) if choice >> i & 1) for choice in range(1, 1 << len(names))]

        def finish(found, shortest, longest, met):
            """found: set of flags, or None if it is not known which."""
            news = {}                                           # index of a flag -> age, if it is found here
            every = self.notes.every.get(pc, {})
            for index, name in enumerate(self.flags):
                if name not in others:
                    continue
                since = state.looks[index][1]
                if not met or found is not None and name not in found:
                    news[index] = None                          # it was not there
                elif found is None:
                    news[index] = NEVER
                elif longest == 0:
                    if since < 1:
                        return                                  # too soon after the last one
                    news[index] = since
                else:                                           # it was not there one turn before
                    shortest = max(shortest, up(1 - since))
                    news[index] = TURN
            if shortest > longest:
                return
            if pick:
                shortest = longest = pick(shortest, longest, TURN)
            new = state.copy()
            self.hold(new, state, shortest, longest, gives_up, met, pc)
            looks = list(new.looks)
            for index, age in news.items():
                if age is None:
                    looks[index] = looks[index][0], min(looks[index][1], 0)
                else:
                    looks[index] = age, min(plus(age, -every.get(self.flags[index], 1)), 0)
            new.looks = tuple(looks)
            new.z, new.n, new.about = int(not met), 0, None
            bits = sum(1 << isa.WAIT_FLAGS[name][1] for name in found) if found else 0
            if pick:
                if op == 15 and met:
                    bits = bits or mask & -mask
                new.input = (pc, "wait", shortest, (bits or 1) if met else 0,
                             {self.flags[i]: age for i, age in news.items() if age is not None})
            if op == 15 and word & 0x800:
                new.set(7, ("f", bits, bits, NOTHING) if not met or bits else number(1, mask))
            done(new)

        if poll:
            finish(None, 0, 0, False)
            for found in groups:
                finish(found, 0, 0, True)
            return
        most = min(longest, to_due) if gives_up else longest
        for found in groups:
            if others and found is not None and found & set(others):
                finish(found, shortest, min(most, 0), True)             # it was already there
                finish(found, max(shortest, TURN), most, True)
            else:
                finish(found, shortest, most, True)
        if gives_up:
            # The condition wins in the clock of the deadline, so the last turn without it is one before `longest`.
            finish(None, up(max(0, -state.high)), min(to_due, longest - TURN), False)

    @staticmethod
    def hold(new, state, shortest, longest, gives_up, met, pc):
        """The instruction stays for this long. gives_up: not after the deadline."""
        new.let_pass(shortest, longest)
        new.low, new.high = plus(state.low, shortest), plus(state.high, longest)
        if longest >= NEVER:
            new.why = state.why | {("wait", pc)}
        if gives_up:
            last = TURN - 1 if state.rem is None else state.rem
            if state.low < 0 and new.high > max(state.high, last):
                new.high = max(state.high, last)
                new.why = state.why if state.high > last else NOTHING
            if not met:
                new.low = max(new.low, 0)
        new.settle()

    # -- verdicts --------------------------------------------------------
    def at(self, pc):
        line = self.program.lines[pc]
        return line, " ".join(self.source[line - 1].split(";")[0].split(":")[-1].split())

    def explain(self, check, why=None):
        reasons = []
        why = check.state.why if why is None else why
        if check.kind == "within":
            why = [("flag" if check.name in isa.WAIT_FLAGS else "mark", check.name)] if check.worst >= NEVER else []
        for kind, where in sorted(why, key=str):
            if kind in ("flag", "mark"):
                reasons.append(REASONS[kind].format(text=where))
            else:
                line, text = self.at(where)
                reasons.append(REASONS[kind].format(line=line, text=text))
        return reasons

    def judge(self, examples):
        for check in self.checks.values():
            if check.worst is None:
                check.status = OPEN if self.broken else UNREACHED
            elif self.broken:
                check.status = OPEN
            elif check.worst <= check.limit:
                check.status = PROVED
            elif check.worst <= plus(check.limit, self.notes.accepted.get(check.pc, 0)) and (
                    check.kind != "lost" or self.notes.accepted[check.pc] >= NEVER):
                check.status = ACCEPTED
            else:
                check.reasons = self.explain(check)
                check.status = ASSUME if check.reasons else OPEN
                if examples and check.sure and check.sure[0] > check.limit:
                    check.example = self.example(check, check.sure[1], check.limit + 1)
                    if check.example:
                        check.status = LATE
                        loops = {("loop", pc) for kind, pc in check.state.why if kind == "loop"}
                        check.reasons = self.explain(check, loops) if check.kind != "lost" else []
                        check.worst, check.state = check.sure
            if self.broken:
                check.reasons = [self.broken]

    def path(self, check):
        """Addresses from the last `sync`, `at` or `waitt` to this instruction, on the worst path."""
        out, state = [], check.state
        while state is not None:
            out.append(state.pc)
            if len(out) > 1 and self.words[state.pc] >> 12 == 0xA or len(out) > 400:
                break
            state = state.parent
        return out[::-1]

    def example(self, check, state, at_least, tries=300, seed=1):
        """Looks for inputs that bring the check to this value or a higher one, along the path to this state."""
        rng = random.Random(seed)
        path = []
        while state is not None:
            path.append(state)
            state = state.parent
        path.reverse()
        if len(path) > 20000:
            return None
        tries = min(tries, 1 + 40000 // len(path))
        for _ in range(tries):
            found = []

            def tell(kind, state, value, name=None):
                if (state.pc, kind, name) == (check.pc, check.kind, check.name) and value >= at_least:
                    found.append((state, value))

            hints = []

            def pick(low, high, step):
                """Limits first, and the limits that the path needs later."""
                near = [x for x in hints if low <= x <= high and (x - low) % step == 0]
                top = high if high < NEVER else low + step * rng.choice((1, 5, 40, 3000, 9000))
                choice = rng.random()
                if near and choice < 0.6:
                    return rng.choice(near)
                if choice < 0.8:
                    return top
                return low if choice < 0.9 else low + step * rng.randrange((top - low) // step + 1)

            state = first = self.first()
            first.r = tuple(number(rng.randrange(WORD + 1)) for _ in range(8))
            first.low = first.high = rng.randrange(-0x8000, STALE)
            first.rem = first.low % TURN
            first.looks = tuple((1 << 20, 1 << 20) for _ in first.looks)
            first.marks = tuple(1 << 20 for _ in first.marks)
            try:
                for index in range(len(path)):
                    hints[:] = [x for later in path[index + 1:index + 12] for v in later.r if v[0] == "i"
                                for x in (v[1], v[2])]
                    hints += [later.about[2] + x for later in path[index + 1:index + 12] if later.about for x in (-1, 0, 1)]
                    if index + 1 < len(path) and path[index + 1].high < NEVER:
                        hints += [path[index + 1].high - path[index].high - TURN] * 9       # how long it waited there
                    options = self.step(state, tell, pick)
                    if index + 1 == len(path):
                        break
                    options = [new for new in options if new.pc == path[index + 1].pc]
                    alike = [new for new in options if path[index + 1].z in (None, new.z)]
                    state = rng.choice(alike or options)
            except (IndexError, NoteError, Broken):
                continue
            if found:
                return Example(first, *found[-1])
        return None

    # -- report ----------------------------------------------------------
    def counts(self):
        out = dict.fromkeys(MEANING, 0)
        for check in self.checks.values():
            if check.kind != "lost" or check.status not in (PROVED, UNREACHED):
                out[check.status] += 1
        return out

    def good(self):
        return not self.broken and all(check.status in (PROVED, ACCEPTED, UNREACHED) for check in self.checks.values())

    def report(self, paths=False):
        out = []
        for check in sorted(self.checks.values(), key=lambda check: (check.pc, check.kind)):
            if check.kind == "lost" and check.status in (PROVED, UNREACHED):
                continue
            line, text = self.at(check.pc)
            what = MEANING[check.status]
            if check.kind == "lost" and check.status != ACCEPTED:
                what += ": the timed action before it can still be waiting (`lost`)"
            elif check.kind == "within":
                what += ", %d clocks after %s" % (check.limit, check.name)
            if check.slack is not None and check.status in (PROVED, LATE, OPEN, ACCEPTED, ASSUME) and not self.broken:
                what += ", %d clocks left" % check.slack if check.slack >= 0 else ", %d clocks late" % -check.slack
            out.append("line %4d  %-28s %s" % (line, text, what))
            for reason in check.reasons:
                out.append("           " + reason)
            if check.state and not self.broken and (paths or check.status in (LATE, OPEN)):
                out.append("           lines " + self.short_path(check))
            if check.example:
                out.append("           for example: " + self.short_inputs(check.example))
        out += ["", "It assumes:"]
        out += ["line %4d  %s" % (line, said) for line, said in self.notes.said if not said.startswith("within")]
        out.append("           the host does not stop the thread, and RUN starts it at its first instruction")
        counts = self.counts()
        out += ["", ", ".join("%d %s" % (counts[key], MEANING[key]) for key in MEANING if counts[key])
                or "no deadline in this program"]
        return "\n".join(out) + "\n"

    def short_path(self, check):
        out = []
        for pc in self.path(check):
            line = str(self.program.lines[pc])
            if not out or out[-1][0] != line:
                out.append([line, 0])
            out[-1][1] += 1
        if len(out) > 24:
            out = out[:12] + [["...", 1]] + out[-12:]
        return " ".join(line for line, _ in out)

    def short_inputs(self, example):
        out = []
        for pc, kind, hold, value, *_ in example.inputs:
            line, text = self.at(pc)
            if kind == "load":
                out.append("line %d loads %s" % (line, value if value >= 0 else "the time %d clocks ago" % -value))
            elif kind == "wait":
                out.append("line %d ends after %d clocks%s" % (line, hold, "" if value else ", without it"))
            elif kind == "in":
                out.append("line %d reads %d" % (line, value))
        if len(out) > 8:
            out = ["..."] + out[-8:]
        return "; ".join(out) or "any input"


def analyse(source, filename="<source>", defines=None, pins=None, examples=True):
    """Analysis of a source text. Raises AsmError, or NoteError for a comment that is wrong."""
    return Analysis(source, assemble(source, filename, defines, pins), examples)


def analyse_file(path, defines=None, pins=None, examples=True):
    with open(path, encoding="utf-8") as handle:
        return analyse(handle.read(), str(path), defines, pins, examples)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m quartet.timing",
                                     description="Proves that a program of the quartet chip is never late.")
    parser.add_argument("source", help="source file")
    parser.add_argument("-D", dest="defines", action="append", default=[], metavar="NAME=value",
                        help="define a constant, or replace the .equ of that name")
    parser.add_argument("--pin", dest="pins", action="append", default=[], metavar="NAME=PIN",
                        help="name a pin, or replace the .pin of that name")
    parser.add_argument("--paths", action="store_true", help="show the worst path also where it is proved")
    args = parser.parse_args(argv)
    try:
        analysis = analyse_file(args.source, _pairs(parser, args.defines, "-D"), _pairs(parser, args.pins, "--pin"))
    except AsmError as problem:
        for diagnostic in problem.errors:
            print(diagnostic, file=sys.stderr)
        return 2
    except NoteError as problem:
        print("%s: %s" % (args.source, problem), file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as problem:
        print("error: %s" % problem, file=sys.stderr)
        return 2
    print(analysis.report(args.paths), end="")
    return 0 if analysis.good() else 1


if __name__ == "__main__":
    sys.exit(main())
