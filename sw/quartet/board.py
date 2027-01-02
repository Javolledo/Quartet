"""A set-up of the chip, and the writes of the host that load it.

    board = Board()
    board.thread(0, program)            # a program from the assembler, or a list of words
    board.plan().apply(link)            # link is a quartet.link.Link

To change one protocol while the others run, describe the new set-up and give the old one:

    new = board.copy()
    new.drop_thread(2)
    new.thread(2, other_program)
    new.plan(previous=board).apply(link)

Runs in CPython 3.11 or later and in MicroPython.
"""

from quartet import isa

# Every message of this module. The tests have one case for each.
ERRORS = {
    "bad_cluster": "cluster %s: this board has clusters 0 to %d",
    "bad_number": "%s takes %d to %d, not %s",
    "bad_words": "%s: every word is a number from -32768 to 65535, not %s",
    "bad_program": "thread %d: a program is a list of words, or an object with .words and .data",
    "thread_twice": "thread %d of cluster %d already has a program; drop_thread() it first",
    "unit_twice": "line unit %d of cluster %d is already described; drop_line_unit() it first",
    "region_twice": "cluster %d already has a memory region at 0x%03X; drop_memory() it first",
    "region_range": "the memory region at 0x%03X has %d words; data memory ends at 0x3FF",
    "fabric": "line unit %d: %s",
    "cfg_too_long": "line unit %d: %d configuration words; there is room for %d",
    "bad_pin": "`%s` is not a pin that can be driven: %s",
    "pin_twice": "pin %s is already described; drop_pin() it first",
    "bad_enable": "pin %s: enable is one of %s, not %s",
    "bad_source": "pin %s: source is `threads` or `line`, not %s",
    "needs_line": "pin %s: source `line` and enable `neighbour` need line=(unit, line)",
    "bad_idle": "pin %s: idle is 0, 1 or \"z\" (released), not %s",
    "pair_rights": "thread %d of cluster %d (group %d) writes PAIR.n, but the page of thread %d is of group %d; put "
                   "both in one group",
    "pin_two_programs": "pin %s is driven by the programs of %s; give them other pins, or declare it with "
                        "pin(..., shared=True)",
    "pin_shared_groups": "pin %s is shared by %s, which are not in one group of one cluster; only one group "
                         "can move a pin",
    "pin_unit_group": "pin %s takes a line of line unit %d, which is of group %d; it cannot be of group %d",
    "pin_not_yours": "thread %d of cluster %d (group %d) drives pin %s, which is of group %d of cluster %d",
    "pin_line_ignored": "thread %d of cluster %d drives pin %s, but the pin takes its level from a line and its "
                        "enable mode is `%s`: the orders of the thread have no effect",
    "lu_rights": "thread %d of cluster %d (group %d) writes line unit %d or waits for its flags, and the unit is "
                 "of group %d; put both in one group",
    "signal_denied": "thread %d of cluster %d (group %d) signals thread %d, of group %d, whose mailbox is not "
                     "open (open_mailbox=True)",
    "no_other_cluster": "thread %d uses signalx, and the chip has one cluster",
    "signalx_closed": "thread %d of cluster %d uses signalx to thread %d of cluster %d, whose mailbox is not open "
                      "(open_mailbox=True)",
    "program_too_big": "thread %d of cluster %d: %d words do not fit; from its page to the end of the program "
                       "memory there are %d",
    "program_overlap": "the program of thread %d of cluster %d has %d words and runs into the page of thread %d, "
                       "which has a program too",
    "region_overlap": "cluster %d: the memory regions at 0x%03X and 0x%03X overlap",
    "region_over_data": "cluster %d: the memory region at 0x%03X covers word %d of the data page of thread %d, "
                        "which has its own initial value",
    "block_two_groups": "cluster %d: block %d (0x%03X to 0x%03X) has memory regions of two groups",
    "region_in_page": "cluster %d: block %d belongs to group %d by a memory region, and it is the block of the "
                      "variables of thread %d (group %d)",
    "other_chip": "the previous board is for %d cluster(s) and this one for %d",
    "restart_unknown": "restart: thread %d of cluster %d has no program",
    "affects": "thread %d of cluster %d is not replaced, but %s changes; if it has to start again, pass "
               "restart=[%s]",
    "no_chip": "no answer from the chip: ID reads 0x%04X instead of 0x%04X",
    "too_few_clusters": "the chip has %d cluster(s) and the board needs %d",
    "two_loads": "somebody else wrote SUM during the load, so a lost word could go unnoticed; one load at a time; the "
                 "replaced threads stay stopped",
    "load_failed": "the load failed: SUM is 0x%04X instead of 0x%04X, HERR is %d; the replaced threads stay "
                   "stopped",
    "start_failed": "RUN of cluster %d reads 0x%X instead of 0x%X after the start",
}
WARNINGS = {
    "lu_unconfigured": "line unit %d of cluster %d is used but not described",
    "port_unchecked": "thread %d of cluster %d writes SYS.PORT or SYS.PORTZ: the pins that it moves that way are "
                      "not checked; name them with drives=",
    "no_such_pins": "thread %d of cluster %d drives pins that do not exist: it will set its `deny` error flag",
    "region_half_page": "cluster %d: thread %d cannot write words 128 to 255 of its page, block %d is of "
                        "group %d",
    "uo_enable": "pin %s: uo pins are always driven, they cannot be released or open drain",
    "line_off": "pin %s takes a line of line unit %d, whose ctrl has no FABEN: the line is 0 until FABEN is set",
    "mid_never": "line unit %d of cluster %d: MID (%d) is not lower than DIV (%d), the middle of a bit never comes",
}


