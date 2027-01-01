"""What protocol.py sends and sigrok_cases.py expects. No imports of the bench."""
MW_WORDS = [(0xA5C3 ^ i * 0x1357) & 0xFFFF for i in range(64)]     # what the 93C46 starts with
MW_READS = [0, 1, 0x2A, 63]
MW_WRITE = (5, 0xBEEF)
MW_ALL = 0x1234

SLE_CODE = bytes([0x12, 0x34, 0x56])
SLE_MEMORY = bytes([0xA2, 0x13, 0x10, 0x91]) + bytes((i * 11 + 5) & 0xFF for i in range(4, 256))
SLE_UPDATE = [(0x40, 0x5A), (0x41, 0xC3)]

# (channel, value, double range): the first four with LDAC high, then one pulse, then two with LDAC low
TLC_HIGH = [(0, 200, True), (1, 1, False), (2, 128, False), (3, 255, True)]
TLC_LOW = [(1, 0x5A, True), (2, 0xA5, False)]

ST_WINDOW = (10, 20, 8, 4)                                          # x, y, width, height
ST_PIXELS = [(0xF800 >> i % 3 * 5 | i * 0x41) & 0xFFFF for i in range(32)]


def st_session():
    """(command, data) as the display gets them."""
    x, y, width, height = ST_WINDOW
    window = [(0x2A, x.to_bytes(2, "big") + (x + width - 1).to_bytes(2, "big")),
              (0x2B, y.to_bytes(2, "big") + (y + height - 1).to_bytes(2, "big"))]
    return ([(0x11, b""), (0x3A, b"\x05"), (0x29, b"")] + window
            + [(0x2C, b"".join(colour.to_bytes(2, "big") for colour in ST_PIXELS)), (0x36, b"\xc0")])


def tdm_frames(channels, count, seed):
    return [tuple((0x1111 * (c + 1) ^ f * 0x0F35 ^ seed) & 0xFFFF for c in range(channels)) for f in range(count)]


TDM_RUN = 12                # frames on the wire

SDA_CONTENT = bytes((i * 29 + 7) & 0xFF for i in range(128))
SDA_READS = [0, 1, 0x55, 127]
SDA_WRITES = [(3, 0xA5), (0x40, 0x0F)]
SDA_ERASE = 0x55

# AC'97: (tag, slots 1 to 11). A write of the master volume, a read of the vendor id and a stereo sample, with the
# other slots filled so that a gap or a slip of one bit is seen, and a write of a register of the secondary codec 1. The
# tag does not declare the last slot of the third frame nor the third one of the fourth: they go out as zeros. The codec
# answers with the register and its samples.
AC97_OUT = [(0xFFF0, [0x02 << 12, 0x0808 << 4] + [0x91230 + 0x1111 * i for i in range(9)]),
            (0xDFF0, [1 << 19 | 0x7C << 12, 0] + [0xA5A50 ^ 0x2222 * i for i in range(9)]),
            (0x9800, [0, 0, 0x1234 << 4, 0xEDCB << 4, 0, 0, 0, 0, 0, 0, 0xFFFFF]),
            (0x8001, [0x18 << 12, 0x0A0A << 4, 0xFFFFF])]
AC97_WIRE = AC97_OUT[:2] + [(0x9800, [0, 0, 0x1234 << 4, 0xEDCB << 4]), (0x8001, [0x18 << 12, 0x0A0A << 4])]
AC97_IN = [(0x9800, [0, 0, 0x5A5A << 4, 0x0F0F << 4]),
           (0xF800, [0x7C << 12, 0x414C << 4, 0x8001 << 4, 0x7FFE << 4]),
           (0x9E00, [0, 0, 0xA5A5 << 4, 0xC3C3 << 4, 0x13579, 0x2468A]),
           (0x8000, [])]


def maple(source, destination, command, data=b""):
    """A frame of the Maple bus without its checksum."""
    return bytes([len(data) // 4, source, destination, command]) + bytes(data)


# A controller in port A answers 0x20: the request for its state and its answer, with the buttons and the sticks.
MAPLE_REQUEST = maple(0x00, 0x20, 0x09, [0x00, 0x00, 0x00, 0x01])
MAPLE_ANSWER = maple(0x20, 0x00, 0x08, [0x00, 0x00, 0x00, 0x01, 0xFF, 0xF7, 0x00, 0x00, 0x80, 0x80, 0x7F, 0x81])
MAPLE_LONG = maple(0x20, 0x00, 0x05, bytes((i * 37 + 11) & 0xFF for i in range(112)))      # the longest that fits

# FlexRay: (frame ID, cycle, payload). The frame that the chip sends and the one that it gets.
FLEXRAY_OUT = (0x123, 7, bytes([0xDE, 0xAD, 0xBE, 0xEF, 0x00, 0xFF, 0x55, 0xAA]))
FLEXRAY_IN = (0x7FF, 63, bytes((i * 73 + 5) & 0xFF for i in range(32)))

# AUD: destination addresses that need 8, 1, 2, 4 and again 8 nibbles after the one before.
AUD_ADDRESSES = [0x0C001234, 0x0C001238, 0x0C0012F8, 0x0C00ABCD, 0xA0000000, 0xA0000002, 0x8C0FFF00]
