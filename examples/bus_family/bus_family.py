"""Devices on a clock and data wires. For each one a class for the chip as the device and one for the chip as the
controller of the bus: add(board, ...) puts it on the chip, an object of it is the code of the host computer.

The controllers have no program of their own: they are examples/spi and examples/i2c with other settings."""
import binascii
import importlib.util
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent


def _example(name):
    spec = importlib.util.spec_from_file_location("example_" + name, HERE.parent / name / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


spi = _example("spi")
i2c = _example("i2c")


def _read_pin(name):
    return 15 if name is None else isa.READ_PINS.index(name)


# ---------------------------------------------------------------- shift registers: shift.s and shift.v
class ShiftDevice:
    """One thread and one line unit. Subclasses give the settings."""
    PINS = {}                   # clk, sel, din, dout
    BITS = 16                   # bits of a word on the wire, up to 32
    FALL = False                # the next bit goes out at a fall of the clock, else at a rise
    FILL = 0                    # level after the word
    RECEIVE = False
    ENABLE = "always"           # "neighbour": the data wire is free outside a word
    VALUE, SLOTS = 8, (8, 10)

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)
        self._slot = 0

    @classmethod
    def _add(cls, board, *, cluster=0, thread=0, group=0, pins=None, bits=None, quiet_us=None, value=0):
        pins = {**cls.PINS, **(pins or {})}
        bits, unit, page = bits or cls.BITS, thread // 2, isa.data_address(thread)
        second = bits // 2 if bits > 16 else 0
        first = bits - second
        tag = (1 if cls.FALL else 0) | (4 if cls.FILL else 0)
        txc = first - 1 | tag << isa.TXC_TAG_SHIFT | (isa.TXC_MORE if second else 0)
        data = {0: 0 if quiet_us is None else 1, 1: txc,
                2: second - 1 | tag << isa.TXC_TAG_SHIFT if second else 0,
                3: 0 if quiet_us is None else round(quiet_us * 60), 4: txc | 4 << isa.TXC_TAG_SHIFT,
                5: page + cls.SLOTS[0], 6: 0, 7: 0, 8: value >> second, 9: value & (1 << second) - 1}
        data.update({16 + i: 0 for i in range(16)})
        program = assemble_file(HERE / "shift.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        ctrl = isa.CTRL_TXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN
        if cls.RECEIVE:
            ctrl |= isa.CTRL_RXEN | 15 << isa.CTRL_RXNB_SHIFT
        psel = (_read_pin(pins["clk"]) | _read_pin(pins.get("sel")) << 4 | _read_pin(pins.get("din")) << 8 | 0xF000)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=txc | (4 if cls.FILL else 0) << 4, div=1,
                        psel=psel, fabric=str(HERE / "shift.v"))
        if pins.get("dout"):
            board.pin(pins["dout"], group=group, cluster=cluster, line=(unit, 0), enable=cls.ENABLE)
        return program

    def _put(self, value, bits=None):
        """The word that the next frames send, as one value however many bits."""
        bits = bits or self.BITS
        second = bits // 2 if bits > 16 else 0
        self._slot ^= 1
        address = self.page + self.SLOTS[self._slot]
        self.link.write(self.cluster, address, [value >> second & 0xFFFF, value & (1 << second) - 1])
        self.link.write(self.cluster, self.page + 5, address)

    def frames(self):
        """Words that have ended since the load, modulo 65536."""
        return self.link.read_word(self.cluster, self.page + 6)


class NesGamepad(ShiftDevice):
    """The chip is the controller of a NES: a 4021 shift register. Latch high loads, each rise of CLK shifts, a
    pressed button is a 0, and after the eighth the line stays low, as in the original."""
    PINS = {"clk": "uio1", "sel": "uio0", "din": None, "dout": "uio3"}
    BITS = 8
    BUTTONS = ("A", "B", "Select", "Start", "Up", "Down", "Left", "Right")

    @classmethod
    def add(cls, board, **kw):
        return cls._add(board, value=0xFF, **kw)

    def press(self, *buttons):
        """The buttons that are held down from now on."""
        if not set(buttons) <= set(self.BUTTONS):
            raise ValueError("buttons are %s" % ", ".join(self.BUTTONS))
        self._put(sum(0x80 >> i for i, name in enumerate(self.BUTTONS) if name not in buttons))


