"""Tap between an SPI controller and its flash: changes bytes on the fly, logs every command, and gives a pulse at an exact clock.

The clock, the select and MOSI go straight from the controller to the flash, and the chip listens. Only MISO goes through it.
"""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
DEFAULT_PINS = {"cs": "ui5", "sck": "ui3", "mosi": "ui4", "miso_in": "ui6", "miso_out": "uio0", "trigger": "uo4"}
READ, FAST_READ = 0x03, 0x0B
WITH_ADDRESS = {0x02, READ, FAST_READ, 0x20, 0x52, 0xD8}

# Words of the page of the first thread, the same as in tap.s and trigger.s
ROOT, BUSY, LOG, COUNT, HIGH, HIGH_MASK, FIRST, DELAY, WIDTH, SECOND, FROM_D1, OPCODE, SLOT, FOUR_BITS, THREE_BITS, BEGUN = range(16)
TABLES = 16                             # from here to the end of the page of the partner, without the log
LOG_RING, LOG_ENTRIES, LOG_WORDS = 64, 7, 12
LOG_NEXT = 8
TOO_LATE = "no true log: the clock is faster than 4.2 MHz, or the select was high for less than 1.5 us"
TOO_FAST = 75                           # clocks of six bits. From 211 ns per bit the log is right, and at 207 not always
NOT_FOLLOWED = 4                        # instead of the time of A1
RXF = 2                                 # flag of the line unit in r7
LATER = 1                               # trigger.s: first instruction of its row of waits
TIMES = isa.PAGE_WORDS + 56             # eight words in the page of the partner
BYTES, RUNS = 16, 17                    # parts of a record and of a root, as in tap.s
LINE = 32                               # bytes of flash in a record
LIST = LINE + 2                         # words of a list
ALL = 0xFFFF
STEPS = 7                               # of the walk, four bits each: the opcode, a 0 and A23 to A21, A20 to A5

CTRL = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN

Command = namedtuple("Command", "time opcode address length")
Command.__doc__ = "time: clock of the chip at the select. address: None if the command has none. length: bytes after them."


class TapError(Exception):
    pass


class TableFull(TapError):
    pass


class Table:
    """Words for the data memory: {address: (mask, value)}. The program ignores the bits outside the mask, and most words of most
    tables have few bits that matter. So the tables are put one over another, wherever they agree. That makes them several times smaller."""

    def __init__(self, page, pages, taken=()):
        self.page, self.pages, self.words, self.taken = page, pages, {}, {}
        for other in taken:             # words of other tables, which stay
            for a, (mask, value) in other.items():
                m, v = self.taken.get(a, (0, 0))
                self.taken[a] = m | mask, v | value

    def place(self, pattern, length, lists=False):
        """pattern(address) gives {offset: (mask, value)}. It goes where it needs the fewest new bits. The address of a list is
        better without bit 8: then it can be stored between words that say `nothing to change`, which have a 0 there."""
        best = None
        for base in range(self.page + TABLES, self.page + int(self.pages * isa.PAGE_WORDS) - length + 1):
            if any(base < self.page + end and base + length > self.page + start
                   for start, end in ((LOG_RING, LOG_RING + LOG_ENTRIES * LOG_WORDS), (TIMES, TIMES + 8))):
                continue
            new = {base + i: w for i, w in pattern(base).items()}
            if all(self._fits(a, *w) for a, w in new.items()):
                cost = sum(bin(mask & ~self._used(a)).count("1") for a, (mask, _) in new.items())
                cost += 1000 * (lists and base >> 8 & 1)
                if best is None or cost < best[0]:
                    best = cost, base, new
        if best is None:
            raise TableFull("the ranges do not fit: join them, take fewer, or give the tap more pages")
        for a, (mask, value) in best[2].items():
            m, v = self.words.get(a, (0, 0))
            self.words[a] = m | mask, v | value & mask
        return best[1]

    def _used(self, address):
        return self.words.get(address, (0, 0))[0] | self.taken.get(address, (0, 0))[0]

    def _fits(self, address, mask, value):
        return all(not (m & mask & (v ^ value)) for m, v in (t.get(address, (0, 0)) for t in (self.words, self.taken)))

    def values(self):
        """What to write: also the bits that the other tables need."""
        return {a: v | self.taken.get(a, (0, 0))[1] for a, (_, v) in self.words.items()}