class BoardError(Exception):
    """.errors is a list of messages and .keys the names of those messages in ERRORS."""

    def __init__(self, problems):
        self.keys = [key for key, _ in problems]
        self.errors = [text for _, text in problems]
        super().__init__("\n".join(self.errors))


def _problem(key, *args):
    return key, ERRORS[key] % args


def _fail(key, *args):
    raise BoardError([_problem(key, *args)])


def _number(value, lowest, highest, what):
    if not isinstance(value, int) or not lowest <= value <= highest:
        _fail("bad_number", what, lowest, highest, value)
    return value


def _words(values, what):
    for value in values:
        if not isinstance(value, int) or not -32768 <= value <= 65535:
            _fail("bad_words", what, value)
    return tuple(value & isa.WORD_MASK for value in values)


def _line_unit_of(word):
    """The line unit (cluster, unit) that the pin of this word takes a line from, or None."""
    source = word >> isa.PIN_SOURCE_SHIFT & 1
    mode = word >> isa.PIN_ENABLE_SHIFT & 3
    if not source and isa.ENABLE_MODES[mode] != "neighbour":
        return None
    return word >> isa.PIN_CLUSTER_SHIFT & 1, word >> isa.PIN_UNIT_SHIFT & 1


def _idle_bits(idle, mode):
    """Bits 10 and 11 of a pin word: level and enable of the pin in the clock of the write."""
    if idle is None:                    # released, as after reset; what the mode gives at rest
        if mode == "opendrain":
            return isa.PIN_LEVEL
        return isa.PIN_ENABLE if mode == "always" else 0
    if idle == "z":
        return isa.PIN_LEVEL
    if mode == "opendrain" and idle:
        return isa.PIN_LEVEL
    return isa.PIN_ENABLE | (isa.PIN_LEVEL if idle else 0)


def _runs(items):
    """(address, value) pairs -> [(address, [values])] with consecutive addresses together."""
    runs = []
    for address, value in sorted(items):
        if runs and address == runs[-1][0] + len(runs[-1][1]):
            runs[-1][1].append(value)
        else:
            runs.append((address, [value]))
    return runs


class Write:
    """Burst of the host: words to consecutive addresses of a cluster."""

    def __init__(self, cluster, address, words, what):
        self.cluster, self.address, self.words, self.what = cluster, address, list(words), what

    def __eq__(self, other):
        return (self.cluster, self.address, self.words) == (other.cluster, other.address, other.words)

    def __repr__(self):
        words = " ".join("%04X" % word for word in self.words[:8]) + (" ..." if len(self.words) > 8 else "")
        return "Write(cluster %d, 0x%03X, [%s])  # %s" % (self.cluster, self.address, words, self.what)


