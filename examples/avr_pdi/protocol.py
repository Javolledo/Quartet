"""PDI on the wires: the chip as the programmer of a model of an XMEGA, and as the device of a model of a programmer.

Both models are written from chapter 32 of the XMEGA AU manual (Atmel 8331F). They share nothing with the chip."""
from collections import deque
from itertools import pairwise
import os
import random

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import avr_pdi
from avr_pdi import IO_BASE, NVM_KEY, Pdi, PdiDevice, PdiError, add

RTL = os.getenv("CHIP") == "rtl"
WIRES = {"uio0": 0, "uio1": 1}
T_EXT = 1000                    # ns, the longest reset pulse that a data sheet asks for (ATxmega128A4U, table 36-14)
CLOCK_LOST = 100_000            # ns without a clock after which PDI turns off (32.3.2)
KEEPER_NS = 10_000_000          # a pull-up so weak that the wire keeps its last level, as with the bus keeper of the device
NOISE = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def now():
    return get_sim_time("ns")


def bits_of(byte, *, parity=0, stops=(1, 1)):
    data = [byte >> i & 1 for i in range(8)]
    return [0, *data, sum(data) % 2 ^ parity, *stops]


class Uart:
    """Receiver of one bit for each rising edge. stops: how many stop bits it looks at."""

    def __init__(self, stops=2):
        self.stops, self.last, self.bits = stops, 0, None

    def feed(self, bit):
        """None, or (byte, good) at the end of a frame. A BREAK is (None, False)."""
        if self.bits is None:
            if self.last and not bit:
                self.bits = []
            self.last = bit
            return None
        self.bits.append(bit)
        self.last = bit
        if len(self.bits) < 9 + self.stops:
            return None
        bits, self.bits = self.bits, None
        if not any(bits):
            return None, False
        return sum(b << i for i, b in enumerate(bits[:8])), sum(bits[:9]) % 2 == 0 and all(bits[9:])


class Xmega:
    """The device. late: ns from the falling edge of PDI_CLK to its data. It drives a bit only if it changes."""

    def __init__(self, ck, io, *, late=5.0, memory=(), stops=2, seed=0):
        self.ck, self.io, self.late, self.stops = ck, io, late, stops
        self.memory = dict(memory)
        self.random = random.Random(seed)
        self.enabled, self.key_works, self.bad_answers, self.mute = False, True, 0, False
        self.enabled_times = self.breaks = self.errors = self.collisions = 0
        self.seen = []
        self.off()

    def off(self):
        self.enabled, self.cycles = False, 0
        self.csr = {0: 0, 1: 0, 2: 0}
        self.pointer = 0
        self.restart()

    def restart(self):
        self.out, self.level = deque(), 1
        self.sending = self.failed = False
        self.uart = Uart()
        self.repeat = 0
        self.program = self.controller()
        next(self.program)

    def answer(self, data):
        if self.mute:
            return
        guard = [128, 64, 32, 16, 8, 4, 2, 2][self.csr[2] & 7]
        self.out.extend([1] * guard)
        for byte in data:
            bad = self.bad_answers > 0
            self.bad_answers -= bad
            self.out.extend(bits_of(byte, parity=bad, stops=(1,) * self.stops))

    def address(self, address):
        return self.memory.get(address, 0) if self.csr[0] & 2 else 0

    def controller(self):
        def number(count):
            value = 0
            for i in range(count):
                value |= (yield) << 8 * i
            return value

        while True:
            op = yield
            size, code = (op & 3) + 1, op >> 5
            times, self.repeat = self.repeat + 1, 0
            if code in (0, 2):                                          # LDS, STS
                width = (op >> 2 & 3) + 1
                value = yield from number(width)
                self.pointer = self.pointer >> 8 * width << 8 * width | value
            if code in (0, 1, 2, 3):
                if code in (1, 3) and op >> 2 & 3 == 2:
                    if code == 1:
                        self.answer(self.pointer.to_bytes(4, "little")[:size])
                    else:
                        value = yield from number(size)
                        self.pointer = self.pointer >> 8 * size << 8 * size | value
                    continue
                answer = []
                for _ in range(times if code in (1, 3) else 1):
                    for i in range(size):
                        if code in (0, 1):
                            answer.append(self.address(self.pointer + i))
                        else:
                            byte = yield
                            if self.csr[0] & 2:
                                self.memory[self.pointer + i] = byte
                    if code in (1, 3) and op >> 2 & 3 == 1:
                        self.pointer += size
                if answer:
                    self.answer(answer)
            elif code == 4:                                             # LDCS
                value = self.csr.get(op & 15, 0)
                self.answer([int(value == 0x59) if op & 15 == 1 else value])
            elif code == 6:                                             # STCS
                value = yield
                if op & 15 == 0:
                    self.csr[0] &= ~(value & 2)
                elif op & 15 in self.csr:
                    self.csr[op & 15] = value
            elif code == 5:                                             # REPEAT
                self.repeat = yield from number(size)
            else:                                                       # KEY
                value = yield from number(8)
                if value == 0x1289AB45CDD888FF and self.key_works:
                    self.csr[0] |= 2

    async def run(self):
        high_since = now() if self.io.read() else None
        while True:
            edge, data, silence = self.ck.change(), self.io.change(), delay(CLOCK_LOST)
            fired = await First(edge, data, silence)
            if fired is silence:
                if self.ck.read() or self.enabled:
                    if self.enabled:
                        self.off()
                        self.io.release()
                continue
            if fired is data and not self.enabled:
                high_since = now() if self.io.read() else None
                self.cycles = 0
                continue
            if fired is not edge:
                continue
            if self.ck.read():
                self.rising()
            elif not self.enabled:
                held = -1 if high_since is None else now() - high_since
                if self.cycles or T_EXT <= held <= CLOCK_LOST:
                    self.cycles += 1
                    if self.cycles > 16:
                        self.enabled = True
                        self.enabled_times += 1
            elif self.out:
                await delay(self.late)
                self.falling()
            else:
                self.sending = False
                self.io.release()

    def falling(self):
        self.sending, bit = True, self.out.popleft()
        if bit != self.level:
            self.io.drive(bit)
        else:
            self.io.release()
        self.driving, self.level = bit != self.level, bit

    def rising(self):
        if not self.enabled:
            return
        bit = self.io.read()
        if self.sending:
            if not self.driving and bit != self.level:
                self.collisions += 1
                self.restart()
                self.io.release()
                self.failed = True
                self.uart.last = 0
            return
        found = self.uart.feed(bit)
        if found is None:
            return
        byte, good = found
        if byte is None:
            self.breaks += 1
            self.restart()
        elif not good:
            self.errors += 1
            self.failed = True
        elif not self.failed:
            self.seen.append(byte)
            self.program.send(byte)


