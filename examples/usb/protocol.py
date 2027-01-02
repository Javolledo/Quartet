import functools
import os
import struct

import cocotb
from cocotb.task import resume
from common import Timebase, delay
from devices.usb import device as dev

import usb
from bench import Chip
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board
from quartet.link import Link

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
        except dev.Stalled:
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

    def forgive(self, *rules):
        """The USB host of this test breaks these rules on purpose, each of them, and the chip may break no other."""
        report = self.chip.report
        report.violations = [v for v in report.violations if v.rule not in rules]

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
        except dev.Stalled:
            pass
        await host.request((0x0102, 0, 0x81))
        assert await host.request((0x0082, 0, 0x81), 2) == b"\0\0"
        host.toggle = 0
        await bus.deliver(NO_KEY)
        await host.request((0x0B01, 0, 0))
        host.toggle = 0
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
@cocotb.parametrize(hz=(66_000_000, 60_000_000, 58_500_000, 51_000_000))
async def slow_chip(dut, hz):
    """The program takes the same clocks to decide with any clock, so the slowest chip is the limit. 7.1.18.1: 6.5 bits, or 7.5 with a fixed
    cable. The time counts from the end of the packet, and the latest answer comes after the shortest end that a receiver takes: 670 ns
    (table 7-9). The places of the end against the turns of the thread are 16 parts of a bit."""
    limit = 6.5 if hz >= 58_500_000 else 7.5
    async with Bus(dut, hz=hz, ppm=-14900, neighbours=True) as bus:
        await bus.enumerate()
        host = bus.host
        host.send = functools.partial(host.send, eop=670)
        for i in range(16):
            await host.sleep_ms(1)
            await delay(dev.BIT * i / 16)
            assert await host.transaction(dev.IN, 1, host.toggle) is None
            await bus.deliver(KEY)
        bus.forgive("EOP")
        await bus.good()
        first, last = bus.turns()
        print("chip at %.1f MHz: answers in %.2f to %.2f bits" % (hz / 1e6, first, last), flush=True)
        assert 2 <= first and last <= limit


@cocotb.test(skip=HARDWARE)
@cocotb.parametrize(letters=range(8))
async def whole_packets(dut, letters):
    """The USB host asks for more than the 8 bytes of a report: it gets them and then an empty packet (8.5.3.2), from both buffers. Names of
    other lengths move them in the page, and the end of the page is a place where this failed."""
    async with Bus(dut, name="x" * letters) as bus:
        await bus.enumerate()
        for report in (KEY, bytes(8), KEY):
            await bus.deliver(report)
            assert await bus.host.request((0x01A1, 0x0100, 0), 64) == report, [hex(block) for block in bus.device.reports]
        await bus.good()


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
        bus.forgive("RESET", "RECOVER")                                         # the reset was short
        bus.chip.report.clean()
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


RESET = 90_000                      # ns, instead of 10 ms. The chip can be sending 8 bytes, and sees it after them


