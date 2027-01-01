"""Self-test of the chip, from the host port to the groups.

    results = run(link, pins)

link is a quartet.link.Link. pins drives and reads the pins of the chip from outside: drive(name, level),
read(name, pull), release(name) and period_us(name, periods), with the names "ui3", "uio0", "uo7". These two are
all that depends on the board, so the same file runs on the demo board (MicroPython) and against a simulation.

results is {stage: {"ok": bool, "skipped": bool, "checks": int, "errors": [text]}}. The stage efpga also has "spans", the
clocks between the two times around each edge; "chance", with which a wrong CAP would pass in the worst line unit; and
"late", how many of its errors only say that the link is too slow for a check: if all of them do, the chip was not
measured there, and nothing is wrong with it.
"""
import json

from quartet import isa

STAGES = ("host", "registers", "memory", "sum", "threads", "paths", "deadline", "pins", "mail", "lines", "efpga",
          "groups")
POLLS = 200                         # reads of a flag before giving up; the longest real wait is 16,000 clocks
RESULT = 64                         # word of the page where the programs leave their results
EDGES = 10                          # tries to see CAP in time
UNSET = 0xDEAD                      # what a result has before the program writes it
UIO = tuple("uio%d" % n for n in range(8))
IN_PINS = isa.READ_PINS[:13]        # the order of SYS.PINS
OUT_PINS = isa.DRIVE_PINS           # the order of the words PIN0 to PIN13
OFFSETS = (0, 1, 3, 5, 9, 10, 12)   # selectors 1 to 7 of output j of the eFPGA take the elements (j + offset) % 16
PARITY = 0x6996                     # truth table of the parity of the four inputs of an element
INVERTED = 0x00F0                   # elements that compute its opposite while element_muxes() runs


def pattern(seed, address):
    """A different word at every address: a word at the wrong address cannot pass for the right one."""
    return (address * 0x9E37 + 0x5A5A + seed * 0x3C3D) & 0xFFFF


INVERSE = 0x7787                    # 0x9E37 * 0x7787 = 1 modulo 0x10000: from a word back to its address


def load_programs():
    path = __file__.replace("\\", "/")
    folder = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
    with open(folder + "programs.json") as handle:
        return json.load(handle)


