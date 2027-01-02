"""Protocols with a code on one wire: DSI lighting, Qi wireless power, SAE J1850 VPW, T55xx RFID tags, SWIM of STM8,
SDQ batteries, garage door remotes (EV1527, PT2262) and PJDL.

Most of them are tables for pulse_out.s and pulse_in.s of examples/pulse_family, and the computer makes the code. A
program of its own is only where the chip has to answer on the wire. The SDQ host is examples/onewire as it is. For
each protocol there is an add_ function, which puts one end on the board, and a class, which is its computer's side."""
import math
import sys
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
sys.path.extend(str(HERE.parent / name) for name in ("pulse_family", "onewire"))

import onewire                          # noqa: E402  examples/onewire
import pulse_family as pf               # noqa: E402  examples/pulse_family

HZ = 60_000_000


def _program(name, **pins):
    return assemble((HERE / name).read_text(), str(HERE / name), pins=pins)


def _run(page, done, thread, seconds=2):
    """Gives the order to the thread and waits until its counter `done` moves. False if it does not."""
    before = page._get(done)
    page._order([thread])
    since = page._now()
    while page._get(done) == before:
        if (page._now() - since & 0xFFFF) * 65536 > seconds * page.port.hz:
            return False
    return True


def _either_receiver(board, pin, low, high, end, *, thread=0, cluster=0, group=0, hz=HZ):
    """pf.add_length_receiver for a line that may rest at either level."""
    low, high = (pf._classes(known, end, True, hz) for known in (low, high))
    page = isa.data_address(thread)
    data = {3: 0, 4: page + pf.TABLES, 5: page + pf.TABLES + len(low), **pf._tables(low, high, hz)}
    return pf._add_receiver(board, {"LINE": pin}, data, thread, cluster, group, hz, None, pf.SLOT_WORDS)


# -- DSI (Tridonic): Manchester, a start bit, 8 bits of level, 4 stop bits -------------------------------------------
DSI_RATE = 1_200                        # bit/s. The decoder of sigrok has half bits of 833 us: it reads rate=600


def add_dsi_controller(board, pin="uio0", *, rate=DSI_RATE, **where):
    """pin: high drives the bus away from its rest. A 1 is a high half and then a low one, the start bit is low, high."""
    half = 5e5 / rate
    zero, one = [(0, half), (1, half)], [(1, half), (0, half)]
    return pf.add_sender(board, pin, zero, one, idle=0, **where), half


class DsiController(pf.Sender):
    def set_level(self, level, times=1):
        """level: 0 (off) to 255."""
        half, = self.settings
        self.wait()
        self.prepare(pf._msb(level, 8), head=[(0, half), (1, half)], tail=[(0, 8 * half)], repeat=times)
        self.start()


def add_dsi_lamp(board, pin="uio1", *, rate=DSI_RATE, **where):
    half = 5e5 / rate

    def runs(level):
        return [(0.6 * half, 1.5 * half, level), (1.5 * half, 2.4 * half, 2 * level)]
    return pf.add_length_receiver(board, pin, runs("0"), runs("1"), 3 * half, idle=0, **where)


class DsiLamp(pf.Receiver):
    def read(self):
        """The levels that have arrived whole."""
        return self._keep([self._level(halves) for halves in self.messages()])

    @staticmethod
    def _level(halves):
        halves = "0" + halves                               # the first half of the start bit looks like the rest
        halves += "0" * (len(halves) % 2)
        pairs = [halves[i:i + 2] for i in range(0, len(halves), 2)]
        if len(pairs) != 9 or pairs[0] != "01" or not set(pairs) <= {"01", "10"}:
            return None
        return int("".join(pair[0] for pair in pairs[1:]), 2)


# -- Qi: packets of the power receiver, bi-phase at 2 kbit/s ---------------------------------------------------------
QI_HALF = 250                           # us
QI_LONGEST = 625                        # us. No level of a packet is longer than a bit: there the message ends
QI_PREAMBLE = 8                         # halves: a charger wants four ones before the start bit (Qi 1.2.3, 5.2.2.4)
QiPacket = namedtuple("QiPacket", "header message")


def qi_size(header):
    """Bytes of message after each header."""
    for first, count, base, step in ((0xE0, 20, 0xE0, 4), (0x80, 8, 0x80, 8), (0x20, 2, 0x20, 16), (0, 1, 0, 32)):
        if header >= first:
            return count + (header - base) // step