async def resets(dut, *names):
    """A reset that starts in every state and at every distance from the last packet, in bits: 0 makes its two low bits
    longer, 1 is right after them, and 18 the time limit of an answer. Then the old address is gone and the new one works."""
    async with Bus(dut) as bus:
        host, count, bit = bus.host, 0, dev.BIT
        request = struct.pack("<4H", *CONFIG, 34)

        async def start(raw, length=None):
            for state in dev.encode(raw)[:length]:
                dev.drive(host.pair, state)
                await host.time.wait(bit)

        async def last(raw, bits):
            if not bits:
                return await start(raw)
            await host.send(raw)
            await host.time.wait((bits - 1) * bit)

        def token(op, endpoint, address=5):
            return lambda bits: last(dev.token(op, address, endpoint), bits)

        def after(op, payload, toggle=0):
            async def data(bits):
                await host.send(dev.token(op, 5, 0))
                await host.time.wait(2 * bit)
                await last(dev.data(toggle, payload), bits)
            return data

        def ours(endpoint, acknowledged):
            async def data(bits):
                if endpoint:
                    await bus.keyboard(ready_to_send)
                else:
                    await host.transaction(dev.SETUP, 0, 0, request)
                await host.send(dev.token(dev.IN, 5, endpoint))
                assert (await host.read(18)).raw[0] in dev.DATA
                await host.time.wait(3 * bit if acknowledged else max(bits, 1) * bit)
                if acknowledged:
                    await last(bytes([dev.ACK]), bits)
            return data

        def ready_to_send(keyboard):
            try:
                keyboard.send(KEY, timeout=1e-6)
            except usb.UsbError:
                pass                                                            # nobody has asked yet

        async def report(bits):
            await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", 0x0921, 0x0200, 0, 1))
            await after(dev.OUT, b"\x02", 1)(bits)

        def inside(raw):
            return lambda bits: start(raw, round(2 * bits) + 1)

        states = {
            "idle": lambda bits: last(dev.token(dev.IN, 6, 1), bits), "SETUP": token(dev.SETUP, 0), "OUT 0": token(dev.OUT, 0),
            "IN 0": token(dev.IN, 0), "IN 1": token(dev.IN, 1), "request": after(dev.SETUP, request),
            "short request": after(dev.SETUP, request[:5]), "data 0": report, "our data 0": ours(0, False),
            "our data 1": ours(1, False), "ACK 0": ours(0, True), "ACK 1": ours(1, True),
            "inside a token": inside(dev.token(dev.OUT, 5, 1)), "inside data": inside(dev.data(0, bytes(range(8))))}
        await host.reset(0.02)

        async def again():
            await host.request((0x0500, 5, 0))
            host.address = 5
            await host.silent(dev.token(dev.IN, 5, 1))
            await host.request((0x0900, 1, 0))

        await again()
        for name in names:
            for bits in (0, 1, 1.5, 2, 2.5, 3, 4, *range(5, 19)):
                await host.time.wait(count % 20 / 5 * bit)
                await states[name](bits)
                bus.chip.pull(bus.names[1], 0)                                  # the resistor, because the chip can be about
                dev.release(host.pair)                                          # to answer, and a fight has no level
                await delay(RESET)
                bus.chip.pull(bus.names[1], 1)
                await delay(5000)
                host.due, host.address, retries = None, 0, host.retries
                bus.chip.report.violations.clear()                              # a cut packet can break any rule
                try:
                    if count % 2:
                        await host.eop()
                        await host.time.wait(2 * bit)
                    await host.silent(dev.token(dev.IN, 5, 0))
                    await host.silent(dev.token(dev.IN, 5, 1))
                    await again()
                    errors = await bus.keyboard(lambda keyboard: keyboard.errors())
                    assert not errors["thread"] and not errors["line unit"] and host.retries == retries, errors
                    bus.forgive("RECOVER", "KEEP")                              # no 10 ms, and no frames
                    bus.chip.report.clean()
                except Exception as error:
                    raise AssertionError("reset after %s, %s bits" % (name, bits)) from error
                count += 1
        print(count, "resets", flush=True)


@cocotb.test(skip=HARDWARE)
async def resets_tokens(dut):
    await resets(dut, "idle", "SETUP", "OUT 0", "IN 0", "IN 1", "inside a token", "inside data")


@cocotb.test(skip=HARDWARE)
async def resets_data(dut):
    await resets(dut, "request", "short request", "data 0", "our data 0", "our data 1", "ACK 0", "ACK 1")


@cocotb.test(skip=HARDWARE)
async def setup_sizes(dut):
    """SETUP with good CRC and 0 to 12 bytes. Only 8 get an answer, and the others change nothing: 8.5.3."""
    close = struct.pack("<4H", 0x0900, 0, 0, 0)                                 # configuration 0 would close the endpoint
    async with Bus(dut) as bus:
        host, bad = bus.host, 0
        await bus.enumerate()
        for size in (*range(8), *range(9, 13)):
            for payload in (close * 2, b"\xff" * 12):
                await host.send(dev.token(dev.SETUP, 5, 0))
                await host.time.wait(2 * dev.BIT)
                await host.silent(dev.data(0, payload[:size]))
                bad += 1
                assert await host.transaction(dev.IN, 1, 0) is None             # open, and without a new report
                assert await host.request((0x0880, 0, 0), 1) == b"\x01"
        errors = await bus.keyboard(lambda keyboard: keyboard.errors())
        assert errors == {"bad packets": bad, "thread": 0, "line unit": 0} and not host.retries, errors
        bus.forgive("SIZE", "KEEP")
        bus.chip.report.clean()


