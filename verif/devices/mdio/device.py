"""MDIO, IEEE 802.3 clauses 22 and 45: the station that asks, the PHY that answers, a receiver and a checker.

README.md has the sources. Both pins are MDC then MDIO. MDIO needs a pull-up and three-state drivers.
Every limit is in ns. "Sampled" means the level of MDIO at a rising edge of MDC.
"""
import random
from dataclasses import dataclass, field

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import Timebase, delay

PERIOD_NS, HIGH_NS, LOW_NS = 400.0, 160.0, 160.0    # MDC, 22.2.2.11. There is no longest time
SETUP_NS, HOLD_NS = 10.0, 10.0                      # MDIO from the station, around the rising edge, 22.3.4
PHY_DELAY_NS = 300.0                                # MDIO from the PHY: 0 to this after the rising edge, 22.3.4
PREAMBLE = 32                                       # ones before a frame, 22.2.4.5.2
HEADER, FRAME = 14, 32                              # bits: ST OP PHYAD REGAD, then TA (2) and data (16)
EPS = 0.002                                         # rounding of the picoseconds of the simulator


def now_ns():
    return get_sim_time("ns")


def _bits(value, count):
    return [value >> i & 1 for i in reversed(range(count))]


def _number(bits):
    return int("".join(map(str, bits)), 2)


@dataclass
class MdioFrame:
    """One frame. `phy` is PHYAD or PRTAD and `reg` is REGAD or DEVAD. Two frames are equal without `ta` and `preamble`.

    op of clause 22: 1 write, 2 read. Of clause 45: 0 address, 1 write, 2 read and increment, 3 read.
    """
    clause: int
    op: int
    phy: int
    reg: int
    data: int = 0xFFFF
    ta: str = field(default="10", compare=False)     # as sampled; a read that nobody answers has "11"
    preamble: int = field(default=PREAMBLE, compare=False)

    @property
    def is_read(self):
        return self.op == 2 if self.clause == 22 else self.op >= 2

    @property
    def answered(self):
        return self.ta[1] == "0"

    def bits(self):
        """What the station puts on MDIO after the preamble: 0, 1 or "z" (released)."""
        head = [0, int(self.clause == 22), *_bits(self.op, 2), *_bits(self.phy, 5), *_bits(self.reg, 5)]
        return head + (["z"] * 18 if self.is_read else [1, 0, *_bits(self.data, 16)])

    @classmethod
    def write(cls, phy, reg, data):
        return cls(22, 1, phy, reg, data)

    @classmethod
    def read(cls, phy, reg, data=0xFFFF):
        return cls(22, 2, phy, reg, data)

    @classmethod
    def c45_address(cls, port, dev, address):
        return cls(45, 0, port, dev, address)

    @classmethod
    def c45_write(cls, port, dev, data):
        return cls(45, 1, port, dev, data)

    @classmethod
    def c45_read_inc(cls, port, dev, data=0xFFFF):
        return cls(45, 2, port, dev, data)

    @classmethod
    def c45_read(cls, port, dev, data=0xFFFF):
        return cls(45, 3, port, dev, data)


class _Parser:
    """Sampled bits to frames. A frame starts with the first 0 after ones and has 32 bits."""

    def __init__(self):
        self.ones, self.preamble, self.got = 0, 0, []

    @property
    def clause(self):
        return 22 if self.got[1] else 45             # only when len(got) >= 2

    @property
    def is_read(self):
        """Known from the fourth bit on."""
        if len(self.got) < 4:
            return False
        op = _number(self.got[2:4])
        return op == 2 if self.clause == 22 else op >= 2

    def head(self):
        """The frame as far as its header says, when len(got) >= 14."""
        got = self.got
        return MdioFrame(self.clause, _number(got[2:4]), _number(got[4:9]), _number(got[9:14]), preamble=self.preamble)

    def bit(self, value):
        """Returns the frame that this bit completes, or None."""
        if not self.got:
            if value:
                self.ones += 1
            else:
                self.got, self.preamble, self.ones = [0], self.ones, 0
            return None
        self.got.append(value)
        if len(self.got) < FRAME:
            return None
        frame = self.head()
        frame.ta, frame.data = f"{self.got[14]}{self.got[15]}", _number(self.got[16:])
        self.got = []
        return frame


