"""Tests of the I2C programs against the device models. The host side is i2c.py, as with the real chip.

Wire 0 is SDA and wire 1 SCL. The checker of the device library listens in every test."""
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange, First

import i2c as lib
from bench import Chip
from common import Timebase, delay
from devices.i2c import device
from quartet import isa
from quartet.fabric import compile_file
from quartet.asm import assemble
from quartet.board import Board

HERE = Path(__file__).parent
MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
HZ = 60_000_000
SDA, SCL = "uio0", "uio1"
TSDA, TSCL = "uio2", "uio3"                             # the target's pins
ROUTES = {SDA: 0, SCL: 1}
SPEEDS = [100_000, 400_000, 1_000_000]
MODE = {100_000: "standard", 400_000: "fast", 1_000_000: "fast_plus"}
RISE = {100_000: 1000, 400_000: 300, 1_000_000: 120}    # the largest that UM10204 allows
SENSOR, EEPROM = 0x48, 0x50


def mode_of(speed):
    return "standard" if speed <= 100_000 else "fast" if speed <= 400_000 else "fast_plus"


class Saboteur:
    """A third driver on the bus, which does what no model does: holds a wire at a chosen place."""

    def __init__(self, chip):
        self.sda, self.scl = chip.wire(SDA, 3), chip.wire(SCL, 3)
        self.chip = chip

    async def hold_at_clock(self, pin, clock, ns):
        """Pulls pin low from the fall number `clock` of SCL (0 is the one of the START) for ns."""
        for _ in range(clock + 1):
            await self.scl.falling()
        pin.drive(0)
        await delay(ns)
        pin.release()

    async def hold_until_pulses(self, pulses):
        """SDA low until SCL has risen this many times."""
        self.sda.drive(0)
        for _ in range(pulses):
            await self.scl.rising()
        await self.scl.falling()
        self.sda.release()


class Bench:
    """One chip with the controller on wires 0 and 1, a checker on them and the targets that a test asks for."""

    def __init__(self, chip, speed=100_000, rise_ns=None, check=True, **settings):
        self.chip, self.speed = chip, speed
        self.mode = mode_of(speed)
        self.settings = dict(speed=speed, **settings)
        rise_ns = RISE[speed] if rise_ns is None else rise_ns
        chip.pull(SDA, rise_ns=rise_ns)
        chip.pull(SCL, rise_ns=rise_ns)
        self.checker = device.I2cChecker(chip.wire(SDA), chip.wire(SCL), chip.report, mode=self.mode)
        if check:
            chip.spawn(self.checker.run())

    def sensor(self, address=SENSOR, slot=0, **options):
        options.setdefault("mode", self.mode)
        target = device.I2cRegisterSensor(self.chip.wire(SDA, slot), self.chip.wire(SCL, slot), address, **options)
        self.chip.spawn(target.run())
        return target

    def eeprom(self, slot=1, **options):
        target = device.I2cEeprom24C02(self.chip.wire(SDA, slot), self.chip.wire(SCL, slot), EEPROM, mode=self.mode,
                                       **options)
        self.chip.spawn(target.run())
        return target

    async def load(self, board=None, sources=None):
        board = board or Board()
        program = lib.add(board, **self.settings)
        await self.chip.load(board, sources)
        thread = self.settings.get("threads", (0,))[0]
        self.i2c = await self.chip.host(lambda link: lib.I2cController(link, thread=thread, patience=200))
        return program

    async def host(self, function, *args):
        return await self.chip.host(lambda _: function(*args))

    async def transfer(self, *args, **kwargs):
        return await self.chip.host(lambda _: self.i2c.transfer(*args, **kwargs))

    async def fails(self, kind, *args, **kwargs):
        try:
            await self.transfer(*args, **kwargs)
        except kind as error:
            return error
        raise AssertionError("no %s" % kind.__name__)

    async def word(self, address):
        return await self.chip.read(0, address)


def heads(checker):
    """What the checker has seen: for each transaction, for each segment, (first byte, data, acknowledges)."""
    return [[(s.head, bytes(s.data), "".join("A" if a else "N" for a in s.acks)) for s in t]
            for t in checker.transactions]


def pattern(n, seed=1):
    return bytes((seed * 37 + i * 91 + (i >> 3)) & 0xFF for i in range(n))


# --------------------------------------------------------------------------------------------- controller, case 1

@cocotb.test()
@cocotb.parametrize(speed=SPEEDS if MODEL else [400_000, 1_000_000])
async def use(dut, speed):
    """Case 1: a 24C02 written across pages, with its write cycle, and read back; a sensor with 7 and 10 bits."""
    cycle = 5e6 if MODEL else 0.3e6                     # 5 ms is the longest of the part; RTL is slow
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed)
        eeprom = bench.eeprom(write_cycle_ns=cycle)
        sensor = bench.sensor(registers={5: 0xA5, 6: 0x3C})
        ten = bench.sensor(0x2A5, slot=2, ten_bit=True, registers={0: 0x11, 1: 0x22})
        await bench.load()
        data = pattern(13 if MODEL else 6, 3)

        def talk(link):
            memory = lib.Eeprom24C02(bench.i2c)
            memory.write(0x05, data)
            return memory.read(0x05, len(data))
        assert await chip.host(talk) == data
        assert eeprom.memory[5:5 + len(data)] == data and eeprom.memory[4] == 0xFF

        assert await bench.transfer(SENSOR, [5], read=2) == b"\xa5\x3c"
        assert await bench.transfer(SENSOR, [1, 0x5A, 0xC3]) == b""
        assert await bench.transfer(SENSOR, read=1) == bytes([sensor.registers[sensor.pointer - 1]])
        assert sensor.registers[1:3] == b"\x5a\xc3"
        assert await bench.transfer(0x2A5, [0], read=2, ten_bit=True) == b"\x11\x22"
        await bench.transfer(0x2A5, [7, 0x77], ten_bit=True)
        assert ten.registers[7] == 0x77
        await delay(10_000)

        seen = heads(chip_checker := bench.checker)
        assert [(SENSOR << 1, b"\x05", "AA"), (SENSOR << 1 | 1, b"\xa5\x3c", "AAN")] in seen
        assert [(SENSOR << 1, b"\x01\x5a\xc3", "AAAA")] in seen
        assert [(0xF4, b"\xa5\x00", "AAA"), (0xF5, b"\x11\x22", "AAN")] in seen, seen[-3:]
        assert [(0xF4, b"\xa5\x07\x77", "AAAA")] in seen
        writes = [t[0] for t in seen if t[0][0] == EEPROM << 1 and len(t[0][1]) > 1 and len(t) == 1]
        assert [(w[1][0], len(w[1]) - 1) for w in writes] == ([(5, 3), (8, 8), (16, 2)] if MODEL
                                                              else [(5, 3), (8, 3)]), writes
        assert any(t[0][2] == "N" for t in seen), "acknowledge polling never found it busy"
        assert chip_checker is bench.checker
        chip.report.clean()


# --------------------------------------------------------------------------------------------- controller, case 2

class Edges:
    """Times of the edges of SCL."""

    def __init__(self, chip):
        self.falls, self.rises = [], []
        chip.spawn(self._run(chip.wire(SCL)))

    async def _run(self, scl):
        while True:
            await scl.change()
            (self.rises if scl.read() else self.falls).append(get_sim_time("ns"))

    def bit_periods(self):
        """Falls to falls inside the bytes of one write transfer. Fall 0 is the one of the START, and each byte has
        nine clocks; the first of them holds the gap in which the thread takes the next command."""
        falls = self.falls
        return [falls[i + 1] - falls[i] for i in range(1, len(falls) - 1) if i % 9]


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS, rise=["max", "none"], ppm=[-100, 0, 100])
async def limits(dut, speed, rise, ppm):
    """Case 2: the three speeds with the slowest pull-up of the mode and with none, the chip at 100 ppm."""
    async with Chip(dut, ROUTES, ppm=ppm) as chip:
        bench = Bench(chip, speed, rise_ns=RISE[speed] if rise == "max" else 0)
        sensor = bench.sensor()
        edges = Edges(chip)
        await bench.load()
        data = pattern(16, 5) + b"\x00\xff\x55\xaa"
        await bench.transfer(SENSOR, bytes([0]) + data)
        periods = edges.bit_periods()
        assert await bench.transfer(SENSOR, [0], read=len(data)) == data
        await delay(10_000)
        assert sensor.registers[:len(data)] == data
        chip.report.clean()
        print("speed %d rise %s ppm %d: period %.1f to %.1f ns" % (speed, rise, ppm, min(periods), max(periods)),
              flush=True)
        assert max(periods) < 1.15 * 1e9 / speed, sorted(periods)[-5:]


MEASURED = {}


async def rate_of(dut, speed, rise_ns, ppm_setting, count=100):
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, rise_ns=rise_ns, ppm=ppm_setting)
        sensor = bench.sensor()
        edges = Edges(chip)
        await bench.load()
        await bench.transfer(SENSOR, bytes([0]) + bytes([0xFF] * count))     # every bit a 1: the longest path
        periods = edges.bit_periods()
        await bench.transfer(SENSOR, [0], read=count)
        await delay(10_000)
        assert sensor.registers[:count] == bytes([0xFF] * count)
        chip.report.clean()
        return 1e6 / (sum(periods) / len(periods))


