"""Serial lines with start and stop bits: MIDI, DMX512, SBUS, Modbus RTU, NMEA 0183 and SDI-12.

Every one of them runs a program that the chip already had: ../uart/uart.s or ../uart_messages/uart_messages.s. What
is new is settings, the code of the host computer and two eFPGA designs: uart_inv.v (inverted line) and uart_slow.v
(rates below 7,400 baud). Each add_ function puts one protocol on the board, each class is the computer's side of it."""
import sys
from collections import namedtuple
from pathlib import Path

from quartet import isa

HERE = Path(__file__).parent
sys.path.extend(str(HERE.parent / name) for name in ("uart", "uart_messages"))
import uart                                                     # noqa: E402
import uart_messages as um                                      # noqa: E402

SLOWEST_PLAIN = 7_400               # below this the line unit needs uart_slow.v
MARK, SPACE = 0xFFFF, 0x0000        # a word of idle line, and one of start level


def _swap(board, port, fabric, *, group=0, tag=0, idle=1, one_wire=False):
    """The board of uart_messages.add(), with another eFPGA design on its line unit. tag: what that design reads."""
    line = um.Line(port.settings, port.hz)
    board.drop_line_unit(port.unit, port.cluster)
    board.line_unit(port.unit, group=group, cluster=port.cluster, fabric=HERE / fabric, ctrl=line.ctrl,
                    txc=line.bits - 1 | tag << 4, div=line.div, mid=line.mid,
                    psel=isa.READ_PINS.index(port.rx_pin) | 0xFFF0)
    board.drop_pin(port.tx_pin)
    board.pin(port.tx_pin, line=(port.unit, 0), enable="neighbour" if one_wire else "always", group=group,
              cluster=port.cluster, idle="z" if one_wire else idle)


Wired = namedtuple("Wired", um.Port._fields + ("tx_pin", "rx_pin"))


def _add(board, pins, **settings):
    return Wired(*um.add(board, pins=pins, **settings), *pins)


def _words(messages, data):
    """Bytes as the frames that the line unit sends."""
    line = um.Line(messages.settings, messages.port.hz)
    return [line.frame(byte) for byte in data]


def _send_words(messages, words):
    """As Messages.send(), for words that are not all bytes: breaks, marks and silences."""
    address, room = messages.port.tx
    if len(words) > room:
        raise ValueError("%d words do not fit in the %d of the transmit buffer" % (len(words), room))
    messages._wait(lambda: not messages._get(um.TX_N), "the message before does not leave")
    messages.link.write(messages.port.cluster, address, words)
    messages._put(um.TX_PTR, [address, len(words)])


# -- MIDI 1.0 --------------------------------------------------------------------------------------------------------
CLOCK, START, CONTINUE, STOP, SENSING, RESET = 0xF8, 0xFA, 0xFB, 0xFC, 0xFE, 0xFF
MIDI_LENGTHS = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2, 0xF1: 1, 0xF2: 2, 0xF3: 1, 0xF6: 0}


def note_on(channel, note, velocity):
    return bytes((0x90 | channel - 1, note, velocity))


def note_off(channel, note, velocity=0):
    return bytes((0x80 | channel - 1, note, velocity))


def control_change(channel, control, value):
    return bytes((0xB0 | channel - 1, control, value))


def program_change(channel, program):
    return bytes((0xC0 | channel - 1, program))


def pitch_bend(channel, value):
    """value: 0 to 16383, 8192 is the middle."""
    return bytes((0xE0 | channel - 1, value & 127, value >> 7))


def sysex(data):
    return b"\xF0" + bytes(data) + b"\xF7"


def add_midi(board, **where):
    """MIDI IN and OUT, 31,250 baud 8N1. where: as uart.add(); pins are (out, in)."""
    uart.add(board, baud=31_250, **where)


