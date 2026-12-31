"""I2C (UM10204) and SMBus 3.2: a controller, two targets and a checker that only listens. README.md has the sources."""
from dataclasses import dataclass, field

from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Timebase, delay


@dataclass(frozen=True)
class I2cTiming:
    """Limits of one mode in ns, UM10204 tables 10 and 11."""
    period: float
    low: float
    high: float
    hd_sta: float
    su_sta: float
    su_dat: float
    vd_dat: float                        # the only maximum, with the rise time
    su_sto: float
    buf: float
    rise: float                          # the longest that is allowed
    spike: float                         # an input ignores pulses up to this length
    hold: float                          # not a limit: when the models change SDA after SCL falls


MODES = {
    "standard": I2cTiming(10_000, 4700, 4000, 4000, 4700, 250, 3450, 4000, 4700, 1000, 0, 300),
    "fast": I2cTiming(2500, 1300, 600, 600, 600, 100, 900, 600, 1300, 300, 50, 300),
    "fast_plus": I2cTiming(1000, 500, 260, 260, 260, 50, 450, 260, 500, 120, 50, 100),
}
TIMEOUT_NS = (25e6, 35e6)                # SMBus: a device may give up after the first and must have done it at the second
SMBUS_HIGH_MAX_NS = 50e3


def now_ns():
    return get_sim_time("ns")


def smbus_pec(message):
    """CRC-8 with x^8 + x^2 + x + 1 of every byte of a message. With the PEC byte included it is 0."""
    crc = 0
    for byte in message:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ 0x07 * (crc >> 7)) & 0xFF
    return crc


class ArbitrationLost(Exception):
    pass


class _Condition(Exception):
    """A START, a STOP or a time-out, which end whatever a target was doing."""


class _Bus:
    """The two wires as an input sees them: one event after another, without the spikes that its filter removes."""

    def __init__(self, sda, scl, spike_ns):
        self.pins, self.filter_ns = {"sda": sda, "scl": scl}, spike_ns + 0.001
        self.sync()

    def sync(self):
        self.sda, self.scl = (pin.read() for pin in self.pins.values())
        self.moved = {}                  # wire -> time of an edge that is not confirmed yet
        self.time = now_ns()             # of the edge of the last event

    async def event(self, timeout_ns=None):
        """"scl_rise", "scl_fall", "start", "stop", "sda" (it moved with SCL low), or None after timeout_ns."""
        end = None if timeout_ns is None else now_ns() + timeout_ns
        while True:
            now = now_ns()
            for name, pin in self.pins.items():
                if pin.read() == getattr(self, name):
                    self.moved.pop(name, None)
                else:
                    self.moved.setdefault(name, now)
            waits = [] if end is None else [end - now]
            if self.moved:
                first = min(self.moved.values())
                if now - first >= self.filter_ns - 1e-4:
                    return self._confirm(first)
                waits.append(first + self.filter_ns - now)
            if end is not None and end - now < 1e-4:
                return None
            await First(*[pin.change() for pin in self.pins.values()], *[delay(min(waits))] if waits else [])

    def _confirm(self, first):
        """With both edges at the same instant SDA goes inside the low period, because its hold time may be 0."""
        self.time = first
        if self.moved.get("scl") == first and (self.scl or self.moved.get("sda") != first):
            del self.moved["scl"]
            self.scl ^= 1
            return "scl_rise" if self.scl else "scl_fall"
        del self.moved["sda"]
        self.sda ^= 1
        if not self.scl:
            return "sda"
        return "stop" if self.sda else "start"


@dataclass
class I2cErrorInjection:
    """Times in ns that replace those of the controller, and what it does wrong on purpose."""
    low: float | None = None
    high: float | None = None
    hd_sta: float | None = None
    su_sta: float | None = None
    su_sto: float | None = None
    buf: float | None = None
    hold: float | None = None            # SCL falls to SDA changes
    hang_ns: float = 0.0                 # more low time in clock 12
    stop_in_byte: bool = False           # STOP after clock 12
    pec_flip: int = 0


@dataclass
class I2cResult:
    acks: list = field(default_factory=list)          # of every byte that the controller sent
    data: list = field(default_factory=list)          # read
    arbitration_lost: bool = False
    pec_ok: bool | None = None


