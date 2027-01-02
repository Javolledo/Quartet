"""USB low speed keyboard: one thread and one line unit.

    device = add(board, threads=(0,), pins=("uio0", "uio1"))     # D+, D-
    board.plan().apply(link)
    keyboard = Keyboard(link, device)
    keyboard.wait_ready()
    keyboard.type("hello")
"""
import struct
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).parent
BIT_RATE = 1_500_000
HZ_MIN = 51_000_000                 # measured: 7.5 bits, the limit of a fixed cable. From 58.5 MHz on, 6.5, the limit of any other
RATE_ERROR = 0.015                  # USB 2.0, section 7.1.11
ANY = 0xFFFF                        # value of a request that is not looked at
SYNC = 0x80
DATA0, DATA1, ACK, NAK, STALL = 0xC3, 0x4B, 0xD2, 0x5A, 0x1E

TAG_EOP, TAG_CRC, TAG_SYNC = (bit << isa.TXC_TAG_SHIFT for bit in (1, 2, 4))      # see usb.v

# Boot keyboard: 8 modifiers, a reserved byte, 6 keys, and 5 lights that the host sets
REPORT_DESCRIPTOR = bytes.fromhex(
    "05010906a101" "050719e029e715002501750195088102" "750895018101" "95062565190029658100"
    "05081901290525017501950591027503950191" "01c0")


class UsbError(Exception):
    pass


def token(address, endpoint):
    """The 16 bits of a token after its PID: address, endpoint and CRC5."""
    value = address | endpoint << 7
    crc = 0x1F
    for i in range(11):
        crc = crc >> 1 ^ (0x14 if (crc ^ value >> i) & 1 else 0)
    return value | (crc ^ 0x1F) << 11


