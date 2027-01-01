import os
import random
import struct

import cocotb
from common import Timebase, delay
from devices.usb import device as dev

import usb_full as usb
from bench import Chip
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board
from quartet.link import Link

HARDWARE = os.environ.get("CHIP", "model") != "model"
SHORT = 200_000                     # a frame in ns, in the cases that do not look at long times
BIT, J, K = dev.FULL.bit, dev.FULL.j, dev.FULL.k        # dev.J and dev.K are those of low speed
DEVICE, CONFIG, LANGUAGE, NAME = ((0x0680, value, index) for value, index in ((0x100, 0), (0x200, 0), (0x300, 0), (0x301, 0x409)))
SET_CODING, GET_CODING, SET_LINES = (0x2021, 0, 0), (0x21A1, 0, 0), 0x2221
NOISE = "top: " + "ld r0, [1]\n st r0, [2]\n" * 120 + " jmp top\n"
SENT = {dev.ACK: "ACK", dev.NAK: "NAK", dev.STALL: "STALL", dev.DATA0: "data", dev.DATA1: "data"}


class Host(dev.Host):
    """The host of the device library, which gives up endpoint 0 after four NAKs, has neither wIndex nor OUT data in a
    request, and leaves too little time before SOF for 64 bytes. Its packets, its frames and its reset are used as they are."""

    gap = 2.02                      # bits between packets of this host: the minimum of 7.1.18.1, and its own jitter

    async def reset(self, ms=None):
        if ms is None:
            return await super().reset()
        dev.drive(self.pair, dev.SE0)
        await self.time.wait(ms * 1e6)
        dev.release(self.pair)
        self.address = self.toggle = self.out_toggle = 0
        self.due = dev.now() + 10 * BIT
        await self.sleep_ms(1 if HARDWARE else 11)

    async def packet(self, op, ep, toggle, payload=b"", stretch=None):
        """One transaction, without a retry. The answer, or None."""
        if self.due is not None and dev.now() + 65_000 >= self.due:
            await self.sleep_ms(1)
        await self.send(dev.token(op, self.address, ep), **self.stretched(dev.token(op, self.address, ep), stretch))
        if op != dev.IN:
            await self.time.wait((self.gap - 1) * BIT)                          # send() ends one bit after SE0
            await self.send(dev.data(toggle, payload), **self.stretched(dev.data(toggle, payload), stretch))
        event = await self.read(18)
        if event is None or not event.raw:
            await self.time.wait(18 * BIT)
            return None
        await self.time.wait(self.gap * BIT)
        if event.raw[0] in dev.DATA:
            await self.send(bytes([dev.ACK]), **self.stretched(bytes([dev.ACK]), stretch))
            await self.time.wait((self.gap - 1) * BIT)
        return event.raw

    @staticmethod
    def stretched(raw, ns):
        """What hubs do to the end of a packet: the last bit takes some of the time of the two low bits. 7.1.14"""
        return {} if ns is None else {"offsets": {len(dev.encode(raw, None, dev.FULL)): ns}, "eop": 2 * BIT - ns}

    async def transaction(self, op, ep, toggle, payload=b"", attempts=3, naks=1000, stretch=None):
        while attempts:
            raw = await self.packet(op, ep, toggle, payload, stretch)
            if raw is None:
                attempts -= 1
                self.retries += 1
            elif raw[0] == dev.STALL:
                raise ValueError("endpoint stalled")
            elif raw[0] == dev.NAK:
                self.naks += 1
                if ep or not naks:
                    return None
                naks -= 1
            elif op != dev.IN:
                return b""
            elif raw[0] == dev.DATA[toggle]:
                return raw[1:-2]
            else:
                attempts -= 1                                                   # the last one again
        raise TimeoutError("three errors in a row")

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
        await self.time.wait(2 * BIT)

    async def write(self, data, **how):
        """Sends data to the serial port, in packets of 64 bytes."""
        for start in range(0, len(data), usb.PACKET):
            while await self.transaction(dev.OUT, 1, self.out_toggle, data[start:start + usb.PACKET], **how) is None:
                pass
            self.out_toggle ^= 1

    async def read_until_short(self, **how):
        result, chunk = b"", bytes(usb.PACKET)
        while len(chunk) == usb.PACKET:
            chunk = await self.transaction(dev.IN, 1, self.toggle, **how)
            if chunk is None:
                chunk = bytes(usb.PACKET)
                continue
            self.toggle ^= 1
            result += chunk
        return result


def without_stretched_bit(stream, report, speed="low", parse=dev.parse):
    """The device library takes one bit more than whole bytes for an error. A receiver has to accept it: 7.1.9.1."""
    if parse(stream, dev.Report(), speed) is None and (raw := parse(stream[:-1], dev.Report(), speed)):
        return raw
    return parse(stream, report, speed)