def _xor(data):
    total = 0
    for byte in data:
        total ^= byte
    return total


def add_qi_phone(board, pin="uio0", **where):
    """The power receiver, which talks. pin: the gate of the modulator."""
    return pf.add_sender(board, pin, [(0, QI_HALF / 2)] * 2, [(1, QI_HALF / 2)] * 2, idle=0, **where)


class QiPhone(pf.Sender):
    def send(self, header, message, preamble=12):
        """One packet, with its checksum. header: the type, which also says how long the message is."""
        if len(message) != qi_size(header):
            raise ValueError("header 0x%02x has %d bytes of message" % (header, qi_size(header)))
        if not 11 <= preamble <= 25:
            raise ValueError("a preamble has 11 to 25 ones")
        packet = bytes((header, *message))
        bits = "1" * preamble + "".join("0%s%d1" % (pf._lsb(byte, 8), 1 - bin(byte).count("1") % 2)
                                        for byte in packet + bytes((_xor(packet),)))
        halves, level = "", 0
        for bit in bits:                                    # a change before each bit, and one inside a 1
            first = level ^ 1
            level = first ^ int(bit)
            halves += "%d%d" % (first, level)
        self.wait()
        self.prepare(halves + "0", gap=2_000)               # the modulator off: an edge only if the bytes are odd
        self.start()


def add_qi_charger(board, pin="uio1", **where):
    """The power transmitter, which listens. pin: the output of its demodulator."""
    def runs(level):
        return [(150, 375, level), (375, QI_LONGEST, 2 * level)]
    return _either_receiver(board, pin, runs("0"), runs("1"), QI_LONGEST, **where)


class QiCharger(pf.Receiver):
    def read(self):
        """The packets whose bytes have good parity and checksum and the length of their header."""
        return self._keep([self._packet(halves) for halves in self.messages()])

    @staticmethod
    def _packet(halves):
        # inside a bit the level stays only in a 0. The first such place behind enough ones is the start bit of the
        # header: before the preamble the demodulator gives anything
        start = next((i for i in range(QI_PREAMBLE, len(halves) - 1)
                      if halves[i - QI_PREAMBLE:i + 1] in "01" * QI_PREAMBLE and halves[i] == halves[i + 1]), None)
        if start is None:
            return None
        # the packet ends at the edge in the middle of the last stop bit (Qi 1.3, 2.4.5). The half behind it can go on
        # into the rest, and then it is not here, or last up to two halves before the modulator is switched off
        count, behind = divmod(len(halves) - start + 1, 22)
        if behind > 2:
            return None
        halves = (halves + str(int(halves[-1]) ^ 1))[:start + 22 * count]
        bits = ""
        for at in range(start, len(halves), 2):
            if halves[at] == halves[at - 1]:
                return None
            bits += "0" if halves[at] == halves[at + 1] else "1"
        data = []
        for at in range(0, len(bits), 11):
            byte = bits[at:at + 11]
            if byte[0] != "0" or byte[10] != "1" or not byte[1:10].count("1") % 2:
                return None
            data.append(int(byte[1:9][::-1], 2))
        if _xor(data) or len(data) != qi_size(data[0]) + 2:
            return None
        return QiPacket(data[0], bytes(data[1:-1]))


# -- SAE J1850 VPW, 10.4 kbit/s --------------------------------------------------------------------------------------
J1850_SHORT, J1850_LONG, J1850_SOF, J1850_IFS, J1850_MARGIN = 64, 128, 200, 300, 16         # us
J1850_LONGEST = 12                      # bytes of a frame, with the CRC (SAE J1850, 9.2.2)
J1850Port = namedtuple("J1850Port", "cluster thread ear hz")


def j1850_crc(data):
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ (0x1D if crc & 0x80 else 0)) & 0xFF
    return crc ^ 0xFF


