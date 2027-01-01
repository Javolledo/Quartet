"""T2: the four wires, driven by the chip, by the Pi, as open drain, and released.
Negative control: the chip drives with the wire not connected."""
import random

from acorn import GPIO, WIRES
from quartet import isa

LIMIT = 150
UO4 = isa.CHIP_PIN0 + isa.DRIVE_PINS.index("uo4")
UIO0 = isa.CHIP_PIN0 + isa.DRIVE_PINS.index("uio0")
OPEN_DRAIN = isa.ENABLE_MODES.index("opendrain") << isa.PIN_ENABLE_SHIFT
UI3 = isa.READ_PINS.index("ui3")


def bits(seed, count):
    rng = random.Random(seed)
    return [rng.getrandbits(1) for _ in range(count)]


def wrong(got, want):
    return "%d of %d bits wrong" % (sum(a != b for a, b in zip(got, want)), len(want))


def chip_drives(rig, gpio, want):
    got = []
    for bit in want:
        rig.card.link.write(isa.CHIP, UO4, isa.PIN_LEVEL if bit else 0)
        got.append(rig.level(gpio))
    return got


def test(rig):
    count = rig.size(64, 8)
    rig.uart_pins_free()
    rig.inputs(3, 4)
    rig.fresh()
    link = rig.card.link
    for wire in WIRES:
        gpio = GPIO[wire]
        # (a) the chip drives, the Pi reads. J2 only as open drain (rule 1): the Pi's pull-up makes its 1.
        want = bits(2001, count)
        rig.pin_set(gpio, "ip", "pu")
        rig.connect(wire, "uo4", open_drain=wire == "J2")
        got = chip_drives(rig, gpio, want)
        rig.check(got == want, "%s (a) the chip drives, the Pi reads, seed 2001" % wire, wrong(got, want))
        rig.release(wire)
        got = chip_drives(rig, gpio, want)
        rig.control(got != want, "%s (a) with the wire not connected fails" % wire, wrong(got, want))

        # (b) the Pi drives, the chip reads on ui3.
        want = bits(2002, count)
        rig.connect(wire, "ui3")
        got = []
        for bit in want:
            rig.pi_drive(wire, bit)
            got.append(link.read_word(0, isa.sys_address("PINS")) >> UI3 & 1)
        rig.pin_set(gpio, "ip", "pu")
        rig.release(wire)
        rig.check(got == want, "%s (b) the Pi drives, the chip reads, seed 2002" % wire, wrong(got, want))

        # (c) an open-drain pin of the chip pulls low and releases, against the pull-up.
        link.write(isa.CHIP, UIO0, OPEN_DRAIN | isa.PIN_LEVEL)
        rig.connect(wire, "uio0")
        got = []
        for _ in range(count):
            for level in (0, 1):
                link.write(isa.CHIP, UIO0, OPEN_DRAIN | (isa.PIN_LEVEL if level else 0))
                got.append(rig.level(gpio))
        rig.check(got == [0, 1] * count, "%s (c) open drain pulls low and releases" % wire, wrong(got, [0, 1] * count))

        # (d) the same pin keeps pulling low while its wire is released: the pull-ups win as soon as it is.
        link.write(isa.CHIP, UIO0, OPEN_DRAIN)
        seen = [rig.level(gpio)]
        rig.release(wire)
        seen.append(rig.level(gpio))
        rig.check(seen == [0, 1], "%s (d) reads 0 connected to a pin at 0, and 1 once released" % wire, seen)
        rig.pin_set(gpio, "ip", "pd")
        rig.info("%s released, with the pull-down of the Pi against the pull-up of the FPGA" % wire, rig.level(gpio))
        rig.pin_set(gpio, "ip", "pu")
    rig.fresh()
