"""The other end of every wire: one device of verif/devices for each protocol, and a checker that listens.

Each class has two conversations that last until a given time. `talk` is the real use: the host computer takes part.
`quiet` needs nothing from the host after `prepare`, so its edges can be compared between two runs."""
import importlib.util
import random
import struct

from cocotb.simtime import get_sim_time
from common import Report, Timebase, delay
from devices.can import device as can_device
from devices.eth10 import device as eth_device
from devices.i2c import device as i2c_device
from devices.lin import device as lin_device
from devices.ps2 import device as ps2_device
from devices.uart import device as uart_device
from devices.usb import device as usb_device

import board as desk_of

US = 1e3                            # ns
WIRES = ("uio0", "uio1", "uo5", "uio2", "uio3", "ui4", "uio7", "uio4", "uio5", "uio6", "uo4", "ui3", "ui5", "ui6", "uo0", "uo1")


def now():
    return get_sim_time("ns")


async def until(time):
    if time > now():
        await delay(time - now())


def _usb_host():
    """The USB host of examples/usb_full: the one of the device library, with data on the endpoints of a serial port."""
    path = desk_of.EXAMPLES / "usb_full" / "protocol.py"
    spec = importlib.util.spec_from_file_location("usb_full_protocol", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


usb_tests = _usb_host()


class End:
    """What they share. `done` counts the exchanges that were right; `check` is the verdict at the end."""
    name = ""
    PULLS = {}                      # wire: level when nobody drives it, and ns to rise

    def __init__(self, desk, ppm=0):
        self.desk, self.chip, self.report = desk, desk.chip, Report()
        self.time, self.done = Timebase(ppm), 0

    async def host(self, method, *args, **settings):
        """One call of the class that the user has."""
        driver = self.desk.drivers[self.name]
        return await self.chip.host(lambda _: getattr(driver, method)(*args, **settings))

    async def start(self):
        """After the load."""

    async def prepare(self):
        """What `quiet` needs from the host."""

    async def finish(self):
        """After the conversation, with the host."""

    def check(self):
        assert not self.report.violations, (self.name, self.report.violations[:5])
        assert self.done, f"{self.name}: nothing was said"


class Usb(End):
    name = "usb"
    PULLS = {"uio0": (1, 0), "uio1": (0, 0)}

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        ms = 1e6 if desk.full else usb_tests.SHORT
        pair = lambda device=None: [self.chip.wire(pin, device) for pin in ("uio0", "uio1")]
        self.pc = usb_tests.Host(pair(0), self.time, ms, 0, speed="full")
        self.pc.naks = self.pc.out_toggle = 0
        self.checker = usb_device.Checker(pair(), self.report, ms, speed="full", reset_ms=50 if desk.full else 0.01)
        self.random, self.trips = random.Random(7), []

    async def start(self):
        """Enumeration. On the RTL the reset and the frames are short."""
        self.chip.spawn(self.checker.run())
        pc, want = self.pc, self.desk.now.ports["usb"].descriptors
        await pc.reset(None if self.desk.full else 0.02)
        assert await pc.request(usb_tests.DEVICE, 18) == want[usb_tests.DEVICE]
        await pc.request((0x0500, 5, 0))
        pc.address = 5
        await pc.sleep_ms(3)
        await pc.request((0x0900, 1, 0))
        pc.toggle = pc.out_toggle = 0
        self._rest()
        await self.host("wait_ready")

    def _rest(self):
        """Between conversations the computer goes on sending its frames."""
        self.resting = True
        self.frames = self.chip.spawn(self._frames())

    async def _frames(self):
        while self.resting:
            if self.pc.due - now() < 20 * US:
                await self.pc.sleep_ms(1)
            await delay(10 * US)

    async def _wake(self):
        self.resting = False
        await self.frames

    async def talk(self, end):
        """The computer sends a line, and the host port sends it back reversed."""
        pc = self.pc
        await self._wake()
        while now() < end:
            line = self.random.randbytes(self.random.randrange(1, 64))
            begin = now()
            answer = self.chip.spawn(self.chip.host(lambda _: self._echo(len(line))))
            await pc.write(line)
            assert await pc.read_until_short() == line[::-1]
            await answer
            self.trips.append((begin, now() - begin))
            self.done += 1
        self._rest()

    def _echo(self, size):
        serial, data = self.desk.drivers["usb"], b""
        while len(data) < size:
            data += serial.read()
        serial.write(data[::-1])

    async def prepare(self):
        self.ours = [self.random.randbytes(40), self.random.randbytes(63)]
        for line in self.ours:
            await self.host("write", line)

    async def quiet(self, end):
        """Requests that the chip answers alone, two packets that wait in the chip, and two that wait for the host."""
        pc, want = self.pc, self.desk.now.ports["usb"].descriptors
        self.theirs = self.random.randbytes(128)
        ours, sent = list(self.ours), False
        await self._wake()
        while now() < end:
            assert await pc.request(usb_tests.CONFIG, 255) == want[usb_tests.CONFIG]
            if ours:
                assert await pc.read_until_short() == ours.pop(0)
            elif not sent:
                await pc.write(self.theirs)
                sent = True
            else:
                assert await pc.transaction(usb_device.IN, 1, pc.toggle) is None
            self.done += 1
        self.waiting = self.theirs if sent else b""
        self._rest()

    async def finish(self):
        if hasattr(self, "waiting"):
            assert await self.host("read") == self.waiting
        errors = await self.host("errors")
        assert errors == {"bad packets": 0, "threads": 0, "line units": 0}, errors

    def check(self):
        if not self.desk.full:
            self.report.violations = [v for v in self.report.violations if v.rule not in ("RESET", "RECOVER")]
        super().check()
        assert not self.pc.retries
        assert self.chip.wire("uo5").read() == 1                # it feeds the resistor of D+


class I2c(End):
    name = "i2c"
    PULLS = {"uio2": (1, 300), "uio3": (1, 300)}

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        wires = lambda device=None: [self.chip.wire(pin, device) for pin in ("uio2", "uio3")]
        self.controller = i2c_device.I2cController(*wires(0), mode="fast", timebase=self.time)
        self.controller.idle()
        self.chip.spawn(i2c_device.I2cChecker(*wires(), self.report, mode="fast").run())
        self.value = 0

    async def start(self):
        await self.host("write", 0, bytes(range(200, 216)))

    async def _ask(self):
        result = await self.controller.transfer(desk_of.SENSOR, [0], read=16)
        assert result.acks == [True] * 3, result
        return bytes(result.data)

    async def talk(self, end):
        """Each new value of the host is read whole by the controller."""
        while now() < end:
            self.value += 0x0101 + self.done
            await self.host("set", 4, self.value & 0xFFFF)
            data = await self._ask()
            assert data[4] << 8 | data[5] == self.value & 0xFFFF and data[:4] == bytes(range(200, 204)), data
            await delay(100 * US)
            self.done += 1

    async def quiet(self, end):
        """The controller reads, writes another register and reads it back."""
        while now() < end:
            assert await self._ask() == bytes(range(200, 216))
            new = [self.done & 255, 0x5A ^ self.done & 255]
            assert (await self.controller.transfer(desk_of.SENSOR, [0x20, *new])).acks == [True] * 4
            assert list((await self.controller.transfer(desk_of.SENSOR, [0x20], read=2)).data) == new
            await delay(20 * US)
            self.done += 1


class Can(End):
    name = "can"
    PULLS = {"ui4": (1, 20), "uio7": (1, 20)}

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        timing = can_device.Timing(rate=500_000)
        self.node = can_device.Node(self.chip.wire("ui4", 0), self.time, timing)
        self.chip.spawn(can_device.Checker(self.chip.wire("ui4"), Timebase(), self.report, timing).run())
        self.chip.spawn(self._transceiver())
        self.random, self.expected = random.Random(9), []

    async def _transceiver(self):
        transmit, bus = self.chip.wire("uio7"), self.chip.wire("ui4", 3)
        while True:
            bus.release() if transmit.read() else bus.drive(0)
            await transmit.change()

    def _frame(self, number, size=8):
        """Every third one has an extended identifier. Odd data bytes need stuff bits."""
        extended = number % 3 == 2
        return can_device.Frame(0x15550000 + number if extended else 0x200 + number,
                                self.random.choice((bytes(size), self.random.randbytes(size))), extended=extended)

    async def start(self):
        await delay(40 * 2 * US)                                # eleven quiet bits, and then it takes part

    async def _send(self, number):
        frame = self._frame(number)
        assert await self.node.attempt(frame) == "sent", self.node.errors
        self.expected.append(frame)

    @staticmethod
    def _same(ours, theirs):
        return (ours.identifier, ours.data, ours.extended) == (theirs.identifier, theirs.data, theirs.extended)

    async def talk(self, end):
        """A frame of the node, and the answer of the host with the same data reversed."""
        while now() < end:
            await self._send(self.done)
            got = await self.host("receive", reads=100)
            assert got and self._same(got, self.expected[-1]), (got, self.expected[-1])
            listen = self.chip.spawn(self.node.attempt())
            await self.host("send", 0x100 + self.done, got.data[::-1])
            assert await listen == "received"
            answer = self.node.received[-1]
            assert (answer.identifier, answer.data) == (0x100 + self.done, got.data[::-1]), answer
            self.done += 1

    async def prepare(self):
        """A frame of the chip, given while the node sends, so it starts right after."""
        self.ours = can_device.Frame(0x0F0, b"our turn")
        self.first = self.chip.spawn(self._first())
        await delay(40 * US)
        await self.host("start", self.ours.identifier, self.ours.data)

    async def _first(self):
        await self._send(0)
        assert await self.node.attempt() == "received" and self.node.received == [self.ours], self.node.errors

    async def quiet(self, end):
        """The chip wins the bus once, and then acknowledges what the node sends. There is room for 13 frames in the chip."""
        await self.first
        number = 1
        while now() < end and number < 13:
            await self._send(number)
            await delay(300 * US)
            number += 1
            self.done += 1

    async def finish(self):
        status = await self.host("status")
        assert status[:4] == ("active", 0, 0, 0) and not status.dropped, status
        if hasattr(self, "ours"):
            got = [await self.host("receive") for _ in self.expected]
            assert all(map(self._same, got, self.expected)), got
        assert await self.host("receive") is None


class Ps2(End):
    name = "ps2"
    PULLS = {"uio4": (1, 1000), "uio5": (1, 1000)}
    CODES = [0x1C, 0xF0, 0x1C, 0x32, 0xF0, 0x32, 0x5A, 0xF0, 0x5A, 0x76, 0xF0, 0x76]

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        wires = lambda device=None: [self.chip.wire(pin, device) for pin in ("uio4", "uio5")]
        self.pc = ps2_device.Ps2Host(*wires(0), self.time)
        self.pc.idle()
        self.chip.spawn(ps2_device.Ps2Checker(*wires(), self.report).run())
        self.lights, self.victim, self.failure = [], False, None

    async def _take(self, *codes):
        for code in codes:
            frame = await self.pc.receive()
            assert frame.data == code and frame.parity_ok, (frame, hex(code))

    async def _light(self, mask):
        """The computer sets the lights. The thread acknowledges alone."""
        for byte in (0xED, mask):
            await delay(100 * US)
            assert await self.pc.send(byte)
            await self._take(0xFA)
            self.lights.append(byte)

    async def talk(self, end):
        """Keys, and the command for the lights."""
        while now() < end:
            codes = self.CODES[:3] if self.desk.full else self.CODES[:1]
            keys = self.chip.spawn(self._take(*codes))
            await self.host("type", codes)
            await keys
            if self.desk.full:
                await self._light(self.done & 7)
                await delay(200 * US)
            got = await self.host("commands")
            assert [code.data for code in got] == self.lights and all(code.ok for code in got), got
            self.lights.clear()
            self.done += 1

    async def prepare(self):
        self.keys = self.chip.spawn(self._keys())
        await self.host("type", self.CODES if self.desk.full else self.CODES[:4])

    async def _keys(self):
        try:
            await self._take(*self.CODES[:2])
            if self.desk.full:
                await self._light(5)
            await self._take(*(self.CODES[2:] if self.desk.full else self.CODES[2:4]))
            self.done = len(self.CODES)
        except (AssertionError, TimeoutError) as error:
            if not self.victim:
                raise
            self.failure = error

    async def quiet(self, end):
        """Twelve codes that wait in the chip, and a command in between."""
        await self.keys

    async def finish(self):
        if self.lights:
            assert [code.data for code in await self.host("commands")] == self.lights


class Lin(End):
    name = "lin"
    PULLS = {"uio6": (1, 2000)}
    TEMPERATURE, LAMP = 0x11, 0x10

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        self.size = 8 if desk.full else 1
        self.node = lin_device.LinResponder(self.chip.wire("uio6", 0), timebase=self.time, listens={self.LAMP: (self.size, True)},
                                            publishes={self.TEMPERATURE: (b"\x15\x3c", True)})
        self.node.idle()
        self.checker = lin_device.LinChecker(self.chip.wire("uio6"), self.report)
        self.chip.spawn(self.node.run())
        self.chip.spawn(self.checker.run())
        self.sent = []

    def _data(self):
        self.sent.append(bytes((self.done * 37 + i * 91) & 255 for i in range(self.size)))
        return self.sent[-1]

    async def talk(self, end):
        while now() < end:
            await self.host("publish", self.LAMP, self._data())
            if not self.desk.full:
                self.done += 1
                return
            assert await self.host("request", self.TEMPERATURE, 2) == b"\x15\x3c"
            self.done += 1

    async def prepare(self):
        """One frame of eight bytes: 124 bits, 6.5 ms. Meanwhile the host only looks whether it is over."""
        self.frame = self.chip.spawn(self.host("publish", self.LAMP, self._data()))
        await self.chip.wire("uio6").wait_level(0)

    async def quiet(self, end):
        await self.frame
        self.done += 1

    async def finish(self):
        if self.desk.full:                                      # only silence tells the checker that the frame is over
            await delay(140 * 1e9 / 19_200)
        got = [bytes(frame.data) for frame in self.node.received if frame.frame_id == self.LAMP]
        assert got == self.sent and all(frame.checksum_ok for frame in self.node.received), (got, self.sent)


class Uart(End):
    """A device that answers messages with a CRC. It is in the slot, so its conversation is made of exchanges that the test asks for."""
    name = "uart"
    PULLS = {"uo4": (1, 0), "ui3": (1, 0)}

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        config = uart_device.UartConfig(baud=115_200, parity="even")
        self.bit = config.bit_ns
        self.listen = uart_device.UartReceiver(self.chip.wire("uo4"), config, self.time)
        self.speak = uart_device.UartTransmitter(self.chip.wire("ui3", 0), config, self.time)
        self.speak.idle()
        self.config = config

    async def start(self):
        self.chip.spawn(uart_device.UartChecker(self.chip.wire("uo4"), self.report, self.config).run())
        self.chip.spawn(uart_device.UartChecker(self.chip.wire("ui3"), self.report, self.config).run())

    async def ask(self):
        """A question of the chip, with its CRC. It returns when the last bit and the silence after it have left."""
        crc = desk_of.uart_messages.crc16
        question = bytes((1, 3, 0, self.done & 255, 0, 1))
        hear = self.chip.spawn(self.listen.receive_n(len(question) + 2))
        await self.host("send", question)
        frames = await hear
        raw = bytes(frame.data for frame in frames)
        assert raw[:-2] == question and crc(raw) == 0 and all(f.parity_ok and f.framing_ok for f in frames), raw
        await self.host("flush")

    async def exchange(self):
        """A question, and the answer of the device."""
        await self.ask()
        answer = bytes((1, 3, 2, self.done & 255, 0xA5))
        answer += struct.pack("<H", desk_of.uart_messages.crc16(answer))
        await self.speak.send_bytes(answer)
        message, = await self.host("receive", 1)
        assert message.data == answer and not (message.bad_crc or message.parity or message.framing or message.lost), message
        self.done += 1

    async def talk(self, end):
        while now() < end:
            await self.exchange()


class Eth(End):
    """The station at the other end of the cable. `start` after the load, `leave` before the next one."""
    name = "eth"
    PULLS = {"ui5": (0, 0), "ui6": (0, 0), "uo0": (0, 0), "uo1": (0, 0)}
    OURS, THEIRS = bytes.fromhex("020000000001"), bytes.fromhex("020000000002")
    OUR_IP, THEIR_IP = bytes((10, 0, 0, 1)), bytes((10, 0, 0, 2))

    def __init__(self, desk, ppm=0):
        super().__init__(desk, ppm)
        for pin in ("ui5", "ui6"):
            self.chip.wire(pin, 0).drive(0)

    async def start(self):
        wires = [tuple(self.chip.wire(pin, 0) for pin in ("ui5", "ui6")), tuple(self.chip.wire(pin) for pin in ("uo0", "uo1"))]
        self.station = eth_device.Endpoint(*wires, self.time, self.THEIRS, self.THEIR_IP)
        self.tasks = [self.chip.spawn(self.station.run()), self.chip.spawn(eth_device.Checker(wires, self.report).run())]

    def leave(self):
        for task in self.tasks:
            task.cancel()

    async def exchange(self):
        """An echo request, and the answer of the station."""
        body = struct.pack(">HH", 1, self.done) + b"the chip that was a UART"
        await self.host("send", self.THEIRS + self.OURS + b"\x08\0" + eth_device.echo(self.OUR_IP, self.THEIR_IP, body))
        frame = await self.host("receive", reads=200)
        want = self.OURS + self.THEIRS + b"\x08\0" + eth_device.echo(self.THEIR_IP, self.OUR_IP, body, request=False)
        assert frame and frame[:len(want)] == want, frame
        self.done += 1

    async def talk(self, end):
        while now() < end:
            await self.exchange()
            await delay(50 * US)


ENDS = {end.name: end for end in (Usb, I2c, Can, Ps2, Lin, Uart, Eth)}
