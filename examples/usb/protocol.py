import os
import struct

import cocotb
from cocotb.task import resume
from common import Timebase, delay
from devices.usb import device as dev

import usb
from bench import Chip
from quartet.asm import assemble
from quartet.board import Board

HARDWARE = os.environ.get("CHIP", "model") != "model"
SHORT = 200_000                     # a frame in ns, in the cases that do not look at long times
SPI_BIT = 125                       # ns: 8 MHz
KEY, NO_KEY = bytes.fromhex("0000040000000000"), bytes(8)
DEVICE, CONFIG, HID, REPORT = (0x0680, 0x0100, 0), (0x0680, 0x0200, 0), (0x0681, 0x2100, 0), (0x0681, 0x2200, 0)
LANGUAGE, NAME = (0x0680, 0x0300, 0), (0x0680, 0x0301, 0x0409)
NOISE = "top: " + "ld r0, [1]\n st r0, [2]\n" * 120 + " jmp top\n"


class Host(dev.Host):
    """The host of the device library, with any index and a data stage in both directions."""

    async def reset(self, ms=None):
        if ms is None:
            return await super().reset()
        dev.drive(self.pair, dev.SE0)
        await self.time.wait(ms * 1e6)
        dev.release(self.pair)
        self.address = self.toggle = 0
        self.due = dev.now() + 10 * self.sp.bit
        await self.sleep_ms(11)

    async def request(self, key, length=0, data=None):
        await self.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *key, length if data is None else len(data)))
        if data is not None:
            await self.transaction(dev.OUT, 0, 1, data)
        result, toggle, chunk = b"", 1, bytes(8)
        while data is None and len(chunk) == 8 and len(result) < length:
            chunk = await self.transaction(dev.IN, 0, toggle)
            result, toggle = result + chunk, toggle ^ 1
        if length:
            await self.transaction(dev.OUT, 0, 1)
        else:
            assert await self.transaction(dev.IN, 0, 1) == b""
        return result

    async def refused(self, key, length=0):
        try:
            await self.request(key, length)
        except ValueError:
            return
        raise AssertionError("accepted %04x %04x %04x" % key)

    async def silent(self, raw, **how):
        """Sends a packet that nobody may answer."""
        await self.send(raw, **how)
        event = await self.read(18)
        assert event is None, event
        await self.time.wait(2 * self.sp.bit)


class Bus:
    """The chip as a keyboard, a USB host at the other end of the wire and a checker that listens."""

    def __init__(self, dut, *, ppm=0, host_ppm=0, jitter=0, skew=0, ms=SHORT, hz=60_000_000, neighbours=False,
                 dp="uio0", dm="uio1", **settings):
        self.names = dp, dm
        self.chip = Chip(dut, {dp: 0, dm: 1}, hz=hz, ppm=ppm)
        self.chip.pull(dp, 0)
        self.chip.pull(dm, 1)
        self.time, self.jitter, self.skew, self.ms = Timebase(host_ppm, jitter, 4), jitter, skew, ms
        self.board = Board()
        self.device = usb.add(self.board, hz=hz, pins=self.names, **settings)
        if neighbours:
            for thread in set(range(4)) - {self.device.thread}:
                self.board.thread(thread, assemble(NOISE), group=1)

    async def __aenter__(self):
        chip = await self.chip.__aenter__()
        await chip.host(self.board.plan().apply)
        self.host = Host(self.pair(0), self.time, self.ms, self.skew)
        self.checker = dev.Checker(self.pair(), chip.report, self.ms, edge_error=self.jitter,
                                   reset_ms=0.01 if HARDWARE else 50)
        chip.spawn(self.checker.run())
        await delay(20_000)
        return self

    async def __aexit__(self, *error):
        return await self.chip.__aexit__(*error)

    def pair(self, device=None):
        return [self.chip.wire(name, device) for name in self.names]

    async def enumerate(self):
        """What Host.enumerate does, with a short reset in the RTL."""
        host = self.host
        if not HARDWARE:
            return await host.enumerate()
        await host.reset(0.02)
        assert len(await host.request(DEVICE, 8)) == 8
        await host.request((0x0500, 5, 0))
        host.address = 5
        await host.sleep_ms(2 if HARDWARE else 3)
        result = await host.request(DEVICE, 18), await host.request(CONFIG, 255)
        await host.request((0x0900, 1, 0))
        host.toggle = 0
        return result

    async def keyboard(self, function):
        """function(keyboard) runs as in the host computer. In the model a transfer takes no time, so it is added."""
        def run(link):
            transfer = link.transfer
            def timed(frame):
                resume(self.spi_time)(len(frame))
                return transfer(frame)
            if not HARDWARE:
                link.transfer = timed
            return function(usb.Keyboard(link, self.device))
        return await self.chip.host(run)

    async def spi_time(self, size):
        await delay(size * 8 * SPI_BIT)

    async def deliver(self, report):
        """The keyboard sends and the USB host asks until it has it."""
        task = self.chip.spawn(self.keyboard(lambda keyboard: keyboard.send(report)))
        await delay(60_000)
        got = await self.host.transaction(dev.IN, 1, self.host.toggle)
        assert got == report, got
        self.host.toggle ^= 1
        await task

    def turns(self):
        """Bits of time from the end of a packet to our answer."""
        sent, last, result = {dev.ACK, dev.NAK, dev.STALL, *dev.DATA}, None, []
        for event in self.checker.events:
            if event.raw and last and event.raw[0] in sent and (
                    last.raw[0] == dev.IN or last.raw[0] in dev.DATA and self.op != dev.IN):
                result.append((event.start - last.end) / dev.BIT)
            if event.raw and event.raw[0] in dev.TOKENS:
                self.op = event.raw[0]
            last = event if event.raw else None
        return min(result), max(result)

    async def good(self, bad_packets=0):
        """No broken rule, no error in the chip, and it still works."""
        self.chip.report.clean()
        errors = await self.keyboard(lambda keyboard: keyboard.errors())
        assert errors == {"bad packets": bad_packets, "thread": 0, "line unit": 0}, errors