class I2cController:
    """Every time is the minimum of the mode plus `slack`. Raises TimeoutError if a wire stays low for 35 ms."""

    def __init__(self, sda_pin, scl_pin, mode="standard", timebase=None, slack=0.02):
        self.sda, self.scl, self.timing = sda_pin, scl_pin, MODES[mode]
        self.time, self.slack = timebase or Timebase(), slack
        self.bus = _Bus(sda_pin, scl_pin, self.timing.spike)
        self.inject = I2cErrorInjection()

    def idle(self):
        self.sda.release()
        self.scl.release()

    def _ns(self, name):
        wrong = getattr(self.inject, name)
        if wrong is not None:
            return wrong
        if name == "hold":
            return self.timing.hold
        limit = self.timing
        shortest = max(limit.high, limit.period - limit.low) if name == "high" else getattr(limit, name)
        return shortest * (1 + self.slack)

    async def _put_sda(self, level):
        """From the falling edge of SCL to its rising edge, with SDA moved in between."""
        hold, low = self._ns("hold"), self._ns("low")
        if hold:
            await self.time.wait(hold)
        self.sda.open_drain(level)
        await self.time.wait(low - hold)
        if self.clocks == 12 and self.inject.hang_ns:
            await self.time.wait(self.inject.hang_ns)
        self.bus.sync()
        self.scl.release()
        end = now_ns() + TIMEOUT_NS[1]
        while not self.bus.scl:
            if await self.bus.event(end - now_ns()) is None:
                raise TimeoutError("SCL stays low")

    async def _clock(self, level=1, arbitrate=False):
        """One clock, from SCL low to SCL low. Returns the level of SDA when SCL rises."""
        self.clocks += 1
        await self._put_sda(level)
        seen = self.bus.sda
        if arbitrate and seen != level:
            raise ArbitrationLost
        end = self.bus.time + self._ns("high") * self.time.scale
        while self.bus.scl and await self.bus.event(max(end - now_ns(), 0)) is not None:
            pass                         # another controller may end the high period before
        self.scl.open_drain(0)
        return seen

    async def _start(self):
        """Waits until the bus is free for tBUF. If somebody else is using it, that is after the STOP."""
        self.bus.sync()
        end = now_ns() + TIMEOUT_NS[1]
        quiet_ns = self._ns("buf")
        while now_ns() < end - 0.001:
            high = self.bus.sda and self.bus.scl
            event = await self.bus.event(quiet_ns * self.time.scale if high else end - now_ns())
            if event is None and high:
                break
            quiet_ns = self._ns("buf") if event == "stop" else SMBUS_HIGH_MAX_NS      # longer than any clock of SMBus
        else:
            raise TimeoutError("the bus stays busy")
        await self._hold_start()

    async def _repeated_start(self):
        await self._put_sda(1)
        if not self.bus.sda:
            raise ArbitrationLost
        await self._setup("su_sta")
        await self._hold_start()

    async def _setup(self, name):
        """The filter has delayed the edge of SCL, so part of the time is over."""
        await self.time.wait(self._ns(name) - (now_ns() - self.bus.time))

    async def _hold_start(self):
        self.sda.open_drain(0)
        await self.time.wait(self._ns("hd_sta"))
        self.scl.open_drain(0)

    async def _stop(self):
        await self._put_sda(0)
        await self._setup("su_sto")
        self.sda.release()
        if not await self.sda.wait_level(1, TIMEOUT_NS[1]):
            raise TimeoutError("SDA stays low")

    async def _send(self, value, result):
        for i in range(7, -1, -1):
            if self.inject.stop_in_byte and self.clocks == 12:
                return False
            await self._clock(value >> i & 1, arbitrate=True)
        result.acks.append(not await self._clock())
        return result.acks[-1]

    async def _receive(self, ack):
        value = 0
        for _ in range(8):
            value = value << 1 | await self._clock()
        await self._clock(0 if ack else 1)
        return value

    async def transfer(self, address, write=None, read=0, ten_bit=False, pec=False, inject=None):
        """START, the bytes of `write`, a repeated START if there is something to read too, `read` bytes and STOP.

        write=[] sends only the address. With pec=True the last byte of the message is the PEC of SMBus.
        """
        self.inject, self.clocks = inject or I2cErrorInjection(), 0
        result = I2cResult()
        head = [0xF0 | address >> 7 & 0x06, address & 0xFF] if ten_bit else [address << 1]
        message = [*head, *(write or [])] if write is not None or ten_bit else []
        if pec and not read:
            message.append(smbus_pec(message) ^ self.inject.pec_flip)
        try:
            await self._start()
            going = True
            for value in message:
                going = going and await self._send(value, result)
            if message and going and read:
                await self._repeated_start()
            if going and read and await self._send(head[0] | 1, result):
                length = read + pec
                result.data = [await self._receive(ack=i < length - 1) for i in range(length)]
                if pec:
                    result.pec_ok = smbus_pec([*message, head[0] | 1, *result.data]) == 0
                    result.data.pop()
            await self._stop()
        except ArbitrationLost:
            result.arbitration_lost = True
        finally:
            self.idle()
        return result