def empty_table(page, pages):
    """The record of a line where nothing changes. It is also a step of the walk that leads to itself, and a complete table."""
    table = Table(page, pages)
    bytes_ = table.place(lambda a: {0: (ALL, a), **{i: (0x8100, 0) for i in range(1, LIST)}}, LIST, True)
    run = table.place(lambda a: {0: (0, 0), 1: (ALL, bytes_), 2: (ALL, ALL), 3: (ALL, a)}, 4)
    record = table.place(lambda a: {**{i: (ALL, a) for i in range(16)}, BYTES: (ALL, bytes_), RUNS: (ALL, run)}, RUNS + 1)
    return table, record


def transparent(table, runs):
    """The root of a table without changes, for a clock that is too fast for the program. It may come late and its words may get out of
    step with the bits, so all of them are 0. The record of empty_table() is not: its words are also steps of the walk."""
    zeros = table.place(lambda a: {0: (ALL, a), **{i: (ALL, 0) for i in range(1, LIST)}}, LIST, True)
    step = table.place(lambda a: {**{i: (ALL, 0) for i in range(16)}, BYTES: (ALL, zeros)}, BYTES + 1)
    for left in range(STEPS, 0, -1):
        row = {i: (ALL, step) for i in range(16)}
        if left == 1:
            row[RUNS] = ALL, runs
        step = table.place(lambda a: row, max(row) + 1)
    return step