class Test:
    def __init__(self, link, pins, quick, chip_hz):
        self.link, self.pins, self.quick, self.chip_hz = link, pins, quick, chip_hz
        self.images = load_programs()
        self.n = 1                  # clusters, until the host port stage has asked
        self.errors, self.checks, self.spans, self.late, self.chance = [], 0, [], 0, 0
        self.sure, self.edges = 1, EDGES

    # -- access ---------------------------------------------------------------
    def read(self, c, address, count=1):
        return self.link.read(c, address, count)

    def word(self, c, address):
        return self.link.read_word(c, address)

    def write(self, c, address, words):
        self.link.write(c, address, words)

    def get(self, c, name):
        return self.word(c, isa.sys_address(name))

    def put(self, c, name, value):
        self.write(c, isa.sys_address(name), value)

    def unit(self, c, u, name, value):
        self.write(c, isa.ADDR_LU[u] + isa.LU_REGS.index(name), value)

    def status(self, c, u, name):
        offset = isa.LU_CAP if name == "CAP" else isa.LU_REGS.index(name)
        return self.word(c, isa.ADDR_LU[u] + offset)

    def chip(self, offset, value=None):
        if value is None:
            return self.word(isa.CHIP, offset)
        self.write(isa.CHIP, offset, value)

    def pin_word(self, number, word):
        self.write(isa.CHIP, isa.CHIP_PIN0 + number, word)

    def time(self):
        while True:
            high = self.get(0, "TIMEH")
            low = self.get(0, "TIMEL")
            if self.get(0, "TIMEH") == high:
                return high << 16 | low

    def timed_drive(self, name, level):
        """Drives a pin. Returns a time before the edge and one after it, as close as the link allows. pins may have a
        way of its own, with fewer steps."""
        if hasattr(self.pins, "timed_drive"):
            return self.pins.timed_drive(name, level)
        before = self.time()
        self.pins.drive(name, level)
        return before, self.time()

    # -- checks ---------------------------------------------------------------
    def expect(self, ok, text, *values):
        self.checks += 1
        if not ok:
            self.errors.append(text % values if values else text)
        return ok

    def equal(self, got, want, what, *values):
        self.checks += 1
        if got != want:
            self.errors.append("%s is 0x%04X instead of 0x%04X" % (what % values if values else what, got, want))
        return got == want

    # -- the chip -------------------------------------------------------------
    def clean(self):
        """Every thread stopped, every unit off, every pin released, every flag cleared."""
        for c in range(self.n):
            self.put(c, "RUN", 0)
            for u in range(isa.N_LU):
                self.unit(c, u, "CTRL", 0)
            for name in ("GROUP", "MEMGRP", "IRQEN"):
                self.put(c, name, 0)
            self.put(c, "FLAGS", 0xFFFF)
            self.put(c, "HEV", 0xFF)
            self.put(c, "ERR", 0xFFFF)
            self.put(c, "ERR2", 0xFF)
        self.write(isa.CHIP, isa.CHIP_PIN0, [0] * isa.N_OUT)
        self.chip(isa.CHIP_HERR, 1)
        for name in UIO:
            self.pins.release(name)
        for n in range(3, 8):
            self.pins.drive("ui%d" % n, 0)

    def load(self, c, t, name, data=()):
        """Program and data page of a thread, which has to be stopped. The rest of the first 128 words of the page is
        UNSET: a result that nobody wrote cannot be left over from an earlier stage."""
        image = self.images["programs"][name]
        self.write(c, isa.program_address(t), image["words"])
        self.write(c, isa.data_address(t, 0), [UNSET] * (RESULT + 64))
        for index, value in image.get("data", []):
            self.write(c, isa.data_address(t, index), value)
        for index, value in data:
            self.write(c, isa.data_address(t, index), value)

    def wait(self, c, name, mask):
        """Until the bits of mask are all set in a system register. False if they never are."""
        for _ in range(POLLS):
            if self.get(c, name) & mask == mask:
                return True
        return False

    def finish(self, c, threads, what):
        """Waits for the notify of these threads and reports those that stay silent."""
        mask = 0
        for t in threads:
            mask |= 1 << 2 * t
        if self.wait(c, "HEV", mask):
            return True
        events = self.get(c, "HEV")
        for t in threads:
            if not events >> 2 * t & 1:
                self.expect(False, "cluster %d thread %d: %s did not finish, pc 0x%03X", c, t, what,
                            self.get(c, "PC%d" % t))
        return False

    def start(self, c, mask):
        self.put(c, "RUN", 0)           # a thread that still ran would not start at the top
        self.put(c, "HEV", 0xFF)
        self.put(c, "RUN", mask)

    def no_errors(self, c, what):
        self.equal(self.get(c, "ERR"), 0, "cluster %d: ERR after %s", c, what)

    # -- 1: host port -----------------------------------------------------------
    def host(self):
        self.chip(isa.CHIP_HERR, 1)
        ident = self.chip(isa.CHIP_ID)
        if not self.equal(ident, isa.ID_VALUE, "ID"):
            self.errors[-1] += " (no chip: project, clock, reset, select or wiring)"
            return False
        size = self.chip(isa.CHIP_SIZE)
        self.equal(size >> 4 & 0xFF, 16, "LUTs of an eFPGA in SIZE")
        for value in (0xA5A5, 0x5A5A, 0x0000):
            self.chip(isa.CHIP_SUM, value)
            self.equal(self.chip(isa.CHIP_SUM), value, "SUM")
        burst = self.read(isa.CHIP, isa.CHIP_ID, 4)
        self.expect(burst == [isa.ID_VALUE, size, 0, 0], "a read of four registers gives %s", burst)
        # A cluster that does not exist reads 0, so the second one is asked for, too. Through its mailbox flags, so
        # that a fault of a memory does not fail this stage.
        found = 0
        for c in range(isa.MAX_CLUSTER):
            self.put(c, "RUN", 0)
            self.put(c, "FLAGS", 0xFFFF)
            self.put(c, "MAIL", 0x41 + c)
            if self.get(c, "FLAGS") == 0x41 + c:
                found += 1
            self.put(c, "FLAGS", 0xFFFF)
        self.n = size & 0xF
        self.equal(self.n, found, "number of clusters in SIZE")
        if self.n not in (1, 2) or self.n != found:
            self.n = found or 1
        self.equal(self.chip(isa.CHIP_HERR), 0, "HERR")
        return True

    # -- 2: registers -----------------------------------------------------------
    def registers(self):
        self.clean()
        for c in range(self.n):
            pcs = self.read(c, isa.sys_address("PC0"), 4)
            self.expect(pcs == [0, 0x100, 0x200, 0x300], "cluster %d: PC of stopped threads %s", c, pcs)
            for t in range(isa.N_THREAD):
                self.write(c, isa.program_address(t), self.images["programs"]["spin"]["words"])
            for value in (0x5, 0xA, 0xF, 0x0):
                self.put(c, "RUN", value)
                self.equal(self.get(c, "RUN"), value, "cluster %d: RUN", c)
            for name, value, flags in (("MAIL", 0x55, 0x55), ("MAIL", 0xAA, 0xFF), ("FLAGS", 0x0F, 0xF0),
                                       ("FLAGS", 0xF0, 0)):
                self.put(c, name, value)
                self.equal(self.get(c, "FLAGS"), flags, "cluster %d: FLAGS after %s", c, name)
            for u in range(isa.N_LU):
                for seed in (0xA5C31E78, 0x5A3CE187):
                    self.unit(c, u, "SEEDL", seed & 0xFFFF)
                    self.unit(c, u, "SEEDH", seed >> 16)
                    self.unit(c, u, "CRCL", 0)
                    self.equal(self.status(c, u, "CRCL"), seed & 0xFFFF, "cluster %d unit %d: CRCL", c, u)
                    self.equal(self.status(c, u, "CRCH"), seed >> 16, "cluster %d unit %d: CRCH", c, u)
                self.put(c, "ERR2", 0xFF)
                self.unit(c, u, "TXD", 0)       # a word for a unit that is off is an error
                self.equal(self.get(c, "ERR2"), isa.ERR2_REFUSED << u, "cluster %d: ERR2", c)
                self.put(c, "ERR2", isa.ERR2_REFUSED << u)
                self.equal(self.get(c, "ERR2"), 0, "cluster %d: ERR2 cleared", c)
                self.equal(self.status(c, u, "STAT") & 1, 0, "cluster %d unit %d: STAT sending", c, u)
            before, after = self.time(), self.time()
            self.expect(0 < (after - before) & 0xFFFFFFFF < 1 << 26, "TIME goes from %d to %d", before, after)
        if self.n == 1:
            self.put(1, "MAIL", 0xFF)
            self.equal(self.get(1, "FLAGS"), 0, "FLAGS of the cluster that does not exist")
            self.equal(self.get(0, "FLAGS"), 0, "FLAGS of cluster 0 after a write to cluster 1")

    # -- 3: memories ------------------------------------------------------------
    def addresses(self):
        if not self.quick:
            return [(0, isa.MEM_WORDS)]
        picked = {0, isa.MEM_WORDS - 1}
        for bit in range(10):
            picked.add(1 << bit)
            picked.add(1023 ^ 1 << bit)
        runs = []
        for address in sorted(picked):
            if runs and runs[-1][0] + runs[-1][1] == address:
                runs[-1][1] += 1
            else:
                runs.append([address, 1])
        return [tuple(run) for run in runs]

    def memory(self):
        """Each word different, all memories written before any is read: a stuck or shorted address line, or two
        memories that answer as one, leave a word where another should be. Then the same, inverted."""
        self.clean()
        memories = [(c, base, name) for c in range(self.n)
                    for base, name in ((isa.ADDR_DATA, "data"), (isa.ADDR_PROG, "program"))]
        runs = self.addresses()
        for flip in (0, 0xFFFF):
            for k, (c, base, _) in enumerate(memories):
                for first, count in runs:
                    for start in range(first, first + count, 128):
                        end = min(start + 128, first + count)
                        self.write(c, base + start, [pattern(k, a) ^ flip for a in range(start, end)])
            for k, (c, base, name) in enumerate(memories):
                wrong, bits, example = 0, 0, ""
                for first, count in runs:
                    for start in range(first, first + count, 128):
                        length = min(128, first + count - start)
                        for a, got in enumerate(self.read(c, base + start, length), start):
                            want = pattern(k, a) ^ flip
                            if got != want:
                                if not wrong:
                                    example = "0x%03X reads 0x%04X instead of 0x%04X" % (a, got, want)
                                    other = ((got ^ flip) - pattern(k, 0)) * INVERSE & 0xFFFF
                                    if other < isa.MEM_WORDS:
                                        example += ", the word of 0x%03X: address lines" % other
                                wrong += 1
                                bits |= got ^ want
                self.expect(not wrong, "cluster %d %s memory: %d words wrong, bits 0x%04X; %s", c, name, wrong, bits,
                            example)

    # -- 4: sum of the writes ---------------------------------------------------
    def sum(self):
        self.clean()
        self.chip(isa.CHIP_SUM, 0x1234)
        total = 0x1234
        for c, address, words in ((0, isa.ADDR_DATA, [0xFFFF, 0x8000, 1, 0x7FFF]),
                                  (0, isa.ADDR_PROG, [0x0F0F, 0xF0F0]),
                                  (self.n - 1, 0x3FF, [0x8001]),
                                  (0, isa.sys_address("MAIL"), [0x0055]),
                                  (isa.CHIP, 0x1FF, [0x0300])):     # a register that does not exist
            self.write(c, address, words)
            total += sum(words)
        self.equal(self.chip(isa.CHIP_SUM), total & 0xFFFF, "SUM")
        self.equal(self.chip(isa.CHIP_HERR), 0, "HERR")
        self.put(0, "FLAGS", 0xFFFF)

    # -- 5: threads ---------------------------------------------------------------
    def threads(self):
        for name in ("threads", "control"):
            self.instructions(name)

    def instructions(self, name):
        image = self.images["programs"][name]
        for c in range(self.n):             # one cluster at a time: a pin belongs to one of them
            self.clean()
            self.write(isa.CHIP, isa.CHIP_PIN0, [c << isa.PIN_CLUSTER_SHIFT] * isa.N_OUT)
            for t in range(isa.N_THREAD):
                self.load(c, t, name)
            before = self.time()
            self.start(c, 0xF)
            self.finish(c, range(isa.N_THREAD), name)
            after = self.time()
            events = self.get(c, "HEV")
            for t in range(isa.N_THREAD):
                if not events >> 2 * t & 1:
                    continue
                page = self.read(c, isa.data_address(t, 0), RESULT + 64)
                for index, value, per_thread, what in image["expect"]:
                    want = (value + (t << 8 if per_thread else 0)) & 0xFFFF
                    self.equal(page[RESULT + index], want, "cluster %d thread %d: %s", c, t, what)
                if name == "threads":
                    stamp = page[RESULT + 63] << 16 | page[RESULT + 62]
                    self.expect((stamp - before) & 0xFFFFFFFF <= (after - before) & 0xFFFFFFFF,
                                "cluster %d thread %d: now and nowh give %d, not between %d and %d", c, t, stamp,
                                before, after)
                    self.equal(page[3], (t ^ 1) << 8 | 0x40, "cluster %d thread %d: word from the partner", c, t)
            self.no_errors(c, name)
            self.put(c, "RUN", 0)

    # -- 6: what threads reach, seen from both sides ------------------------------
    def paths(self):
        """The host writes and a thread reads, and the other way round: two address or data lines that are swapped
        on one of the two ways only show up here."""
        self.clean()
        image = self.images["programs"]["paths"]
        spin = self.images["programs"]["spin"]["words"][0]
        data = [0, 0x3FF]
        for bit in range(10):
            data += [1 << bit, 0x3FF ^ 1 << bit]
        targets = image["targets"]
        for c in range(self.n):
            for start in range(0, isa.MEM_WORDS, 128):      # a jump that goes astray stays where it lands
                self.write(c, isa.ADDR_PROG + start, [spin] * 128)
            for address, words in targets:
                self.write(c, isa.ADDR_PROG + address, words)
            self.load(c, 3, "paths", [(16 + i, a) for i, a in enumerate(data)] +
                      [(40 + i, target[0]) for i, target in enumerate(targets)])
            for address in data:
                self.write(c, address, pattern(9, address))
            self.start(c, 0x8)
            if not self.finish(c, (3,), "paths"):
                self.put(c, "RUN", 0)
                continue
            got = self.read(c, isa.data_address(3, RESULT), len(data) + len(targets) + 4)
            for i, address in enumerate(data):
                self.equal(got[i], pattern(9, address), "cluster %d: word 0x%03X as a thread reads it", c, address)
                self.equal(self.word(c, address), pattern(9, address) ^ 0xFFFF,
                           "cluster %d: word 0x%03X that a thread wrote", c, address)
            for i, (address, _) in enumerate(targets):
                self.equal(got[len(data) + i], i + 1, "cluster %d: number of the code at 0x%03X", c, address)
            seeds = got[len(data) + len(targets):]
            for value, want, what in zip(seeds, (0x1357, 0x2468, 0xBABE, 0xCAFE),
                                         ("LU.CRCL", "LU.CRCH", "LUX.CRCL", "LUX.CRCH")):
                self.equal(value, want, "cluster %d: %s as a thread reads it", c, what)
            self.no_errors(c, "paths")
            self.put(c, "RUN", 0)

    # -- 7: deadlines -----------------------------------------------------------
    def deadline(self):
        half = 3000 if self.quick else 30000
        periods = 8 if self.quick else 20
        for c in range(self.n):
            self.clean()
            where = c << isa.PIN_CLUSTER_SHIFT
            self.pin_word(8, where)
            self.pin_word(9, where)
            self.load(c, 0, "wave", [(16, half)])
            self.start(c, 1)
            got = self.pins.period_us("uo0", periods)
            want = periods * 2 * half * 1e6 / self.chip_hz
            if self.expect(got is not None, "cluster %d: no wave on uo0, pc 0x%03X", c, self.get(c, "PC0")):
                self.expect(abs(got - want) <= want * 0.005 + 2,
                            "cluster %d: %d periods of the wave take %d us instead of %d: clock of the chip?", c,
                            periods, int(got), int(want))
            self.no_errors(c, "the wave")
            self.put(c, "RUN", 0)

            self.pin_word(0, where | isa.PIN_ENABLE)        # uio0 is low before the threads start
            self.load(c, 0, "edge_out")
            self.load(c, 1, "edge_in")
            self.start(c, 3)
            if self.finish(c, (0, 1), "edge"):
                late = (self.page_word(c, 1, 32) - self.page_word(c, 0, 32)) & 0xFFFF
                self.equal(late, 9, "cluster %d: clocks from a deadline to `now` after `waitp` of the edge", c)
            self.no_errors(c, "the edge")
            self.put(c, "RUN", 0)

            self.pin_word(8, where)
            self.load(c, 0, "lost")
            self.load(c, 1, "late")
            self.start(c, 3)
            if self.finish(c, (0, 1), "late and lost"):
                self.equal(self.get(c, "ERR"), 0x12, "cluster %d: ERR for a lost and a late action", c)
            self.put(c, "RUN", 0)
            self.put(c, "ERR", 0xFFFF)

    def page_word(self, c, t, index):
        return self.word(c, isa.data_address(t, index))

    # -- 8: pins ------------------------------------------------------------------
    def levels(self, uio, uo, what, *values):
        """uio: 8 characters for uio0 to uio7, uo: 6 for uo0 1 4 5 6 7. 0, 1 or z (released)."""
        what = what % values if values else what
        for name, want in zip(OUT_PINS, uio + uo):
            if want == "z":
                up, down = self.pins.read(name, "up"), self.pins.read(name, "down")
                self.expect(up == 1 and down == 0, "%s: %s is not released, reads %d with pull-up and %d with "
                            "pull-down", what, name, up, down)
            else:
                got = self.pins.read(name, "up")            # a pin that nothing drives reads 1
                self.expect(got == int(want), "%s: %s is %d instead of %s", what, name, got, want)

    def pins_stage(self):
        self.clean()
        codes = [0, 0x3FFF]
        for k in range(4):                  # every pin has its own sequence: two that are joined differ once
            code = sum((i >> k & 1) << i for i in range(isa.N_OUT))
            codes += [code, code ^ 0x3FFF]
        for code in codes:
            self.write(isa.CHIP, isa.CHIP_PIN0,
                       [isa.PIN_ENABLE | (isa.PIN_LEVEL if code >> i & 1 else 0) for i in range(isa.N_OUT)])
            bits = "".join("01"[code >> i & 1] for i in range(isa.N_OUT))
            self.levels(bits[:8], bits[8:], "set by the pin matrix")
        self.write(isa.CHIP, isa.CHIP_PIN0, [0] * isa.N_OUT)
        self.levels("z" * 8, "000000", "released by the pin matrix")

        codes = [0, 0x1FFF]
        for k in range(4):
            code = sum((i >> k & 1) << i for i in range(13))
            codes += [code, code ^ 0x1FFF]
        for code in codes:
            for i, name in enumerate(IN_PINS):
                self.pins.drive(name, code >> i & 1)
            for c in range(self.n):
                self.equal(self.get(c, "PINS"), code, "cluster %d: PINS", c)
        for name in UIO:
            self.pins.release(name)

        for c in range(self.n):
            self.moved(c)

    def phase(self, c, what):
        if not self.finish(c, (0,), "pins, " + what):
            return False
        self.put(c, "HEV", 0xFF)
        return True

    def moved(self, c):
        """The pins under the instructions of a thread."""
        self.clean()
        where = c << isa.PIN_CLUSTER_SHIFT
        self.write(isa.CHIP, isa.CHIP_PIN0, [where] * isa.N_OUT)
        self.load(c, 0, "pins")
        self.start(c, 1)
        for what, uio, uo in (("PORT, hi and lo", "01011010", "101010"),
                              ("PORT, the opposite", "10100101", "010101"),
                              ("PORTZ and pair=", "zzzzzzzz", "101001"),
                              ("hi, lo and z", "10z01001", "101001"),
                              ("out: x4, t and clk=", "10100101", "100010")):
            if not self.phase(c, what):
                return
            self.levels(uio, uo, "cluster %d, %s", c, what)
            self.put(c, "MAIL", 1)
        if not self.phase(c, "release"):
            return
        uio, ui = 0xC6, 0x16                # ui3 to ui7 as a number whose highest bit is ui3; ui7 low
        for i in range(8):
            self.pins.drive(UIO[i], uio >> i & 1)
        for i in range(5):
            self.pins.drive("ui%d" % (3 + i), ui >> (4 - i) & 1)
        self.put(c, "MAIL", 1)
        if not self.phase(c, "in"):
            return
        self.equal(self.page_word(c, 0, 32), uio, "cluster %d: uio read with in x4", c)
        self.equal(self.page_word(c, 0, 33), ui, "cluster %d: ui3 to ui7 read with in", c)
        self.equal(self.pins.read("uo7"), 1, "cluster %d: uo7 as the clock of in", c)
        self.expect(not self.get(c, "HEV") & 2, "cluster %d: waitp ui7, 1 did not wait", c)
        self.pins.drive("ui7", 1)
        self.expect(self.wait(c, "HEV", 2), "cluster %d: waitp ui7, 1 did not see the level", c)
        self.no_errors(c, "pins")
        self.put(c, "RUN", 0)
        for name in UIO:
            self.pins.release(name)

    # -- 9: mailboxes, flags, interrupt -------------------------------------------
    def irq(self, want, what, *values):
        got = self.pins.read("uo2")
        self.expect(got == want, "interrupt pin is %d instead of %d: %s", got, want,
                    what % values if values else what)

    def mail(self):
        self.clean()
        self.irq(0, "nothing is enabled")
        for c in range(self.n):
            for k in (1, 2, 3):
                for t in range(isa.N_THREAD):
                    self.load(c, t, "ring", [(16, k)])
                self.start(c, 0xF)
                self.put(c, "MAIL", 0xAA)
                if not self.wait(c, "HEV", 0xFF):
                    events = self.get(c, "HEV")
                    for t in range(isa.N_THREAD):
                        self.expect(events >> 2 * t & 3 == 3, "cluster %d: the flag from thread %d did not reach "
                                    "thread %d", c, t ^ k, t)
                else:
                    self.equal(self.get(c, "FLAGS"), 0, "cluster %d: FLAGS after the ring", c)
                self.put(c, "RUN", 0)
                self.put(c, "FLAGS", 0xFFFF)
            self.no_errors(c, "the ring")
            self.put(c, "HEV", 0xFF)
            self.load(c, 1, "tell")                 # `notify 1` of thread 1: host event 2
            self.start(c, 2)
            self.wait(c, "HEV", 4)
            self.put(c, "RUN", 0)
            self.irq(0, "cluster %d, event 2 is not enabled", c)
            self.put(c, "IRQEN", 0x04)
            self.irq(1, "cluster %d, event 2 enabled", c)
            self.put(c, "IRQEN", 0x08)
            self.irq(0, "cluster %d, another event enabled", c)
            self.put(c, "IRQEN", 0x04)
            self.put(c, "HEV", 0x04)
            self.irq(0, "cluster %d, event 2 cleared", c)
            self.put(c, "ERR", 0xFFFF)
            self.put(c, "IRQEN", isa.IRQEN_ERRORS)
            self.irq(0, "cluster %d, no error", c)
            self.unit(c, 0, "TXD", 0)
            self.irq(1, "cluster %d, an error", c)
            self.put(c, "ERR2", 0xFF)
            self.irq(0, "cluster %d, the error cleared", c)
            self.put(c, "IRQEN", 0)
        if self.n == 2:
            self.clean()
            for c in range(2):
                self.put(c, "GROUP", 0xF << isa.GROUP_OPEN_SHIFT)
                for t in range(isa.N_THREAD):
                    self.load(c, t, "across")
                self.start(c, 0xF)
            for c in range(2):
                self.put(c, "MAIL", 0xAA)
            for c in range(2):
                self.finish(c, range(isa.N_THREAD), "signalx")
                self.no_errors(c, "signalx")
                self.put(c, "RUN", 0)
                self.put(c, "GROUP", 0)

    # -- 10: line units -------------------------------------------------------------
    def send(self, c, u, word, bits=16, tag=0, crc=0, receives=True):
        """One word out of a unit that hears itself. Returns what it received, or None."""
        flags = isa.FLAGS_LU_SHIFT + 4 * u
        self.put(c, "FLAGS", 0xF << flags)
        self.unit(c, u, "TXC", (bits - 1) | tag << 4 | crc)
        self.unit(c, u, "TXD", word)
        if receives:
            if not self.wait(c, "FLAGS", 2 << flags):
                return None
            return self.status(c, u, "RXD")
        for _ in range(POLLS):
            if not self.status(c, u, "STAT") & 3:
                return 0
        return None

    def heard(self, c, u, got, want, what, *values):
        text = "cluster %d unit %d: %s" % (c, u, what % values if values else what)
        if self.expect(got is not None, "%s: no word received", text):
            self.equal(got, want, text)

    def lines(self):
        for c in range(self.n):
            for u in range(isa.N_LU):
                self.loop(c, u)

    def loop(self, c, u):
        self.clean()
        for offset, word in enumerate(self.images["loop"]):
            self.write(c, isa.ADDR_LU[u] + isa.LU_CFG + offset, word)
        # Line 0 to uio4, and the eFPGA pin 0 from it.
        self.pin_word(4, 1 << isa.PIN_SOURCE_SHIFT | u << isa.PIN_UNIT_SHIFT | 1 << isa.PIN_ENABLE_SHIFT |
                      c << isa.PIN_CLUSTER_SHIFT)
        self.unit(c, u, "PSEL", 0xFFF4)
        on = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN
        synced = on | isa.CTRL_TXSYNC | 15 << isa.CTRL_RXNB_SHIFT

        for div, mid, word in ((8, 5, 0x6C35), (25, 12, 0x93CA), (100, 50, 0xA50F), (1000, 500, 0x5AF0)):
            for msb in (0, isa.CTRL_MSB):
                self.unit(c, u, "CTRL", 0)
                self.unit(c, u, "DIV", div)
                self.unit(c, u, "MID", mid)
                self.unit(c, u, "CTRL", synced | msb)
                for wired in (0, 1):
                    self.heard(c, u, self.send(c, u, word, tag=wired), word, "%d clocks a bit, %s, %s", div,
                               "high bit first" if msb else "low bit first",
                               "through uio4" if wired else "inside")
                    word ^= 0xFFFF
        self.equal(self.status(c, u, "STAT") >> 12, 15, "cluster %d unit %d: bits of the word in STAT", c, u)

        # The transmitter on its own timer, and short words.
        self.unit(c, u, "CTRL", 0)
        self.unit(c, u, "DIV", 6)
        self.unit(c, u, "CTRL", on | 15 << isa.CTRL_RXNB_SHIFT)
        self.heard(c, u, self.send(c, u, 0x3A65), 0x3A65, "without TXSYNC")
        for bits, word in ((1, 1), (5, 0x16), (8, 0x9D)):
            self.unit(c, u, "CTRL", 0)
            self.unit(c, u, "CTRL", on | (bits - 1) << isa.CTRL_RXNB_SHIFT)
            self.heard(c, u, self.send(c, u, word, bits), word, "word of %d bits", bits)
        self.equal(self.get(c, "ERR2"), 0, "cluster %d: ERR2 after the words", c)

        self.crc32(c, u, synced)
        self.crc15(c, u, synced)

        # Start pattern: nothing is received before the last eight bits are SYNC.
        self.unit(c, u, "CTRL", 0)
        self.unit(c, u, "SYNC", 0xD5)
        self.unit(c, u, "CTRL", on | isa.CTRL_HUNT | 15 << isa.CTRL_RXNB_SHIFT)
        hunting = isa.STAT_HUNTING
        self.equal(self.status(c, u, "STAT") & hunting, hunting, "cluster %d unit %d: STAT before SYNC", c, u)
        self.send(c, u, 0x1234, receives=False)
        self.equal(self.status(c, u, "STAT") & hunting, hunting, "cluster %d unit %d: STAT without SYNC", c, u)
        self.send(c, u, 0xD555, receives=False)
        self.equal(self.status(c, u, "STAT") & hunting, 0, "cluster %d unit %d: STAT after SYNC", c, u)
        self.heard(c, u, self.send(c, u, 0x7E81), 0x7E81, "first word after SYNC")
        self.equal(self.get(c, "ERR2"), 0, "cluster %d: ERR2 after the start pattern", c)
        self.unit(c, u, "CTRL", 0)
        self.pin_word(4, 0)

    def seed_crc(self, c, u, poly, seed):
        for name, value in (("POLYL", poly & 0xFFFF), ("POLYH", poly >> 16), ("SEEDL", seed & 0xFFFF),
                            ("SEEDH", seed >> 16), ("CRCL", 0)):
            self.unit(c, u, name, value)

    def crc32(self, c, u, synced):
        """CRC of Ethernet over two words, sent and received through the pin, then the CRC itself."""
        poly, crc = 0x04C11DB7, 0xFFFFFFFF
        self.unit(c, u, "CTRL", 0)
        self.unit(c, u, "DIV", 8)
        self.unit(c, u, "MID", 5)
        self.seed_crc(c, u, poly, crc)
        self.unit(c, u, "CTRL", synced | isa.CTRL_CRCINV)
        for word in (0xC3A1, 0x0F58):
            self.heard(c, u, self.send(c, u, word, tag=1), word, "word under a CRC")
            crc = crc_bits(crc, poly, [word >> i & 1 for i in range(16)])
        reflected = 0
        for i in range(32):
            reflected |= (crc >> i & 1) << (31 - i)
        sent = reflected ^ 0xFFFFFFFF
        for half in (0, 1):
            got = self.send(c, u, 0, tag=3, crc=isa.TXC_CRC | (isa.TXC_CRCHALF if half else 0))
            self.heard(c, u, got, sent >> 16 * half & 0xFFFF, "half %d of CRC-32", half)
        self.equal(self.status(c, u, "CRCL"), crc & 0xFFFF, "cluster %d unit %d: CRCL of CRC-32", c, u)
        self.equal(self.status(c, u, "CRCH"), crc >> 16, "cluster %d unit %d: CRCH of CRC-32", c, u)

    def crc15(self, c, u, synced):
        """CRC of CAN, high bit first and not inverted."""
        poly, word = 0x8B320000, 0xB27D
        self.unit(c, u, "CTRL", 0)
        self.seed_crc(c, u, poly, 0)
        self.unit(c, u, "CTRL", synced | isa.CTRL_MSB)
        self.heard(c, u, self.send(c, u, word, tag=1), word, "word under CRC-15")
        crc = crc_bits(0, poly, [word >> 15 - i & 1 for i in range(16)])
        self.heard(c, u, self.send(c, u, 0, tag=3, crc=isa.TXC_CRC), crc >> 16, "CRC-15")

    # -- 11: eFPGA ------------------------------------------------------------------
    def efpga(self):
        for c in range(self.n):
            for u in range(isa.N_LU):
                self.fabric(c, u)

    def configure(self, c, u, words):
        """The eFPGA off, which clears its flip-flops and counter, and the configuration words from 0 in one burst."""
        self.unit(c, u, "CTRL", 0)
        self.write(c, isa.ADDR_LU[u] + isa.LU_CFG, list(words))

    def fabric(self, c, u):
        self.clean()
        for line in range(4):               # line 0 to 3 on uio0 to uio3
            self.pin_word(line, 1 << isa.PIN_SOURCE_SHIFT | line << isa.PIN_LINE_SHIFT |
                          u << isa.PIN_UNIT_SHIFT | 1 << isa.PIN_ENABLE_SHIFT | c << isa.PIN_CLUSTER_SHIFT)
        self.unit(c, u, "PSEL", 0xBA98)     # eFPGA pins 0 to 3 from ui3 to ui6
        self.outputs(c, u)
        self.truth_tables(c, u)
        self.selectors(c, u)
        self.element_muxes(c, u)
        self.control_muxes(c, u)
        self.counter(c, u)
        self.unit(c, u, "CTRL", 0)
        self.status(c, u, "RXD")            # or the next word of the unit would be an overrun
        self.put(c, "ERR2", 0xFF)

    def drive_efpga(self, pins):
        """ui3 to ui6, the pins 0 to 3 of the eFPGA: only those that change."""
        for k in range(4):
            if self.driven is None or (self.driven ^ pins) >> k & 1:
                self.pins.drive("ui%d" % (3 + k), pins >> k & 1)
        self.driven = pins

    def read_lines(self):
        got = 0
        for line in range(4):
            got |= self.pins.read(UIO[line]) << line
        return got

    def outputs(self, c, u):
        """What the events and the receiver do besides following a selector. In each configuration the outputs are
        pins: ui3 is eFPGA pin 0."""
        text = "cluster %d unit %d: " % (c, u)
        flags = isa.FLAGS_LU_SHIFT + 4 * u
        configs = self.images["outputs"]

        def drive(value):
            for k in range(3):
                self.pins.drive("ui%d" % (3 + k), value >> k & 1)

        self.configure(c, u, configs["events"])
        self.unit(c, u, "CTRL", isa.CTRL_FABEN)
        for value in (0, 1, 2, 3, 0):
            drive(value)
            self.equal(self.status(c, u, "STAT") >> isa.STAT_EV_SHIFT & 3, value, text + "ev in STAT")
        # CAP comes round after 65,536 clocks, and any value inside the span looks right: a wrong one passes with the
        # chance span / 65,536. So edges go on until all of them together leave a chance of `sure`; 1 is one edge.
        # A span of a whole turn says nothing. Each edge waits for one read more than the last one: in a steady rhythm a CAP
        # that is stuck, or one edge old, would be right again and again.
        spans, chance, wrong = [], 1, None
        for edge in range(self.edges):
            for _ in range(edge):
                self.get(c, "FLAGS")
            self.pins.drive("ui3", 0)
            self.put(c, "FLAGS", 0xF << flags)
            before, after = self.timed_drive("ui3", 1)
            span = (after - before) & 0xFFFFFFFF
            stamp = self.status(c, u, "CAP")
            spans.append(span)
            if span < 0x10000:
                chance = chance * span / 65536
                if (stamp - before) & 0xFFFF > span:
                    wrong = stamp, span, before & 0xFFFF
                if wrong or chance <= self.sure:
                    break
        self.equal(self.get(c, "FLAGS") >> flags & 0xC, 0x4, text + "flags EV0 and EV1")
        self.spans += spans
        self.chance = max(self.chance, chance)
        if wrong:
            self.expect(False, "%sCAP is %d, not in the %d clocks after %d", text, *wrong)
        elif min(spans) >= 0x10000 or chance > self.sure:
            self.late += 1
            self.expect(False, "%sCAP not measured: the link took %d clocks or more around each of %d edges, and CAP "
                        "comes round after 65536", text, min(spans), len(spans))
        else:
            self.expect(True, "")
        self.unit(c, u, "CTRL", 0)

        receive = isa.CTRL_RXEN | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
        self.configure(c, u, configs["receive"])        # rx_bit = ui3, rx_valid = ui4, rx_cut = ui5
        drive(3)
        self.unit(c, u, "CTRL", receive)
        self.equal(self.status(c, u, "RXS"), 0xFFFF, text + "RXS of ones")
        self.equal(self.status(c, u, "STAT") >> 12, 15, text + "bits of a word, not cut")
        drive(2)
        self.equal(self.status(c, u, "RXS"), 0, text + "RXS of zeros")
        drive(0)
        self.put(c, "FLAGS", 0xF << flags)
        drive(1)
        self.equal(self.status(c, u, "RXS"), 0, text + "RXS without rx_valid")
        self.equal(self.get(c, "FLAGS") >> flags & 2, 0, text + "RXF without rx_valid")
        drive(7)
        self.equal(self.status(c, u, "STAT") >> 12, 0, text + "bits of a word cut at every bit")
        self.equal(self.status(c, u, "RXD"), 1, text + "word of one bit")
        self.unit(c, u, "CTRL", 0)

    def cfg_word(self, c, u, word, value):
        self.write(c, isa.ADDR_LU[u] + isa.LU_CFG + word, value)

    def set_tables(self, c, u, tables):
        for e, table in enumerate(tables):
            self.cfg_word(c, u, 2 * e, table)

    def apply(self, c, u, number, pin0=0):
        """What the decoders read: bits 1 to 3 of number on the eFPGA pins 1 to 3, bit 0 as tag[0]. A word sent
        after this has 16 bits."""
        self.drive_efpga(number & 0xE | pin0)
        self.unit(c, u, "TXC", (number & 1) << 4 | 15)

    def truth_tables(self, c, u):
        """Every bit of every truth table, at 0 and at 1: all tables compute the parity of their four inputs, then its
        opposite. Then the flip-flop in the place of the LUT, and with its clock enable."""
        data = self.images["decoders"]
        self.configure(c, u, data["cfg"])
        self.unit(c, u, "CTRL", isa.CTRL_FABEN)
        self.driven = None
        for table, comb, ce, numbers in ((PARITY, 0xFFFF, 0, range(16)), (PARITY ^ 0xFFFF, 0xFFFF, 0, range(16)),
                                         (PARITY ^ 0xFFFF, 0, 0, (0,)), (0xFFFF, 0xFFFF, 0xFFFF, (15,)),
                                         (0xFFFF, 0, 0xFFFF, (15,))):
            self.set_tables(c, u, [table] * 16)
            self.cfg_word(c, u, 32, comb)
            self.cfg_word(c, u, 33, ce)
            self.unit(c, u, "CTRL", 0)                          # the flip-flops start at 0
            self.unit(c, u, "CTRL", isa.CTRL_FABEN)
            for number in numbers:
                self.apply(c, u, number)
                want = 0 if ce and not comb else 0xF * (table >> number & 1)
                for word in data["lines"]:
                    self.cfg_word(c, u, 34, word)
                    self.equal(self.read_lines(), want, "cluster %d unit %d: lines of tables 0x%04X, COMB 0x%04X, "
                               "CE 0x%04X, selectors 0x%04X, input %d", c, u, table, comb, ce, word, number)

    def selectors(self, c, u):
        """Every selector of every output at every value, so that another input in its place shows. The decoders
        make value v take an element that is 1 for one number only; for v = 0 all elements are 1, and the output
        has to stay 0."""
        data = self.images["decoders"]
        flags = isa.FLAGS_LU_SHIFT + 4 * u
        send = isa.CTRL_TXEN | isa.CTRL_FABEN
        receive = isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
        ones, decoding = [0xFFFF] * 16, data["cfg"][0:32:2]
        self.configure(c, u, data["cfg"])
        self.driven = None
        for address, value in (("DIV", 4), ("POLYL", 0), ("POLYH", 0), ("SEEDL", 0xFFFF), ("SEEDH", 0xFFFF)):
            self.unit(c, u, address, value)
        self.unit(c, u, "CTRL", isa.CTRL_FABEN)

        def taken(j, v):
            """The element that value v of the selector of output j takes, -1 for the constant 0."""
            return sorted((j + a) % 16 for a in OFFSETS)[v - 1] if v else -1

        def numbers(v, *outputs):
            """What to apply: for each output the number of its element and one that is not."""
            if not v:
                return (15,)
            found = []
            for j in outputs:
                for number in (taken(j, v), taken(j, v) ^ 12):
                    if number not in found:
                        found.append(number)
            return found

        def check(got, want, name, v, number):
            self.equal(got, want, "cluster %d unit %d: %s with selector %d, input %d", c, u, name, v, number)

        # Lines, events, rx_valid, crc_valid, tx_stall and restart, each with the same value.
        for v in range(8):
            if v < 2:
                self.set_tables(c, u, decoding if v else ones)
            for word in (34, 35, 36):
                self.cfg_word(c, u, word, v * 0x1111)
            self.cfg_word(c, u, 37, v)
            for number in numbers(v, 0, 1, 2, 3):                                   # lines
                self.apply(c, u, number, not v)
                check(self.read_lines(), sum((taken(j, v) == number) << j for j in range(4)), "lines", v, number)
            for number in numbers(v, 8, 9):                                         # ev0 ev1
                self.apply(c, u, number, not v)
                check(self.status(c, u, "STAT") >> isa.STAT_EV_SHIFT & 3,
                      (taken(8, v) == number) | (taken(9, v) == number) << 1, "ev", v, number)
            for number in numbers(v, 11):                                           # crc_valid
                self.apply(c, u, number, not v)
                self.unit(c, u, "CRCL", 0)          # the seed, which 32 bits of a polynomial of 0 shift out
                check(self.status(c, u, "CRCL"), 0 if number == taken(11, v) else 0xFFFF, "crc_valid", v, number)
            self.unit(c, u, "CTRL", receive)
            for number in numbers(v, 5):                                            # rx_valid
                self.apply(c, u, number, not v)
                self.put(c, "FLAGS", 0xF << flags)
                check(self.get(c, "FLAGS") >> flags & 2, 2 * (number == taken(5, v)), "rx_valid", v, number)
            self.unit(c, u, "CTRL", isa.CTRL_FABEN)
            # tx_stall holds the first bit of a word; restart with ALIGN ends a transfer.
            for j, name, ctrl, div, sending in ((6, "tx_stall", 0, 4, 1), (7, "restart", isa.CTRL_ALIGN, 4095, 0)):
                self.unit(c, u, "DIV", div)
                for number in numbers(v, j):
                    self.apply(c, u, number, not v)
                    self.unit(c, u, "CTRL", send | ctrl)
                    self.unit(c, u, "TXD", 0)
                    want = sending if number == taken(j, v) else 1 - sending
                    check(self.status(c, u, "STAT") & 1, want, name, v, number)
                    self.unit(c, u, "CTRL", isa.CTRL_FABEN)

        # rx_bit, whose values 8 and 9 are the pins 0 and 1 one clock later. rx_valid takes element 1, always 1.
        self.unit(c, u, "CTRL", receive)
        for v in range(10):
            if v < 2:
                self.set_tables(c, u, ones if not v else decoding[:1] + [0xFFFF] + decoding[2:])
            self.cfg_word(c, u, 35, v | 1 << 4)
            if v >= 8:                          # (number, pin 0, expected): the pin itself and the other one
                tries = ((1, 1, 1), (3, 0, 0)) if v == 8 else ((3, 0, 1), (1, 1, 0))
            else:
                tries = [(n, not v, int(n == taken(4, v))) for n in numbers(v, 4)]
            for number, pin0, want in tries:
                self.apply(c, u, number, pin0)
                check(self.status(c, u, "RXS"), 0xFFFF * want, "rx_bit", v, number)

        # rx_cut: words of one bit where it is 1, of 16 where it is not. rx_valid takes element 10, always 1.
        self.cfg_word(c, u, 35, 5 << 4)
        for v in range(8):
            if v < 2:
                self.set_tables(c, u, ones if not v else decoding[:10] + [0xFFFF] + decoding[11:])
            self.cfg_word(c, u, 37, v)
            for number in numbers(v, 12):
                self.apply(c, u, number, not v)
                check(self.status(c, u, "STAT") >> 12, 0 if number == taken(12, v) else 15, "rx_cut", v, number)

        # crc_bit: 16 steps of the CRC, one at each tx_end of a word. Element 0 is tx_end and drives crc_valid.
        self.unit(c, u, "CTRL", isa.CTRL_FABEN)
        poly = 0x04C11DB7
        for address, value in (("DIV", 4), ("POLYL", poly & 0xFFFF), ("POLYH", poly >> 16), ("SEEDL", 0),
                               ("SEEDH", 0)):
            self.unit(c, u, address, value)
        of_ones = crc_bits(0, poly, [1] * 16) & 0xFFFF
        self.cfg_word(c, u, 35, 0)                        # no tx_stall, no restart
        self.cfg_word(c, u, 37, 0)
        for v in range(8):
            if v < 2:
                self.set_tables(c, u, decoding if v else ones)
                self.cfg_word(c, u, 0, data["tx_end"][0])
                self.cfg_word(c, u, 1, data["tx_end"][1])
            self.cfg_word(c, u, 36, v << 8 | 1 << 12)
            for number in numbers(v, 10):
                self.apply(c, u, number, not v)
                self.unit(c, u, "CRCL", 0)
                self.unit(c, u, "CTRL", send)
                self.unit(c, u, "TXD", 0)
                check(self.status(c, u, "CRCL"), of_ones if number == taken(10, v) else 0, "crc_bit", v, number)
                self.unit(c, u, "CTRL", isa.CTRL_FABEN)

    def line_state(self, c, u, state, cfg):
        """The eFPGA off, cfg into it, the line unit into this state, and the eFPGA on. In a state the signals that the
        line unit gives the eFPGA do not move: the transmitter idle, stalled by an element that is 1, or waiting for a
        receive timer that an element holds at 0."""
        self.drive_efpga(0)
        self.configure(c, u, cfg)
        self.unit(c, u, "DIV", 1)
        self.unit(c, u, "MID", state["mid"])
        self.seed_crc(c, u, 0, state.get("crc", 0) << 31)
        on = isa.CTRL_FABEN | state["ctrl"]
        if state["send"]:
            self.unit(c, u, "CTRL", on | isa.CTRL_TXEN)
            self.unit(c, u, "TXC", state["tag"] << 4 | 15)
            self.unit(c, u, "TXD", 0xFFFF * state["txbit"])
            if state["sync"]:
                self.unit(c, u, "CTRL", on | isa.CTRL_TXEN | isa.CTRL_TXSYNC)
        else:
            self.unit(c, u, "CTRL", isa.CTRL_TXEN)          # a word of one bit leaves tx_bit
            self.unit(c, u, "TXC", 0)
            self.unit(c, u, "TXD", state["txbit"])
            self.unit(c, u, "CTRL", on)
        if state["restart"]:
            self.unit(c, u, "DIV", 2)                       # with the timer at 0, rx_end is 0

    def element_muxes(self, c, u):
        """Every selector of every input of every element at every value, so that another source in its place or a
        stuck input shows (muxes.py). All selectors take the same value, and each element computes the parity of its
        inputs. The flip-flops hold the word that the state loaded."""
        lines = self.images["decoders"]["lines"]
        for state in self.images["muxes"]["elements"]:
            cfg = []
            for e in range(16):
                cfg += [0xFFFF * (state["ff"] >> e & 1), 0]
            # COMB, CE, lines, tx_stall and restart, the other outputs, LIMIT and SAT, count = 1
            cfg += [0xFFFF, 0, 0, state["w35"], 0, 0x100 | state["count"] << 4, 16]
            self.line_state(c, u, state, cfg)
            self.cfg_word(c, u, 33, 0xFFFF)                 # ce is 0: the flip-flops hold what they have
            self.cfg_word(c, u, 38, 0)                      # the counter stays at its limit
            self.cfg_word(c, u, 37, state["w37"])           # which is LIMIT or not: tc
            tables = [0xFFFF if state["one"] >> e & 1 else PARITY ^ 0xFFFF * (INVERTED >> e & 1) for e in range(16)]
            tag = state["tag"] if state["send"] else 0
            for v, steps in state["tests"]:
                words = []
                for table in tables:
                    words += [table, v * 0x1111]
                self.write(c, isa.ADDR_LU[u] + isa.LU_CFG, words)
                for step in steps:
                    self.drive_efpga(step & 0xF)
                    if step >> 4 & 0xF != tag:
                        tag = step >> 4 & 0xF
                        self.unit(c, u, "TXC", tag << 4)
                    expected = step >> 12
                    for group in range(4):
                        if step >> 8 + group & 1:
                            self.cfg_word(c, u, 34, lines[group])
                            self.equal(self.read_lines(), expected & 0xF, "cluster %d unit %d: lines of elements with "
                                       "inputs at %d, selectors 0x%04X, pins %d, tag %d", c, u, v, lines[group],
                                       step & 0xF, tag)
                            expected >>= 4

    def control_muxes(self, c, u):
        """The same for count, clear and ce (muxes.py). The elements that they can take are 1 for one number each.
        Element 11 shows q[0], element 12 is a flip-flop that follows pin 0 while ce is 1, and pin 0 clears."""
        data = self.images["muxes"]["controls"]
        for state in data["states"]:
            cfg = list(data["cfg"])
            for e in range(16):
                if state["one"] >> e & 1:
                    cfg[2 * e] = 0xFFFF
            cfg[35] = state["w35"]
            self.line_state(c, u, state, cfg)
            tag = state["tag"] if state["send"] else 0
            for word, line, steps in state["tests"]:
                self.drive_efpga(self.driven & 0xE)
                self.cfg_word(c, u, 33, 0)                  # element 12 takes its LUT, which is pin 0 = 0
                self.cfg_word(c, u, 38, word)
                self.cfg_word(c, u, 33, 1 << 12)
                for step in steps:
                    number = step & 0xF
                    if number & 1 != tag:
                        tag = number & 1
                        self.unit(c, u, "TXC", tag << 4)
                    self.drive_efpga(number & 0xE)
                    self.drive_efpga(number & 0xE | 1)
                    got = self.pins.read(UIO[line])
                    self.drive_efpga(number & 0xE)
                    got |= self.pins.read("uio1") << 1
                    self.equal(got, step >> 4, "cluster %d unit %d: controls, CFG word 38 = 0x%04X, number %d", c, u,
                               word, number)

    def counter(self, c, u):
        """CLRCNT, SAT and the inversions of the controls and the lines, with element 0 as a pulse of one clock at each
        change of pin 0."""
        data = self.images["muxes"]["counter"]
        for number, (lines, limit, controls, values, expected) in enumerate(data["runs"]):
            cfg = list(data["cfg"])
            cfg[34], cfg[37], cfg[38] = lines, limit, controls
            self.drive_efpga(0)
            self.configure(c, u, cfg)
            self.unit(c, u, "CTRL", isa.CTRL_FABEN)
            for value in values:
                self.drive_efpga(value)
            self.equal(self.read_lines(), expected, "cluster %d unit %d: counter, run %d", c, u, number)


    # -- 12: groups ------------------------------------------------------------------
    def groups(self):
        for c in range(self.n):
            self.fences(c)

    def fences(self, c):
        """Thread 1 is of group 1 and tries what belongs to group 0: nothing happens and ERR says deny."""
        self.clean()
        deny, illegal = 0x4 << 4, 0x8 << 4
        where = c << isa.PIN_CLUSTER_SHIFT
        self.put(c, "GROUP", 1 << (isa.GROUP_THREAD_SHIFT + 2) | 1 << (isa.GROUP_LU_SHIFT + 2))
        self.put(c, "MEMGRP", 0x50)             # blocks 2 and 3, the page of thread 1
        self.pin_word(2, where | isa.PIN_ENABLE)
        self.pin_word(3, where | isa.PIN_ENABLE | 1)
        self.write(c, 0x20, 0x1111)
        self.write(c, 0x130, 0x2222)
        self.write(c, 5, 0x3333)
        for u in range(isa.N_LU):
            self.seed_crc(c, u, 0, 0xAAAA5555)
        self.unit(c, 0, "SEEDL", 0x1234)        # loaded only if a thread writes CRCL
        names = ("", "a write to memory", "a pin", "a line unit", "a mailbox", "a system register", "PORT",
                 "a flag of a line unit", "its own group", "a word that is no instruction", "signalx",
                 "PAIR")
        self.load(c, 1, "groups")
        for attempt in range(1, len(names)):
            self.put(c, "RUN", 0)
            self.put(c, "ERR", 0xFFFF)
            self.write(c, isa.data_address(1, 16), attempt)
            self.start(c, 0x2)
            if not self.finish(c, (1,), names[attempt]):
                continue
            want = 0 if attempt == 8 else illegal if attempt == 9 else deny
            self.equal(self.get(c, "ERR"), want, "cluster %d: ERR after %s", c, names[attempt])
            if attempt == 1:
                self.equal(self.word(c, 0x20), 0x1111, "cluster %d: the word of group 0", c)
            elif attempt == 2:
                self.equal(self.pins.read("uio2", "up"), 0, "cluster %d: the pin of group 0", c)
            elif attempt == 3:
                self.equal(self.status(c, 0, "CRCL"), 0x5555, "cluster %d: CRC of the unit of group 0", c)
            elif attempt == 4:
                self.equal(self.get(c, "FLAGS") & 0xFF, 0, "cluster %d: the mailbox of group 0", c)
            elif attempt == 5:
                self.equal(self.get(c, "RUN"), 0x2, "cluster %d: RUN after a thread wrote it", c)
            elif attempt == 6:
                self.equal(self.pins.read("uio2", "up"), 0, "cluster %d: the pin of group 0 and PORT", c)
                self.equal(self.pins.read("uio3", "up"), 1, "cluster %d: its own pin and PORT", c)
                self.pin_word(3, where | isa.PIN_ENABLE | 1)
            elif attempt == 8:
                self.equal(self.word(c, 0x130), 0x5A, "cluster %d: its own word", c)
                self.equal(self.pins.read("uio3", "up"), 1, "cluster %d: its own pin", c)
                self.equal(self.status(c, 1, "CRCL"), 0x5A, "cluster %d: CRC of its own unit", c)
            elif attempt == 11:
                self.equal(self.word(c, 5), 0x3333, "cluster %d: the page of the partner", c)
        self.put(c, "RUN", 0)
        self.put(c, "ERR", 0xFFFF)


