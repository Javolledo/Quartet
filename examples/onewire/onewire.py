"""1-Wire controller: the set-up of the chip, and the code of the host computer."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).parent

# Words of the page of the thread, as in onewire.s
GO, DONE, FLAGS, COUNT, FAST_FROM, PRESENCE = range(6)
TIMES, SETTLE, BUFFER = 6, 14, 64
RESET, RESET_FAST = 1, 2
MAX_BYTES = 256 - BUFFER

# Unit and sample point in microseconds: slot, fast slot, reset pulse, fast reset pulse. The unit of a slot fixes the
# whole slot (onewire.v); the sample point is counted from the start of the second unit, or of each unit of a reset.
# The fast unit is not the shortest one (1 us): its recovery is two units and has to stay 2 us with a slow pull-up.
MICROSECONDS = (7.0, 6.0,    1.25, 0.65,    61.0, 9.0,    8.0, 1.0)
SETTLE_US = 6.0                 # overdrive wants 5 us of released bus before a reset pulse

TXEN, RXEN, FABEN = 1, 2, 0x80
RXNB_SHIFT = 8
NO_PIN = 15

SEARCH_ROM, READ_ROM, MATCH_ROM, SKIP_ROM, OVERDRIVE_SKIP, OVERDRIVE_MATCH = 0xF0, 0x33, 0x55, 0xCC, 0x3C, 0x69
CONVERT, READ_SCRATCHPAD_18B20 = 0x44, 0xBE
WRITE_SCRATCHPAD, READ_SCRATCHPAD, COPY_SCRATCHPAD, READ_MEMORY = 0x0F, 0xAA, 0x55, 0xF0
ROW_BYTES = 8
COPIED = b"\xaa"
PROGRAM_MS = 10                 # longest time of a DS2431 to write a row


class OneWireError(Exception):
    pass


class NoPresence(OneWireError):
    pass


class BusError(OneWireError):
    """The bus stays low, or does not carry what is sent."""


class CrcError(OneWireError):
    pass


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0",), hz=60_000_000,
        microseconds=MICROSECONDS):
    """Puts a 1-Wire controller on one thread and one line unit. pins: (bus,), one of uio0 to uio7, with a pull-up.
    hz is the clock of the chip. microseconds: the times, to change only for a long or unusual bus."""
    thread, = threads
    unit = thread // 2 if unit is None else unit
    bus, = pins
    clocks = [round(t * hz / 1e6) for t in microseconds]
    if any(not 0 < mid < div <= 4095 for div, mid in zip(clocks[::2], clocks[1::2])):
        raise ValueError("these times do not fit the 12-bit divider at %d Hz" % hz)

    source = (HERE / "onewire.s").read_text()
    if unit != thread // 2:
        source = source.replace("LU.", "LUX.")
    program = assemble(source, str(HERE / "onewire.s"))
    data = {word: 0 for word in (GO, DONE, FLAGS, COUNT, FAST_FROM, PRESENCE)}
    data.update({TIMES + i: value for i, value in enumerate(clocks)})
    data[SETTLE] = round(SETTLE_US * hz / 1e6)
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "onewire.v",
                    ctrl=TXEN | RXEN | FABEN | 7 << RXNB_SHIFT, div=clocks[0], mid=clocks[1],
                    psel=isa.READ_PINS.index(bus) | NO_PIN << 4 | NO_PIN << 8 | NO_PIN << 12)
    board.pin(bus, line=(unit, 0), enable="opendrain", group=group, cluster=cluster)
    return program


def crc8(data):
    """x^8 + x^5 + x^4 + 1, least significant bit first. With the CRC included it is 0."""
    return _crc(data, 0x8C)


def crc16(data):
    """x^16 + x^15 + x^2 + 1. The devices send it inverted, low byte first."""
    return bytes((_crc(data, 0xA001) ^ 0xFFFF).to_bytes(2, "little"))


def _crc(data, polynomial):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ polynomial if crc & 1 else crc >> 1
    return crc


class OneWire:
    """The host side. thread and cluster as given to add(). rom=None addresses the only device of the bus."""

    def __init__(self, link, *, thread=0, cluster=0, patience=1000, hz=60_000_000):
        """patience: the longest wait, in units of 65536 clocks of the chip (1.1 ms at 60 MHz). hz: as given to add()."""
        self.link, self.cluster, self.patience, self.hz = link, cluster, patience, hz
        self.page = isa.data_address(thread)
        self.number = self._get(DONE)
        self.fast = False                       # the devices are at overdrive speed

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _time(self):
        return self.link.read_word(self.cluster, isa.sys_address("TIMEH"))

    def _expired(self, since):
        return (self._time() - since) & 0xFFFF > self.patience

    def _rest(self, ms):
        """Leaves the bus alone for at least this long, by the clock of the chip."""
        units = -(-ms * self.hz // (1000 * 65536)) + 1           # the first one may be almost over
        since = self._time()
        while (self._time() - since) & 0xFFFF < units:
            pass

    def _run(self, data, reset, fast_from):
        if len(data) > MAX_BYTES:
            raise ValueError("at most %d bytes in one transaction" % MAX_BYTES)
        flags = (RESET if reset else 0) | (RESET_FAST if self.fast else 0)
        if data:
            self.link.write(self.cluster, self.page + BUFFER, list(data))
        self.link.write(self.cluster, self.page + FLAGS, [flags, len(data), fast_from])
        self.number = (self.number + 1) & 0xFFFF
        self.link.write(self.cluster, self.page + GO, self.number)
        since = self._time()
        while self._get(DONE) != self.number:
            if self._expired(since):
                raise OneWireError("no answer of the thread: is it running?")
        if reset:
            seen = self._get(PRESENCE)
            if not seen & 0x80:
                raise BusError("the bus stays low")
            if seen & 0x02:
                raise NoPresence("no device answers the reset pulse")
        if not data:
            return b""
        return bytes(word & 0xFF for word in self.link.read(self.cluster, self.page + BUFFER, len(data)))

    def exchange(self, write=b"", read=0, reset=False, fast_from=None):
        """Sends `write`, then reads `read` bytes, after a reset pulse if asked."""
        if fast_from is None:
            fast_from = 0 if self.fast else len(write) + read
        got = self._run(bytes(write) + b"\xff" * read, reset, fast_from)
        if got[:len(write)] != bytes(write):
            raise BusError("sent %s, the bus carried %s" % (bytes(write).hex(), got[:len(write)].hex()))
        return got[len(write):]

    def command(self, data, read=0, rom=None):
        """Reset, address a device, send `data` and read `read` bytes."""
        address = bytes((SKIP_ROM,)) if rom is None else bytes((MATCH_ROM,)) + bytes(rom)
        return self.exchange(address + bytes(data), read, reset=True)

    def reset(self):
        """True if a device answers. At the speed of the devices now; see standard()."""
        try:
            self.exchange(reset=True)
        except NoPresence:
            return False
        return True

    def read_rom(self):
        """The ROM code of the only device of the bus."""
        rom = self.exchange(bytes((READ_ROM,)), 8, reset=True)
        if crc8(rom) or not any(rom):
            raise CrcError("ROM " + rom.hex())
        return rom

    def overdrive(self, rom=None):
        """Puts one device, or all that can, in overdrive. Devices that cannot stay silent until standard()."""
        address = bytes((OVERDRIVE_SKIP,)) if rom is None else bytes((OVERDRIVE_MATCH,)) + bytes(rom)
        self.fast = False
        self.exchange(address, reset=True, fast_from=1)         # the command itself still goes at standard speed
        self.fast = True

    def standard(self):
        """Brings every device back to standard speed."""
        self.fast = False
        return self.reset()

    # -- DS18B20, powered by its own pin --------------------------------------
    def temperature(self, rom=None):
        """Converts and reads, in degrees Celsius. A conversion takes up to 750 ms."""
        self.command((CONVERT,), rom=rom)
        since = self._time()
        while self.exchange(read=1) != b"\xff":                 # the device sends 0 while it converts
            if (self._time() - since) & 0xFFFF > self.patience:
                raise OneWireError("the conversion does not end")
        pad = self.command((READ_SCRATCHPAD_18B20,), 9, rom=rom)
        if crc8(pad) or not any(pad):
            raise CrcError("scratchpad " + pad.hex())
        raw = (pad[0] | pad[1] << 8) & -1 << (3 - (pad[4] >> 5 & 3))   # below the resolution the bits are undefined
        return (raw - 0x10000 if raw & 0x8000 else raw) / 16

    # -- DS2431 ----------------------------------------------------------------
    def write_scratchpad(self, address, data, rom=None):
        """data fills the row of 8 bytes from `address` to its end."""
        if len(data) != 8 - (address & 7):
            raise ValueError("the data has to reach the end of the row of 8 bytes")
        message = bytes((WRITE_SCRATCHPAD, address & 0xFF, address >> 8)) + bytes(data)
        check = self.command(message, 2, rom=rom)
        if check != crc16(message):
            raise CrcError("write scratchpad: CRC " + check.hex())

    def copy_scratchpad(self, address, rom=None, es=ROW_BYTES - 1):
        """Writes the row of the scratchpad into the memory. address and es authorise it, and have to be those of the
        device: the address of the row, and 7 for a whole one."""
        self.command((COPY_SCRATCHPAD, address & 0xFF, address >> 8, es), rom=rom)
        self._rest(PROGRAM_MS)                  # no slot meanwhile: the device programs with power from the bus
        if self.exchange(read=1) != COPIED:
            raise OneWireError("the device does not copy: wrong authorisation, or no whole row in the scratchpad")

    def write_row(self, address, data, rom=None):
        """8 bytes into the memory at a multiple of 8, through the scratchpad, which is checked before the copy."""
        if address % ROW_BYTES or len(data) != ROW_BYTES:
            raise ValueError("a row is 8 bytes at a multiple of 8")
        self.write_scratchpad(address, data, rom)
        if self.read_scratchpad(rom) != (address, bytes(data)):
            raise OneWireError("the scratchpad does not hold what was written")
        self.copy_scratchpad(address, rom=rom)

    def read_memory(self, address, count, rom=None):
        """`count` bytes of the memory. The command has no CRC: read twice if the bus is in doubt."""
        return self.command((READ_MEMORY, address & 0xFF, address >> 8), count, rom=rom)

    def read_scratchpad(self, rom=None):
        """(address, data) of the scratchpad."""
        reply = self.command((READ_SCRATCHPAD,), 13, rom=rom)
        start, end = reply[0] & 7, reply[2] & 7
        count = max(end - start + 1, 0)
        body, check = reply[:3 + count], reply[3 + count:5 + count]
        if check != crc16(bytes((READ_SCRATCHPAD,)) + body):
            raise CrcError("read scratchpad: " + reply.hex())
        return reply[0] | reply[1] << 8, body[3:]
