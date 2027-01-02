"""Protocols with data and a clock, second part. For each one a class for the chip as the device and one for the chip
as the controller of the bus: add(board, ...) puts it on the chip, an object of it is the code of the host computer.

The controllers of Microwire, TLC5620, ST7735 and SDA2506 are examples/spi with other settings, the last one with an
eFPGA of its own."""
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


def _read_pin(name):
    return 15 if name is None else isa.READ_PINS.index(name)


def _psel(*pins):
    """PSEL: the inputs 0 to 3 of the eFPGA, None is a constant 0."""
    return sum(_read_pin(name) << 4 * i for i, name in enumerate((*pins, None, None, None)[:4]))


def _pin_write(link, name, level, *, group=0, cluster=0):
    """The host moves a pin that no program moves: a write of its word of the pin matrix."""
    word = group | cluster << isa.PIN_CLUSTER_SHIFT | isa.PIN_ENABLE | (isa.PIN_LEVEL if level else 0)
    link.write(isa.CHIP, isa.CHIP_PIN0 + isa.DRIVE_PINS.index(name), word)


def _wait(link, cluster, clocks):
    """Until so many clocks of the chip have passed, under 71 s at 60 MHz."""
    start = link.time(cluster)
    while (link.time(cluster) - start) & 0xFFFFFFFF < clocks:
        pass


# ---------------------------------------------------------------- Microwire EEPROM 93C46
class Eeprom93C46:
    """The chip is a 93C46 of 64 x 16 bits (ORG high): READ with the next words behind it, EWEN, EWDS, ERASE, WRITE,
    ERAL, WRAL, and the status on DO during the programming cycle. SK up to 1 MHz. One thread and one line unit."""
    PINS = {"cs": "uio0", "sk": "uio1", "di": "uio2", "do": "uio3"}
    MEM = 128

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None, words=(), write_ms=3.0):
        pins, unit = {**cls.PINS, **(pins or {})}, thread // 2
        content = list(words) + [0xFFFF] * (64 - len(words))
        ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN
                | 7 << isa.CTRL_RXNB_SHIFT)
        data = {0: 0, 1: max(1, round(write_ms * 60000 / 16384)), 2: 0, 3: ctrl & ~isa.CTRL_TXEN, 4: ctrl}
        data.update({cls.MEM + i: word for i, word in enumerate(content)})
        program = assemble_file(HERE / "mw93.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=15, div=1,
                        psel=_psel(pins["sk"], pins["cs"], pins["di"]), fabric=str(HERE / "microwire.v"))
        board.pin(pins["do"], group=group, cluster=cluster, line=(unit, 0), enable="neighbour")
        return program

    def read(self, address=0, count=64):
        return self.link.read(self.cluster, self.page + self.MEM + address, count)

    def write(self, address, words):
        self.link.write(self.cluster, self.page + self.MEM + address, list(words))

    def cycles(self):
        """Programming cycles since the load."""
        return self.link.read_word(self.cluster, self.page + 2)


class Eeprom93C46Controller:
    """The chip reads and writes a 93C46 (64 x 16): examples/spi, mode 0, with CS the other way round."""
    PINS = {"cs": "uio0", "sk": "uio1", "di": "uio2", "do": "uio3"}
    EWEN, EWDS, ERAL, WRAL = 0x130, 0x100, 0x120, 0x110         # start bit, two bits of opcode, six of address

    def __init__(self, link, *, cluster=0, thread=0, patience=1000):
        self._short, self._long, self._poll = (spi.Spi(link, cluster=cluster, thread=thread, width=width)
                                               for width in (9, 25, 8))
        self.patience = patience

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None, hz=500_000):
        pins = {**cls.PINS, **(pins or {})}
        program = spi.add(board, cluster=cluster, threads=thread, group=group, width=25, div=round(60e6 / hz),
                          pins={"cs": pins["cs"], "sck": pins["sk"], "mosi": pins["di"], "miso": pins["do"]})
        board.drop_pin(pins["cs"])
        board.pin(pins["cs"], group=group, cluster=cluster, invert=True, idle=0)
        return program

    def read(self, address):
        return self._long.transfer([(0x180 | address & 63) << 16])[0] & 0xFFFF

    def write_enable(self):
        self._short.transfer([self.EWEN])

    def write_disable(self):
        self._short.transfer([self.EWDS])

    def _ready(self):
        for _ in range(self.patience):                  # DI stays low, so the clocks are no command
            if self._poll.transfer([0])[0] & 1:
                return
        raise TimeoutError("the EEPROM stays busy")

    def write(self, address, value):
        self._long.transfer([(0x140 | address & 63) << 16 | value & 0xFFFF])
        self._ready()

    def erase(self, address):
        self._short.transfer([0x1C0 | address & 63])
        self._ready()

    def write_all(self, value):
        self._long.transfer([self.WRAL << 16 | value & 0xFFFF])
        self._ready()

    def erase_all(self):
        self._short.transfer([self.ERAL])
        self._ready()