def add_j1850(board, pin="uio0", *, threads=(0, 1), cluster=0, group=0, hz=HZ):
    """A node that sends and receives. pin drives the bus high or releases it; a resistor pulls the bus down. With a
    transceiver its two pins would be one here."""
    sender, listener = threads
    clocks = pf._clocks
    times = [J1850_SOF, J1850_IFS, J1850_MARGIN, J1850_SHORT - J1850_MARGIN, J1850_LONG - J1850_MARGIN,
             J1850_LONG, J1850_SHORT]                       # a passive 0 is short, an active 0 long
    board.thread(sender, _program("vpw_out.s", BUS=pin), data={0: 0, 1: 0, **{3 + i: clocks(us, hz)
                 for i, us in enumerate(times)}}, group=group, cluster=cluster)
    passive = [(34, 96, "0"), (96, 163, "1")]
    active = [(34, 96, "1"), (96, 163, "0"), (163, 239, "11")]            # "11": the start of frame
    ear = pf.add_length_receiver(board, pin, passive, active, 170, idle=0, thread=listener, cluster=cluster,
                                 group=group, hz=hz)
    board.pin(pin, enable="thread", idle="z", shared=True, group=group, cluster=cluster)
    return J1850Port(cluster, sender, ear, hz)


class J1850:
    def __init__(self, link, port):
        self.port = port
        self.out = pf._Page(link, port)
        self.ear = pf.Receiver(link, port.ear)
        self.bad = 0

    def send(self, frame):
        """frame: header and data, up to 11 bytes; the CRC is added. Returns when it has left, with the number of times
        that another node won the bus before."""
        frame = bytes(frame)
        if not 1 <= len(frame) < J1850_LONGEST:
            raise ValueError("a frame has 1 to 11 bytes before its CRC")
        bits = "".join(pf._msb(byte, 8) for byte in frame + bytes((j1850_crc(frame),)))
        lost = self.out._get(1)
        self.out._put(16, [int(bits[i:i + 16].ljust(16, "0"), 2) for i in range(0, len(bits), 16)])
        self.out._put(2, len(bits))
        if not _run(self.out, 0, self.port.thread):
            raise TimeoutError("the bus is never quiet, or another node always wins")
        return self.out._get(1) - lost & 0xFFFF

    def read(self):
        """The frames on the bus with a good CRC, without it. The own ones too."""
        found = []
        for bits in self.ear.messages():
            data = bytes(int(bits[i:i + 8], 2) for i in range(2, len(bits) - 7, 8))
            whole = bits[:2] == "11" and len(bits) % 8 == 2 and 2 <= len(data) <= J1850_LONGEST
            if not whole or j1850_crc(data[:-1]) != data[-1]:
                self.bad += 1
            else:
                found.append(data[:-1])
        self.bad += self.ear.bad
        self.ear.bad = 0
        return found


# -- T55xx (e5550, T5557, ATA5577): the downlink of a 125 kHz RFID tag -----------------------------------------------
TC = 8                                  # us, a period of the field
T55_ZERO, T55_ONE, T55_GAP, T55_START_GAP = 24, 56, 15, 25                                  # in Tc
T55Command = namedtuple("T55Command", "page block data lock password")                       # block None: reset


def add_t55xx_writer(board, coil="uio2", *, envelope="uio0", unit=1, cluster=0, group=0, hz=HZ, **where):
    """coil: 125 kHz for the driver of the antenna, stopped in the gaps. envelope: a uio pin of the chip's own, high
    while the field is on. Takes line unit `unit` for the carrier."""
    zero, one = ([(1, cycles * TC), (0, T55_GAP * TC)] for cycles in (T55_ZERO, T55_ONE))
    port = pf.add_sender(board, envelope, zero, one, idle=1, cluster=cluster, group=group, hz=hz, **where)
    pf.add_carrier(board, envelope, coil, 125, unit=unit, group=group, cluster=cluster, hz=hz)
    return port


class T55xxWriter(pf.Sender):
    def write(self, block, data, *, page=0, lock=0, password=None):
        """A word of 32 bits into a block, 0 to 7."""
        secret = "" if password is None else pf._msb(password, 32)
        self._command("1%d%s%d%s%s" % (page, secret, lock, pf._msb(data, 32), pf._msb(block, 3)))

    def reset(self):
        self._command("00")

    def _command(self, bits):
        self.wait()
        self.prepare(bits, head=[(1, 2 * TC), (0, T55_START_GAP * TC)], tail=[(1, 100 * TC)], gap=5_500)
        self.start()


def add_t55xx_tag(board, coil="uio1", *, thread=0, cluster=0, group=0, hz=HZ):
    """The chip as the tag. coil: the field as a logic signal. The line unit of the thread finds the gaps."""
    unit = thread // 2
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "envelope.v", ctrl=0x80, div=round(hz / 1e6),
                    psel=isa.READ_PINS.index(coil) | 0xFFF0)
    late = 11                           # us that the envelope falls after the field
    high = [(15 * TC, 34 * TC + late, "0"), (47 * TC, 66 * TC + late, "1")]
    low = [(7 * TC - late, 52 * TC, "")]                    # the ends of the times and the field 2 % off
    return pf.add_length_receiver(board, "LU.LINE3", low, high, 70 * TC + late, idle=1, thread=thread,
                                  cluster=cluster, group=group, hz=hz)