class Plan:
    """The writes that take the chip from one set-up to another.

    running is the list of the RUN register of each cluster before the load. apply() reads it from the chip;
    without it, the threads that the previous board starts are taken as running.

    replaced   [(cluster, thread)] that are stopped       started   those of them that are started again
    warnings   list of messages
    """

    def __init__(self, n_cluster, full, running, stop_mask, start_mask, middle, warnings):
        self.n_cluster, self.full, self.running = n_cluster, full, running
        self._stop, self._start, self._middle = stop_mask, start_mask, middle
        self.warnings = warnings
        self.replaced = [(c, t) for c in range(n_cluster) for t in range(isa.N_THREAD) if stop_mask[c] >> t & 1]
        self.started = [(c, t) for c in range(n_cluster) for t in range(isa.N_THREAD) if start_mask[c] >> t & 1]

    def _run_value(self, cluster, running):
        if self.full:
            return 0
        running = self.running if running is None else running
        return running[cluster] & ~self._stop[cluster] & 0xF

    def load(self, running=None, longest=None):
        """Writes up to the start: everything that SUM checks. longest: words of a write, the long ones are cut."""
        longest = isa.ADDR_END if longest is None else _number(longest, 1, isa.ADDR_END, "longest")
        writes = [Write(isa.CHIP, isa.CHIP_HERR, [1], "clear HERR"),
                  Write(isa.CHIP, isa.CHIP_SUM, [0], "SUM = 0")]
        for c in range(self.n_cluster):
            if self._stop[c]:
                writes.append(Write(c, isa.sys_address("RUN"), [self._run_value(c, running)], "stop"))
        return [Write(w.cluster, w.address + i, w.words[i:i + longest], w.what)
                for w in writes + self._middle for i in range(0, len(w.words), longest)]

    def start(self, running=None):
        """Writes that start the new programs."""
        return [Write(c, isa.sys_address("RUN"), [self._run_value(c, running) | self._start[c]], "start")
                for c in range(self.n_cluster) if self._start[c]]

    def writes(self, running=None):
        return self.load(running) + self.start(running)

    @staticmethod
    def _sum(writes):
        return sum(sum(write.words) for write in writes) & isa.WORD_MASK

    def sum_loaded(self, running=None):
        """Value of SUM after load(), before the start, if nobody else writes: for a load that is kept in a file.

        The first two writes clear HERR and SUM."""
        return self._sum(self.load(running)[2:])

    def sum(self, running=None):
        """Value of SUM after all the writes."""
        return self._sum(self.writes(running)[2:])

    def apply(self, link, longest=None):
        """Loads through a quartet.link.Link, checks SUM and HERR, and only then starts the threads.

        Other tasks may use the chip meanwhile, through this link or one with the same Sent, but not load.
        longest: words of a write. Short ones let the other tasks in between."""
        chip_id = link.read_word(isa.CHIP, isa.CHIP_ID)
        if chip_id != isa.ID_VALUE:
            _fail("no_chip", chip_id, isa.ID_VALUE)
        clusters = link.read_word(isa.CHIP, isa.CHIP_SIZE) & 0xF
        if clusters < self.n_cluster:
            _fail("too_few_clusters", clusters, self.n_cluster)
        running = [link.read_word(c, isa.sys_address("RUN")) & 0xF for c in range(self.n_cluster)]
        restarts = link.sent.restarts
        for write in self.load(running, longest):
            link.write(write.cluster, write.address, write.words)
        total, expected = link.read_sum()
        herr = link.read_word(isa.CHIP, isa.CHIP_HERR)
        if total != expected or herr & 1:
            _fail("load_failed", total, expected, herr)
        if link.sent.restarts != restarts + 1:
            _fail("two_loads")
        for write in self.start(running):
            link.write(write.cluster, write.address, write.words)
            value = link.read_word(write.cluster, write.address) & 0xF
            if value != write.words[0]:
                _fail("start_failed", write.cluster, value, write.words[0])


class _Image:
    pass