class MdioTransmitter:
    """The station side of the wires: it drives MDC, and MDIO when the bits say so.

    MDC rests low. MDIO changes `setup_ns` before the rising edge (half of the low time if None). With `hold_ns` it
    changes that long after the rising edge before, which must be shorter than the high time.
    """

    def __init__(self, mdc_pin, mdio_pin, period_ns=400.0, high_ns=None, setup_ns=None, hold_ns=None, timebase=None):
        self.mdc, self.mdio, self.time = mdc_pin, mdio_pin, timebase or Timebase()
        self.high = period_ns / 2 if high_ns is None else high_ns
        self.low = period_ns - self.high
        self.setup = self.low / 2 if setup_ns is None else setup_ns
        self.hold = hold_ns
        self.mdio.release()
        self.mdc.drive(0)

    def _put(self, bit):
        if bit == "z":
            self.mdio.release()
        else:
            self.mdio.drive(bit)

    async def send_bits(self, bits):
        """One clock for each bit. Returns what MDIO had just before each rising edge, then releases MDIO."""
        sampled = []
        for number, bit in enumerate(bits):
            await self.time.wait(self.low - self.setup)
            self._put(bit)
            await self.time.wait(self.setup)
            sampled.append(self.mdio.read())
            self.mdc.drive(1)
            high = self.high
            if self.hold is not None:
                await self.time.wait(self.hold)
                self._put(bits[number + 1] if number + 1 < len(bits) else "z")
                high -= self.hold
            await self.time.wait(high)
            self.mdc.drive(0)
        self.mdio.release()
        return sampled

    async def send(self, frame, preamble=PREAMBLE, idle=1):
        """`idle` released clocks, the preamble and the frame. Returns the frame as it was on the wire.

        After a read keep idle >= 1: the PHY may drive for 300 ns after the last rising edge.
        """
        sampled = await self.send_bits(["z"] * idle + [1] * preamble + frame.bits())
        got = sampled[-18:]
        data = _number(got[2:])
        return MdioFrame(frame.clause, frame.op, frame.phy, frame.reg, data, f"{got[0]}{got[1]}", preamble)


class MdioController(MdioTransmitter):
    """The end that asks (STA). The reads return the MdioFrame: look at .data and .answered."""

    async def write(self, phy, reg, data, **how):
        return await self.send(MdioFrame.write(phy, reg, data), **how)

    async def read(self, phy, reg, **how):
        return await self.send(MdioFrame.read(phy, reg), **how)

    async def c45_write(self, port, dev, address, data, **how):
        await self.send(MdioFrame.c45_address(port, dev, address), **how)
        return await self.send(MdioFrame.c45_write(port, dev, data), **how)

    async def c45_read(self, port, dev, address, **how):
        await self.send(MdioFrame.c45_address(port, dev, address), **how)
        return await self.send(MdioFrame.c45_read(port, dev), **how)


class MdioReceiver:
    """Listens and returns every frame, whatever its preamble, with the data as sampled."""

    def __init__(self, mdc_pin, mdio_pin):
        self.mdc, self.mdio = mdc_pin, mdio_pin
        self.parser, self.frames = _Parser(), []

    async def receive(self, timeout_ns=None):
        """The next frame, or None after timeout_ns."""
        end = None if timeout_ns is None else now_ns() + timeout_ns
        while True:
            if end is None:
                await self.mdc.rising()
            else:
                if end - now_ns() < EPS:
                    return None
                await First(self.mdc.rising(), delay(end - now_ns()))
                if end - now_ns() < EPS:
                    return None
            frame = self.parser.bit(self.mdio.read())
            if frame is not None:
                self.frames.append(frame)
                return frame

    async def run(self):
        while True:
            await self.receive()