@cocotb.test(skip=HARDWARE)
async def toggles(dut):
    """Both toggles in every stage of a control transfer, and every ACK lost: 8.5.3, 8.6."""
    async with Bus(dut) as bus:
        host, want, count, bit = bus.host, bus.device.descriptors[CONFIG], 0, dev.BIT
        await bus.enumerate()

        async def packet(op, toggle, payload):
            await host.send(dev.token(op, 5, 0))
            await host.time.wait(2 * bit)
            await host.send(dev.data(toggle, payload))
            event = await host.read(18)
            await host.time.wait((3 if event else 18) * bit)
            return event and event.raw

        async def received(toggle, payload, lost):
            """Our data. If the ACK is lost, it has to come again with the same toggle."""
            for last in [False] * lost + [True]:
                await host.send(dev.token(dev.IN, 5, 0))
                raw = (await host.read(18)).raw
                assert raw == dev.data(toggle, payload), (raw, toggle, payload)
                await host.time.wait(3 * bit)
                if last:
                    await host.send(bytes([dev.ACK]))
                    await host.time.wait(2 * bit)
                else:
                    await host.time.wait(18 * bit)

        async def lights():
            return await bus.keyboard(lambda keyboard: keyboard.lights())

        ack = bytes([dev.ACK])
        for wrong in range(3):                                                  # times that the wrong toggle comes first
            for lost in range(3):                                               # times that each ACK is lost
                before, new, request = await lights(), 1 + count % 7, struct.pack("<4H", 0x0921, 0x0200, 0, 1)
                for _ in range(wrong):
                    assert await packet(dev.SETUP, 1, request) is None
                for _ in range(1 + lost):
                    assert await packet(dev.SETUP, 0, request) == ack
                for _ in range(wrong):
                    assert await packet(dev.OUT, 0, bytes([new ^ 7])) == ack
                    assert await lights() == before, "DATA0 was taken"
                for _ in range(1 + lost):
                    assert await packet(dev.OUT, 1, bytes([new])) == ack
                for _ in range(wrong):
                    assert await packet(dev.OUT, 0, bytes([new ^ 7])) == ack
                await received(1, b"", lost)
                assert await lights() == new
                # Data from the chip: SETUP, IN, OUT
                for _ in range(1 + lost):
                    assert await packet(dev.SETUP, 0, struct.pack("<4H", *CONFIG, 255)) == ack
                for start in range(0, len(want) + 1, 8):
                    await received(1 ^ start // 8 % 2, want[start:start + 8], lost)
                for toggle in [0] * wrong + [1] * (1 + lost):
                    assert await packet(dev.OUT, toggle, b"") == ack
                # Without data: SETUP, IN
                for _ in range(1 + lost):
                    assert await packet(dev.SETUP, 0, struct.pack("<4H", 0x0A21, count << 8, 0, 0)) == ack
                await received(1, b"", lost)
                assert await host.request((0x02A1, 0, 0), 1) == bytes([count])
                count += 1
        bus.forgive("TOGGLE", "ORDER", "KEEP")
        bus.chip.report.clean()
        print(3 * count, "control transfers", flush=True)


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
        bus.forgive("STUFF", "KEEP")                                            # the long K
        bus.chip.report.clean()
        bus.checker.last_keep = None
        await bus.deliver(KEY)
        assert await host.request((0x0880, 0, 0), 1) == b"\x01"
        await bus.good()


@cocotb.test(skip=HARDWARE)
async def idle_repeat(dut):
    """After the idle time the same report goes again. The host computer sends a new one before, during and after that, and
    ACKs are lost. Until its ACK comes, data cannot change (8.6.4), and no report may be lost."""
    async with Bus(dut) as bus:
        host, old, count = bus.host, KEY, 0
        await bus.enumerate()
        await bus.deliver(old)
        await host.request((0x0A21, 0x0100, 0))                                 # every 4 frames
        for lost in range(3):
            for early in range(3):                                              # packets with the old report before the new one
                count += 1
                new = bytes((0, 0, count, 0, 0, 0, 0, 0))
                await host.sleep_ms(6)
                seen, task, sent = [], None, 0
                while new not in seen:
                    if sent == early:
                        task = bus.chip.spawn(bus.keyboard(lambda keyboard: keyboard.send(new)))
                        await delay(60_000)
                    assert sent < 12, (lost, early, seen)
                    await host.send(dev.token(dev.IN, 5, 1))
                    raw = (await host.read(18)).raw
                    sent += 1
                    if raw != bytes([dev.NAK]):
                        report = old if not seen else new
                        assert raw == dev.data(host.toggle, report), (lost, early, sent, raw)
                        if sent % (lost + 1) == 0:
                            await host.time.wait(3 * dev.BIT)
                            await host.send(bytes([dev.ACK]))
                            host.toggle ^= 1
                            seen.append(report)
                    await host.time.wait(20 * dev.BIT)
                await task
                old = new
        await host.request((0x0A21, 0, 0))
        await host.sleep_ms(8)
        assert await host.transaction(dev.IN, 1, host.toggle) is None
        bus.forgive("ORDER", "KEEP")                                            # the lost ACKs
        await bus.good()


@cocotb.test(skip=HARDWARE)
async def long_ack(dut):
    """A handshake is one byte. A longer one is none, 8.4.5, so the same data come again."""
    async with Bus(dut) as bus:
        host, want = bus.host, bus.device.descriptors[DEVICE]
        await bus.enumerate()
        task = bus.chip.spawn(bus.keyboard(lambda keyboard: keyboard.send(KEY)))
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *DEVICE, 18))
        await delay(60_000)
        for endpoint, toggle, payload in ((1, 0, KEY), (0, 1, want[:8]), (0, 0, want[8:16])):
            for extra in (b"\0", bytes([dev.ACK]), b"\x12\x34", b""):
                await host.send(dev.token(dev.IN, 5, endpoint))
                assert (await host.read(18)).raw == dev.data(toggle, payload), (endpoint, toggle, extra)
                await host.time.wait(3 * dev.BIT)
                await host.send(bytes([dev.ACK]) + extra)
                await delay(60_000)
                assert not endpoint or task.done() == (not extra)
        await task
        bus.forgive("SIZE", "KEEP")
        await bus.good()


