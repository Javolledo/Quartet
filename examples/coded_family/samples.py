"""What is sent in the tests, and the waves of the other end, written from the standards and not from coded_family.py.
A wave is [(level, us)]."""

# -- DSI: Manchester. The decoder of sigrok fixes the sense: the bus rests low, a 1 is high then low ----------------
DSI_RATES = [600, 1200]                 # bit/s: what the decoder of sigrok reads, and what is said of DSI
DSI_T = 5e5 / 600                       # us of a half bit at the first
DSI_LEVELS = [0x00, 0xFF, 0x80, 0x55, 0xAA, 0x01, 0xFE, 0x7F]


def dsi(level, t=DSI_T):
    wave = [(0, t), (1, t)]
    for place in range(7, -1, -1):
        wave += [(1, t), (0, t)] if level >> place & 1 else [(0, t), (1, t)]
    return wave + [(0, 8 * t)]


# -- Qi (WPC, part 1, communications): 2 kbit/s, bi-phase, start 0, 8 bits LSB first, odd parity, stop 1 -----------
QI_PACKETS = [(0x01, b"\x80"), (0x71, b"\x12\x00\x5a\xaa\xbb\xcc\xdd"), (0x51, b"\x0a\x00\x00\x43\x00"),
              (0x03, b"\xfb"), (0x04, b"\x2a"), (0x05, b"\x64"), (0x02, b"\x01")]
# an even number of bytes. Not for the decoder of sigrok, which wants an edge behind the last bit
QI_EVEN = [(0x22, b"\x01\x00"), (0x81, bytes.fromhex("0123456789abcdef"))]


def qi_packet(header, message, checksum=None):
    data = [header, *message]
    total = 0
    for byte in data:
        total ^= byte
    return data + [total if checksum is None else checksum]


def qi(data, preamble=12, level=0, half=250.0, parity_wrong=None, off=250.0):
    """The wave of one packet and a pause. level: that of the modulator off. The packet ends at the edge in the middle
    of the last stop bit (Qi 1.3, 2.4.5). If its bytes are odd the modulator is on then, and goes off `off` us later."""
    rest = level
    bits = [1] * preamble
    for number, byte in enumerate(data):
        ones = [byte >> i & 1 for i in range(8)]
        bits += [0, *ones, (sum(ones) + 1 + (number == parity_wrong)) % 2, 1]
    wave = []
    for bit in bits:
        level ^= 1
        wave.append((level, half))
        level ^= bit
        wave.append((level, half))
    wave[-1] = (level, off)
    return wave + [(rest, 3_000)]


# -- SAE J1850 VPW -----------------------------------------------------------------------------------------------
# no mode 0x01 with data: the decoder of sigrok stops with an error of its own at such a frame
J1850_FRAMES = [bytes.fromhex("686af1" "0902"), bytes.fromhex("486b10" "4100be3ea811"), bytes.fromhex("8c10f1" "3e"),
                bytes.fromhex("686af1" "020d00")]
J1850_LONGEST = bytes.fromhex("686af10902") + bytes(6)       # 12 bytes with the CRC (9.2.2)
J1850_WINNER = bytes.fromhex("48100aff")        # lower than 0x68: its 0 at the third bit wins


def crc_j1850(data):
    register = 0xFF
    for byte in data:
        for place in range(7, -1, -1):
            feedback = (register >> 7 ^ byte >> place) & 1
            register = (register << 1 & 0xFF) ^ (0x1D if feedback else 0)
    return register ^ 0xFF


def vpw_symbols(data, short=64.0, long=128.0, sof=200.0, crc=None):
    data = [*data, crc_j1850(data) if crc is None else crc]
    wave, level = [(1, sof)], 0
    for byte in data:
        for place in range(7, -1, -1):
            bit = byte >> place & 1
            # passive: short is a 0, long a 1. Active: the other way round
            wave.append((level, long if bit != level else short))
            level ^= 1
    return wave


# -- T55xx (ATA5577C): write commands of the reader --------------------------------------------------------------
T55_WRITES = [(0, 1, 0xFF801234, 0, None), (0, 2, 0x5A5AC3C3, 0, None), (1, 3, 0x00000001, 1, None),
              (0, 4, 0x89ABCDEF, 0, 0x50415353)]            # page, block, data, lock, password