# ---------------------------------------------------------------- memory card SLE4442
class Sle4442:
    """The chip is the memory card: ATR, the three memories, the code of three bytes with its error counter, updates
    with their processing clocks, and the interrupt by RST. CLK up to 50 kHz. One thread, no line unit."""
    PINS = {"rst": "uio0", "clk": "uio1", "io": "uio2"}
    MEM = 64

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None, memory=b"", code=b"\xff\xff\xff", busy=123):
        """memory: what the card starts with, the first 4 bytes are its answer to reset. busy: clocks of an update."""
        pins = {**cls.PINS, **(pins or {})}
        content = bytes(memory) + bytes([0xFF]) * (256 - len(memory))
        data = {0: 0xFFFF, 1: 0xFFFF, 2: 7, 3: code[0], 4: code[1], 5: code[2], 6: 0, 7: busy, 8: 0, 9: 0}
        data.update({cls.MEM + i // 2: content[i] | content[i + 1] << 8 for i in range(0, 256, 2)})
        program = assemble_file(HERE / "sle_card.s", pins={key.upper(): value for key, value in pins.items()})
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        board.pin(pins["io"], group=group, cluster=cluster, enable="opendrain")
        return program

    def read(self):
        """The 256 bytes of the main memory."""
        words = self.link.read(self.cluster, self.page + self.MEM, 128)
        return b"".join(word.to_bytes(2, "little") for word in words)

    def counter(self):
        """Bits of the error counter that are left."""
        return self.link.read_word(self.cluster, self.page + 2) & 7

    def protected(self):
        """The numbers of the protected bytes."""
        low, high = self.link.read(self.cluster, self.page, 2)
        return [i for i in range(32) if not (high << 16 | low) >> i & 1]


class Sle4442Reader:
    """The chip is the reader of the card. One thread."""
    PINS = {"rst": "uio0", "clk": "uio1", "io": "uio2"}
    READ, READ_SECURITY, READ_PROTECTION, COMPARE, UPDATE, UPDATE_SECURITY, PROTECT = (
        0x30, 0x31, 0x34, 0x33, 0x38, 0x39, 0x3C)

    def __init__(self, link, *, cluster=0, thread=0, patience=100_000):
        self.link, self.cluster, self.thread, self.patience = link, cluster, thread, patience
        self.page = isa.data_address(thread)

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None, hz=50_000):
        """hz: of CLK. The card takes 7 to 50 kHz."""
        half = round(30e6 / hz)
        if not 36 <= half <= 32_767:
            raise ValueError("hz is 916 to 845,070, got %s" % hz)
        pins = {**cls.PINS, **(pins or {})}
        program = assemble_file(HERE / "sle_reader.s", pins={key.upper(): value for key, value in pins.items()})
        board.thread(thread, program, data={1: half, 5: 0}, group=group, cluster=cluster)
        board.pin(pins["io"], group=group, cluster=cluster, enable="opendrain")
        return program

    def _run(self, op, words=()):
        done = self.link.read_word(self.cluster, self.page + 5)
        self.link.write(self.cluster, self.page + 2, list(words) or [0, 0, 0])
        self.link.write(self.cluster, self.page, op)
        self.link.write(self.cluster, isa.sys_address("MAIL"), 1 << 2 * self.thread)
        for _ in range(self.patience):
            if self.link.read_word(self.cluster, self.page + 5) != done:
                return
        raise TimeoutError("the reader does not finish")

    def _bytes(self, count):
        return bytes(word & 0xFF for word in self.link.read(self.cluster, self.page + 16, count))

    def reset(self):
        """Reset and the answer to it, 4 bytes."""
        self._run(1)
        return self._bytes(4)

    def interrupt(self):
        """A pulse of RST without a clock: the card stops what it sends."""
        self._run(4)

    def _read(self, control, address, count):
        self._run(2, [control | address << 8, 0, count])
        return self._bytes(count)

    def read(self, address, count):
        """count bytes of the main memory, up to 48 at once."""
        if not (1 <= count <= 48 and address + count <= 256):
            raise ValueError("1 to 48 bytes of 256")
        data = self._read(self.READ, address, count)
        if address + count < 256:
            self.interrupt()
        return data

    def security(self):
        """The error counter and the code, which reads as zeros until it was presented."""
        return self._read(self.READ_SECURITY, 0, 4)

    def protection(self):
        return self._read(self.READ_PROTECTION, 0, 4)

    def _update(self, control, address, data):
        """Returns the clocks that the card took."""
        self._run(3, [control | address << 8, data, 0])
        return self.link.read_word(self.cluster, self.page + 4)

    def update(self, address, value):
        return self._update(self.UPDATE, address, value)

    def protect(self, address, value):
        """Protects the byte for ever, if value is what it holds."""
        return self._update(self.PROTECT, address, value)

    def present(self, code):
        """The code of three bytes, with the counter as the data sheet says. True: the card can be written."""
        counter = self.security()[0] & 7
        if not counter:
            return False
        self._update(self.UPDATE_SECURITY, 0, counter & counter - 1)
        for address, value in enumerate(code, 1):
            self._update(self.COMPARE, address, value)
        self._update(self.UPDATE_SECURITY, 0, 0xFF)
        return self.security()[1:] == bytes(code)


# ---------------------------------------------------------------- DAC TLC5620
class Tlc5620:
    """The chip is the DAC: it keeps what LOAD takes and what LDAC moves to the four outputs. CLK up to 1 MHz."""
    PINS = {"clk": "uio1", "load": "uio0", "data": "uio2", "ldac": "uio3"}

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None):
        pins, unit = {**cls.PINS, **(pins or {})}, thread // 2
        program = assemble_file(HERE / "tlc5620.s", pins={"LDAC": pins["ldac"]})
        board.thread(thread, program, data={i: 0 for i in range(9)}, group=group, cluster=cluster)
        ctrl = isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, div=1,
                        psel=_psel(pins["clk"], pins["load"], pins["data"], pins["ldac"]),
                        fabric=str(HERE / "latch.v"))
        return program

    def _codes(self, address):
        return [(bool(word >> 8), word & 0xFF) for word in self.link.read(self.cluster, self.page + address, 4)]

    def latched(self):
        """(double range, value) of DACA to DACD: what LOAD took last."""
        return self._codes(0)

    def outputs(self):
        """The same, of what the outputs have since LDAC was low."""
        return self._codes(4)

    def volts(self, channel, reference=3.3):
        double, value = self.outputs()[channel]
        return reference * value / 256 * (1 + double)


