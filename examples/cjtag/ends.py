"""The other end of the two wires, written from the descriptions of IEEE 1149.7 that verif/draw/real/cjtag/LOG.md names, not from the chip."""
import random
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from common import delay

sys.path.append(str(Path(__file__).resolve().parent.parent / "jtag_target"))
from soft_tap import SoftTap                                            # noqa: E402

CODE = [0, 0, 1, 1, 0, 0, 0, 1]                 # OAC and EC as they travel
PERIOD, LEVEL, SETUP, HOLD = 55.5, 20, 8, 10    # ns. No free document has those of cJTAG: these are the JTAG ones of verif/devices


def now():
    return get_sim_time("ps") / 1000


class Device:
    """A device with one TAP. It drives TDO from `output` ns after the falling edge until `release` ns after the rising one,
    or, with late=True, after the next falling one. In Shift only, or always. It also measures what the controller does."""

    def __init__(self, tckc, tmsc, report, time, soft, *, output=15, release=5, late=False, always=False):
        self.ck, self.io, self.report, self.time, self.soft = tckc, tmsc, report, time, soft
        self.output, self.release, self.late, self.always = output, release, late, always
        self.mode, self.bits, self.phase = "offline", [], 0
        self.escapes, self.codes, self.packets = [], [], []     # [edges], [bits], [(state, TDI, TMS, TDO or None)]
        self.scans, self._scan = [], []                         # (dr or ir, bits in, bits out), at each Update

    number = None                               # of this device on the wire

    def _drives(self):
        """Somebody else drives TMSC."""
        return bool(int(self.io.used.value) & ~(1 << self.number))

    async def fights(self):
        """Both ends drive TMSC at the same time, even if the level is the same."""
        while True:
            await self.io.used.value_change
            used = int(self.io.used.value)
            if used & (used - 1):
                self.report.add("FIGHT", f"drivers {used:b}")

    async def run(self):
        level, rose, fell, moved, edges, bit = self.io.read(), None, None, -1e9, 0, None
        ck = self.ck.read()
        while True:
            await First(self.ck.change(), self.io.change())
            t, new_ck, new = now(), self.ck.read(), self.io.read()
            mine = bool(int(self.io.used.value) >> self.number & 1)
            if new != level:
                level = new
                if ck and new_ck:
                    edges += 1
                    if edges == 1 and self._drives() and not mine:
                        self.report.at_least("HOLD", t - rose, HOLD)
                if not mine and self._drives():
                    moved = t
            if new_ck == ck:
                continue
            ck = new_ck
            if ck:
                if rose is not None:
                    self.report.at_least("PERIOD", t - rose, PERIOD)
                    self.report.at_least("LOW", t - fell, LEVEL)
                rose, edges = t, 0
                if not (self.mode == "packet" and self.phase == 2):
                    self.report.at_least("SETUP", t - moved, SETUP)
                self._rise(level, bit)
                if bit is not None and not self.late:
                    self._later(self.release, self.io.release)
            else:
                if rose is not None:
                    self.report.at_least("HIGH", t - rose, LEVEL)
                fell = t
                if bit is not None and self.late:
                    self._later(self.release, self.io.release)
                bit = None
                if edges >= 4:
                    self._escape(edges)
                elif edges > 1:
                    self.report.add("ESCAPE", f"{edges} edges of TMSC while TCKC is high mean nothing")
                if self.mode == "packet" and self.phase == 2:
                    bit = self.soft.out
                    if bit is None and self.always:
                        bit = 1
                    if bit is not None:
                        self._later(self.output, lambda b=bit: self.io.drive(b))

    def _later(self, ns, action):
        async def wait():
            await self.time.wait(ns)
            action()
        cocotb.start_soon(wait())

    def _escape(self, edges):
        self.escapes.append(edges)
        self.mode, self.bits = "code" if edges in (6, 7) else "offline", []
        if edges >= 8:
            self.soft.reset()

    def _rise(self, level, tdo):
        if self.mode == "code":
            self.bits.append(level)
            if len(self.bits) == 12:
                self.codes.append(self.bits)
                self.mode, self.phase = ("packet" if self.bits == CODE + [0] * 4 else "offline"), 0
                if self.mode == "offline":
                    self.report.add("CODE", f"{self.bits}")
        elif self.mode == "packet":
            if self.phase == 0:
                self.tdi = 1 - level
            elif self.phase == 1:
                self.tms = level
            else:
                state = self.soft.rise(self.tms, self.tdi)
                self.soft.fall()
                self.packets.append((state, self.tdi, self.tms, tdo))
                if state.startswith("shift"):
                    self._scan.append((self.tdi, tdo))
                if self.soft.state.startswith("update"):
                    self.scans.append((self.soft.state[-2:], [a for a, _ in self._scan], [b for _, b in self._scan]))
                    self._scan = []
            self.phase = (self.phase + 1) % 3