class Bus:
    """The chip as a serial port, a USB host at the other end of the wire and a checker that listens."""

    def __init__(self, dut, *, ppm=0, host_ppm=0, jitter=0, skew=0, ms=SHORT, neighbours=False, hubs=False,
                 host_hz=8_000_000, aperture_ps=0, dp="uio0", dm="uio1", clusters=1, **settings):
        self.names = dp, dm
        self.chip = Chip(dut, {dp: 0, dm: 1}, ppm=ppm, clusters=clusters, host_hz=host_hz, aperture_ps=aperture_ps)
        self.chip.pull(dp, 1)
        self.chip.pull(dm, 0)
        self.time, self.jitter, self.skew, self.ms, self.hubs = Timebase(host_ppm, jitter, 4), jitter, skew, ms, hubs
        self.board = Board(clusters)
        self.device = usb.add(self.board, pins=self.names, **settings)
        if neighbours:
            for cluster in range(clusters):
                for thread in range(4):
                    if cluster != self.device.cluster or thread not in self.device.threads.values():
                        self.board.thread(thread, assemble(NOISE), group=3, cluster=cluster)

    async def __aenter__(self):
        chip = await self.chip.__aenter__()
        self.parse = dev.parse
        if self.hubs:
            dev.parse = without_stretched_bit
        await chip.host(self.board.plan().apply)
        self.host = Host(self.pair(0), self.time, self.ms, self.skew, speed="full")
        self.host.naks = self.host.out_toggle = 0
        self.checker = dev.Checker(self.pair(), chip.report, self.ms, receiver=self.hubs, edge_error=self.jitter,
                                   reset_ms=0.01 if HARDWARE else 50, speed="full")
        chip.spawn(self.checker.run())
        await delay(20_000)
        return self

    async def __aexit__(self, *error):
        dev.parse = self.parse
        return await self.chip.__aexit__(*error)

    def pair(self, device=None):
        return [self.chip.wire(name, device) for name in self.names]

    async def configure(self, address=5):
        host = self.host
        await host.reset(0.02)
        await host.request((0x0500, address, 0))
        host.address = address
        await host.sleep_ms(1 if HARDWARE else 3)
        await host.request((0x0900, 1, 0))

    def computer(self, function):
        """function(serial) runs as in the host computer."""
        return self.chip.host(lambda link: function(usb.Serial(link, self.device)))

    async def serial(self, function):
        """The same, while the USB host only sends its frames."""
        task = self.chip.spawn(self.computer(function))
        while not task.done():
            if self.host.due is not None and dev.now() + 3000 >= self.host.due:
                await self.host.sleep_ms(1)
            await delay(2000)
        return await task

    def answers(self):
        """{answer: (first, last)} in bits from the end of a packet to the first edge of our answer."""
        last, result, op = None, {}, None
        for event in self.checker.events:
            pid = event.raw[0] if event.raw else None
            if last and pid in SENT and (last in (dev.IN, "ours") or last in dev.DATA):
                after = "IN" if last == dev.IN else "OUT"
                result.setdefault((after, SENT[pid]), []).append((event.start - end) / BIT)
                last = None
                continue
            last = pid if pid == dev.IN or pid in dev.DATA else None
            end = event.end
        return {key: (min(times), max(times), len(times)) for key, times in result.items()}

    def table(self, title):
        print(title, flush=True)
        for (after, sent), (first, last, count) in sorted(self.answers().items()):
            print("   after %-3s %-5s %5.2f to %5.2f bits  %5d answers" % (after, sent, first, last, count), flush=True)
            assert 2 <= first and last <= 6.5, "7.1.18.1"

    def forgive_reset(self):
        """configure() is short."""
        report = self.chip.report
        report.violations = [v for v in report.violations if v.rule not in ("RESET", "RECOVER")]

    async def good(self, bad_packets=0):
        """No broken rule, no error in the chip."""
        self.chip.report.clean()
        errors = await self.serial(lambda serial: serial.errors())
        assert errors == {"bad packets": bad_packets, "threads": 0, "line units": 0}, errors


@cocotb.test()
async def complete(dut):
    """Enumeration, the settings of the port, and data in both directions."""
    async with Bus(dut, ms=SHORT if HARDWARE else 1e6, jitter=0.3, skew=0.099) as bus:
        host, chip, want = bus.host, bus.chip, bus.device.descriptors
        assert not await bus.serial(lambda serial: serial.ready())
        if HARDWARE:
            await bus.configure()
            assert await host.request(CONFIG, 255) == want[CONFIG]
        else:
            await host.reset()
            assert await host.request(DEVICE, 8) == want[DEVICE][:8]
            assert await host.request(DEVICE, 18) == want[DEVICE]
            await host.request((0x0500, 5, 0))
            host.address = 5
            await host.sleep_ms(3)
            assert await host.request(CONFIG, 9) == want[CONFIG][:9]
            assert await host.request(CONFIG, 67) == want[CONFIG]
            await host.request((0x0900, 1, 0))
        host.toggle = host.out_toggle = 0
        await bus.serial(lambda serial: serial.wait_ready())
        await host.request(SET_CODING, data=struct.pack("<IBBB", 9600, 2, 1, 7))
        assert await host.request(GET_CODING, 7) == struct.pack("<IBBB", 9600, 2, 1, 7)
        await host.request((SET_LINES, 3, 0))
        assert await bus.serial(lambda serial: (serial.coding(), serial.lines())) == ((9600, 2, 1, 7), 3)
        assert await host.transaction(dev.IN, 1, 0) is None                     # NAK: no data
        assert await host.transaction(dev.IN, 2, 0) is None
        data = random.Random(1).randbytes(64 + 9)
        await host.write(data)
        assert await bus.serial(lambda serial: serial.read()) == data
        await bus.serial(lambda serial: serial.write(data[::-1]))
        assert await host.read_until_short() == data[::-1]
        await host.refused((0x0600, 0x0100, 0))
        if HARDWARE:
            bus.forgive_reset()
        await bus.good()
        assert not host.retries
        host.errors.clean()
        bus.table("answers of the chip")
        words, data_words = bus.device.words, bus.device.data_words
        print("usb_full: 3 threads, 2 line units, 15 + 9 LUTs, %s program words, %s data words and 4 buffers of 64 bytes,"
              " 12 Mbit/s" % (" + ".join(map(str, words.values())), " + ".join(map(str, data_words.values()))), flush=True)