class Tlc5620Writer:
    """The chip writes a TLC5620: examples/spi, mode 1, 11 bits. Its /CS turned round is LOAD: high while the bits go,
    and the fall latches them. LDAC is a pin that the host moves."""
    PINS = {"clk": "uio1", "load": "uio0", "data": "uio2", "ldac": "uio3"}

    def __init__(self, link, *, cluster=0, thread=0, group=0, pins=None):
        self.link, self.cluster, self.group = link, cluster, group
        self.pin = {**self.PINS, **(pins or {})}["ldac"]
        self._spi = spi.Spi(link, cluster=cluster, thread=thread, mode=1, width=11)

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None, hz=1_000_000):
        pins = {**cls.PINS, **(pins or {})}
        program = spi.add(board, cluster=cluster, threads=thread, group=group, mode=1, width=11, div=round(60e6 / hz),
                          pins={"cs": pins["load"], "sck": pins["clk"], "mosi": pins["data"], "miso": "ui3"})
        board.drop_pin(pins["load"])
        board.pin(pins["load"], group=group, cluster=cluster, invert=True, idle=0)
        board.pin(pins["ldac"], group=group, cluster=cluster, idle=1)
        return program

    def write(self, channel, value, double=False):
        """channel 0 to 3 is DACA to DACD. With LDAC high the output moves at the next update()."""
        if not (0 <= channel < 4 and 0 <= value < 256):
            raise ValueError("channel 0 to 3, value 0 to 255")
        self._spi.transfer([channel << 9 | bool(double) << 8 | value])

    def ldac(self, level):
        _pin_write(self.link, self.pin, level, group=self.group, cluster=self.cluster)

    def update(self):
        """A pulse of LDAC: the four outputs take their latches."""
        self.ldac(0)
        self.ldac(1)


# ---------------------------------------------------------------- display ST7735
CASET, RASET, RAMWR, SLPOUT, DISPON, MADCTL, COLMOD = 0x2A, 0x2B, 0x2C, 0x11, 0x29, 0x36, 0x3A
ST_PINS = {"cs": "uio0", "scl": "uio1", "sda": "uio2", "dc": "uio3"}