@cocotb.test(skip=HARDWARE)
async def lights_data(dut):
    """Only the one byte after SET_REPORT changes the lights, and only once. GET_REPORT gives it back: HID 1.11, 7.2.1."""
    async with Bus(dut) as bus:
        host = bus.host
        await bus.enumerate()

        async def lights():
            return await bus.keyboard(lambda keyboard: keyboard.lights())

        def setup(*request):
            return host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *request))

        for value in (5, 2):
            await setup(0x0921, 0x0200, 0, 1)
            assert await lights() == (0 if value == 5 else 5)
            await host.transaction(dev.OUT, 0, 1, bytes([value]))
            for again in (value, value ^ 7, 7):                                 # as if the ACK had been lost
                await host.transaction(dev.OUT, 0, 1, bytes([again]))
                assert await lights() == value
            assert await host.transaction(dev.IN, 0, 1) == b""
            await host.transaction(dev.OUT, 0, 1, b"\x07")
            assert await lights() == value
            assert await host.request((0x01A1, 0x0200, 0), 1) == bytes([value])
        # A byte in the last stage of a transfer that reads, after a request without data, and after one that cut SET_REPORT
        for request, size in (((0x0880, 0, 0), 1), ((0x0A21, 0x0500, 0), 0)):
            await setup(0x0921, 0x0200, 0, 1)
            await setup(*request, size)
            await host.transaction(dev.OUT, 0, 1, b"\x07")
            assert await lights() == 2, request
        bus.forgive("TOGGLE")
        await bus.good()


@cocotb.test(skip=HARDWARE)
async def seventh_one(dut):
    """Data whose CRC ends in six ones, with both levels. A seventh one in the place of the stuffed zero is an error. If the
    zero is not there and the packet ends, it is good: up to six bits without a change may come before the end, 7.1.9.1."""
    async with Bus(dut) as bus:
        host, bad, now = bus.host, 0, 125
        await bus.enumerate()
        for idle in (0x91, 0x9E, 0x92):
            for ending, good in (("seven", False), ("zero", True), ("seven", False), ("six", True)):
                levels = dev.encode(dev.data(0, struct.pack("<4H", 0x0A21, idle << 8, 0, 0)))
                assert len(set(levels[-8:-1])) == 1 and levels[-1] != levels[-2]
                levels = {"zero": levels, "six": levels[:-1], "seven": levels[:-1] + [levels[-2]]}[ending]
                await host.send(dev.token(dev.SETUP, 5, 0))
                await host.time.wait(2 * dev.BIT)
                for level in levels:
                    dev.drive(host.pair, level)
                    await host.time.wait(dev.BIT)
                await host.eop()
                event = await host.read(18)
                assert (event and event.raw) == (bytes([dev.ACK]) if good else None), (idle, ending, event)
                await host.time.wait(20 * dev.BIT)
                if good:
                    assert await host.transaction(dev.IN, 0, 1) == b""
                    now = idle
                assert await host.request((0x02A1, 0, 0), 1) == bytes([now]), (idle, ending)
                bad += not good
        assert "STUFF" in {rule.rule for rule in bus.chip.report.violations}    # the checker wants the zero from a sender
        bus.forgive("STUFF", "ORDER", "TOGGLE")
        await bus.good(bad)


