"""Do the drivers write only what the notes of examples.txt say? (see README.md)

    python -B verif/timing/ranges.py [--seed 1] [--runs 40] [names]

It builds every driver with its extreme and with random settings, lets its class give orders to a chip that is only a memory, and
looks at the words that are there when a thread starts or gets an order. Then it plants wrong notes: each one has to be found."""
import argparse
import importlib
import random
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXAMPLES = ROOT / "examples"
sys.path[:0] = [str(HERE), str(ROOT / "sw")]

import examples                                 # noqa: E402
from quartet import asm, isa, link, timing      # noqa: E402
from quartet.board import Board, BoardError     # noqa: E402

HZ, LOWEST_HZ = 60_000_000, 1_000_000
programs = {}


def assemble(source, filename="<source>", defines=None, pins=None, real=asm.assemble):
    """The drivers assemble the same texts hundreds of times."""
    key = source, str(defines), str(pins)
    if key not in programs:
        programs[key] = real(source, filename, defines, pins)
    return programs[key]


asm.assemble = assemble                         # before a driver is imported


def driver(path):
    folder, _, name = path.rpartition("/")
    sys.path.insert(0, str(EXAMPLES / folder))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


class Chip(link.Link):
    """The data memory of a chip. An order, or the start, calls `look`. done: {thread: words of its page that count orders}."""

    def __init__(self, look, done=None, answers=None):
        super().__init__(None)
        self.words, self.look, self.done, self.clock = defaultdict(int), look, done or {}, 0
        self.answers = answers or {}

    def load(self, board):
        for (_, thread), entry in board._threads.items():
            for index, word in entry["data"]:
                self.words[isa.data_address(thread, index)] = word
        for (_, address), region in board._regions.items():
            self.words.update(enumerate(region["words"], address))
        self.look(self.words)

    def write(self, cluster, address, words):
        words = [words] if isinstance(words, int) else list(words)
        link.to_bytes(words)                            # the same error as on a real link
        if address == isa.sys_address("MAIL"):
            self.look(self.words)
            for thread, done in self.done.items():
                if words[0] >> 2 * thread & 1:
                    self.words[isa.data_address(thread, done)] += 1
        for i, word in enumerate(words):
            self.words[address + i] = word

    def read(self, cluster, address, count=1):
        self.clock += 1
        if address == isa.sys_address("TIMEH"):
            return [self.clock >> 6 & 0xFFFF] * count
        return [self.answers.get(address + i, self.words[address + i]) for i in range(count)]


# ---------------------------------------------------------------------------
# The drivers. Each function yields (what, {file: thread}, build) and build(look) does everything. A build may refuse its
# settings with an error of the driver, if `what` ends with "?".
# ---------------------------------------------------------------------------
def between(rng, low, high):
    """An extreme, or any number, and small ones as often as large ones."""
    return rng.choice((low, high, rng.uniform(low, high), low * (high / low) ** rng.random()))


def clock(rng, first):
    """A clock of the chip that somebody may use: 60 MHz at first, and then any, from 1 MHz."""
    return HZ if first else round(between(rng, LOWEST_HZ, HZ))


def at(what, hz):
    """A driver may refuse another clock, but not its normal one."""
    return what.rstrip("?") + (" at %.2f MHz?" % (hz / 1e6) if hz != HZ or what.endswith("?") else "")


def simple(add, done=None, use=None, **settings):
    def build(look):
        board = Board(2)
        port = add(board, **settings)
        chip = Chip(look, done)
        chip.load(board)
        if use:
            use(chip, port)
        look(chip.words)
        return board
    return build


def can(rng, first):
    module = driver("can/can")
    hz = clock(rng, first)
    for bit in (60, 2849, rng.randint(60, 2849)):
        yield at("a bit of %d clocks" % bit, hz), {"can/can.s": 0}, simple(module.add, rate=hz / bit, hz=hz)
    rate = between(rng, 1_000, 2_000_000)
    yield at("rate %.0f?" % rate, hz), {"can/can.s": 0}, simple(module.add, rate=rate, hz=hz)


