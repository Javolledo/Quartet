# SPDX-License-Identifier: Apache-2.0
"""The other end of every wire. The devices are those of verif/devices, the same ones that test the examples. Only the LED
strip is new, because no example had one.

Each end writes what it has understood with `note`, and the page draws it under the wires."""
from collections import deque

from cocotb.kernel import Driver, Wire, kernel
from cocotb.simtime import get_sim_time
from common import Pin, Timebase, delay
from devices.can import device as can_device
from devices.eth10 import device as eth_device
from devices.i2c import device as i2c_device
from devices.uart import device as uart_device

import parts

US, MS = 1e3, 1e6                       # ns
FOR_EVER = 1e15
notes = []                              # (protocol, row, first clock, last clock, text, colour or "")


def wire(name, device=None):
    found = Wire(name)
    return Pin(found, None if device is None else Driver(device, found))


def now():
    return get_sim_time("ns")


def note(part, row, start, end, text, colour=""):
    """Times in ns."""
    notes.append((part, row, round(start * 0.06), round(end * 0.06), text, colour))


def character(byte):
    return chr(byte) if 32 < byte < 127 else "%02X" % byte


class End:
    def __init__(self, name):
        self.name, self.tasks = name, []
        self.start()

    def spawn(self, coroutine):
        self.tasks.append(kernel.start_soon(coroutine))

    def leave(self):
        for task in self.tasks:
            task.cancel()

    def host(self, link, port):
        """The driver of the host computer, after a load."""

    def poll(self):
        """Once in a while: what the host computer does."""

    def state(self):
        return {}


class Terminal(End):
    """A serial terminal: what one types goes to the chip, and what comes back is shown."""

    def start(self):
        config = uart_device.UartConfig(baud=parts.BAUD)
        self.bit = config.bit_ns
        self.listen = uart_device.UartReceiver(wire("uo4"), config)
        self.speak = uart_device.UartTransmitter(wire("ui3", 0), config)
        self.speak.idle()
        self.typed, self.heard, self.busy = deque(), [], False
        self.spawn(self._listen())

    def type(self, data):
        self.typed.extend(data)
        if not self.busy:
            self.busy = True
            self.spawn(self._speak())

    async def _speak(self):
        while self.typed:
            start, byte = now(), self.typed.popleft()
            await self.speak.send_bytes([byte])
            note(self.name, 1, start, now(), character(byte))
            await delay(2 * self.bit)
        self.busy = False

    async def _listen(self):
        while True:
            frame = await self.listen.receive_frame(FOR_EVER)
            text = character(frame.data) if frame.framing_ok else "no stop bit"
            note(self.name, 0, frame.start_ns, frame.start_ns + 10 * self.bit, text, "" if frame.framing_ok else "bad")
            self.heard.append((frame.data, frame.framing_ok))

    def state(self):
        heard, self.heard = self.heard, []
        return {"heard": heard}