def gray(value):
    return value ^ value >> 1


def from_gray(value):
    for shift in (16, 8, 4, 2, 1):
        value ^= value >> shift
    return value


class SsiEncoder(ShiftDevice):
    """The chip is an absolute encoder with SSI: Gray code, most significant bit first, CLK and DATA idle high, and
    a monoflop. bits: 8 to 31. The clock of the controller: up to 1 MHz."""
    PINS = {"clk": "uio1", "dout": "uio3"}
    FILL = 0
    MONOFLOP_US = 20

    def __init__(self, link, *, bits=25, **kw):
        super().__init__(link, **kw)
        self.bits = bits

    @classmethod
    def add(cls, board, *, bits=25, monoflop_us=None, position=0, **kw):
        if not 8 <= bits <= 31:
            raise ValueError("8 to 31 bits")
        return cls._add(board, bits=bits + 1, quiet_us=monoflop_us or cls.MONOFLOP_US,
                        value=1 << bits | gray(position), **kw)

    def set_position(self, position):
        """The position that the next frame sends."""
        if not 0 <= position < 1 << self.bits:
            raise ValueError("a position of %d bits" % self.bits)
        self._put(1 << self.bits | gray(position), self.bits + 1)


class Ad7920(ShiftDevice):
    """The chip is a 12-bit converter AD7920: 16 clocks under /CS, four zeros and the code. SCLK idles high."""
    PINS = {"clk": "uio1", "sel": "uio0", "din": None, "dout": "uio3"}
    FALL, ENABLE = True, "neighbour"

    @classmethod
    def add(cls, board, **kw):
        return cls._add(board, **kw)

    def set(self, code):
        """The result of the next conversions, 0 to 4095."""
        if not 0 <= code <= 0xFFF:
            raise ValueError("12 bits")
        self._put(code)


class Max7219(ShiftDevice):
    """The chip is a display driver MAX7219: it takes the last 16 bits before LOAD rises and keeps the registers.
    No DOUT, so it is the last one of a chain."""
    PINS = {"clk": "uio1", "sel": "uio0", "din": "uio2", "dout": None}
    FALL, RECEIVE = True, True
    DECODE, INTENSITY, SCAN_LIMIT, SHUTDOWN, TEST = 9, 10, 11, 12, 15

    @classmethod
    def add(cls, board, **kw):
        return cls._add(board, **kw)

    def registers(self):
        """The 16 registers; 1 to 8 are the digits."""
        return [word & 0xFF for word in self.link.read(self.cluster, self.page + 16, 16)]


# ---------------------------------------------------------------- their controllers: examples/spi
class SpiRole:
    """A controller of one of the devices: examples/spi with its settings. add() takes the rate in Hz."""
    PINS, MODE, WIDTH, HZ = {}, 0, 8, 1e6

    def __init__(self, link, *, cluster=0, thread=0, **kw):
        self.spi = spi.Spi(link, cluster=cluster, thread=thread, mode=self.MODE, width=kw.get("width", self.WIDTH))

    @classmethod
    def add(cls, board, *, thread=0, hz=None, pins=None, width=None, **kw):
        return spi.add(board, threads=thread, pins={**cls.PINS, **(pins or {})}, mode=cls.MODE,
                       width=width or cls.WIDTH, div=max(2, round(60e6 / (hz or cls.HZ))), **kw)


class NesConsole(SpiRole):
    """The chip is the console. LATCH is the select of the SPI controller: high between two reads."""
    PINS, MODE, HZ = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "uio3"}, 2, 83_000

    def read(self):
        """The set of buttons that are held down."""
        value = self.spi.transfer([0])[0]
        return {name for i, name in enumerate(NesGamepad.BUTTONS) if not value & 0x80 >> i}