def i2c(rng, first):
    module = driver("i2c/i2c")
    for speed in (1_875, 100_000, 100_001, 400_000, 400_001, 1_000_000, between(rng, 1_000, 1_000_000)):
        settings = dict(speed=speed, hz=clock(rng, first), ppm=rng.choice((0, 100, 1000)), stretch_us=between(rng, 1, 1e6),
                        free_us=rng.choice((None, between(rng, 0.1, 540))))
        yield "%s?" % settings, {"i2c/controller.s": 0}, simple(module.add, **settings)


def lin(rng, first):
    module = driver("lin/lin")
    hz = clock(rng, first)
    for role in ("commander", "responder"):
        top = hz // module.SHORTEST_BIT[role]
        for baud in (1_000, 20_000, top, int(between(rng, 1_000, max(top, 1_000))), 999, top + 1):
            yield at("%s %d?" % (role, baud), hz), {"lin/%s.s" % role: 0}, simple(module.add, role=role, baud=baud, hz=hz)


def onewire(rng, first):
    hz = clock(rng, first)
    yield at("1-Wire", hz), {"onewire/onewire.s": 0}, simple(driver("onewire/onewire").add, hz=hz)


def linux_board(rng, first):
    hz = clock(rng, first)
    yield at("DS18B20", hz), {"linux_board/ds18b20.s": 0}, simple(driver("linux_board/board").add_ds18b20, hz=hz, temp=between(rng, 1, 125),
                                                   conv_us=between(rng, 1, 750_000))


def ps2(rng, first):
    hz = clock(rng, first)
    for role in ("host", "keyboard"):
        yield at("PS/2 " + role, hz), {"ps2/%s.s" % role: 0}, simple(driver("ps2/ps2").add, role=role, hz=hz)


def usb(rng, first):
    for hz in (HZ, 51_000_000, clock(rng, first)):
        yield at("low speed", hz), {"usb/usb.s": 0}, simple(driver("usb/usb").add, hz=hz, self_powered=rng.random() < 0.5,
                                                            interval=rng.randint(10, 255))
    yield "full speed", {"usb_full/answer.s": 2}, simple(driver("usb_full/usb_full").add, self_powered=rng.random() < 0.5)


def spi_tap(rng, first):
    module = driver("spi_tap/spi_tap")
    any_case = rng.randint(40, 32767), rng.randint(12, 32767), rng.randint(0, 7)
    extremes = (40, 12, 0), (32767, 32767, 7), (39, 12, 0), (40, 11, 0), (32768, 12, 0), (40, 32768, 0)
    for delay, width, bit in extremes if first else (any_case,):      # its tables take half a second
        def build(look, delay=delay, width=width, bit=bit):
            board = Board()
            module.add(board)
            chip = Chip(look, answers={isa.sys_address("PINS"): 0xFFFF})
            chip.load(board)
            module.Tap(chip).trigger(0x1234, bit, delay, width)
            look(chip.words)
            return board
        yield "delay %d, width %d, bit %d?" % (delay, width, bit), {"spi_tap/trigger.s": 1}, build


def clocked(rng, first):
    module = driver("clocked_family/clocked_family")

    def use(chip, _):
        card = module.Sle4442Reader(chip)
        card.reset(), card.read(0, 48), card.update(0x40, 1) if hasattr(card, "update") else None
    for hz in (50_000, 916, 845_070, between(rng, 916, 845_000), 915, 845_071, 30_000_000, 100_000_000, 460):
        yield "SLE4442 at %d Hz?" % hz, {"clocked_family/sle_reader.s": 0}, simple(module.Sle4442Reader.add, {0: 5}, use, hz=hz)


PULSE, PULSE_IN = "pulse_family/pulse_out.s", "pulse_family/pulse_in.s"


def sender(hz, add, cls, use, threads=(0,), **settings):
    """One or two threads with pulse_out.s, and what their class does."""
    return ({PULSE: threads}, simple(add, {t: 13 for t in threads}, lambda chip, port: use(cls(chip, port)), hz=hz, **settings))


