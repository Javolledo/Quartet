"""I2C as controller or as target: the set-up of the chip, and the code of the host computer."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble, assemble_file

HERE = Path(__file__).parent

# Words of the page of the thread, as in controller.s
DONE, RESULT, AT, TRIES, RECOVERED, A, B, C, PAUSE, FREE, CHUNK, NCHUNK, RETRIES, BUSY = range(14)
LIST, LIST_SIZE = 32, 224
IDLE = 5                            # controller.s: waite MAIL0, in both versions
OK, NACK, LOST, SCL_HELD, SDA_STUCK, BUS_BUSY = range(1, 7)
STOP, REPEATED, READ, READ_LAST, WRITE_MARK = 0, 1, 2, 3, 0x80

# Words of the page of the thread, as in target.s
ADDRESS, SNAP, HELD, COUNT = range(4)
REGISTERS = 128

# Fastest rate in bit/s, and the minimum low and high times of SCL in ns (UM10204, table 11)
MODES = (("standard", 100_000, 4700, 4000), ("fast", 400_000, 1300, 600), ("fast_plus", 1_000_000, 500, 260))
PINS = {"controller": ("uio0", "uio1"), "target": ("uio2", "uio3")}
TARGET_THREAD_SPEED = 400_000       # the fastest rate of the target without a line unit
STRETCH_OVERHEAD = 32               # clocks of controller.s between the first wait for SCL and the counted ones
FIRST_WAIT = 80                     # clocks: a rise of 1000 ns and the two flip-flops of the input
HIGH_BY_INSTRUCTIONS = 16           # a high time of SCL up to this many clocks needs no deadline of its own

Timing = namedtuple("Timing", "low high period")        # clocks of the chip


def timing(speed, hz, ppm=100):
    """The clocks of one bit. ppm: how much faster than hz the chip may run without breaking a limit."""
    def clocks(ns):
        return -int(-ns * hz * (1 + ppm * 1e-6) // 1e9)

    def on_the_grid(value):                             # a thread executes every four clocks
        return (value + 3) & ~3

    for _, fastest, low_ns, high_ns in MODES:
        if speed <= fastest:
            break
    else:
        raise ValueError("I2C goes up to 1,000,000 bit/s")
    low = max(on_the_grid(clocks(low_ns)), 32)          # the program needs 32 clocks to move SDA and release SCL
    high = clocks(high_ns)
    period = max(on_the_grid(clocks(1e9 / speed)), 60, on_the_grid(low + high + 12))
    if period > 32000:
        raise ValueError("%d bit/s is too slow for a chip at %d Hz" % (speed, hz))
    return Timing(low, high, period)


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=None, role="controller", speed=100_000,
        hz=60_000_000, ppm=100, stretch_us=10_000, free_us=None, busy_us=100_000, retries=8, address=0x48,
        registers=b""):
    """Puts one side of I2C on one thread. pins: (sda, scl), two of uio0 to uio7, each with its pull-up.
    role: "controller" or "target". Settings of the controller:

    speed       bit/s, up to 1,000,000; the limits of the mode that has this speed are kept
    stretch_us  longest that a target may hold SCL low
    free_us     both wires have to be high this long before a START. Without another controller, leave it alone.
                With one, give more than its longest SCL high time
    busy_us     longest wait for the other controller to finish
    retries     lost arbitrations before the transfer fails, up to 65,534: the count of the chip has 16 bits

    Of the target: address (7 bits); registers, their content at the start, up to 256 bytes; and speed, the fastest
    rate of the controllers that will talk to it. Above 400,000 it takes the line unit of its thread (also with
    unit= at any speed); below, the thread does it alone. The controller never uses a line unit."""
    thread, = threads
    if role not in PINS:
        raise ValueError("role is controller or target")
    sda, scl = pins or PINS[role]
    if sda not in isa.DRIVE_PINS[:8] or scl not in isa.DRIVE_PINS[:8] or sda == scl:
        raise ValueError("SDA and SCL are two different pins of uio0 to uio7")
    names = {"SDA": sda, "SCL": scl}
    if speed <= 0:
        raise ValueError("speed is a rate in bit/s")
    if role == "controller" and unit is not None:
        raise ValueError("the controller takes no line unit")

    if role == "controller":
        source = (HERE / "controller.s").read_text()
        if timing(speed, hz, ppm).high <= HIGH_BY_INSTRUCTIONS:
            # Without the deadline waits their slot pays for the branch after the wait for the fall, and a 0 has
            # no use for the step between.
            source = source.replace("waitt r3", "").replace("bnz zero_up", "bnz fall")
        program = assemble(source, "controller.s", pins=names)
        data = _controller_data(speed, hz, ppm, stretch_us, free_us, busy_us, retries)
    else:
        if not 0 <= address <= 0x7F or len(registers) > 2 * REGISTERS:
            raise ValueError("an address of 7 bits, and at most 256 registers")
        if speed > TARGET_THREAD_SPEED and unit is None:
            unit = thread // 2
        if unit not in (None, thread // 2):
            raise ValueError("thread %d is paired with line unit %d" % (thread, thread // 2))
        program = assemble_file(str(HERE / ("target.s" if unit is None else "target_unit.s")), pins=names)
        content = bytes(registers).ljust(2 * REGISTERS, b"\0")
        data = {ADDRESS: address, HELD: 0, COUNT: 0}
        data.update({REGISTERS + i: content[2 * i] << 8 | content[2 * i + 1] for i in range(REGISTERS)})
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    if unit is None:
        for name in (sda, scl):
            board.pin(name, group=group, cluster=cluster, enable="opendrain")
    else:
        # The inputs 0 and 1 of the eFPGA are SCL and SDA; line 0 drives SDA. SCL is never driven.
        psel = isa.DRIVE_PINS.index(scl) | isa.DRIVE_PINS.index(sda) << 4 | 0xFF00
        board.line_unit(unit, group=group, cluster=cluster, ctrl=0xC5 | 7 << 8, div=1, psel=psel,
                        fabric=str(HERE / "target_unit.v"))
        board.pin(sda, group=group, cluster=cluster, line=(unit, 0), enable="opendrain")
    return program


def _controller_data(speed, hz, ppm, stretch_us, free_us, busy_us, retries):
    if not (0 < stretch_us and 0 <= busy_us and 0 <= retries <= 0xFFFE and (free_us is None or 0 < free_us)):
        raise ValueError("stretch_us, free_us, busy_us or retries out of range")
    low, high, period = timing(speed, hz, ppm)
    # From finding SCL high at the last moment to the end of the high time: the program guarantees some of it by the
    # instructions that follow, and a bit that is read has two looks at SDA in them.
    detect = max(high - 4, 12)
    pause = low + 4                             # not below any setup or hold time of START and STOP, nor tBUF
    free = pause if free_us is None else round(free_us * hz / 1e6)
    # A bit waits B for SCL before the program starts to count the limit: the two together are stretch_us. A slow bit
    # gives up its B early, but not before the slowest pull-up is done, and what it loses there its high time gets.
    limit = round(stretch_us * hz / 1e6)
    release = period - detect - low
    if high <= HIGH_BY_INSTRUCTIONS:
        release += detect - 4       # one deadline, four clocks early for the branch: C is not used
    first = min(release, max(limit // 2, FIRST_WAIT))
    # Until D the thread sleeps even if another controller has pulled SCL low. Put the extra clocks of a slow
    # bit in C, where it waits for the fall. With one deadline it watches SCL as soon as it has read the bit.
    if high > HIGH_BY_INSTRUCTIONS:
        first = min(first, high)
    stretch = max(limit - first - STRETCH_OVERHEAD, 4)
    chunks = max(-(-stretch // 32000), 1)
    busy = round(busy_us * hz / 1e6) // 65536 + 1
    # At the deadline C the program takes a branch before it pulls SCL: four clocks.
    data = {DONE: 0, A: low - 24, B: first, C: detect + release - first - 4, PAUSE: pause, FREE: free,
            CHUNK: -(-stretch // chunks), NCHUNK: chunks, RETRIES: retries, BUSY: busy}
    if not (chunks <= 0xFFFF and free <= 32767 and busy <= 0xFFFF):
        raise ValueError("stretch_us, free_us, busy_us or retries out of range")
    return data


class I2cError(Exception):
    """.command is the place in the list where the transfer ended."""

    def __init__(self, text, command=None):
        super().__init__(text)
        self.command = command


class Nack(I2cError):
    """A byte that was not acknowledged. .address: it was an address. .sent: data bytes acknowledged before it."""

    def __init__(self, text, command, address, sent):
        super().__init__(text, command)
        self.address, self.sent = address, sent


class ArbitrationLost(I2cError):
    pass


class SclHeld(I2cError):
    pass


class SdaStuck(I2cError):
    pass


class BusBusy(I2cError):
    pass


FAILURES = {LOST: (ArbitrationLost, "arbitration lost every time"), SCL_HELD: (SclHeld, "SCL is held low"),
            SDA_STUCK: (SdaStuck, "SDA is held low, also after nine clocks"),
            BUS_BUSY: (BusBusy, "another controller does not end")}


class I2cController:
    """The computer's side of role "controller". thread and cluster as given to add().

    After each transfer, .recovered says that a stuck SDA needed the nine clocks and .lost how many times another
    controller won before this one got through."""

    def __init__(self, link, *, thread=0, cluster=0, patience=1000):
        """patience: longest wait for the thread, in units of 65536 clocks of the chip (1.1 ms at 60 MHz).

        After a TimeoutError the next call waits for the old list, unless a restart dropped it."""
        self.link, self.cluster, self.patience, self.thread = link, cluster, patience, thread
        self.page = isa.data_address(thread)
        self.number = self._get(DONE)
        self.recovered, self.lost = False, 0

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _time(self):
        return self.link.read_word(self.cluster, isa.sys_address("TIMEH"))

    def _timer(self):
        """A function that returns the units of 65536 clocks since this call. TIMEH wraps: call it more than once per
        turn of its 16 bits."""
        passed, last = 0, self._time()

        def since():
            nonlocal passed, last
            now = self._time()
            passed, last = passed + (now - last & 0xFFFF), now
            return passed

        return since

    def _wait(self, previous=False):
        """Waits until the thread has ended the last list that it was given."""
        since = self._timer()
        while self._get(DONE) != self.number:
            if previous:
                # A stop before the thread takes the mail leaves a list to run. After it takes the mail, only
                # a restart can bring it back to idle without advancing DONE. Read DONE again in case it just did.
                flags = self.link.read_word(self.cluster, isa.sys_address("FLAGS"))
                if not flags & (1 << 2 * self.thread):
                    pc = self.link.read_word(self.cluster, isa.sys_address("PC0") + self.thread)
                    if pc == 256 * self.thread + IDLE:
                        self.number = self._get(DONE)
                        return
            if since() > self.patience:
                raise TimeoutError("the I2C thread does not answer: is it running?")

    def _run(self, commands):
        """Runs a list of commands after a START. Returns the words of the list as the thread leaves them."""
        if len(commands) > LIST_SIZE:
            raise ValueError("this transfer needs %d commands and there is room for %d" % (len(commands), LIST_SIZE))
        self._wait(previous=True)       # a call that timed out may have left the thread at work on the page
        self.link.write(self.cluster, self.page + LIST, commands)
        self.number = (self.number + 1) & 0xFFFF
        self.link.write(self.cluster, isa.sys_address("MAIL"), 1 << 2 * self.thread)
        self._wait()
        result, at, self.lost, recovered = self.link.read(self.cluster, self.page + RESULT, 4)
        self.recovered = bool(recovered)
        place = (at & 0xFF) - LIST
        if result == NACK:
            sent = commands[:place + 1]
            start = max((i for i, word in enumerate(sent) if word == REPEATED), default=-1) + 1
            address = place == start or sent[start] >> 11 == 0x1E and place == start + 1
            done = 0 if address else place - start - (2 if sent[start] >> 11 == 0x1E else 1)
            raise Nack("%s not acknowledged" % ("address" if address else "data byte %d" % done), place, address, done)
        if result != OK:
            kind, text = FAILURES[result]
            raise kind(text, place)
        return commands

    def transfer(self, address, write=b"", read=0, ten_bit=False):
        """START, address, the bytes of write, then if read a repeated START and read bytes, and STOP.

        Returns the bytes read. Without write and read only the address goes out, to ask if somebody is there."""
        if not 0 <= address <= (0x3FF if ten_bit else 0x7F) or read < 0:
            raise ValueError("bad address or length")
        # before anything of that size is made
        longest = self.longest_read(len(write), ten_bit) if read else LIST_SIZE - 1 - (2 if ten_bit else 1) - len(write)
        if (read > longest if read else longest < 0):
            raise ValueError("there is room for %d commands" % LIST_SIZE)
        head = [0xF0 | address >> 7 & 0x06, address & 0xFF] if ten_bit else [address << 1]
        commands = []
        if write or not read or ten_bit:
            commands += [byte << 8 | WRITE_MARK for byte in head + list(write)]
            if read:
                commands.append(REPEATED)
        first = len(commands) + 1
        if read:
            commands.append((head[0] | 1) << 8 | WRITE_MARK)
            commands += [READ] * (read - 1) + [READ_LAST]
        commands.append(STOP)
        self._run(commands)
        if not read:
            return b""
        words = self.link.read(self.cluster, self.page + LIST + first, read)
        return bytes(word >> 8 for word in words)

    def longest_read(self, written=1, ten_bit=False):
        """Bytes that one transfer() can read after writing this many. A read alone, to a 7-bit address, needs only
        the address and the STOP."""
        return LIST_SIZE - written - (5 if ten_bit else 4 if written else 2)


class Eeprom24C02:
    """A 24C02 behind an I2cController: 256 bytes, written in pages of 8 that take the chip up to 5 ms each."""
    SIZE, PAGE = 256, 8

    def __init__(self, i2c, address=0x50, write_cycle=10):
        """write_cycle: longest wait for a page to be written, in units of 65536 clocks of the chip."""
        self.i2c, self.address, self.write_cycle = i2c, address, write_cycle

    def _check(self, offset, count):
        if offset < 0 or count < 0 or offset + count > self.SIZE:
            raise ValueError("the 24C02 has 256 bytes")

    def write(self, offset, data):
        self._check(offset, len(data))
        data = bytes(data)
        while data:
            count = min(self.PAGE - offset % self.PAGE, len(data))
            self.i2c.transfer(self.address, bytes([offset]) + data[:count])
            self.wait_ready()
            offset, data = offset + count, data[count:]

    def wait_ready(self):
        """Acknowledge polling: it does not answer to its address while it writes."""
        since = self.i2c._timer()
        while True:
            try:
                self.i2c.transfer(self.address)
                return
            except Nack:
                if since() > self.write_cycle:
                    raise

    def read(self, offset, count):
        self._check(offset, count)
        data = b""
        while len(data) < count:
            piece = min(count - len(data), self.i2c.longest_read())
            data += self.i2c.transfer(self.address, bytes([offset + len(data)]), read=piece)
        return data


class I2cSensor:
    """The computer's side of role "target": the registers that a controller sees. thread and cluster as for add().

    Two registers 2n and 2n+1 are one word of the chip. What one call writes into such a pair reaches a controller as
    a whole: it reads both bytes from the same call."""

    def __init__(self, link, *, thread=0, cluster=0):
        self.link, self.cluster = link, cluster
        self.page = isa.data_address(thread)

    def _check(self, register, count):
        if register < 0 or count < 1 or register + count > 2 * REGISTERS:
            raise ValueError("registers 0 to 255")

    def set(self, register, value):
        """16 bits into the registers register (high byte) and register + 1. register is even. value: 0 to 65535, or
        down to -32768 as two's complement."""
        if register & 1:
            raise ValueError("a value of two bytes starts at an even register")
        if not -0x8000 <= value <= 0xFFFF:
            raise ValueError("a value of 16 bits")
        self.write(register, bytes([value >> 8 & 0xFF, value & 0xFF]))

    def write(self, register, data):
        """A pair that data covers only in half keeps its other byte; do not use that on a pair that a controller
        writes too, because what it writes between the read and the write of the host is lost."""
        self._check(register, len(data))
        first, last = register // 2, (register + len(data) - 1) // 2
        content = bytearray(data)
        if register & 1:
            content[:0] = [self.read(register - 1, 1)[0]]
        if len(content) & 1:
            content += self.read(2 * last + 1, 1)
        words = [content[i] << 8 | content[i + 1] for i in range(0, len(content), 2)]
        self.link.write(self.cluster, self.page + REGISTERS + first, words)

    def read(self, register, count):
        self._check(register, count)
        first, last = register // 2, (register + count - 1) // 2
        words = self.link.read(self.cluster, self.page + REGISTERS + first, last - first + 1)
        content = b"".join(word.to_bytes(2, "big") for word in words)
        return content[register & 1:][:count]

    def written(self):
        """Bytes that controllers have written into registers since the load, modulo 65536."""
        return self.link.read_word(self.cluster, self.page + COUNT)