def jittered(raw, sign, paired):
    """Offsets of every change of level with the most that a receiver has to accept, 7.1.15.1: 18.5 ns between two
    changes, or 9 ns between every second one."""
    states, offsets, count = dev.encode(raw, None, dev.FULL), {}, 0
    for i in range(1, len(states)):
        if states[i] != states[i - 1]:
            offsets[i] = sign * ((4.2 if count // 2 % 2 else -4.2) if paired else (8.9 if count % 2 else -8.9))
            count += 1
    return offsets


async def limits(dut, *cases):
    """The worst that the standard allows on the wire, with packets as close as they can be."""
    data = random.Random(2).randbytes(63) + b"\xff" * 64 + bytes(64) + b"\x55"
    for ppm, host_ppm, stretch, paired in cases:
        async with Bus(dut, ppm=ppm, host_ppm=host_ppm, hubs=stretch or paired is not None, aperture_ps=200) as bus:
            host, send, sign = bus.host, bus.host.send, 1
            if paired is not None:
                async def worst(raw, fault=None, offsets=None, eop=None):
                    nonlocal sign
                    sign = -sign
                    await send(raw, fault, jittered(raw, sign, paired), eop)
                host.send = worst
            await bus.configure()
            host.toggle = host.out_toggle = 0
            for start in range(0, len(data), 128):
                part = data[start:start + 128]
                await host.write(part, stretch=stretch)
                assert await bus.serial(lambda serial: serial.read()) == part
                await bus.serial(lambda serial: serial.write(part[:100]))
                assert await host.read_until_short(stretch=stretch) == part[:100]
                for _ in range(8):
                    assert await host.transaction(dev.IN, 2, 0, stretch=stretch) is None
            assert not host.retries
            bus.forgive_reset()
            await bus.good()
            bus.table("chip %+5d ppm, USB host %+4d ppm, last bit %s ns longer, jitter %s" % (ppm, host_ppm, stretch or 0,
                      {None: "none", False: "17.8 ns between changes", True: "8.4 ns between pairs"}[paired]))


@cocotb.test(skip=HARDWARE)
async def clocks(dut):
    await limits(dut, (100, -500, None, None), (-100, 500, None, None), (2400, -500, None, None), (-2400, 500, None, None))


@cocotb.test(skip=HARDWARE)
async def hubs(dut):
    await limits(dut, (0, 0, 75, None), (2400, -500, 75, None), (-2400, 500, 75, None), (0, 0, 45, None), (0, 0, 30, None))


@cocotb.test(skip=HARDWARE)
async def jitter(dut):
    await limits(dut, (2400, -500, None, False), (-2400, 500, None, False), (2400, -500, None, True), (-2400, 500, None, True))


async def rate(dut, host_hz):
    """Data in one direction, with frames of 1 ms."""
    data = random.Random(3).randbytes(64 * 30)
    async with Bus(dut, ms=1e6, host_hz=host_hz) as bus:
        host, speeds = bus.host, []
        await bus.configure()
        host.toggle = host.out_toggle = 0

        def read(serial):
            result = b""
            while len(result) < len(data):
                result += serial.read()
            return result

        reader = bus.chip.spawn(bus.computer(read))
        start = dev.now()
        await host.write(data)
        speeds.append(len(data) / (dev.now() - start) * 1e6)
        assert await reader == data
        writer = bus.chip.spawn(bus.computer(lambda serial: serial.write(data)))
        start = dev.now()
        assert await host.read_until_short() == data
        speeds.append(len(data) / (dev.now() - start) * 1e6)
        await writer
        bus.forgive_reset()
        await bus.good()
        assert not host.retries
        print("host port at %d MHz: %.0f kB/s to the chip, %.0f kB/s from the chip, %d NAK" % (
              host_hz // 1_000_000, *speeds, host.naks), flush=True)


@cocotb.test(skip=HARDWARE)
async def rate_real(dut):
    """The fastest that the host port takes, section 12 of the specification."""
    await rate(dut, 10_000_000)


@cocotb.test(skip=HARDWARE)
async def rate_bus(dut):
    """A host port that does not exist, to see what the chip and the bus could do."""
    await rate(dut, 100_000_000)


@cocotb.test(skip=HARDWARE)
async def chapter9(dut):
    async with Bus(dut) as bus:
        host, want = bus.host, bus.device.descriptors
        await host.reset()
        status = (0x0080, 0, 0)
        # Address 0, without configuration
        assert await host.request(DEVICE, 64) == want[DEVICE]
        await host.silent(dev.token(dev.IN, 0, 1))
        await host.silent(dev.token(dev.IN, 0, 2))
        await host.refused((0x0082, 0, 0x81), 2)
        # An address that was refused, or whose transfer was cut, does not count
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", 0x0500, 9, 0, 0))
        assert await host.request(DEVICE, 8) == want[DEVICE][:8]
        for address in (0x7F, 0x2A, 0x3F, 5):
            await host.request((0x0500, address, 0))
            old, host.address = host.address, address
            await host.sleep_ms(3)
            assert await host.request(DEVICE, 18) == want[DEVICE]
            await host.silent(dev.token(dev.IN, old, 0))
        assert await host.request((0x0880, 0, 0), 1) == b"\0"
        # Lengths: less than there is, more, and a multiple of 8 that ends with an empty packet
        for length in (1, 2, 7, 8, 9, 16, 17, 66, 67, 68, 255, 256, 4096, 65535):
            assert await host.request(CONFIG, length) == want[CONFIG][:length], length
        assert len(want[NAME]) == 16 and await host.request(NAME, 255) == want[NAME]
        assert await host.request(LANGUAGE, 255) == want[LANGUAGE]
        # The host may stop reading at any time, and a new SETUP cuts the old transfer
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 34))
        await host.transaction(dev.IN, 0, 1)
        await host.transaction(dev.OUT, 0, 1)
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 34))
        await host.transaction(dev.IN, 0, 1)
        assert await host.request(status, 2) == b"\x01\0"
        for wait in range(0, 12_000, 1500):                     # a new request while the last one is still being looked up
            await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 67))
            await delay(1 + wait)
            assert await host.request(status, 2) == b"\x01\0"
        # Configuration
        await host.refused((0x0900, 2, 0))
        await host.request((0x0900, 1, 0))
        assert await host.request((0x0880, 0, 0), 1) == b"\x01"
        for key in [(0x0081, 0, 0), (0x0081, 0, 1), (0x0082, 0, 0), (0x0082, 0, 0x01), (0x0082, 0, 0x81), (0x0082, 0, 0x82)]:
            assert await host.request(key, 2) == b"\0\0"
        assert await host.request((0x0A81, 0, 1), 1) == b"\0"
        await host.request((0x0B01, 0, 1))
        host.toggle = host.out_toggle = 0

        async def data():
            await host.write(b"data")
            assert await bus.serial(lambda serial: serial.read()) == b"data"
            await bus.serial(lambda serial: serial.write(b"answer"))
            assert await host.read_until_short() == b"answer"

        async def stalled(*what):
            try:
                await host.transaction(*what)
            except ValueError:
                return
            raise AssertionError("a halted endpoint answers")

        await data()
        # Halt, and the toggle that goes back to DATA0. The checker does not know this request
        for endpoint in (0x81, 0x01, 0x82):
            await host.request((0x0302, 0, endpoint))
            assert await host.request((0x0082, 0, endpoint), 2) == b"\x01\0"
            if endpoint & 0x80:
                await stalled(dev.IN, endpoint & 15, host.toggle)
            else:
                await stalled(dev.OUT, endpoint, host.out_toggle, b"x")
            await host.request((0x0102, 0, endpoint))
            assert await host.request((0x0082, 0, endpoint), 2) == b"\0\0"
            bus.checker.toggles[5 | (endpoint & 15) << 7, bool(endpoint & 0x80)] = 0
            if endpoint == 0x81:
                host.toggle = 0
            if endpoint == 0x01:
                host.out_toggle = 0
            await data()
        assert await host.transaction(dev.IN, 2, 0) is None
        # Both buffers full, and then empty: nothing is lost
        await host.write(bytes(range(64)) * 2)
        assert await host.transaction(dev.OUT, 1, host.out_toggle, b"third") is None
        assert await bus.serial(lambda serial: serial.read()) == bytes(range(64)) * 2
        await data()
        # Empty packets, and data that fills its last packet
        assert await host.transaction(dev.OUT, 1, host.out_toggle) == b""
        host.out_toggle ^= 1
        assert await bus.serial(lambda serial: serial.read_packet()) == b""
        for size in (0, 1, 2, 63, 64, 65):
            text = bytes(range(100, 100 + size))
            await bus.serial(lambda serial: serial.write(text))
            assert await host.read_until_short() == text
            await host.write(text)
            assert await bus.serial(lambda serial: serial.read()) == text, size
        # What it does not have
        for key in [(0x0680, 0x0600, 0), (0x0680, 0x0302, 0x0409), (0x0680, 0x0301, 0x0407), (0x0C82, 0, 0x81),
                    (0xEE80, 0, 0), (0x0082, 0, 0x83), (0x0A81, 0, 2), (0x0081, 0, 2)]:
            await host.refused(key, 8)
        for key in [(0x0300, 1, 0), (0x0100, 1, 0), (0x0B01, 1, 0), (0x0302, 0, 0x83), (0x0000, 0, 0)]:
            await host.refused(key)
        # Another endpoint, another device, and configuration 0
        await host.silent(dev.token(dev.IN, 5, 3))
        await host.silent(dev.token(dev.IN, 6, 0))
        await host.request((0x0900, 0, 0))
        await host.silent(dev.token(dev.IN, 5, 1))
        await host.silent(dev.token(dev.IN, 5, 2))
        await host.refused((0x0302, 0, 0x81))
        # A second reset takes the address away
        await host.reset()
        assert await host.request(DEVICE, 18) == want[DEVICE]
        assert not await bus.serial(lambda serial: serial.ready())
        await bus.good()
        bus.table("chapter 9")