class Strip(End):
    """Eight WS2812B LEDs. It reads the edges of its wire from the recording, because there are 780,000 pulses a second.

    There are two data sheets with this name, and a strip can have either part: V1.0 (0.4, 0.8, 0.85 and 0.45 us, each one
    +-150 ns, a bit of 1.25 us +-600 ns, a reset of more than 50 us) and V5 (0.22 to 0.38 us for the short pulse, 0.58 to 1 us
    for the other three times, a reset of more than 280 us). V6 adds that a bit takes at least 1.25 us. These are the limits
    that meet all of them, in ns."""
    LEDS = 8
    HIGH = (250, 380), (650, 950)           # of a 0 and of a 1
    LOW = (700, 1000), (580, 600)
    PERIOD = 1250, 1850
    RESET = 280_000
    MIDDLE = 500                            # a longer pulse is a 1

    def start(self):
        self.leds, self.wrong, self.pictures = ["#000000"] * self.LEDS, 0, 0
        self.cut(0)

    def cut(self, clock):
        """The strip has got a new program: what its wire did during the load does not count."""
        self.bits, self.colours, self.begin, self.rise, self.last, self.fall = [], [], 0, None, None, clock

    def feed(self, edges, clock):
        """edges: the clocks in which the wire has moved and its new level."""
        for at, level in edges:
            if level:
                self._low(at)
                if not self.bits:
                    self.begin = at
                self.rise = at
            elif self.rise is not None:
                self._high(at)
        if self._ns(clock - self.fall) > self.RESET:
            self._show()

    @staticmethod
    def _ns(clocks):
        return clocks / 0.06

    @staticmethod
    def _within(ns, limits):
        return limits[0] <= ns <= limits[1]

    def _high(self, at):
        width = self._ns(at - self.rise)
        bit = width > self.MIDDLE
        good = self._within(width, self.HIGH[bit])
        self.fall, self.last = at, (bit, good)
        self.wrong += not good
        self.bits.append(bit)
        if len(self.bits) == 24:
            green, red, blue = (sum(bit << 7 - n for n, bit in enumerate(self.bits[k:k + 8])) for k in (0, 8, 16))
            self.colours.append("#%02X%02X%02X" % (red, green, blue))
            notes.append((self.name, 0, self.begin, at, self.colours[-1], self.colours[-1]))
            self.bits = []

    def _low(self, at):
        """The end of a low time: of a bit, or the reset after a picture. Each bit counts once as wrong."""
        width = self._ns(at - self.fall)
        if width > self.RESET:
            self._show()
        elif self.last:
            bit, good = self.last
            self.wrong += good and not (self._within(width, self.LOW[bit])
                                        and self._within(self._ns(at - self.rise), self.PERIOD))
        self.last = None

    def _show(self):
        if self.colours:
            self.leds = (self.colours + self.leds[len(self.colours):])[:self.LEDS]
            self.pictures += 1
        self.bits, self.colours = [], []

    def state(self):
        return {"leds": self.leds, "wrong": self.wrong, "pictures": self.pictures}


class _Traced(i2c_device.I2cController):
    """The controller of the library, which also says what each byte was."""

    async def _send(self, value, result):
        start = now()
        good = await super()._send(value, result)
        note("i2c", 0, start, now(), ("%02X" if good else "%02X refused") % value, "" if good else "bad")
        return good

    async def _receive(self, ack):
        start = now()
        value = await super()._receive(ack)
        note("i2c", 0, start, now(), "%02X" % value)
        return value


class Sensor(End):
    """A controller that reads the temperature of our sensor again and again."""

    def start(self):
        self.value, self.reads, self.failed = None, 0, 0
        self.controller = _Traced(wire("uio2", 0), wire("uio3", 0), mode="fast")
        self.controller.idle()
        self.spawn(self._read())

    async def _read(self):
        while True:
            await delay(500 * US)
            try:
                result = await self.controller.transfer(parts.SENSOR, [0], read=2)
            except TimeoutError:
                result = None
            if result and len(result.data) == 2:
                self.value = (result.data[0] << 8 | result.data[1]) / 256
                self.reads += 1
            else:
                self.failed += 1

    def host(self, link, port):
        part = parts.PARTS["i2c"]
        self.driver = parts.i2c.I2cSensor(link, thread=part.thread, cluster=part.cluster)

    def set(self, degrees):
        self.driver.set(0, round(degrees * 256))

    def state(self):
        return {"value": self.value, "reads": self.reads, "failed": self.failed}