@cocotb.test()
async def wrong_constant(dut):
    """The answer waits 6 bits more. The host still understands it, so only the checker can tell."""
    async with Bus(dut, constants={"T_TURN": 150 + 6 * 40}) as bus:
        await bus.host.reset(0.02 if HARDWARE else None)
        await bus.host.request(DEVICE, 8)
        bus.chip.report.expect("TURN")
        print("detected", bus.chip.report.violations[0], flush=True)


@cocotb.test()
async def wait_is_not_short(dut):
    """A wait never ends before its time, wherever the time of the chip wraps between two words. Without a chip."""
    device = usb.add(Board())
    for start in range(0, 2400, 60):
        clock = start

        def transfer(frame):                                                    # 120 clocks for a word of the port
            nonlocal clock
            address, answer = (frame[0] << 8 | frame[1]) & 0xFFF, bytes(4)
            clock += 240
            for offset in range(len(frame) // 2 - 2):
                value = {isa.sys_address("TIMEL"): clock, isa.sys_address("TIMEH"): clock >> 16}.get(address + offset, 0)
                answer += (value & 0xFFFF).to_bytes(2, "big")
                clock += 120
            return answer

        try:
            usb.Keyboard(Link(transfer), device).wait_ready(0.002)
        except usb.UsbError:
            pass
        assert 120_000 <= clock - start < 125_000, (start, clock)


@cocotb.test()
async def old_events(dut):
    """Old LU.RXF, LU.EV0 or LU.EV1 after RUN stop/start must not corrupt the next packet or count errors."""
    async with Bus(dut) as bus:
        host, want = bus.host, bus.device.descriptors
        await host.reset(0.02)
        assert await host.request(DEVICE, 8) == want[DEVICE][:8]

        # 1. Old LU.EV0 (line 101): keep-alive while stopped -> must not cause an extra FRAMES increment on restart
        await bus.chip.stop(0)
        await host.eop()
        frames_before = await bus.chip.read(0, bus.device.names["FRAMES"])
        await bus.chip.start(0)
        await delay(5_000)
        frames_after = await bus.chip.read(0, bus.device.names["FRAMES"])

        # 2. Old LU.RXF (line 101): SYNC + 1 byte arrives while stopped -> must not corrupt BUF[0] of the next SETUP
        await bus.chip.stop(0)
        for state in dev.encode(bytes([dev.ACK]))[:16]:             # SYNC + 1 byte, no EOP
            dev.drive(host.pair, state)
            await host.time.wait(dev.BIT)
        dev.drive(host.pair, dev.J)
        dev.release(host.pair)
        await bus.chip.start(0)
        await delay(5_000)
        host.due = dev.now() + 1e9                                  # no keep-alive before SETUP
        await host.send(dev.token(dev.SETUP, 0, 0))
        await host.time.wait(2 * dev.BIT)
        await host.send(dev.data(0, struct.pack("<4H", *DEVICE, 8)))
        ack = await host.read(18)
        await host.time.wait(3 * dev.BIT)
        if ack:
            assert len(await host.transaction(dev.IN, 0, 1)) == 8
            await host.transaction(dev.OUT, 0, 1)

        # 3. Old LU.EV1 (line 128): 7th-one while stopped (no EOP) -> valid DATA0 must not be counted as BAD
        await bus.chip.stop(0)
        levels = dev.encode(dev.data(0, struct.pack("<4H", 0x0A21, 0x91 << 8, 0, 0)))
        levels = levels[:-1] + [levels[-2]]                         # seventh one instead of stuffed zero
        for level in levels:
            dev.drive(host.pair, level)
            await host.time.wait(dev.BIT)
        dev.drive(host.pair, dev.J)
        dev.release(host.pair)
        await bus.chip.start(0)
        await delay(5_000)
        bad_before = (await bus.keyboard(lambda keyboard: keyboard.errors()))["bad packets"]
        host.due = dev.now() + 1e9
        await host.silent(dev.data(0, bytes(8)))                    # valid DATA0 (e.g. for another device on the bus)
        bad_after = (await bus.keyboard(lambda keyboard: keyboard.errors()))["bad packets"]

        assert frames_after == frames_before + 1, f"old LU.EV0 caused extra frame: {frames_before} -> {frames_after}"
        assert ack is not None and ack.raw == bytes([dev.ACK]), f"old LU.RXF dropped SETUP: ack={ack}"
        assert bad_after == bad_before, f"old LU.EV1 counted valid DATA0 as bad: {bad_before} -> {bad_after}"