def pulse(rng, first):
    pf = driver("pulse_family/pulse_family")
    hz = clock(rng, first)
    us = lambda clocks: clocks * 1e6 / hz
    any_bits = lambda most: "".join(rng.choice("01") for _ in range(rng.randint(0, most)))

    def steps(most, low):
        return [(rng.randint(0, 1), us(between(rng, low, rng.choice((200, 5000, 4e6))))) for _ in range(rng.randint(0, most))]
    bits = rng.choice((12, 15, 20))
    yield at("SIRC", hz), *sender(hz, pf.add_sony_remote, pf.SonyRemote, lambda s: s.press(rng.getrandbits(7), 9, 0, bits, rng.randint(0, 9)),
                          mark=rng.randint(0, 1))
    yield at("RC-6", hz), *sender(hz, pf.add_rc6_remote, pf.Rc6Remote, lambda s: (s.press(rng.getrandbits(8), 3, 1), s.press(0x8000, 1, 0, 6)))
    for kind in (pf.WS2812, pf.WS2812B, pf.WS2812B_V5, pf.SK6812):
        yield at("LED", hz), *sender(hz, pf.add_led_strip, pf.LedStrip, lambda s: (s.show([(255, 0, 7, 1)]), s.show([(1, 2, 3, 4)] * 96)), kind=kind)
    yield at("Wiegand", hz), *sender(hz, pf.add_card_reader, pf.CardReader, lambda s: s.present(rng.getrandbits(8), rng.getrandbits(16)), (0, 1))
    for coding, cycles in (("manchester", 64), ("manchester", 16), ("biphase", 32), ("biphase", 16)):
        yield at("EM4100", hz), *sender(hz, pf.add_rfid_tag, pf.RfidTag, lambda s: (s.show(rng.getrandbits(40), rng.randint(0, 12)), s.stop()),
                                coding=coding, cycles=cycles)
    yield at("calipers", hz), *sender(hz, pf.add_caliper, pf.Caliper, lambda s: s.measure(12.34, rng.choice(("mm", "in")), rng.randint(1, 9)), (0, 1))

    def sensor(look):
        board = Board()
        port = pf.add_climate_sensor(board, hz=hz)
        chip = Chip(look, {0: 13})
        chip.load(board)
        pf.ClimateSensor(chip, port).set(55.5, -3.2)
        look(chip.words)
        return board
    yield at("AM2302", hz), {PULSE: (0,), "pulse_family/am230x_wake.s": (1,)}, sensor
    yield at("AM2302, its question", hz), *sender(hz, pf.add_climate_controller, pf.ClimateController, lambda s: s.read())
    yield at("CEC", hz), {"pulse_family/cec_out.s": 0, "pulse_family/cec_in.s": 1}, simple(
        pf.add_cec, {0: 5}, lambda chip, port: pf.Cec(chip, port).send(rng.randint(0, 15), bytes(rng.randint(0, 15)), 2),
        address=rng.randint(0, 14), hz=hz)

    # The tables of anybody: what the driver does not refuse has to be inside the notes.
    for _ in range(6):
        low = rng.choice((8, 16, 24, 72, 184))
        zero, one = ([(1, us(between(rng, low, top))), (0, us(between(rng, low, top)))] for top in
                     (rng.choice((100, 400, 30_000, 6e6)),) * 2)
        message = dict(head=steps(5, low), tail=steps(5, low), repeat=rng.choice((0, 1, 1, 1, 5)),
                       gap=us(rng.choice((0, between(rng, 1, 500), between(rng, 100, 1e6)))))
        text = any_bits(40)
        yield at("any table: %s, %s, %d bits, %s?" % (zero, one, len(text), message), hz), *sender(
            hz, pf.add_sender, pf.Sender, lambda s, text=text, message=message: (s.prepare(text, **message), s.start()), pin="uio0", zero=zero, one=one)