class Programmer:
    """Gives the clock all the time and sends the bits of a queue. late: ns from its falling edge to its data."""

    def __init__(self, ck, io, *, hz=1e6, low=0.5, late=0.0, time=None):
        self.ck, self.io, self.period, self.low, self.late = ck, io, 1e9 / hz, low, late
        self.time = time or Timebase()
        self.bits, self.driving, self.stopped = deque(), True, False
        self.uart, self.answers, self.idle, self.guards = Uart(), [], 0, []
        self.collide = False            # two BREAKs, the first one from the second stop bit of an answer on

    async def enable(self):
        self.ck.drive(1)
        self.io.drive(1)
        await delay(2 * T_EXT)
        self.driving, self.stopped = True, False
        self.bits.extend([1] * 17)
        self.spawn(self.clock())

    async def clock(self):
        while not self.stopped:
            if self.collide and not self.driving and self.uart.bits and len(self.uart.bits) == 10:
                self.collide = False
                self.bits.extend(([0] * 12 + [1] * 3) * 2)
            bit = self.bits.popleft() if self.bits else (1 if self.driving else None)
            self.ck.drive(0)
            low = self.period * self.low
            if self.late:
                await self.time.wait(self.late)
            if bit is None:
                self.io.release()
            elif bit == "release":
                self.io.release()
                self.driving = False
                self.uart, self.idle = Uart(), 0
                self.uart.last = 1
            else:
                self.io.drive(bit)
                self.driving = True
            await self.time.wait(low - self.late)
            if not self.driving:
                found = self.uart.feed(self.io.read())
                if self.uart.bits == []:
                    self.guards.append(self.idle)
                self.idle = self.idle + 1 if self.uart.bits is None else 0
                if found:
                    self.answers.append(found)
            self.ck.drive(1)
            await self.time.wait(self.period - low)

    def send(self, data, *, listen=False, **kw):
        if not self.driving:
            self.bits.append(1)
        for byte in data:
            self.bits.extend(bits_of(byte, **kw))
        if listen:
            self.bits.append("release")

    def send_break(self, length=12):
        self.bits.extend([1] + [0] * length + [1] * 2)

    async def done(self):
        while self.bits:
            await delay(self.period)

    async def ask(self, data, count, bits=400):
        """Sends an instruction and returns its answer. A byte with a fault is None."""
        self.answers.clear()
        self.send(data, listen=True)
        await self.done()
        for _ in range(bits + count * 30):
            if len(self.answers) >= count:
                break
            await delay(self.period)
        await delay(2 * self.period)
        return [byte if good else None for byte, good in self.answers]

    async def stop(self, ns):
        """PDI_CLK stays high and PDI_DATA goes to its resistor."""
        await self.done()
        self.stopped = True
        await delay(2 * self.period)
        self.io.release()
        await delay(ns)


