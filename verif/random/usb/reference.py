"""What a USB low speed keyboard has to answer to any packet, from chapters 8 and 9 of USB 2.0 and from HID 1.11. It knows nothing about the chip.

`hear(packet)` gives every answer that is right and what the device is after it: [(answer, reference)]. There is more than one where the
standard leaves it open, or where the host did something that the standard does not describe. Numbers U-xx are rows of PLAN.md.
"""
import copy
import struct
from dataclasses import dataclass

OUT, IN, SOF, SETUP = 0xE1, 0x69, 0xA5, 0x2D
DATA0, DATA1, ACK, NAK, STALL = 0xC3, 0x4B, 0xD2, 0x5A, 0x1E
DATA = DATA0, DATA1
NAMES = {OUT: "OUT", IN: "IN", SETUP: "SETUP", DATA0: "DATA0", DATA1: "DATA1", ACK: "ACK", NAK: "NAK", STALL: "STALL"}


# Faults of the program that are open: see verif/random/faults. Each one is allowed beside what is right, and nothing else is. When one is
# corrected, take out its line here.
OPEN = {"USB-3": "after a packet whose end was lost, the next one can look like a bus reset",
        "USB-5": "with a clock near 58.5 or 51 MHz that is also slow, the report comes up to 0.15 bits later than the limit",
        "USB-6": "data with a wrong stuffed bit are taken when only one bit comes after it, a one"}


def crc(bits, width, polynomial):
    """8.3.5: starts with ones, highest power first, sent inverted."""
    reg = (1 << width) - 1
    for bit in bits:
        top = reg >> width - 1 ^ bit
        reg = reg << 1 & (1 << width) - 1
        if top:
            reg ^= polynomial
    return [1 - (reg >> i & 1) for i in range(width - 1, -1, -1)]


def low_first(value, width):
    return [value >> i & 1 for i in range(width)]


def octets(data):
    return [bit for byte in data for bit in low_first(byte, 8)]


def token_bits(pid, address, endpoint):
    body = low_first(address, 7) + low_first(endpoint, 4)
    return octets([pid]) + body + crc(body, 5, 0b00101)


def data_bits(pid, payload):
    return octets([pid]) + octets(payload) + crc(octets(payload), 16, 0x8005)


def stuffed(bits):
    """After SYNC, whose last bit is the first 1 of a run (7.1.9.1). Gives the bits of the wire and the places of the stuff bits."""
    wire, places, run = [], [], 1
    for bit in bits:
        wire.append(bit)
        run = run + 1 if bit else 0
        if run == 6:
            places.append(len(wire))
            wire.append(0)
            run = 0
    return wire, places


def unspecified(setup):
    """Requests for which chapter 9 says that the behaviour is not specified (9.4.1 to 9.4.11). A session does not send them."""
    if len(setup) != 8:
        return False
    kind, request, value, index, length = struct.unpack("<BBHHH", setup)
    if kind == 0 and request == 5:
        return value > 127 or index or length
    if kind == 0 and request == 9:
        return value > 255 or index or length
    return kind < 3 and request in (1, 3, 11) and length or kind == 0x21 and request in (10, 11) and length or (
        kind == 0x21 and request == 9 and length != 1)


@dataclass(frozen=True)
class Packet:
    """What the device hears. damaged: why it has to ignore it, or None."""
    pid: int = 0
    address: int = 0
    endpoint: int = 0
    payload: bytes = b""
    damaged: str | None = None
    endless: bool = False           # it stops without both lines low: the device waits for the next end of a packet (8.7.4)
    late: bool = False              # so many bits after our data that it may not count any more (7.1.19.1)