class MdioPhy:
    """The end that answers. clause 22: `registers` is {reg: value}. Clause 45: {(dev, reg): value} for the MMDs `devices`.

    It answers only after 32 ones (after one, with `suppression`, once it has seen 32). It changes MDIO `delay_ns` after
    a rising edge, +-jitter_ns inside 0..300. A register that is not there reads 0. `frames` are the frames it obeyed
    and `ignored` pairs of reason and frame.
    """

    def __init__(self, mdc_pin, mdio_pin, address=1, registers=None, clause=22, devices=(1, 3), delay_ns=150.0,
                 jitter_ns=0.0, suppression=False, seed=2):
        self.mdc, self.mdio, self.address, self.clause = mdc_pin, mdio_pin, address, clause
        self.registers = dict(registers or {})
        self.addresses = {dev: 0 for dev in devices}     # address registers of clause 45
        self.delay_ns, self.jitter_ns, self.random = delay_ns, jitter_ns, random.Random(seed)
        self.suppression, self.synchronised = suppression, False
        self.frames, self.ignored = [], []
        self.mdio.release()

    def _key(self, dev_or_reg):
        return dev_or_reg if self.clause == 22 else (dev_or_reg, self.addresses[dev_or_reg])

    def _refusal(self, frame):
        if frame.preamble < (1 if self.suppression and self.synchronised else PREAMBLE):
            return "preamble"
        if frame.clause != self.clause:
            return "clause"
        if frame.clause == 22 and frame.op not in (1, 2):
            return "op"
        if frame.phy != self.address:
            return "address"
        if frame.clause == 45 and frame.reg not in self.addresses:
            return "device"
        return None

    async def _change(self, value):
        wait = self.delay_ns
        if self.jitter_ns:
            wait = min(max(wait + self.random.uniform(-self.jitter_ns, self.jitter_ns), 0.0), PHY_DELAY_NS)
        await delay(wait)
        if value is None:
            self.mdio.release()
        else:
            self.mdio.drive(value)

    async def run(self):
        parser, answer = _Parser(), None
        while True:
            await self.mdc.rising()
            frame = parser.bit(self.mdio.read())
            count = len(parser.got)
            if count == HEADER:
                head = parser.head()
                if head.is_read and self._refusal(head) is None:
                    answer = self.registers.get(self._key(head.reg), 0)
            if answer is not None:
                if count == 15:
                    cocotb.start_soon(self._change(0))
                elif count >= 16:
                    cocotb.start_soon(self._change(answer >> (31 - count) & 1))
                elif frame is not None:
                    cocotb.start_soon(self._change(None))
            if frame is None:
                continue
            reason = self._refusal(frame)
            if reason is None and not frame.is_read and frame.ta != "10":
                reason = "ta"
            if reason is None:
                self._obey(frame, answer)
            else:
                self.ignored.append((reason, frame))
            if frame.preamble >= PREAMBLE:
                self.synchronised = True
            answer = None

    def _obey(self, frame, answer):
        if frame.is_read:
            frame.data = answer                          # what it sent
            if frame.clause == 45 and frame.op == 2:
                self.addresses[frame.reg] = min(self.addresses[frame.reg] + 1, 0xFFFF)
        elif frame.clause == 45 and frame.op == 0:
            self.addresses[frame.reg] = frame.data
        else:
            self.registers[self._key(frame.reg)] = frame.data
        self.frames.append(frame)