class Listener:
    """Reads the wires as the decoder of sigrok does: one stop bit. And checks when the chip and the device drive."""

    def __init__(self, chip, *, role, setup=20.0):
        self.ck, self.io = chip.wire("uio0"), chip.wire("uio1")
        self.report, self.setup = chip.report, setup
        self.own = 1 << 4 + isa.DRIVE_PINS.index("uio1")        # the chip drives the wire: see top.sv of the bench
        self.edge = 1.0 if role == "programmer" else 85.0       # ns from the falling edge to the data of the chip
        self.role, self.data, self.edges = role, [], []

    def decode(self):
        uart = Uart(stops=1)
        uart.last = 1
        found = [uart.feed(bit) for bit in self.data]
        return [byte for byte, good in filter(None, found) if good]

    def driving(self):
        return int(self.io.used.value)

    async def run(self):
        fall = changed = -1e9
        period = 0
        ck, io = self.ck.read(), self.io.read()
        while True:
            await First(self.ck.change(), self.io.change())
            await delay(0.001)                                  # after everything that happens in the same instant
            stamp, used, old = now() - 0.001, self.driving(), (ck, io)
            ck, io = self.ck.read(), self.io.read()
            self.edges.append((stamp, ck, io))
            own = used & self.own
            if ck and not old[0]:
                self.data.append(io)
                if own:
                    self.report.at_least("SETUP", stamp - changed, self.setup)
                if own and used & ~self.own:
                    self.report.add("BOTH", "the chip and the device drive PDI_DATA")
            elif old[0] and not ck:
                period, fall = stamp - fall, stamp
            if io != old[1]:
                changed = stamp
                if own and self.data and not ck:
                    self.report.at_most("EDGE", stamp - fall, self.edge)
                elif own and stamp - fall < 2 * period:
                    self.report.add("EDGE", "the chip moves PDI_DATA while PDI_CLK is high")


def noise(board, threads, group=1):
    for thread in threads:
        board.thread(thread, assemble(NOISE), data={0: 0xA55A}, group=group)


def start(chip, role, **kw):
    """The model of the other end, and the listener."""
    chip.pull("uio1", rise_ns=kw.pop("rise_ns", KEEPER_NS))
    ck = chip.wire("uio0", None if role == "programmer" else 1)
    other = (Xmega if role == "programmer" else Programmer)(ck, chip.wire("uio1", 1), **kw)
    listener = Listener(chip, role=role)
    chip.spawn(listener.run())
    if role == "programmer":
        chip.spawn(other.run())
    else:
        other.spawn = chip.spawn
        ck.drive(1)
    return other, listener


MEMORY = {IO_BASE + 0x90 + i: byte for i, byte in enumerate(b"\x1e\x97\x46")}


@cocotb.test()
async def test_programmer(dut):
    """7.5 MHz: key, device ID, write and read back, every kind of load and store, and off."""
    board = Board()
    program = add(board, div=8)
    print(f"RESOURCES programmer: {len(program.words)} program words", flush=True)
    data = random.Random(1).randbytes(20 if RTL else 200)
    async with Chip(dut, WIRES) as chip:
        device, listener = start(chip, "programmer", memory=MEMORY)
        await chip.load(board, {0: program})

        def use(link):
            pdi = Pdi(link)
            pdi.enter()
            assert pdi.read(IO_BASE + 0x90, 3) == b"\x1e\x97\x46"
            assert pdi.ldcs(1) == 1
            pdi.write(IO_BASE + 0x2000, data)
            assert pdi.read(IO_BASE + 0x2000, len(data)) == data
            pdi.sts(IO_BASE + 0x1CA, 0x43)
            assert pdi.lds(IO_BASE + 0x1CA) == 0x43
            if not RTL:
                for size in (1, 2, 3, 4):
                    pdi.sts(0x40 + size, 0x8899AABB >> 8 * (4 - size), size, address_size=1)
                    assert pdi.lds(IO_BASE + 0x140 + size, size) == 0x8899AABB >> 8 * (4 - size)
                assert pdi.transfer([0x2B], 4) == (IO_BASE + 0x144).to_bytes(4, "little")        # LD ptr
            pdi.leave()

        await chip.host(use)
        assert device.enabled_times == 1 and not device.enabled and device.errors == 0, vars(device)
        assert device.seen[:4] == [0xC2, 4, 0xC1, 0x59] and device.seen[4:13] == [0xE0, *NVM_KEY]
        assert [b for b in device.memory.values()][3:3 + len(data)] == list(data)
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()