async def edges(dut, neighbours, **settings):
    """Times of every edge of both pins in the same work, from a fixed clock of the chip on."""
    async with Bus(dut, neighbours=neighbours, **settings) as bus:
        start = bus.chip.time_of(600_000) / 1000
        await delay(start - dev.now())
        times = []
        async def listen(pin):
            while True:
                await pin.change()
                times.append((round(dev.now() - start, 3), pin.wire._path, pin.read()))
        async def read():
            while True:
                for cluster in range(bus.board.n_cluster):
                    await bus.chip.read(cluster, 0x000, 64)
        for pin in bus.pair():
            bus.chip.spawn(listen(pin))
        if neighbours:
            bus.chip.spawn(read())
        host = bus.host
        await bus.configure()
        assert await host.request(CONFIG, 255) == bus.device.descriptors[CONFIG]
        host.toggle = host.out_toggle = 0
        assert await host.transaction(dev.IN, 1, 0) is None
        assert await host.transaction(dev.IN, 2, 0) is None
        await host.write(bytes(range(128)))
        assert await host.transaction(dev.OUT, 1, host.out_toggle, b"third") is None
        rules = {rule.rule for rule in bus.chip.report.violations} - {"RESET", "RECOVER"}     # the reset was short
        assert not rules, rules
        for cluster in range(bus.board.n_cluster):
            assert await bus.chip.read(cluster, 0x607, 2) == [0, 0]
        if neighbours:
            bus.table("with neighbours %s" % (settings or ""))
        return sorted(times)                                                    # both pins change at the same instant