def crc_bits(crc, poly, bits):
    for bit in bits:
        feedback = crc >> 31 ^ bit
        crc = crc << 1 & 0xFFFFFFFF
        if feedback:
            crc ^= poly
    return crc


def run(link, pins, quick=False, stages=STAGES, chip_hz=60000000, log=print, sure=1, edges=EDGES):
    """Runs the stages in order. quick: a few addresses of each memory and a faster wave, for a simulation.
    sure, edges: how small the chance has to be that a wrong CAP passes, and how many edges may be made for it.

    A chip that does not answer at the host port skips the rest; any other failure lets the next stage run."""
    test = Test(link, pins, quick, chip_hz)
    test.sure, test.edges = sure, edges
    results, alive = {}, True
    if "host" not in stages:
        test.n = link.read_word(isa.CHIP, isa.CHIP_SIZE) & 0xF
    for name in STAGES:
        if name not in stages:
            continue
        test.errors, test.checks, test.spans, test.late, test.chance = [], 0, [], 0, 0
        entry = {"ok": False, "skipped": not alive, "checks": 0, "errors": test.errors}
        results[name] = entry
        if not alive:
            log("SKIP %-9s the host port does not work" % name)
            continue
        try:
            answered = getattr(test, "pins_stage" if name == "pins" else name)()
            if name == "host" and answered is False:
                alive = False
        except Exception as error:          # a bug or a link that fails: say it and go on
            test.errors.append("%s: %s" % (type(error).__name__, error))
        entry["checks"] = test.checks
        entry["ok"] = not test.errors
        if test.spans:
            entry["spans"], entry["late"], entry["chance"] = test.spans, test.late, test.chance
            log("     %-9s %d edges for CAP: the link took %d to %d clocks around one, %d to %d %% of a turn of CAP; a wrong "
                "CAP would pass with a chance of %.3f" % (name, len(test.spans), min(test.spans), max(test.spans),
                min(test.spans) * 100 // 65536, max(test.spans) * 100 // 65536, test.chance))
        if entry["ok"]:
            note = " (%d cluster%s)" % (test.n, "" if test.n == 1 else "s") if name == "host" else ""
            log("PASS %-9s %d checks%s" % (name, test.checks, note))
        else:
            more = " (and %d more)" % (len(test.errors) - 1) if len(test.errors) > 1 else ""
            log("FAIL %-9s %s%s" % (name, test.errors[0], more))
    if alive:
        try:
            test.clean()                    # leave the chip quiet and every pin released
        except Exception as error:
            log("the chip could not be left quiet: %s" % error)
    log("%d of %d stages passed" % (sum(r["ok"] for r in results.values()), len(results)))
    return results