async def device_session(chip, other, count=40):
    """Everything that a device has to understand. Returns the bytes that the programmer sent and those it got."""
    rng = random.Random(2)
    sent, got = [], []

    async def tell(*data):
        other.send(data)
        sent.extend(data)
        await other.done()

    async def ask(data, answer):
        sent.extend(data)
        found = await other.ask(data, len(answer))
        assert found == list(answer), f"{bytes(data).hex()}: {found}, not {list(answer)}"
        got.extend(answer)

    base = IO_BASE.to_bytes(4, "little")
    await ask([0x82], [0])
    assert other.guards[-1] >= 128, other.guards
    await tell(0xC2, 6)
    await ask([0x82], [6])
    assert 2 <= other.guards[-1] < 40, other.guards
    await ask([0x0C, 0x90, *base[1:]], [0])                     # locked
    await ask([0x80], [0])
    await tell(0xE0, *NVM_KEY)
    await ask([0x80], [2])
    await ask([0x0E, 0x90, *base[1:]], [0x1E, 0x97, 0x46])      # LDS, 3 bytes
    await tell(0xC1, 0x59)
    await ask([0x81], [1])
    data = list(rng.randbytes(count))
    await tell(0x6B, *base)
    await tell(0xA0, count - 1, 0x64, *data)                    # REPEAT, ST *(ptr++)
    await ask([0x2B], (IO_BASE + count).to_bytes(4, "little"))  # LD ptr
    await tell(0x68, 0)                                         # ST ptr, only the lowest byte
    await ask([0xA0, count - 1, 0x24], data)                    # REPEAT, LD *(ptr++)
    await tell(0x68, 1)
    await ask([0xA0, 1, 0x21], data[1:3] * 2)                   # *(ptr), two bytes, twice: the pointer stays
    await tell(0x45, 0x10, 0x00, 0xAB, 0xCD)                    # STS, address of two bytes, data of two
    await ask([0x01, 0x10], [0xAB, 0xCD])
    await ask([0x0C, 0, 1, 0, 1], [0])                          # outside the window
    return sent, got


@cocotb.test()
async def test_device(dut):
    """The chip as the device, at 4 MHz: every instruction, the guard time, the key, and what the computer sees."""
    board = Board()
    program = add(board, role="device", memory=bytes(0x90) + b"\x1e\x97\x46")
    print(f"RESOURCES device: {len(program.words)} program words", flush=True)
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=4e6)
        await chip.load(board, {0: program})
        await other.enable()
        sent, got = await device_session(chip, other, 20 if RTL else 40)

        def look(link):
            chip_side = PdiDevice(link)
            chip_side.tail = 0
            return chip_side.received(), chip_side.registers(), chip_side.counters(), chip_side.read(0x10, 2)

        received, registers, counters, memory = await chip.host(look)
        assert list(received) == sent[-len(received):] and len(received) == len(sent), (len(received), len(sent))
        assert registers == (2, 1, 6) and counters[:2] == (0, 0) and memory == b"\xab\xcd", (registers, counters)
        if not RTL:                                     # more than the ring holds, and nobody reads
            def full(link):
                chip_side = PdiDevice(link)
                chip_side.tail = (chip_side.tail - 142) & 0xFFFF
                return fails(chip_side.received) and not chip_side.received()

            other.send([0xA0, 139, 0x60] + [7] * 140)
            await other.done()
            await delay(5_000)
            assert await chip.host(full)
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()