@cocotb.test()
async def complete(dut):
    """Enumeration, a key, the lights, and the numbers."""
    async with Bus(dut, ms=SHORT if HARDWARE else 1e6, jitter=0.3, skew=0.099) as bus:
        host, chip, want = bus.host, bus.chip, bus.device.descriptors
        assert not await bus.keyboard(lambda keyboard: keyboard.ready())
        assert await bus.enumerate() == (want[DEVICE], want[CONFIG])
        assert await host.request(REPORT, 200) == want[REPORT]
        await bus.keyboard(lambda keyboard: keyboard.wait_ready())
        assert await host.transaction(dev.IN, 1, 0) is None                     # NAK: no key
        await bus.deliver(KEY)
        await bus.deliver(NO_KEY)
        await host.request((0x0921, 0x0200, 0), data=b"\x02")
        assert await bus.keyboard(lambda keyboard: keyboard.lights()) == 2
        await host.refused((0x0600, 0x0100, 0))
        await bus.good()
        assert not host.retries
        host.errors.clean()
        print("usb: 1 thread, 1 line unit, 16 LUTs, %d program words, %d data words, 1.5 Mbit/s, answers in %.2f to %.2f"
              " bits" % (bus.device.words, len(dict(bus.board._threads[0, 0]["data"])), *bus.turns()), flush=True)


@cocotb.test(skip=HARDWARE)
async def typing(dut):
    """The host computer types while the USB host asks every ten frames."""
    async with Bus(dut) as bus:
        await bus.enumerate()
        text, reports = bus.chip.spawn(bus.keyboard(lambda keyboard: keyboard.type("Hi"))), []
        while len(reports) < 4:
            report = await bus.host.poll()
            reports += [report] if report else []
        await text
        assert [r[0:3:2] for r in reports] == [b"\x02\x0b", b"\0\0", b"\0\x0c", b"\0\0"], reports
        def nobody_asks(keyboard):
            try:
                keyboard.send(KEY, timeout=0.0005)
            except usb.UsbError as error:
                return error
        late = bus.chip.spawn(bus.keyboard(nobody_asks))
        await bus.host.sleep_ms(5)
        assert await late
        assert await bus.host.poll() == KEY
        await bus.good()


