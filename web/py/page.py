# SPDX-License-Identifier: Apache-2.0
"""What the page does with the chip: power it up, load it, replace one protocol, and let the time go on.

The link, the board and the assembler are those of sw/quartet. Only the transport is here: the SPI port of the host is a
function of chip.cpp, with the times of the real one at 8 MHz."""
import hashlib
import json
import time
from pathlib import Path

from cocotb.kernel import WIRES, kernel
from quartet import fabric, isa, link
from quartet.asm import AsmError, assemble_file
from quartet.board import BoardError

import ends
import parts

HOST_HZ = 8_000_000
HALF = 10**12 // HOST_HZ // 2           # ps
US, MS = 10**6, 10**9                   # ps
SLICE, POLL = 50 * US, MS
BEFORE = 200 * US                           # how long a text is on its way when a load starts
AFTER = 2 * MS                              # how long the new protocol works before the others are compared
RECORD_CLOCKS = 60_000_000              # at most one second of the chip
LOW = ("ui5", "ui6", "ui7")                 # wires that are low when nobody drives them
AREAS = ((0x400, "data"), (0x440, "line unit"), (0x500, "eFPGA"), (0x540, "line unit"), (0x600, "eFPGA"),
         (0x800, "registers"), (0xC00, "program"))


def area(command):
    """What a command of the host is about, for the page."""
    if command >> 12 & 7 == isa.CHIP:
        return "pins" if command & 0xFFF >= isa.CHIP_PIN0 else "chip"
    return next(name for end, name in AREAS if command & 0xFFF < end)


class Unknown(Exception):
    """This Verilog has no words yet: the other worker has to compile it."""