@cocotb.test()
async def test_device_locks(dut):
    """Any write of STATUS closes the memories, also the 0x00 with which a real programmer leaves (32.7.1, and the
    recordings of an ATxmega128A1). Only the key opens them."""
    board = Board()
    add(board, role="device", memory=b"\x1e")
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=4e6)
        await chip.load(board)
        await other.enable()
        read = [0x0C, *IO_BASE.to_bytes(4, "little")]
        other.send([0xC2, 6])
        for value in (0x00, 0xFD, 0x02, 0xFF):
            other.send([0xC0, value])                           # without the key it opens nothing
            assert await other.ask([0x80], 1) == [0] and await other.ask(read, 1) == [0], value
            other.send([0xE0, *NVM_KEY])
            assert await other.ask([0x80], 1) == [2] and await other.ask(read, 1) == [0x1E], value
            other.send([0xC0, value])
            assert await other.ask([0x80], 1) == [0] and await other.ask(read, 1) == [0], value
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_rates(dut):
    """The programmer from 7.5 MHz to 14.65 kHz, the chip 100 ppm off, and a device that answers soon or late."""
    for div, mid, ppm, late, stops in ((8, 4, 100, 60, 2), (8, 4, -100, 0, 1), (8, 5, 0, 75, 2), (9, 4, 0, 50, 1),
                                       (60, 30, 100, 400, 2), (1875, 900, 0, 5, 2), (4095, 2047, -100, 5, 2)):
        board = Board()
        add(board, div=div, mid=mid)
        async with Chip(dut, WIRES, ppm=ppm) as chip:
            device, listener = start(chip, "programmer", memory=MEMORY, late=late, stops=stops)
            await chip.load(board)
            fast = div < 1000

            def use(link):
                pdi = Pdi(link, div=div)
                pdi.enter(guard=2)
                assert pdi.read(IO_BASE + 0x90, 3) == b"\x1e\x97\x46"
                if fast:
                    assert pdi.read(IO_BASE + 0x90, 128) == b"\x1e\x97\x46" + bytes(125)
                    pdi.leave()
                    pdi.enter(guard=128)
                    assert pdi.read(IO_BASE + 0x91, 1) == b"\x97"
                pdi.leave()

            await chip.host(use)
            assert (device.enabled_times, device.errors, device.enabled) == (1 + fast, 0, False), vars(device)
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_device_rates(dut):
    """The device with programmers from 4 MHz to 14 kHz, off by any amount, with jitter and a clock that is not square."""
    for hz, low, late, ppm, jitter in ((4e6, 0.5, 0, 100, 0), (4.01e6, 0.5, 60, -100, 0), (3.9e6, 0.5, 20, 0, 12),
                                       (3.3e6, 0.4, 0, 0, 5), (2.7e6, 0.7, 100, 100, 5), (997e3, 0.3, 30, 0, 50),
                                       (32e3, 0.5, 0, 0, 1000), (14e3, 0.5, 0, 0, 1000)):
        board = Board()
        add(board, role="device", memory=bytes(0x90) + b"\x1e\x97\x46")
        async with Chip(dut, WIRES, ppm=ppm, aperture_ps=100) as chip:
            other, listener = start(chip, "device", hz=hz, low=low, late=late, time=Timebase(jitter_ns=jitter))
            await chip.load(board)
            await other.enable()
            print(f"PROGRAMMER at {hz:.0f} Hz", flush=True)
            await device_session(chip, other, 100 if hz > 1e6 else 4)
            _, errors, _, stops = await chip.read(0, 0, 4)
            assert errors == 0 and stops <= 1, (hz, errors, stops)
            assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]
            chip.report.clean()


@cocotb.test(skip=RTL)
async def test_neighbours(dut):
    """Three busy threads and a computer that reads all the time do not move an edge of the programmer. The device gives the
    same answers with two."""
    async def edges(busy):
        board = Board()
        add(board, div=8)
        if busy:
            noise(board, (1, 2, 3))
        async with Chip(dut, WIRES) as chip:
            device, listener = start(chip, "programmer", memory=MEMORY)
            await chip.load(board)

            def use(link):
                pdi = Pdi(link)
                pdi.enter()
                pdi.flush()
                listener.edges.clear()
                # One write to the ring: the chip alone decides when each bit goes out.
                assert pdi.transfer(bytes([0x0C]) + (IO_BASE + 0x91).to_bytes(4, "little"), 1) == b"\x97"

            async def read():
                while True:
                    await chip.read(0, 0x100, 8)

            if busy:
                chip.spawn(read())
            await chip.host(use)
            chip.report.clean()
            first = next(i for i, (a, b) in enumerate(pairwise(listener.edges)) if a[2] and not b[2])
            found = listener.edges[first + 1:first + 220]
            return [(round((t - found[0][0]) / chip.period * 1000), ck, io) for t, ck, io in found]

    alone, busy = await edges(False), await edges(True)
    assert len(alone) == 219 and alone == busy

    board = Board()
    add(board, role="device", memory=bytes(0x90) + b"\x1e\x97\x46")
    noise(board, (2, 3))
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=4e6)
        await chip.load(board)
        await other.enable()
        reader = chip.spawn(chip.host(lambda link: [PdiDevice(link).received() for _ in range(40)]))
        await device_session(chip, other)
        await reader
        assert (await chip.read(0, 0, 3))[1:] == [0, 0]
        chip.report.clean()