@cocotb.test(skip=HARDWARE)
async def chapter9(dut):
    async with Bus(dut) as bus:
        host, want = bus.host, bus.device.descriptors
        await host.reset()
        status, protocol, idle = (0x0080, 0, 0), (0x03A1, 0, 0), (0x02A1, 0, 0)
        # Address 0, without configuration
        assert await host.request(DEVICE, 64) == want[DEVICE]
        await host.silent(dev.token(dev.IN, 0, 1))
        await host.refused((0x0082, 0, 0x81), 2)
        # An address that was refused, or whose transfer was cut, does not count
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", 0x0500, 9, 0, 0))
        assert await host.request(DEVICE, 8) == want[DEVICE][:8]
        for address in (0x7F, 0x2A, 5):
            await host.request((0x0500, address, 0))
            old, host.address = host.address, address
            await host.sleep_ms(3)
            assert await host.request(DEVICE, 18) == want[DEVICE]
            await host.silent(dev.token(dev.IN, old, 0))
        assert await host.request((0x0880, 0, 0), 1) == b"\0"
        # Lengths: less than there is, more, and a multiple of 8 that ends with an empty packet
        for length in (1, 2, 7, 8, 9, 16, 17, 33, 34, 35, 255, 256, 4096, 65535):
            assert await host.request(CONFIG, length) == want[CONFIG][:length], length
        assert len(want[NAME]) == 16 and await host.request(NAME, 255) == want[NAME]
        assert await host.request(LANGUAGE, 255) == want[LANGUAGE]
        assert await host.request(HID, 9) == want[HID] == want[CONFIG][18:27]
        # The host may stop reading at any time, and a new SETUP cuts the old transfer
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 34))
        await host.transaction(dev.IN, 0, 1)
        await host.transaction(dev.OUT, 0, 1)
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 34))
        await host.transaction(dev.IN, 0, 1)
        assert await host.request(status, 2) == b"\x01\0"
        # Configuration
        await host.refused((0x0900, 2, 0))
        await host.request((0x0900, 1, 0))
        assert await host.request((0x0880, 0, 0), 1) == b"\x01"
        assert await host.request((0x0081, 0, 0), 2) == await host.request((0x0082, 0, 0), 2) == b"\0\0"
        assert await host.request((0x0A81, 0, 0), 1) == b"\0"
        await bus.deliver(KEY)
        # Halt, and the toggle that goes back to DATA0
        await host.request((0x0302, 0, 0x81))
        assert await host.request((0x0082, 0, 0x81), 2) == b"\x01\0"
        try:
            await host.transaction(dev.IN, 1, 1)
            raise AssertionError("a halted endpoint answers")
        except ValueError:
            pass
        await host.request((0x0102, 0, 0x81))
        assert await host.request((0x0082, 0, 0x81), 2) == b"\0\0"
        host.toggle = 0
        bus.checker.toggles[5 | 1 << 7, True] = 0                               # the checker does not know this request
        await bus.deliver(NO_KEY)
        await host.request((0x0B01, 0, 0))
        host.toggle = 0
        bus.checker.toggles[5 | 1 << 7, True] = 0
        # HID
        await bus.deliver(KEY)
        assert await host.request((0x01A1, 0x0100, 0), 8) == KEY
        assert await host.request(protocol, 1) == b"\x01"
        await host.request((0x0B21, 0, 0))
        assert await host.request(protocol, 1) == b"\0"
        assert await host.request(idle, 1) == b"\x7d"
        await host.request((0x0A21, 0x0500, 0))                                 # again every 20 ms
        assert await host.request(idle, 1) == b"\x05"
        assert await host.transaction(dev.IN, 1, host.toggle) == KEY            # that time has already passed
        host.toggle ^= 1
        assert await host.transaction(dev.IN, 1, host.toggle) is None
        await host.sleep_ms(22)
        assert await host.transaction(dev.IN, 1, host.toggle) == KEY
        host.toggle ^= 1
        await host.request((0x0A21, 0, 0))
        await host.sleep_ms(30)
        assert await host.transaction(dev.IN, 1, host.toggle) is None
        # What it does not have
        for key in [(0x0680, 0x0600, 0), (0x0680, 0x0302, 0x0409), (0x0680, 0x0301, 0x0407), (0x0C82, 0, 0x81),
                    (0xEE80, 0, 0), (0x0082, 0, 0x82), (0x0A81, 0, 1), (0x0081, 0, 1), (0x0681, 0x2300, 0)]:
            await host.refused(key, 8)
        for key in [(0x0300, 1, 0), (0x0100, 1, 0), (0x0B01, 1, 0), (0x0302, 0, 0x82), (0x0000, 0, 0)]:
            await host.refused(key)
        # Another endpoint, another device, and configuration 0
        await host.silent(dev.token(dev.IN, 5, 2))
        await host.silent(dev.token(dev.IN, 6, 0))
        await host.request((0x0900, 0, 0))
        await host.silent(dev.token(dev.IN, 5, 1))
        await host.refused((0x0302, 0, 0x81))
        # A second reset takes the address away
        await host.reset()
        assert await host.request(DEVICE, 18) == want[DEVICE]
        assert not await bus.keyboard(lambda keyboard: keyboard.ready())
        await bus.good()