class MdioChecker:
    """Listens and reports every broken rule of README.md. `preamble` is 1 if every PHY allows suppression.

    `frames` are all the frames, good or bad. Call finish() when the traffic has ended.
    """

    def __init__(self, mdc_pin, mdio_pin, report, preamble=PREAMBLE, clauses=(22, 45)):
        self.mdc, self.mdio, self.report = mdc_pin, mdio_pin, report
        self.preamble, self.clauses = preamble, clauses
        self.parser, self.frames = _Parser(), []
        self.rise = self.fall = self.change = None       # times of the last events
        self.after_read = False                          # the last bit sampled was D0 of a read
        self.phy_drivers = set()                         # who drove MDIO while the PHY sent

    def _level(self, before):
        try:
            return self.mdio.read()
        except AssertionError as error:
            self.report.add("MDIO-CONTENTION", f"two drivers fight, 22.2.4.5.7: {error}")
            return before

    def _drivers(self):
        """Numbers of the drivers that are on, if the pin knows them."""
        used = self.mdio.used
        return set() if used is None else {n for n, c in enumerate(str(used.value)[::-1]) if c != "0"}

    def _least(self, rule, since, limit, what):
        if since is not None and now_ns() - since < limit - EPS:
            self.report.add(rule, f"{what}: {now_ns() - since:.1f} ns, at least {limit:.0f}")

    async def run(self):
        clock, data = self.mdc.read(), self._level(1)
        while True:
            await First(self.mdc.change(), self.mdio.change())
            new_clock, new_data = self.mdc.read(), self._level(data)
            if new_clock != clock and new_clock:         # both wires in one instant: setup 0
                if new_data != data:
                    self._data_moved()
                self._rising(new_data)
            else:
                if new_clock != clock:
                    self._least("MDIO-HIGH", self.rise, HIGH_NS, "MDC high, 22.2.2.11")
                    self.fall = now_ns()
                if new_data != data:
                    self._data_moved()
            clock, data = new_clock, new_data

    def _phy_sends(self):
        """True if the next bit to be sampled is one that the PHY sends: TA2 and the data of a read."""
        return self.parser.is_read and len(self.parser.got) >= 15

    def _data_moved(self):
        self.change = now_ns()
        since = None if self.rise is None else now_ns() - self.rise
        if since is None:
            return
        if self._phy_sends():
            if since > PHY_DELAY_NS + EPS:
                self.report.add("MDIO-DELAY", f"the PHY moved MDIO {since:.1f} ns after MDC rose, at most 300, 22.3.4")
        elif not self.after_read:                        # there the PHY lets go, with 0 ns of least delay
            self._least("MDIO-HOLD", self.rise, HOLD_NS, "MDIO held after MDC rose, 22.3.4")

    def _rising(self, value):
        parser = self.parser
        self._least("MDIO-PERIOD", self.rise, PERIOD_NS, "MDC period, 22.2.2.11")
        self._least("MDIO-LOW", self.fall, LOW_NS, "MDC low, 22.2.2.11")
        index, reading = len(parser.got), parser.is_read
        if not (reading and index >= HEADER):
            self._least("MDIO-SETUP", self.change, SETUP_NS, "MDIO stable before MDC rose, 22.3.4")
        drivers = self._drivers()
        if reading and index == HEADER and drivers:
            self.report.add("MDIO-DRIVE", "MDIO is driven in the first turnaround bit of a read, 22.2.4.5.7")
        elif len(drivers) > 1:
            self.report.add("MDIO-DRIVE", f"{len(drivers)} drivers at a rising edge of MDC, 22.2.2.12")
        if reading and index > HEADER:
            self.phy_drivers |= drivers
        if self.after_read and drivers & self.phy_drivers:
            self.report.add("MDIO-IDLE", "the PHY still drives MDIO one clock after its last bit, 22.2.4.5.1")
        if self.after_read:
            self.phy_drivers = set()
        self.rise = now_ns()
        frame = parser.bit(value)
        self.after_read = frame is not None and frame.is_read
        if self.after_read and not frame.answered:
            self.phy_drivers = set()
        count = len(parser.got)
        if count == 1 and parser.preamble < self.preamble:
            self.report.add("MDIO-PRE", f"{parser.preamble} ones before the frame, at least {self.preamble}, 22.2.4.5.2")
        if count == 2 and parser.clause not in self.clauses:
            self.report.add("MDIO-ST", f"start of frame of clause {parser.clause}, 22.2.4.5.3 and 45.3.3")
        if count == 4 and parser.clause == 22 and parser.got[2] == parser.got[3]:
            self.report.add("MDIO-OP", f"operation {parser.got[2]}{parser.got[3]} of clause 22, 22.2.4.5.4")
        if frame is None:
            return
        self.frames.append(frame)
        if not frame.is_read and frame.ta != "10":
            self.report.add("MDIO-TA", f"turnaround {frame.ta} of a write or address, not 10, 22.2.4.5.7")
        if frame.is_read and not frame.answered and frame.data != 0xFFFF:
            self.report.add("MDIO-TA", f"data {frame.data:04x} without a 0 in the second turnaround bit, 22.2.4.5.7")

    def finish(self):
        if self.parser.got:
            self.report.add("MDIO-FRAME", f"MDC stopped after {len(self.parser.got)} of 32 bits, 22.2.4.5")