class St7735Display:
    """The chip is the display (write direction of the 4-wire interface): it stores every byte with its D/CX, up to
    15 MHz. The host makes the picture from them. One thread, one line unit and a buffer in data memory."""

    def __init__(self, link, *, cluster=0, thread=0, buffer=0x100):
        self.link, self.cluster, self.page, self.buffer = link, cluster, isa.data_address(thread), buffer

    @staticmethod
    def add(board, *, cluster=0, thread=0, group=0, pins=None, buffer=0x100, size=768):
        """size: bytes that it can keep, from word `buffer` of the data memory."""
        pins, unit = {**ST_PINS, **(pins or {})}, thread // 2
        program = assemble_file(HERE / "lcd.s")
        board.thread(thread, program, data={0: buffer, 1: buffer + size, 2: 0}, group=group, cluster=cluster)
        board.memory(buffer, size=size, group=group, cluster=cluster)
        ctrl = isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN | 8 << isa.CTRL_RXNB_SHIFT
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, div=1,
                        psel=_psel(pins["scl"], pins["cs"], pins["sda"], pins["dc"]), fabric=str(HERE / "lcd.v"))
        return program

    def received(self):
        """[(byte, D/CX)] in the order of the wire."""
        end = self.link.read_word(self.cluster, self.page)
        words = self.link.read(self.cluster, self.buffer, end - self.buffer) if end > self.buffer else []
        return [(word >> 1 & 0xFF, word & 1) for word in words]

    def lost(self):
        """The buffer was full and more came."""
        return bool(self.link.read_word(self.cluster, self.page + 2))

    def commands(self):
        """[(command, its data)]"""
        out = []
        for byte, data in self.received():
            if not data:
                out.append((byte, bytearray()))
            elif out:
                out[-1][1].append(byte)
        return [(command, bytes(data)) for command, data in out]

    def picture(self):
        """{(x, y): RGB565} of the pixels that RAMWR wrote, inside the window of CASET and RASET (16 bits/pixel)."""
        columns, rows, pixels = (0, 0), (0, 0), {}
        for command, data in self.commands():
            if command == CASET and len(data) == 4:
                columns = data[0] << 8 | data[1], data[2] << 8 | data[3]
            elif command == RASET and len(data) == 4:
                rows = data[0] << 8 | data[1], data[2] << 8 | data[3]
            elif command == RAMWR:
                width = columns[1] - columns[0] + 1
                for i in range(len(data) // 2):
                    y, x = divmod(i, width)
                    pixels[columns[0] + x, rows[0] + y] = data[2 * i] << 8 | data[2 * i + 1]
        return pixels


class St7735Driver:
    """The chip drives a display: examples/spi, mode 0, 8 bits, and D/CX as a pin that the host moves."""

    def __init__(self, link, *, cluster=0, thread=0, group=0, pins=None, hz=60_000_000):
        """hz: the clock of the chip, for the wait of start()."""
        self.link, self.cluster, self.group, self.hz = link, cluster, group, hz
        self.dc = {**ST_PINS, **(pins or {})}["dc"]
        self._spi = spi.Spi(link, cluster=cluster, thread=thread, mode=0, width=8)

    @staticmethod
    def add(board, *, cluster=0, thread=0, group=0, pins=None, hz=15_000_000):
        pins = {**ST_PINS, **(pins or {})}
        program = spi.add(board, cluster=cluster, threads=thread, group=group, div=max(4, round(60e6 / hz)),
                          pins={"cs": pins["cs"], "sck": pins["scl"], "mosi": pins["sda"], "miso": "ui3"})
        board.pin(pins["dc"], group=group, cluster=cluster, idle=1)
        return program

    def _level(self, level):
        _pin_write(self.link, self.dc, level, group=self.group, cluster=self.cluster)

    def command(self, command, data=b""):
        self._level(0)
        self._spi.transfer([command], hold_cs=bool(data))
        if data:
            self._level(1)
            self._spi.transfer(list(data))

    def start(self):
        """Out of sleep, 16 bits for each pixel, and on. The panel takes no command for 120 ms after SLPOUT."""
        self.command(SLPOUT)
        _wait(self.link, self.cluster, 0.12 * self.hz)
        self.command(COLMOD, b"\x05")
        self.command(DISPON)

    def window(self, x, y, width, height):
        self.command(CASET, x.to_bytes(2, "big") + (x + width - 1).to_bytes(2, "big"))
        self.command(RASET, y.to_bytes(2, "big") + (y + height - 1).to_bytes(2, "big"))

    def pixels(self, colours):
        """RGB565 values into the window, row by row."""
        self.command(RAMWR, b"".join(colour.to_bytes(2, "big") for colour in colours))


# ---------------------------------------------------------------- TDM audio
TDM_TX, TDM_RX, TDM_TX_SIZE, TDM_RX_SIZE = 64, 128, 64, 128
TDM_TARGET_PINS = {"bclk": "ui3", "fsync": "ui4", "sdin": "ui5", "sdout": "uio0"}
TDM_CONTROLLER_PINS = {"bclk": "uio0", "fsync": "uio1", "sdout": "uio2", "sdin": "ui3"}


def tdm_divider(channels, rate, hz=60_000_000):
    """(DIV, TXC tag of the even words, bits of it that change in the odd ones, real frame rate) for
    i2s_controller.v: a word has 16 x (2 x DIV + tag[1]) clocks, and 0, 4, 8 or 16 more by tag[3:2]."""
    word, best = hz / (rate * channels), None
    for div in range(4, 4096):
        if 32 * div > word:
            break
        if 32 * div + 32 < word:
            continue
        for odd in (0, 1):
            if 2 * div + odd < 9:                   # a bit of 9 clocks at least
                continue
            base = 16 * (2 * div + odd)
            for a, first in enumerate((0, 4, 8, 16)):
                for b, second in enumerate((0, 4, 8, 16)):
                    real = base + (first + second) / 2
                    key = abs(real - word), a != b
                    if best is None or key < best[0]:
                        best = key, div, odd, a, b, real
    if best is None:
        raise ValueError("a bit clock of %.0f Hz is out of reach" % (16 * channels * rate))
    _, div, odd, a, b, real = best
    return div, odd << 1 | a << 2, (a ^ b) << 2, hz / real / channels


class _Tdm:
    def __init__(self, link, *, channels=8, cluster=0, thread=0):
        self.link, self.cluster, self.page, self.channels = link, cluster, isa.data_address(thread), channels
        self.head = link.read_word(cluster, self.page)
        self.tail = link.read_word(cluster, self.page + 3)

    def send(self, frames):
        """Puts frames (one 16-bit value for each channel) into the transmit ring of 64 words."""
        for frame in frames:
            if len(frame) != self.channels:
                raise ValueError("%d values in each frame" % self.channels)
            while (self.head - self.link.read_word(self.cluster, self.page + 1)) & 0xFFFF > TDM_TX_SIZE - self.channels:
                pass
            self.link.write(self.cluster, self.page + TDM_TX + self.head % TDM_TX_SIZE, [v & 0xFFFF for v in frame])
            self.head = self.head + self.channels & 0xFFFF
            self.link.write(self.cluster, self.page, self.head)

    def receive(self):
        """The frames that had come at the start of the call and were not read yet; the ring holds 128 words."""
        frames = []
        head = self.link.read_word(self.cluster, self.page + 2)
        while (head - self.tail) & 0xFFFF >= self.channels:
            at = self.page + TDM_RX + self.tail % TDM_RX_SIZE
            frames.append(tuple(self.link.read(self.cluster, at, self.channels)))
            self.tail = self.tail + self.channels & 0xFFFF
            self.link.write(self.cluster, self.page + 3, self.tail)
        return frames

    def counts(self):
        """(frames lost by a full receive ring, frames of zeros sent, times that the frame sync moved)"""
        page = self.link.read(self.cluster, self.page + 4, 5)
        return page[0], page[1], page[4]


def _tdm_add(board, *, channels, thread, cluster, group, txc, step, follow, ctrl, frames):
    if channels not in (4, 8):
        raise ValueError("4 or 8 channels")
    words = [value & 0xFFFF for frame in frames for value in frame]
    if len(words) > TDM_TX_SIZE:
        raise ValueError("the transmit ring holds %d words" % TDM_TX_SIZE)
    data = {i: 0 for i in range(6)}
    data.update({0: len(words), 6: txc, 7: step, 8: 0, 9: channels, 10: follow, 11: ctrl, 12: 0, 13: 0, 16: 0})
    data.update({TDM_TX + i: word for i, word in enumerate(words)})
    program = assemble_file(HERE / "tdm.s")
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    return program


class TdmTarget(_Tdm):
    """The chip follows the bit clock and the frame sync of another: 4 or 8 channels of 16 bits in both directions.
    A frame sync of any length, whose rise is one bit before channel 0. One thread and one line unit."""

    @staticmethod
    def add(board, *, channels=8, thread=0, cluster=0, group=0, pins=None, frames=()):
        """frames: what is in the transmit ring at the start."""
        pins, unit = {**TDM_TARGET_PINS, **(pins or {})}, thread // 2
        ctrl = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
        program = _tdm_add(board, channels=channels, thread=thread, cluster=cluster, group=group,
                           txc=15 | isa.TXC_MORE, step=0, follow=1, ctrl=ctrl, frames=frames)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=15 | isa.TXC_MORE, div=1,
                        psel=_psel(pins["bclk"], pins["fsync"], pins["sdin"]), fabric=str(HERE / "tdm.v"))
        board.pin(pins["sdout"], group=group, cluster=cluster, line=(unit, 0), enable="always", idle=0)
        return program


