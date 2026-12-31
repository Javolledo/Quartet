"""IEEE 1149.1 TAP subset. Pins in order TCK, TMS, TDI, TDO."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer, ValueChange


def now():
    return get_sim_time("ps") / 1000


NEXT = {
    "reset": ("idle", "reset"), "idle": ("idle", "select_dr"),
    "select_dr": ("capture_dr", "select_ir"), "select_ir": ("capture_ir", "reset"),
}
for path in ("ir", "dr"):
    for state, zero, one in [
        ("capture", "shift", "exit1"), ("shift", "shift", "exit1"),
        ("exit1", "pause", "update"), ("pause", "pause", "exit2"),
        ("exit2", "shift", "update")
    ]:
        NEXT[state + "_" + path] = (zero + "_" + path, one + "_" + path)
    NEXT["update_" + path] = ("idle", "select_dr")


@dataclass(frozen=True)
class Timing:
    period: float = 55.5
    high: float = 20
    low: float = 20
    setup: float = 8
    hold: float = 10
    output: float = 15


class Controller:
    def __init__(self, pins, time, period=100, high=None):
        self.ck, self.ms, self.di, self.do = pins
        self.time = time
        self.high = period / 2 if high is None else high
        self.low = period - self.high
        self.ck.drive(0)
        self.ms.drive(1)
        self.di.drive(0)

    async def pulse(self, tms, tdi=0, late=0, glitch=None):
        if late:
            await self.time.wait(late)
        self.ms.drive(tms)
        self.di.drive(tdi)
        await self.time.wait(self.low - late)
        bit = self.do.read()
        self.ck.drive(1)
        if glitch:
            await self.time.wait(3)
            (self.ms if glitch == "TMS" else self.di).drive(1 - (tms if glitch == "TMS" else tdi))
        await self.time.wait(self.high - (3 if glitch else 0))
        self.ck.drive(0)
        return bit

    async def reset(self):
        for level in [1] * 5 + [0]:
            await self.pulse(level)

    async def scan(self, value, width, ir=False, pause_at=None):
        """Idle to idle. Least significant bits go to the TAP nearest TDO."""
        if width < 0:
            raise ValueError(width)
        if width == 0:
            for level in ([1, 1, 0, 1, 1, 0] if ir else [1, 0, 1, 1, 0]):
                await self.pulse(level)
            return 0
        for level in ([1, 1, 0, 0] if ir else [1, 0, 0]):
            await self.pulse(level)
        out = 0
        for i in range(width):
            pause = i + 1 == pause_at and i + 1 < width
            out |= (await self.pulse(int(pause or i == width - 1), value >> i & 1)) << i
            if pause:
                for level in (0, 0, 1, 0):
                    await self.pulse(level)
        await self.pulse(1)
        await self.pulse(0)
        return out


class Tap:
    IDCODE, DATA = 1, 2

    def __init__(self, pins, time, idcode, ir_width=4, data_width=8, delay=9, disable=None):
        self.ck, self.ms, self.di, self.do = pins
        self.time, self.idcode, self.delay = time, idcode, delay
        self.disable = delay if disable is None else disable
        self.ir_width, self.data_width = ir_width, data_width
        self.state, self.ir, self.data = "reset", self.IDCODE, 0
        self.shift = 0

    async def run(self):
        self.do.release()
        while True:
            await self.ck.rising()
            state = self.state
            self.state = NEXT[state][self.ms.read()]
            if state == "capture_ir":
                self.width, self.shift = self.ir_width, 1
            elif state == "capture_dr":
                if self.ir == self.IDCODE:
                    self.width, self.shift = 32, self.idcode
                elif self.ir == self.DATA:
                    self.width, self.shift = self.data_width, self.data
                else:
                    self.width, self.shift = 1, 0
            elif state.startswith("shift"):
                self.shift = self.shift >> 1 | (self.di.read() << (self.width - 1))
            await self.ck.falling()
            if self.state == "reset":
                self.ir = self.IDCODE
            elif self.state == "update_ir":
                self.ir = self.shift
            elif self.state == "update_dr" and self.ir == self.DATA:
                self.data = self.shift
            if self.state.startswith("shift"):
                await self.time.wait(self.delay)
                self.do.drive(self.shift & 1)
            else:
                await self.time.wait(self.disable)
                self.do.release()


class Checker:
    """Reconstruct complete scans including shifts interrupted by Pause.

    Optional tdo_driven is a signal handle or callable reporting whether TDO is driven.
    """
    def __init__(self, pins, report, timing=Timing(), tdo_driven=None):
        self.pins, self.report, self.t = pins, report, timing
        self.tdo_driven = tdo_driven
        self.state, self.scans = "reset", []

    def _is_driven(self):
        if self.tdo_driven is None:
            return None
        if callable(self.tdo_driven):
            return bool(self.tdo_driven())
        return bool(int(self.tdo_driven.value))

    async def run(self):
        ck, ms, di, do = self.pins
        t, r = self.t, self.report
        rise = fall = -1e12
        changed = [-1e12, -1e12]
        inputs = [ms.read(), di.read()]
        level, last_do = ck.read(), do.read()
        has_handle = self.tdo_driven is not None and hasattr(self.tdo_driven, "value")
        last_drv = self._is_driven()
        in_shift = leaving_shift = False
        z_deadline = None
        count = incoming = outgoing = 0
        if last_drv:
            r.add("TDO-Z", "TDO driven in reset")
        while True:
            triggers = [ck.change(), ms.change(), di.change(), do.change()]
            if has_handle and not in_shift:
                triggers.append(ValueChange(self.tdo_driven))
            if z_deadline is not None:
                left = max(1, round((z_deadline - now()) * 1000))
                triggers.append(Timer(left, "ps"))
            event = await First(*triggers)
            stamp = now()
            sig = getattr(event, "signal", None)
            if z_deadline is not None and stamp >= z_deadline:
                z_deadline = None
                leaving_shift = False
                if not in_shift and self._is_driven():
                    r.add("TDO-Z", f"TDO still driven {t.output:.1f} ns after leaving Shift")
            for i, (name, p) in enumerate((("TMS", ms), ("TDI", di))):
                if inputs[i] != p.read():
                    inputs[i], changed[i] = p.read(), stamp
                    r.at_least(name + "-H", round(stamp - rise, 3), t.hold)
            just_left = False
            if level != ck.read():
                level = ck.read()
                if level:
                    leaving_shift = False
                    r.at_least("PERIOD", round(stamp - rise, 3), t.period)
                    r.at_least("LOW", round(stamp - fall, 3), t.low)
                    rise = stamp
                    for i, name in enumerate(("TMS", "TDI")):
                        r.at_least(name + "-S", round(rise - changed[i], 3), t.setup)
                    if self.state.startswith("capture"):
                        count = incoming = outgoing = 0
                    elif self.state.startswith("shift"):
                        incoming |= di.read() << count
                        outgoing |= do.read() << count
                        count += 1
                    self.state = NEXT[self.state][ms.read()]
                else:
                    r.at_least("HIGH", round(stamp - rise, 3), t.high)
                    fall = stamp
                    was_shift = in_shift
                    in_shift = self.state.startswith("shift")
                    if in_shift:
                        z_deadline = None
                        leaving_shift = False
                    elif was_shift:
                        just_left = leaving_shift = True
                        if self._is_driven():
                            z_deadline = fall + t.output + 0.001
                    elif self._is_driven():
                        r.add("TDO-Z", f"TDO driven in {self.state}")
                    if self.state.startswith("update"):
                        if self.state == "update_ir" and ((count >= 2 and (outgoing & 3) != 1)
                                                          or (count == 1 and (outgoing & 1) != 1)):
                            r.add("IR-CAP", f"Capture-IR low bits {outgoing & 3:02b}, expected 01")
                        self.scans.append((self.state[-2:], count, incoming, outgoing))
            do_now = do.read()
            if do_now != last_do or sig is do.wire:
                if in_shift:
                    r.at_most("TDO", round(stamp - fall, 3), t.output)
                elif leaving_shift:
                    if self.tdo_driven is None:
                        r.at_most("TDO-Z", round(stamp - fall, 3), t.output)
                else:
                    r.add("TDO-Z", f"TDO changed outside Shift ({self.state})")
            last_do = do_now
            if self.tdo_driven is not None:
                drv = self._is_driven()
                if not in_shift and not just_left:
                    if drv and not last_drv:
                        r.add("TDO-Z", f"TDO driven outside Shift ({self.state})")
                    elif not drv and last_drv and leaving_shift:
                        z_deadline = None
                        r.at_most("TDO-Z", round(stamp - fall, 3), t.output)
                last_drv = drv