def build(patches, trigger, empty, nothing, taken=(), size=1 << 23):
    """Table for patches {address: byte} and the address of the trigger or None. Returns it and its root. taken: tables in use."""
    table = Table(empty.page, empty.pages, (empty.words, *taken))
    lines = size // LINE
    changed = {a % size // LINE for a in patches} | ({trigger % size // LINE} if trigger is not None else set())
    # A record tells what comes after its line, and it does so in its last word: so also the two lines before need one
    recorded = {(line - i) % lines for line in changed for i in range(3)}
    if not recorded:
        return table, transparent(table, empty.words[nothing + RUNS][1])
    if len(recorded) == lines:
        raise TableFull("the whole flash is patched")
    new = {a % size: byte for a, byte in patches.items()}

    def one_byte(address):
        mark = 0x8000 if trigger is not None and address % size == trigger % size else 0
        byte = new.get(address % size)
        return (0x8100, mark) if byte is None else (0x81FF, mark | 0x100 | byte)

    def two_bytes(address):
        mask, value = 0xC000, 0
        for lane in (0, 1):
            byte = new.get(address + lane)
            if byte is not None:
                mask |= 0x2AAA >> lane
                value |= 0x8000 >> lane | sum((byte >> bit & 1) << (2 * bit - 1 - lane) for bit in range(1, 8))
        return mask, value

    records, lists = {}, {}
    line = next(line for line in recorded if (line + 1) % lines not in recorded)
    while len(records) < len(recorded):
        if line in recorded:
            start = line * LINE
            following = lists.get((line + 1) % lines, empty.words[nothing + BYTES][1])
            lists[line] = table.place(lambda a: {0: (ALL, following), **{i: one_byte(start + i - 1) for i in range(1, LIST)}}, LIST, True)
            records[line] = table.place(lambda a: {**{i: two_bytes(start + 2 * i) for i in range(16)}, BYTES: (ALL, lists[line])}, BYTES + 1)
        line = (line - 1) % lines

    heads = sorted(line for line in recorded if (line - 1) % lines not in recorded)
    if len(heads) > 30:
        raise TableFull("at most 30 separate places: the program looks at one per byte, and it has one line to find the next")
    runs = table.place(lambda a: {4 * n + i: (ALL, w) for n, line in enumerate(heads) for i, w in enumerate(
        (line & ALL, lists[(line + 1) % lines], line >> 16, a + 4 * ((n + 1) % len(heads))))}, 4 * len(heads))

    # The walk: STEPS steps of four bits
    goal = {opcode << 20 | line + alias: record for line, record in records.items()
            for opcode in (READ, FAST_READ) for alias in range(0, 1 << 19, lines)}
    placed = {}

    def step(goal, shift):
        if shift < 0:
            return next(iter(goal.values()))
        same = frozenset(goal.items())
        if (shift, same) not in placed:
            branches = {}
            for bits, record in goal.items():
                branches.setdefault(bits >> shift, {})[bits & (1 << shift) - 1] = record
            row = {i: (ALL, nothing) for i in range(16)}
            row.update({i: (ALL, step(rest, shift - 4)) for i, rest in branches.items()})
            if shift == 24:
                row[RUNS] = ALL, runs
            placed[shift, same] = table.place(lambda a: row, max(row) + 1)
        return placed[shift, same]

    return table, step(goal, 24)


def add(board, *, cluster=0, threads=(0, 1), unit=None, group=0, pins=None, size=1 << 23, pages=2, defines=None):
    """Put the tap on the board. It starts transparent.

    size    bytes of the flash: 2, 4, 8 or 16 MiB
    pages   pages of data memory. More than the two of the threads takes the ones that follow, which have to be free
    """
    first, second = threads
    if first % 2 or second != first + 1:
        raise ValueError("the tap takes two threads with one line unit: (0, 1) or (2, 3)")
    if unit not in (None, first // 2):
        raise ValueError(f"threads {threads} work with line unit {first // 2}")
    if size not in (1 << 21, 1 << 22, 1 << 23, 1 << 24):
        raise ValueError("size is 2, 4, 8 or 16 MiB")
    if not 2 <= pages <= isa.N_THREAD - first:
        raise ValueError(f"from thread {first}, pages is 2 to {isa.N_THREAD - first}")
    unit = first // 2
    p = {**DEFAULT_PINS, **(pins or {})}
    psel = sum(isa.READ_PINS.index(p[name]) << 4 * i for i, name in enumerate(("sck", "mosi", "cs", "miso_in")))

    page = isa.data_address(first)
    empty, nothing = empty_table(page, pages)
    first_table, root = build({}, None, empty, nothing, size=size)
    data = {a - page: w for table in (empty, first_table) for a, w in table.values().items()}
    data.update({ROOT: root, BUSY: 0, LOG: page + LOG_RING, COUNT: 0, HIGH: 0, HIGH_MASK: (size >> 21) - 1, FIRST: 0, SECOND: 0,
                 DELAY: 0, WIDTH: 1, FROM_D1: second * isa.PAGE_WORDS + LATER, OPCODE: 0, SLOT: page + TIMES})
    data.update({FOUR_BITS: CTRL | 3 << isa.CTRL_RXNB_SHIFT, THREE_BITS: CTRL | 2 << isa.CTRL_RXNB_SHIFT, BEGUN: 0x0F20})
    entries = [LOG_RING + LOG_WORDS * n for n in range(LOG_ENTRIES)]
    data.update(dict.fromkeys(range(LOG_RING, LOG_RING + LOG_ENTRIES * LOG_WORDS), 0))
    data.update({this + LOG_NEXT: page + after for this, after in zip(entries, entries[1:] + entries[:1])})
    programs = {first: assemble_file(HERE / "tap.s", defines=defines, pins={"CS": p["cs"]}),
                second: assemble_file(HERE / "trigger.s", pins={"TRIGGER": p["trigger"]})}
    board.thread(first, programs[first], group=group, cluster=cluster, data={i: w for i, w in data.items() if i < 256})
    board.thread(second, programs[second], group=group, cluster=cluster, data={i - 256: w for i, w in data.items() if i >= 256})
    if pages > 2:
        board.memory(page + 512, size=(pages - 2) * isa.PAGE_WORDS, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "spi_tap.v", div=1, mid=0, psel=psel, txc=0x1F,
                    ctrl=CTRL | 3 << isa.CTRL_RXNB_SHIFT)
    board.pin(p["miso_out"], group=group, cluster=cluster, line=(unit, 0), enable="neighbour", idle="z")
    board.pin(p["trigger"], group=group, cluster=cluster, idle=0)
    return programs


class Tap:
    """What the host computer does, over a link of quartet.link. Give it the same settings as to add()."""

    def __init__(self, link, *, cluster=0, threads=(0, 1), pins=None, size=1 << 23, pages=2):
        self.link, self.cluster, self.size = link, cluster, size
        self.select = 1 << isa.READ_PINS.index({**DEFAULT_PINS, **(pins or {})}["cs"])
        self.thread, self.page = threads[0], isa.data_address(threads[0])
        self.empty, self.nothing = empty_table(self.page, pages)
        self.table, self.root = build({}, None, self.empty, self.nothing, size=size)
        self.patches, self.address, self.seen = {}, None, 0

    def _read(self, index, count=1):
        return self.link.read(self.cluster, self.page + index, count)

    def _write(self, index, words):
        self.link.write(self.cluster, self.page + index, words)

    def patch(self, ranges):
        """New bytes for the controller: [(address, bytes), ...]. They replace all the ones before."""
        patches = {(start + i) % self.size: byte for start, data in ranges for i, byte in enumerate(data)}
        self._change(patches, self.address)
        self.patches = patches

    def trigger(self, address, bit=7, delay=600, width=60):
        """Pulse of `width` clocks when the controller reads this address, exactly `delay` clocks after the clock edge of the chip
        that sees the rising clock of this bit (7 goes first). address = None: no more pulses.

        The first byte of a read is known only after its last bit: for it, the delay has to be `bit` periods of the clock of the
        controller plus 90 clocks, or more. The class does not know that clock, but check() tells if the delay was too short. During a pulse the tap does not look for the next one."""
        if address is not None:
            if not (0 <= bit <= 7 and 40 <= delay < 32768 and 12 <= width < 32768):
                raise ValueError("bit 0 to 7, delay 40 to 32767, width 12 to 32767")
            self._change(self.patches, None)
            code = (self.thread + 1) * isa.PAGE_WORDS
            # The edge is in LU.CAP two clocks before an action of that clock would reach the pin
            self._write(DELAY, [delay - 2, width])
            self._write(FROM_D1, code + LATER + bit)
            self._write(SLOT, self.page + TIMES + 7 - bit)
        self._change(self.patches, address)
        self.address = address

    def _change(self, patches, trigger):
        """A command that is on its way ends with the table that it began with, and the next one takes the new one complete."""
        arguments = patches, trigger, self.empty, self.nothing
        try:
            table, root = build(*arguments, taken=(self.table.words,), size=self.size)
        except TableFull:               # no room for both: for a moment nothing changes on the wire
            table, root = build(*arguments, size=self.size)
            self._switch(self.nothing)
        values = sorted(table.values().items())
        while values:
            run = 1
            while run < len(values) and values[run][0] == values[0][0] + run:
                run += 1
            self.link.write(self.cluster, values[0][0], [w for _, w in values[:run]])
            values = values[run:]
        self._switch(root)
        self.table = table

    def _switch(self, root):
        old, self.root = self.root, root
        self._write(ROOT, root)
        if old != root:
            for _ in range(100_000):    # until the select is high, or a command has begun with the new table
                if self._read(BUSY)[0] != old or self.link.read(self.cluster, isa.sys_address("PINS"), 1)[0] & self.select:
                    return
            raise TapError("the select stays low: the old table is still in use")

    def log(self):
        """Commands since the last call, and how many were lost because the log keeps only the last six.

        Raises an error if the clock was too fast, or the select too short, for a true log. Then check() clears the error."""
        entry, count = self._read(LOG, 2)
        while self._read(LOG)[0] != entry:          # a command ended between the two words
            entry, count = self._read(LOG, 2)
        new = (count - self.seen) & 0xFFFF
        words = self._read(LOG_RING, LOG_ENTRIES * LOG_WORDS) if new else []
        moved = (self._read(COUNT)[0] - count) & 0xFFFF
        kept = max(0, min(new, LOG_ENTRIES - 1 - moved))        # one less: the entry that is being written is not safe
        self.seen = count
        following = (entry - self.page - LOG_RING) // LOG_WORDS
        entries = [words[LOG_WORDS * ((following - n) % LOG_ENTRIES):][:LOG_WORDS] for n in range(kept, 0, -1)]
        decoded = [self._decode(*e) for e in entries]
        if None in decoded or self._errors()[1]:
            raise TapError(TOO_LATE)
        return decoded, new - kept

    def _decode(self, low, high, head, line, offset, end_line, end_left, kind, _, a7, a1, last):
        """The command of one entry. None: the clock was too fast for it."""
        time = high << 16 | low
        ended = kind & 0xF000 == 0x8000         # before the data
        if ended and not kind & 8:              # and before A1
            received = kind & 15
            together = received < 7 and offset & RXF != 0       # the last word came together with the end
            received += together
            if received < 4:
                return Command(time, line & 0xFF if received == 2 else None, None, 0)
            return Command(time, (line if together and received == 4 else head) >> 7 & 0xFF, None, received // 2 - 1)
        opcode = head >> 7 & 0xFF
        # The address is what goes wrong first. The other commands are right as long as no word is lost
        followed = a1 != NOT_FOLLOWED
        fast = followed and (a1 - a7) & 0xFFFF < TOO_FAST
        if fast and opcode in WITH_ADDRESS:
            return None
        start = (head >> 4 & 7) << 21 | line << 5
        dummy = opcode & 8 != 0                 # the program takes it as a fast read, and its first byte not as data
        address = start + ((offset + dummy) & 0xFFFF)
        if ended:                               # with the address, or what is in its place
            later = self._after_a0(line, offset, kind, followed and not fast and {a1: -1, end_line: 0, end_left: 1}, last)
            if later is None:
                return None
            if later < 0:
                return Command(time, opcode, None, 2)
            address, length, dummy = start + (offset >> later & 31), 0, 0
        elif kind & 0x8000:                     # in the first byte
            length = int(kind & 2 != 0)
            length, dummy = (0, length) if dummy else (length, 0)
        else:
            # `left` words of the list of this line were not used. Its high byte: the flags, if the end came between D5 and D1
            left, end = end_left & 63, kind << 21 | end_line << 5
            if end_left >> 8:
                if left == 32 and not end_left & 64:    # it was the first word of a new line, and the program had not counted it
                    end += LINE
                if not end_left >> 8 & 2:       # the word was for a byte that did not come
                    left += 1
            length = (end + LINE + 1 - left - address) % self.size
        if opcode in WITH_ADDRESS:
            return Command(time, opcode, address, length if opcode == FAST_READ else length + dummy)
        return Command(time, opcode, None, 3 + length + dummy)

    @staticmethod
    def _after_a0(line, offset, flags, times, last):
        """How many bits came after A0, 0 to 3, or -1 if A0 did not come. None: the line is wrong, the program read it too late.

        `offset` has the last 16 bits. A15 to A5 are also in `line`, but with an address such as 0 they agree in more than one place.
        So the time of the last bit decides. times: {time: bits}, or nothing if the partner gives a pulse at that moment, or the clock is
        too fast for it. Then it is the first place that agrees."""
        places = [n for n in (0, 1, 2, 3, -1) if ((offset << 1 if n < 0 else offset >> n) ^ line << 5) & 0xFFFF >> max(n, 0) & ~31 == 0]
        if not times:
            return places[0] if places else None
        later = times.get(last, 3 if flags & RXF else 2)
        return later if later in places else None

    def check(self):
        """Raises an error if the chip found one: `late` is a delay that was too short, the others a clock that is too fast."""
        errors, line = self._errors()
        if errors or line:
            self.link.write(self.cluster, isa.sys_address("ERR"), [errors, line])
            why = "the clock is too fast, or the select is high too short" if line else "the delay is too short for the first byte"
            raise TapError(f"ERR=0x{errors:04x} ERR2=0x{line:04x}: {why}")

    def _errors(self):
        errors, line = self.link.read(self.cluster, isa.sys_address("ERR"), 2)
        return errors & 0xFF << 4 * self.thread, line & 0x15 << self.thread // 2