def receivers(rng, first):
    pf, cf = driver("pulse_family/pulse_family"), driver("coded_family/coded_family")
    hz = clock(rng, first)
    adds = [(pf, name, {}) for name in ("sony_receiver", "rc6_receiver", "door_panel", "caliper_reader", "climate_controller")]
    adds += [(cf, name, {}) for name in ("dsi_lamp", "qi_charger", "garage_receiver", "j1850", "t55xx_tag")]
    adds += [(pf, "rfid_reader", dict(coding=coding, cycles=cycles)) for coding, cycles in
             (("manchester", 64), ("manchester", 16), ("biphase", 32), ("biphase", 16))]
    for module, name, settings in adds:
        add = getattr(module, "add_" + name)
        yield at("%s %s" % (name, settings), hz), {PULSE_IN: None}, simple(add, hz=hz, **settings)
    unit = between(rng, 3, 5_000)
    yield at("garage_receiver, %.1f us?" % unit, hz), {PULSE_IN: None}, simple(cf.add_garage_receiver, unit_us=unit, hz=hz)
    rate = between(rng, 100, 100_000)
    yield at("dsi_lamp, %.0f bit/s?" % rate, hz), {PULSE_IN: None}, simple(cf.add_dsi_lamp, rate=rate, hz=hz)


def coded(rng, first):
    cf, hz = driver("coded_family/coded_family"), clock(rng, first)
    byte = lambda: rng.getrandbits(8)
    for rate in (600, 1200, between(rng, 100, 100_000)):
        yield at("DSI, %.0f bit/s?" % rate, hz), *sender(hz, cf.add_dsi_controller, cf.DsiController, lambda s: s.set_level(byte(), rng.randint(1, 5)), rate=rate)
    yield at("Qi", hz), *sender(hz, cf.add_qi_phone, cf.QiPhone, lambda s: (s.send(0x01, bytes([byte()])), s.send(0x71, bytes(7), 25)))
    yield at("T55xx", hz), *sender(hz, cf.add_t55xx_writer, cf.T55xxWriter, lambda s: (s.write(3, 0x12345678), s.write(1, 5, password=7), s.reset()))
    for unit_us in (350, between(rng, 3, 5_000)):
        yield at("remote, %.1f us?" % unit_us, hz), *sender(hz, cf.add_garage_remote, cf.GarageRemote,
                                lambda s: (s.press(rng.getrandbits(20), 5, rng.randint(0, 5)), s.press_pt2262("01F" * 4)), unit_us=unit_us)
    for mode in cf.PJDL_MODES:
        yield at("PJDL", hz), *sender(hz, cf.add_pjdl_sender, cf.PjdlSender, lambda s: s.send(bytes(byte() for _ in range(23))), mode=mode)
        yield at("PJDL mode %d" % mode, hz), {"coded_family/pjdl_in.s": 0}, simple(cf.add_pjdl_receiver, mode=mode, hz=hz)
    yield at("J1850", hz), {"coded_family/vpw_out.s": 0}, simple(cf.add_j1850, {0: 0}, lambda chip, port: cf.J1850(chip, port).send(bytes(11)), hz=hz)
    yield at("SDQ", hz), {"coded_family/sdq_battery.s": 1}, simple(cf.add_sdq_battery, None, lambda chip, port: cf.SdqBattery(chip, port).load(bytes(128)), hz=hz)
    yield at("SWIM device", hz), {"coded_family/swim_device.s": 1}, simple(cf.add_swim_device, hz=hz)
    yield at("SWIM", hz), {"coded_family/swim.s": 0}, simple(cf.add_swim, {0: 0}, lambda chip, port: (
        cf.Swim(chip, port).enter(), cf.Swim(chip, port).write(0x5000, bytes(20)), cf.Swim(chip, port).read(0x8000, 128)), hz=hz)


DRIVERS = [can, i2c, lin, onewire, linux_board, ps2, usb, spi_tap, clocked, pulse, receivers, coded]


REFUSALS = {"BoardError", "CanError", "UsbError"}        # with ValueError, what a driver says of settings that it does not take


# ---------------------------------------------------------------------------
# The notes, and where the words of each one are
# ---------------------------------------------------------------------------
def low_bits(words):
    return [word & 0x7FFF for word in words]                # bit 15 of a step is its level


def steps_of(page):
    return low_bits(page[16:16 + page[8]] + page[40:40 + page[9]])


def table(page, at):
    """The words of a table of lengths of pulse_in.s, without the 0 at its end, and what they mean."""
    words, place = [], page[at] % isa.PAGE_WORDS
    while page[3] == 0 and page[place]:
        words.append((page[place], page[place + 1]))
        place += 2
    return words + [(0, page[place + 1])] * (page[3] == 0)