class Midi:
    """A message is its bytes with the status byte, as note_on() and friends make it."""

    def __init__(self, link, **where):
        self.port = uart.Uart(link, **where)
        self.status, self.data = None, b""

    def send(self, *messages, running_status=True, between=None):
        """between: {n: real time byte} goes after the first n bytes of the stream, also in the middle of a message."""
        stream, last = bytearray(), None
        for message in messages:
            status = message[0]
            stream += message[1:] if running_status and status == last else message
            last = status if status < 0xF0 else None
        for at, byte in sorted((between or {}).items(), reverse=True):
            stream.insert(at, byte)
        self.port.send(stream)

    def read(self):
        """The messages that are complete, in order. A real time byte comes out at once, wherever it was. A system
        exclusive that another status byte ends comes without its F7."""
        found = []
        for byte in self.port.receive():
            if byte.framing or byte.lost:
                self.status, self.data = None, b""
                if byte.framing:
                    continue
            value = byte.data
            if value >= 0xF8:
                if value not in (0xF9, 0xFD):           # not defined: to be ignored
                    found.append(bytes((value,)))
                continue
            if value >= 0x80:
                if self.status == 0xF0:
                    found.append(b"\xF0" + self.data + (b"\xF7" if value == 0xF7 else b""))
                self.status, self.data = (None if value == 0xF7 else value), b""
            elif self.status is None:
                continue
            else:
                self.data += bytes((value,))
            kind = self.status if self.status is None or self.status >= 0xF0 else self.status & 0xF0
            if kind in MIDI_LENGTHS and len(self.data) == MIDI_LENGTHS[kind]:
                found.append(bytes((self.status,)) + self.data)
                self.data = b""
                if self.status >= 0xF0:
                    self.status = None                  # only channel messages have a running status
        return found


# -- DMX512 (ANSI E1.11) ---------------------------------------------------------------------------------------------
DMX_BREAK = [SPACE] * 3             # 33 bit times, 132 us (92 at least)
DMX_MAB = [MARK]                    # 44 us (12 at least)
DMX_SHORTEST = 28                   # words of 44 us: a break comes 1,204 us after the one before, or later


def add_dmx_controller(board, *, slots=512, pin="uio0", **where):
    """Returns the port for DmxController. slots: the most that a packet will have."""
    return _add(board, (pin, "ZERO"), baud=250_000, stop_bits=2, maximum=128, tx=(0x100, max(slots + 5, 32)),
                rx=(0x380, 128), **where)


class DmxController:
    def __init__(self, link, port):
        self.line = um.Messages(link, port)

    def send(self, slots, start_code=0):
        """One packet: break, mark, start code and 1 to 512 slots. Returns when the chip has it."""
        if not 1 <= len(slots) <= 512:
            raise ValueError("a packet has 1 to 512 slots")
        words = DMX_BREAK + DMX_MAB + _words(self.line, [start_code, *slots])
        _send_words(self.line, words + [MARK] * (DMX_SHORTEST - len(words)))

    def flush(self):
        self.line.flush()


def add_dmx_lamp(board, pin="ui3", out="uio0", **where):
    """A receiver on `pin`. out is the transmitter of the UART, which stays idle."""
    uart.add(board, baud=250_000, stop_bits=2, pins=(out, pin), **where)


class DmxLamp:
    def __init__(self, link, *, address=1, channels=1, **where):
        """A lamp that takes `channels` slots from slot `address` of the packets with start code 0."""
        if not (1 <= address and 1 <= channels and address + channels <= 513):
            raise ValueError("slots 1 to 512")
        self.port = uart.Uart(link, stop_bits=2, **where)
        self.address, self.end, self.slots = address, address + channels, None

    def read(self):
        """A list of bytes objects, one for each packet that has brought all the channels of the lamp."""
        found = []
        for byte in self.port.receive():
            if byte.framing and byte.data == 0:         # the break
                self.slots = bytearray()
            elif byte.framing or byte.lost:
                self.slots = None
            elif self.slots is not None:
                self.slots.append(byte.data)            # slots[0] is the start code
                if len(self.slots) == self.end:
                    if self.slots[0] == 0:
                        found.append(bytes(self.slots[self.address:]))
                    self.slots = None
        return found