def fails(function, *args, **kw):
    try:
        function(*args, **kw)
    except PdiError:
        return True
    return False


@cocotb.test(skip=RTL)
async def test_programmer_errors(dut):
    """A wrong parity, no answer, and a device in the middle of an instruction: an error, and after resync() all works."""
    board = Board()
    add(board, div=12)
    async with Chip(dut, WIRES) as chip:
        device, listener = start(chip, "programmer", memory=MEMORY)
        await chip.load(board)

        def works(pdi):
            return pdi.read(IO_BASE + 0x90, 3) == b"\x1e\x97\x46"

        def use(link):
            pdi = Pdi(link, div=12)
            assert fails(pdi.ldcs, 0), "the device is not on"
            pdi.enter()
            assert works(pdi)
            device.bad_answers = 1
            assert fails(pdi.ldcs, 0)
            pdi.resync()
            assert works(pdi)
            device.mute = True
            assert fails(pdi.read, IO_BASE, 5)
            device.mute = False
            pdi.resync()
            assert works(pdi)
            for part in (b"\xe0\x01\x02", b"\x4f\x00", b"\xa1\x05"):
                pdi.send(part)
                pdi.resync()
                assert works(pdi), part
            device.key_works = False
            pdi.leave()
            assert fails(pdi.enter, tries=3), "no key"

        await chip.host(use)
        assert device.breaks == 10 and device.errors == 0, (device.breaks, device.errors)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_programmer_stops(dut):
    """The thread is stopped and started in a write, somebody pulls the line low before an answer, and the computer comes
    too late for a long answer: what is wrong is an error, and after resync() all works."""
    board = Board()
    add(board, div=8)
    data = random.Random(6).randbytes(40)
    async with Chip(dut, WIRES) as chip:
        memory = MEMORY | {IO_BASE + 0x100 + i: byte for i, byte in enumerate(data * 10)}
        device, listener = start(chip, "programmer", memory=memory)
        await chip.load(board)
        await chip.host(lambda link: Pdi(link).enter())
        cuts = 0

        def write(link):
            pdi = Pdi(link)
            pdi.write(IO_BASE + 0x2000, data)
            pdi.flush()

        for at in range(10_000, 130_000, 9_700):
            device.memory.update({IO_BASE + 0x2000 + i: 0 for i in range(40)})
            job = chip.spawn(chip.host(lambda link: fails(write, link)))
            await delay(at)
            await chip.stop(0)
            await delay(at // 3)
            await chip.start(0)
            cut = await job
            cuts += cut
            read = await chip.host(lambda link: (Pdi(link).resync(), Pdi(link).read(IO_BASE + 0x2000, 40))[1])
            wanted = data if not cut else data[:next((i for i in range(40) if read[i] != data[i]), 40)].ljust(40, b"\0")
            assert read == wanted, (at, cut)
        assert 2 < cuts < 12, cuts

        def slow(link):
            pdi = Pdi(link)
            pdi.send(b"\x6b" + (IO_BASE + 0x100).to_bytes(4, "little") + b"\xa1\x8f\x01\x24", listen=True)
            for _ in range(500):
                link.read_word(0, isa.sys_address("TIMEL"))
            assert fails(pdi.receive, 400), "128 bytes fit"
            pdi.resync()
            assert pdi.read(IO_BASE + 0x90, 3) == b"\x1e\x97\x46"
            assert pdi.transfer([0x6B, 0, 1, 0, 1, 0xA0, 127, 0x24], 128) == (data * 10)[:128]

        await chip.host(slow)
        pulse = chip.wire("uio1", 2)
        job = chip.spawn(chip.host(lambda link: fails(Pdi(link).ldcs, 2)))
        while not device.out:
            await delay(50)
        await chip.wire("uio0").falling()
        pulse.drive(0)
        await delay(130)
        pulse.drive(1)                                  # the wire keeps its level: somebody has to raise it again
        await delay(130)
        pulse.release()
        assert await job
        assert await chip.host(lambda link: (Pdi(link).resync(), Pdi(link).ldcs(2))[1]) == 4
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_device_errors(dut):
    """Every wrong frame stops the device until a BREAK. BREAKs of 12 to 30 bits are one BREAK and no byte."""
    board = Board()
    add(board, role="device", locked=False, memory=b"\x5a\xc3")
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=2e6)
        await chip.load(board)
        await other.enable()
        read = [0x0C, *IO_BASE.to_bytes(4, "little")]
        assert await other.ask([0xC2, 5, *read], 1) == [0x5A]

        async def counters():
            await delay(5_000)
            return tuple(await chip.read(0, avr_pdi.ERRORS, 3))

        errors = 0
        _, _, stops = await counters()
        for kw in ({"parity": 1}, {"stops": (0, 1)}, {"stops": (1, 0)}, {"stops": (0, 0)}):
            for before in ([], [0x4C, 0], [0xE0, 1, 2], [0xA0]):
                other.send(before)
                other.send([0x65], **kw)
                errors += 1
                assert await other.ask(read, 1, bits=60) == [], kw
                other.send_break()
                assert await other.ask(read, 1) == [0x5A], kw
                assert await counters() == (errors, errors, stops), (kw, before)
        breaks = errors
        for length in range(12, 31):
            other.send([0x6B, 1])                       # an instruction that the BREAK cuts
            other.send_break(length)
            breaks += 1
            assert await other.ask(read, 1) == [0x5A], length
            assert await counters() == (errors, breaks, stops), length
        other.bits.extend([0, 1, 1])                    # one low bit: byte 0xFF with a wrong parity
        assert await other.ask(read, 1, bits=60) == []
        other.send_break()
        assert await other.ask([0x82], 1) == [5]
        # The clock stops: for 60 us nothing happens, and after 300 us the device begins again.
        for silence, guard in ((60_000, 5), (300_000, 0)):
            await other.stop(silence)
            await other.enable()
            assert await other.ask([0x82], 1) == [guard], silence
            stops += not guard
            assert (await counters())[2] == stops
        # The computer stops the thread and starts it again.
        other.send([0xC2, 5])
        for at in range(0, 12_000, 700):
            other.send([0x6B, 0, 0, 0, 0])
            await other.done()
            other.send([0x64] * 9)                      # ST *(ptr++), wherever it begins again
            await delay(at)
            await chip.stop(0)
            await delay(20_000)
            await chip.start(0)
            await delay(20_000)
            other.send_break()
            assert await other.ask(read, 1) == [0x5A], at
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_collision(dut):
    """keeper=True: it drives only the bits that change, and a BREAK in the middle of an answer stops it."""
    board = Board()
    add(board, role="device", keeper=True, memory=bytes(0x90) + b"\x1e\x97\x46")
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=1e6, late=100)
        await chip.load(board)
        await other.enable()
        await device_session(chip, other)
        read = [0x6B, *IO_BASE.to_bytes(4, "little"), 0xA0, 99, 0x24]
        other.send([0x4C, *IO_BASE.to_bytes(4, "little"), 0])
        for _ in range(3):
            other.collide = True
            other.send([0x6B, *(IO_BASE + 0x40).to_bytes(4, "little"), 0xA0, 30, 0x24], listen=True)
            while other.collide:
                await delay(1_000)
            await other.done()
            assert len(other.answers) < 3
            assert await other.ask([0x0C, 0x91, *IO_BASE.to_bytes(4, "little")[1:]], 1) == [0x97]
        errors, breaks = await chip.read(0, avr_pdi.ERRORS, 2)
        assert (errors, breaks) == (3, 3), (errors, breaks)
        chip.report.expect("BOTH")          # it was the programmer that broke in