class T55xxTag(pf.Receiver):
    def slots(self):
        """Without those that have no bit: a field that was off is no command, whatever the times said."""
        return [(mark, bits) for mark, bits in super().slots() if bits]

    def read(self):
        """The commands that have arrived."""
        return self._keep([self._command(bits) for bits in self.messages()])

    @staticmethod
    def _command(bits):
        if bits == "00":
            return T55Command(0, None, None, 0, None)
        if len(bits) not in (38, 70) or bits[0] != "1":
            return None
        password = int(bits[2:34], 2) if len(bits) == 70 else None
        rest = bits[-36:]
        return T55Command(int(bits[1]), int(rest[33:], 2), int(rest[1:33], 2), int(rest[0]), password)


# -- SWIM (STM8, UM0470), low speed ----------------------------------------------------------------------------------
SwimPort = namedtuple("SwimPort", "cluster thread hz")
SWIM_SRST, SWIM_ROTF, SWIM_WOTF = 0, 1, 2
SWIM_TRIES = 20_000                     # frames repeated in one order, 0.8 s: a device can be busy for milliseconds


class SwimError(Exception):
    pass


def _add_swim(board, pin, name, thread, cluster, group, hz):
    clocks = pf._clocks
    low0, low1, bit = clocks(2.0, hz), clocks(0.2, hz), clocks(2.75, hz)
    words = [low0, low1, bit - low0, bit - low1, clocks(1.0, hz), clocks(2.2, hz), clocks(400, hz),
             clocks(40, hz), clocks(500, hz), clocks(16, hz), clocks(6.95, hz), SWIM_TRIES]
    data = {**{i: 0 for i in range(6)}, **dict(enumerate(words, 7))}
    board.thread(thread, _program(name, SWIM=pin), data=data, group=group, cluster=cluster)
    board.pin(pin, enable="opendrain", idle="z", shared=True, group=group, cluster=cluster)
    return SwimPort(cluster, thread, hz)


def add_swim(board, pin="uio0", *, thread=0, cluster=0, group=0, hz=HZ):
    """The programmer. pin: the SWIM wire of the STM8, with a pull-up."""
    if hz < HZ:
        raise ValueError("a bit of 0.2 us needs the clock of 60 MHz")
    return _add_swim(board, pin, "swim.s", thread, cluster, group, hz)


def add_swim_device(board, pin="uio0", *, thread=1, cluster=0, group=0, hz=HZ):
    """The chip as a device with 128 bytes of memory."""
    if hz < HZ:
        raise ValueError("a bit of 0.2 us needs the clock of 60 MHz")
    return _add_swim(board, pin, "swim_device.s", thread, cluster, group, hz)


def _swim_frame(value, bits):
    """Header 0, the bits and their parity, from the highest place down, and how many."""
    return [(value << 1 | bin(value).count("1") % 2) << (14 - bits), bits + 2]


class Swim(pf._Page):
    def _go(self, kind, frames=(), reads=0):
        self._put(2, [kind, len(frames), reads])
        if frames:
            self._put(32, [word for frame in frames for word in frame])
        if not _run(self, 0, self.port.thread):
            raise SwimError("the thread does not end: is it running?")
        status = self._get(1)
        if status:
            raise SwimError(["", "not acknowledged", "no answer", "parity"][status])

    def enter(self):
        """The activation and the entry sequence. Returns the length of the synchronization frame in us."""
        self._go(1)
        return self._get(5) * 1e6 / self.port.hz

    def communication_reset(self):
        self._go(2)
        return self._get(5) * 1e6 / self.port.hz

    def system_reset(self):
        self._go(0, [_swim_frame(SWIM_SRST, 3)])

    def _command(self, command, count, address):
        return [_swim_frame(command, 3)] + [_swim_frame(byte, 8)
                                            for byte in (count, *address.to_bytes(3, "big"))]

    def write(self, address, data):
        """WOTF."""
        data = bytes(data)
        for at in range(0, len(data), 11):                  # 16 frames at a time
            part = data[at:at + 11]
            self._go(0, self._command(SWIM_WOTF, len(part), address + at)
                     + [_swim_frame(byte, 8) for byte in part])

    def read(self, address, count):
        """ROTF: `count` bytes, 1 to 128."""
        if not 1 <= count <= 128:
            raise ValueError("1 to 128 bytes at a time")
        self._go(0, self._command(SWIM_ROTF, count, address), reads=count)
        return bytes(word >> 1 & 0xFF for word in self.link.read(self.port.cluster, self.page + 64, count))