class SsiReader(SpiRole):
    """The chip reads an SSI encoder: bits + 1 clocks. The monoflop of the encoder passes between two calls."""
    PINS, MODE, HZ = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "uio3"}, 2, 500_000

    def __init__(self, link, *, bits=25, **kw):
        super().__init__(link, width=bits + 1, **kw)
        self.bits = bits

    @classmethod
    def add(cls, board, *, bits=25, **kw):
        return super().add(board, width=bits + 1, **kw)

    def read(self):
        return from_gray(self.spi.transfer([0])[0] & (1 << self.bits) - 1)


class Ad7920Reader(SpiRole):
    PINS, MODE, WIDTH, HZ = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "uio3"}, 2, 16, 2e6

    def read(self):
        return self.spi.transfer([0])[0] >> 1 & 0xFFF      # sampled after each fall: one bit late


class Max7219Driver(SpiRole):
    PINS, MODE, WIDTH, HZ = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "ui3"}, 0, 16, 1e6

    def write(self, register, value):
        self.spi.transfer([(register & 15) << 8 | value & 0xFF])

    def start(self, intensity=8, digits=8, decode=0xFF):
        for register, value in ((Max7219.TEST, 0), (Max7219.DECODE, decode), (Max7219.INTENSITY, intensity),
                                (Max7219.SCAN_LIMIT, digits - 1), (Max7219.SHUTDOWN, 1)):
            self.write(register, value)


# ---------------------------------------------------------------- SD card in SPI mode
BLOCK_WORDS = 257
BUFFERS = (0x0F0, 0x1F1, 0x2F2)
SD_PINS = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "uio3"}


def block_words(data):
    """The 257 words of a block: 512 bytes and their CRC16, first byte high."""
    if len(data) != 512:
        raise ValueError("a block has 512 bytes")
    packet = bytes(data) + binascii.crc_hqx(bytes(data), 0).to_bytes(2, "big")
    return [packet[i] << 8 | packet[i + 1] for i in range(0, len(packet), 2)]


class SdCard:
    """The chip is a card of two blocks (SDHC addressing: the argument of CMD17 and CMD24 is the block). It takes the
    data memory of its cluster. SCK up to 2 MHz."""

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @staticmethod
    def add(board, *, cluster=0, thread=0, group=0, pins=None, busy_answers=2, blocks=(bytes(512), bytes(512))):
        """busy_answers: how often ACMD41 says that the card is not ready yet."""
        pins, unit = {**SD_PINS, **(pins or {})}, thread // 2
        data = {2: busy_answers, 3: busy_answers, 4: 2, 5: BUFFERS[0], 6: BUFFERS[1], 7: BUFFERS[2],
                8: 0xC0, 9: 0xFF, 10: 0x80, 11: 0x00, 12: 0, 13: 0, 14: 0}
        program = assemble_file(HERE / "sdcard.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        for address, content in zip(BUFFERS, (*blocks, bytes(512))):
            board.memory(address, block_words(content), group=group, cluster=cluster)
        ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN
                | 7 << isa.CTRL_RXNB_SHIFT)
        psel = _read_pin(pins["sck"]) | _read_pin(pins["cs"]) << 4 | _read_pin(pins["mosi"]) << 8 | 0xF000
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=0x17, div=1, psel=psel,
                        fabric=str(HERE / "shift.v"))
        board.pin(pins["miso"], group=group, cluster=cluster, line=(unit, 0), enable="neighbour")
        return program

    def _address(self, block):
        if block not in (0, 1):
            raise ValueError("this card has blocks 0 and 1")
        return self.link.read_word(self.cluster, self.page + 5 + block)

    def write(self, block, data):
        self.link.write(self.cluster, self._address(block), block_words(data))

    def read(self, block):
        words = self.link.read(self.cluster, self._address(block), 256)
        return b"".join(word.to_bytes(2, "big") for word in words)

    def counts(self):
        """(blocks read, blocks written, blocks refused for their CRC, which needs CMD59)"""
        return tuple(self.link.read(self.cluster, self.page + 12, 3))