class Answers:
    """The descriptors and the strings, in the terms of chapter 9: {(type, request, value, index): bytes}."""

    def __init__(self, vendor, product, release, name, report, interval, self_powered, milliamps):
        device = [18, 1, 0x00, 0x02, 0, 0, 0, 8, vendor & 255, vendor >> 8, product & 255, product >> 8, release & 255, release >> 8,
                  0, 1 if name else 0, 0, 1]                                                # table 9-8
        hid = [9, 0x21, 0x11, 0x01, 0, 1, 0x22, len(report), 0]                             # HID 6.2.1
        config = [9, 2, 34, 0, 1, 1, 0, 0xC0 if self_powered else 0x80, milliamps // 2]     # table 9-10
        interface = [9, 4, 0, 0, 1, 3, 1, 1, 0]                                             # table 9-12: HID, boot, keyboard
        endpoint = [7, 5, 0x81, 3, 8, 0, interval]                                          # table 9-13: IN 1, interrupt
        self.fixed = {(0x80, 6, 0x0100, 0): bytes(device), (0x80, 6, 0x0200, 0): bytes(config + interface + hid + endpoint),
                      (0x81, 6, 0x2100, 0): bytes(hid), (0x81, 6, 0x2200, 0): report}
        if name:
            text = name.encode("utf-16-le")
            self.fixed[0x80, 6, 0x0300, 0] = bytes([4, 3, 9, 4])                            # table 9-15
            self.fixed[0x80, 6, 0x0301, 0x0409] = bytes([2 + len(text), 3]) + text
        self.self_powered = self_powered


class Device:
    def __init__(self, answers):
        self.answers = answers
        self.leds, self.led_writes = 0, 0
        self.reports, self.last = (), bytes(8)          # waiting for the host, and the one before
        self.taken = 0                                  # how many the host has
        self.frames = self.since = 0                    # keep-alives, and how many there were at the last report
        self.arriving = None                            # a report that the program is writing now: it may be there or not
        self.deaf = False                               # after a packet without an end the next one may be lost
        self.due = False                                # the time to repeat the last report has come, maybe with another idle time or before a reset
        self.repeats = False                            # what was sent is the last report again
        self.tolerated = ()                             # names of OPEN
        self.slack = 0                                  # things since then that look like one
        self.changed = 0                                # how many keep-alives there were at the last SET_IDLE
        self.idle = 0
        self.reset()

    def reset(self):
        self.due |= bool(self.idle) and self.frames + self.slack - self.since >= 4 * self.idle
        self.address = self.config = 0
        self.held = None                                # the token before a packet without an end
        self.token = self.open = None                   # a token that waits for its data; our data that wait for their ACK
        self.stage, self.key, self.rest, self.toggle = "none", None, b"", 1
        self.ended = self.loose = False
        self.halted, self.ep1, self.idle, self.protocol = False, 0, 125, 1
        self.stale, self.sending = getattr(self, "sending", None), None     # the report that was sent and has no ACK yet
        self.early = False

    def copy(self):
        return copy.copy(self)

    def same(self, other):
        return {**vars(self), "tolerated": 0} == {**vars(other), "tolerated": 0}

    @property
    def state(self):
        return "configured" if self.config else "address" if self.address else "default"

    # ---- everything that is not a packet
    def keep_alive(self):
        self.frames += 1
        self.due |= bool(self.idle) and self.frames + self.slack - self.since >= 4 * self.idle
        self.token, self.open, self.held, self.deaf = None, None, None, False
        return self

    def arrived(self):
        if self.arriving is not None:
            self.reports, self.arriving = (*self.reports, self.arriving), None

    # ---- a packet
    def hear(self, p):
        if not self.deaf:
            return self.understand(p)
        lost, me = self.copy(), self.copy()
        lost.open, lost.token, lost.deaf, me.deaf = None, None, p.endless, False
        me.held = None
        found = [(None, lost)]
        if self.held and not p.damaged:                         # both packets can be one for the device, and then the token before them is open
            old = me.copy()
            old.token = self.held
            found += old.understand(p)
        if p.endless:
            me.token = self.held
        found += me.understand(p)
        if "USB-3" in OPEN:
            gone = lost.copy()
            gone.reset()
            gone.tolerated += ("USB-3",)
            found.append((None, gone))
        return found

    def understand(self, p):
        waiting, token = self.open, self.token
        me = self.copy()
        me.open = me.token = None
        if p.damaged:
            me.deaf, me.held = p.endless, token if p.endless else None
            return [(None, me)]
        if p.pid in (SETUP, IN, OUT):
            if p.address != self.address or p.endpoint > 1 or p.endpoint == 1 and p.pid != IN:
                return [(None, me)]
            if p.pid != IN:
                me.token = p.pid
                return [(None, me)]
            return me.interrupt() if p.endpoint else me.control_in()
        if p.pid == ACK:
            if waiting is None:
                return [(None, me)]
            done = me.copy()
            done.acknowledged(waiting)
            return [(None, done), (None, me)] if p.late else [(None, done)]
        if p.pid in DATA and token:
            taken = me.setup(p) if token == SETUP else me.control_out(p)
            return taken + [(None, me)] if p.late else taken
        return [(None, me)]                                     # the PIDs that are not for a low speed device

    def refuse(self):
        return [(bytes([STALL]), self)]

    def setup(self, p):
        if p.pid != DATA0 or len(p.payload) != 8:
            return [(None, self)]                               # 8.5.3
        kind, request, value, index, length = struct.unpack("<BBHHH", p.payload)
        self.toggle, self.ended, self.loose, self.early, self.key = 1, False, False, False, (kind, request, value, index)
        self.rest, self.stage = b"", "refused"
        found = self.look_up(kind, request, value, index, length)
        other = None
        if self.key == (0xA1, 1, 0x0100, 0):
            # If the last report has to go again, the driver waits for that before it writes the next one
            again = self.due or self.stale is not None or self.idle and self.frames + self.slack - self.since >= 4 * self.idle
            report = self.arriving if self.arriving is not None else self.last if self.reports and again else None
            if report is not None:
                other = self.copy()
                other.rest, other.stage, other.wants = report[:length], "in" if length else "status in", length
        if found is not None:
            self.rest = found[:length]
            self.stage = "in" if kind & 0x80 and length else "out" if length else "status in"
            self.wants = length
        if self.stage == "status in" and (kind, request) in ((0, 9), (1, 11), (2, 1), (2, 3), (0x21, 10), (0x21, 11)):
            # The device may do it now or in the status stage. Only the address has to wait (9.4.6).
            now = self.copy()
            now.do()
            now.early = True
            return [(bytes([ACK]), self), (bytes([ACK]), now)]
        return [(bytes([ACK]), me) for me in (self, other) if me]

    def look_up(self, kind, request, value, index, length):
        """The data of a request, b"" if it has none, None if it is refused."""
        key = kind, request, value, index
        if key in self.answers.fixed:
            return self.answers.fixed[key]
        if kind == 0x80 and request == 8 and not value and not index:
            return bytes([self.config])
        if kind == 0 and request == 5 and value < 128 and not index:
            return b""
        if kind == 0 and request == 9 and value in (0, 1) and not index:
            return b""
        if request == 0 and not value:                                              # GET_STATUS
            if kind == 0x80 and not index:
                return bytes([int(self.answers.self_powered), 0])
            if kind == 0x82 and not index:
                return bytes(2)
            if kind == 0x81 and not index and self.config:
                return bytes(2)
            if kind == 0x82 and index == 0x81 and self.config:
                return bytes([int(self.halted), 0])
        if self.config:
            if kind == 0x81 and request == 10 and not value and not index:          # GET_INTERFACE
                return bytes(1)
            if kind == 0x01 and request == 11 and not value and not index:          # SET_INTERFACE
                return b""
            if kind == 0x02 and request in (1, 3) and not value and index == 0x81:  # CLEAR and SET_FEATURE(ENDPOINT_HALT)
                return b""
        if kind == 0xA1 and not index:                                              # HID 7.2
            if request == 1 and value == 0x0100:
                return self.reports[0] if self.reports else self.last
            if request == 1 and value == 0x0200:
                return bytes([self.leds])
            if request == 2 and not value:
                return bytes([self.idle])
            if request == 3 and not value:
                return bytes([self.protocol])
        if kind == 0x21 and not index:
            if request == 9 and value == 0x0200:
                return b""
            if request == 10 and not value & 255:
                return b""
            if request == 11 and value in (0, 1):
                return b""
        return None

    def control_in(self):
        if self.stage == "refused":
            return self.refuse()
        if self.loose or self.stage in ("none", "out", "done") or self.ended:
            # No correct host does this: an IN without a request, before the data of a request, after the last data or after the status.
            me = self.copy()
            me.loose = True
            return [(..., me)]
        self.open = "control"
        if self.stage == "status in":
            return [(bytes(data_packet(DATA1, b"")), self)]
        return [(data_packet(DATA[self.toggle], self.rest[:8]), self)]

    def control_out(self, p):
        if self.stage == "refused":
            return self.refuse() + ([(bytes([ACK]), self)] if p.pid == DATA0 else [])
        me = self.copy()
        if self.loose or self.stage == "none":
            me.loose = True
            return [(..., me)]
        if self.stage == "in":                                  # the status, maybe before all data were read (8.5.3)
            if p.pid == DATA1 and not p.payload:
                me.stage = "done"
                return [(bytes([ACK]), me)]
        elif self.stage == "done" and p.pid == DATA1 and not p.payload:
            return [(bytes([ACK]), me)]                         # our ACK was lost
        elif self.stage == "out" and p.pid == DATA1 and len(p.payload) == self.wants == 1 and self.key[:2] == (0x21, 9):
            me.leds, me.led_writes = p.payload[0], self.led_writes + 1
            me.stage, me.repeat = "status in", p.payload
            return [(bytes([ACK]), me)]
        elif self.stage == "status in" and self.key[:2] == (0x21, 9) and p.pid == DATA1 and p.payload == getattr(self, "repeat", None):
            return [(bytes([ACK]), me)]                         # the same again: our ACK was lost (8.6.4)
        me.loose = True
        return [(..., me)]

    def interrupt(self):
        if not self.config:
            return [(None, self)]
        if self.halted:
            return self.refuse()
        pid = DATA[self.ep1]
        if self.sending is not None:
            self.open = "report"
            return [(data_packet(pid, self.sending), self)]     # the same until it has an ACK (8.6.4)
        found = []
        def send(report, repeats):
            me = self.copy()
            me.open, me.sending, me.repeats = "report", report, repeats
            return [(data_packet(pid, report), me)]
        if self.arriving is not None:
            me = self.copy()
            me.arrived()
            found += me.interrupt()
        # HID 7.2.4: nothing changes and the idle time is over, so the last one comes again. If there is a new one too, either may be first
        # It may wait for the next keep-alive, because that is the clock of the device.
        over = self.idle and self.frames - self.since >= 4 * self.idle and self.frames > self.changed
        maybe = self.due or self.idle and self.frames + self.slack - self.since >= 4 * self.idle
        if self.reports:
            found += send(self.reports[0], False)
        if maybe:
            found += send(self.last, True)
        if self.stale is not None:                              # sent before the reset, and nobody knows if the host has it
            found += send(self.stale, self.stale == self.last)
        if not self.reports and not over:
            found.append((bytes([NAK]), self))
        return found

    def acknowledged(self, what):
        if what == "report":
            self.ep1 ^= 1
            if self.reports and not self.repeats:
                self.reports = self.reports[1:]
                self.taken += 1
            self.last, self.sending, self.since, self.slack, self.stale, self.due = self.sending, None, self.frames, 0, None, False
            return
        if self.stage == "in":
            sent = self.rest[:8]
            self.rest, self.toggle = self.rest[8:], self.toggle ^ 1
            self.wants -= len(sent)
            self.ended = len(sent) < 8 or not self.wants
            return
        if self.stage == "status in":
            self.stage, self.ended = "over", True
            if not self.early:
                self.do()

    def do(self):
        kind, request, value, index = self.key
        if (kind, request) == (0, 5):
            self.address = value
        elif (kind, request) == (0, 9):
            self.config, self.ep1, self.halted = value, 0, False
        elif (kind, request) == (1, 11):
            self.ep1, self.halted = 0, False            # 9.1.1.5: the status of its endpoints too
        elif (kind, request) == (2, 1):
            self.ep1, self.halted = 0, False
        elif (kind, request) == (2, 3):
            self.halted = True
        elif (kind, request) == (0x21, 10):
            self.due |= bool(self.idle) and self.frames + self.slack - self.since >= 4 * self.idle
            self.idle, self.changed = value >> 8, self.frames
        elif (kind, request) == (0x21, 11):
            self.protocol = value


def data_packet(pid, payload):
    """PID, data and CRC16 as bytes."""
    bits = data_bits(pid, payload)
    return bytes(sum(b << i for i, b in enumerate(bits[j:j + 8])) for j in range(0, len(bits), 8))