@cocotb.test(skip=model_only)
async def slowest(dut):
    """Case 2: the deadlines of a thread reach 32,000 clocks, so a bit cannot take longer."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 1_900, rise_ns=1000)
        sensor = bench.sensor()
        await bench.load()
        await bench.transfer(SENSOR, [30, 0x5A])
        assert sensor.registers[30] == 0x5A
        chip.report.clean()
    try:
        lib.add(Board(), speed=1_800)
    except ValueError:
        return
    raise AssertionError("1,800 bit/s was accepted")


@cocotb.test(skip=model_only)
async def fastest(dut):
    """Case 2: the bit rate inside a byte. At 1 MHz the 15 instructions of a bit are all that there is: a slow pull-up
    makes the bits that read SDA one instruction longer."""
    for rise in (0, 40, 80, 120):
        rate = await rate_of(dut, 1_000_000, rise, 0)
        print("1 MHz, ppm=0, rise %3d ns: %.1f kbit/s" % (rise, rate), flush=True)
        MEASURED[rise] = rate
    default = [await rate_of(dut, speed, RISE[speed], 100) for speed in SPEEDS]
    print("default settings, largest rise: %s kbit/s" % ", ".join("%.1f" % r for r in default), flush=True)
    text = readme_text()
    for claim in ("%.1f, %.1f and %.1f kbit/s" % tuple(default), "%.0f kbit/s" % MEASURED[0],
                  "%.0f kbit/s" % MEASURED[120]):
        assert claim in text, claim


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS)
async def sustained(dut, speed):
    """Bytes per second of a long stream with the host on its 8 MHz port: the longest reads and writes one after
    another."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed)
        sensor = bench.sensor()
        await bench.load()
        count, rounds = bench.i2c.longest_read(), 2 if speed == 100_000 else 4
        data = pattern(count, 7)
        rates = []
        for direction in ("write", "read"):
            start = get_sim_time("us")
            for _ in range(rounds):
                if direction == "write":
                    await bench.transfer(SENSOR, b"\0" + data)
                else:
                    assert len(await bench.transfer(SENSOR, [0], read=count)) == count
            rates.append(rounds * count / (get_sim_time("us") - start) * 1e6)
        await delay(10_000)
        assert sensor.registers[:count] == data
        chip.report.clean()
        print("sustained at %d: write %.0f B/s, read %.0f B/s" % (speed, *rates), flush=True)
        if speed == 1_000_000:
            claim = "%.0f and %.0f kB/s" % (rates[0] / 1000, rates[1] / 1000)
            assert claim in readme_text(), claim


# --------------------------------------------------------------------------------------------- controller, case 3

# START, address and register written, repeated START, address, two bytes read, STOP
CLOCKS = 1 + 2 * 9 + 1 + 3 * 9 + 1


async def write_then_read(bench):
    return await bench.transfer(SENSOR, [3], read=2)


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS)
async def stretch_everywhere(dut, speed):
    """A stretch at every clock of a transfer, one at a time: START, every bit and acknowledge, repeated START, STOP."""
    hold_ns = {100_000: 23_000, 400_000: 7_300, 1_000_000: 3_100}[speed]
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed)
        sensor = bench.sensor(registers={3: 0x96, 4: 0x0F})
        saboteur = Saboteur(chip)
        await bench.load()
        for clock in range(CLOCKS - 1):
            holder = chip.spawn(saboteur.hold_at_clock(saboteur.scl, clock, hold_ns + 67 * clock))
            assert await write_then_read(bench) == b"\x96\x0f", clock
            await holder
        await delay(10_000)
        assert len(bench.checker.transactions) == CLOCKS - 1 and sensor.pointer == 5
        chip.report.clean()


@cocotb.test(skip=model_only)
async def stretch_by_the_target(dut):
    """The stretching of the sensor model: at each of the nine clocks of every byte, short and long."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000)
        sensor = bench.sensor(registers={3: 0x96, 4: 0x0F})
        await bench.load()
        for position in range(9):
            for ns in (1_500, 90_000, 1_200_000):       # the last one is longer than a chunk of the wait
                sensor.stretch = {position: ns}
                assert await write_then_read(bench) == b"\x96\x0f", (position, ns)
        sensor.stretch = {i: 2_000 + 111 * i for i in range(9)}
        assert await write_then_read(bench) == b"\x96\x0f"
        await delay(10_000)
        chip.report.clean()


@cocotb.test(skip=model_only)
async def stretch_too_long(dut):
    """Longer than the limit, at every clock: the host learns it once, and the next transfer works."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, check=False, stretch_us=100)
        bench.sensor(registers={3: 0x96, 4: 0x0F})
        saboteur = Saboteur(chip)
        await bench.load()
        recovered = 0
        for clock in range(CLOCKS - 1):
            holder = chip.spawn(saboteur.hold_at_clock(saboteur.scl, clock, 450_000))
            start = get_sim_time("us")
            await bench.fails(lib.SclHeld, SENSOR, [3], read=2)
            assert get_sim_time("us") - start < 300, "the limit is 100 us"
            await holder
            assert await write_then_read(bench) == b"\x96\x0f", clock
            recovered += bench.i2c.recovered
            assert await chip.read(0, isa.sys_address("ERR")) == 0
        print("the nine clocks were needed after %d of %d aborted transfers" % (recovered, CLOCKS - 1), flush=True)
        assert recovered                                # the sensor was left holding SDA in the middle of a read
        checker = device.I2cChecker(chip.wire(SDA), chip.wire(SCL), chip.report, mode="fast")
        chip.spawn(checker.run())
        assert await write_then_read(bench) == b"\x96\x0f"
        await delay(10_000)
        assert len(checker.transactions) == 1
        chip.report.clean()


@cocotb.test(skip=model_only)
async def held_between_transfers(dut):
    """SCL or SDA low between a STOP and the next START: a short hold is waited out, a long one is an error, and a stuck
    SDA takes the nine clocks of UM10204 3.1.16."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, check=False, stretch_us=100)
        sensor = bench.sensor(registers={3: 0x96, 4: 0x0F})
        saboteur = Saboteur(chip)
        await bench.load()
        assert await write_then_read(bench) == b"\x96\x0f"

        for pin in (saboteur.scl, saboteur.sda):
            pin.drive(0)

            async def release(pin=pin):
                await delay(60_000)
                pin.release()
            chip.spawn(release())
            start = get_sim_time("us")
            assert await write_then_read(bench) == b"\x96\x0f"
            assert get_sim_time("us") - start > 55 and not bench.i2c.recovered

        saboteur.scl.drive(0)
        await bench.fails(lib.SclHeld, SENSOR)
        assert await bench.host(bench.i2c._get, lib.AT) == lib.LIST
        saboteur.scl.release()
        assert await write_then_read(bench) == b"\x96\x0f"

        for pulses in range(1, 10):                     # released after that many clocks
            holder = chip.spawn(saboteur.hold_until_pulses(pulses))
            assert await write_then_read(bench) == b"\x96\x0f", pulses
            assert bench.i2c.recovered
            await holder
            assert await write_then_read(bench) == b"\x96\x0f" and not bench.i2c.recovered

        saboteur.sda.drive(0)                           # for ever
        sensor.pointer = 0
        edges = Edges(chip)
        await bench.fails(lib.SdaStuck, SENSOR, [3], read=2)
        assert len(edges.falls) == 10, edges.falls      # nine clocks and the one of the STOP
        saboteur.sda.release()
        assert await write_then_read(bench) == b"\x96\x0f"
        assert await chip.read(0, isa.sys_address("ERR")) == 0
        chip.report.clean()


@cocotb.test(skip=model_only)
async def bus_busy(dut):
    """Another controller that never ends: the host learns it, and afterwards the bus works."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, check=False, stretch_us=100, busy_us=2_000, free_us=8)
        bench.sensor(registers={3: 0x96, 4: 0x0F})
        saboteur = Saboteur(chip)
        await bench.load()

        async def clock():
            while True:
                saboteur.scl.drive(0)
                await delay(5_000)
                saboteur.scl.release()
                await delay(5_000)
        task = chip.spawn(clock())
        start = get_sim_time("us")
        await bench.fails(lib.BusBusy, SENSOR)
        assert 2_000 < get_sim_time("us") - start < 5_000
        task.cancel()
        saboteur.scl.release()
        assert await write_then_read(bench) == b"\x96\x0f"


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS)
async def not_acknowledged(dut, speed):
    """NACK of the address, of the second address byte of 10 bits and of the data at several places."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed)
        sensor = bench.sensor(read_only=(13,))
        bench.sensor(0x2A5, slot=2, ten_bit=True)
        eeprom = bench.eeprom(write_cycle_ns=1e6)
        await bench.load()

        for read in (0, 2):
            error = await bench.fails(lib.Nack, 0x23, [1, 2], read=read)
            assert error.address and error.command == 0
        error = await bench.fails(lib.Nack, 0x23, read=4)
        assert error.address and error.command == 0
        error = await bench.fails(lib.Nack, 0x2A6, [1], ten_bit=True)      # the first byte is acknowledged
        assert error.address and error.command == 1, error.command

        for k in (1, 2, 3, 5):                          # register 13 refuses: the data byte k after the register number
            error = await bench.fails(lib.Nack, SENSOR, [13 - k + 1] + [0xEE] * (k - 1) + [0x99] + [1, 2])
            assert not error.address and error.sent == k, (k, error.sent)
        error = await bench.fails(lib.Nack, SENSOR, [13, 0x99])            # the last byte of the list
        assert not error.address and error.sent == 1
        assert sensor.registers[13] == 0

        await bench.transfer(EEPROM, [0, 0x12])         # busy now: its address is not acknowledged
        error = await bench.fails(lib.Nack, EEPROM, [0], read=1)
        assert error.address
        await bench.host(lib.Eeprom24C02(bench.i2c).wait_ready)
        assert eeprom.memory[0] == 0x12
        assert await bench.transfer(EEPROM, [0], read=1) == b"\x12"
        await delay(10_000)
        assert await chip.read(0, isa.sys_address("ERR")) == 0
        chip.report.clean()


class Rival(device.I2cController):
    """A controller that starts together with ours, so that the bits decide who goes on. slot: its driver."""

    def __init__(self, chip, mode, late_ns=0, slot=2):
        super().__init__(chip.wire(SDA, slot), chip.wire(SCL, slot), mode)
        self.late_ns = late_ns

    async def _start(self):
        await self.sda.wait_level(0)                    # the START of the chip
        if self.late_ns:
            await delay(self.late_ns)
        self.bus.sync()
        await self._hold_start()


@cocotb.test()
async def slower_controller(dut):
    """The other controller ends the high time first. The first data bit decides who goes on."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 200_000, rise_ns=0, free_us=8)
        sensor = bench.sensor()
        await bench.load()
        rival = Rival(chip, "fast")
        other = chip.spawn(rival.transfer(SENSOR, [9, 0]))
        await bench.transfer(SENSOR, [9, 0xFF])
        assert not (await other).arbitration_lost
        assert bench.i2c.lost == 1 and sensor.registers[9] == 0xFF
        assert heads(bench.checker) == [[(SENSOR << 1, bytes([9, value]), "AAA")] for value in (0, 0xFF)]
        chip.report.clean()