@cocotb.test(skip=HARDWARE)
async def neighbours(dut):
    """The free thread and the other cluster use the bus in every instruction, in another group, and the host reads."""
    for settings in ({"clusters": 2}, {"threads": (3, 2, 1), "group": 2, "dp": "uio6", "dm": "uio3", "clusters": 2, "cluster": 1}):
        alone, together = [await edges(dut, noisy, **settings) for noisy in (False, True)]

        assert len(alone) > 1000 and alone == together
        print(len(alone), "edges at the same times", flush=True)


@cocotb.test(skip=HARDWARE)
async def damaged(dut):
    """Every fault of the device library, and some more. The chip stays silent, and the next transfer works."""
    async with Bus(dut) as bus:
        host = bus.host
        await bus.configure()
        host.toggle = host.out_toggle = 0
        bad = 0

        async def alive():
            assert await host.request((0x0880, 0, 0), 1) == b"\x01"
            await host.write(b"alive")
            assert await bus.serial(lambda serial: serial.read()) == b"alive"
            errors = await bus.serial(lambda serial: serial.errors())
            assert errors == {"bad packets": bad, "threads": 0, "line units": 0}, (errors, bad)
            assert not host.retries

        async def pair(first, second, fault=None, first_fault=None):
            await host.send(first, fault=first_fault)
            await host.time.wait(BIT)
            await host.silent(second, fault=fault)

        setup, out = dev.token(dev.SETUP, 5, 0), dev.token(dev.OUT, 5, 1)
        request = dev.data(0, struct.pack("<4H", 0x0880, 0, 0, 1))
        for fault in ("SYNC", "PID", "CRC5"):
            await host.silent(dev.token(dev.IN, 5, 0), fault=fault)
            await pair(setup, request, first_fault=fault)
            await pair(out, dev.data(host.out_toggle, b"never"), first_fault=fault)
            await alive()
        for fault in ("SYNC", "PID", "CRC16"):
            for token, data in ((setup, request), (out, dev.data(host.out_toggle, b"never")), (out, dev.data(host.out_toggle, b""))):
                await pair(token, data, fault)
                bad += fault == "CRC16"
            await alive()
        # A stuffed bit with the wrong value, in a token and in data
        await host.silent(dev.token(dev.IN, 0x7F, 15), fault="STUFF")
        await pair(out, dev.data(host.out_toggle, b"\xff" * 20), "STUFF")
        bad += 1
        await alive()
        # DATA1 after SETUP, a packet without end, and one cut in the middle of a byte
        await pair(setup, dev.data(1, request[1:-2]))
        await alive()
        await host.silent(dev.data(0, bytes(range(200))))
        await alive()
        for state in (K, J, K, J, K, J, K, K, J, J, K):
            dev.drive(host.pair, state)
            await host.time.wait(BIT)
        dev.drive(host.pair, J)                                             # it stops without the two low bits
        await host.time.wait(20 * BIT)
        dev.release(host.pair)
        await alive()
        # Data that do not come, and then an answer that belongs to nobody, or the next question at once
        for token in (setup, out):
            await host.silent(token)
            await host.silent(bytes([dev.ACK]))
            await alive()
            await host.silent(token)
            assert await host.transaction(dev.IN, 1, host.toggle) is None
            await alive()
        # Glitches: one line for a moment, both low for less than a bit
        for state, width in ((dev.SE0, 14), (K, 14), (dev.SE1, 30), (dev.SE0, 60)):
            dev.drive(host.pair, state)
            await delay(width)
            dev.drive(host.pair, J)
            await host.time.wait(20 * BIT)
            dev.release(host.pair)
            await alive()
        # The USB host does not hear our ACK: the same data again, that the chip acknowledges but does not take twice
        await host.write(b"once")
        host.out_toggle ^= 1
        await host.write(b"once")
        assert await bus.serial(lambda serial: serial.read()) == b"once"
        await alive()
        # Our data arrives but the ACK is lost: the same data with the same toggle again
        await bus.serial(lambda serial: serial.write(b"again and again"))
        assert await host.transaction(dev.IN, 2, 0) is None
        await host.time.wait(100 * BIT)
        for how in ("nothing", "PID", "token", None):
            assert (await bus.serial(lambda serial: serial._read("receive", "IN_RD"))) == 0
            await host.send(dev.token(dev.IN, 5, 1))
            event = await host.read(18)
            if event.raw == bytes([dev.NAK]):                                   # the chip looks for new data after a NAK
                await host.time.wait(20 * BIT)
                await host.send(dev.token(dev.IN, 5, 1))
                event = await host.read(18)
            assert event.raw == dev.data(host.toggle, b"again and again"), event.raw
            await host.time.wait(3 * BIT)
            if how in ("PID", None):
                await host.send(bytes([dev.ACK]), fault=how)
            if how == "token":
                await host.time.wait(18 * BIT)
                await alive()
            await host.time.wait(20 * BIT)
        host.toggle ^= 1
        assert await host.transaction(dev.IN, 1, host.toggle) is None
        await alive()
        # A reset in the middle of a packet of the host, and one in the middle of a request
        for state in (K, J, K, J, K, J, K, K, J):
            dev.drive(host.pair, state)
            await host.time.wait(BIT)
        await bus.configure()
        host.toggle = host.out_toggle = 0
        await alive()
        await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 67))
        await bus.configure(address=9)
        host.toggle = host.out_toggle = 0
        await alive()
        print("damaged data packets that the chip counted:", bad, flush=True)