def t55_bits(page, block, data, lock, password):
    secret = "" if password is None else format(password, "032b")
    return "1%d%s%d%s%s" % (page, secret, lock, format(data, "032b"), format(block, "03b"))


def t55_field(bits, zero=24, one=56, gap=15, start=25, tc=8.0):
    """[(field on, us)] of one command, with the field on before and after it."""
    wave = [(1, 100 * tc), (0, start * tc)]
    for bit in bits:
        wave += [(1, (one if bit == "1" else zero) * tc), (0, gap * tc)]
    return wave + [(1, 200 * tc)]


# -- SWIM --------------------------------------------------------------------------------------------------------
SWIM_ADDRESS, SWIM_DATA = 0x000010, bytes.fromhex("5aa50001fe80")
SWIM_LONG = bytes((i * 37 + 11) & 0xFF for i in range(14))          # two WOTF

# -- SDQ (bq2022A, bq26100): Skip ROM, Read Memory ---------------------------------------------------------------
SDQ_MEMORY = bytes.fromhex("4249512d36313030a55a00ff0110") + bytes(range(18)) + bytes(i * 73 & 0xFF for i in range(96))
SDQ_READS = [(0x00, 8), (0x08, 4), (0x7C, 4)]               # the last one reaches the end of the memory
SDQ_REFUSED = [(0xCC, 0xC3, 0, 0), (0x55, 0xF0, 0, 0)]      # commands that the battery does not know


def crc_sdq(data):
    """x^8 + x^5 + x^4 + 1, each byte from its lowest bit on (bq2022A, 7.5.16)."""
    register = [0] * 8
    for byte in data:
        for place in range(8):
            feedback = register[7] ^ byte >> place & 1
            register = [feedback, *register[:3], register[3] ^ feedback, register[4] ^ feedback, *register[5:7]]
    return sum(bit << (7 - i) for i, bit in enumerate(register))


def sdq_answer(address, count):
    """What the battery sends after Read Memory: CRC of command and address, data, behind the last byte their CRC."""
    data = SDQ_MEMORY[address:address + count]
    return [crc_sdq([0xF0, address, 0]), *data] + ([crc_sdq(data)] if address + count == len(SDQ_MEMORY) else [])

# -- EV1527 and PT2262 -------------------------------------------------------------------------------------------
EV1527 = [(0xABCDE, 0b0001), (0x12345, 0b1010)]             # address of 20 bits, buttons
PT2262 = "0F1F0011FF01"


def ev1527_bits(address, buttons):
    return "".join(str(address >> i & 1) for i in range(20)) + "".join(str(buttons >> i & 1) for i in range(4))


def pt2262_bits(code):
    return "".join({"0": "00", "1": "11", "F": "01"}[pin] for pin in code)


def rc_frame(bits, unit=350.0, first=False):
    """The bits, then the synchronization (PT2262), or first the synchronization, which EV1527 calls preamble."""
    wave, sync = [], [(1, unit), (0, 31 * unit)]
    for bit in bits:
        wave += [(1, 3 * unit), (0, unit)] if bit == "1" else [(1, unit), (0, 3 * unit)]
    return sync + wave if first else wave + sync


# -- PJDL v5 -----------------------------------------------------------------------------------------------------
PJDL_FRAMES = [bytes.fromhex("2c020938004869a5"), bytes.fromhex("00ff80017e"), bytes.fromhex("ffff0055aa")]
PJDL_MODES = {1: (44, 110), 2: (40, 92), 4: (26, 65)}
PJDL_TOLERANCE = {1: (5, 17), 2: (4, 16), 4: (3, 10)}
PJDL_LATENCY = {1: 13, 2: 10, 4: 5}


def pjdl(frame, bit=44.0, pad=110.0, preamble=0):
    wave = [(1, pad), (0, bit)] * 3
    wave[0] = (1, pad + preamble)
    for byte in frame:
        wave += [(1, pad), (0, bit)] + [(byte >> i & 1, bit) for i in range(8)]
    return wave + [(0, 1_000)]


def merged(wave):
    out = []
    for level, us in wave:
        if out and out[-1][0] == level:
            out[-1] = (level, out[-1][1] + us)
        else:
            out.append((level, us))
    return out
