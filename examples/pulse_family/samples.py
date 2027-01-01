"""What the tests send, and the same as levels and microseconds, written from the standards without pulse_family.py: the
tests compare the chip with it in both directions, and sigrok_cases.py knows from here what sigrok has to read."""
SIRC_KEYS = [(0x15, 0x01, 0, 12), (0x2A, 0x97, 0, 15), (0x5B, 0x1A, 0xC4, 20)]          # command address extended bits
# address, command, toggle, mode, bits of the command
RC6_KEYS = [(0x00, 0x0C, 0, 0, 8), (0xA5, 0x3C, 1, 0, 8), (0x800F, 0x840C, 0, 6, 16)]
LEDS = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (1, 2, 3), (0xA5, 0x5A, 0x81), (0, 0, 0), (255, 255, 255)]
# Data sheets: high and low of a 0, high and low of a 1, [(from us, to us)], and the shortest reset.
# WS2812 and WS2812B: Worldsemi, "Data transfer time". V5: WS2812B-V5. SK6812: SK6812RGBW, rev. 01, 10
LED_PARTS = {"ws2812": ((0.20, 0.50), (0.65, 0.95), (0.55, 0.85), (0.45, 0.75), 50),
             "ws2812b": ((0.25, 0.55), (0.70, 1.00), (0.65, 0.95), (0.30, 0.60), 50),
             "ws2812b_v5": ((0.22, 0.38), (0.58, 1.00), (0.58, 1.00), (0.58, 1.00), 280),
             "sk6812": ((0.15, 0.45), (0.75, 1.05), (0.45, 0.75), (0.45, 0.75), 80)}
LEDS_W = [(255, 0, 0, 1), (0x12, 0x34, 0x56, 0x78), (0, 0, 0, 255)]
CARDS = [(159, 54321), (0, 1), (255, 65535)]
TAGS = [0x06001259E3, 0xFF00FF1234]
READINGS = [(12.34, "mm"), (-150.05, "mm"), (1.0005, "in"), (0.0, "mm")]
CLIMATES = [(65.2, 35.1), (100.0, -10.1), (0.0, 0.0)]

CEC_SENT = [b"\x40\x04", b"\x4f\x82\x10\x00"]                           # the chip has address 4
CEC_HEARD = [b"\x04\x8c", b"\x0f\x36", b"\x05\x71", b"\x04\x46"]


def bits_of(value, count, lsb_first=False):
    bits = [value >> i & 1 for i in range(count)]
    return bits if lsb_first else bits[::-1]


def merged(steps):
    """Neighbour steps of one level become one."""
    out = []
    for level, us in steps:
        if out and out[-1][0] == level:
            out[-1][1] += us
        else:
            out.append([level, us])
    return out


def through_receiver(steps, us):
    """What an infrared receiver (low while there is light) makes of a wave: light longer by `us`, and dark shorter."""
    return [(level, length + (us if level == 0 else -us)) for level, length in steps]


def sirc(command, address, extended, bits, mark=0):
    fields = {12: [(command, 7), (address, 5)], 15: [(command, 7), (address, 8)],
              20: [(command, 7), (address, 5), (extended, 8)]}[bits]
    steps = [(mark, 2400), (1 - mark, 600)]
    for value, count in fields:
        for bit in bits_of(value, count, lsb_first=True):
            steps += [(mark, 1200 if bit else 600), (1 - mark, 600)]
    return steps


def rc6(address, command, toggle, mode, count, mark=0):
    t, space = 444.444, 1 - mark
    steps = [(mark, 6 * t), (space, 2 * t)]
    wide = 16 if address > 255 else 8
    for bit, width in ([(1, t)] + [(b, t) for b in bits_of(mode, 3)] + [(toggle, 2 * t)] +
                       [(b, t) for b in bits_of(address, wide) + bits_of(command, count)]):
        steps += [(mark, width), (space, width)] if bit else [(space, width), (mark, width)]
    return merged(steps)


def ws281x(colours, order, high0, low0, high1, low1):
    steps = []
    for colour in colours:
        for name in order:
            for bit in bits_of(colour["RGBW".index(name)], 8):
                steps += [(1, high1), (0, low1)] if bit else [(1, high0), (0, low0)]
    return steps


def card_bits(facility, number):
    data = bits_of(facility, 8) + bits_of(number, 16)
    return [sum(data[:12]) % 2] + data + [(sum(data[12:]) + 1) % 2]


def tag_bits(number):
    rows = [bits_of(number >> 4 * i & 15, 4) for i in range(9, -1, -1)]
    bits = [1] * 9
    for row in rows:
        bits += row + [sum(row) % 2]
    return bits + [sum(row[i] for row in rows) % 2 for i in range(4)] + [0]


def manchester(bits, half):
    steps = []
    for bit in bits:
        steps += [(1, half), (0, half)] if bit else [(0, half), (1, half)]
    return merged(steps)


def biphase(bits, half):
    steps, level = [], 0
    for bit in bits:
        level ^= 1                          # always an edge at the start of a bit, and for a 0 another in its middle
        steps.append((level, half))
        level ^= not bit
        steps.append((int(level), half))
    return merged(steps)


def caliper_bits(value, unit):
    count = round(abs(value) * (100 if unit == "mm" else 2000))
    bits = bits_of(count, 16, lsb_first=True) + [0] * 8
    bits[20], bits[23] = int(value < 0), int(unit == "in")
    return bits


def climate_bytes(humidity, temperature):
    h, t = round(humidity * 10), round(abs(temperature) * 10) | 0x8000 * (temperature < 0)
    data = [h >> 8, h & 255, t >> 8, t & 255]
    return data + [sum(data) & 255]