def usb_orders(page, program):
    """Addresses of code in the table of requests: the answers without a size."""
    table, count = program["TABLE"]["value"], program["N_REQUESTS"]["value"]
    return [page[i] for i in range(table + 3, table + 4 * count, 4) if not page[i] >> 8]


def jobs(names, chip):
    """Where the receiver of usb_full, thread 0, sends the answers."""
    names = assemble((EXAMPLES / "usb_full/receive.s").read_text()).names
    return [chip[names[job]["value"]] & 0xFF for job in ("J_END", "J_ACKED", "J_ARM", "J_SETUP")]


def ends_of_frames(page):
    """The word behind each list of can.s: of the frame that waits, of a good frame, of an error delimiter."""
    own = [32 + 2 * (page[62] + page[63] + 4)] if page[62] else []
    return [page[i] for i in own + [64 + 4, 64 + 11]]


PLACES = {                              # (file, code): values, from the page of the thread, the memory and the names of the program
    ("can/can.s", "ld r1, [r2]"): lambda page, partner, names, chip: ends_of_frames(page),
    ("can/can.s", "ld r1, [r1+FIRST]"): lambda page, partner, names, chip: [page[names["FIRST"]["value"] + 8]],   # + 1 is due on purpose
    (PULSE, "ld r6, [BIT0]"): lambda page, partner, names, chip: low_bits(page[0:1]),
    (PULSE, "ld r6, [BIT0+1]"): lambda page, partner, names, chip: low_bits(page[1:2]),
    (PULSE, "ld r6, [BIT1]"): lambda page, partner, names, chip: low_bits(page[2:3]),
    (PULSE, "ld r6, [BIT1+1]"): lambda page, partner, names, chip: low_bits(page[3:4]),
    (PULSE, "ld r6, [r3]"): lambda page, partner, names, chip: steps_of(page),
    (PULSE, "ld r0, [15]"): lambda page, partner, names, chip: [page[12]],                       # the thread copies REPEAT there
    (PULSE, "ld r6, [GAP]"): lambda page, partner, names, chip: page[10:11] if page[11] else [],  # nobody uses it if GAP_N is 0
    (PULSE_IN, "ld r6, [r3] #1"): lambda page, partner, names, chip: [word for word, _ in table(page, 5)[:1]],
    (PULSE_IN, "ld r6, [r3] #2"): lambda page, partner, names, chip: [word for word, _ in table(page, 5)[1:]],
    (PULSE_IN, "ld r6, [r3] #3"): lambda page, partner, names, chip: [word for word, _ in table(page, 4)[:1]],
    (PULSE_IN, "ld r6, [r3] #4"): lambda page, partner, names, chip: [word for word, _ in table(page, 4)[1:]],
    (PULSE_IN, "ld r2, [r3+1] #1"): lambda page, partner, names, chip: [meaning for _, meaning in table(page, 5)[-1:]],
    (PULSE_IN, "ld r2, [r3+1] #2"): lambda page, partner, names, chip: [meaning for _, meaning in table(page, 5)[:-1]],
    (PULSE_IN, "ld r2, [r3+1] #3"): lambda page, partner, names, chip: [meaning for _, meaning in table(page, 4)[-1:]],
    (PULSE_IN, "ld r2, [r3+1] #4"): lambda page, partner, names, chip: [meaning for _, meaning in table(page, 4)[:-1]],
    (PULSE_IN, "ld r3, [GAP]"): lambda page, partner, names, chip: page[7:8] if page[3] == 1 else [],
    (PULSE_IN, "ld r6, [SAMPLE]"): lambda page, partner, names, chip: page[6:7] if page[3] == 1 else [],
    ("spi_tap/trigger.s", "ld r3, PAIR.7"): lambda page, partner, names, chip: partner[7:8] if partner[7] else [],     # 0: no trigger yet
    ("spi_tap/trigger.s", "ld r3, PAIR.8"): lambda page, partner, names, chip: partner[8:9] if partner[7] else [],
    ("spi_tap/trigger.s", "jr r6"): lambda page, partner, names, chip: [partner[10] & 0xFF],
    ("usb/usb.s", "jr r1"): lambda page, partner, names, chip: usb_orders(page, names),
    ("usb/usb.s", "ret"): lambda page, partner, names, chip: [page[names["AT_LISTEN"]["value"]]],    # the other one is `call send`
    ("usb_full/answer.s", "jr r0"): lambda page, partner, names, chip: jobs(names, chip),
}
OF_THE_CHIP = {                         # not words of a driver
    ("spi_tap/trigger.s", "ld r3, PAIR.6"): "the partner thread writes it",
    ("spi_tap/trigger.s", "ld r1, [r3]"): "the partner thread writes it",
}
NO_DRIVER = {"standby/uart_tx.s": "the tests of its folder write NEXT", "standby/uart_tx_v2.s": "the tests of its folder write NEXT"}