class I2cTarget:
    """What every target does. A subclass says what happens with the data: write_byte, read_byte, ready and end.

    hold_ns: SCL falls to SDA changes. stretch: clock of the byte (0 to 7, 8 is the acknowledge) -> ns that SCL is held low.
    """

    def __init__(self, sda_pin, scl_pin, address, mode="standard", timebase=None, ten_bit=False, general_call=False,
                 smbus=False, hold_ns=None, stretch=None):
        self.sda, self.scl, self.address, self.timing = sda_pin, scl_pin, address, MODES[mode]
        self.time, self.ten_bit, self.answers_general_call = timebase or Timebase(), ten_bit, general_call
        self.smbus, self.stretch = smbus, stretch or {}
        self.hold_ns = self.timing.hold if hold_ns is None else hold_ns
        self.bus = _Bus(sda_pin, scl_pin, self.timing.spike)
        self.selected = False            # with its 10 bits, until a STOP or another address
        self.message = []                # every byte since the START
        self.general_calls = []
        self.timeouts = 0

    def ready(self):
        """False: it does not acknowledge its address."""
        return True

    def write_byte(self, index, value):
        """Takes a byte. Returns False to refuse it."""
        return True

    def read_byte(self, index):
        return 0xFF

    def end(self, condition):
        """After every "start" (repeated), "stop" or "timeout"."""

    def idle(self):
        self.sda.release()
        self.scl.release()

    async def run(self):
        self.bus.sync()
        try:
            while True:
                while await self.bus.event() != "start":
                    pass
                condition = "start"
                self.message, self.selected = [], False
                while condition == "start":
                    try:
                        await self._message()
                    except _Condition as found:
                        condition = str(found)
                    self.idle()
                    self.end(condition)
        finally:
            self.idle()

    async def _event(self):
        """The next edge of SCL."""
        while True:
            event = await self.bus.event(TIMEOUT_NS[0] if self.smbus and not self.bus.scl else None)
            if event is None:
                self.timeouts += 1
                raise _Condition("timeout")
            if event in ("start", "stop"):
                raise _Condition(event)
            if event != "sda":
                return event

    async def _clock(self, position, level=1):
        """One clock, from SCL low to SCL low. Returns the level of SDA when SCL rises."""
        stretch = self.stretch.get(position, 0)
        if stretch:
            self.scl.open_drain(0)
        left = self.hold_ns - (now_ns() - self.bus.time)
        if left > 0:
            await self.time.wait(left)
        self.sda.open_drain(level)
        if stretch:
            await self.time.wait(max(stretch - self.hold_ns, self.timing.rise + self.timing.su_dat))
            self.scl.release()
        await self._event()
        seen = self.bus.sda
        await self._event()
        return seen

    async def _receive(self, accept):
        value = 0
        for i in range(8):
            value = value << 1 | await self._clock(i)
        accepted = accept(value)
        await self._clock(8, 0 if accepted else 1)
        if not accepted:
            await self._ignore()
        self.message.append(value)
        return value

    async def _ignore(self):
        """Silent until the next START or STOP."""
        while True:
            await self._event()

    def _accept_head(self, value):
        if value == 0:
            return self.answers_general_call
        if not self.ten_bit:
            return value >> 1 == self.address and self.ready()
        same = value & 0xFE == 0xF0 | self.address >> 7 & 0x06
        selected, self.selected = self.selected, False
        return same and self.ready() and (not value & 1 or selected)

    async def _message(self):
        await self._event()
        head = await self._receive(self._accept_head)
        if self.ten_bit and head:
            if not head & 1:
                await self._receive(lambda value: value == self.address & 0xFF)
            self.selected = True
        index = 0
        while True:
            if head == 0:
                self.general_calls.append(await self._receive(lambda value: True))
            elif head & 1:
                await self._transmit(self.read_byte(index))
            else:
                await self._receive(lambda value: self.write_byte(index, value))
            index += 1

    async def _transmit(self, value):
        self.message.append(value)
        for i in range(8):
            await self._clock(i, value >> (7 - i) & 1)
        if await self._clock(8):
            await self._ignore()


