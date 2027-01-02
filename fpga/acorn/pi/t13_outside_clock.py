"""T13: the chip listens to a serial clock that the PIO of the Pi makes, at 1 to 25 MHz: SPI with a select, and I2S.
Negative controls: one bit changed on its way, and the clock wire released.

The chip has the programs of examples/external_clock. Each one is a class here, and sim/pio runs the same classes: for another program, or another
chip, write another class with the same methods and add it to PROGRAMS."""
import random
import zlib

import external_clock as ec
import pio
from acorn import C_ON, C_SEL, PINS, WIRES
from quartet.board import Board
from rig import CHIP_INPUTS, Failed

LIMIT = 240
# MHz, clocks of the PIO in each half, divider: halves that are equal. 15 MHz has none
RATES = ((1, 10, 10), (5, 10, 2), (10, 10, 1), (14.3, 7, 1), (20, 5, 1), (25, 4, 1))
GPIO = {"H5": pio.CLOCK, "J5": pio.SELECT, "J2": pio.DATA, "K2": pio.DATA + 1}


def must(hz):
    """MHz: up to here it has to pass, and above it is only measured. 20 with the chip at 60 MHz, as it has to see each half of the clock."""
    return hz / 3e6


def bits(words, width):
    return [word >> n & 1 for word in words for n in reversed(range(width))]