def descriptors(vendor, product, release, name, report, interval, self_powered, milliamps):
    """{(type and request, value, index): bytes} of what the device says about itself."""
    device = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0, 0, 0, 8, vendor, product, release, 0, bool(name), 0, 1)
    hid = struct.pack("<BBHBBBH", 9, 0x21, 0x0111, 0, 1, 0x22, len(report))
    config = (struct.pack("<BBHBBBBB", 9, 2, 34, 1, 1, 0, 0xC0 if self_powered else 0x80, milliamps // 2)
              + bytes((9, 4, 0, 0, 1, 3, 1, 1, 0)) + hid + struct.pack("<BBBBHB", 7, 5, 0x81, 3, 8, interval))
    result = {(0x0680, 0x0100, 0): device, (0x0680, 0x0200, 0): config,
              (0x0681, 0x2100, 0): hid, (0x0681, 0x2200, 0): report}
    if name:
        text = name.encode("utf-16-le")
        result[0x0680, 0x0300, 0] = bytes((4, 3, 9, 4))                     # English is the only language
        result[0x0680, 0x0301, 0x0409] = bytes((len(text) + 2, 3)) + text
    return result


class _Page:
    """Finds room in the page of the thread. More than one packet has to start at a multiple of four words. And an answer
    that ends with a whole packet does not end with the page: the thread adds 4 to its address, and the carry would count as one more byte."""

    def __init__(self, data):
        self.data = data

    def put(self, words, aligned, whole=False):
        for start in range(0, isa.PAGE_WORDS - len(words) + 1):
            if aligned and start % 4 and start % 4 + len(words) > 4 or whole and start + len(words) == isa.PAGE_WORDS:
                continue
            if not any(start + i in self.data for i in range(len(words))):
                self.data.update((start + i, word) for i, word in enumerate(words))
                return start
        raise UsbError("the descriptors do not fit in the page of the thread: make the name or the report shorter")


class Device:
    """Where add() put the device. For Keyboard."""

    def __init__(self, cluster, thread, unit, hz, names, reports, descriptors, words):
        self.cluster, self.thread, self.unit, self.hz = cluster, thread, unit, hz
        self.names, self.reports, self.descriptors, self.words = names, reports, descriptors, words


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0", "uio1"), attach=None, hz=60_000_000,
        vendor=0x1209, product=0x0001, release=0x0100, name="Quartet", report=REPORT_DESCRIPTOR, interval=10,
        self_powered=True, milliamps=100, constants=None):
    """Puts a keyboard on the board. pins: D+ and D-. attach: pin that feeds the 1.5 kohm resistor of D-, if any.

    1209:0001 is a number for tests. A product needs its own. constants replaces words of the page, for tests."""
    thread, = threads
    if unit not in (None, thread // 2):
        raise UsbError("thread %d works with line unit %d" % (thread, thread // 2))
    unit = thread // 2
    dp, dm = pins
    div = round(hz / BIT_RATE)
    if abs(hz / div / BIT_RATE - 1) > RATE_ERROR - 0.001:                   # what is left is for the oscillator
        raise UsbError("%d Hz / %d is too far from 1.5 Mbit/s" % (hz, div))
    if hz < HZ_MIN:
        raise UsbError("at %d Hz the answers come later than 7.5 bits" % hz)
    if len(report) > 127 or not 10 <= interval <= 255:
        raise UsbError("the report descriptor has 127 bytes at most, and the interval 10 to 255 ms")

    replies = descriptors(vendor, product, release, name, report, interval, self_powered, milliamps)
    n_requests = N_FIXED + len(replies)
    settings = {"N_REQUESTS": n_requests, "N_CONFIGURED": len(CONFIGURED)}
    program = assemble_file(HERE / "usb.s", pins={"DM": dm}, defines=settings)
    at = {key: entry["value"] for key, entry in program.names.items() if entry["kind"] != "pin"}

    base = token(0, 0)
    ctrl = (isa.CTRL_TXEN | isa.CTRL_HUNT | isa.CTRL_CRCSYNC | isa.CTRL_CRCINV | isa.CTRL_FABEN
            | 7 << isa.CTRL_RXNB_SHIFT)
    more = isa.TXC_MORE
    word = lambda pid: pid << 8 | SYNC
    initial = {"TOK0": base, "NEXT_TOK": base, "CONFIG": 0, "HALT": 0xFFFF, "PID0": word(DATA1), "PID1": word(DATA0),
               "IDLE": 125, "PROTOCOL": 1}                 # 500 ms, and not the boot protocol
    values = {
        "RX_OFF": ctrl, "RX_ON": ctrl | isa.CTRL_RXEN,
        "TXC_SYNC": 15 | TAG_SYNC | more, "TXC_WORD": 15 | TAG_CRC | more, "TXC_BYTE": 7 | TAG_CRC | more,
        "TXC_CRC": 15 | isa.TXC_CRC | more, "TXC_EOP": 3 | TAG_EOP,
        "AT_LISTEN": thread << 8 | at["listen"],
        "AT_BUF": thread << 8 | at["BUF"], "AT_STATE": thread << 8, "AT_TABLE": thread << 8 | at["TABLE"],
        "SET_REPORT": at["BAD"] | 1 << 8, "T_TURN": round(2.5e-6 * hz), "GOOD": 0x800D, "STEP": 4 - 0x800 & 0xFFFF,
        "W_ACK": word(ACK), "W_NAK": word(NAK), "W_STALL": word(STALL),
        "FLIP": word(DATA0) ^ word(DATA1), "TOK_EP1": base ^ token(0, 1),
        "FRAMES": 0, "SENT": 0, "LAST": 0, "LEDS": 0, "BAD": 0, "TAKEN": 0, "AT_TOK_BITS": 0, **(constants or {})}
    data = {at[key]: value for key, value in values.items()}
    data.update((at["INIT"] + at[key], value) for key, value in initial.items())
    data.update((i, 0) for i in range(at["N_STATE"]))
    data.update((at["BUF"] + i, 0) for i in range(16))
    data.update((at["TABLE"] + i, 0) for i in range(4 * n_requests))

    page = _Page(data)
    # First what may not end with the page
    blocks = {**replies, 0: bytes(8), 1: bytes(8)}                          # 0 and 1: the two reports
    for key, raw in sorted(blocks.items(), key=lambda item: (len(item[1]) % 8 > 0, -len(item[1]))):
        padded = raw + bytes(len(raw) % 2)
        blocks[key] = page.put(struct.unpack("<%dH" % (len(padded) // 2), padded), True, len(raw) % 8 == 0) | len(raw) << 8
    reports, answers = [blocks.pop(0), blocks.pop(1)], blocks
    data[at["AT_TOK_BITS"]] = thread << 8 | page.put([base ^ token(1 << i, 0) for i in range(7)], False)
    data[at["TAKEN"]] = data[at["SENT"]] = reports[0]

    one, two = 1 << 8, 2 << 8
    fixed = [
        ((0x01A1, 0x0100, 0), reports[0]),                                  # GET_REPORT: first, see REPORT in usb.s
        ((0x0921, 0x0200, 0), values["SET_REPORT"]),                        # its byte comes later
        ((0x01A1, 0x0200, 0), at["LEDS"] | one),
        ((0x02A1, 0, 0), at["IDLE"] | one), ((0x0A21, ANY, 0), at["set_idle"]),
        ((0x03A1, 0, 0), at["PROTOCOL"] | one),
        ((0x0B21, 0, 0), at["set_protocol"]), ((0x0B21, 1, 0), at["set_protocol"]),
        ((0x0500, ANY, 0), at["set_address"]),
        ((0x0900, 0, 0), at["set_config"]), ((0x0900, 1, 0), at["set_config"]), ((0x0880, 0, 0), at["CONFIG"] | one),
        ((0x0080, 0, 0), None), ((0x0082, 0, 0), None)]
    # Words that are always 0 and 1: the values of two keys
    keys = [key for key, _ in fixed]
    zero, set_one = (at["TABLE"] + 4 * keys.index((0x0B21, value, 0)) + 1 for value in (0, 1))
    fixed[-2:] = [((0x0080, 0, 0), (set_one if self_powered else zero) | two), ((0x0082, 0, 0), zero | two)]
    answer = {**at, "zero": zero}                                         # last: the program also has a label `zero`
    last = [(key, answer[where] | size) for key, where, size in CONFIGURED]
    assert len(fixed) == N_FIXED - len(CONFIGURED)
    for i, (key, reply) in enumerate(fixed + sorted(answers.items()) + last):
        data.update((at["TABLE"] + 4 * i + j, word) for j, word in enumerate((*key, reply)))

    board.thread(thread, program, data=data, group=group, cluster=cluster)
    pin = isa.READ_PINS.index
    board.line_unit(unit, fabric=HERE / "usb.v", group=group, cluster=cluster, ctrl=ctrl, txc=values["TXC_SYNC"], div=div, mid=div // 2,
                    sync=SYNC, psel=0xFF00 | pin(dm) << 4 | pin(dp), poly=0x80050000, seed=0xFFFF0000)
    board.pin(dp, line=(unit, 0), enable="neighbour", cluster=cluster)
    board.pin(dm, line=(unit, 2), enable="neighbour", cluster=cluster)
    if attach:
        board.pin(attach, group=group, cluster=cluster, idle=1)
    return Device(cluster, thread, unit, hz, at, reports, replies, len(program.words))


# Requests that only exist with a configuration (USB 2.0, section 9.4): key, where the answer is, bytes << 8
CONFIGURED = [
    ((0x0081, 0, 0), "zero", 2 << 8), ((0x0082, 0, 0x81), "HALT", 2 << 8), ((0x0A81, 0, 0), "zero", 1 << 8),
    ((0x0B01, 0, 0), "clear_halt", 0), ((0x0102, 0, 0x81), "clear_halt", 0), ((0x0302, 0, 0x81), "set_halt", 0)]
N_FIXED = 14 + len(CONFIGURED)


class Keyboard:
    """What the host computer does. Every wait reads the clock of the chip, so it needs no other clock."""

    KEYS = {**{chr(97 + i): (0, 4 + i) for i in range(26)}, **{chr(65 + i): (2, 4 + i) for i in range(26)},
            **{c: (0, 30 + i) for i, c in enumerate("1234567890")}, "\n": (0, 40), "\t": (0, 43), " ": (0, 44),
            "-": (0, 45), ",": (0, 54), ".": (0, 55), "!": (2, 30)}

    def __init__(self, link, device):
        self.link, self.device = link, device

    def _word(self, name):
        return isa.data_address(self.device.thread, self.device.names[name])

    def _read(self, name):
        return self.link.read_word(self.device.cluster, self._word(name))

    def _wait(self, done, timeout, what):
        start = self.link.time(self.device.cluster)
        while not done():
            if (self.link.time(self.device.cluster) - start) & 0xFFFFFFFF > timeout * self.device.hz:
                raise UsbError(what)

    def ready(self):
        """A USB host has given us a configuration."""
        return self._read("CONFIG") == 1

    def wait_ready(self, timeout=5):
        self._wait(self.ready, timeout, "no USB host has configured the keyboard")

    def send(self, report, timeout=1):
        """Sends 8 bytes: modifiers, 0 and six keys. Returns when the USB host has acknowledged them."""
        if len(report) != 8:
            raise UsbError("a report has 8 bytes")
        present = self._read("REPORT")
        taken = lambda: self._read("TAKEN") == present
        self._wait(taken, timeout, "the USB host has not taken the previous report")
        # The program can be sending the present one again, so the new one goes to the other buffer.
        first, second = self.device.reports
        present = second if present == first else first
        address = isa.data_address(self.device.thread, present & 0xFF)
        self.link.write(self.device.cluster, address, struct.unpack("<4H", bytes(report)))
        self.link.write(self.device.cluster, self._word("REPORT"), present)
        self._wait(taken, timeout, "the USB host does not take the report")

    def type(self, text, timeout=1):
        for char in text:
            modifier, key = self.KEYS[char]
            self.send(bytes((modifier, 0, key, 0, 0, 0, 0, 0)), timeout)
            self.send(bytes(8), timeout)

    def lights(self):
        """Bit 0 number lock, 1 capitals, 2 scroll lock."""
        return self._read("LEDS") & 0xFF

    def errors(self):
        """Damaged data packets since the start, and the error flags of the thread and of the line unit."""
        thread, unit = self.device.thread, self.device.unit
        err, err2 = self.link.read(self.device.cluster, isa.sys_address("ERR"), 2)
        return {"bad packets": self._read("BAD"), "thread": err >> 4 * thread & 15, "line unit": err2 >> unit & 0x15}