class Page:
    def __init__(self, chip, words):
        self.chip, self.words = chip, json.loads(words)
        fabric.cached_words = self._words
        self.original = {path: path.read_text() for part in parts.PARTS.values()
                         for path in (part.program, part.verilog) if path}

    # -- the words of the eFPGA --------------------------------------------
    @staticmethod
    def key(text):
        return hashlib.sha256(text.encode()).hexdigest()

    def _words(self, path):
        """In the place of the cache of the compiler."""
        text = Path(path).read_text()
        if self.key(text) not in self.words:
            raise Unknown(path)
        return tuple(self.words[self.key(text)]["words"])

    def add_words(self, text, image):
        self.words[self.key(text)] = json.loads(image)

    # -- the host port -------------------------------------------------------
    def transfer(self, frame):
        words = link.to_words(frame)
        start = kernel.now + HALF
        self.chip.host(words, start, HALF, self.loading)
        kernel.run(start + 32 * HALF * len(words) + 2 * HALF)
        ends.note("host", 0, start / 1000, kernel.now / 1000, ("write " if words[0] & 0x8000 else "read ") + area(words[0]),
                  "load" if self.loading else "")
        if words[0] & 0x8000:
            return bytes(len(frame))
        return bytes(4) + link.to_bytes(self.chip.answers().to_py()[:len(words) - 2])

    # -- power-up and loads --------------------------------------------------
    def boot(self):
        """A chip that has just got its power, and the first load."""
        for path, text in self.original.items():
            path.write_text(text)
        kernel.connect(self.chip)
        self.chip.pulls(sum(1 << n for n, name in enumerate(WIRES) if name not in LOW))
        ends.notes.clear()
        self.loading, self.checking, self.wrong_bits = False, None, 0
        self.link = link.Link(self.transfer)
        self.names = ["terminal", "strip", "can", "i2c"]
        self.board, ports = parts.build(self.names)
        plan = self.board.plan()
        self.loading = True
        start = kernel.now
        plan.apply(self.link)
        self.loading = False
        self.first_load = {"words": sum(len(w.words) for w in plan.writes()), "ms": (kernel.now - start) / MS}
        self.ends = {}
        for name in self.names:
            self._connect(name, ports)
        self.polled = kernel.now

    def _connect(self, name, ports):
        if name == "strip":
            self._edges()                       # those of the protocol before it
        end = self.ends[name] = ends.ENDS[name](name)
        end.host(self.link, ports[name])

    def source(self, name):
        part = parts.PARTS[name]
        result = {"program": part.program.read_text(), "programName": self._name(part.program),
                  "edited": any(path.read_text() != self.original[path] for path in (part.program, part.verilog) if path)}
        if part.verilog:
            result.update(verilog=part.verilog.read_text(), verilogName=self._name(part.verilog))
        return json.dumps(result)

    @staticmethod
    def _name(path):
        return str(path.relative_to(parts.ROOT))

    def restore_source(self, name):
        for path in (parts.PARTS[name].program, parts.PARTS[name].verilog):
            if path:
                path.write_text(self.original[path])

    def load(self, name, program=None, verilog=None, text=None):
        """Loads one protocol, new or changed, while the others run. Returns a JSON text:

        {"compile": Verilog}   its words are missing, call again when add_words has them
        {"errors": [...]}      nothing was loaded
        {"words", "ms"}        loaded. The comparison with the others comes later, in `pump`

        text: typed on the terminal a moment before, so it crosses the chip during the load.
        """
        part = parts.PARTS[name]
        texts = {part.program: program, part.verilog: verilog}
        before = {path: path.read_text() for path, text in texts.items() if path and text is not None}
        for path in before:
            path.write_text(texts[path])
        names = [name if name in parts.SLOT and old in parts.SLOT else old for old in self.names]
        try:
            board, ports = parts.build(names)
            plan = board.plan(previous=self.board, restart=[(part.cluster, part.thread)])
        except (Unknown, AsmError, BoardError) as error:
            for path, text in before.items():
                path.write_text(text)
            if isinstance(error, Unknown):
                return json.dumps({"compile": verilog})
            return json.dumps({"errors": self._errors(error)})
        replaced = [old for old in self.names if old not in names] + [name]
        # The pins of the other protocols. A free pin is nobody's, and a program of its group may move it.
        pins = {pin for other in names if other != name for pin in parts.PARTS[other].pins}
        stay = sum(1 << n for n, pin in enumerate(isa.DRIVE_PINS) if pin in pins)
        if text:
            self.type_text(text)
            kernel.run(kernel.now + BEFORE)
        if "strip" in self.ends:
            self.ends["strip"].feed(self._edges(), kernel.clock)
        self.chip.mark(RECORD_CLOCKS)
        start, self.loading = kernel.now, True
        if replaced[0] != name:
            self.ends.pop(replaced[0]).leave()
        try:
            plan.apply(self.link)
        finally:
            self.loading = False
        end, self.board, self.names = kernel.now, board, names
        if name == "strip" and name in self.ends:
            self._edges()
            self.ends[name].cut(kernel.clock)
        if name in self.ends:
            self.ends[name].host(self.link, ports[name])
        else:
            self._connect(name, ports)
        self.checking = end + AFTER, stay, name
        return json.dumps({"words": sum(len(w.words) for w in plan.writes()), "ms": (end - start) / MS, "name": name,
                           "start": start * 3 // 50000, "end": end * 3 // 50000, "warnings": plan.warnings,
                           "stay": [parts.PARTS[other].title for other in names if other != name]})

    @staticmethod
    def _errors(error):
        if isinstance(error, AsmError):
            return [{"line": one.line, "text": one.message} for one in error.errors]
        return [{"line": None, "text": text} for text in error.errors]

    # -- time -----------------------------------------------------------------
    def pump(self, budget_ms, most_us):
        """Lets the time go on for so much time of this computer, or so much time of the chip. Returns what is new."""
        end, until = time.perf_counter() + budget_ms / 1000, kernel.now + round(most_us * US)
        while kernel.now < until and time.perf_counter() < end:
            kernel.run(min(kernel.now + SLICE, until))
            if kernel.now - self.polled >= POLL:
                self.polled = kernel.now
                for part in list(self.ends.values()):
                    part.poll()
        if "strip" in self.ends:
            self.ends["strip"].feed(self._edges(), kernel.clock)
        result = {"clock": kernel.clock, "notes": ends.notes[:], "state": {name: end.state() for name, end in self.ends.items()}}
        ends.notes.clear()
        if self.checking and kernel.now >= self.checking[0]:
            result["check"] = self.check()
            self.checking = None
            self.chip.mark(0)
        if kernel.failures:
            result["failures"] = [f"{type(e).__name__}: {e}" for e in kernel.failures]
            kernel.failures.clear()
        return json.dumps(result)

    def _edges(self):
        """Moves of the wire of the strip since the last call."""
        flat = iter(self.chip.edges("uo0").to_py())
        return zip(flat, flat)

    def spoil(self, bits):
        """For the test: the next comparison gets these wrong input bits, and has to notice."""
        self.wrong_bits = bits

    def steal(self):
        """For the test: gives the clock wire of the I2C sensor to the group of the terminal, as a wrong board would. Then a
        program of the terminal can disturb the sensor, which the chip does not allow otherwise."""
        number = isa.DRIVE_PINS.index("uio3")
        word = self.board._image().matrix[number] & ~(3 << isa.PIN_GROUP_SHIFT | 1 << isa.PIN_CLUSTER_SHIFT)
        self.link.write(isa.CHIP, isa.CHIP_PIN0 + number, [word | isa.PIN_LEVEL])

    def check(self):
        (_, stay, name), spoil, self.wrong_bits = self.checking, self.wrong_bits, 0
        clocks, edges, different, first = self.chip.compare(stay, spoil)
        return {"name": name, "clocks": clocks, "edges": edges, "different": different, "first": first}

    # -- the devices ------------------------------------------------------------
    def type_text(self, text):
        self.ends["terminal"].type(text.encode("latin-1", "replace"))

    def temperature(self, degrees):
        self.ends["i2c"].set(degrees)

    def layout(self):
        """What the page draws of the chip: who has what."""
        chosen = []
        for name in self.names:
            part = parts.PARTS[name]
            entry = {"name": name, "title": part.title, "what": part.what, "cluster": part.cluster, "thread": part.thread,
                     "unit": part.unit, "group": part.group, "pins": part.pins,
                     "program": len(self.board._threads[part.cluster, part.thread]["words"])}
            if part.verilog:
                entry["luts"] = self.words[self.key(part.verilog.read_text())]["luts"]
            chosen.append(entry)
        return json.dumps(chosen)

    def lines(self, name):
        """The line of the source of each instruction, to show where the thread is."""
        return json.dumps(list(assemble_file(parts.PARTS[name].program).lines))