class TdmController(_Tdm):
    """The chip drives the bit clock and the frame sync, which is high for channel 0. The eFPGA is the one of the
    controller of examples/i2s, unchanged."""

    @staticmethod
    def add(board, *, channels=8, rate=48_000, thread=0, cluster=0, group=0, pins=None, frames=()):
        pins, unit = {**TDM_CONTROLLER_PINS, **(pins or {})}, thread // 2
        div, tag, step, _ = tdm_divider(channels, rate)
        ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | isa.CTRL_TXSYNC
                | 15 << isa.CTRL_RXNB_SHIFT)
        txc = 15 | isa.TXC_MORE | tag << isa.TXC_TAG_SHIFT
        program = _tdm_add(board, channels=channels, thread=thread, cluster=cluster, group=group, txc=txc,
                           step=step << isa.TXC_TAG_SHIFT, follow=0, ctrl=ctrl, frames=frames)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=txc, div=div, mid=0,
                        psel=_psel(pins["sdin"]), fabric=str(HERE.parent / "i2s" / "i2s_controller.v"))
        for line, name in enumerate(("bclk", "fsync", "sdout")):
            board.pin(pins[name], group=group, cluster=cluster, line=(unit, line), enable="always",
                      idle=int(name == "fsync"))
        return program


# ---------------------------------------------------------------- EEPROM SDA2506
SDA_PINS = {"ce": "uio0", "clk": "uio1", "d": "uio2"}


class Sda2506:
    """The chip is the memory: 128 bytes, read, write and erase. One thread."""
    MEM = 64

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @classmethod
    def add(cls, board, *, cluster=0, thread=0, group=0, pins=None, content=b""):
        pins = {**SDA_PINS, **(pins or {})}
        content = bytes(content) + bytes([0xFF]) * (128 - len(content))
        data = {0: 0, **{cls.MEM + i: byte for i, byte in enumerate(content)}}
        program = assemble_file(HERE / "sda.s", pins={key.upper(): value for key, value in pins.items()})
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        board.pin(pins["d"], group=group, cluster=cluster, enable="opendrain")
        return program

    def read(self):
        return bytes(word & 0xFF for word in self.link.read(self.cluster, self.page + self.MEM, 128))

    def changes(self):
        """Writes and erases since the load."""
        return self.link.read_word(self.cluster, self.page)