class I2cRegisterSensor(I2cTarget):
    """256 registers. The first byte of a write is the register, which goes up by one with every byte.

    pec: the last byte of a write is a PEC, and byte number pec_read_len of a read too. A write is stored at the STOP.
    """

    def __init__(self, sda_pin, scl_pin, address=0x48, registers=None, read_only=(), pec=False, pec_read_len=None,
                 **options):
        super().__init__(sda_pin, scl_pin, address, **options)
        self.registers = bytearray(256)
        for number, value in (registers or {}).items():
            self.registers[number] = value
        self.read_only, self.pec, self.pec_read_len = read_only, pec, pec_read_len
        self.pointer, self.pec_errors, self.pending = 0, 0, []

    def _next(self):
        number = self.pointer
        self.pointer = (number + 1) & 0xFF
        return number

    def _store(self, index, value):
        if index == 0:
            self.pointer = value
        elif self.pointer in self.read_only:
            return False
        else:
            self.registers[self._next()] = value
        return True

    def write_byte(self, index, value):
        if self.pec:
            self.pending.append(value)
            return True
        return self._store(index, value)

    def read_byte(self, index):
        return smbus_pec(self.message) if index == self.pec_read_len else self.registers[self._next()]

    def end(self, condition):
        pending, self.pending = self.pending, []
        if condition == "stop" and pending:
            pending.pop()
            if smbus_pec(self.message):
                self.pec_errors += 1
                return
        if condition != "timeout":
            for index, value in enumerate(pending):
                self._store(index, value)


class I2cEeprom24C02(I2cTarget):
    """256 bytes in pages of 8. It writes them after the STOP, and until it ends it does not answer to its address."""

    def __init__(self, sda_pin, scl_pin, address=0x50, write_cycle_ns=5e6, contents=b"", **options):
        super().__init__(sda_pin, scl_pin, address, **options)
        self.memory = bytearray(contents).ljust(256, b"\xff")
        self.write_cycle_ns, self.busy_until = write_cycle_ns, 0
        self.pointer, self.pending = 0, {}

    def ready(self):
        return now_ns() >= self.busy_until

    def write_byte(self, index, value):
        if index == 0:
            self.pointer = value
        else:
            self.pending[self.pointer] = value
            self.pointer = self.pointer & 0xF8 | (self.pointer + 1) & 0x07
        return True

    def read_byte(self, index):
        value = self.memory[self.pointer]
        self.pointer = (self.pointer + 1) & 0xFF
        return value

    def end(self, condition):
        if condition == "stop" and self.pending:
            for address, value in self.pending.items():
                self.memory[address] = value
            self.busy_until = now_ns() + self.write_cycle_ns
        self.pending = {}


@dataclass
class I2cSegment:
    """From a START to the next one or to the STOP."""
    head: int | None = None              # first byte: address and direction
    data: list = field(default_factory=list)
    acks: list = field(default_factory=list)          # of the head and of every byte