@cocotb.test()
async def shared_repeated_start(dut):
    """Both read the same two bytes. Neither loses the bus at the repeated START."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, rise_ns=0, free_us=8)
        bench.sensor(registers={3: 0x96, 4: 0x0F})
        await bench.load()
        rival = Rival(chip, "fast")
        other = chip.spawn(rival.transfer(SENSOR, [3], 2))
        got = await bench.transfer(SENSOR, [3], read=2)
        assert got == bytes((await other).data) == bytes([0x96, 0x0F])
        assert bench.i2c.lost == 0
        chip.report.clean()


# (our transfer, theirs): the first difference decides, and theirs has the 0 there.
def arbitration_cases():
    cases = {}
    for bit in range(1, 8):                             # 7 to 1 of the address byte
        cases["address bit %d" % bit] = ((0x7F, [], 0), (0x7F ^ 1 << bit - 1, [], 0))
    cases["read against write"] = ((SENSOR, [], 1), (SENSOR, [5], 0))
    for bit in (7, 4, 1, 0):
        cases["data bit %d" % bit] = ((SENSOR, [9, 0xFF, 0x33], 0), (SENSOR, [9, 0xFF ^ 1 << bit, 0x44], 0))
    cases["last bit of the last byte"] = ((SENSOR, [9, 0x55], 0), (SENSOR, [9, 0x54], 0))
    cases["our NACK against their ACK"] = ((SENSOR, [], 1), (SENSOR, [], 3))
    cases["repeated START against data"] = ((SENSOR, [9], 1), (SENSOR, [9, 0x00], 0))
    cases["STOP against data"] = ((SENSOR, [9], 0), (SENSOR, [9, 0x00, 0x66], 0))
    return cases


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS)
async def arbitration(dut, speed):
    """Lost against another controller at many places: it lets go, waits for the STOP and tries again."""
    for name, (ours, theirs) in arbitration_cases().items():
        async with Chip(dut, ROUTES) as chip:
            bench = Bench(chip, speed)
            registers = {i: i for i in range(256)}
            for address in (SENSOR, 0x7F):
                bench.sensor(address, slot=0 if address == SENSOR else 1, registers=dict(registers))
            for bit in range(1, 8):
                address = 0x7F ^ 1 << bit - 1
                if "address" in name and address == theirs[0]:
                    bench.sensor(address, slot=3)
            await bench.load()
            rival = Rival(chip, MODE[speed], late_ns=17 * (len(name) % 5))
            write = theirs[1] if theirs[1] or not theirs[2] else None       # [] sends the address alone
            other = chip.spawn(rival.transfer(theirs[0], write, theirs[2]))
            got = await bench.transfer(ours[0], ours[1], read=ours[2])
            result = await other
            await delay(20_000)
            assert not result.arbitration_lost and all(result.acks), (name, result)
            assert bench.i2c.lost == 1, (name, bench.i2c.lost)
            seen = heads(bench.checker)
            assert len(seen) == 2, (name, seen)         # theirs first, then ours again
            if ours[2]:
                assert len(got) == ours[2], name
                assert seen[1][-1] == (ours[0] << 1 | 1, got, "A" * ours[2] + "N"), (name, seen)
            if ours[1]:
                assert seen[1][0][1] == bytes(ours[1]), (name, seen)
            assert await chip.read(0, isa.sys_address("ERR")) == 0, name
            chip.report.clean()


@cocotb.test(skip=model_only)
async def arbitration_every_time(dut):
    """The other controller wins every try: the error comes once, after the set number of them."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, retries=2)
        bench.sensor()
        await bench.load()
        rival = Rival(chip, "fast")

        async def always():
            while True:
                await rival.transfer(0, [])
        task = chip.spawn(always())
        await bench.fails(lib.ArbitrationLost, SENSOR, [1])
        assert bench.i2c.lost == 3
        task.cancel()
        rival.idle()
        await delay(20_000)
        await bench.transfer(SENSOR, [1, 0x21])
        assert await bench.transfer(SENSOR, [1], read=1) == b"\x21"


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=[100_000, 400_000])
async def shared_bus(dut, speed):
    """Another controller of 100 kHz is in the middle of a transfer when the chip gets its own. free_us is longer than
    its SCL high time, and the clocks of the two adjust to each other when they start together."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, free_us=8)           # the checker holds both to the limits of the faster one
        sensor = bench.sensor(mode="standard")
        await bench.load()
        rival = device.I2cController(chip.wire(SDA, 2), chip.wire(SCL, 2), "standard")
        for after in (7_000, 52_000, 93_000, 141_000):
            other = chip.spawn(rival.transfer(SENSOR, [20, 0xFF, 0x00, 0xFF]))
            await delay(after)
            await bench.transfer(SENSOR, [40, 0x12, 0x34])
            await other
        await delay(20_000)
        assert len(bench.checker.transactions) == 8 and sensor.registers[40:42] == b"\x12\x34"
        chip.report.clean()


@cocotb.test(skip=model_only)
async def buffers(dut):
    """The longest list goes through, one command more is refused by the driver before anything is written."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 1_000_000)
        bench.sensor()
        await bench.load()
        assert bench.i2c.longest_read() == lib.LIST_SIZE - 5 == 219
        assert bench.i2c.longest_read(written=0) == lib.LIST_SIZE - 2 == 222     # the address and STOP
        assert len(await bench.transfer(SENSOR, read=222)) == 222
        try:
            await bench.transfer(SENSOR, read=223)
        except ValueError:
            pass
        else:
            raise AssertionError("accepted")
        assert len(await bench.transfer(SENSOR, [0], read=219)) == 219
        data = pattern(222, 9)
        await bench.transfer(SENSOR, data)              # 222 bytes, the address and STOP
        for kwargs in (dict(write=pattern(223)), dict(write=[0], read=220)):
            try:
                await bench.transfer(SENSOR, **kwargs)
            except ValueError:
                continue
            raise AssertionError("accepted")
        for bad in (lambda: lib.Eeprom24C02(bench.i2c).read(200, 57), lambda: bench.i2c.transfer(0x80)):
            try:
                await bench.host(bad)
            except ValueError:
                continue
            raise AssertionError("accepted")
        assert await bench.transfer(SENSOR, [data[0]], read=2) == data[1:3]
        chip.report.clean()


# --------------------------------------------------------------------------------------------- neighbours, case 4

def add_noise(board):
    """Three more threads of another group use the bus in each instruction."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


async def recorded(chip, wires, edges):
    levels = [w.read() for w in wires]
    while True:
        await First(*[w.change() for w in wires])
        now = round(get_sim_time("ns") * 1000 - chip.start_ps)
        for i, wire in enumerate(wires):
            if wire.read() != levels[i]:
                levels[i] = wire.read()
                edges.append((i, now, levels[i]))


async def edges_of_controller(dut, noise, speed):
    edges = []
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed)
        sensor = bench.sensor(registers={5: 0xA5, 6: 0x3C})
        board = Board()
        program = lib.add(board, speed=speed)
        data = board.page(0)
        # The list is in the page before the start. The mailbox is a system register, whose write needs no bus, so it
        # lands in the same clock however busy the chip is.
        commands = [SENSOR << 9 | 0x80, 5 << 8 | 0x80, lib.REPEATED, (SENSOR << 1 | 1) << 8 | 0x80, lib.READ,
                    lib.READ_LAST, lib.STOP]
        data.update({lib.LIST + i: word for i, word in enumerate(commands)})
        board.drop_thread(0)
        board.thread(0, program, data=data)
        if noise:
            add_noise(board)
        await chip.load(board)

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)

        async def at(time_ps):
            await delay((time_ps - (get_sim_time("ns") * 1000 - chip.start_ps)) / 1000)
        await at(3_000_000_000)                         # 3 ms: after either load
        chip.spawn(recorded(chip, [chip.wire(SDA), chip.wire(SCL)], edges))
        await chip.write(0, isa.sys_address("MAIL"), 1)
        reader = chip.spawn(read_all_the_time()) if noise else None     # after it: the host does one thing at a time
        await delay(1e6 if speed == 100_000 else 300_000)
        if reader:
            reader.cancel()
            await delay(20_000)
        assert await chip.read(0, lib.DONE) == 1 and await chip.read(0, lib.RESULT) == lib.OK
        got = await chip.read(0, lib.LIST + 4, 2)
        assert [w >> 8 for w in got] == [0xA5, 0x3C] and sensor.pointer == 7
        chip.report.clean()
    return edges


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS)
async def neighbours(dut, speed):
    """Case 4: SDA and SCL move in the same picosecond with and without busy neighbours and a busy host."""
    alone = await edges_of_controller(dut, False, speed)
    crowded = await edges_of_controller(dut, True, speed)
    assert len(alone) > 80 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


# --------------------------------------------------------------------------------------------- negative control, case 5

@cocotb.test()
async def wrong_constant(dut):
    """Case 5: the low time of SCL is set 16 clocks short. No rise time, which would hide a part of it."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, rise_ns=0)
        bench.sensor()
        board = Board()
        program = lib.add(board, speed=400_000)
        data = board.page(0)
        data[lib.A] -= 16
        data[lib.B] += 16                               # the period stays right, only the low time is wrong
        board.drop_thread(0)
        board.thread(0, program, data=data)
        await chip.load(board)
        i2c = await chip.host(lambda link: lib.I2cController(link, patience=200))
        await chip.host(lambda _: i2c.transfer(SENSOR, [1, 2]))
        await delay(10_000)
        rules = {v.rule for v in chip.report.violations}
        assert "I2C-TLOW" in rules and rules <= {"I2C-TLOW"}, rules
        print("caught:", chip.report.violations[0].rule, chip.report.violations[0].text, flush=True)