class Sda2506Controller:
    """The chip reads and writes an SDA2506: examples/spi with sda.v as its eFPGA and the lowest bit first, D as an open
    drain for both directions, and CE as a pin that the host moves."""

    def __init__(self, link, *, cluster=0, thread=0, group=0, pins=None, program_ms=20, hz=60_000_000):
        """program_ms: how long CE stays low for a write or an erase; the data sheet says 10 to 20 ms. hz: the clock of
        the chip."""
        self.link, self.cluster, self.group, self.unit = link, cluster, group, thread // 2
        self.pin = {**SDA_PINS, **(pins or {})}
        self.programming = program_ms * hz / 1000
        self._command = spi.Spi(link, cluster=cluster, thread=thread, mode=0, width=16, lsb=True)
        self._short = spi.Spi(link, cluster=cluster, thread=thread, mode=0, width=8, lsb=True)

    @staticmethod
    def add(board, *, cluster=0, thread=0, group=0, pins=None, hz=20_000):
        """hz: of CLK, 100 kHz at most, so that D stays 2.5 us after each fall of CLK, and 8.4 kHz at least, so that CLK
        is not high for more than 60 us."""
        if not 8_400 <= hz <= 100_000:
            raise ValueError("CLK from 8.4 to 100 kHz")
        pins, unit = {**SDA_PINS, **(pins or {})}, thread // 2
        half = round(30e6 / hz)
        program = spi.add(board, cluster=cluster, threads=thread, group=group, width=16, lsb=True, div=half,
                          pins={"cs": "uo6", "sck": pins["clk"], "mosi": pins["d"], "miso": pins["d"]})
        board.drop_line_unit(unit, cluster)
        ctrl = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=15, div=half, mid=half // 2,
                        psel=_psel(pins["d"]), fabric=str(HERE / "sda.v"))
        board.drop_pin(pins["d"])
        board.pin(pins["d"], group=group, cluster=cluster, line=(unit, 1), enable="opendrain")
        board.pin(pins["ce"], group=group, cluster=cluster, idle=1)
        return program

    def _ce(self, level):
        _pin_write(self.link, self.pin["ce"], level, group=self.group, cluster=self.cluster)

    def _data(self, level):
        """D as the line unit sends it (level None), or held at a level."""
        word = (self.group | self.cluster << isa.PIN_CLUSTER_SHIFT
                | isa.ENABLE_MODES.index("opendrain") << isa.PIN_ENABLE_SHIFT
                | (isa.PIN_LEVEL if level or level is None else 0))
        if level is None:
            word |= 1 << isa.PIN_SOURCE_SHIFT | (self.unit << 2 | 1) << isa.PIN_LINE_SHIFT
        self.link.write(isa.CHIP, isa.CHIP_PIN0 + isa.DRIVE_PINS.index(self.pin["d"]), word)

    def read(self, address):
        self._ce(1)
        self._short.transfer([address & 127])
        self._ce(0)
        value = self._short.transfer([0xFF])[0]
        self._ce(1)                 # back to idle, which also frees D
        return value

    def _change(self, address, value, erase):
        self._ce(1)
        self._command.transfer([0x8000 | (address & 127) << 8 | value & 0xFF])
        self._data(1 if erase else 0)
        self._ce(0)
        self._short._run_chunk([0], spi._ctrl_word(1, True), spi._txc_word(1, 0), 1, 0)     # the start pulse: one clock
        _wait(self.link, self.cluster, self.programming)
        self._ce(1)                 # this ends the cycle
        self._data(None)

    def write(self, address, value):
        self._change(address, value, erase=False)

    def erase(self, address):
        self._change(address, 0xFF, erase=True)


# ---------------------------------------------------------------- AC'97
AC97_PINS = {"bit_clk": "ui3", "sdata_in": "ui4", "sdata_out": "uio0", "sync": "uio1"}


def ac97_words(frame):
    """The 16 words of the ring for a frame (tag, [slot 1, ..., slot 11]) of a 16-bit tag and 20-bit slots. The first
    word is a 0 that carries SYNC; slot 12 is not sent. A slot that the tag does not declare valid goes out as zeros
    (revision 2.3, 4.3). The slots 1 and 2 are also valid when the tag names a secondary codec (4.2.2)."""
    tag, slots = frame
    if len(slots) > 11:
        raise ValueError("slots 1 to 11")
    valid = 0
    if tag >> 15 & 1:
        valid = tag | (3 << 13 if tag & 3 else 0)
    value = tag
    for n, slot in enumerate(list(slots) + [0] * (12 - len(slots)), 1):
        value = value << 20 | (slot & 0xFFFFF if valid >> 15 - n & 1 else 0)
    return [0] + [value >> 16 * (15 - i) & 0xFFFF for i in range(15)]


def ac97_frame(words):
    value = 0
    for word in words[1:]:
        value = value << 16 | word
    return value >> 224, [value >> 204 - 20 * i & 0xFFFFF for i in range(11)]


def ac97_write(register, value):
    """A frame that writes a register of the codec."""
    return 0xE000, [(register & 0x7E) << 12, (value & 0xFFFF) << 4]


def ac97_read(register):
    """A frame that asks for a register; the answer comes in the slots 1 and 2 of a later frame."""
    return 0xC000, [1 << 19 | (register & 0x7E) << 12]


def ac97_pcm(left, right):
    """A frame of one stereo sample of 16 bits (slots 3 and 4)."""
    return 0x9800, [0, 0, (left & 0xFFFF) << 4, (right & 0xFFFF) << 4]


class Ac97Controller(_Tdm):
    """The chip is the controller of an AC-link: the codec drives BIT_CLK at 12.288 MHz, the chip drives SYNC and
    SDATA_OUT. 16 words of 16 bits in a frame, with the rings of TDM. One thread and one line unit."""

    def __init__(self, link, *, cluster=0, thread=0):
        super().__init__(link, channels=16, cluster=cluster, thread=thread)

    @staticmethod
    def add(board, *, thread=0, cluster=0, group=0, pins=None, frames=()):
        """frames: at most 4, in the transmit ring at the start."""
        pins, unit = {**AC97_PINS, **(pins or {})}, thread // 2
        ctrl = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT
        words = [word for frame in frames for word in ac97_words(frame)]
        if len(words) > TDM_TX_SIZE:
            raise ValueError("the transmit ring holds 4 frames")
        data = {i: 0 for i in range(20)}
        data.update({0: len(words), 6: 15 | isa.TXC_MORE, 11: ctrl, 17: 16})
        data.update({TDM_TX + i: word for i, word in enumerate(words)})
        program = assemble_file(HERE / "ac97.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=15 | isa.TXC_MORE, div=1,
                        psel=_psel(pins["bit_clk"], pins["sdata_in"]), fabric=str(HERE / "ac97.v"))
        for line, name in enumerate(("sdata_out", "sync")):
            board.pin(pins[name], group=group, cluster=cluster, line=(unit, line), enable="always", idle=0)
        return program

    def send(self, frames):
        super().send([ac97_words(frame) for frame in frames])

    def receive(self):
        """The frames (tag, slots 1 to 11) of the codec that had come at the start of the call."""
        return [ac97_frame(words) for words in super().receive()]