class I2cChecker:
    """Checks the rules of README.md. Start run() with the bus idle.

    `transactions` has a list of segments for each STOP: a transaction that is not there did not end.
    """

    def __init__(self, sda_pin, scl_pin, report, mode="standard", smbus=False, pec=False):
        self.timing, self.report, self.smbus, self.pec = MODES[mode], report, smbus, pec
        self.bus = _Bus(sda_pin, scl_pin, self.timing.spike)
        self.transactions = []

    async def run(self):
        self.bus.sync()
        self.segments, self.bits = [], []             # the transaction and the byte that are open
        self.start = self.stop = self.rise = self.fall = self.moved = self.edge = -1e9
        self.started = self.timed_out = False
        clock = {"scl_fall": self._scl_fall, "scl_rise": self._scl_rise, "start": self._start, "stop": self._stop}
        while True:
            event = await self.bus.event(self._time_left())
            if event is None:
                self.timed_out = True
                rule = "SMBUS-THIGH" if self.bus.scl else "SMBUS-TIMEOUT"
                self.report.add(rule, "SCL does not move")
            elif event == "sda":
                self.moved = self.bus.time
            else:
                self.edge, self.timed_out = self.bus.time, False
                clock[event](self.bus.time)

    def _time_left(self):
        if not self.smbus or self.timed_out or self.bus.scl and not self.segments:
            return None
        return self.edge + (SMBUS_HIGH_MAX_NS if self.bus.scl else TIMEOUT_NS[0]) - now_ns()

    def _at_least(self, rule, measured, limit):
        self.report.at_least(rule, measured + 0.01, limit)         # the step of the simulator is 0.001

    def _scl_rise(self, time):
        if self.segments:
            self._at_least("I2C-TLOW", time - self.fall, self.timing.low)
        self.rise, self.level = time, self.bus.sda

    def _scl_fall(self, time):
        if self.started:
            self._at_least("I2C-HD-STA", time - self.start, self.timing.hd_sta)
        elif self.segments:
            self._at_least("I2C-THIGH", time - self.rise, self.timing.high)
            self._at_least("I2C-FREQ", time - self.fall, self.timing.period)
            self._bit()
        else:
            self.report.add("I2C-FORMAT", "clock without START")
        self.fall, self.started = time, False

    def _bit(self):
        if self.moved > self.fall - 0.01:
            self._at_least("I2C-SU-DAT", self.rise - self.moved, self.timing.su_dat)
            if self.rise - self.fall <= self.timing.period - self.timing.high:        # nobody stretches the low period
                self.report.at_most("I2C-VD-DAT", self.moved - self.fall - 0.01, self.timing.vd_dat)
        segment = self.segments[-1]
        if not self.bits and segment.acks and not segment.acks[-1]:
            self.report.add("I2C-FORMAT", "another byte after a NACK")
        self.bits.append(self.level)
        if len(self.bits) == 9:
            *byte, nack = self.bits
            value = int("".join(map(str, byte)), 2)
            if segment.head is None:
                segment.head = value
            else:
                segment.data.append(value)
            segment.acks.append(not nack)
            self.bits = []

    def _start(self, time):
        if not self.segments:
            self._at_least("I2C-BUF", time - self.stop, self.timing.buf)
        elif self._between_bytes("START"):
            self._at_least("I2C-SU-STA", time - self.rise, self.timing.su_sta)
        self.segments.append(I2cSegment())
        self.start, self.started, self.bits = time, True, []

    def _stop(self, time):
        if self.segments:
            if self._between_bytes("STOP"):
                self._at_least("I2C-SU-STO", time - self.rise, self.timing.su_sto)
            self._check_pec()
            self.transactions.append(self.segments)
        self.segments, self.bits, self.started, self.stop = [], [], False, time

    def _between_bytes(self, name):
        segment = self.segments[-1]
        if self.bits:
            self.report.add("I2C-DATA-VALID", f"SDA moves in the high period of clock {len(self.bits) + 1}: {name}")
        elif segment.head is None:
            self.report.add("I2C-FORMAT", f"{name} after a START, without address")
        elif segment.head & 1 and segment.data and segment.acks[-1]:
            self.report.add("I2C-FORMAT", "the controller did not refuse the last byte that it read")
        else:
            return True
        return False

    def _check_pec(self):
        last = self.segments[-1]
        refused = not all(last.acks[:-1] if last.head and last.head & 1 else last.acks)
        if self.pec and last.data and not refused:
            message = [byte for segment in self.segments for byte in (segment.head, *segment.data)]
            if smbus_pec(message):
                self.report.add("SMBUS-PEC", f"0x{last.data[-1]:02X} instead of 0x{smbus_pec(message[:-1]):02X}")