class SwimDevice(pf._Page):
    def load(self, data, address=0):
        self._put(64 + address, list(data))

    def dump(self, count, address=0):
        return bytes(word & 0xFF for word in self._get(64 + address, count))


# -- SDQ of TI batteries (bq2022A, bq26100) --------------------------------------------------------------------------
def add_sdq_host(board, pin="uio0", **where):
    """The times of SDQ at this speed are those of 1-Wire: the program is examples/onewire as it is."""
    return onewire.add(board, pins=(pin,), **where)


class SdqHost(onewire.OneWire):
    def read_memory(self, address, count, rom=None, tries=3):
        """Read Memory (F0h). Unlike a 1-Wire memory, the device sends a CRC of command and address before the data, and
        one of the data behind the last byte of its memory. A wrong one: everything again, from the reset on."""
        end = address + count
        if not 0 <= address < end <= SDQ_BYTES:
            raise ValueError("the memory has %d bytes" % SDQ_BYTES)
        command = bytes((onewire.READ_MEMORY, address, 0))
        for _ in range(tries):
            got = self.command(command, 1 + count + (end == SDQ_BYTES), rom=rom)
            if not onewire.crc8(command + got[:1]) and (end < SDQ_BYTES or not onewire.crc8(got[1:])):
                return got[1:1 + count]
        raise onewire.CrcError("read memory: " + got.hex())


SDQ_BYTES = 128
SdqPort = namedtuple("SdqPort", "cluster thread hz")


def add_sdq_battery(board, pin="uio0", *, thread=1, cluster=0, group=0, hz=HZ):
    times = [pf._clocks(us, hz) for us in (30, 55, 150, 30, 120)]
    board.thread(thread, _program("sdq_battery.s", BUS=pin), data={**dict(enumerate(times)), 5: 0}, group=group,
                 cluster=cluster)
    board.pin(pin, enable="opendrain", idle="z", shared=True, group=group, cluster=cluster)
    return SdqPort(cluster, thread, hz)


class SdqBattery(pf._Page):
    def load(self, data, address=0):
        """The memory that the host reads, up to 128 bytes."""
        self._put(64 + address, list(data))

    def asked(self):
        """(commands answered, the four bytes of the last one)."""
        return self._get(5), bytes(word & 0xFF for word in self._get(8, 4))


# -- garage doors and other remotes with a fixed code: EV1527, PT2262 ------------------------------------------------
RC_UNIT = 350                           # us
RcCode = namedtuple("RcCode", "address buttons trits")
TRITS = {"0": "00", "1": "11", "F": "01"}


def add_garage_remote(board, pin="uio0", *, unit_us=RC_UNIT, **where):
    """pin: the data input of the 315 or 433 MHz transmitter."""
    zero, one = [(1, unit_us), (0, 3 * unit_us)], [(1, 3 * unit_us), (0, unit_us)]
    return pf.add_sender(board, pin, zero, one, idle=0, **where), unit_us


class GarageRemote(pf.Sender):
    def press(self, address, buttons, times=4):
        """EV1527: an address of 20 bits and 4 buttons."""
        self._frame(pf._lsb(address, 20) + pf._lsb(buttons, 4), times, "head")

    def press_pt2262(self, code, times=4):
        """PT2262: 12 pins, each "0", "1" or "F" (left open)."""
        if len(code) != 12 or not set(code) <= set(TRITS):
            raise ValueError('12 of "0", "1", "F"')
        self._frame("".join(TRITS[pin] for pin in code), times, "tail")

    def _frame(self, bits, times, place):
        """The synchronization comes before the code of an EV1527 and behind that of a PT2262."""
        unit, = self.settings
        self.wait()
        self.prepare(bits, repeat=times, **{place: [(1, unit), (0, 31 * unit)]})
        self.start()