class SdError(Exception):
    pass


def crc7(data):
    crc = 0
    for byte in data:
        for bit in range(7, -1, -1):
            crc = (crc << 1 ^ (0x09 if (crc >> 6 ^ byte >> bit) & 1 else 0)) & 0x7F
    return crc


class SdHost(SpiRole):
    """The chip reads and writes a card: examples/spi, and the protocol is here in the computer."""
    PINS, MODE, HZ = SD_PINS, 0, 400_000

    def __init__(self, link, *, cluster=0, thread=0, pins=None, group=0):
        super().__init__(link, cluster=cluster, thread=thread)
        self.link = link
        cs = {**SD_PINS, **(pins or {})}["cs"]
        self._pin = isa.CHIP_PIN0 + isa.DRIVE_PINS.index(cs)
        self._word = group | cluster << isa.PIN_CLUSTER_SHIFT | isa.PIN_LEVEL | isa.PIN_ENABLE

    def _bytes(self, data, last=False):
        return self.spi.transfer(list(data), hold_cs=not last)

    def power_up(self):
        """80 clocks with CS high, which the card needs: the pin is inverted for this one transfer."""
        self.link.write(isa.CHIP, self._pin, self._word | 1 << isa.PIN_INVERT_SHIFT)
        self._bytes([0xFF] * 10, last=True)
        self.link.write(isa.CHIP, self._pin, self._word)

    def command(self, index, argument=0):
        """Sends a command and returns R1. The selection stays."""
        frame = bytes([0x40 | index]) + argument.to_bytes(4, "big")
        self._bytes([0xFF, *frame, crc7(frame) << 1 | 1])
        for _ in range(9):
            answer = self._bytes([0xFF])[0]
            if not answer & 0x80:
                return answer
        raise SdError("no answer to CMD%d" % index)

    def _done(self):
        self._bytes([0xFF], last=True)

    def _simple(self, index, argument=0, extra=0):
        answer = self.command(index, argument)
        rest = bytes(self._bytes([0xFF] * extra)) if extra else b""
        self._done()
        return answer, rest

    def init(self, tries=100):
        """The usual start of a card of version 2, with CMD59: without it a card checks no CRC. Returns the OCR."""
        self.power_up()
        if self._simple(0)[0] != 1:
            raise SdError("the card does not go idle")
        answer, echo = self._simple(8, 0x1AA, extra=4)
        if answer != 1 or echo[2:] != b"\x01\xaa":
            raise SdError("CMD8: %02x %s" % (answer, echo.hex()))
        if self._simple(59, 1)[0] != 1:
            raise SdError("the card does not take CMD59")
        for _ in range(tries):
            self._simple(55)
            if self._simple(41, 1 << 30)[0] == 0:
                return self._simple(58, extra=4)[1]
        raise SdError("the card does not get ready")

    def _until(self, wanted, tries=4000):
        for _ in range(tries):
            value = self._bytes([0xFF])[0]
            if wanted(value):
                return value
        raise SdError("the card does not answer")

    def read_block(self, block):
        answer = self.command(17, block)
        if answer:
            self._done()
            raise SdError("CMD17: R1 = %02x" % answer)
        if self._until(lambda v: v != 0xFF) != 0xFE:
            self._done()
            raise SdError("no start token")
        packet = bytes(self._bytes([0xFF] * 514))
        self._done()
        if binascii.crc_hqx(packet, 0):
            raise SdError("the CRC of the block is wrong")
        return packet[:512]

    def write_block(self, block, data, crc=None):
        """crc: another value than the right one, to try the card."""
        if len(data) != 512:
            raise ValueError("a block has 512 bytes")
        answer = self.command(24, block)
        if answer:
            self._done()
            raise SdError("CMD24: R1 = %02x" % answer)
        crc = binascii.crc_hqx(bytes(data), 0) if crc is None else crc
        self._bytes([0xFF, 0xFE, *data, *crc.to_bytes(2, "big")])
        response = self._bytes([0xFF])[0] & 0x1F
        if response == 0x05:
            self._until(lambda v: v != 0)
        self._done()
        if response != 0x05:
            raise SdError("data response %02x" % response)