# --------------------------------------------------------------------------------------------- spikes, cuts and the host

async def spike(line, clock, after_ns, ns=45):
    """Pulls line = (SCL, wire to pull) low for ns, after_ns after the rise number `clock` of SCL from now."""
    scl, pin = line
    for _ in range(clock + 1):
        await scl.rising()
    await delay(after_ns)
    pin.drive(0)
    await delay(ns)
    pin.release()


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=[400_000, 1_000_000])
async def controller_spikes(dut, speed):
    """UM10204 table 10: a pulse of up to 50 ns is not there. One of 45 ns on SDA at every time of the high time of a bit
    that the controller writes as 1 (no lost arbitration), of one that it reads and of its NACK."""
    high_ns = 600 if speed == 400_000 else 260
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, rise_ns=0, check=False, retries=0)
        bench.sensor(registers={3: 0xFF, 4: 0xFF})
        await bench.load()
        line = chip.wire(SCL), chip.wire(SDA, 3)
        for clock in (0, 15, 28, 45):                   # address, register number, data read, NACK
            for after in range(0, high_ns, 15):
                task = chip.spawn(spike(line, clock, after))
                assert await write_then_read(bench) == b"\xff\xff", (clock, after)
                assert not bench.i2c.lost, (clock, after)
                await task
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=[400_000, 1_000_000])
async def controller_scl_spikes(dut, speed):
    """A 50 ns low pulse on SCL at every time of a high time of the controller, which also waits there for another
    controller to end it: the clock is not cut short. A pulse that runs into the chip's own fall moves that fall up to
    its start, for every listener: periods may be that much shorter, no more, and the count of clocks stays."""
    shortest = 1e9 / speed - 51
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, rise_ns=0, retries=0, check=False)
        bench.sensor(registers={3: 0x96, 4: 0x0F})
        await bench.load()
        line = chip.wire(SCL), chip.wire(SCL, 3)
        edges = Edges(chip)
        for clock in (0, 8, 28, 45):                    # a 1 or 0 of the address, an acknowledge, a read bit, the NACK
            for after in range(0, 1200 if speed == 400_000 else 500, 13):
                del edges.falls[:], edges.rises[:]
                task = chip.spawn(spike(line, clock, after, ns=50))
                assert await write_then_read(bench) == b"\x96\x0f", (clock, after)
                await task
                await delay(3_000)
                # the falls of clocks, without those that the pulse alone made
                falls = [f for f in edges.falls if next(r for r in edges.rises if r > f) - f > 60]
                assert len(falls) == 47, (clock, after, len(falls))
                assert min(b - a for a, b in zip(falls, falls[1:])) > shortest, (clock, after)


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=SPEEDS)
async def scl_held_before_start(dut, speed):
    """The wait for SCL before a START has the whole limit, like the waits inside a transfer: it has no bit time of its
    own in front. SCL low from before the host gives the list."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, rise_ns=0, stretch_us=20, check=False)
        bench.sensor()
        await bench.load()
        scl, done = Saboteur(chip).scl, 0
        for held_ns, result in ((19_600, lib.OK), (20_800, lib.SCL_HELD)):
            await chip.write(0, lib.LIST, [SENSOR << 9 | 0x80, lib.STOP])
            scl.drive(0)
            await chip.write(0, isa.sys_address("MAIL"), 1)
            await delay(held_ns)
            scl.release()
            await delay(500_000)
            done += 1
            assert await chip.read(0, lib.DONE) == done and await chip.read(0, lib.RESULT) == result, held_ns


@cocotb.test(skip=model_only)
async def slow_stretch(dut):
    """A bit slower than the stretch limit gives up its first wait for SCL early: the limit holds, and the bits stay as
    long as asked."""
    speed = 2_000
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, rise_ns=0, stretch_us=100, check=False)
        bench.sensor()
        await bench.load()
        other, edges = Saboteur(chip), Edges(chip)
        await bench.transfer(SENSOR)
        low = edges.rises[0] - edges.falls[0]
        for period in edges.bit_periods():
            assert abs(period - 1e9 / speed) < 0.002 * 1e9 / speed, period
        for clock in (0, 4, 8):
            for extra, over in ((99_000, False), (101_000, True)):
                hold = chip.spawn(other.hold_at_clock(other.scl, clock, low + extra))
                if over:
                    await bench.fails(lib.SclHeld, SENSOR)
                else:
                    await bench.transfer(SENSOR)
                await hold
                await delay(5_000)
                await bench.transfer(SENSOR)


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["standard", "fast", "fast_plus"])
async def target_spike_on_refusal(dut, mode):
    """A low pulse on SDA while the controller refuses a byte: the target confirms a 0 before it drives anything, so
    nothing of the next byte, here a 0, reaches the wire."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, rise_ns=0, check=False, registers=b"\xff\x00")
        await bench.load()
        master, high = bench.master, int(bench.master.timing.high)
        for after in range(0, high - 50, 10 if mode != "standard" else 110):
            await bench.transfer(SENSOR, [0])

            async def watch():                          # from the fall that ends the refusal
                for _ in range(18):
                    await bench.scl.rising()
                await bench.scl.falling()
                seen = []
                for _ in range(25):
                    await delay(20)
                    seen.append(bench.sda.read())
                return seen
            seen = chip.spawn(watch())
            task = chip.spawn(spike((bench.scl, chip.wire(TSDA, 3)), 17, after))
            master.clocks = 0
            await master._start()
            assert await master._send(SENSOR << 1 | 1, device.I2cResult())
            assert await master._receive(False) == 0xFF
            await task
            assert all(await seen), after
            await master._stop()
            master.idle()
            await delay(5_000)


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["standard", "fast", "fast_plus"])
async def target_reads_from_start(dut, mode):
    """A read before any write starts at register 0."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, registers=bytes(range(100, 110)))
        await bench.load()
        r = await bench.transfer(SENSOR, read=3)
        assert bytes(r.data) == bytes([100, 101, 102]), r
        chip.report.clean()


@cocotb.test(skip=model_only)
async def target_unit_longest_spike(dut):
    """The line unit takes a clock for real when four samples agree, 49.995 ns with the chip 100 ppm fast: a pulse of
    49.9 ns on SCL is not there, wherever it falls between two samples."""
    async with Chip(dut, TROUTES, ppm=100) as chip:
        bench = TargetBench(chip, "fast_plus", rise_ns=0, check=False)
        await bench.load()
        for tenth in range(0, 170, 10):
            task = chip.spawn(spike((bench.scl, chip.wire(TSCL, 3)), 4, 130 + tenth / 10, ns=49.9))
            r = await bench.transfer(SENSOR, [6, 0xAB, 0xF5])
            await task
            assert r.acks == [True] * 4, (tenth, r.acks)
            assert await bench.host("read", 6, 2) == b"\xab\xf5", tenth


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_spikes(dut, mode):
    """The same for the target, on SCL (no second clock) and on SDA (no START or STOP): at every time of the high time of
    an address bit, of the two acknowledges around it and of a data bit, and on the idle bus."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, rise_ns=0, check=False)
        await bench.load()
        written = 0
        for wire in (TSCL, TSDA):
            line = bench.scl, chip.wire(wire, 3)
            for clock in (0, 8, 17, 18):
                for after in range(0, int(bench.master.timing.high) - 50, 15):
                    line[1].drive(0)                    # on the idle bus
                    await delay(45)
                    line[1].release()
                    await delay(1_000)
                    task = chip.spawn(spike(line, clock, after))
                    r = await bench.transfer(SENSOR, [6, 0xAB, 0xF5])
                    await task
                    written += 2
                    assert r.acks == [True] * 4, (wire, clock, after, r.acks)
                    assert await bench.host("read", 6, 2) == b"\xab\xf5", (wire, clock, after)
                    assert await bench.host("written") == written, (wire, clock, after)
                    await bench.host("write", 6, b"\0\0")


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_acknowledged_is_stored(dut, mode):
    """A STOP at every bit after an acknowledged byte: the host has the byte at once, without a new START."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, check=False, registers=b"\x11\x22")
        await bench.load()
        master = bench.master
        for bits in range(8):
            master.clocks = 0
            result = device.I2cResult()
            await master._start()
            for value in (SENSOR << 1, 0, 0xA0 + bits):
                assert await master._send(value, result)
            for _ in range(bits):
                await master._clock(1)
            await master._stop()
            master.idle()
            await delay(50_000)
            assert await bench.host("written") == bits + 1, bits
            assert await bench.host("read", 0, 2) == bytes([0xA0 + bits, 0x22]), bits


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_shortest_high(dut, mode):
    """SCL high and the free time between STOP and START at their minima, the rise at its maximum and the period at the
    rate of the mode, the chip 100 ppm slow and fast."""
    for ppm in (-100, 100):
        async with Chip(dut, TROUTES, ppm=ppm) as chip:
            bench = TargetBench(chip, mode, registers=bytes(range(256)))
            await bench.load()
            master = bench.master
            master.slack = 0
            t = master.timing
            shortest_high = device.I2cErrorInjection(low=t.period - t.high - t.rise, high=t.high)
            for i in range(10):
                await delay(11 * i + 1)
                w = await master.transfer(SENSOR, [2, 0xAA, 0x55], inject=shortest_high)
                r = await master.transfer(SENSOR, [2], read=2, inject=shortest_high)
                assert w.acks == [True] * 4 and r.acks == [True] * 3 and r.data == [0xAA, 0x55], (i, w, r)
            await delay(5_000)
            chip.report.clean()


@cocotb.test()
async def host_after_restart(dut):
    """Stop a list after the thread has taken the mail. The same driver can send a new one."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000, check=False, threads=(1,))
        sensor = bench.sensor()
        program = await bench.load()
        assert program.names["idle"]["value"] == lib.IDLE
        bench.i2c.patience = 1

        async def interrupt():
            await chip.wire(SCL).falling()
            await chip.stop(1)
            await chip.start(1)

        task = chip.spawn(interrupt())
        await bench.fails(TimeoutError, SENSOR, [1, 0x11])
        await task
        await bench.transfer(SENSOR, [2, 0x22])
        assert sensor.registers[1:3] == bytes([0, 0x22])


