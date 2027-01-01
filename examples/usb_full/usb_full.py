"""USB full speed serial port (CDC-ACM): three threads and both line units of a cluster.

    device = add(board, threads=(0, 1, 2), pins=("uio0", "uio1"))     # D+, D-
    board.plan().apply(link)
    serial = Serial(link, device)
    serial.wait_ready()
    serial.write(b"hello")
    data = serial.read()
"""
import struct
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).parent
BIT_RATE = 12_000_000
HZ = 60_000_000                     # the programs count on five clocks per bit
ANY = 0xFFFF                        # value of a request that is not looked at
SYNC = 0x80
DATA0, DATA1, ACK, NAK, STALL = 0xC3, 0x4B, 0xD2, 0x5A, 0x1E
IN, OUT, SETUP = 0x69, 0xE1, 0x2D
PACKET = 64                         # bytes of the data endpoint
N_BUFFERS = 2
TAG_EOP, TAG_CRC, TAG_LONG = (bit << isa.TXC_TAG_SHIFT for bit in (1, 2, 4))      # see usb_tx.v


class UsbError(Exception):
    pass


def token(address, endpoint):
    """The 16 bits of a token after its PID: address, endpoint and CRC5."""
    value = address | endpoint << 7
    crc = 0x1F
    for i in range(11):
        crc = crc >> 1 ^ (0x14 if (crc ^ value >> i) & 1 else 0)
    return value | (crc ^ 0x1F) << 11