@cocotb.test()
@cocotb.parametrize(keeper=[False, True], late=[112] if RTL else [0, 60, 112])
async def test_break_in_guard(dut, keeper, late):
    """The programmer gives up a read while the device counts its guard time, 128 bits: `late` bits after the instruction
    it sends two BREAKs and another read. All is aborted (32.5.4), and the only answer is that of the second read."""
    board = Board()
    add(board, role="device", locked=False, keeper=keeper, memory=b"\x5a\xc3\x11\x22")
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=4e6 if RTL else 1e6)
        await chip.load(board)
        await other.enable()
        base = IO_BASE.to_bytes(4, "little")
        for size in (1, 4):                             # with late=112 the first answer already waits in the line unit
            assert await other.ask([0x0C, *base], 1) == [0x5A]
            other.send([0x0B + size, *base])
            other.bits.extend([1] * late)
            other.send_break()
            other.send_break()
            assert await other.ask([0x0C, 1, *base[1:]], 1, bits=700) == [0xC3]
            await delay(300 * other.period)
            assert len(other.answers) == 1, other.answers
        assert tuple(await chip.read(0, avr_pdi.ERRORS, 2)) == (0, 4)
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_both_ends(dut):
    """The programmer of one line unit and the device of the other, on the same two wires, at 4 MHz."""
    board = Board()
    add(board, role="device", memory=bytes(0x90) + b"\x1e\x97\x46")
    add(board, threads=(2,), group=1, pins=("uio2", "uio3"), div=15)
    data = random.Random(5).randbytes(100)
    async with Chip(dut, {"uio0": 0, "uio1": 1, "uio2": 0, "uio3": 1}) as chip:
        chip.pull("uio1", rise_ns=1000)
        await chip.load(board)

        def use(link):
            pdi, device = Pdi(link, thread=2, div=15), PdiDevice(link)
            for guard in (128, 2):
                pdi.enter(guard=guard)
                assert pdi.read(IO_BASE + 0x90, 3) == b"\x1e\x97\x46"
                device.received()
                pdi.write(IO_BASE, data)
                assert pdi.read(IO_BASE, 100) == data == device.read(0, 100)
                assert device.received()[:8] == b"\x6b" + IO_BASE.to_bytes(4, "little") + b"\xa0\x63\x64"
                device.write(0x90, b"\x1e\x97\x46")
                pdi.leave()
            return device.counters(), device.registers()

        counters, registers = await chip.host(use)
        assert counters[:2] == (0, 0) and registers == (0, 0, 0), (counters, registers)