@cocotb.test(skip=model_only)
async def host_gives_up(dut):
    """A call that timed out leaves a list that the thread has still to run: the next call waits for it, and does not
    write over the page before that. Nothing goes on the bus twice."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, 400_000)
        sensor = bench.sensor()
        await bench.load()
        await chip.stop(0)
        bench.i2c.patience = 0
        await bench.fails(TimeoutError, SENSOR, [0, 0x11])
        listed = await chip.read(0, bench.i2c.page + lib.LIST, 4)
        await bench.fails(TimeoutError, SENSOR, [1, 0x22])
        assert await chip.read(0, bench.i2c.page + lib.LIST, 4) == listed
        await chip.start(0)
        bench.i2c.patience = 200
        await bench.transfer(SENSOR, [2, 0x33])
        await delay(10_000)
        assert sensor.registers[:3] == b"\x11\0\x33"
        assert heads(bench.checker) == [[(SENSOR << 1, b"\0\x11", "AAA")], [(SENSOR << 1, b"\x02\x33", "AAA")]]
        chip.report.clean()


@cocotb.test(skip=model_only)
async def refused_values(dut):
    """What the host does not accept, and a wait that is longer than the 16 bits of TIMEH."""
    for settings in (dict(speed=0), dict(speed=-1), dict(role="target", speed=-1), dict(unit=0), dict(busy_us=-1),
                     dict(stretch_us=0), dict(retries=-1), dict(retries=0xFFFF)):     # the count has 16 bits
        try:
            lib.add(Board(), **settings)
        except ValueError:
            continue
        raise AssertionError(settings)
    lib.add(Board(), retries=0xFFFE)
    for value in (0x10000, -0x8001):
        try:
            lib.I2cSensor(None).set(0, value)
        except ValueError:
            continue
        raise AssertionError(value)

    class Stopped:                                      # a chip whose thread does nothing, TIMEH one up at each read
        reads = 0

        def read_word(self, cluster, address):
            if address != isa.sys_address("TIMEH"):
                return 0
            self.reads += 1
            assert self.reads < 70_000, "the wait does not end"
            return self.reads & 0xFFFF

        def write(self, *args):
            pass

    # A length that cannot fit is refused before a list of that size is made. With ten bits a read alone takes the two
    # bytes of the address, a repeated START, the address again and the STOP.
    for kwargs, fits in ((dict(read=1 << 65), False), (dict(read=223), False), (dict(read=222), True),
                         (dict(read=219, ten_bit=True), True), (dict(read=220, ten_bit=True), False),
                         (dict(write=bytes(222)), True), (dict(write=bytes(223)), False)):
        try:
            lib.I2cController(Stopped(), patience=0).transfer(SENSOR, **kwargs)
        except ValueError:
            assert not fits, kwargs
        except TimeoutError:                            # it got as far as the thread
            assert fits, kwargs
    try:
        lib.I2cController(Stopped(), patience=65535).transfer(SENSOR)
    except TimeoutError:
        return
    raise AssertionError("done, with the thread stopped")


async def read_to_stop(master, register, count):
    """A read whose last byte the controller acknowledges too, with the STOP in that same clock: SDA low, SCL high,
    SDA rises. No such controller is in the standard; real ones do it."""
    result = device.I2cResult()
    master.inject, master.clocks = device.I2cErrorInjection(), 0
    await master._start()
    assert await master._send(SENSOR << 1, result) and await master._send(register, result)
    await master._repeated_start()
    assert await master._send(SENSOR << 1 | 1, result)
    got = [await master._receive(ack=True) for _ in range(count - 1)]
    value = 0
    for _ in range(8):
        value = value << 1 | await master._clock()
    await master._stop()
    return bytes(got + [value])


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["standard", "fast", "fast_plus"])
async def target_stop_in_acknowledge(dut, mode):
    """A controller that acknowledges the last byte it reads and raises SDA in the same high time of SCL: a STOP, and
    the next START is answered (UM10204 3.1.10; seen in captures of real devices). Also a STOP in that high time with
    nothing read before it, after the address of a write and with SCL high from the START to the STOP."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, check=False, registers=pattern(16, 9))
        await bench.load()
        master = bench.master
        for count in (1, 2, 3):                         # ends at an even and at an odd register
            for _ in range(3):
                assert (await bench.transfer(SENSOR, [0], read=1)).data == [pattern(16, 9)[0]]
                got = await read_to_stop(master, 0, count)
                assert got == pattern(16, 9)[:count], (count, got)
        bench.sda.drive(0)                              # START and STOP with no clock between them
        await delay(1_000)
        bench.sda.release()
        await delay(5_000)
        r = await bench.transfer(SENSOR, [4], read=2)
        assert r.acks == [True] * 3 and bytes(r.data) == pattern(16, 9)[4:6], r
        for _ in range(27):                             # clocks after a STOP with no START, as to free a bus
            bench.scl.drive(0)
            await delay(5_000)
            bench.scl.release()
            await delay(5_000)
        r = await bench.transfer(SENSOR, [4], read=2)
        assert r.acks == [True] * 3 and bytes(r.data) == pattern(16, 9)[4:6], r
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["standard", "fast", "fast_plus"])
async def target_cut_then_at_once(dut, mode):
    """A STOP or a repeated START at every clock of a write of four bytes and of a read, wherever the controller has
    SDA, and the next transfer after the shortest bus free time of the mode. Every byte is ones, so that a read leaves
    SDA to the controller."""
    registers = bytearray(b"\xff" * 256)
    registers[0x80:0x90] = pattern(16, 11)
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, check=False, registers=bytes(registers))
        await bench.load()
        master = bench.master
        master.slack = 0
        good = [True] * 3, list(pattern(16, 11)[:2])

        async def cut(read, clocks, condition):
            result = device.I2cResult()
            master.inject, master.clocks = device.I2cErrorInjection(), 0
            await master._start()
            assert await master._send(SENSOR << 1, result), (read, clocks, condition, "address")
            if read:
                assert await master._send(0, result)
                await master._repeated_start()
                assert await master._send(SENSOR << 1 | 1, result)
            for i in range(clocks):                     # a read: the ninth is the controller's acknowledge
                await master._clock(0 if read and i % 9 == 8 else 1)
            if condition == "stop":
                await master._stop()                    # no delay: the transfer below waits the bus free time
                return await master.transfer(SENSOR, [0x80], read=2)
            await master._repeated_start()
            after = device.I2cResult()
            if await master._send(SENSOR << 1, after) and await master._send(0x80, after):
                await master._repeated_start()
                if await master._send(SENSOR << 1 | 1, after):
                    after.data = [await master._receive(True), await master._receive(False)]
            await master._stop()
            return after

        for condition in ("stop", "start"):
            for read in (False, True):
                for clocks in range(18 if read else 36):
                    if not read and clocks % 9 == 8:    # the chip holds SDA there
                        continue
                    r = await cut(read, clocks, condition)
                    assert (r.acks[:3], r.data) == good, (condition, read, clocks, r)
        await delay(5_000)
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_start_while_sending(dut, mode):
    """A repeated START in the first bits that the chip sends, at every 20 ns of the high time of SCL for 1.5 us: the
    thread may be queueing the next byte just then, and that byte must not delay the next acknowledge."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, check=False, registers=bytes([0xFF] * 128 + list(pattern(16, 11))))
        await bench.load()
        master = bench.master
        shortest = int(master.timing.su_sta)
        for clocks in (0, 1):
            for setup in range(shortest, shortest + 1_500, 20):
                result = device.I2cResult()
                master.inject, master.clocks = device.I2cErrorInjection(), 0
                await master._start()
                for value in (SENSOR << 1, 0):
                    assert await master._send(value, result), (clocks, setup)
                await master._repeated_start()
                assert await master._send(SENSOR << 1 | 1, result), (clocks, setup)
                for _ in range(clocks):
                    await master._clock(1)
                master.inject = device.I2cErrorInjection(su_sta=setup)
                await master._repeated_start()
                master.inject = device.I2cErrorInjection()
                after = device.I2cResult()
                assert await master._send(SENSOR << 1, after), (clocks, setup)
                await master._stop()
                r = await master.transfer(SENSOR, [0x80], read=2)
                assert r.data == list(pattern(16, 11)[:2]), (clocks, setup, r)
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]


@cocotb.test(skip=model_only)
@cocotb.parametrize(low_ns=[1_000, 1_250])
async def target_releases_in_time(dut, low_ns):
    """The times of a controller in a capture: SCL low shorter than Fast mode allows and 2.25 us from one fall of SCL to
    the next, with no rise time. The chip lets go of SDA after an acknowledge before the STOP, whatever it has to store.
    Writes that begin at an even and at an odd register, at many phases of the chip's clock."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast", rise_ns=0, check=False, registers=bytes(256))
        await bench.load()
        short = device.I2cErrorInjection(low=low_ns, high=2_250 - low_ns)
        written = 0
        for i in range(12):
            await delay(21 * i + 1)
            for first, data in ((0x4B, [0x4B]), (0x21, [i, i + 1, i + 2]), (0x60, [i, i + 1])):
                r = await bench.master.transfer(SENSOR, [first, *data], inject=short)
                await delay(3_000)
                written += len(data)
                assert r.acks == [True] * (2 + len(data)), (i, first, r.acks)
                assert await bench.host("read", first, len(data)) == bytes(data), (i, first)
                assert await bench.host("written") == written, (i, first)
                await bench.host("write", first, bytes(len(data)))
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]


