"""The judge of the devices of bus_family: cases in the form of verif/sigrok/cases.py, run by verif/sigrok/judge.py.

    verif/sigrok/sim_build/venv/bin/pip install crccheck          # once: the CRCs of the expected bytes
    verif/sigrok/sim_build/venv/bin/python -B examples/bus_family/sigrok_cases.py --bad

The expected lists come from the standards and from vectors.py, not from a run. PEC, CRC7 and CRC16 are computed by
crccheck, so what sigrok reads on the wire is also checked by a CRC that we did not write."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "verif/sigrok")]

from crccheck.crc import Crc7, Crc8Smbus, CrcXmodem    # noqa: E402

from cases import Case                                  # noqa: E402
import vectors                                          # noqa: E402

CASES = {}


def case(name, test, pins, decoders, annotations, kind, expected, bad_bit, step_ns=10, **kw):
    CASES["bus_" + name] = Case(name="bus_" + name, folder="examples/bus_family", test=r"protocol\.%s$" % test,
                                pins=pins, step_ns=step_ns, decoders=decoders, annotations=annotations, kind=kind,
                                expected=expected, bad_bit=bad_bit, **kw)


def flip(pin, clock, edge, length=2):
    return {"pin": pin, "clk": clock, "edge_start": edge, "edge_end": edge + length}


def gray(value):
    return value ^ value >> 1


# ---------------------------------------------------------------- NES gamepad
NAMES = (("A", "A"), ("B", "B"), ("Select", "Select"), ("Start", "Start"), ("Up", "North"), ("Down", "South"),
         ("Left", "West"), ("Right", "East"))
NES = [" + ".join(theirs for ours, theirs in NAMES if ours in held) or "No button is pressed" for held in vectors.NES]
for name, test, data in (("nes_pad", "nes_pad", 2), ("nes_pad_fast", "nes_pad_fast", 2),
                         ("nes_console", "nes_console", 3)):
    case(name, test, {"latch": 0, "clk": 1, "data": data},
         ["spi:clk=clk:miso=data:cs=latch:cpol=1:cpha=0", "nes_gamepad"], ["nes_gamepad"], "i2s", {"events": NES},
         flip("data", "clk", 40))

# ---------------------------------------------------------------- SSI, as 26 bits: a 1 and the Gray code
SSI = ["%07X" % (1 << 25 | gray(position)) for position in vectors.SSI]
for name, test, clock, data in (("ssi_encoder", "ssi_encoder", 0, 1), ("ssi_reader", "ssi_reader", 1, 3)):
    case(name, test, {"clk": clock, "data": data}, ["spi:clk=clk:miso=data:cpol=1:cpha=0:wordsize=26"],
         ["spi=miso-data"], "i2s", {"events": SSI}, flip("data", "clk", 80))
case("ssi_encoder_13", "ssi_encoder_13_slow", {"clk": 0, "data": 1},
     ["spi:clk=clk:miso=data:cpol=1:cpha=0:wordsize=14"], ["spi=miso-data"], "i2s",
     {"events": ["%04X" % (1 << 13 | gray(position)) for position in vectors.SSI_13]}, flip("data", "clk", 40))


# ---------------------------------------------------------------- AD7920
def volts(code):
    return "%.6fV" % (code / 4095 * 3.3)


def conversions(codes):
    return [text for code in codes for text in ("Normal Mode", "Complete conversion", volts(code))]


for name in ("adc", "adc_fast"):
    case(name, name, {"cs": 0, "sclk": 1, "data": 2},
         ["spi:clk=sclk:miso=data:cs=cs:cpol=1:cpha=0", "ad79x0:vref=3.3"], ["ad79x0"], "i2s",
         {"events": conversions([0, 0] + vectors.ADC[:-1])}, flip("data", "sclk", 76))
case("adc_reader", "adc_reader", {"cs": 0, "sclk": 1, "data": 3},
     ["spi:clk=sclk:miso=data:cs=cs:cpol=1:cpha=0", "ad79x0:vref=3.3"], ["ad79x0"], "i2s",
     {"events": conversions([0x5A5] + vectors.ADC)}, flip("data", "sclk", 76))     # the first one wakes it up

# ---------------------------------------------------------------- MAX7219
REGISTER = {15: lambda v: "Display test: %s" % ("on" if v else "off"), 9: lambda v: "Decode: 0b{:08b}".format(v),
            10: lambda v: "Intensity: %s" % v, 11: lambda v: "Scan limit: %d" % (v + 1),
            12: lambda v: "Shutdown: %s" % ("off" if v else "on")}
MAX7219 = [REGISTER[r](v) if r in REGISTER else "Digit %d: %02X" % (r, v) for r, v in vectors.MAX7219]
for name, test in (("max7219", "display"), ("max7219_fast", "display_fast"), ("max7219_driver", "display_driver")):
    case(name, test, {"load": 0, "clk": 1, "din": 2}, ["spi:clk=clk:mosi=din:cs=load", "max7219"], ["max7219"], "i2s",
         {"events": MAX7219}, flip("din", "clk", 62))


# ---------------------------------------------------------------- SD card
def r1(value):
    return "R1: 0x%02x" % value


def command(index, argument, name, text, prefix="CMD"):
    return "%s%d (%s): %s" % (prefix, index, name, text)


def frame(index, argument):
    data = bytes([0x40 | index]) + argument.to_bytes(4, "big")
    return [*data, Crc7.calc(data) << 1 | 1]


def other(index, argument):
    return "CMD%d: %s" % (index, " ".join("%02x" % byte for byte in frame(index, argument)))


def block(data):
    return "Block data: %s" % list(data)


SD_APP = [command(55, 0, "APP_CMD", "Next command is an application-specific command")]
SD_COND = command(41, 1 << 30, "SD_SEND_OP_COND", "Send HCS info and activate the card init process", "ACMD")
SD_IDLE = [command(0, 0, "GO_IDLE_STATE", "Reset the SD card"), r1(1), other(8, 0x1AA), r1(1)]
SD_CRC_ON = [command(59, 1, "CRC_ON_OFF", "Turn the SD card CRC option on"), r1(1)]     # only our host asks for it
SD_READY = []
for state in (1, 1, 0):
    SD_READY += SD_APP + [r1(1), SD_COND, r1(state)]
SD_READY += [other(58, 0), r1(0)]
SD_READ = [command(17, 0, "READ_SINGLE_BLOCK", "Read a block from address 0x0000"), r1(0), "Start Block",
           block(vectors.BLOCK0), "CRC"]
SD_WRITE = [command(24, 1, "WRITE_BLOCK", "Write a block to address 0x0001"), r1(0), "Start Block",
            block(vectors.BLOCK1), "Data Response", "Card is busy"]
SD_DECODERS = ["spi:clk=sck:mosi=mosi:miso=miso:cs=cs", "sdcard_spi"]
SD_CLASSES = ["sdcard_spi=cmd0:cmd8:cmd13:cmd55:cmd58:cmd59:cmd17:cmd24:acmd41:r1"]
SD_PINS = {"cs": 0, "sck": 1, "mosi": 2, "miso": 3}
SD_STATUS = [other(13, 0), r1(0)]                       # our host asks after a write; R2 has one more byte
for role, start, end in (("card", SD_IDLE + SD_READY, []), ("host", SD_IDLE + SD_CRC_ON + SD_READY, SD_STATUS)):
    case("sd_%s_read" % role, "sd_%s_read" % role, SD_PINS, SD_DECODERS, SD_CLASSES, "i2s",
         {"events": start + SD_READ}, flip("miso", "sck", 5000, 6))
    case("sd_%s_write" % role, "sd_%s_write" % role, SD_PINS, SD_DECODERS, SD_CLASSES, "i2s",
         {"events": start + SD_WRITE + end}, flip("mosi", "sck", 5000, 6))


def sd_bytes(last):
    """Every byte of both wires while the card of the chip is selected, as the SD specification says them."""
    mosi, miso = [], []

    def exchange(out, back):
        assert len(out) == len(back)
        mosi.extend(out)
        miso.extend(back)

    def short(index, argument, answer, rest=()):
        exchange([0xFF, *frame(index, argument), *[0xFF] * (3 + len(rest))], [0xFF] * 8 + [answer, *rest, 0xFF])

    def packet(data):
        return [*data, *CrcXmodem.calc(data).to_bytes(2, "big")]

    short(0, 0, 1)
    short(8, 0x1AA, 1, [0, 0, 1, 0xAA])
    for state in (1, 1, 0):
        short(55, 0, 1)
        short(41, 1 << 30, state)
    short(58, 0, 0, [0xC0, 0xFF, 0x80, 0])
    if last == "read":
        exchange([0xFF, *frame(17, 0), *[0xFF] * 519], [0xFF] * 8 + [0, 0xFF, 0xFE, *packet(vectors.BLOCK0), 0xFF])
    else:
        exchange([0xFF, *frame(24, 1), 0xFF, 0xFF, 0xFF, 0xFE, *packet(vectors.BLOCK1), *[0xFF] * 4],
                 [0xFF] * 8 + [0] + [0xFF] * 516 + [0xE5, 0, 0, 0xFF])
    return {"mosi": mosi, "miso": miso}


# The same two tests, byte by byte: the CRC16 on the wire and the data response, which sdcard_spi does not print.
for last, wire in (("read", "miso"), ("write", "mosi")):
    case("sd_card_%s_bytes" % last, "sd_card_%s" % last, SD_PINS, ["spi:clk=sck:mosi=mosi:miso=miso:cs=cs"],
         ["spi=mosi-data:miso-data"], "spi", sd_bytes(last), flip(wire, "sck", 5000, 6))


# ---------------------------------------------------------------- EDID
I2C = ["i2c:sda=sda:scl=scl"]
I2C_ALL = ["i2c=start:repeat-start:stop:address-write:address-read:data-write:data-read:ack:nack:warning"]
I2C_PINS = {"sda": 0, "scl": 1}


def written(address, *data, refused=False):
    out = ["Start", "Address write: %02X" % address, "Write", "ACK"]
    for i, byte in enumerate(data):
        out += ["Data write: %02X" % byte, "NACK" if refused and i == len(data) - 1 else "ACK"]
    return out


def then_read(address, data):
    out = ["Start repeat", "Address read: %02X" % address, "Read", "ACK"]
    for i, byte in enumerate(data):
        out += ["Data read: %02X" % byte, "NACK" if i == len(data) - 1 else "ACK"]
    return out + ["Stop"]


def edid():
    maker = ((ord("Q") - 64) << 10 | (ord("R") - 64) << 5 | ord("T") - 64).to_bytes(2, "big")
    head = bytes([0, 255, 255, 255, 255, 255, 255, 0]) + maker
    head += (0x2027).to_bytes(2, "little") + (0x00C0FFEE).to_bytes(4, "little")
    head += bytes([1, 2027 - 1990, 1, 3, 0x80, 34, 19, 120, 0x0A]) + bytes.fromhex("ee91a3544c99260f5054")
    head += bytes([0x21, 0x08, 0x00] + [1] * 16)
    timing = bytes([0x64, 0x19, 0x00, 0x40, 0x41, 0x00, 0x26, 0x30, 24, 136, 0x36, 0x00, 340 & 255, 190, 0x10, 0, 0,
                    0x18])

    def text(tag, value):
        return bytes([0, 0, 0, tag, 0]) + (value + b"\n").ljust(13)[:13]

    body = head + timing + text(0xFC, b"Quartet")
    body += bytes([0, 0, 0, 0xFD, 0, 50, 75, 30, 83, 17, 0, 10]) + b" " * 6 + text(0xFF, b"0000001") + b"\0"
    return body + bytes([-sum(body) & 0xFF])


EDID = edid()
assert len(EDID) == 128 and sum(EDID) % 256 == 0
EDID_READ = written(0x50, 0) + then_read(0x50, EDID)
FLAGS = ["Flag", "Flag (reserved)"]                     # the decoder names these parts of each text descriptor
EDID_FIELDS = [
    "Header pattern", "QRT", "Product 0x2027", "Serial 12648430", "Manufactured week 1, 2027", "Version 1",
    "Revision 3", "Video input: VESA DFP 1.", "Physical size: 34x19cm", "Gamma: 2.20", "Display type: RGB color",
    "Generalized timing formula: not supported",
    # The colours of sRGB. Green is 0.300, 0.600 in the block: the decoder drops its two low bits.
    "Chromacity red: X 0.640, Y 0.330", "Chromacity green: X 0.297, Y 0.598", "Chromacity blue: X 0.150, Y 0.060",
    "Chromacity white: X 0.312, Y 0.328",
    "Supported established modes: 640x480@60Hz, 800x600@60Hz, 1024x768@60Hz",
    "Pixel clock: 65.00 MHz", "Horizontal active: 1024, blanking: 320", "Vertical active: 768, blanking: 38",
    "Horizontal sync offset: 24, pulse width: 136, Vertical sync offset: 3, pulse width: 6",
    "Physical size: 340x190mm", "Horizontal border: 0 pixels", "Vertical border: 0 lines",
    "Flags: sync type digital separate (Vsync polarity negative, Hsync polarity negative)",
    *FLAGS, "Tag: FC", "Flag", "Quartet",
    *FLAGS, "Tag: FD", "Flag", "Minimum vertical rate: 50Hz", "Maximum vertical rate: 75Hz",
    "Minimum horizontal rate: 30kHz", "Maximum horizontal rate: 83kHz", "Maximum pixel clock: 170MHz",
    "Secondary timing formula unsupported", "Padding",
    *FLAGS, "Tag: FF", "Flag", "0000001",
    "Extensions present: 0", "Checksum: %d (OK)" % EDID[127]]
for name, test in (("edid_monitor", "edid_monitor"), ("edid_reader", "edid_reader")):
    case(name, test, I2C_PINS, I2C, I2C_ALL, "i2c", {"events": EDID_READ}, flip("sda", "scl", 500), step_ns=50,
         error_tids=("Warnings",))
    case(name + "_fields", test, I2C_PINS, I2C + ["edid"], ["edid=fields"], "i2c", {"events": EDID_FIELDS},
         flip("sda", "scl", 500), step_ns=50)
case("edid_monitor_fast", "edid_monitor_fast", I2C_PINS, I2C, I2C_ALL, "i2c", {"events": EDID_READ},
     flip("sda", "scl", 500), error_tids=("Warnings",))

# ---------------------------------------------------------------- MCP23008
MCP = ["i2c:sda=sda:scl=scl", "mcp230xx:type=MCP23008"]
EXPANDER = ["Write IODIR: 0F", "Write OLAT: 20", "Write GPIO: 10", "Read GPIO: 15", "Read OLAT: 10"]
for name, test, events in (("mcp23008", "port_expander", EXPANDER),
                           ("mcp23008_fast", "port_expander_fast", EXPANDER),
                           ("mcp23008_driver", "port_driver", ["Write IODIR: 0F", "Write OLAT: 20", "Read GPIO: 15"])):
    case(name, test, I2C_PINS, MCP, ["mcp230xx"], "i2c", {"events": events}, flip("sda", "scl", 47), step_ns=50)


# ---------------------------------------------------------------- SMBus with PEC
def write_word(address, command_, value, wrong=0):
    data = [command_, value & 255, value >> 8]
    code = Crc8Smbus.calc(bytes([address << 1, *data])) ^ wrong
    return written(address, *data, code, refused=bool(wrong)) + ["Stop"]


def read_word(address, command_, value):
    data = [value & 255, value >> 8]
    code = Crc8Smbus.calc(bytes([address << 1, command_, address << 1 | 1, *data]))
    return written(address, command_) + then_read(address, data + [code])


ADDRESS = vectors.SMBUS_ADDRESS
SMBUS_DEVICE = (read_word(ADDRESS, *vectors.SMBUS_WORDS[0]) + read_word(ADDRESS, *vectors.SMBUS_WORDS[1])
                + write_word(ADDRESS, 0x08, 0x1234) + read_word(ADDRESS, 0x08, 0x1234)
                + write_word(ADDRESS, 0x08, 0xFFFF, wrong=0x10))
SMBUS_CONTROLLER = read_word(ADDRESS, 0x09, 0x2EE0) + write_word(ADDRESS, 0x20, 0x1234)
for name, test, events in (("smbus_device", "smbus_device", SMBUS_DEVICE),
                           ("smbus_controller", "smbus_controller", SMBUS_CONTROLLER)):
    case(name, test, I2C_PINS, I2C, I2C_ALL, "i2c", {"events": events}, flip("sda", "scl", 40),
         step_ns=50, error_tids=("Warnings",))


if __name__ == "__main__":
    import judge

    judge.CASES.clear()
    judge.CASES.update(CASES)
    if all(argument.startswith("-") for argument in sys.argv[1:]):
        sys.argv.append("--all")
    raise SystemExit(judge.main())