@cocotb.test(skip=HARDWARE)
async def limits(dut):
    """The clocks that the standard allows, and the slowest clock of the chip."""
    for ppm, host_ppm in ((100, -500), (-100, 500), (14900, -500), (-14900, 500)):
        async with Bus(dut, ppm=ppm, host_ppm=host_ppm, jitter=0.3, skew=0.099) as bus:
            await bus.enumerate()
            await bus.deliver(KEY)
            await bus.good()


@cocotb.test(skip=HARDWARE)
async def slow_chip(dut):
    """The program takes the same clocks to decide with any clock, so the slowest chip is the limit. 7.1.18.1: 6.5 bits."""
    for mhz, limit in ((66, 6.5), (54, 6.5), (48, 7.5)):
        async with Bus(dut, hz=mhz * 1_000_000) as bus:
            await bus.enumerate()
            await bus.deliver(KEY)
            assert await bus.host.transaction(dev.IN, 1, bus.host.toggle) is None
            await bus.good()
            first, last = bus.turns()
            print("chip at %d MHz: answers in %.2f to %.2f bits" % (mhz, first, last), flush=True)
            assert 2 <= first and last <= limit


async def edges(dut, neighbours, **settings):
    """Times of every edge of both pins in the same work, from a fixed clock of the chip on."""
    async with Bus(dut, neighbours=neighbours, **settings) as bus:
        start = bus.chip.time_of(400_000) / 1000
        await delay(start - dev.now())
        times = []
        async def listen(pin):
            while True:
                await pin.change()
                times.append((round(dev.now() - start, 3), pin.wire._path, pin.read()))
        async def read():
            while True:
                await bus.chip.read(0, 0x000, 64)
        for pin in bus.pair():
            bus.chip.spawn(listen(pin))
        if neighbours:
            bus.chip.spawn(read())
        host = bus.host
        await host.reset(0.02)
        assert await host.request(DEVICE, 18) == bus.device.descriptors[DEVICE]
        await host.request((0x0500, 5, 0))
        host.address = 5
        await host.sleep_ms(3)
        await host.request((0x0900, 1, 0))
        assert await host.request(CONFIG, 255) == bus.device.descriptors[CONFIG]
        assert await host.transaction(dev.IN, 1, 0) is None
        rules = {rule.rule for rule in bus.chip.report.violations} - {"RESET", "RECOVER"}     # the reset was short
        assert not rules, rules
        assert await bus.chip.read(0, 0x607, 2) == [0, 0]
        return times


@cocotb.test(skip=HARDWARE)
async def neighbours(dut):
    """The other threads use the bus in every instruction, in another group, and the host reads without pause."""
    for settings in ({}, {"threads": (3,), "group": 2, "dp": "uio6", "dm": "uio3"}):
        alone, together = [await edges(dut, noisy, **settings) for noisy in (False, True)]
        assert len(alone) > 1000 and alone == together
        print(len(alone), "edges at the same times", flush=True)