# ---------------------------------------------------------------- Maple bus
MAPLE_PINS = {"sdcka": "uio0", "sdckb": "uio1"}
MAPLE_TX, MAPLE_RX, MAPLE_MAX = 134, 16, 117


class Maple:
    """One end of the Maple bus of the Dreamcast at 2 Mbit/s, as a host or as a peripheral. A frame is bytes in the
    order of the wire: words of data, source, destination, command, 4 bytes for each word; the checksum is added and
    checked here. One thread and one line unit; the two wires are open drains."""

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @staticmethod
    def add(board, *, thread=0, cluster=0, group=0, pins=None, address=0, bit=30):
        """address: a frame for it is answered with what answer() has given. bit: clocks of a bit, 30 = 2 Mbit/s."""
        pins, unit = {**MAPLE_PINS, **(pins or {})}, thread // 2
        ctrl = (isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN
                | 7 << isa.CTRL_RXNB_SHIFT)
        data = {i: 0 for i in range(6)}
        data.update({5: address, 6: ctrl})
        program = assemble_file(HERE / "maple.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=7, div=bit, mid=bit // 2,
                        psel=_psel(pins["sdcka"], pins["sdckb"]), fabric=str(HERE / "maple.v"))
        for line, name in enumerate(("sdcka", "sdckb")):
            board.pin(pins[name], group=group, cluster=cluster, line=(unit, line), enable="opendrain")
        return program

    def _load(self, frame):
        frame = bytes(frame)
        if len(frame) != 4 * frame[0] + 4 or len(frame) >= MAPLE_MAX:
            raise ValueError("4 bytes of header and 4 for each word of data, %d bytes at most" % (MAPLE_MAX - 1))
        check = 0
        for byte in frame:
            check ^= byte
        self.link.write(self.cluster, self.page + MAPLE_TX, list(frame) + [check])
        return len(frame) + 1

    def send(self, frame):
        self.link.write(self.cluster, self.page, self._load(frame))
        while self.link.read_word(self.cluster, self.page):
            pass

    def answer(self, frame):
        """What the chip sends after each good frame for its address, without the host."""
        self.link.write(self.cluster, self.page + 4, 0)
        self.link.write(self.cluster, self.page + 4, self._load(frame))

    def counts(self):
        """(good frames, frames with a wrong checksum or length)"""
        return tuple(self.link.read(self.cluster, self.page + 2, 2))

    def received(self):
        """The last frame without its checksum if it was good, or None. Read it before the next one."""
        count = self.link.read_word(self.cluster, self.page + 1)
        if not count:
            return None
        return bytes(word & 0xFF for word in self.link.read(self.cluster, self.page + MAPLE_RX, count - 1))


# ---------------------------------------------------------------- FlexRay
FLEXRAY_PINS = {"txd": "uio0", "rxd": "ui3"}
FLEXRAY_STEP, FLEXRAY_TURN, FLEXRAY_RX, FLEXRAY_TX, FLEXRAY_MAX = 8, 24, 40, 160, 112


def _crc(value, bits, poly, size, start):
    register = start
    for i in range(bits - 1, -1, -1):
        feed = (register >> size - 1 ^ value >> i) & 1
        register = (register << 1 ^ (poly if feed else 0)) & (1 << size) - 1
    return register


def flexray_frame(frame_id, payload, cycle=0, *, sync=0, startup=0, preamble=0, null=0, channel="A"):
    """The bytes of a frame: header with its CRC, payload (an even number of bytes) and the CRC of the frame."""
    payload = bytes(payload)
    if len(payload) % 2 or len(payload) > FLEXRAY_MAX or not 0 < frame_id < 2048:
        raise ValueError("ID 1 to 2047, and an even number of bytes, %d at most" % FLEXRAY_MAX)
    length = len(payload) // 2
    covered = sync << 19 | startup << 18 | frame_id << 7 | length
    header = (preamble << 38 | (not null) << 37 | covered << 17 | _crc(covered, 20, 0x385, 11, 0x01A) << 6
              | cycle & 63).to_bytes(5, "big")
    body = header + payload
    start = 0xFEDCBA if channel == "A" else 0xABCDEF
    return body + _crc(int.from_bytes(body, "big"), 8 * len(body), 0x5D6DCB, 24, start).to_bytes(3, "big")


def _turned(value, bits=8):
    """The bits in the opposite order."""
    return sum((value >> i & 1) << bits - 1 - i for i in range(bits))


def _header_steps(value, count, poly=_turned(0x385, 11)):
    """count zeros into the CRC of the header, kept with its highest bit in bit 0."""
    for _ in range(count):
        value = value >> 1 ^ (poly if value & 1 else 0)
    return value