# -- SBUS (Futaba) ---------------------------------------------------------------------------------------------------
SbusFrame = namedtuple("SbusFrame", "channels ch17 ch18 frame_lost failsafe")


def sbus_bytes(frame):
    """The 25 bytes of a frame."""
    if len(frame.channels) != 16 or not all(0 <= value < 2048 for value in frame.channels):
        raise ValueError("16 channels of 0 to 2047")
    packed = sum(value << 11 * i for i, value in enumerate(frame.channels))
    flags = bool(frame.ch17) | bool(frame.ch18) << 1 | bool(frame.frame_lost) << 2 | bool(frame.failsafe) << 3
    return b"\x0F" + packed.to_bytes(22, "little") + bytes((flags, 0))


def add_sbus(board, *, period_ms=None, pins=("uio0", "ui3"), group=0, **where):
    """100,000 baud 8E2, inverted: no external inverter. pins: (out, in). Returns the port for Sbus.

    period_ms: a frame of the chip and the silence after it take this long, in steps of 0.12 ms."""
    gap = 0 if period_ms is None else (round(period_ms * 100 / 12) - 25) * 12
    port = _add(board, pins, baud=100_000, parity="even", stop_bits=2, start=b"\x0F", length=25, timeout=30,
                maximum=25, gap=max(gap, 0), group=group, **where)
    _swap(board, port, "uart_inv.v", group=group, idle=0)
    return port


class Sbus:
    def __init__(self, link, port):
        self.line = um.Messages(link, port)
        self.bad = 0

    def send(self, channels, ch17=False, ch18=False, frame_lost=False, failsafe=False):
        """One frame. With period_ms, call it in a loop: the chip keeps the period as long as the next one waits."""
        self.line.send(sbus_bytes(SbusFrame(channels, ch17, ch18, frame_lost, failsafe)))

    def flush(self):
        self.line.flush()

    def read(self):
        """List of SbusFrame. A frame with a bad byte, length or footer is counted in .bad and not given."""
        found = []
        for message in self.line.receive():
            data = message.data
            if (len(data) != 25 or data[24] or data[23] & 0xF0
                    or message.framing or message.parity or message.lost):
                self.bad += 1
                continue
            packed = int.from_bytes(data[1:23], "little")
            found.append(SbusFrame(tuple(packed >> 11 * i & 2047 for i in range(16)),
                                   *(bool(data[23] >> bit & 1) for bit in range(4))))
        return found


# -- Modbus RTU ------------------------------------------------------------------------------------------------------
class ModbusError(Exception):
    """.code is the exception code of the server, or None: no answer, or a bad one."""

    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


def add_modbus(board, *, baud=19_200, parity="even", pins=("uio0", "ui3"), **where):
    """Client or server. Returns the port for ModbusClient or ModbusServer."""
    return _add(board, pins, **um.modbus_rtu(baud, parity), **where)


def _spoilt(message):
    return message.bad_crc or message.paused or message.framing or message.parity or message.lost


def _registers(data):
    return [int.from_bytes(data[i:i + 2], "big") for i in range(0, len(data), 2)]


def _bytes_of(registers):
    return b"".join(value.to_bytes(2, "big") for value in registers)


def _packed(bits):
    return bytes(sum(bool(b) << i for i, b in enumerate(bits[at:at + 8])) for at in range(0, len(bits), 8))


