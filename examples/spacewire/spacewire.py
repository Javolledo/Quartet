"""One SpaceWire link per cluster. Use one Link from each load on."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).parent
PINS = ("ui3", "ui4", "uio0", "uio1")
STATES = ("ErrorReset", "ErrorWait", "Ready", "Started", "Connecting", "Run")
CAUSES = (None, "parity", "disconnect", "escape", "credit", "fifo", "rxd")
RX, STATUS, TX = 256, 512, 768
Port = namedtuple("Port", "cluster programs")
Packet = namedtuple("Packet", "data eep")
Errors = namedtuple("Errors", "count last")


def add(board, *, cluster=0, pins=PINS, group=0, hz=60_000_000):
    """Pins in D-in, S-in, D-out, S-out order. Start automatically."""
    if hz != 60_000_000:
        raise ValueError("the clock must be 60 MHz")
    din, sin, dout, sout = pins
    programs = {}
    capture = dict.fromkeys(range(16, 144), 0)
    # TXC table indexed by the four low bits. Data takes ten bits.
    # Both packet ends include the eight bits of the next NULL.
    capture.update({0: 9, 4: 9, 8: 9, 12: 9, 7: 11, 11: 11})
    for t, name in enumerate(("capture", "receive", "transmit", "schedule")):
        programs[t] = assemble_file(HERE / (name + ".s"))
        data = (capture, {255: 11}, dict.fromkeys(range(14), 0), {})[t]
        board.thread(t, programs[t], data=data, cluster=cluster, group=group)
    read = isa.READ_PINS.index
    board.line_unit(0, cluster=cluster, group=group, fabric=HERE / "ds_rx.v", ctrl=0, div=51,
                    psel=0xff00 | read(sin) << 4 | read(din))
    board.line_unit(1, cluster=cluster, group=group, fabric=HERE / "ds_tx.v", ctrl=0, div=6, mid=1)
    for i, pin in enumerate((dout, sout)):
        board.pin(pin, line=(1, i), cluster=cluster, enable="always", idle=0)
    return Port(cluster, programs)


class Link:
    def __init__(self, link, port):
        self.link = link
        self.cluster = port.cluster
        self.written = self.read = 0
        self.partial = bytearray()
        self.done = []

    def _read(self, addr):
        return self.link.read_word(self.cluster, STATUS + addr)

    def _write(self, addr, value):
        self.link.write(self.cluster, STATUS + addr, value)

    def state(self):
        return STATES[self._read(1)]

    def errors(self):
        cause, count = self.link.read(self.cluster, STATUS + 12, 2)
        return Errors(count, CAUSES[cause])

    def clear_overrun(self):
        """Acknowledge a hardware RXD loss after reducing the peer rate."""
        if self.state() != "ErrorReset":
            raise RuntimeError("wait until the receiver has stopped")
        self.link.write(self.cluster, isa.sys_address("ERR2"), 1)

    def time_code(self, value=None, reads=1000):
        """Read the most recent time code or queue one, including both flags."""
        if value is None:
            word = self._read(9)
            return word >> 6 if word else None
        if not 0 <= value <= 255:
            raise ValueError("time code must be a byte")
        for _ in range(reads):
            if not self._read(8):
                self._write(8, value << 6 | 31)
                return
        raise TimeoutError("time code still waiting")

    def _drain(self, head):
        count = (head - self.read) & 65535
        while count:
            address = self.read & 255
            n = min(count, 256 - address)
            for word in self.link.read(self.cluster, RX + address, n):
                if word & 2:
                    if self.partial:
                        self.done.append(Packet(bytes(self.partial), word >> 1 == 3))
                        self.partial.clear()
                else:
                    self.partial.append(word >> 2)
            self.read = (self.read + n) & 65535
            count -= n
            self._write(3, self.read)

    def packets(self):
        """Return complete packets so far. Keep any unfinished prefix."""
        self._drain(self._read(2))
        result, self.done = self.done, []
        return result

    def send_packet(self, data, eep=False, reads=1000):
        """Queue a packet. Keep draining the receive ring during long sends."""
        if not data:
            raise ValueError("empty packets have no destination")
        # After either terminator the ESC parity is one. The fabric sets
        # only the first parity of a word. The high byte marks nonempty data.
        words = [0x8000 | b << 2 for b in bytes(data)] + [0x2f7 if eep else 0x2fb]
        offset = polls = 0
        while offset < len(words):
            rx, _, _, _, _, taken = self.link.read(self.cluster, STATUS + 2, 6)
            if (rx - self.read) & 65535 >= 48:
                self._drain(rx)
            space = 256 - ((self.written - taken) & 65535)
            address = self.written & 255
            n = min(space, 256 - address, len(words) - offset)
            if not n:
                polls += 1
                if polls >= reads:
                    raise TimeoutError("TX ring full after %d words" % offset)
                continue
            self.link.write(self.cluster, TX + address, words[offset:offset + n])
            offset += n
            polls = 0
            self.written = (self.written + n) & 65535
            self._write(6, self.written)