class Controller:
    """A controller that knows what the device has to answer. hand: ns from the falling edge until it drives TMSC again after
    TDO. window: (set-up, hold) in ns, and outside of it TMSC has the wrong level."""

    def __init__(self, tckc, tmsc, time, soft, period, *, high=None, hand=1, window=None, seed=1):
        self.ck, self.io, self.time, self.soft = tckc, tmsc, time, soft
        self.high = period / 2 if high is None else high
        self.low, self.hand, self.window, self.random = period - self.high, hand, window, random.Random(seed)
        self.trace, self.level = [], 1
        self.ck.drive(0)
        self._put(1)

    def _put(self, level):
        self.level = level
        self.io.drive(level)

    async def plain(self, level, after=0.0):
        """One clock of TCKC that the device samples. after: ns since the falling edge until TMSC moves."""
        await self.time.wait(after or 0.1)
        if self.window is None:
            self._put(level)
            await self.time.wait(self.low - (after or 0.1))
            self.ck.drive(1)
            await self.time.wait(self.high)
        else:
            setup, hold = self.window
            self._put(1 - level)
            await self.time.wait(self.low - (after or 0.1) - setup)
            self._put(level)
            await self.time.wait(setup)
            self.ck.drive(1)
            await self.time.wait(hold)
            self._put(1 - level)
            await self.time.wait(self.high - hold)
        self.ck.drive(0)

    async def escape(self, edges, spacing=None, end=None):
        """end: level of TMSC after the last edge."""
        end = self.level if end is None else end
        await self.time.wait(0.1)
        self._put(end ^ edges & 1)
        await self.time.wait(self.low - 0.1)
        self.ck.drive(1)
        for _ in range(edges):
            await self.time.wait(self.high if spacing is None else spacing)
            self._put(1 - self.level)
        await self.time.wait(self.high)
        self.ck.drive(0)

    async def code(self, value=0x08C, count=12):
        for i in range(count):
            await self.plain(value >> i & 1)

    async def activate(self, ones=24, reset=8):
        if reset:
            await self.escape(reset, end=0)
            self.soft.reset()
        for i in range(ones):
            await self.plain(1)
        if ones:
            await self.plain(0)
        await self.escape(6, end=0)
        await self.code()

    async def packet(self, tms, tdi=0):
        """Returns TDO, or None if nobody drove it. Both have to be as in the software TAP."""
        expected, state = self.soft.out, self.soft.state
        self.trace.append((state, tms, tdi))
        await self.plain(1 - tdi, after=self.hand if self.trace else 0)
        await self.plain(tms)
        self.io.release()
        await self.time.wait(self.low - 0.5)
        used, bit = int(self.io.used.value), self.io.read()
        await self.time.wait(0.5)
        self.ck.drive(1)
        await self.time.wait(self.high)
        late = int(self.io.used.value)
        self.ck.drive(0)
        where = f"packet {len(self.trace)}, {state}, {self.soft.selected}: {self.trace[-40:]}"
        assert bool(used) == (expected is not None), f"TMSC driven in TDO: {bool(used)}. {where}"
        assert not late, f"TMSC is still driven when TCKC falls. {where}"
        assert expected is None or self.soft.seen(bit), f"TDO is {bit}. {where}"
        self.soft.rise(tms, tdi)
        self.soft.fall()
        return bit if expected is not None else None

    async def plain_free(self):
        """A clock in which the controller does not drive TMSC."""
        await self.time.wait(self.low)
        self.ck.drive(1)
        await self.time.wait(self.high)
        self.ck.drive(0)

    async def packet_raw(self, tms, tdi=0):
        """Without the software TAP."""
        await self.plain(1 - tdi, after=self.hand)
        await self.plain(tms)
        self.io.release()
        await self.time.wait(self.low - 0.5)
        bit = self.io.read()
        await self.time.wait(0.5)
        self.ck.drive(1)
        await self.time.wait(self.high)
        self.ck.drive(0)
        return bit

    async def reset(self):
        for tms in (1, 1, 1, 1, 1, 0):
            await self.packet(tms)

    async def scan(self, value, width, ir=False, idle=0):
        out = 0
        for tms in (1, 1, 0, 0) if ir else (1, 0, 0):
            await self.packet(tms)
        for i in range(width):
            out |= await self.packet(int(i == width - 1), value >> i & 1) << i
        for tms in (1, 0) + (0,) * idle:
            await self.packet(tms)
        return out


def soft_tap(tap):
    """The software TAP with the registers of a Tap of cjtag.py. A mailbox is not in it."""
    soft = SoftTap(tap.ir_width, tap.idcode, tap.codes.get("IDCODE"),
                   {name: (r.code, r.width) for name, r in tap.registers.items() if name != tap.mailbox},
                   keep=[name for name, r in tap.registers.items() if r.keep])
    for name, register in tap.registers.items():
        soft.value[name] = register.value
    soft.updates = []
    return soft