# --------------------------------------------------------------------------------------------- README and placing

def readme_text():
    return " ".join((HERE / "README.md").read_text().split())


@cocotb.test(skip=model_only)
async def readme(dut):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, {SDA: 0, SCL: 1, TSDA: 0, TSCL: 1}) as chip:
        chip.pull(SDA, rise_ns=300)
        chip.pull(SCL, rise_ns=300)
        checker = device.I2cChecker(chip.wire(SDA), chip.wire(SCL), chip.report, mode="fast")
        chip.spawn(checker.run())
        eeprom = device.I2cEeprom24C02(chip.wire(SDA, 0), chip.wire(SCL, 0), mode="fast")
        chip.spawn(eeprom.run())
        printed = []
        await chip.host(lambda link: exec(code, {"link": link, "print": lambda *a: printed.append(a)}))
        await delay(10_000)
        assert eeprom.memory[16:21] == b"hello" and printed == [(b"hello",), (b"\x09\xc4",)], printed
        chip.report.clean()


@cocotb.test(skip=model_only)
async def elsewhere(dut):
    """No fixed place: another thread, another group, other pins."""
    async with Chip(dut, {"uio6": 0, "uio4": 1}) as chip:
        chip.pull("uio6", rise_ns=300)
        chip.pull("uio4", rise_ns=300)
        sda, scl = chip.wire("uio6", 0), chip.wire("uio4", 0)
        sensor = device.I2cRegisterSensor(sda, scl, SENSOR, mode="fast", registers={2: 0x42})
        checker = device.I2cChecker(chip.wire("uio6"), chip.wire("uio4"), chip.report, mode="fast")
        chip.spawn(sensor.run())
        chip.spawn(checker.run())
        board = Board()
        lib.add(board, threads=(3,), group=2, pins=("uio6", "uio4"), speed=400_000)
        await chip.load(board)

        def talk(link):
            return lib.I2cController(link, thread=3).transfer(SENSOR, [2], read=1)
        assert await chip.host(talk) == b"\x42"
        await delay(10_000)
        assert len(checker.transactions) == 1
        chip.report.clean()


# --------------------------------------------------------------------------------------------- target

class TargetBench:
    """The chip is the target on wires 0 and 1, the model is the controller."""

    def __init__(self, chip, mode="standard", rise_ns=None, check=True, **settings):
        if mode == "fast_plus":
            settings.setdefault("speed", 1_000_000)     # this target takes a line unit
        self.chip, self.mode, self.settings = chip, mode, settings
        rise = rise_ns if rise_ns is not None else {"standard": 1000, "fast": 300}.get(mode, 120)
        chip.pull(TSDA, rise_ns=rise)
        chip.pull(TSCL, rise_ns=rise)
        self.sda, self.scl = chip.wire(TSDA, 0), chip.wire(TSCL, 0)
        self.master = device.I2cController(self.sda, self.scl, mode)
        self.master.idle()
        self.checker = device.I2cChecker(chip.wire(TSDA), chip.wire(TSCL), chip.report, mode=mode)
        if check:
            chip.spawn(self.checker.run())

    async def load(self):
        board = Board()
        program = lib.add(board, role="target", address=SENSOR, **self.settings)
        await self.chip.load(board)
        thread = self.settings.get("threads", (0,))[0]
        self.sensor = await self.chip.host(lambda link: lib.I2cSensor(link, thread=thread))
        await delay(3_000)
        return program

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.sensor, method)(*args))

    async def transfer(self, *args, **kwargs):
        result = await self.master.transfer(*args, **kwargs)
        await delay(2 * self.master.timing.buf)
        return result


TROUTES = {TSDA: 0, TSCL: 1}


@cocotb.test()
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_stop_with_high_byte(dut, mode):
    """Stop the thread before the low byte. No part of the old write may reach another register."""
    before = bytes(range(12))
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, check=False, registers=before)
        await bench.load()
        master = bench.master
        master.clocks = 0
        await master._start()
        for value in (SENSOR << 1, 8, 0xAB):
            assert await master._send(value, device.I2cResult())
        await delay(5_000)
        assert await chip.read(0, bench.sensor.page + lib.HELD)
        await chip.stop(0)
        await chip.start(0)
        await delay(5_000)
        await master._stop()
        assert not await chip.read(0, bench.sensor.page + lib.HELD)
        assert await bench.host("read", 0, len(before)) == before


@cocotb.test()
async def target_unit_stale_start(dut):
    """A START while the line-unit thread is stopped must not wake it after restart in the middle of a transfer."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast_plus", rise_ns=0, check=False, registers=bytes(range(16)))
        await bench.load()
        master = bench.master
        master.clocks = 0
        await chip.stop(0)
        await master._start()
        await master._clock(0)
        await chip.start(0)
        await delay(2_000)
        for k in range(8):
            await master._clock((SENSOR << 1) >> (7 - k) & 1)
        await master._stop()
        assert bench.sda.read() == 1, "SDA stays low after STOP"
        r = await bench.transfer(SENSOR, [2], read=2)
        assert r.acks == [True] * 3 and bytes(r.data) == bytes([2, 3]), r


@cocotb.test()
async def target_scl_glitches(dut):
    """Short low pulses on SCL during START, repeated START (636 ns hold), and an acknowledge pause must be ignored."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast", rise_ns=0, check=False, registers=bytes([0xAA, 0x55, 0x12, 0x34]))
        await bench.load()
        master = bench.master
        pulse = chip.wire(TSCL, 3)

        async def low_pulse(after_ns, width_ns=35):
            await delay(after_ns)
            pulse.drive(0)
            await delay(width_ns)
            pulse.release()

        # Free-bus START with a low pulse on SCL
        for after in range(110, 210, 20):
            master.clocks = 0
            bench.sda.drive(0)
            task = chip.spawn(low_pulse(after, 45))
            await delay(636)
            bench.scl.drive(0)
            await task
            ok = await master._send(SENSOR << 1, device.I2cResult())
            await master._stop()
            assert ok, f"START dropped by SCL pulse at +{after} ns"
            await delay(2_000)

        # Repeated START (636 ns hold) with a low pulse on SCL
        for after in range(240, 520, 40):
            master.clocks = 0
            await master._start()
            assert await master._send(SENSOR << 1, device.I2cResult())
            assert await master._send(0, device.I2cResult())
            await delay(1_432)
            bench.scl.release()
            await delay(700)
            bench.sda.drive(0)
            task = chip.spawn(low_pulse(after, 45))
            await delay(636)
            bench.scl.drive(0)
            await task
            assert await master._send(SENSOR << 1 | 1, device.I2cResult()), f"repeated START dropped at +{after} ns"
            assert await master._receive(False) == 0xAA
            await master._stop()
            await delay(2_000)

        # Multiple low pulses on SCL during an acknowledge high time (spanning every thread phase)
        master.clocks = 0
        await master._start()
        assert await master._send(SENSOR << 1, device.I2cResult())
        for k in range(8):
            await master._clock((2 >> (7 - k)) & 1)
        await delay(1_432)
        bench.scl.release()
        await delay(2_000)
        for step in range(4):
            pulse.drive(0)
            await delay(45)
            pulse.release()
            await delay(1_017 + 17 * step)
        assert bench.sda.read() == 0, "target released ACK early after SCL pulses"
        bench.scl.drive(0)
        assert await master._send(0x9F, device.I2cResult())
        await master._stop()
        assert await bench.host("read", 2, 1) == b"\x9f"


@cocotb.test()
@cocotb.parametrize(count=[0, 1, 2])
async def target_spike_after_start(dut, count):
    """One short low on SCL in the hold time of a START. The address still has eight bits."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast", rise_ns=0, check=False, registers=b"\x96\x3c")
        await bench.load()
        times = device.I2cErrorInjection(low=1301, high=1199, hold=105, su_sta=767, hd_sta=601)
        for after in range(10, 550, 20):
            async def pulse():
                if count:
                    for _ in range(9 * (count + 1) + 1):
                        await bench.scl.rising()
                await bench.sda.falling()
                pin = chip.wire(TSCL, 3)
                await delay(after)
                pin.drive(0)
                await delay(45)
                pin.release()
            task = chip.spawn(pulse())
            write = [0, 0x33][:count]
            result = await bench.transfer(SENSOR, write, read=1 if count else 0, inject=times)
            await task
            assert result.acks == [True] * (count + 2 if count else 1), (after, result)
            if count:
                assert result.data == [0x96 if count == 1 else 0x3C], (after, result)


@cocotb.test()
@cocotb.parametrize(sending=[True, False])
async def target_unit_resume(dut, sending):
    """RUN stops only the thread. On return it drops the old byte and any START seen while it was stopped."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast_plus", rise_ns=0, check=False, registers=bytes(4))
        await bench.load()
        master = bench.master
        master.clocks = 0
        if sending:
            await master._start()
            assert await master._send(SENSOR << 1 | 1, device.I2cResult())
            await delay(3_000)
            assert not bench.sda.read()
            await chip.stop(0)
        else:
            await chip.stop(0)
            await master._start()
            await master._clock(1)
        await chip.start(0)
        await delay(3_000)
        assert bench.sda.read()
        if not sending:
            assert not await master._send(SENSOR << 1 | 1, device.I2cResult())
        await master._stop()
        assert (await bench.transfer(SENSOR, read=1)).data == [0]