class Board:
    def __init__(self, n_cluster=1):
        self.n_cluster = _number(n_cluster, 1, isa.MAX_CLUSTER, "n_cluster")
        self._threads = {}          # (cluster, thread) -> description
        self._units = {}            # (cluster, unit)
        self._regions = {}          # (cluster, address)
        self._pins = {}             # drive number
        self._irq = {}              # cluster -> IRQEN

    def copy(self):
        other = Board(self.n_cluster)
        other._threads, other._units = dict(self._threads), dict(self._units)
        other._regions, other._pins, other._irq = dict(self._regions), dict(self._pins), dict(self._irq)
        return other

    # -- description ------------------------------------------------------
    def _cluster(self, cluster):
        if cluster not in range(self.n_cluster):
            _fail("bad_cluster", cluster, self.n_cluster - 1)
        return cluster

    def thread(self, thread, program, data=None, group=0, cluster=0, start=True, open_mailbox=False, drives=()):
        """Program of a thread.

        program  from quartet.asm, or a list of words, or the dictionary of its --json file
        data     {index: word} of the data page; replaces the words of the program with the same index
        drives   pins that it moves through SYS.PORT, which the words do not show
        """
        cluster = self._cluster(cluster)
        _number(thread, 0, isa.N_THREAD - 1, "thread")
        _number(group, 0, isa.N_GROUP - 1, "group")
        if (cluster, thread) in self._threads:
            _fail("thread_twice", thread, cluster)
        initial = {}
        if isinstance(program, (list, tuple)):
            words = program
        elif isinstance(program, dict) and "words" in program:
            words = program["words"]
            initial = program.get("data", {})
        elif hasattr(program, "words"):
            words = program.words
            initial = program.data
        else:
            _fail("bad_program", thread)
        page = {}
        for source in (initial, data or {}):
            for index in source:
                number = _number(int(index), 0, isa.PAGE_WORDS - 1, "data index")
                page[number] = _words((source[index],), "data page")[0]
        self._threads[cluster, thread] = {
            "words": _words(words, "program"), "data": tuple(sorted(page.items())), "group": group,
            "start": bool(start), "open": bool(open_mailbox), "drives": tuple(self._pin_number(p) for p in drives)}

    def line_unit(self, unit, group=0, cluster=0, ctrl=0, txc=0, div=0, sync=0, psel=0, poly=0, seed=0, cfg=(),
                  mid=None, fabric=None):
        """Registers of a line unit (docs/spec.md, section 9). poly and seed: 32 bits, aligned to bit 31.

        fabric   Verilog source file to compile instead of cfg (optional, CPython only)
        mid      clocks from the start of a bit to its middle, or to where it is sampled; div // 2 if not given
        """
        cluster = self._cluster(cluster)
        _number(unit, 0, isa.N_LU - 1, "line unit")
        _number(group, 0, isa.N_GROUP - 1, "group")
        if (cluster, unit) in self._units:
            _fail("unit_twice", unit, cluster)
        if fabric is not None:
            if cfg:
                _fail("fabric", unit, "choose either cfg or fabric")
            from quartet.fabric import cached_words, FabricError
            try:
                cfg = cached_words(fabric)
            except FabricError as exc:
                _fail("fabric", unit, str(exc))
        if len(cfg) > isa.LU_CFG_MAX:
            _fail("cfg_too_long", unit, len(cfg), isa.LU_CFG_MAX)
        _number(ctrl, 0, 0x1FFF, "ctrl")
        _number(txc, 0, 0x7FF, "txc")
        _number(div, 0, 0xFFF, "div")
        _number(sync, 0, 0xFF, "sync")
        _number(psel, 0, 0xFFFF, "psel")
        _number(poly, 0, 0xFFFFFFFF, "poly")
        _number(seed, 0, 0xFFFFFFFF, "seed")
        mid = _number(div // 2 if mid is None else mid, 0, 0xFFF, "mid")
        self._units[cluster, unit] = {
            "group": group, "ctrl": ctrl, "txc": txc, "div": div, "sync": sync, "psel": psel, "poly": poly,
            "seed": seed, "mid": mid, "cfg": _words(cfg, "cfg")}

    def memory(self, address, words=(), size=None, group=0, cluster=0):
        """Region of the data memory that belongs to a group, with its initial words."""
        cluster = self._cluster(cluster)
        _number(address, 0, isa.MEM_WORDS - 1, "address")
        _number(group, 0, isa.N_GROUP - 1, "group")
        size = len(words) if size is None else size
        _number(size, max(1, len(words)), isa.MEM_WORDS, "size")
        if address + size > isa.MEM_WORDS:
            _fail("region_range", address, size)
        if (cluster, address) in self._regions:
            _fail("region_twice", cluster, address)
        self._regions[cluster, address] = {"size": size, "words": _words(words, "memory"), "group": group}

    @staticmethod
    def _pin_number(name):
        if name not in isa.DRIVE_PINS:
            _fail("bad_pin", name, ", ".join(isa.DRIVE_PINS))
        return isa.DRIVE_PINS.index(name)

    def pin(self, name, group=None, cluster=None, line=None, source=None, enable="thread", invert=False,
            shared=False, idle=None):
        """Word of the pin matrix. A pin that programs drive needs no description.

        line     (unit, line): the pin follows that line of that line unit
        source   "line" or "threads"; "line" if line is given
        enable   "thread", "always", "neighbour" (while line XOR 1 is 1) or "opendrain"
        shared   more than one program drives it
        idle     what the pin does when it is loaded, before anything moves it: 0 or 1 (driven), or "z" (released).
                 Without it the pin is released, as after reset
        """
        number = self._pin_number(name)
        if number in self._pins:
            _fail("pin_twice", name)
        if group is not None:
            _number(group, 0, isa.N_GROUP - 1, "group")
        if cluster is not None:
            self._cluster(cluster)
        if enable not in isa.ENABLE_MODES:
            _fail("bad_enable", name, ", ".join(isa.ENABLE_MODES), enable)
        if source is None:
            source = "line" if line is not None else "threads"
        if source not in ("line", "threads"):
            _fail("bad_source", name, source)
        if line is None and (source == "line" or enable == "neighbour"):
            _fail("needs_line", name)
        if line is not None:
            _number(line[0], 0, isa.N_LU - 1, "line unit")
            _number(line[1], 0, 3, "line")
            line = (line[0], line[1])
        if idle not in (None, 0, 1, "z"):
            _fail("bad_idle", name, idle)
        self._pins[number] = {"group": group, "cluster": cluster, "line": line, "source": source,
                              "enable": enable, "invert": bool(invert), "shared": bool(shared), "idle": idle}

    def interrupts(self, events=0, errors=False, cluster=0):
        """events: mask of the host events (2t and 2t + 1 of thread t). errors: interrupt on any error.

        Each call adds to the earlier ones, so every protocol can ask for its own."""
        cluster = self._cluster(cluster)
        _number(events, 0, 0xFF, "events")
        self._irq[cluster] = self._irq.get(cluster, 0) | events | (isa.IRQEN_ERRORS if errors else 0)

    def page(self, thread, cluster=0):
        """{index: word}: what the data page of a thread starts with. A copy."""
        return dict(self._threads[self._cluster(cluster), thread]["data"])

    def drop_thread(self, thread, cluster=0):
        """Takes away the program, its data page and its interrupts."""
        if self._threads.pop((cluster, thread), None) and cluster in self._irq:
            self._irq[cluster] &= ~(3 << 2 * thread)

    def drop_line_unit(self, unit, cluster=0):
        self._units.pop((cluster, unit), None)

    def drop_memory(self, address, cluster=0):
        self._regions.pop((cluster, address), None)

    def drop_pin(self, name):
        self._pins.pop(self._pin_number(name), None)

    # -- checks -------------------------------------------------------------
    def check(self):
        """List of warnings. Raises BoardError with every error."""
        return self._image().warnings

    def _image(self):
        """What the chip has to hold, after all the checks."""
        errors, warnings = [], []
        image = _Image()
        image.n_cluster, image.threads = self.n_cluster, dict(self._threads)
        image.units, image.regions = dict(self._units), dict(self._regions)
        image.use, image.drive, image.pages = {}, {}, {}
        for key in sorted(self._threads):
            thread = self._threads[key]
            use = isa.usage(thread["words"])
            image.use[key] = use
            image.drive[key] = set(use["drive"]) | set(thread["drives"])
            if use["port"] and not thread["drives"]:
                warnings.append(WARNINGS["port_unchecked"] % (key[1], key[0]))
            if use["no_pin"]:
                warnings.append(WARNINGS["no_such_pins"] % (key[1], key[0]))
        self._check_programs(image, errors)
        self._check_pins(image, errors, warnings)
        self._check_units(image, errors, warnings)
        self._check_signals(image, errors)
        self._check_memory(image, errors, warnings)
        if errors:
            raise BoardError(errors)
        image.warnings = warnings
        image.group, image.irqen = [], []
        for c in range(self.n_cluster):
            value = 0
            for t in range(isa.N_THREAD):
                if (c, t) in self._threads:
                    value |= self._threads[c, t]["group"] << (isa.GROUP_THREAD_SHIFT + 2 * t)
                    value |= self._threads[c, t]["open"] << (isa.GROUP_OPEN_SHIFT + t)
            for u in range(isa.N_LU):
                value |= self._unit_group(c, u) << (isa.GROUP_LU_SHIFT + 2 * u)
            image.group.append(value)
            image.irqen.append(self._irq.get(c, 0))
        return image

    def _unit_group(self, cluster, unit):
        return self._units[cluster, unit]["group"] if (cluster, unit) in self._units else 0

    def _group(self, key):
        return self._threads[key]["group"] if key in self._threads else 0

    def _check_programs(self, image, errors):
        for key in sorted(self._threads):
            c, t = key
            length = len(self._threads[key]["words"])
            room = isa.MEM_WORDS - t * isa.PAGE_WORDS
            if length > room:
                errors.append(_problem("program_too_big", t, c, length, room))
                continue
            pages = list(range(t + 1, t + 1 + max(0, length - 1) // isa.PAGE_WORDS))
            image.pages[key] = pages
            for page in pages:
                if (c, page) in self._threads:
                    errors.append(_problem("program_overlap", t, c, length, page))

    def _check_pins(self, image, errors, warnings):
        image.matrix, image.idle = [], []
        image.declared = set(self._pins)
        image.explicit = set(n for n in self._pins if self._pins[n]["idle"] is not None)
        for number, name in enumerate(isa.DRIVE_PINS):
            users = [key for key in sorted(image.drive) if number in image.drive[key]]
            pin = self._pins.get(number)
            names = " and ".join("thread %d of cluster %d" % (t, c) for c, t in users)
            owners = set((c, self._group((c, t))) for c, t in users)
            if len(users) > 1:
                if pin is None or not pin["shared"]:
                    errors.append(_problem("pin_two_programs", name, names))
                    image.matrix.append(0)
                    image.idle.append(0)
                    continue
                if len(owners) > 1:
                    errors.append(_problem("pin_shared_groups", name, names))
                    image.matrix.append(0)
                    image.idle.append(0)
                    continue
            cluster, group = (users[0][0], self._group(users[0])) if users else (0, 0)
            word = 0
            if pin is not None:
                if pin["cluster"] is not None:
                    cluster = pin["cluster"]
                line = pin["line"]
                if pin["source"] == "line":
                    unit_group = self._unit_group(cluster, line[0])
                    if pin["group"] is not None and pin["group"] != unit_group:
                        errors.append(_problem("pin_unit_group", name, line[0], unit_group, pin["group"]))
                    group = unit_group
                    if (cluster, line[0]) not in self._units:
                        warnings.append(WARNINGS["lu_unconfigured"] % (line[0], cluster))
                    word |= 1 << isa.PIN_SOURCE_SHIFT
                    if pin["enable"] != "thread":
                        for c, t in users:
                            errors.append(_problem("pin_line_ignored", t, c, name, pin["enable"]))
                else:
                    if pin["group"] is not None:
                        group = pin["group"]
                    if pin["enable"] == "neighbour":        # its enable is a line, too
                        unit_group = self._unit_group(cluster, line[0])
                        if unit_group != group:
                            errors.append(_problem("pin_unit_group", name, line[0], unit_group, group))
                        if (cluster, line[0]) not in self._units:
                            warnings.append(WARNINGS["lu_unconfigured"] % (line[0], cluster))
                if line is not None and (pin["source"] == "line" or pin["enable"] == "neighbour"):
                    unit = self._units.get((cluster, line[0]))
                    if unit and not unit["ctrl"] & isa.CTRL_FABEN:
                        warnings.append(WARNINGS["line_off"] % (name, line[0]))
                if number >= 8 and (pin["enable"] in ("neighbour", "opendrain") or pin["idle"] == "z"):
                    warnings.append(WARNINGS["uo_enable"] % name)
                if line is not None:
                    word |= line[1] << isa.PIN_LINE_SHIFT | line[0] << isa.PIN_UNIT_SHIFT
                word |= isa.ENABLE_MODES.index(pin["enable"]) << isa.PIN_ENABLE_SHIFT
                word |= pin["invert"] << isa.PIN_INVERT_SHIFT
            for c, t in users:
                if (c, self._group((c, t))) != (cluster, group):
                    errors.append(_problem("pin_not_yours", t, c, self._group((c, t)), name, group, cluster))
            image.matrix.append(word | group << isa.PIN_GROUP_SHIFT | cluster << isa.PIN_CLUSTER_SHIFT)
            image.idle.append(_idle_bits(pin["idle"], pin["enable"]) if pin else 0)

    def _check_units(self, image, errors, warnings):
        for c, u in sorted(self._units):
            unit = self._units[c, u]
            if unit["div"] and unit["mid"] >= unit["div"]:
                warnings.append(WARNINGS["mid_never"] % (u, c, unit["mid"], unit["div"]))
        for key in sorted(self._threads):
            c, t = key
            use = image.use[key]
            own, other = t // 2, 1 - t // 2
            for unit, needs, reads in ((own, use["lu_own"], use["lu_read"]),
                                       (other, use["lu_other"], use["lux_read"])):
                if needs and self._unit_group(c, unit) != self._group(key):
                    errors.append(_problem("lu_rights", t, c, self._group(key), unit, self._unit_group(c, unit)))
                if (needs or reads) and (c, unit) not in self._units:
                    message = WARNINGS["lu_unconfigured"] % (unit, c)
                    if message not in warnings:
                        warnings.append(message)

    def _check_signals(self, image, errors):
        for key in sorted(self._threads):
            c, t = key
            use = image.use[key]
            for k in range(1, isa.N_THREAD):            # its own mailbox is always allowed
                if use["signal"] >> (2 * k) & 3:
                    target = (c, t ^ k)
                    is_open = target in self._threads and self._threads[target]["open"]
                    if self._group(target) != self._group(key) and not is_open:
                        errors.append(_problem("signal_denied", t, c, self._group(key), t ^ k,
                                               self._group(target)))
            if use["signalx"] and self.n_cluster == 1:
                errors.append(_problem("no_other_cluster", t))
            elif use["signalx"]:
                for k in range(isa.N_THREAD):
                    target = (1 - c, t ^ k)
                    if use["signalx"] >> (2 * k) & 3:
                        if target not in self._threads or not self._threads[target]["open"]:
                            errors.append(_problem("signalx_closed", t, c, t ^ k, 1 - c))

    def _check_memory(self, image, errors, warnings):
        blocks = {}                 # (cluster, block) -> group of the regions in it
        previous = None
        for key in sorted(self._regions):
            c, address = key
            region = self._regions[key]
            end = address + region["size"]
            if previous and previous[0] == c and address < previous[2]:
                errors.append(_problem("region_overlap", c, previous[1], address))
            if not previous or previous[0] != c or end > previous[2]:
                previous = (c, address, end)
            for t in range(isa.N_THREAD):
                if (c, t) in self._threads:
                    for index, _ in self._threads[c, t]["data"]:
                        if address <= isa.data_address(t, index) < end:
                            errors.append(_problem("region_over_data", c, address, index, t))
            for block in range(address // isa.BLOCK_WORDS, (end - 1) // isa.BLOCK_WORDS + 1):
                if blocks.get((c, block), region["group"]) != region["group"]:
                    first = block * isa.BLOCK_WORDS
                    errors.append(_problem("block_two_groups", c, block, first, first + isa.BLOCK_WORDS - 1))
                blocks[c, block] = region["group"]
        image.memgrp = []
        for c in range(self.n_cluster):
            value = 0
            for block in range(isa.N_BLOCK):
                thread = block * isa.BLOCK_WORDS // isa.PAGE_WORDS
                group = blocks.get((c, block), self._group((c, thread)))
                if (c, thread) in self._threads and group != self._group((c, thread)):
                    if block * isa.BLOCK_WORDS % isa.PAGE_WORDS == 0:
                        errors.append(_problem("region_in_page", c, block, group, thread,
                                               self._group((c, thread))))
                    else:
                        warnings.append(WARNINGS["region_half_page"] % (c, thread, block, group))
                value |= group << (2 * block)
            image.memgrp.append(value)
        for c, t in sorted(self._threads):          # PAIR.n is in the first block of the page of the partner
            group = self._group((c, t))
            other = image.memgrp[c] >> (4 * (t ^ 1)) & 3
            if image.use[c, t]["pair_store"] and other != group:
                errors.append(_problem("pair_rights", t, c, group, t ^ 1, other))

    # -- plan ---------------------------------------------------------------
    def plan(self, previous=None, restart=()):
        """The writes of the host, in a safe order: stop; take pins off the lines of the units that change; turn
        those units off; programs, data and unit registers (CFG); groups; clear flags and errors; turn the units on
        (FABEN); give the pins back to their lines; and RUN last, after SUM and HERR are checked.

        previous   the board that the chip holds now. Without it the chip can be in any state: every thread is
                   stopped and everything is written. After a reset never give it: the chip holds nothing
        restart    threads (numbers, or (cluster, thread)) to start again although they did not change
        """
        new = self._image()
        old = None
        if previous is not None:
            if previous.n_cluster != self.n_cluster:
                _fail("other_chip", previous.n_cluster, self.n_cluster)
            old = previous._image()
        restart = set(key if isinstance(key, tuple) else (0, key) for key in restart)
        for c, t in sorted(restart):
            if (c, t) not in new.threads:
                _fail("restart_unknown", t, c)
        clusters = range(self.n_cluster)
        every_thread = [(c, t) for c in clusters for t in range(isa.N_THREAD)]
        every_unit = [(c, u) for c in clusters for u in range(isa.N_LU)]

        if old is None:
            replaced = set(every_thread)
            units = every_unit
        else:
            replaced = set(key for key in every_thread if old.threads.get(key) != new.threads.get(key)) | restart
            for c, t in sorted(replaced):
                for page in new.pages.get((c, t), ()):
                    replaced.add((c, page))         # its page is overwritten
            units = [key for key in every_unit if old.units.get(key) != new.units.get(key)]
            self._check_dependencies(old, new, replaced)

        stop_mask = [sum(1 << t for t in range(isa.N_THREAD) if (c, t) in replaced) for c in clusters]
        start_mask = [sum(1 << t for t in range(isa.N_THREAD)
                          if (c, t) in replaced and (c, t) in new.threads and new.threads[c, t]["start"])
                      for c in clusters]
        running = [0] * self.n_cluster
        if old is not None:
            for c, t in old.threads:
                if old.threads[c, t]["start"]:
                    running[c] |= 1 << t
        middle = self._middle_writes(old, new, replaced, units, stop_mask)
        return Plan(self.n_cluster, old is None, running, stop_mask, start_mask, middle, list(new.warnings))

    def _check_dependencies(self, old, new, replaced):
        """A thread that keeps running must not see its line unit, pins or memory change."""
        errors = []
        for key in sorted(new.threads):
            if key in replaced or not new.threads[key]["start"]:
                continue
            c, t = key
            use = new.use[key]
            changed = []
            units = set()
            if use["lu_own"] or use["lu_read"]:
                units.add(t // 2)
            if use["lu_other"] or use["lux_read"]:
                units.add(1 - t // 2)
            pins = set(new.drive[key])
            for number in range(isa.N_OUT):                 # pins that are outputs of its line units
                for word in (old.matrix[number], new.matrix[number]):
                    unit = _line_unit_of(word)
                    if unit and unit[0] == c and unit[1] in units:
                        pins.add(number)
            for number in sorted(new.drive[key]):           # and line units that reach its own pins
                unit = _line_unit_of(new.matrix[number])
                if unit:
                    units.add(unit[1])
            for number in sorted(pins):
                if old.matrix[number] != new.matrix[number]:
                    changed.append("pin %s" % isa.DRIVE_PINS[number])
            for unit in sorted(units):
                if old.units.get((c, unit)) != new.units.get((c, unit)):
                    changed.append("line unit %d" % unit)
            for block in (2 * t, 2 * t + 1):
                if (old.memgrp[c] ^ new.memgrp[c]) >> (2 * block) & 3:
                    changed.append("the group of memory block %d" % block)
            for region_key in sorted(set(old.regions) | set(new.regions)):
                before, after = old.regions.get(region_key), new.regions.get(region_key)
                group = new.threads[key]["group"]
                if region_key[0] == c and before != after and any(r and r["group"] == group for r in (before, after)):
                    changed.append("the memory region at 0x%03X of its group" % region_key[1])
            name = str(t) if c == 0 else "(%d, %d)" % (c, t)
            errors += [_problem("affects", t, c, what, name) for what in changed]
        if errors:
            raise BoardError(errors)

    @staticmethod
    def _pins_to_write(old, new, replaced, units):
        """Numbers of the pins whose word the load writes."""
        if old is None:
            return list(range(isa.N_OUT))

        def driven(image, keys):
            return set(n for key in keys for n in image.drive.get(key, ()))

        kept = driven(new, [key for key in new.threads if key not in replaced])
        of_replaced = driven(old, replaced) | driven(new, replaced)
        was_used = driven(old, old.drive) | old.declared
        is_used = driven(new, new.drive) | new.declared
        result = []
        for n in range(isa.N_OUT):
            before, after = old.matrix[n], new.matrix[n]
            of_changed_unit = _line_unit_of(before) in units or _line_unit_of(after) in units
            dropped = n in was_used and n not in is_used            # it is released
            to_idle = (n not in kept and _line_unit_of(after) is None
                       and (old.idle[n] != new.idle[n] or n in new.explicit and n in of_replaced))
            if before != after or of_changed_unit or dropped or to_idle:
                result.append(n)
        return result

    @staticmethod
    def _flags_to_clear(new, replaced, units, cluster):
        """Mask of FLAGS: the mailboxes of the replaced threads, and the flags of the line units that are written or
        that only replaced threads use."""
        def users(unit, keys):
            found = False
            for c, t in keys:
                if c == cluster and (c, t) in new.threads:
                    use = new.use[c, t]
                    if t // 2 == unit:
                        found = found or use["lu_own"] or use["lu_read"]
                    else:
                        found = found or use["lu_other"] or use["lux_read"]
            return found

        kept = [key for key in new.threads if key not in replaced]
        flags = 0
        for c, t in replaced:
            if c == cluster:
                flags |= 3 << (2 * t)
        for u in range(isa.N_LU):
            if (cluster, u) in units or users(u, replaced) and not users(u, kept):
                flags |= 0xF << (isa.FLAGS_LU_SHIFT + 4 * u)
        return flags

    def _middle_writes(self, old, new, replaced, units, stop_mask):
        full = old is None
        clusters = range(self.n_cluster)
        writes = []

        def lu(key, offset, words, what):
            writes.append(Write(key[0], isa.ADDR_LU[key[1]] + offset, words, "line unit %d: %s" % (key[1], what)))

        def system(c, name, value):
            writes.append(Write(c, isa.sys_address(name), [value], name))

        def pins(numbers, held, what):
            items = []
            for n in numbers:
                word = new.matrix[n]
                if held and _line_unit_of(word):        # until the unit is on: group and cluster, moved by nobody
                    word &= 3 << isa.PIN_GROUP_SHIFT | 1 << isa.PIN_CLUSTER_SHIFT
                items.append((isa.CHIP_PIN0 + n, word | new.idle[n]))
            for address, values in _runs(items):
                writes.append(Write(isa.CHIP, address, values, what))

        # A pin that takes a line is taken off it before the unit changes, and gets it back when the unit is on.
        changed_pins = self._pins_to_write(old, new, replaced, units)
        pins(changed_pins, True, "pin matrix")
        for key in units:
            lu(key, isa.LU_REGS.index("CTRL"), [0], "disable")

        for c in clusters:
            if stop_mask[c]:
                errors = sum(0xF << (4 * t) for t in range(isa.N_THREAD) if stop_mask[c] >> t & 1)
                events = sum(0x3 << (2 * t) for t in range(isa.N_THREAD) if stop_mask[c] >> t & 1)
                system(c, "ERR", errors)
                system(c, "HEV", events)

        for c, t in sorted(replaced):
            if (c, t) in new.threads and new.threads[c, t]["words"]:
                writes.append(Write(c, isa.program_address(t), new.threads[c, t]["words"], "program %d" % t))
        for c, t in sorted(replaced):
            if (c, t) in new.threads:
                items = [(isa.data_address(t, index), value) for index, value in new.threads[c, t]["data"]]
                for address, values in _runs(items):
                    writes.append(Write(c, address, values, "data of thread %d" % t))
        for key in sorted(new.regions):
            c, address = key
            region = new.regions[key]
            if not region["words"]:
                continue
            members = [k for k in new.threads if k[0] == c and new.threads[k]["group"] == region["group"]]
            started_again = (any(k in replaced for k in members)
                             and not any(k not in replaced and new.threads[k]["start"] for k in members))
            if full or old.regions.get(key) != region or started_again:
                writes.append(Write(c, address, region["words"], "memory region"))

        for key in units:
            unit = new.units.get(key)
            if unit is None:
                if old is not None and old.units[key]["cfg"]:             # it is taken out: clear its eFPGA
                    lu(key, isa.LU_CFG, [0] * len(old.units[key]["cfg"]), "clear the eFPGA")
                continue
            lu(key, isa.LU_REGS.index("TXC"), [unit["txc"]], "TXC")
            lu(key, isa.LU_REGS.index("DIV"), [unit["div"], unit["sync"], unit["psel"]], "DIV SYNC PSEL")
            lu(key, isa.LU_REGS.index("POLYL"),
               [unit["poly"] & 0xFFFF, unit["poly"] >> 16, unit["seed"] & 0xFFFF, unit["seed"] >> 16], "CRC")
            lu(key, isa.LU_REGS.index("CRCL"), [0], "load the seed")
            lu(key, isa.LU_REGS.index("MID"), [unit["mid"]], "MID")
            cfg = list(unit["cfg"])
            if old is not None and key in old.units:
                cfg += [0] * (len(old.units[key]["cfg"]) - len(cfg))       # clear what the old one had
            if cfg:
                lu(key, isa.LU_CFG, cfg, "eFPGA")

        for c in clusters:
            if full or old.group[c] != new.group[c]:
                system(c, "GROUP", new.group[c])
            if full or old.memgrp[c] != new.memgrp[c]:
                system(c, "MEMGRP", new.memgrp[c])

        for c in clusters:
            flags = 0xFFFF if full else self._flags_to_clear(new, replaced, units, c)
            if flags:
                system(c, "FLAGS", flags)
            errors = 0
            for cluster, u in units:
                if cluster == c:
                    errors |= (isa.ERR2_OVERRUN | isa.ERR2_REFUSED | isa.ERR2_GAP) << u
            if errors:
                system(c, "ERR2", errors)

        for key in units:
            unit = new.units.get(key)
            if unit is not None and unit["ctrl"]:
                lu(key, isa.LU_REGS.index("CTRL"), [unit["ctrl"]], "enable")

        pins([n for n in changed_pins if _line_unit_of(new.matrix[n])], False, "pins on their lines")
        for c in clusters:
            if full or old.irqen[c] != new.irqen[c]:
                system(c, "IRQEN", new.irqen[c])
        return writes