class FlexRay:
    """One channel of a FlexRay node, only the coding and the frame: no cycle and no clock synchronization. The host
    makes the CRCs of what is sent; the thread and the line unit check both of what comes. One thread and one line
    unit."""

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)

    @staticmethod
    def add(board, *, bitrate=10_000_000, channel="A", thread=0, cluster=0, group=0, pins=None):
        """bitrate: 10, 5 or 2.5 Mbit/s."""
        pins, unit = {**FLEXRAY_PINS, **(pins or {})}, thread // 2
        bit = round(60e6 / bitrate)
        ctrl = isa.CTRL_TXEN | isa.CTRL_RXEN | isa.CTRL_FABEN | 9 << isa.CTRL_RXNB_SHIFT
        seed = 0xFEDCBA if channel == "A" else 0xABCDEF
        start = next(v for v in range(2048) if _header_steps(v, 3) == _turned(0x01A, 11))
        data = {0: 0, 1: 0, 2: 0, 3: 0, 4: ctrl, 5: start}
        # The thread turns the CRC by four bits, and the top of each word takes away what comes round
        data.update({FLEXRAY_STEP + i: _header_steps(i, 4) | i << 12 for i in range(16)})
        data.update({FLEXRAY_TURN + i: _turned(i) for i in range(16)})
        program = assemble_file(HERE / "flexray.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        board.line_unit(unit, group=group, cluster=cluster, ctrl=ctrl, txc=5, div=bit, mid=bit // 2,
                        psel=_psel(pins["rxd"]), poly=0x5D6DCB00, seed=seed << 8, fabric=str(HERE / "flexray.v"))
        board.pin(pins["txd"], group=group, cluster=cluster, line=(unit, 0), enable="always", idle=1)
        return program

    def send(self, frame):
        """frame: the bytes that flexray_frame() gives."""
        data = [_turned(byte) for byte in frame]
        self.link.write(self.cluster, self.page + FLEXRAY_TX, [a | b << 8 for a, b in zip(data[::2], data[1::2])])
        self.link.write(self.cluster, self.page, len(data) // 2)
        while self.link.read_word(self.cluster, self.page):
            pass

    def counts(self):
        """(good frames, frames with a wrong CRC, length or end, or a byte without its start)"""
        return tuple(self.link.read(self.cluster, self.page + 2, 2))

    def received(self):
        """(frame ID, cycle, payload) of the last frame if it was good, or None. Read it before the next one."""
        count = self.link.read_word(self.cluster, self.page + 1)
        if not count:
            return None
        data = bytes(_turned(word & 0xFF) for word in self.link.read(self.cluster, self.page + FLEXRAY_RX, count))
        return (data[0] & 7) << 8 | data[1], data[4] & 63, data[5:-3]


# ---------------------------------------------------------------- AUD
AUD_PINS = ("uio0", "uio1", "uio2", "uio3", "uio4", "uio5")     # D0 to D3, CK, SYNC


class AudSource:
    """The chip sends the branch trace of an AUD port (Renesas, Hitachi): destination addresses, in the nibbles that
    changed. CK of 1.9 MHz inside an address. One thread."""
    RING = 64

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)
        self.head = link.read_word(cluster, self.page)

    @staticmethod
    def add(board, *, thread=0, cluster=0, group=0, addresses=()):
        """addresses: what is in the ring at the start, 32 at most."""
        if len(addresses) > 32:
            raise ValueError("32 addresses")
        data = {0: len(addresses), 1: 0, 2: 0, 3: 0}
        for i, address in enumerate(addresses):
            data[AudSource.RING + 2 * i] = address & 0xFFFF
            data[AudSource.RING + 2 * i + 1] = address >> 16 & 0xFFFF
        program = assemble_file(HERE / "aud_source.s")
        board.thread(thread, program, data=data, group=group, cluster=cluster)
        for pin in AUD_PINS:
            board.pin(pin, group=group, cluster=cluster)
        return program

    def trace(self, addresses):
        for address in addresses:
            while (self.head - self.link.read_word(self.cluster, self.page + 1)) & 0xFFFF >= 32:
                pass
            self.link.write(self.cluster, self.page + self.RING + 2 * (self.head % 32),
                            [address & 0xFFFF, address >> 16 & 0xFFFF])
            self.head = self.head + 1 & 0xFFFF
            self.link.write(self.cluster, self.page, self.head)


class AudProbe:
    """The chip reads the branch trace of an AUD port, with a CK of 500 kHz at most. One thread."""
    RING = 128

    def __init__(self, link, *, cluster=0, thread=0):
        self.link, self.cluster, self.page = link, cluster, isa.data_address(thread)
        self.tail, self.last, self.value, self.count, self.size = 0, 0, 0, 0, 0

    @staticmethod
    def add(board, *, thread=0, cluster=0, group=0):
        program = assemble_file(HERE / "aud_probe.s")
        board.thread(thread, program, data={0: 0}, group=group, cluster=cluster)
        return program

    def addresses(self):
        """The addresses that have come since the last call. The ring holds 128 cycles."""
        got = []
        head = self.link.read_word(self.cluster, self.page)
        while self.tail != head:
            word = self.link.read_word(self.cluster, self.page + self.RING + self.tail % 128)
            self.tail = self.tail + 1 & 0xFFFF
            sync, nibble = word >> 7, word >> 3 & 15
            if not sync:
                if self.size:
                    self.value = self.value & ~(15 << 4 * self.count) | nibble << 4 * self.count
                    self.count += 1
                continue
            if self.size and self.count == self.size:
                self.last = self.value & 0xFFFFFFFF
                got.append(self.last)
            self.value, self.count, self.size = self.last, 0, {8: 1, 9: 2, 10: 4, 11: 8}.get(nibble, 0)
        return got