class Node(End):
    """Another node of a CAN bus. It sends a counter, and the host computer of the chip answers with the bytes reversed."""
    EVERY = 1300 * US                       # from one frame to the next

    def start(self):
        self.node = can_device.Node(wire("ui4", 0), Timebase(), can_device.Timing(rate=500_000))
        self.count, self.answered, self.failed, self.last, self.asked, self.driver = 0, 0, 0, ("", ""), "", None
        self.spawn(self._transceiver())
        self.spawn(self._talk())

    async def _transceiver(self):
        transmit, bus = wire("uio7"), wire("ui4", 3)
        while True:
            bus.release() if transmit.read() else bus.drive(0)
            await transmit.change()

    @staticmethod
    def _text(frame):
        return "%03X  %s" % (frame.identifier, frame.data.hex(" ").upper())

    async def _talk(self):
        """It always listens, as every node has to: a frame that nobody acknowledges is an error for its sender."""
        await delay(100 * US)                           # eleven quiet bits, and the chip takes part
        due = now()
        while True:
            if now() < due:
                try:
                    await self.node.bus.wait_level(0, due - now())
                except TimeoutError:
                    continue
            frame = can_device.Frame(0x200 + self.count % 16, self.count.to_bytes(4, "big")) if now() >= due else None
            start, before = now(), len(self.node.received)
            result = await self.node.attempt(frame)
            if result == "sent":
                note(self.name, 0, start, now(), self._text(frame))
                self.asked, self.count, due = self._text(frame), self.count + 1, start + self.EVERY
            elif len(self.node.received) > before:      # with both at once the chip wins: its identifier is lower
                text = self._text(self.node.received[-1])
                self.last, self.answered = (self.asked, text), self.answered + 1
                note(self.name, 0, start, now(), text)
            else:
                self.failed += 1
                note(self.name, 0, start, now(), result, "bad")

    def host(self, link, port):
        self.driver = parts.can.Can(link, port)

    def poll(self):
        frame = self.driver and self.driver.receive()
        if frame and not self.driver.waiting():
            self.driver.start(0x100 + (frame.identifier & 15), frame.data[::-1])

    def state(self):
        return {"sent": self.count, "answered": self.answered, "failed": self.failed, "last": self.last}


class _Station(eth_device.Endpoint):
    """The station of the library, which also says what it hears and sends."""

    def answer(self, raw):
        length = (len(raw) + 8) * 800 + 300             # with the preamble, and the silence that ends it
        note("ethernet", 0, now() - length, now(), "ping %d, %d bytes" % (int.from_bytes(raw[40:42], "big"), len(raw)))
        return super().answer(raw)

    async def send(self, raw, **options):
        start = now()
        result = await super().send(raw, **options)
        note("ethernet", 2, start, now(), "answer %d, %d bytes" % (int.from_bytes(raw[40:42], "big"), len(raw)))
        return result


class Cable(End):
    """A computer at the other end of an Ethernet cable. The host of the chip pings it."""
    OURS, THEIRS = bytes.fromhex("020000000001"), bytes.fromhex("020000000002")
    OUR_IP, THEIR_IP = bytes((10, 0, 0, 1)), bytes((10, 0, 0, 2))
    TEXT = b"the chip that was an LED strip"

    def start(self):
        transmit = tuple(wire(pin, 0) for pin in ("ui5", "ui6"))
        receive = tuple(wire(pin) for pin in ("uo0", "uo1"))
        self.station = _Station(transmit, receive, Timebase(), self.THEIRS, self.THEIR_IP)
        self.spawn(self.station.run())
        self.sent = self.answered = self.looks = 0
        self.trip, self.driver, self.asked = None, None, None

    def leave(self):
        super().leave()
        for pin in self.station.tx:
            pin.release()

    def host(self, link, port):
        self.driver = parts.eth10.Ethernet(link, port)

    def _ping(self):
        body = (1).to_bytes(2, "big") + self.sent.to_bytes(2, "big") + self.TEXT
        self.driver.send(self.THEIRS + self.OURS + b"\x08\0" + eth_device.echo(self.OUR_IP, self.THEIR_IP, body))
        self.sent, self.asked = self.sent + 1, now()
        return body

    def poll(self):
        if not self.driver:
            return
        frame = self.driver.receive()
        if frame and self.asked and frame[:12] == self.OURS + self.THEIRS and self.TEXT in frame:
            self.answered, self.trip, self.asked = self.answered + 1, (now() - self.asked) / 1000, None
        if self.asked is None or now() - self.asked > 5 * MS:
            self.looks += 1
            if self.looks % 3 == 1:
                self._ping()

    def state(self):
        return {"sent": self.sent, "answered": self.answered, "trip": self.trip}


ENDS = {"terminal": Terminal, "strip": Strip, "ethernet": Cable, "can": Node, "i2c": Sensor}