# ---------------------------------------------------------------- I2C: examples/i2c
def edid_block(vendor="QRT", product=0x2027, serial=0x00C0FFEE, week=1, year=2027, size_cm=(34, 19),
               name="Quartet", text="0000001"):
    """128 bytes of EDID 1.3: one preferred mode of 1024x768 at 60 Hz, and the checksum."""
    maker = 0
    for letter in vendor:
        maker = maker << 5 | ord(letter) - 64
    block = bytearray([0, 255, 255, 255, 255, 255, 255, 0])
    block += maker.to_bytes(2, "big") + product.to_bytes(2, "little") + serial.to_bytes(4, "little")
    block += bytes([week, year - 1990, 1, 3, 0x80, *size_cm, 120, 0x0A])
    block += bytes.fromhex("ee91a3544c99260f5054")                  # the colours of sRGB
    block += bytes([0x21, 0x08, 0x00]) + bytes([1, 1] * 8)
    width, height = size_cm[0] * 10, size_cm[1] * 10
    block += (6500).to_bytes(2, "little") + bytes([0x00, 0x40, 0x41, 0x00, 0x26, 0x30, 24, 136, 0x36, 0x00,
                                                   width & 255, height & 255, width >> 8 << 4 | height >> 8,
                                                   0, 0, 0x18])

    def descriptor(tag, content):
        return bytes([0, 0, 0, tag, 0]) + content

    def string(tag, value):
        return descriptor(tag, (value.encode() + b"\n").ljust(13)[:13])

    block += string(0xFC, name)
    block += descriptor(0xFD, bytes([50, 75, 30, 83, 17, 0, 10]) + b" " * 6)
    block += string(0xFF, text)
    block += bytes([0])
    block.append(-sum(block) & 0xFF)
    return bytes(block)


class EdidMonitor:
    """The chip is the EDID memory of a monitor, at address 0x50: examples/i2c target.s with 128 bytes in it.
    Unlike the real one, a controller can write it."""
    PINS = ("uio0", "uio1")             # SDA, SCL

    @staticmethod
    def add(board, *, block=None, pins=None, **kw):
        return i2c.add(board, role="target", address=0x50, registers=block or edid_block(),
                       pins=pins or EdidMonitor.PINS, speed=100_000, **kw)


class EdidReader:
    """The chip reads the EDID of a monitor over DDC."""
    PINS = ("uio0", "uio1")

    def __init__(self, link, *, thread=0, cluster=0):
        self.bus = i2c.I2cController(link, thread=thread, cluster=cluster)

    @staticmethod
    def add(board, *, pins=None, speed=100_000, **kw):
        return i2c.add(board, role="controller", speed=speed, pins=pins or EdidReader.PINS, **kw)

    def read(self):
        block = self.bus.transfer(0x50, b"\0", read=128)
        if block[:8] != bytes([0, 255, 255, 255, 255, 255, 255, 0]) or sum(block) & 0xFF:
            raise ValueError("not an EDID, or its checksum is wrong")
        return block


IODIR, IPOL, GPIO, OLAT = 0, 1, 9, 10


class Mcp23008:
    """The chip is the port expander MCP23008: target.s for the registers, port.s for six pins, GP0 to GP5 on uio0
    to uio5. No interrupts, no pull-ups, and the address goes on past register 10."""
    PINS = ("uio6", "uio7")             # SDA, SCL

    def __init__(self, link, *, thread=0, cluster=0):
        self.registers_of = i2c.I2cSensor(link, thread=thread, cluster=cluster)

    @staticmethod
    def add(board, *, address=0x20, thread=0, port_thread=2, group=0, cluster=0):
        i2c.add(board, role="target", address=address, registers=bytes([0xFF]) + bytes(10), pins=Mcp23008.PINS,
                speed=400_000, threads=(thread,), group=group, cluster=cluster)
        program = assemble_file(HERE / "port.s")
        board.thread(port_thread, program, data={0: isa.data_address(thread) + i2c.REGISTERS}, group=group,
                     cluster=cluster, drives=["uio%d" % i for i in range(6)])

    def registers(self):
        return self.registers_of.read(0, 11)