@cocotb.test()
async def test_planted_error(dut):
    """A programmer that forgets a stop bit, and a device that changes one bit. The other end notices."""
    board = Board()
    add(board, div=8, defines={"LAST_BIT": 10})
    async with Chip(dut, WIRES) as chip:
        device, listener = start(chip, "programmer", memory=MEMORY)
        await chip.load(board)

        def use(link):
            pdi = Pdi(link)
            pdi.enable()
            pdi.stcs(2, 4)
            pdi.flush()

        await chip.host(use)
        assert device.enabled_times == 1 and device.errors > 0, vars(device)

    board = Board()
    add(board, role="device", defines={"FLIP": 1 << 4})
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=4e6)
        await chip.load(board)
        await other.enable()
        assert await other.ask([0x80], 1) == [None]


@cocotb.test()
async def test_device_old_events(dut):
    """A byte (LU.RXF) or collision (LU.EV0) seen while stopped is discarded on restart; the next command works."""
    board = Board()
    add(board, role="device", locked=False, keeper=True, memory=b"\x5a\xc3")
    async with Chip(dut, WIRES) as chip:
        other, listener = start(chip, "device", hz=500e3, late=100)
        await chip.load(board)
        await other.enable()
        assert await other.ask([0xC2, 5, 0x82], 1) == [5]

        # Old LU.RXF: a byte arrives while thread 0 is stopped
        await chip.stop(0)
        other.send([0xC1])                              # STCS RESET without its operand
        await other.done()
        await delay(5_000)
        await chip.start(0)
        await delay(5_000)
        assert await other.ask([0x82], 1) == [0], "old LU.RXF consumed or broke the first command after restart"
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]

        # Old LU.EV0: a collision happens on the second stop bit of a 1-byte answer while thread 0 is stopped
        other.send([0xC2, 6])                           # short guard time (2 bits)
        await other.done()
        base = IO_BASE.to_bytes(4, "little")
        other.collide = True                            # drives 0 on the second stop bit (keeper released wire)
        other.send([0x0C, *base], listen=True)
        await other.done()
        while other.driving or other.uart.bits is None: # wait until start bit of answer is seen (byte is in LU)
            await delay(500)
        await chip.stop(0)                              # stops thread 0 before bit 10 (~20 us at 500 kHz)
        while other.collide:
            await delay(500)
        await other.done()
        await delay(5_000)
        flags = await chip.read(0, isa.sys_address("FLAGS"))
        assert flags & 0x0400, f"expected LU.EV0 set, FLAGS={flags:04x}"
        await chip.start(0)
        await delay(5_000)
        assert await other.ask([0x82], 1) == [0], "old LU.EV0 made the restarted device go deaf"
        assert await chip.read(0, avr_pdi.ERRORS) == 0
        chip.report.clean()
