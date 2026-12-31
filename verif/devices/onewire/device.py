"""1-Wire: a controller, a DS18B20, a DS2431 and a checker that only listens. README.md has the source of every limit."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time

from common import Timebase

SEARCH, READ_ROM, MATCH, SKIP, ALARM_SEARCH, OD_SKIP, OD_MATCH = 0xF0, 0x33, 0x55, 0xCC, 0xEC, 0x3C, 0x69
CONVERT, WRITE_SCRATCHPAD, READ_SCRATCHPAD, COPY_SCRATCHPAD, RECALL, READ_POWER = 0x44, 0x4E, 0xBE, 0x48, 0xB8, 0xB4
MEMORY_WRITE, MEMORY_READ, MEMORY_COPY, READ_MEMORY = 0x0F, 0xAA, 0x55, 0xF0   # DS2431 memory commands


def now_ns():
    return get_sim_time("ns")


def _crc(data, polynomial):
    crc = 0
    for byte in data:
        for i in range(8):
            crc = crc >> 1 ^ polynomial * ((crc ^ byte >> i) & 1)
    return crc


def crc8(data):
    """x^8 + x^5 + x^4 + 1, least significant bit first. With the CRC included it is 0."""
    return _crc(data, 0x8C)


def crc16(data):
    """x^16 + x^15 + x^2 + 1, inverted as it goes on the wire, with the low byte first."""
    return (_crc(data, 0xA001) ^ 0xFFFF).to_bytes(2, "little")


def make_rom(family, serial):
    body = bytes([family]) + serial.to_bytes(6, "little")
    return body + bytes([crc8(body)])


@dataclass(frozen=True)
class OneWireLimits:
    """In ns. (shortest, longest)"""
    reset_low: tuple
    reset_high: float
    presence_high: tuple
    presence_low: tuple
    slot: float                          # falling edge to falling edge
    recovery: float
    recovery_before_reset: float
    write1_low: tuple
    write0_low: tuple
    read_low: tuple                      # shortest of the controller, longest of a device that answers 0
    data_valid: float                    # a device that answers 0 holds the wire at least until here


STANDARD = OneWireLimits((480e3, float("inf")), 480e3, (15e3, 60e3), (60e3, 240e3), 61e3, 1e3, 1e3, (1e3, 15e3),
                         (60e3, 120e3), (1e3, 60e3), 15e3)
OVERDRIVE = OneWireLimits((48e3, 80e3), 48e3, (2e3, 6e3), (8e3, 24e3), 8e3, 2e3, 5e3, (1e3, 2e3),
                          (6e3, 15.5e3), (1e3, 6e3), 2e3)


@dataclass(frozen=True)
class ControllerTiming:
    """What the controller does, in ns. Give it other numbers to break a rule on purpose."""
    reset_low: float = 490e3
    presence_sample: float = 70e3        # from the end of the reset pulse
    reset_high: float = 490e3
    write1_low: float = 6e3
    write0_low: float = 62e3
    read_low: float = 6e3
    read_sample: float = 14.8e3          # from the falling edge
    slot: float = 72e3
    before_reset: float = 5.5e3


OVERDRIVE_TIMING = ControllerTiming(60e3, 8e3, 50e3, 1.2e3, 7e3, 1.2e3, 1.9e3, 10e3)


class OneWireController:
    def __init__(self, bus_pin, timebase=None, standard=ControllerTiming(), overdrive=OVERDRIVE_TIMING):
        self.bus, self.time = bus_pin, timebase or Timebase()
        self.timings, self.overdrive = (standard, overdrive), False

    @property
    def timing(self):
        return self.timings[self.overdrive]

    def idle(self):
        self.bus.release()

    async def _pulse(self, low_ns, sample_ns, end_ns):
        """Low for low_ns. Returns the level at sample_ns, and ends at end_ns, all from the falling edge."""
        self.bus.open_drain(0)
        await self.time.wait(low_ns)
        self.bus.release()
        await self.time.wait(sample_ns - low_ns)
        level = self.bus.read()
        await self.time.wait(end_ns - sample_ns)
        return level

    async def reset(self, overdrive=None):
        """Returns True if some device answers. overdrive=False sends every device back to standard speed."""
        if overdrive is not None:
            self.overdrive = overdrive
        timing = self.timing
        await self.time.wait(timing.before_reset)
        low = timing.reset_low
        level = await self._pulse(low, low + timing.presence_sample, low + timing.reset_high)
        if not self.bus.read():
            raise TimeoutError("the bus stays low")
        return not level

    async def write_bit(self, bit):
        low = self.timing.write1_low if bit else self.timing.write0_low
        await self._pulse(low, low + 1, self.timing.slot)

    async def read_bit(self):
        return await self._pulse(self.timing.read_low, self.timing.read_sample, self.timing.slot)

    async def write(self, data):
        for byte in data:
            for i in range(8):
                await self.write_bit(byte >> i & 1)

    async def read(self, length):
        return bytes([sum([await self.read_bit() << i for i in range(8)]) for _ in range(length)])

    async def select(self, rom=None, overdrive=False):
        """Reset and Skip ROM, or Match ROM. With overdrive=True, the commands that change the speed."""
        if not await self.reset(False if overdrive else None):
            raise TimeoutError("no presence pulse")
        command = (SKIP, MATCH, OD_SKIP, OD_MATCH)[2 * overdrive + (rom is not None)]
        await self.write([command])
        self.overdrive = self.overdrive or overdrive
        await self.write(rom or b"")

    async def read_rom(self):
        if not await self.reset():
            raise TimeoutError("no presence pulse")
        await self.write([READ_ROM])
        return await self.read(8)

    async def search(self, alarm=False):
        """The ROM of every device, or of those with an alarm. After a 0 and a 1 in the same place it follows the 0 first."""
        found, paths = [], [[]]
        while paths:
            path = paths.pop()
            if not await self.reset():
                break
            await self.write([ALARM_SEARCH if alarm else SEARCH])
            for i in range(64):
                answers = await self.read_bit(), await self.read_bit()
                if answers == (1, 1):                  # nobody
                    break
                if i == len(path):
                    if answers == (0, 0):
                        paths.append([*path, 1])
                    path.append(answers[0])
                await self.write_bit(path[i])
            else:
                found.append(sum(bit << i for i, bit in enumerate(path)).to_bytes(8, "little"))
        return found


@dataclass(frozen=True)
class DeviceTiming:
    """What a device does at one speed, in ns. The default releases a 0 as soon as it may, to find who samples late."""
    presence_high: float = 30e3
    presence_low: float = 120e3
    sample: float = 30e3                 # from the falling edge
    hold_zero: float = 15.5e3            # from the falling edge


class _Reset(Exception):
    """A pulse longer than any slot. The argument says if the device takes it as a reset pulse."""


class OneWireDevice:
    """Reset, presence, the ROM commands and both speeds. A subclass has the function commands."""

    has_overdrive = False

    def __init__(self, bus_pin, rom, timebase=None, standard=DeviceTiming(),
                 overdrive=DeviceTiming(3.5e3, 14e3, 3.5e3, 2.1e3)):
        self.bus, self.rom, self.time = bus_pin, bytes(rom), timebase or Timebase()
        self.timings, self.overdrive = (standard, overdrive), False

    def has_alarm(self):
        return False

    async def function(self, command):
        """Does what a function command asks for. It may return before the next reset."""

    def idle(self):
        self.bus.release()

    async def slot(self, answer=1):
        """One slot. Returns the bit of the controller, or puts a 0 on the wire if that is the answer.

        The answer can be a function, which is called when the slot begins.
        """
        timing = self.timings[self.overdrive]
        await self.bus.wait_level(1)
        await self.bus.falling()
        start = now_ns()
        answer = answer() if callable(answer) else answer
        if not answer:
            self.bus.open_drain(0)
        await self.time.wait(timing.sample if answer else timing.hold_zero)
        level = self.bus.read()
        self.bus.release()
        await self.bus.wait_level(1)
        low = now_ns() - start + 1
        if low >= STANDARD.reset_low[0]:
            self.overdrive = False
            raise _Reset(True)
        limits = OVERDRIVE if self.overdrive else STANDARD
        if low > max(limits.write0_low[1], limits.read_low[1]) + 5e3:
            raise _Reset(self.overdrive and limits.reset_low[0] <= low <= limits.reset_low[1] + 2)
        return level

    async def receive(self):
        return sum([await self.slot() << i for i in range(8)])

    async def send(self, data):
        for byte in data:
            for i in range(8):
                await self.slot(byte >> i & 1)

    async def run(self):
        reset = False
        try:
            while True:
                try:
                    if reset:
                        await self._presence()
                        if await self._selected(await self.receive()):
                            await self.function(await self.receive())
                    while True:                        # silent until the next reset
                        await self.slot()
                except _Reset as pulse:
                    reset = pulse.args[0]
        finally:
            self.idle()

    async def _presence(self):
        timing = self.timings[self.overdrive]
        await self.time.wait(timing.presence_high)
        self.bus.open_drain(0)
        await self.time.wait(timing.presence_low)
        self.bus.release()

    async def _selected(self, command):
        if command == READ_ROM:
            await self.send(self.rom)
            return True
        if command == SKIP:
            return True
        if command == OD_SKIP and self.has_overdrive:
            self.overdrive = True
            return True
        if command == MATCH or command == OD_MATCH and self.has_overdrive:
            before = self.overdrive
            self.overdrive = before or command == OD_MATCH
            same = bytes([await self.receive() for _ in range(8)]) == self.rom
            self.overdrive = self.overdrive if same else before
            return same
        if command == SEARCH or command == ALARM_SEARCH and self.has_alarm():
            for i in range(64):
                bit = self.rom[i // 8] >> i % 8 & 1
                await self.slot(bit)
                await self.slot(1 - bit)
                if await self.slot() != bit:
                    return False
            return True
        return False


class Ds18b20(OneWireDevice):
    """Thermometer. `celsius` is what it will measure. conversion_ns: None for the longest time of its resolution."""

    def __init__(self, bus_pin, serial=0x010203040506, celsius=25.0625, conversion_ns=None, parasite=False, crc_flip=0,
                 **options):
        super().__init__(bus_pin, make_rom(0x28, serial), **options)
        self.celsius, self.conversion_ns, self.parasite, self.crc_flip = celsius, conversion_ns, parasite, crc_flip
        self.settings = bytes([75, 70, 0x7F])          # TH, TL and configuration
        self.eeprom = self.settings
        self.raw, self.alarm = 0x0550, False           # 85 degrees until the first conversion
        self.new_raw, self.busy_until = None, 0

    def _busy(self):
        if now_ns() < self.busy_until:
            return True
        if self.new_raw is not None:
            self.raw, self.new_raw = self.new_raw, None
            degrees, high, low = (int.from_bytes([byte], signed=True)
                                  for byte in (self.raw >> 4 & 0xFF, *self.settings[:2]))
            self.alarm = degrees >= high or degrees <= low
        return False

    def has_alarm(self):
        self._busy()
        return self.alarm

    async def _status(self):
        while True:
            await self.slot(lambda: 0 if self._busy() else 1)

    async def function(self, command):
        busy = self._busy()
        if command == CONVERT:
            resolution = self.settings[2] >> 5 & 3
            self.new_raw = round(self.celsius * 16) & 0xFFFF & -1 << 3 - resolution
            self.busy_until = now_ns() + (self.conversion_ns or 93.75e6 * 2 ** resolution)
            await self._status()
        elif command == READ_SCRATCHPAD:
            data = self.raw.to_bytes(2, "little") + self.settings + bytes([0xFF, 0x0C, 0x10])
            await self.send(data + bytes([crc8(data) ^ self.crc_flip]))
        elif command == WRITE_SCRATCHPAD and not busy:
            high, low, configuration = [await self.receive() for _ in range(3)]
            self.settings = bytes([high, low, configuration & 0x60 | 0x1F])
        elif command == COPY_SCRATCHPAD and not busy:
            self.eeprom, self.busy_until = self.settings, now_ns() + 10e6
            await self._status()
        elif command == RECALL and not busy:
            self.settings = self.eeprom
            await self._status()
        elif command == READ_POWER:
            await self.slot(0 if self.parasite else 1)


class Ds2431(OneWireDevice):
    """128-byte EEPROM with overdrive and CRC-16: Write/Read/Copy Scratchpad and Read Memory."""

    has_overdrive = True

    def __init__(self, bus_pin, serial=0x112233445566, crc_flip=0, program_ns=10e6, memory=None, **options):
        super().__init__(bus_pin, make_rom(0x2D, serial), **options)
        self.crc_flip, self.program_ns = crc_flip, program_ns
        self.memory = bytearray(b"\xff" * 128 if memory is None else memory)
        self.row, self.address, self.es = bytearray(8), bytes(2), 7
        self.pending_copy, self.busy_until = None, 0

    def _busy(self):
        if now_ns() < self.busy_until:
            return True
        if self.pending_copy is not None:
            base, row = self.pending_copy
            self.memory[base:base + 8] = row
            self.es |= 0x80                            # AA: authorization accepted
            self.pending_copy = None
        return False

    async def _send_crc(self, message):
        low, high = crc16(message)
        await self.send([low ^ self.crc_flip, high])

    async def function(self, command):
        busy = self._busy()
        if command == MEMORY_WRITE and not busy:
            self.es = 0x20                             # PF=1 until the row reaches offset 7
            self.address = bytes([await self.receive(), await self.receive()])
            message = bytes([command]) + self.address
            for last in range(self.address[0] & 7, 8):
                self.row[last] = await self.receive()
                message += self.row[last:last + 1]
            self.es = 7                                # PF=0, AA=0, E2:E0=7
            await self._send_crc(message)
        elif command == MEMORY_READ and not busy:
            end = self.es & 7
            message = self.address + bytes([self.es]) + self.row[self.address[0] & 7:end + 1]
            await self.send(message)
            await self._send_crc(bytes([command]) + message)
        elif command == MEMORY_COPY and not busy:
            auth = bytes([await self.receive() for _ in range(3)])
            addr = auth[0] | auth[1] << 8
            if auth == self.address + bytes([self.es]) and self.es == 7 and addr < len(self.memory):
                self.pending_copy = (addr & ~7, bytes(self.row))
                self.busy_until = now_ns() + self.program_ns
                bit = 0

                def status():
                    nonlocal bit
                    if self._busy():
                        return 1
                    answer, bit = bit, bit ^ 1
                    return answer

                while True:
                    await self.slot(status)
        elif command == READ_MEMORY and not busy:
            addr = await self.receive() | await self.receive() << 8
            while True:
                await self.send([self.memory[addr] if addr < len(self.memory) else 0xFF])
                addr += 1


@dataclass
class OneWireMessage:
    """From one reset pulse to the next."""
    overdrive: bool = False              # speed of the reset pulse
    presence: bool = False
    rom_command: int | None = None
    rom: bytes = b""
    command: int | None = None
    data: bytes = b""                    # whole bytes after the command, in both directions


class OneWireChecker:
    """Checks the rules of README.md. Start run() with the bus idle. `messages` keeps what was decoded.

    devices: with more than one, their presence pulses are seen as a longer one.
    """

    def __init__(self, bus_pin, report, devices=1, reset_low_max_ns=None):
        self.bus, self.report, self.devices = bus_pin, report, devices
        self.reset_low_max_ns = reset_low_max_ns or STANDARD.reset_low[1]
        self.overdrive, self.messages = False, []

    @property
    def limits(self):
        return OVERDRIVE if self.overdrive else STANDARD

    def _between(self, rule, measured, limits):
        """1 ns of margin for limits that are microseconds."""
        self.report.at_least(rule, measured + 1, limits[0])
        self.report.at_most(rule, measured - 1, limits[1])

    async def run(self):
        await self.bus.wait_level(1)
        self.fall = self.rise = -1e12
        self.in_write_byte = False
        protocol, kind = None, None                    # kind of the next slot: "write", "read" or "any"
        while True:
            await self.bus.falling()
            fall = now_ns()
            if not await self.bus.wait_level(1, 5e6):
                self.report.add("OW-RSTL", "the bus stays low")
                await self.bus.wait_level(1)
            low = now_ns() - fall
            waiting = self.messages and kind == "presence"
            if low >= (25e3 if self.overdrive else 250e3) and not (waiting and fall - self.rise < 150e3):
                self._check_reset(fall, low)
                if protocol and self.in_write_byte:
                    self.report.add("OW-BYTE", "reset in the middle of a byte, or before the last one")
                protocol, kind, self.in_write_byte = self._protocol(), "presence", False
            elif not protocol:
                self.report.add("OW-PRESENCE", "slot without a reset pulse")
            elif waiting:
                if fall - self.rise < (20e3 if self.overdrive else 150e3):
                    self._check_presence(fall - self.rise, low)
                    continue                           # the first slot is measured from the reset pulse
                if not self.messages[-1].presence:
                    self.report.add("OW-PRESENCE", "slot after a reset pulse that nobody answers")
                self.report.at_least("OW-RSTH", fall - self.rise + 1, self.limits.reset_high)
                kind = self._slot(protocol, next(protocol), low)
            else:
                self._check_gap(fall)
                kind = self._slot(protocol, kind, low)
            self.fall, self.rise = fall, now_ns()

    def _check_reset(self, fall, low):
        self.report.at_least("OW-REC", fall - self.rise + 1, self.limits.recovery_before_reset)
        if low >= 250e3:
            self.overdrive = False
        shortest, longest = self.limits.reset_low
        self._between("OW-RSTL", low, (shortest, longest if self.overdrive else self.reset_low_max_ns))
        self.messages.append(OneWireMessage(self.overdrive))

    def _check_presence(self, high, low):
        limits = self.limits
        shortest, longest = limits.presence_low
        if self.devices > 1:
            longest += limits.presence_high[1] - limits.presence_high[0]
        self._between("OW-PDH", high, limits.presence_high)
        self._between("OW-PDL", low, (shortest, longest))
        self.messages[-1].presence = True

    def _check_gap(self, fall):
        if fall - self.rise + 1 < self.limits.recovery:
            self.report.at_least("OW-REC", fall - self.rise, self.limits.recovery)
        else:
            self.report.at_least("OW-SLOT", fall - self.fall + 1, self.limits.slot)

    def _slot(self, protocol, kind, low):
        limits = self.limits
        if kind == "write":
            bit = low < (limits.write1_low[1] + limits.write0_low[0]) / 2
            self._between("OW-WRITE-LOW", low, limits.write1_low if bit else limits.write0_low)
        elif kind == "read":
            bit = low + 1 < limits.data_valid
            self._between("OW-READ-LOW", low, limits.read_low)
        else:
            bit = 1
            self._between("OW-READ-LOW", low, (limits.read_low[0], limits.write0_low[1]))
        return protocol.send(int(bit))

    def _bytes(self, kind, count):
        """Generator: asks for the slots of `count` bytes and returns them."""
        data = b""
        for number in range(8 * count):
            self.in_write_byte = kind == "write" and number > 0
            bit = yield kind
            if number % 8 == 0:
                byte = 0
            byte |= bit << number % 8
            if number % 8 == 7:
                data += bytes([byte])
                if self.messages[-1].command is not None:
                    self.messages[-1].data += bytes([byte])
        self.in_write_byte = False
        return data

    def _protocol(self):
        """Generator: gives the kind of the next slot and takes its bit, from one reset to the next."""
        message = self.messages[-1]
        message.rom_command = command = (yield from self._bytes("write", 1))[0]
        self.overdrive = self.overdrive or command in (OD_SKIP, OD_MATCH)
        if command in (SEARCH, ALARM_SEARCH):
            message.rom = yield from self._search()
        elif command in (READ_ROM, MATCH, OD_MATCH):
            message.rom = yield from self._bytes("read" if command == READ_ROM else "write", 8)
        if command in (SKIP, OD_SKIP) or len(message.rom) == 8:
            if crc8(message.rom):
                self.report.add("OW-CRC8", "ROM " + message.rom.hex())
            function = (yield from self._bytes("write", 1))[0]
            message.command = function
            yield from self._function(function)
        while True:
            yield "any"

    def _search(self):
        rom = 0
        for i in range(64):
            zero = not (yield "read")
            one = not (yield "read")
            if not zero and not one:
                return b""
            bit = yield "write"
            if not (one if bit else zero):
                self.report.add("OW-SEARCH", f"bit {i}: the controller goes where no device is")
                return b""
            rom |= bit << i
        return rom.to_bytes(8, "little")

    def _function(self, command):
        if command in (CONVERT, COPY_SCRATCHPAD, RECALL, READ_POWER):
            while True:
                yield "read"
        elif command == WRITE_SCRATCHPAD:
            yield from self._bytes("write", 3)
        elif command == READ_SCRATCHPAD:
            data = yield from self._bytes("read", 9)
            if crc8(data):
                self.report.add("OW-CRC8", "scratchpad " + data.hex())
        elif command in (MEMORY_WRITE, MEMORY_READ):
            kind = "write" if command == MEMORY_WRITE else "read"
            data = yield from self._bytes(kind, 2 if command == MEMORY_WRITE else 3)
            last = 7 if command == MEMORY_WRITE else data[2] & 7
            for _ in range(data[0] & 7, last + 1):     # a reset may come after any of them
                data += yield from self._bytes(kind, 1)
            crc = yield from self._bytes("read", 2)
            if crc != crc16(bytes([command]) + data):
                self.report.add("OW-CRC16", crc.hex())
        elif command == MEMORY_COPY:
            yield from self._bytes("write", 3)
            while True:
                yield "read"
        elif command == READ_MEMORY:
            yield from self._bytes("write", 2)
            while True:
                yield "read"