@cocotb.test(skip=HARDWARE)
async def one_bit(dut):
    """Every error of one bit in the data and the CRC. One of them has the CRC of good data with a stretched last bit."""
    async with Bus(dut) as bus:
        host = bus.host
        await bus.configure()
        host.toggle = host.out_toggle = 0
        good = dev.data(0, b"8 bytes.")
        for bit in range(8, 8 * len(good)):
            if dev.now() + 30_000 >= host.due:
                await host.sleep_ms(1)
            raw = bytearray(good)
            raw[bit // 8] ^= 1 << bit % 8
            await host.send(dev.token(dev.OUT, 5, 1))
            await host.time.wait(BIT)
            await host.silent(bytes(raw))
        assert await bus.serial(lambda serial: serial.read()) == b""
        await host.write(b"8 bytes.")
        assert await bus.serial(lambda serial: serial.read()) == b"8 bytes."
        errors = await bus.serial(lambda serial: serial.errors())
        assert errors == {"bad packets": 80, "threads": 0, "line units": 0}, errors
        print("80 errors of one bit, none answered", flush=True)


RESET = 20_000                      # ns, instead of 10 ms. The chip needs 5 us to be sure and 4 to start again, and can be sending


async def resets(dut, *names):
    """A reset that starts in every state and at every distance from the last packet, in bits: 0 makes its two low bits
    longer, 1 is right after them, and 18 the time limit of an answer. Then the old address is gone and the new one works."""
    request = struct.pack("<4H", *CONFIG, 67)
    async with Bus(dut, host_hz=None) as bus:
        host, count = bus.host, 0

        async def start(raw, length=None):
            for state in dev.encode(raw, None, dev.FULL)[:length]:
                dev.drive(host.pair, state)
                await host.time.wait(BIT)

        async def last(raw, bits):
            if not bits:
                return await start(raw)
            await host.send(raw)
            await host.time.wait((bits - 1) * BIT)

        def token(op, endpoint, address=5):
            return lambda bits: last(dev.token(op, address, endpoint), bits)

        def after(op, endpoint, payload, toggle=0):
            async def data(bits):
                await host.send(dev.token(op, 5, endpoint))
                await host.time.wait((host.gap - 1) * BIT)
                await last(dev.data(toggle, payload), bits)
            return data

        def ours(endpoint, acknowledged):
            async def data(bits):
                if endpoint:
                    if await bus.serial(lambda serial: serial._read("receive", "IN_WR") == serial._read("receive", "IN_RD")):
                        await bus.serial(lambda serial: serial.write(b"data"))
                else:
                    await host.transaction(dev.SETUP, 0, 0, request)
                while True:
                    await host.send(dev.token(dev.IN, 5, endpoint))
                    if (await host.read(18)).raw[0] != dev.NAK:                 # returns with the end of the packet
                        break
                    await host.time.wait(20 * BIT)
                if acknowledged:
                    await host.time.wait(host.gap * BIT)
                    await last(bytes([dev.ACK]), bits)
                elif bits:
                    await host.time.wait(bits * BIT)
            return data

        async def coding(bits):
            await host.transaction(dev.SETUP, 0, 0, struct.pack("<4H", *SET_CODING, 7))
            await delay(20_000)
            await after(dev.OUT, 0, bytes(7), 1)(bits)

        def inside(raw):
            return lambda bits: start(raw, round(2 * bits) + 1)

        states = {
            "idle": lambda bits: last(dev.sof(5), bits), "token of another": token(dev.OUT, 1, 6),
            "SETUP": token(dev.SETUP, 0), "OUT 0": token(dev.OUT, 0), "OUT 1": token(dev.OUT, 1), "IN 0": token(dev.IN, 0),
            "IN 1": token(dev.IN, 1), "request": after(dev.SETUP, 0, request), "short request": after(dev.SETUP, 0, request[:5]),
            "data 0": coding, "data 1": after(dev.OUT, 1, b"lost", 1), "empty data 1": after(dev.OUT, 1, b"", 1),
            "repeated data 1": after(dev.OUT, 1, b"again"), "our data 0": ours(0, False), "our data 1": ours(1, False),
            "ACK 0": ours(0, True), "ACK 1": ours(1, True), "inside a token": inside(dev.token(dev.OUT, 5, 1)),
            "inside data": inside(dev.data(0, bytes(range(8))))}
        await bus.configure()
        for name in names:
            for bits in (0, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 3.5, 4, 4.5, *range(5, 19)):
                await host.time.wait(count % 20 / 5 * BIT)
                await states[name](bits)
                bus.chip.pull(bus.names[0], 0)                                  # the resistor, because the chip can be about
                dev.release(host.pair)                                          # to answer, and a fight has no level
                await delay(RESET)
                bus.chip.pull(bus.names[0], 1)
                await delay(1000)
                host.due, host.address, retries = None, 0, host.retries
                try:
                    if count % 2:
                        await host.send(dev.sof(0))
                        await host.time.wait(2 * BIT)
                    await host.silent(dev.token(dev.IN, 5, 0))
                    await host.silent(dev.token(dev.IN, 5, 1))
                    await host.request((0x0500, 5, 0))
                    host.address = 5
                    await host.silent(dev.token(dev.IN, 5, 1))
                    await host.request((0x0900, 1, 0))
                    assert await host.packet(dev.OUT, 1, 0, b"new") == bytes([dev.ACK])
                    await host.time.wait(20 * BIT)
                    data = await bus.serial(lambda serial: serial.read())
                    assert data in (b"new", b"lostnew") and host.retries == retries, data
                    errors = await bus.serial(lambda serial: serial.errors())
                    assert not errors["threads"] and not errors["line units"], errors
                except Exception as error:
                    raise AssertionError("reset after %s, %s bits" % (name, bits)) from error
                count += 1
        bus.chip.report.violations.clear()                                      # the resets cut packets and are short
        print(count, "resets", flush=True)


@cocotb.test(skip=HARDWARE)
async def resets_tokens(dut):
    await resets(dut, "idle", "token of another", "SETUP", "OUT 0", "OUT 1")


@cocotb.test(skip=HARDWARE)
async def resets_data(dut):
    await resets(dut, "request", "short request", "data 1", "empty data 1", "repeated data 1")


@cocotb.test(skip=HARDWARE)
async def resets_answers(dut):
    await resets(dut, "IN 0", "IN 1", "our data 1", "ACK 1")


@cocotb.test(skip=HARDWARE)
async def resets_control(dut):
    await resets(dut, "data 0", "our data 0", "ACK 0", "inside a token", "inside data")


@cocotb.test(skip=HARDWARE)
async def setup_sizes(dut):
    await wrong_sizes(dut, (0, None), (2400, None), (-2400, None))


@cocotb.test(skip=HARDWARE)
async def setup_sizes_hubs(dut):
    await wrong_sizes(dut, (0, 45), (0, 75), (2400, 75), (-2400, 75))


async def wrong_sizes(dut, *cases):
    """SETUP with good CRC and 0 to 12 bytes, or far too many. Only 8 get an answer, and the others change nothing,
    whatever comes next: 8.5.3."""
    close = struct.pack("<4H", 0x0900, 0, 0, 0) + bytes(4)                      # configuration 0 would close the port
    ones = b"\xff" * 12                                                         # the most stuffed bits
    sizes = [size for size in range(13) if size != 8] + [16, 64]
    for ppm, stretch in cases:
        async with Bus(dut, ppm=ppm, hubs=stretch is not None, host_hz=None, aperture_ps=200) as bus:
            host, count = bus.host, 0
            await bus.configure()

            async def setup(payload):
                return await host.packet(dev.SETUP, 0, 0, payload, stretch)

            async def good():
                assert await setup(struct.pack("<4H", 0x0880, 0, 0, 1)) == bytes([dev.ACK])
                assert await host.transaction(dev.IN, 0, 1, stretch=stretch) == b"\x01", "the configuration"
                assert await host.transaction(dev.OUT, 0, 1, stretch=stretch) == b""

            async def data():
                assert await host.packet(dev.OUT, 1, 1, b"again", stretch) == bytes([dev.ACK])

            async def nothing():
                assert await host.packet(dev.IN, 1, 0, stretch=stretch) == bytes([dev.NAK])

            async def no_answer_ready():
                assert await host.packet(dev.IN, 0, 0, stretch=stretch) == bytes([dev.NAK])

            for size in sizes:
                for payload in (close, ones, bytes(12)):
                    for then in (good, data, nothing, no_answer_ready):
                        await host.time.wait(count % 20 / 5 * BIT)
                        answer = await setup((payload * 6)[:size])
                        assert answer is None, (size, payload, answer)
                        try:
                            await then()
                        except Exception as error:
                            raise AssertionError("%s after %d bytes of %s" % (then.__name__, size, payload[:2])) from error
                        count += 1
                await good()
            assert await bus.serial(lambda serial: serial.ready())
            errors = await bus.serial(lambda serial: serial.errors())
            assert errors == {"bad packets": 0, "threads": 0, "line units": 0}, errors
            bus.chip.report.violations.clear()                                  # the checker does not accept these sizes
            print("chip %+5d ppm, last bit %2s ns longer: %d of a wrong size" % (ppm, stretch or 0, count), flush=True)


@cocotb.test(skip=HARDWARE)
async def toggles(dut):
    """Both toggles in every stage of a control transfer, and every ACK lost: 8.5.3, 8.6. The wrong one is acknowledged and
    does nothing, and the same one again too."""
    first, second = struct.pack("<IBBB", 9600, 2, 1, 7), struct.pack("<IBBB", 1_000_000, 1, 2, 5)
    async with Bus(dut, host_hz=None) as bus:
        host, want, retries, count = bus.host, bus.device.descriptors[CONFIG], 0, 0
        await bus.configure()

        async def sent(op, toggle, payload, naks=100):
            """Until it is not NAK: the control thread has to look the request up."""
            while (raw := await host.packet(op, 0, toggle, payload)) == bytes([dev.NAK]) and naks:
                naks -= 1
            return raw

        async def received(toggle, payload, lost):
            """Our data. If the ACK is lost, it has to come again with the same toggle."""
            for last in [False] * lost + [True]:
                raw = bytes([dev.NAK])
                while raw == bytes([dev.NAK]):
                    await host.time.wait(20 * BIT)
                    await host.send(dev.token(dev.IN, host.address, 0))
                    raw = (await host.read(18)).raw
                assert raw == dev.data(toggle, payload), (raw, toggle, payload)
                await host.time.wait(host.gap * BIT)
                if last:
                    await host.send(bytes([dev.ACK]))
                    await host.time.wait((host.gap - 1) * BIT)
                else:
                    await host.time.wait(18 * BIT)

        async def coding():
            await host.time.wait(100 * BIT)
            return struct.pack("<IBBB", *await bus.serial(lambda serial: serial.coding()))

        ack = bytes([dev.ACK])
        for wrong in range(3):                                                  # times that the wrong toggle comes first
            for lost in range(3):                                               # times that each ACK is lost
                for old, new in ((first, second), (second, first)):
                    # Data to the chip: SETUP, OUT, IN
                    before, request = await coding(), struct.pack("<4H", *SET_CODING, 7)
                    for _ in range(wrong):
                        assert await host.packet(dev.SETUP, 0, 1, request) is None
                    for _ in range(1 + lost):
                        assert await host.packet(dev.SETUP, 0, 0, request) == ack
                    for _ in range(wrong):
                        assert await sent(dev.OUT, 0, old) == ack
                        assert await coding() == before, "DATA0 was taken"
                        assert await host.packet(dev.IN, 0, 1) == bytes([dev.NAK]), "the status stage came without data"
                    for _ in range(1 + lost):
                        assert await sent(dev.OUT, 1, new) == ack
                    for _ in range(wrong):
                        assert await sent(dev.OUT, 0, old) == ack
                        assert await sent(dev.OUT, 1, old) == ack               # the one before, whatever it says now
                    await received(1, b"", lost)
                    assert await coding() == new, (wrong, lost)
                    # Data from the chip: SETUP, IN, OUT
                    for _ in range(1 + lost):
                        assert await host.packet(dev.SETUP, 0, 0, struct.pack("<4H", *CONFIG, 255)) == ack
                    for start in range(0, len(want), 8):
                        await received(1 ^ start // 8 % 2, want[start:start + 8], lost)
                    for toggle in [0] * wrong + [1] * (1 + lost):
                        assert await sent(dev.OUT, toggle, b"") == ack
                    # Without data: SETUP, IN
                    for _ in range(1 + lost):
                        assert await host.packet(dev.SETUP, 0, 0, struct.pack("<4H", SET_LINES, count % 4, 0, 0)) == ack
                    await received(1, b"", lost)
                    assert await bus.serial(lambda serial: serial.lines()) == count % 4
                    count += 1
        errors = await bus.serial(lambda serial: serial.errors())
        assert errors == {"bad packets": 0, "threads": 0, "line units": 0}, errors
        bus.chip.report.violations.clear()                                      # the checker does not expect wrong toggles
        print(3 * count, "control transfers", flush=True)


@cocotb.test(skip=HARDWARE)
async def suspend(dut):
    """The bus stops, the host wakes it up with a long K and the end of a packet, and everything is as before. 7.1.7.6"""
    async with Bus(dut) as bus:
        host = bus.host
        await bus.configure()
        host.toggle = host.out_toggle = 0
        bus.checker.timer.cancel()                                              # it does not know this state
        await delay(5e6)
        dev.drive(host.pair, K)
        await delay(20e6)
        dev.drive(host.pair, dev.SE0)                                           # two bits of low speed
        await delay(1333)
        dev.drive(host.pair, J)
        await delay(BIT)
        dev.release(host.pair)
        host.due = dev.now() + 50_000
        await host.sleep_ms(2)
        bus.chip.report.violations.clear()
        bus.checker.last_keep = None
        await host.write(b"awake")
        assert await bus.serial(lambda serial: serial.read()) == b"awake"
        assert await host.request((0x0880, 0, 0), 1) == b"\x01"
        await bus.good()


@cocotb.test()
async def wrong_constant(dut):
    """The control thread does not change from DATA1 to DATA0. The answers are on time, so only the checker can tell."""
    async with Bus(dut, constants={("control", "FLIP"): 0}) as bus:
        host = bus.host
        await host.reset(0.02)
        try:
            await host.request(DEVICE, 16)
        except TimeoutError:
            pass
        bus.forgive_reset()
        bus.chip.report.expect("TOGGLE")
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
            usb.Serial(Link(transfer), device).wait_ready(0.002)
        except usb.UsbError:
            pass
        assert 120_000 <= clock - start < 125_000, (start, clock)