def add_garage_receiver(board, pin="uio1", *, unit_us=RC_UNIT, **where):
    """pin: the data output of the radio receiver. unit_us: that of the remote, within 30 %."""
    high = [(0.5 * unit_us, 2 * unit_us, "0"), (2 * unit_us, 4.5 * unit_us, "1")]
    low = [(0.5 * unit_us, 4.5 * unit_us, "")]
    return pf.add_length_receiver(board, pin, low, high, 8 * unit_us, idle=0, **where)


class GarageReceiver(pf.Receiver):
    synchronized = False                # the message before ended with the pulse of a synchronization

    def read(self):
        """Every code that has arrived whole. trits is None if it is not one of a PT2262. A remote repeats its code:
        open the door only when two in a row are equal."""
        found = []
        for mark, bits in self.slots():
            before, self.synchronized = self.synchronized, not mark and len(bits) in (1, 25) and bits[-1] == "0"
            if mark or bits != "0":                         # only that pulse: the preamble of an EV1527
                found.append(None if mark else self._code(bits, before))
        return self._keep(found)

    @staticmethod
    def _code(bits, synchronized):
        # with the pulse behind the code, or whole behind one: the last frame of an EV1527 has nothing after it
        if not (len(bits) == 25 and bits[24] == "0" or len(bits) == 24 and synchronized):
            return None
        pairs = {pair: trit for trit, pair in TRITS.items()}
        trits = [pairs.get(bits[i:i + 2]) for i in range(0, 24, 2)]
        return RcCode(int(bits[:20][::-1], 2), int(bits[20:24][::-1], 2),
                      None if None in trits else "".join(trits))


# -- PJDL v5, the data link of PJON ----------------------------------------------------------------------------------
# us of a data bit and of a pad, and how much shorter and longer the pad, and the nine bits behind it, can be
PJDL_MODES = {1: (44, 110, 5, 17), 2: (40, 92, 4, 16), 4: (26, 65, 3, 10)}
PjdlPort = namedtuple("PjdlPort", "cluster thread hz")


def add_pjdl_sender(board, pin="uio0", *, mode=1, **where):
    """The table sends a unit of time high or low: the longest one that a data bit and a pad are whole numbers of."""
    bit, pad, *_ = PJDL_MODES[mode]
    unit = math.gcd(bit, pad)
    steps = [[(level, unit / 2)] * 2 for level in (0, 1)]
    return pf.add_sender(board, pin, *steps, idle=0, **where), unit, bit // unit, pad // unit


class PjdlSender(pf.Sender):
    def send(self, data):
        """One frame: three pads to start, then the bytes, each behind its pad. Up to 23 bytes."""
        unit, bit, pad = self.settings
        sync = "1" * pad + "0" * bit
        stream = 3 * sync + "".join(sync + "".join(one * bit for one in pf._lsb(byte, 8)) for byte in data)
        self.wait()
        self.prepare(stream, tail=[(0, unit)], gap=1_000)
        self.start()


def add_pjdl_receiver(board, pin="uio1", *, mode=1, thread=0, cluster=0, group=0, hz=HZ):
    if hz < 6_000_000:                  # from a byte to the next pad there are 76 clocks of work in half a bit
        raise ValueError("the receiver of PJDL needs a chip clock of 6 MHz or more")
    bit, pad, less, more = PJDL_MODES[mode]
    # behind a 1 the pad is measured from where the last bit should end: both errors add up. 10: that of a busy bit
    times = [pf._clocks(us, hz) for us in (pad - 2 * less - 2, bit / 2, bit, 200, pad + 2 * more + 2, 11 * bit,
                                           more + bit / 4 + 10)]
    board.thread(thread, _program("pjdl_in.s", LINE=pin), data={0: 0, 1: 0, 2: 0, **dict(enumerate(times, 3))},
                 group=group, cluster=cluster)
    return PjdlPort(cluster, thread, hz)


class PjdlReceiver(pf._Page):
    def __init__(self, link, port):
        super().__init__(link, port)
        self.tail, self.bytes, self.bad = self._get(1), bytearray(), 0

    def read(self):
        """The frames that have ended. self.bad counts those without bytes or with a wrong pad."""
        found = []
        while self.tail != self._get(0):
            word = self._get(128 + self.tail % 128)
            self.tail = self.tail + 1 & 0xFFFF
            self._put(1, self.tail)
            if word < 0x100:
                self.bytes.append(word)
                continue
            if word == 0x100 and self.bytes:
                found.append(bytes(self.bytes))
            else:
                self.bad += 1
            self.bytes = bytearray()
        return found