def descriptors(vendor, product, release, name, self_powered, milliamps):
    """{(type and request, value, index): bytes} of what the device says about itself."""
    device = struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x0200, 2, 0, 0, 8, vendor, product, release, 0, bool(name), 0, 1)
    control = (bytes((9, 4, 0, 0, 1, 2, 2, 0, 0))               # interface 0: abstract control model
               + bytes((5, 0x24, 0, 0x10, 0x01)) + bytes((5, 0x24, 1, 0, 1))
               + bytes((4, 0x24, 2, 2)) + bytes((5, 0x24, 6, 0, 1)) + bytes((7, 5, 0x82, 3, 8, 0, 255)))
    data = bytes((9, 4, 1, 0, 2, 10, 0, 0, 0)) + bytes((7, 5, 0x01, 2, PACKET, 0, 0)) + bytes((7, 5, 0x81, 2, PACKET, 0, 0))
    body = control + data
    config = struct.pack("<BBHBBBBB", 9, 2, 9 + len(body), 2, 1, 0, 0xC0 if self_powered else 0x80, milliamps // 2) + body
    result = {(0x0680, 0x0100, 0): device, (0x0680, 0x0200, 0): config}
    if name:
        text = name.encode("utf-16-le")
        result[0x0680, 0x0300, 0] = bytes((4, 3, 9, 4))                     # English is the only language
        result[0x0680, 0x0301, 0x0409] = bytes((len(text) + 2, 3)) + text
    return result


# Requests with an answer in memory, name of the word and bytes, or with an answer in code, label and 0
FIXED = [
    ((0x0500, ANY, 0), "set_address", 0), ((0x0900, 0, 0), "set_config", 0), ((0x0900, 1, 0), "set_config", 0),
    ((0x0880, 0, 0), "CONFIG", 1), ((0x0080, 0, 0), "POWER", 2), ((0x0082, 0, 0), "ZERO", 2), ((0x0082, 0, 0x80), "ZERO", 2),
    ((0x2021, 0, 0), "set_coding", 0), ((0x21A1, 0, 0), "CODING", 7), ((0x2221, ANY, 0), "set_lines", 0)]
# Only with a configuration: USB 2.0, section 9.4
CONFIGURED = [
    ((0x0081, 0, 0), "ZERO", 2), ((0x0081, 0, 1), "ZERO", 2), ((0x0A81, 0, 0), "ZERO", 1), ((0x0A81, 0, 1), "ZERO", 1),
    ((0x0B01, 0, 0), "ready", 0), ((0x0B01, 0, 1), "ready", 0),
    ((0x0082, 0, 0x81), "HALT_IN1", 2), ((0x0082, 0, 0x01), "HALT_OUT1", 2), ((0x0082, 0, 0x82), "HALT_IN2", 2),
    ((0x0102, 0, 0x81), "clear_in1", 0), ((0x0102, 0, 0x01), "clear_out1", 0), ((0x0102, 0, 0x82), "clear_in2", 0),
    ((0x0302, 0, 0x81), "halt_in1", 0), ((0x0302, 0, 0x01), "halt_out1", 0), ((0x0302, 0, 0x82), "halt_in2", 0)]


class Device:
    """Where add() put the device. For Serial."""

    def __init__(self, cluster, threads, hz, names, descriptors, words, data_words):
        self.cluster, self.threads, self.hz, self.names = cluster, threads, hz, names
        self.descriptors, self.words, self.data_words = descriptors, words, data_words


def _values(program):
    return {key: entry["value"] for key, entry in program.names.items() if entry["kind"] != "pin"}


def add(board, *, cluster=0, threads=(0, 1, 2), unit=None, group=0, pins=("uio0", "uio1"), attach=None, hz=HZ,
        vendor=0x1209, product=0x0001, release=0x0100, name="Quartet", self_powered=True, milliamps=100, constants=None):
    """Puts a serial port on the board. pins: D+ and D-. attach: pin that feeds the 1.5 kohm resistor of D+, if any.

    threads: receiver, answers, control. The control thread is the partner of the receiver, and the other one is of the
    other pair. Both line units are in use. 1209:0001 is a number for tests. A product needs its own.
    constants: {(thread, name): word} replaces words of the pages, for tests."""
    receiver, answers, control = threads[0], threads[2], threads[1]
    if control != receiver ^ 1 or answers != receiver ^ 2:
        raise UsbError("threads has to be (t, t ^ 1, t ^ 2)")
    if unit not in (None, receiver // 2):
        raise UsbError("thread %d receives with line unit %d" % (receiver, receiver // 2))
    unit = receiver // 2
    if hz != HZ:
        raise UsbError("full speed needs a clock of 60 MHz")
    dp, dm = pins
    replies = descriptors(vendor, product, release, name, self_powered, milliamps)
    sizes = {"N_REQUESTS": len(FIXED) + len(CONFIGURED) + len(replies), "N_CONFIGURED": len(CONFIGURED)}
    programs = {"receive": assemble_file(HERE / "receive.s", pins={"DP": dp, "DM": dm}),
                "answer": assemble_file(HERE / "answer.s"),
                "control": assemble_file(HERE / "control.s", defines=sizes)}
    at = {key: _values(program) for key, program in programs.items()}
    r, a, c = at["receive"], at["answer"], at["control"]
    word = lambda pid: pid << 8 | SYNC
    base, more = token(0, 0), isa.TXC_MORE
    none = 0xFFFF
    given = constants or {}

    page = {i: 0 for i in range(r["INIT"])}
    values = {
        "W_ACK": word(ACK), "W_IN": word(IN), "W_OUT": word(OUT), "W_SETUP": word(SETUP), "W_DATA0": word(DATA0),
        "W_DATA1": word(DATA1), "W_NAK": word(NAK), "FLIP": word(DATA0) ^ word(DATA1), "GOOD": 0x800D, "GOOD_LONG": 0x001A,
        "OUT1_AT": receiver << 8 | r["OUT_BUF"], "TXC_SYNC": 15 | more,
        "AT_CONTROL": receiver << 8 | r["CONTROL_BUF"],
        **{job: answers << 8 | a[label]
           for job, label in (("J_END", "end"), ("J_ACKED", "acked"), ("J_ARM", "arm"), ("J_SETUP", "setup"))}}
    page.update((r[key], value) for key, value in values.items())
    initial = {"TOK0": base, "TOK1": none, "TOK2": none, "IN0_FIRST": word(NAK), "OUT0_HAND": word(NAK),
               "IN1_FIRST": word(NAK), "IN2_FIRST": word(NAK), "IN1_STOP": 0, "IN1_PID": word(DATA0), "OUT1_HAND": word(ACK),
               "OUT1_ROOM": N_BUFFERS, "OUT1_PID": word(DATA0)}
    page.update((r["INIT"] + r[key], value) for key, value in initial.items())
    pages = {"receive": page}

    values = {"RECEIVER": receiver << 8, "GOOD": 0x800D, "GOOD_LONG": 0x001A, "TXC_SYNC": 15 | more,
              "TXC_WORD": 15 | TAG_CRC | more, "TXC_BYTE": 7 | TAG_CRC | more, "TXC_CRC": 15 | isa.TXC_CRC | more,
              "TXC_EOP": 2 | TAG_EOP, "TXC_LONG": 15 | TAG_LONG | more, "W_NAK": word(NAK), "FLIP": word(DATA0) ^ word(DATA1),
              "T_DATA": 4096}
    pages["answer"] = {a[key]: value for key, value in values.items()}

    page = {i: 0 for i in range(c["RECEIVER"])}
    values = {"RECEIVER": receiver << 8, "REQUEST": receiver << 8 | r["CONTROL_BUF"], "W_ACK": word(ACK), "W_NAK": word(NAK), "W_STALL": word(STALL),
              "W_DATA0": word(DATA0), "W_DATA1": word(DATA1), "FLIP": word(DATA0) ^ word(DATA1), "TOK_ZERO": base,
              "TOK_EP1": base ^ token(0, 1), "TOK_EP2": base ^ token(0, 2), "TOK_NONE": none}
    page.update((c[key], value) for key, value in values.items())
    page.update((c["TOK_BITS"] + i, base ^ token(1 << i, 0)) for i in range(7))
    page.update((c["CODING"] + i, value) for i, value in enumerate((115200 & 0xFFFF, 115200 >> 16, 0, 8)))
    free = c["TABLE"] + 4 * sizes["N_REQUESTS"]
    c["ZERO"], c["POWER"] = free, free + 1
    page.update({free: 0, free + 1: int(self_powered)})
    free += 2
    fixed = [(key, c[where] | size << 8) for key, where, size in FIXED]
    for key, raw in replies.items():
        padded = raw + bytes(len(raw) % 2)
        if free + len(padded) // 2 > isa.PAGE_WORDS:
            raise UsbError("the descriptors do not fit in the page of the thread: make the name shorter")
        page.update((free + i, value) for i, value in enumerate(struct.unpack("<%dH" % (len(padded) // 2), padded)))
        fixed.append((key, free | len(raw) << 8))
        free += len(padded) // 2
    fixed += [(key, c[where] | size << 8) for key, where, size in CONFIGURED]
    for i, (key, reply) in enumerate(fixed):
        page.update((c["TABLE"] + 4 * i + j, value) for j, value in enumerate((*key, reply)))
    pages["control"] = page

    for (program, key), value in given.items():
        pages[program][at[program][key]] = value
    for key, thread in (("receive", receiver), ("answer", answers), ("control", control)):
        board.thread(thread, programs[key], data=pages[key], group=group, cluster=cluster)
    pin = isa.READ_PINS.index
    crc = {"poly": 0x80050000, "seed": 0xFFFF0000}
    board.line_unit(unit, fabric=HERE / "usb_rx.v", group=group, cluster=cluster, div=HZ // BIT_RATE, mid=2, **crc,
                    ctrl=isa.CTRL_RXEN | isa.CTRL_FABEN | 15 << isa.CTRL_RXNB_SHIFT,
                    psel=pin("LUX.LINE3") << 12 | pin("ZERO") << 8 | pin(dm) << 4 | pin(dp))
    board.line_unit(unit ^ 1, fabric=HERE / "usb_tx.v", group=group, cluster=cluster, div=HZ // BIT_RATE, mid=1, **crc,
                    ctrl=isa.CTRL_TXEN | isa.CTRL_HUNT | isa.CTRL_CRCSYNC | isa.CTRL_CRCINV | isa.CTRL_FABEN,
                    txc=15 | more, psel=0xFFF0 | pin("LUX.LINE3"))
    board.pin(dp, line=(unit ^ 1, 0), enable="neighbour", cluster=cluster)
    board.pin(dm, line=(unit ^ 1, 2), enable="neighbour", cluster=cluster)
    if attach:
        board.pin(attach, group=group, cluster=cluster, idle=1)
    return Device(cluster, {"receive": receiver, "answer": answers, "control": control}, hz, at, replies,
                  {key: len(program.words) for key, program in programs.items()},
                  {key: len(page) for key, page in pages.items()})


class Serial:
    """What the host computer does. Every wait reads the clock of the chip, so it needs no other clock."""

    def __init__(self, link, device):
        self.link, self.device = link, device

    def _at(self, program, name, offset=0):
        return isa.data_address(self.device.threads[program], self.device.names[program][name] + offset)

    def _read(self, program, name):
        return self.link.read_word(self.device.cluster, self._at(program, name))

    def _write(self, program, name, value):
        self.link.write(self.device.cluster, self._at(program, name), value)

    def _time(self):
        """32 bits. 65,536 clocks too much if the low half wraps between both words."""
        low, high = self.link.read(self.device.cluster, isa.sys_address("TIMEL"), 2)
        return high << 16 | low

    def _wait(self, done, timeout, what):
        start = self._time()
        while not done():
            clocks = self._time() - start & 0xFFFFFFFF
            if timeout * self.device.hz < clocks < 1 << 31:                 # above, the start had the 65,536 too much
                raise UsbError(what)

    def ready(self):
        """A USB host has given us a configuration."""
        return self._read("control", "CONFIG") == 1

    def wait_ready(self, timeout=5):
        self._wait(self.ready, timeout, "no USB host has configured the serial port")

    def write(self, data, timeout=1):
        """Returns when the last packet is in a buffer. An empty packet ends data that fills its last packet."""
        packets = [data[i:i + PACKET] for i in range(0, len(data) + 1, PACKET)]
        filled = self._read("receive", "IN_WR")
        for packet in packets:
            room = lambda: filled - self._read("receive", "IN_RD") & 0xFFFF < N_BUFFERS
            self._wait(room, timeout, "the USB host does not take the data")
            start = filled % N_BUFFERS * (self.device.names["answer"]["BUF_MASK"] + 1)
            padded = bytes(packet) + bytes(len(packet) % 2)
            if packet:
                words = struct.unpack("<%dH" % (len(padded) // 2), padded)
                self.link.write(self.device.cluster, self._at("answer", "IN_BUF", start), words)
            self.link.write(self.device.cluster, self._at("answer", "IN_BUF", start + self.device.names["answer"]["BUF_MASK"]),
                            len(packet))
            filled = filled + 1 & 0xFFFF
            self._write("receive", "IN_WR", filled)

    def flush(self, timeout=1):
        """Returns when the USB host has acknowledged everything."""
        done = lambda: self._read("receive", "IN_WR") == self._read("receive", "IN_RD")
        self._wait(done, timeout, "the USB host does not take the data")

    def read_packet(self):
        """The oldest packet of the USB host, or None."""
        written, read = self.link.read(self.device.cluster, self._at("receive", "OUT_WR"), 2)
        if written == read:
            return None
        names = self.device.names["receive"]
        start = self._at("receive", "OUT_BUF", read % N_BUFFERS * (names["BUF_MASK"] + 1))
        end, stat = self.link.read(self.device.cluster, start + names["OUT_END"], 2)
        length = 2 * (end - start) - 4 + ((stat >> 12) + 1) // 8            # without the CRC. A stretched bit makes 1 or 9
        data = b""
        if length:
            data = self.link.read(self.device.cluster, start, (length + 1) // 2)
            data = struct.pack("<%dH" % len(data), *data)[:length]
        self._write("receive", "OUT_RD", read + 1 & 0xFFFF)
        return data

    def read(self):
        """What has arrived, perhaps nothing."""
        parts = []
        while (packet := self.read_packet()) is not None:
            parts.append(packet)
        return b"".join(parts)

    def coding(self):
        """(bit/s, stop bits code, parity code, data bits) that the USB host asks for."""
        words = self.link.read(self.device.cluster, self._at("control", "CODING"), 4)
        return struct.unpack("<IBBB", struct.pack("<4H", *words)[:7])

    def lines(self):
        """Bit 0: DTR, a program has the port open. Bit 1: RTS."""
        return self._read("control", "LINES") & 3

    def errors(self):
        """Damaged data packets since the start, and the error flags of the threads and of the line units."""
        err, err2 = self.link.read(self.device.cluster, isa.sys_address("ERR"), 2)
        threads = sum(err & 15 << 4 * thread for thread in self.device.threads.values())
        return {"bad packets": self._read("receive", "BAD"), "threads": threads, "line units": err2 & 0x3F}