@cocotb.test()
async def target_short_answer(dut):
    """The controller releases its acknowledge at the fall, even after an odd register."""
    content = bytes([0xA5, 1, 0x3C, 0x96])
    async with Chip(dut, TROUTES, ppm=-100) as chip:
        bench = TargetBench(chip, "fast", rise_ns=0, check=False, registers=content)
        await bench.load()
        times = device.I2cErrorInjection(low=1e6 / 492 - 601, high=601, hold=0, hd_sta=601, su_sta=601)
        for i in range(5):
            await delay(17 * i + 1)
            result = await bench.transfer(SENSOR, [0], read=4, inject=times)
            assert bytes(result.data) == content, result


@cocotb.test()
async def target_restart_with_high_byte(dut):
    """Only the high byte was written. Store it and catch the first clock of the new address."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast", rise_ns=0, registers=bytes([0, 0x96]))
        await bench.load()
        for setup in range(601, 880, 22):
            times = device.I2cErrorInjection(low=1301, high=1199, hold=0, su_sta=setup, hd_sta=601)
            result = await bench.transfer(SENSOR, [0, 0xAB], read=1, inject=times)
            assert result.acks == [True] * 4 and result.data == [0x96], (setup, result)
        assert await bench.host("read", 0, 2) == bytes([0xAB, 0x96])
        chip.report.clean()


@cocotb.test()
async def target_restart_in_direction_bit(dut):
    """Where the read bit would be, a repeated START. The next address has eight bits again."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast_plus", rise_ns=0, check=False)
        await bench.load()
        master = bench.master
        master.clocks = 0
        master.inject = device.I2cErrorInjection(su_sta=262, hd_sta=262)
        await master._start()
        for bit in range(6, -1, -1):
            await master._clock(SENSOR >> bit & 1)
        await master._repeated_start()
        assert await master._send(SENSOR << 1, device.I2cResult())
        await master._stop()


@cocotb.test()
@cocotb.parametrize(mode=["standard", "fast", "fast_plus"] if MODEL else ["fast", "fast_plus"])
async def target_use(dut, mode):
    """Case 1, the other role: a controller writes registers, reads them with a repeated START and without a register
    number, the host sees what was written and changes what is read. Odd addresses and the wrap at 256 included."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, registers=bytes(range(100, 132)))
        await bench.load()
        r = await bench.transfer(SENSOR, [2], read=4)
        assert r.acks == [True] * 3 and bytes(r.data) == bytes([102, 103, 104, 105]), r
        r = await bench.transfer(SENSOR, read=3)        # goes on where the last one stopped
        assert bytes(r.data) == bytes([106, 107, 108]), r
        r = await bench.transfer(SENSOR, [7], read=1)
        assert bytes(r.data) == bytes([107]), r
        r = await bench.transfer(SENSOR, [0x20, 1, 2, 3, 4, 5])
        assert r.acks == [True] * 7, r
        assert await bench.host("read", 0x20, 6) == bytes([1, 2, 3, 4, 5, 0])
        r = await bench.transfer(SENSOR, [0x23, 0xAB])  # one byte at an odd register
        assert await bench.host("read", 0x22, 3) == bytes([3, 0xAB, 5])
        r = await bench.transfer(SENSOR, [0x41, 0x11, 0x22, 0x33], read=2)      # from an odd one, then read on
        assert bytes(r.data) == b"\0\0", r
        assert await bench.host("read", 0x40, 5) == bytes([0, 0x11, 0x22, 0x33, 0])
        r = await bench.transfer(SENSOR, [255, 0x5A, 0xA5], read=1)             # wraps to register 0
        assert await bench.host("read", 255, 1) == b"\x5a" and await bench.host("read", 0, 1) == b"\xa5"
        assert bytes(r.data) == bytes([101]), r
        assert await bench.host("written") == 11
        await bench.host("set", 0x30, 0xBEEF)
        await bench.host("write", 0x33, b"\x01\x02\x03")
        r = await bench.transfer(SENSOR, [0x30], read=7)
        assert bytes(r.data) == b"\xbe\xef\0\x01\x02\x03\0", r
        r = await bench.transfer(0x23, [1], read=1)     # somebody else
        assert r.acks == [False] and not r.data
        r = await bench.transfer(SENSOR, [0x30], read=1)
        assert bytes(r.data) == b"\xbe"
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]     # no overrun of the line unit either
        assert len(bench.checker.transactions) == 10
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_never_torn(dut, mode):
    """The host writes pairs while a controller reads them without pause: each pair read is one that was written."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode)
        await bench.load()
        await bench.host("write", 0, bytes([1, 1] * 8))
        reads, running = [], True

        async def reader():
            while running:
                reads.append(bytes((await bench.transfer(SENSOR, [0], read=16)).data))
        task = chip.spawn(reader())

        def writer(link):
            for n in range(2, 250):
                bench.sensor.write(0, bytes([n, n] * 8))
        await chip.host(writer)
        running = False
        await task
        pairs = [(data[i], data[i + 1]) for data in reads for i in range(0, 16, 2)]
        assert all(a == b for a, b in pairs), [p for p in pairs if p[0] != p[1]][:5]
        assert len({a for a, _ in pairs}) > 20, "the reads and writes did not overlap"
        mixed = sum(len(set(data)) > 1 for data in reads)
        print("%d reads, %d saw the host in the middle, no pair torn" % (len(reads), mixed), flush=True)
        assert mixed
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_bad_neighbour(dut, mode):
    """Case 3: a STOP and a START at every bit of a byte, a controller that gives up in the middle of a
    read while the chip holds SDA. After each one the next transfer works."""
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, check=False, registers=bytes([0x00, 0x00, 0x5A, 0xC3]))
        await bench.load()
        master = bench.master

        async def good():
            r = await bench.transfer(SENSOR, [2], read=2)
            assert r.acks == [True] * 3 and bytes(r.data) == b"\x5a\xc3", r

        async def cut(bytes_before, bits, condition):
            """START, the address for a write, bytes_before whole bytes, `bits` bits of one more, then STOP or START."""
            master.inject, master.clocks = device.I2cErrorInjection(), 0
            result = device.I2cResult()
            await master._start()
            for value in [SENSOR << 1] + [0x80] * bytes_before:
                await master._send(value, result)
            for i in range(bits):
                await master._clock(1 if i % 2 else 0)
            if condition == "stop":
                await master._stop()
            else:
                await master._repeated_start()
                await master._send(SENSOR << 1, result)
                await master._stop()
            master.idle()
            await delay(3_000)
            return result

        for condition in ("stop", "start"):
            for bytes_before in (0, 1, 2):
                for bits in range(8):                   # after the eighth the chip acknowledges, and holds SDA
                    before = await bench.host("written")
                    result = await cut(bytes_before, bits, condition)
                    assert all(result.acks[:bytes_before + 1]), (condition, bytes_before, bits)
                    stored = await bench.host("written") - before       # the cut byte is not stored
                    assert stored == max(bytes_before - 1, 0), (condition, bytes_before, bits, stored)
                    await good()
        await bench.transfer(SENSOR, [2, 0x5A, 0xC3])   # the cuts have written some registers
        await good()

        for clocks in range(1, 18):                     # stops in a read of zeros, then recovers as UM10204 says
            master.clocks = 0
            result = device.I2cResult()
            await master._start()
            await master._send(SENSOR << 1, result)
            await master._send(0, result)
            await master._repeated_start()
            await master._send(SENSOR << 1 | 1, result)
            for i in range(clocks):
                await master._clock(0 if i == 8 else 1)     # acknowledges the first byte
            master.idle()
            await delay(20_000)
            for _ in range(9):                              # the nine clocks
                bench.scl.drive(0)
                await delay(1_300)
                bench.scl.release()
                await delay(1_300)
            bench.scl.drive(0)
            await delay(1_300)
            bench.sda.drive(0)
            await delay(1_300)
            bench.scl.release()
            await delay(1_300)
            bench.sda.release()
            await delay(3_000)
            assert bench.sda.read() == 1, clocks
            await good()
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]


# Controllers that are not in the standard: Fast-mode Plus edges at a chosen rate. The START hold, and the high time,
# are what the chip has to see.
def custom(period, low, high, hold=300):
    return device.I2cTiming(period, low, high, high, low, 100, 0.9 * low, high, low, 0, 50, hold)


async def target_works(dut, timing, jitter_ns=25, rounds=12, rise_ns=100, **settings):
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, "fast", rise_ns=rise_ns, check=False, registers=pattern(32, 2), **settings)
        bench.master.timing = bench.master.bus and timing
        bench.master.time = Timebase(jitter_ns=jitter_ns, seed=5)
        await bench.load()
        falls = []

        async def watch():                              # the first write: its START and the 63 clocks of 7 bytes
            while len(falls) < 64:
                await bench.scl.falling()
                falls.append(get_sim_time("ns"))
        chip.spawn(watch())
        try:
            for i in range(rounds):
                await delay(67 * i % 251)                   # every phase against the clock of the chip
                data = pattern(5, i)
                r = await bench.transfer(SENSOR, bytes([64]) + data)
                assert r.acks == [True] * 7, r.acks
                r = await bench.transfer(SENSOR, [64], read=5)
                assert bytes(r.data) == data and all(r.acks), r
                r = await bench.transfer(SENSOR, [i], read=3)
                assert bytes(r.data) == pattern(32, 2)[i:i + 3], r
                r = await bench.transfer(SENSOR, bytes([101]) + data)       # begins at an odd register
                assert r.acks == [True] * 7, r.acks
                assert await read_to_stop(bench.master, 101, 2) == data[:2]
                r = await bench.transfer(SENSOR, [101], read=5)             # and the next START is answered
                assert bytes(r.data) == data and all(r.acks), r
            MEASURED["target"] = 63e6 / (falls[-1] - falls[0])      # kbit/s on the wire, the rise times in it
        except (AssertionError, TimeoutError) as error:
            return str(error).split("\n")[0][:60]


async def shortest(dut, name, values, timing, **settings):
    """The last of the values, in the order given, up to which every transfer works, and the rate measured there."""
    best = rate = None
    for value in values:
        why = await target_works(dut, timing(value), **settings)
        if why:
            print("%s %d: %s" % (name, value, why), flush=True)
            break
        best, rate = value, MEASURED["target"]
    return best, rate