class File:
    """The notes of one program: for each case, [(line of code, values allowed, function that finds the values)]."""

    def __init__(self, name, pins, notes, cases, changes):
        source = examples.source_of(name, changes)
        self.name = name = name.partition(":")[0]
        self.program = assemble(source, name, pins=pins)
        lines = source.splitlines()
        self.places, self.cases, self.skipped, self.seen = [], [], set(), {}
        for case in cases or [{}]:
            read = timing.Notes(examples.with_notes(source, examples.of_case(notes, case)), self.program)
            rules = []                                      # in the order of self.places
            for pc in sorted(set(read.values) | set(read.targets)):
                code = examples.code_of(lines[self.program.lines[pc] - 1])
                if (name, code) in OF_THE_CHIP or name in NO_DRIVER or any(kind == "t" for _, kind, *_ in read.values.get(pc, ())):
                    self.skipped.add(code)
                    continue
                rules.append([pair for _, _, ranges in read.values.get(pc, ()) for pair in ranges] or [(t, t) for t in read.targets[pc]])
                if not self.cases:
                    alike = [i for i, line in enumerate(lines, 1) if examples.code_of(line) == code]
                    place = self.place(pc, code, alike.index(self.program.lines[pc]) + 1)
                    self.places.append(("%s, line %d" % (code, self.program.lines[pc]), place))
            self.cases.append(rules)

    def place(self, pc, code, which):
        if (self.name, "%s #%d" % (code, which)) in PLACES:
            return PLACES[self.name, "%s #%d" % (code, which)]
        if (self.name, code) in PLACES:
            return PLACES[self.name, code]
        word = self.program.words[pc]
        if word >> 12 == 0xB and word >> 6 & 7 == isa.BASE_PAGE:
            return lambda page, partner, names, chip, index=word & 63: [page[index]]
        if word >> 12 == 0xB and word >> 6 & 7 == isa.BASE_SHORT and word >> 4 & 3 == isa.SHORT_SPACES["PAIR"][0]:
            return lambda page, partner, names, chip, index=word & 15: [partner[index]]
        raise SystemExit("%s: nothing says where the words of `%s` are; add it to PLACES" % (self.name, code))

    def look(self, chip, thread):
        """The values of this moment, one group for each note."""
        page, partner = (chip[t * isa.PAGE_WORDS:][:isa.PAGE_WORDS] for t in (thread, thread ^ 1))
        found = tuple(tuple(sorted(set(place(page, partner, self.program.names, chip)))) for _, place in self.places)
        self.seen[found] = True
        return found

    def wrong(self, found, cases=None):
        """None, or what is outside the notes, in the case that fits best."""
        best = None
        for rules in cases or self.cases:
            outside = [(i, value) for i, (allowed, values) in enumerate(zip(rules, found)) for value in values
                       if not any(low <= value <= high for low, high in allowed)]
            if not outside:
                return None
            if best is None or len(outside) < len(best[0]):
                best = outside, rules
        return "; ".join("%s: %d, and the note says %s" % (self.places[i][0], value, " or ".join("%d..%d" % pair for pair in best[1][i]))
                         for i, value in best[0])