class Spi:
    """Both data lines and the select, mode 0. 512 bytes of each line, in four transfers."""
    name, kind = "SPI listen", "spi-listen"
    wires = {"H5": "ui3", "J2": "ui4", "J5": "ui5", "K2": "ui6"}
    ROOM = 512

    def __init__(self, link):
        self.host = ec.Listener(link)

    @classmethod
    def add(cls, board):
        ec.add_listener(board, words=cls.ROOM)

    def draw(self, rng, slow=False):
        """What the Pi sends: [(first line, second line), ...]. slow: each level stays for a whole byte."""
        cuts = [0, *sorted(2 * n for n in rng.sample(range(1, self.ROOM // 2 - 1), 3)), self.ROOM - 2]
        data = [bytes(0xFF * (n + line & 1) for n in range(self.ROOM)) if slow else rng.randbytes(self.ROOM) for line in (0, 1)]
        return [tuple(line[a:b] for line in data) for a, b in zip(cuts, cuts[1:])]

    def start(self):
        self.host.start()

    def send(self, out, message):
        """Seconds that the kernel needed for the longest part, and how many bits it had."""
        needed = []
        for first, second in message:
            out.select(0)
            needed.append((8 * len(first), out.send(pio.pairs(bits(first, 8), bits(second, 8)))))
            out.select(1)
        return max(needed)

    def got(self):
        return [(transfer.mosi, transfer.miso) for transfer in self.host.transfers()]

    def words(self, message):
        """Everything as one list, to compare: the length of each transfer is there too."""
        return [word for first, second in message for word in (len(first), len(second), *first, *second)]


class I2s:
    """The clock never stops for the select: 896 words of 16 bits, from the start of a left channel."""
    name, kind = "I2S receive", "i2s"
    wires = {"H5": "ui3", "J2": "ui4", "K2": "ui5"}
    ROOM, BEFORE, AFTER = 896, 6, 4

    def __init__(self, link):
        self.host = ec.Capture(link)

    @classmethod
    def add(cls, board):
        ec.add_i2s(board, words=cls.ROOM, where=0x080)

    def draw(self, rng, slow=False):
        """Left and right in turn. The first words are different in each message: they say where the capture begins."""
        count = self.BEFORE + self.ROOM + self.AFTER
        return [0xFFFF * (n >> 1 & 1) if slow and n >= self.BEFORE + 2 else rng.randrange(1, 0xFFFF) for n in range(count)]

    def start(self):
        self.host.start()

    def send(self, out, message):
        """WS changes one bit before the first one of its word."""
        side = [n & 1 for n in range(len(message)) for _ in range(16)][1:] + [0]
        return 16 * len(message), out.send(pio.pairs(side, bits(message, 16)))

    def got(self):
        return self.host.words() if self.host.done() else []

    def words(self, message):
        return message


PROGRAMS = (Spi, I2s)


def compare(program, got, message):
    """(words wrong or missing, words compared, whether the two CRC-32 are equal)."""
    have, want = program.words(got), program.words(message)
    if isinstance(program, I2s):                # it begins with one of the first left channels
        starts = range(0, program.BEFORE + program.AFTER + 1, 2)
        want = min((message[at:at + program.ROOM] for at in starts), key=lambda part: sum(a != b for a, b in zip(part, have)))
    wrong = sum(a != b for a, b in zip(have, want)) + abs(len(have) - len(want))
    return wrong, len(want), zlib.crc32(repr(have).encode()) == zlib.crc32(repr(want).encode())


def capture(program, out, message):
    """Sends it once: (words wrong, words, CRC equal, (bits, seconds))."""
    program.start()
    timing = program.send(out, message)
    try:
        got = program.got()
    except ec.Lost:
        got = []
    return (*compare(program, got, message), timing)


def only_inputs(rig):
    """Rule 1, read back from the card: no wire of the four may be on a pin that the chip can drive."""
    control = rig.card.status()["control"]
    for n, wire in enumerate(WIRES):
        pin = PINS[control >> C_SEL + 5 * n & 31]
        if control >> C_ON + n & 1 and pin not in CHIP_INPUTS:
            raise Failed("rule 1: %s is on %s, so the PIO does not take the wires" % (wire, pin))


def four(rig):
    """The GPIOs of the wires. Those of JTAG are of OpenOCD, which changes them while it runs."""
    state = rig.pins()
    return {gpio: state[gpio] for gpio in sorted(pio.PINS)}


def taken(rig):
    """The PIO has the wires and drives them: clock low, select high, data low. The pull-ups alone would give four ones."""
    state, want = four(rig), {gpio: int(gpio == pio.SELECT) for gpio in sorted(pio.PINS)}
    levels = {gpio: rig.level(gpio) for gpio in want}
    good = rig.check(all(one["function"] == "a%d" % pio.FUNCTION for one in state.values()) and levels == want,
              "the PIO has the four wires, with the clock low and the select high", "%s, levels %s" % ([one["function"] for one in state.values()], levels))
    if not good:
        raise Failed("without the wires the rates say nothing")


def as_found(rig, before):
    """The end of the test, whatever happened before."""
    now = four(rig)
    rig.info("the four GPIOs at the end", now)
    rig.check(now == before, "function, direction and pull of the four GPIOs are as before T13")


def give_back(rig, out):
    """The PIO lets go of the wires: the Pi only listens."""
    try:
        out.enable(False)
    finally:
        for gpio in pio.PINS:
            rig.pin_set(gpio, "ip", "pu")


def steps(rig, program, out, rng):
    captures, limit = rig.size(20, 2), must(rig.card.hz)
    for mhz, half, div in RATES:
        out.setup(half, div)
        out.enable(True)
        rate = pio.CLOCK_HZ / (2 * half * div)
        results = [capture(program, out, program.draw(rng)) for _ in range(captures)]
        wrong, count = (sum(result[n] for result in results) for n in (0, 1))
        good = not wrong and all(result[2] for result in results)
        most, needed = max(result[3] for result in results)
        text = "%s at %.1f MHz, %s: %d captures equal, word by word and in their CRC" % (program.name, rate / 1e6, "it has to pass" if mhz <= limit else "only measured", captures)
        value = "%d of %d words wrong; %d bits took %.0f us in the kernel, and without a pause they are %.0f" % (wrong, count, most, 1e6 * needed, 1e6 * most / rate)
        if mhz <= limit:
            rig.check(good, text, value)
        else:
            rig.info(text + (": yes" if good else ": NO"), value)
        if not good:
            result = capture(program, out, program.draw(rng, slow=True))
            rig.info("%s at %.1f MHz again, with data that change once in 8 or 32 bits: a clock that is not seen gives errors here too" % (program.name, rate / 1e6),
                     "%d of %d words wrong" % result[:2])


def controls(rig, program, out, rng):
    """At 1 MHz: an error on purpose, and no clock."""
    out.setup(*RATES[0][1:])
    out.enable(True)
    message, real = program.draw(rng), out.send
    out.send = lambda words: real([word ^ (1 << 11) * (n == len(words) // 2) for n, word in enumerate(words)])
    try:
        wrong = capture(program, out, message)
    finally:
        out.send = real
    rig.control(0 < wrong[0] <= 4 and not wrong[2], "%s: one bit changed on its way, in each transfer" % program.name, "%d of %d words wrong" % wrong[:2])
    rig.release("H5")
    silent = capture(program, out, message)
    rig.control(silent[0] > silent[1] // 2, "%s: with the clock wire released nothing arrives" % program.name, "%d of %d words wrong" % silent[:2])


def test(rig):
    before = four(rig)
    rig.info("the four GPIOs before T13", before)
    rig.undo(as_found, rig, before)
    others = rig.pi.holders(pio.DEVICE)
    if others:
        raise Failed("the PIO is open in process %s: T13 does not run" % others)
    out = rig.pi.pio()
    rig.undo(out.close)                         # before it is opened: whatever stops the test, it is closed
    try:
        out.open()
    except (pio.Busy, OSError) as error:
        raise Failed("the PIO is not free, so T13 does not run: %s" % error) from None
    rig.uart_pins_free()
    rig.inputs(3, 4)
    for number, kind in enumerate(PROGRAMS):
        rig.fresh()                             # the chip drives nothing, and no wire is connected
        board = Board(2)
        kind.add(board)
        rig.load((kind.kind,), board)
        for wire, pin in kind.wires.items():
            rig.connect(wire, pin)
        only_inputs(rig)
        rig.undo(give_back, rig, out)
        out.setup(*RATES[0][1:])
        out.take_pins()
        taken(rig)
        program, rng = kind(rig.card.link), random.Random(13001 + number)
        steps(rig, program, out, rng)
        controls(rig, program, out, rng)
        give_back(rig, out)
        for wire in kind.wires:
            rig.release(wire)