@cocotb.test(skip=model_only)
async def target_fastest(dut):
    """Case 2: the shortest times of a controller that the thread alone still follows, without stretching, with the
    slowest pull-up of Fast mode. Each is shortened alone: START hold and high time, low time (both with 2.5 us asked
    for), then the period. The rate is what the wire does, not what the controller was asked for."""
    slow = dict(rise_ns=300)
    high, _ = await shortest(dut, "START hold and high, ns", (600, 580, 560, 540, 520, 500, 450, 400),
                             lambda t: custom(2500, 2500 - t - 100, t), **slow)
    low, _ = await shortest(dut, "low, ns", (1300, 1100, 900, 700, 600, 500, 400),
                            lambda t: custom(2500, t, 2400 - t), **slow)
    _, rate = await shortest(dut, "asked kbit/s", (375, 400, 425, 450, 475, 500, 550, 600, 650, 700),
                             lambda r: custom(1e6 / r - 300, 0.58 * (1e6 / r - 300), 0.42 * (1e6 / r - 300)), **slow)
    print("thread: START hold and high >= %d ns, low >= %d ns, %.0f kbit/s" % (high, low, rate), flush=True)
    assert high <= 600 and low <= 1100 and rate >= 390
    assert "up to %.0f kbit/s" % rate in readme_text(), rate


@cocotb.test(skip=model_only)
async def target_unit_fastest(dut):
    """The same with the line unit, around the times of Fast-mode Plus and with its slowest pull-up."""
    unit = dict(speed=1_000_000, rise_ns=120)
    high, _ = await shortest(dut, "START hold and high, ns", (260, 220, 200, 160, 120),
                             lambda t: custom(1000, 1000 - t - 100, t, hold=100), **unit)
    low, _ = await shortest(dut, "low, ns", (500, 450, 400, 350, 300, 250),
                            lambda t: custom(1000, t, 900 - t, hold=100), **unit)
    _, rate = await shortest(dut, "asked kbit/s", (900, 1000, 1050, 1100, 1150, 1200),
                             lambda r: custom(1e6 / r - 120, 0.55 * (1e6 / r - 120), 0.45 * (1e6 / r - 120), hold=100),
                             **unit)
    print("line unit: START hold and high >= %d ns, low >= %d ns, %.0f kbit/s" % (high, low, rate), flush=True)
    assert high <= 260 and low <= 500 and rate >= 990
    assert "%.0f kbit/s with the line unit" % rate in readme_text(), rate


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_clock_error(dut, mode):
    """Case 2: Fast mode and Fast-mode Plus with the shortest times they allow, the clocks of both 100 ppm and 2 % apart."""
    for ppm, peer in ((-100, 20_000), (100, -20_000)):
        async with Chip(dut, TROUTES, ppm=ppm) as chip:
            bench = TargetBench(chip, mode)
            bench.master.time = Timebase(ppm=peer)
            bench.master.slack = 0.03                       # the model is at the minima after its own error
            await bench.load()
            r = await bench.transfer(SENSOR, [10] + list(pattern(20)))
            assert all(r.acks)
            r = await bench.transfer(SENSOR, [10], read=20)
            assert bytes(r.data) == pattern(20)
            chip.report.clean()


async def edges_of_target(dut, noise, mode):
    edges = []
    async with Chip(dut, TROUTES) as chip:
        bench = TargetBench(chip, mode, registers=pattern(16, 4))
        board = Board()
        lib.add(board, role="target", address=SENSOR, **bench.settings)
        if noise:
            add_noise(board)
        await chip.load(board)

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)

        async def at(time_ps):
            await delay((time_ps - (get_sim_time("ns") * 1000 - chip.start_ps)) / 1000)
        await at(3_000_000_000)
        chip.spawn(recorded(chip, [chip.wire(TSDA), chip.wire(TSCL)], edges))
        reader = chip.spawn(read_all_the_time()) if noise else None
        await at(3_100_000_000)
        await bench.transfer(SENSOR, [4, 0xC5, 0x3A])
        r = await bench.transfer(SENSOR, [2], read=8)
        assert bytes(r.data) == pattern(16, 4)[2:4] + b"\xc5\x3a" + pattern(16, 4)[6:10], r
        if reader:
            reader.cancel()
            await delay(10_000)
        chip.report.clean()
    return edges


@cocotb.test(skip=model_only)
@cocotb.parametrize(mode=["fast", "fast_plus"])
async def target_neighbours(dut, mode):
    """Case 4, the other role: the edges are where they are without the neighbours."""
    alone, crowded = await edges_of_target(dut, False, mode), await edges_of_target(dut, True, mode)
    assert len(alone) > 100 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=[100_000, 400_000, 1_000_000])
async def both_on_one_bus(dut, speed):
    """Controller and target on the same chip and the same two wires, four pins joined outside. The controller talks to
    the target and to an EEPROM of another author, and each side of the chip has its own thread."""
    async with Chip(dut, {SDA: 0, SCL: 1, TSDA: 0, TSCL: 1}) as chip:
        bench = Bench(chip, speed)
        eeprom = bench.eeprom(write_cycle_ns=0.3e6)
        board = Board()
        lib.add(board, threads=(2,), role="target", address=0x2B, registers=b"\x12\x34\x56\x78", speed=speed)
        await bench.load(board)
        sensor = await chip.host(lambda link: lib.I2cSensor(link, thread=2))
        assert await bench.transfer(0x2B, [0], read=4) == b"\x12\x34\x56\x78"
        await bench.transfer(0x2B, [8, 0xCA, 0xFE])
        assert await chip.host(lambda _: sensor.read(8, 2)) == b"\xca\xfe"
        await bench.transfer(EEPROM, [0, 0x99])
        await bench.host(lib.Eeprom24C02(bench.i2c).wait_ready)
        assert eeprom.memory[0] == 0x99
        await chip.host(lambda _: sensor.set(0, 0xABCD))
        assert await bench.transfer(0x2B, [0], read=2) == b"\xab\xcd"
        await delay(10_000)
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=[400_000, 1_000_000])
async def both_on_two_buses(dut, speed):
    """Both at the same time: the controller reads a sensor on one bus while another controller reads the chip on a
    second one."""
    async with Chip(dut, {SDA: 0, SCL: 1, TSDA: 2, TSCL: 3}) as chip:
        bench = Bench(chip, speed)
        bench.sensor(registers={i: 255 - i for i in range(256)})
        for name in (TSDA, TSCL):
            chip.pull(name, rise_ns=RISE[speed])
        master = device.I2cController(chip.wire(TSDA, 0), chip.wire(TSCL, 0), mode_of(speed))
        chip.spawn(device.I2cChecker(chip.wire(TSDA), chip.wire(TSCL), chip.report, mode=mode_of(speed)).run())
        board = Board()
        lib.add(board, threads=(2,), role="target", address=0x2B, registers=pattern(64, 6), speed=speed)
        await bench.load(board)

        async def other():
            results = []
            for _ in range(8):
                await delay(2_000)
                results.append(bytes((await master.transfer(0x2B, [0], read=32)).data))
            return results
        task = chip.spawn(other())
        for _ in range(8):
            assert await bench.transfer(SENSOR, [0], read=32) == bytes(range(255, 223, -1))
        assert await task == [pattern(64, 6)[:32]] * 8
        await delay(10_000)
        chip.report.clean()


# --------------------------------------------------------------------------------------------- resources

@cocotb.test(skip=model_only)
async def resources(dut):
    luts = int(compile_file(HERE / "target_unit.v").report.split("/")[0])
    controller, target = lib.add(Board()), lib.add(Board(), role="target")
    unit = lib.add(Board(), role="target", speed=1_000_000)
    words = len(controller.words), len(target.words), len(unit.words)
    data = lib.LIST + lib.LIST_SIZE, 4 + lib.REGISTERS
    print("resources: controller 1 thread, 0 line units, 0 LUTs, %d program words, %d data words, 883.2 kbit/s; target "
          "1 thread, 0 line units, 0 LUTs, %d program words, %d data words, 492 kbit/s; target 1 thread, 1 line unit, "
          "%d LUTs, %d program words, %d data words, 1179 kbit/s"
          % (words[0], data[0], words[1], data[1], luts, words[2], data[1]), flush=True)
    text = readme_text()
    for claim in ("Controller: %d program words, %d data words" % (words[0], data[0]),
                  "Target: %d program words, %d data words" % (words[1], data[1]),
                  "%d LUTs, %d program words" % (luts, words[2])):
        assert claim in text, claim


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=[100_000, 400_000, 1_000_000])
async def stretch_limit(dut, speed):
    """The limit counts from where the chip releases SCL, the same at every clock of a transfer: a microsecond less
    than stretch_us passes, half a microsecond more does not."""
    async with Chip(dut, ROUTES) as chip:
        bench = Bench(chip, speed, rise_ns=0, stretch_us=20)
        bench.sensor(registers={3: 0x96, 4: 15})
        await bench.load()
        other = Saboteur(chip)
        edges = Edges(chip)
        assert await write_then_read(bench) == b"\x96\x0f"
        lows = [rise - fall for fall, rise in zip(edges.falls, edges.rises)]
        assert len(lows) == 47, lows
        wrong = []
        for k, low in enumerate(lows):
            for extra, over in ((19_000, False), (20_500, True)):
                hold = chip.spawn(other.hold_at_clock(other.scl, k, low + extra))
                try:
                    assert await write_then_read(bench) == b"\x96\x0f"
                    failed = False
                except lib.SclHeld:
                    failed = True
                await hold
                await delay(5_000)
                if failed != over:
                    wrong.append((k, extra))
                if failed:  # no STOP was sent: one clean transfer, so that the next one starts on an idle bus
                    assert await write_then_read(bench) == b"\x96\x0f"
        assert not wrong, wrong