def planted(file):
    """Notes that miss by one the lowest or the highest word that was seen: how many, and those that nobody notices."""
    count, missed = 0, []
    for i, (where, _) in enumerate(file.places):
        values = {value for found in file.seen for value in found[i]}
        for extreme in {min(values), max(values)} if values else ():
            cut = [(0, extreme - 1)] * (extreme > min(values)) + [(extreme + 1, 0xFFFF)] * (extreme < max(values)) or [(extreme + 1, 0xFFFF)]
            cases = [rules[:i] + [cut] + rules[i + 1:] for rules in file.cases]
            count += 1
            if not any(extreme in found[i] and file.wrong(found, cases) for found in file.seen):
                missed.append("%s without %d" % (where, extreme))
        if not values:
            missed.append("%s: no word seen" % where)
    return count, missed


WITH_PIN = range(6, 10)                 # operations with the number of a pin in bits 11:8


# Cases with a change that is only for the proof, to follow another way. The driver loads the program without it, and the notes are the same
ONLY_PROOF = ["can/can.s:flag"]


def same_program(words, others):
    return len(words) == len(others) and all(a == b or (a ^ b) & 0xF0FF == 0 and a >> 12 in WITH_PIN for a, b in zip(words, others))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="only drivers with this in their name: " + " ".join(d.__name__ for d in DRIVERS))
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--runs", type=int, default=30, help="random settings of each driver")
    args = parser.parse_args()
    files = {name: File(name, *entry) for name, entry in
             examples.read_notes(HERE / "examples.txt").items()}
    faults, others, refused, built = {}, {}, 0, 0
    for number, setups in enumerate(DRIVERS):
        if args.names and not any(name in setups.__name__ for name in args.names):
            continue
        for run in range(args.runs):
            rng = random.Random(1000 * (args.seed + run) + number)
            for what, where, build in setups(rng, run == 0):
                looks, may_refuse, what = [], what.endswith("?"), what.rstrip("?")
                try:
                    board = build(lambda memory: looks.append([memory[i] for i in range(isa.N_THREAD * isa.PAGE_WORDS)]))
                except Exception as problem:
                    if not may_refuse or not (isinstance(problem, ValueError) or type(problem).__name__ in REFUSALS):
                        raise
                    refused += 1
                    continue
                built += 1
                for name, threads in where.items():
                    if threads is None:                     # the one with the pulse_in of this driver
                        size = len(files[name].program.words)
                        threads = tuple(t for (_, t), entry in board._threads.items() if len(entry["words"]) == size)
                    for thread in threads if isinstance(threads, tuple) else (threads,):
                        loaded, = [entry["words"] for (_, t), entry in board._threads.items() if t == thread]
                        fit = [key for key in files if key.partition(":")[0] == name and same_program(loaded, files[key].program.words)]
                        if not fit:
                            others.setdefault(name, what)
                            continue
                        for key in [fit[0]] + [key for key in ONLY_PROOF if key.partition(":")[0] == name]:
                            for chip in looks:
                                problem = files[key].wrong(files[key].look(chip, thread))
                                if problem:
                                    faults.setdefault(key, {}).setdefault(what, problem)
    print("seeds %d to %d: %d boards, and %d settings that the driver refuses" % (args.seed, args.seed + args.runs - 1, built, refused))
    notes, missed = 0, []
    for name, file in sorted(files.items()):
        if file.seen:
            count, lost = planted(file)
            notes += count
            missed += ["%s: %s" % (name, text) for text in lost]
    for name, settings in sorted(faults.items()):
        print("OUTSIDE  %s, with %d settings. For example:" % (name, len(settings)))
        for what, problem in list(settings.items())[:3]:
            print("           %s\n             %s" % (what, problem))
    for name, what in sorted(others.items()):
        print("NOT THIS PROGRAM  %s: the driver loads another one with %s" % (name, what))
    print("%d notes planted wrong, %d not noticed" % (notes, len(missed)))
    for text in missed[:10]:
        print("MISSED  " + text)
    for name, file in sorted(files.items()):
        if not file.seen and file.places and not args.names:
            print("NOT LOOKED AT  " + name)
            missed.append(name)
        if file.skipped:
            print("not of a driver: %s: %s%s" % (name, ", ".join(sorted(file.skipped)), " (%s)" % NO_DRIVER[name] if name in NO_DRIVER else ""))
    return 1 if faults or others or missed else 0


if __name__ == "__main__":
    sys.exit(main())