@cocotb.test(skip=HARDWARE)
async def damaged(dut):
    """Every fault of the device library, and some more. The keyboard stays silent, counts it and the next transfer works."""
    async with Bus(dut) as bus:
        host, expected = bus.host, set()
        await bus.enumerate()
        bad = 0

        async def alive():
            assert await host.request((0x0880, 0, 0), 1) == b"\x01"
            errors = await bus.keyboard(lambda keyboard: keyboard.errors())
            assert errors == {"bad packets": bad, "thread": 0, "line unit": 0}, (errors, bad)

        setup = dev.token(dev.SETUP, 5, 0)
        request = dev.data(0, struct.pack("<4H", 0x0880, 0, 0, 1))
        for fault in ("SYNC", "PID", "CRC5"):
            await host.silent(dev.token(dev.IN, 5, 0), fault=fault)
            await host.send(setup, fault=fault)
            await host.time.wait(2 * dev.BIT)
            await host.silent(request)
            await alive()
        for fault in ("SYNC", "PID", "CRC16"):
            await host.send(setup)
            await host.time.wait(2 * dev.BIT)
            await host.silent(request, fault=fault)
            bad += fault != "SYNC"
            await alive()
        # A stuffed bit with the wrong value, in a token and in data
        await host.silent(dev.token(dev.IN, 0x7F, 15), fault="STUFF")
        await host.send(dev.token(dev.OUT, 5, 0))
        await host.time.wait(2 * dev.BIT)
        await host.silent(dev.data(1, b"\xff\xff"), fault="STUFF")
        bad += 1
        await alive()
        # Wrong sizes: a short SETUP, a packet without end and one cut in the middle of a byte
        await host.send(setup)
        await host.time.wait(2 * dev.BIT)
        await host.silent(dev.data(0, bytes(4)))
        bad += 1
        await host.silent(dev.data(0, bytes(range(40))))
        bad += 1
        await alive()
        dev.drive(host.pair, dev.K)
        await host.time.wait(3 * dev.BIT)
        await host.eop()
        await host.time.wait(20 * dev.BIT)
        # A SETUP whose data does not come, and then an answer that belongs to nobody
        await host.silent(setup)
        await host.silent(bytes([dev.ACK]))
        await alive()
        # Glitches: one line for a moment, both low for less than a bit
        for state, width in ((dev.SE0, 100), (dev.K, 100), (dev.SE1, 200), (dev.SE0, 400)):
            dev.drive(host.pair, state)
            await delay(width)
            dev.drive(host.pair, dev.J)
            await host.time.wait(20 * dev.BIT)
            dev.release(host.pair)
            await alive()
        # Our data arrives but the ACK is lost: the same data with the same toggle again, and the report is not taken
        task = bus.chip.spawn(bus.keyboard(lambda keyboard: keyboard.send(KEY)))
        await delay(60_000)
        for how in ("nothing", "PID", None):
            await host.send(dev.token(dev.IN, 5, 1))
            event = await host.read(18)
            assert event.raw == dev.data(host.toggle, KEY)
            await host.time.wait(3 * dev.BIT)
            if how != "nothing":
                await host.send(bytes([dev.ACK]), fault=how)
            await host.time.wait(20 * dev.BIT)
            assert how is None or not task.done()
        bad += 1                                                                # the ACK with a wrong PID
        await task
        host.toggle ^= 1
        # A reset in the middle of a packet of the host
        for state in (dev.K, dev.J, dev.K, dev.J, dev.K, dev.J, dev.K, dev.K, dev.J):
            dev.drive(host.pair, state)
            await host.time.wait(dev.BIT)
        await host.reset()
        await host.request((0x0500, 5, 0))
        host.address = 5
        await host.sleep_ms(3)
        await host.request((0x0900, 1, 0))
        host.toggle = 0
        await bus.deliver(NO_KEY)
        await alive()
        print("bad packets seen:", bad, flush=True)


@cocotb.test(skip=HARDWARE)
async def suspend(dut):
    """The bus stops, the host wakes it up with a long K and the end of a packet, and everything is as before. 7.1.7.6"""
    async with Bus(dut) as bus:
        host = bus.host
        await bus.enumerate()
        bus.checker.timer.cancel()                                              # it does not know this state
        await delay(5e6)
        dev.drive(host.pair, dev.K)
        await delay(20e6)
        await host.eop()
        host.due = dev.now() + 50_000
        await host.sleep_ms(2)
        bus.chip.report.violations.clear()
        bus.checker.last_keep = None
        await bus.deliver(KEY)
        assert await host.request((0x0880, 0, 0), 1) == b"\x01"
        await bus.good()


@cocotb.test()
async def wrong_constant(dut):
    """The answer waits 6 bits more. The host still understands it, so only the checker can tell."""
    async with Bus(dut, constants={"T_TURN": 150 + 6 * 40}) as bus:
        await bus.host.reset(0.02 if HARDWARE else None)
        await bus.host.request(DEVICE, 8)
        bus.chip.report.expect("TURN")
        print("detected", bus.chip.report.violations[0], flush=True)