class Mcp23008Driver:
    """The chip drives a port expander."""
    PINS = ("uio6", "uio7")

    def __init__(self, link, *, address=0x20, thread=0, cluster=0):
        self.bus, self.address = i2c.I2cController(link, thread=thread, cluster=cluster), address

    @staticmethod
    def add(board, *, speed=100_000, **kw):
        return i2c.add(board, role="controller", speed=speed, pins=Mcp23008Driver.PINS, **kw)

    def write_register(self, register, value):
        self.bus.transfer(self.address, bytes([register, value]))

    def read_register(self, register):
        return self.bus.transfer(self.address, bytes([register]), read=1)[0]

    def direction(self, inputs):
        """A 1 in inputs makes the pin an input."""
        self.write_register(IODIR, inputs)

    def write(self, value):
        self.write_register(OLAT, value)

    def read(self):
        return self.read_register(GPIO)


# ---------------------------------------------------------------- SMBus with PEC
def pec(message):
    """The packet error code of SMBus: CRC-8, x^8 + x^2 + x + 1."""
    crc = 0
    for byte in message:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ (0x07 if crc & 0x80 else 0)) & 0xFF
    return crc


class SmbusDevice:
    """The chip is an SMBus device with PEC: 128 commands, each a word. smbus.s, up to 100 kHz."""
    PINS = ("uio0", "uio1")             # SDA, SCL

    def __init__(self, link, *, thread=0, cluster=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @staticmethod
    def add(board, *, address=0x0B, thread=0, group=0, cluster=0, pins=None, words=()):
        sda, scl = pins or SmbusDevice.PINS
        program = assemble_file(HERE / "smbus.s", pins={"SDA": sda, "SCL": scl})
        data = {0: address << 1, 1: 0, 2: 0}
        data.update({128 + i: dict(words).get(i, 0) for i in range(128)})
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        for name in (sda, scl):
            board.pin(name, group=group, cluster=cluster, enable="opendrain")
        return program

    def set(self, command, value):
        self.link.write(self.cluster, self.page + 128 + (command & 127), value & 0xFFFF)

    def get(self, command):
        return self.link.read_word(self.cluster, self.page + 128 + (command & 127))

    def counts(self):
        """(words written, writes refused for their PEC)"""
        return tuple(self.link.read(self.cluster, self.page + 1, 2))


class PecError(Exception):
    pass


class SmbusController:
    """The chip talks to an SMBus device with PEC: examples/i2c, and the PEC is computed here."""
    PINS = ("uio0", "uio1")

    def __init__(self, link, *, thread=0, cluster=0):
        self.bus = i2c.I2cController(link, thread=thread, cluster=cluster)

    @staticmethod
    def add(board, *, speed=100_000, pins=None, **kw):
        return i2c.add(board, role="controller", speed=speed, pins=pins or SmbusController.PINS, **kw)

    def write_word(self, address, command, value, code=None):
        """code: another PEC than the right one, to try the device. A refused PEC raises examples/i2c's Nack."""
        message = bytes([command, value & 0xFF, value >> 8])
        code = pec(bytes([address << 1]) + message) if code is None else code
        self.bus.transfer(address, message + bytes([code]))

    def read_word(self, address, command):
        answer = self.bus.transfer(address, bytes([command]), read=3)
        if pec(bytes([address << 1, command, address << 1 | 1]) + answer[:2]) != answer[2]:
            raise PecError("PEC of command 0x%02x" % command)
        return answer[0] | answer[1] << 8