class ModbusClient:
    def __init__(self, link, port):
        self.line = um.Messages(link, port)

    def request(self, server, pdu):
        """Sends a request and returns the answer without address and CRC. None for a broadcast (server 0).

        A good frame of another server does not end the wait, and does not make it longer."""
        self.line.receive()                             # what came before is no answer to this
        self.line.send(bytes((server,)) + pdu)
        if not server:
            return None
        found = []

        def answered():
            found.extend(m for m in self.line.receive() if _spoilt(m) or m.data[0] == server)
            return found
        try:
            self.line._wait(answered, "no answer")
        except TimeoutError:
            raise ModbusError("server %d does not answer" % server) from None
        data = found[0].data
        if _spoilt(found[0]) or len(data) < 5 or data[1] & 0x7F != pdu[0]:
            raise ModbusError("a bad answer: %s" % data.hex())
        if data[1] & 0x80:
            raise ModbusError("exception %d" % data[2], data[2])
        return data[1:-2]

    def _read(self, function, server, address, count):
        pdu = self.request(server, bytes((function,)) + _bytes_of((address, count)))
        size = (count + 7) // 8 if function < 3 else 2 * count
        if pdu[1] != size or len(pdu) != 2 + size:
            raise ModbusError("%d bytes of data were asked for, and the answer is %s" % (size, pdu.hex()))
        return pdu[2:]

    def _write(self, server, pdu, echo):
        """echo: how many bytes of the request the answer repeats."""
        reply = self.request(server, pdu)
        if server and reply != pdu[:echo]:
            raise ModbusError("the answer is not the echo of the request: %s" % reply.hex())

    def read_coils(self, server, address, count):
        data = self._read(1, server, address, count)
        return [bool(data[i // 8] >> i % 8 & 1) for i in range(count)]

    def read_discrete_inputs(self, server, address, count):
        data = self._read(2, server, address, count)
        return [bool(data[i // 8] >> i % 8 & 1) for i in range(count)]

    def read_holding_registers(self, server, address, count):
        return _registers(self._read(3, server, address, count))

    def read_input_registers(self, server, address, count):
        return _registers(self._read(4, server, address, count))

    def write_coil(self, server, address, value):
        self._write(server, b"\x05" + _bytes_of((address, 0xFF00 if value else 0)), 5)

    def write_register(self, server, address, value):
        self._write(server, b"\x06" + _bytes_of((address, value)), 5)

    def write_registers(self, server, address, values):
        head = b"\x10" + _bytes_of((address, len(values))) + bytes((2 * len(values),))
        self._write(server, head + _bytes_of(values), 5)


class ModbusServer:
    """Functions 1 to 6, 15 and 16. The four tables are lists of the computer, indexed by the address."""

    def __init__(self, link, port, address, *, coils=(), discrete_inputs=(), holding=(), inputs=()):
        self.line, self.address = um.Messages(link, port), address
        self.coils, self.discrete_inputs = list(coils), list(discrete_inputs)
        self.holding, self.inputs = list(holding), list(inputs)

    def poll(self):
        """Answers the requests that have arrived. Returns how many were for this server."""
        served = 0
        for message in self.line.receive():
            data = message.data
            if _spoilt(message) or len(data) < 4 or data[0] not in (0, self.address):
                continue
            served += 1
            reply = self._answer(data[1:-2])
            if data[0]:
                body = bytes((self.address,)) + reply
                crc = um.crc16(body).to_bytes(2, "little")
                # one word of mark first: 3.5 characters of silence, whatever the computer took
                _send_words(self.line, [MARK] + _words(self.line, body + crc))
        return served

    def _answer(self, pdu):
        function = pdu[0]
        refuse = lambda code: bytes((function | 0x80, code))
        table = {1: self.coils, 2: self.discrete_inputs, 3: self.holding, 4: self.inputs, 5: self.coils,
                 6: self.holding, 15: self.coils, 16: self.holding}.get(function)
        if table is None:
            return refuse(1)
        if len(pdu) < 5:
            return refuse(3)
        address, value = _registers(pdu[1:5])
        if function in (5, 6):
            if len(pdu) != 5 or function == 5 and value not in (0, 0xFF00):
                return refuse(3)
            if address >= len(table):
                return refuse(2)
            table[address] = bool(value) if function == 5 else value
            return pdu
        count, bits = value, function in (1, 2, 15)
        if function < 5:
            if len(pdu) != 5 or not 1 <= count <= (2000 if bits else 125):
                return refuse(3)
        else:
            size = (count + 7) // 8 if bits else 2 * count
            if not 1 <= count <= (0x7B0 if bits else 0x7B) or len(pdu) != 6 + size or pdu[5] != size:
                return refuse(3)
        if address + count > len(table):
            return refuse(2)
        if function < 5:
            data = _packed(table[address:address + count]) if bits else _bytes_of(table[address:address + count])
            return bytes((function, len(data))) + data
        table[address:address + count] = ([bool(pdu[6 + i // 8] >> i % 8 & 1) for i in range(count)] if bits
                                          else _registers(pdu[6:]))
        return pdu[:5]


# -- NMEA 0183 -------------------------------------------------------------------------------------------------------
def nmea_checksum(body):
    value = 0
    for byte in body:
        value ^= byte
    return value


def add_nmea(board, *, baud=4_800, pins=("uio0", "ui3"), group=0, **where):
    """Talker or listener, 4,800 or 38,400 baud 8N1. Returns the port for Nmea.

    Below 7,400 baud the eFPGA counts 16 ticks to the bit (uart_slow.v): it sends or receives, not both at once."""
    slow = baud < SLOWEST_PLAIN
    port = _add(board, pins, baud=16 * baud if slow else baud, end=b"\r\n", maximum=82, group=group, **where)
    if slow:
        _swap(board, port, "uart_slow.v", group=group)
    return port


class Nmea:
    def __init__(self, link, port):
        self.line = um.Messages(link, port, patience=2000)
        self.bad = 0

    def send(self, body):
        """body: "GPGGA,123519,..." without $, checksum and end."""
        data = body.encode("ascii")
        if len(data) > 76 or set(data) & set(b"$!*\r\n"):
            raise ValueError("a sentence has 82 characters at most, and no $ ! * inside")
        self.line.send(b"$%s*%02X\r\n" % (data, nmea_checksum(data)))

    def flush(self):
        self.line.flush()

    def read(self):
        """The good sentences, from their $ or ! to the checksum. Those with a wrong checksum, character or length of
        the address, or without CR LF, are counted in .bad (IEC 61162-1, 7.4)."""
        found = []
        for message in self.line.receive():
            text = message.data
            text = text[max(text.rfind(b"$"), text.rfind(b"!"), 0):]
            body, star, check = text[1:-2].rpartition(b"*")
            address = body.split(b",")[0]
            right = len(address) >= 4 if address[:1] == b"P" else len(address) == 5      # P: of a manufacturer
            if (text[:1] not in (b"$", b"!") or not star or message.framing or message.lost
                    or not right or not text.endswith(b"\r\n") or not all(0x20 <= byte <= 0x7E for byte in body)
                    or check.upper() != b"%02X" % nmea_checksum(body)):
                self.bad += 1
                continue
            found.append(text[:-2].decode("ascii"))
        return found


# -- SDI-12 (version 1.4) --------------------------------------------------------------------------------------------
SDI_BREAK = [SPACE] * 2             # 16.7 ms (12 at least)
SDI_MARK = [MARK]                   # 8.33 ms (8.33 at least)
SDI_TRIES = 3                       # a command is sent this many times after a break, and all that as many times
SDI_QUIET_MS = 43                   # without an answer, until the next try: 16.67 to 87. So the third one comes later
#                                     than 100 ms after the break, which is the time that a sensor has to wake up


def _sdi_silences(mark, pause=None):
    """timeout and pause of uart_messages for silences in bits of 833 us. Its bit is a tick of uart_slow.v, a sixteenth,
    and it takes the time to the next byte for the silence and a byte of that size."""
    return dict(timeout=16 * (mark + 2) - 2, pause=pause and 16 * (pause + 10) - 10)


def add_sdi12(board, *, role="recorder", pin="uio0", group=0, **where):
    """One wire, 1,200 baud 7E1, inverted: idle low. role: "recorder" or "sensor". Returns the port for its class.

    The wire is 5 V: the chip needs a level shifter, and the shifter its direction."""
    if role not in ("recorder", "sensor"):
        raise ValueError("role is recorder or sensor")
    # The recorder takes 8.33 ms of mark for the end of an answer. The sensor wants the break as a message of its own:
    # its byte 0 is there after 9.5 bits, and the command has to start 22 bits or more after the start of the break (the
    # least in the standard is 23.9). A mark of more than 2.5 bits inside a command is an error (1.66 ms are 2).
    silences = _sdi_silences(10) if role == "recorder" else _sdi_silences(12, 2.5)
    port = _add(board, (pin, pin), baud=16 * 1_200, data_bits=7, parity="even",
                end=b"\r\n" if role == "recorder" else b"!", maximum=82, group=group, **silences, **where)
    _swap(board, port, "uart_slow.v", group=group, tag=1, one_wire=True)
    return port


class Sdi12Recorder:
    def __init__(self, link, port):
        self.line = um.Messages(link, port, patience=2000)

    def command(self, text, wake=True):
        """Sends "0M!" and the like, after a break and a mark, and returns the answer without CR LF.

        Without a good answer it sends the command again, as the standard asks: three times after a break, and all that
        three times. wake=False: no break before the first three. Then ValueError for a bad answer, or TimeoutError."""
        self.line.receive()
        words, bad = _words(self.line, text.encode("ascii")), None
        for attempt in range(SDI_TRIES * SDI_TRIES):
            first = attempt % SDI_TRIES == 0 and (wake or attempt)
            _send_words(self.line, (SDI_BREAK + SDI_MARK if first else []) + words)
            self.line.flush()
            for reply in self._heard():
                if not (reply.parity or reply.framing or reply.lost) and reply.reason == "end":
                    return reply.data[:-2].decode("ascii")
                bad = reply
        if bad:
            raise ValueError("a bad answer: %r" % bad.data)
        raise TimeoutError("no answer to %s" % text)

    def _heard(self):
        """The messages that arrive until the line has been quiet for SDI_QUIET_MS."""
        link, cluster = self.line.link, self.line.port.cluster
        clock = lambda: link.read_word(cluster, isa.sys_address("TIMEH"))
        last, quiet = clock(), 0
        while quiet * 65_536_000 < SDI_QUIET_MS * self.line.port.hz:
            busy = link.read_word(cluster, self.line._lu("STAT")) & 0x0F08      # a byte is on its way
            found = self.line.receive()
            yield from found
            now = clock()
            # two units at most for a look: a computer that was away for longer does not know what it missed
            quiet = 0 if busy or found else quiet + min((now - last) & 0xFFFF, 2)
            last = now


class Sdi12Sensor:
    def __init__(self, link, port):
        self.line = um.Messages(link, port, patience=2000)
        self.bad = 0
        self.woke = self.cut = False                    # what came last: a break, a piece of a command

    def read(self):
        """List of (after a break, command). The break arrives as a byte 0 without stop bit, in a message of its own.

        A command with a wrong character or a long mark, and one that is not whole, is counted in .bad."""
        found = []
        for message in self.line.receive():
            text, woke, cut = message.data, self.woke, self.cut
            self.woke = text.endswith(b"\0")
            self.cut = not text.endswith((b"\0", b"!", b"\r\n"))
            if not text.strip(b"\0") or text.endswith(b"\r\n"):
                continue                                # a break, or the answer of another sensor
            if (cut or b"\0" in text or message.parity or message.framing or message.paused or message.lost
                    or not text.endswith(b"!")):
                self.bad += 1
                continue
            found.append((woke, text.decode("ascii")))
        return found

    def reply(self, text):
        _send_words(self.line, SDI_MARK + _words(self.line, text.encode("ascii") + b"\r\n"))

    def flush(self):
        self.line.flush()
