"""Two-wire cJTAG, Star-2 OScan1. Pins are TCKC, TMSC. Times are ns."""
import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First, ReadOnly, Timer, ValueChange


# VSC8486-11 §3.12. Index each pair by the sampled TMS bit.
NEXT = {
    "reset": ("idle", "reset"), "idle": ("idle", "select_dr"),
    "select_dr": ("capture_dr", "select_ir"), "select_ir": ("capture_ir", "reset"),
}
for path in ("ir", "dr"):
    NEXT.update({
        "capture_" + path: ("shift_" + path, "exit1_" + path),
        "shift_" + path: ("shift_" + path, "exit1_" + path),
        "exit1_" + path: ("pause_" + path, "update_" + path),
        "pause_" + path: ("pause_" + path, "exit2_" + path),
        "exit2_" + path: ("shift_" + path, "update_" + path),
        "update_" + path: ("idle", "select_dr"),
    })


class Transmitter:
    """Probe. Start high. A clock returns to high before the next call."""

    def __init__(self, pins, time, period=200, high=None):
        self.ck, self.io = pins
        self.time = time
        self.high = period / 2 if high is None else high
        self.low = period - self.high
        self.ck.drive(1)
        self.io.drive(1)

    async def escape(self, edges):
        level = self.io.read()
        self.io.drive(level)
        for _ in range(edges):
            await self.time.wait(self.low)
            level ^= 1
            self.io.drive(level)
        await self.time.wait(self.high)

    async def clock(self, value, *, advanced=False, launch=10, release=10):
        """One physical clock. None hands the wire to the target."""
        self.ck.drive(0)
        if value is not None:
            await self.time.wait(launch)
            self.io.drive(value)
            await self.time.wait(self.low - launch)
        else:
            self.io.release()
            await self.time.wait(self.low)
        sample = self.io.read()
        self.ck.drive(1)
        if advanced and value is not None:
            await self.time.wait(release)
            self.io.release()
            await self.time.wait(self.high - release)
        else:
            await self.time.wait(self.high)
        return sample

    async def activate(self, long=False):
        await self.escape(8)
        await self.clock(1)
        await self.escape(6)
        word, width = (0x4800000c, 36) if long else (0x08c, 12)
        for i in range(width):
            await self.clock(word >> i & 1, advanced=i == width - 1)
        await self.pulse(0)  # Idle also on targets that start in Test-Logic-Reset

    async def pulse(self, tms, tdi=0):
        """One logical clock, including TDO outside Shift."""
        await self.clock(1 - tdi, advanced=True)
        await self.clock(tms, advanced=True)
        return await self.clock(None)

    async def reset(self):
        for bit in (1, 1, 1, 1, 1, 0):
            await self.pulse(bit)

    async def scan(self, value, width, ir=False, pause_at=None):
        """Idle to Idle, LSB first. A zero width takes Capture straight to Exit1."""
        if width < 0:
            raise ValueError(width)
        if ir:
            await self.pulse(1)
        for bit in (1, 0, int(width == 0)):
            await self.pulse(bit)
        answer = 0
        for i in range(width):
            pause = i + 1 == pause_at and i + 1 < width
            end = int(pause or i + 1 == width)
            answer |= (await self.pulse(end, value >> i & 1)) << i
            if pause:
                for bit in (0, 0, 1, 0):
                    await self.pulse(bit)
        await self.pulse(1)
        await self.pulse(0)
        return answer


Controller = Transmitter


class Receiver:
    """Passive scan receiver. Start run() once. Read scans in wire order."""

    def __init__(self, pins, online=False):
        self.ck, self.io = pins
        self.scans = []
        self._updated = Event()
        self._next = 0
        self.edges = 0
        self.mode = "scan" if online else "off"
        self.state = "idle"
        self.phase = 0
        self.selected = online
        self.count = self.incoming = self.outgoing = 0

    async def receive(self):
        """Return the next (path, width, TDI, TDO) while run() listens."""
        while self._next == len(self.scans):
            self._updated.clear()
            await self._updated.wait()
        self._next += 1
        return self.scans[self._next - 1]

    @property
    def tdo_slot(self):
        return self.mode == "scan" and self.phase == 2

    def _error(self, rule, detail):
        pass

    def _escape(self):
        n = self.edges
        self.edges = 0
        if n < 2:
            return
        if n >= 8:
            self.mode, self.state, self.phase = "off", "reset", 0
        elif n < 4:
            self._error("ESC", f"custom escape ({n} edges) outside this profile")
        elif self.mode == "scan" and self.phase:
            self._error("ESC", f"{n} edges inside a packet")
        elif n < 6:
            self.mode = "off"
        else:
            self.mode = "activation"
            self.word = self.size = 0

    def _activation(self, bit):
        self.word |= bit << self.size
        self.size += 1
        length = 12 if self.word & 0x80 else 36
        if self.size != length:
            return
        fields = [("OAC", self.word & 15, 12), ("EC", self.word >> 4 & 15, 8 if length == 12 else 0)]
        if length == 36:
            fields.append(("GLOBAL", self.word >> 8 & 0xffffff, 9 << 19))
        fields.append(("CP", self.word >> (length - 4), 0))
        self.mode = "off"
        for name, actual, expected in fields:
            if actual != expected:
                self._error(name, f"got {actual:#x}, expected {expected:#x}")
        if all(actual == expected for _, actual, expected in fields):
            self.mode, self.phase, self.state = "scan", 0, "idle"
            self.selected = True

    def _tap(self, tdo):
        if self.state.startswith("capture"):
            self.count = self.incoming = self.outgoing = 0
        elif self.state.startswith("shift"):
            self.incoming |= self.tdi << self.count
            self.outgoing |= tdo << self.count
            self.count += 1
        self.state = NEXT[self.state][self.tms]
        if self.state.startswith("update"):
            self.scans.append((self.state[-2:], self.count, self.incoming, self.outgoing))
            self._updated.set()
            mask = 1 if self.count == 1 else 3
            if self.state == "update_ir" and self.count and self.outgoing & mask != 1:
                self._error("IR-CAP", f"IR low bits {self.outgoing & 3:02b}, expected 01")

    def _sample(self, bit):
        if self.mode == "activation":
            self._activation(bit)
        elif self.mode == "scan":
            if self.phase == 0:
                self.tdi = bit ^ 1
            elif self.phase == 1:
                self.tms = bit
            else:
                self._tap(bit)
            self.phase = (self.phase + 1) % 3

    def _triggers(self):
        return [self.ck.change(), self.io.change()]

    def _event(self, level, bit, clock_edge, data_edge):
        if clock_edge:
            if level:
                self._sample(bit)
            else:
                self._escape()
        elif level and data_edge:
            self.edges += 1

    def _read(self):
        return self.io.read()

    async def run(self):
        ck, io = self.ck.read(), self._read()
        while True:
            await First(*self._triggers())
            await ReadOnly()
            level, bit = self.ck.read(), self._read()
            self._event(level, bit, ck != level, io != bit)
            ck, io = level, bit


class Target(Receiver):
    """Single TAP. IDCODE=1, writable DATA=2, all other instructions bypass."""

    def __init__(self, pins, time, idcode=0x12345001, ir_width=4, data_width=8,
                 delay=12, disable=10, online=False):
        super().__init__(pins, online)
        if ir_width < 2 or data_width < 1:
            raise ValueError("need at least two IR bits and one data bit")
        self.time, self.delay, self.disable = time, delay, disable
        self.ir_width, self.data_width, self.idcode = ir_width, data_width, idcode
        self.ir, self.data, self.shift = 1, 0, 0
        self.pending = None
        self.io.release()

    def _tap(self, tdo):
        if self.state == "capture_ir":
            self.width, self.shift = self.ir_width, 1
        elif self.state == "capture_dr":
            self.width, self.shift = {1: (32, self.idcode), 2: (self.data_width, self.data)}.get(self.ir, (1, 0))
        elif self.state.startswith("shift"):
            self.shift = self.shift >> 1 | (self.tdi << (self.width - 1))
        super()._tap(tdo)

    async def _output(self, value):
        if value is None:
            await self.time.wait(self.disable)
            self.io.release()
        else:
            await self.time.wait(self.delay)
            self.io.drive(value)

    def _event(self, level, bit, clock_edge, data_edge):
        sampled_tdo = self.tdo_slot
        super()._event(level, bit, clock_edge, data_edge)
        if not clock_edge:
            return
        if level and sampled_tdo:
            self.pending = cocotb.start_soon(self._output(None))
        if not level:
            if self.state == "reset":
                self.ir = 1
            elif self.mode == "scan" and self.phase == 0:
                if self.state == "update_ir":
                    self.ir = self.shift
                elif self.state == "update_dr" and self.ir == 2:
                    self.data = self.shift
            if self.tdo_slot:
                value = self.shift & 1 if self.state.startswith("shift") else 1
                self.pending = cocotb.start_soon(self._output(value))

    async def run(self):
        try:
            await super().run()
        finally:
            if self.pending is not None and not self.pending.done():
                self.pending.cancel()


SOURCES = {
    "PERIOD": "TI SPRSP68D §6.13.7.2.1 #1",
    "HIGH": "TI SPRSP68D §6.13.7.2.1 #1a",
    "LOW": "TI SPRSP68D §6.13.7.2.1 #1b",
    "SETUP": "TI SPRSP68D §6.13.7.2.1 #3",
    "HOLD": "TI SPRSP68D §6.13.7.2.1 #4",
    "VALID": "TI SPRSP68D §6.13.7.2.2 #2",
    "DISABLE": "TI SPRSP68D §6.13.7.2.2 #5",
    "ESC": "US7992065B2 Tables 7, 16",
    "OAC": "MIPS §3.2",
    "EC": "MIPS §3.2, US7992065B2 Table 9",
    "GLOBAL": "US7992065B2 Table 10, MPC5777C Table 56-9",
    "CP": "MIPS §3.2",
    "ACT": "MIPS §§3.1–3.2, US7992065B2 Tables 8–10",
    "PACKET": "MIPS §3.3",
    "TURN": "MIPS §3.3",
    "IR-CAP": "VSC8486-11 §3.12.1",
}


class Checker(Receiver):
    """Observe resolved levels. Optional enables are (probe_en, target_en) handles."""

    def __init__(self, pins, report, enables=None, online=False):
        super().__init__(pins, online)
        self.report, self.enables = report, enables
        self.rise = self.fall = self.changed = -10**18
        self.output = self.advanced = self.driven = False
        self.deadline = None
        self.selection_error = self.host_held = False

    def _read(self):
        try:
            return self.io.read()
        except AssertionError as error:
            self._error("TURN", str(error))
            return 0  # keep timing checks alive after a fight

    def _error(self, rule, detail):
        if rule in ("OAC", "EC", "GLOBAL", "CP", "ESC"):
            self.selection_error = True
        self.report.add(rule, f"{SOURCES[rule]}: {detail}")

    def _limit(self, rule, elapsed, minimum, maximum=None):
        if elapsed < minimum * 1000:
            self._error(rule, f"{elapsed/1000:g} ns < {minimum} ns")
        elif maximum is not None and elapsed > maximum * 1000:
            self._error(rule, f"{elapsed/1000:g} ns > {maximum} ns")

    def _triggers(self):
        triggers = super()._triggers()
        if self.enables:
            triggers.extend(ValueChange(en) for en in self.enables)
        if self.deadline is not None:
            triggers.append(Timer(max(1, self.deadline - get_sim_time("ps")), "ps"))
        return triggers

    def _event(self, level, bit, clock_edge, data_edge):
        t = get_sim_time("ps")
        if data_edge:
            self.changed = t
            if not self.output:
                self._limit("HOLD", t - max(self.rise, self.fall), 2)
        if clock_edge:
            if level:
                self._limit("PERIOD", t - self.rise, 100)
                self._limit("LOW", t - self.fall, 40)
                self.rise = t
            else:
                self._limit("HIGH", t - self.rise, 40)
                self.fall = t
            if not self.output:
                self._limit("SETUP", t - self.changed, 7)
        super()._event(level, bit, clock_edge, data_edge)
        if clock_edge and not level:
            self.output = self.tdo_slot
            self.advanced = self.mode == "scan"

        launch = self.enables and self._ownership(t, level, clock_edge)
        if self.output and not level and (data_edge or launch):
            self._limit("VALID", t - self.fall, 6, 20)

    def _ownership(self, t, level, clock_edge):
        host, enabled = (bool(int(en.value)) for en in self.enables)
        if host and enabled:
            self._error("TURN", "both drivers on")
        elif clock_edge and level and self.advanced and (host, enabled) != (not self.output, self.output):
            self._error("TURN", f"wrong driver at {'TDO' if self.output else 'probe'} sample")
        elif enabled and not self.output:
            self._error("TURN", "target outside TDO")
        elif not level and host and self.output:
            self._error("TURN", "probe in TDO slot")
        # A normal probe slot must hand the line back to the keeper during high.
        if clock_edge and not level and self.host_held and host and self.advanced:
            self._error("TURN", "probe never released during TCKC high")
        if clock_edge and level:
            self.host_held = self.advanced and not self.output and host
        elif not host:
            self.host_held = False
        if clock_edge and level and self.output and enabled:
            self.deadline = t + 20001  # inclusive 20 ns, then one simulator step
        if self.deadline is not None:
            if t >= self.deadline:
                self._error("DISABLE", "target still on after 20 ns")
                self.deadline = None
            elif not enabled:
                self.deadline = None
        launch = enabled and not self.driven
        self.driven = enabled
        return launch

    def finish(self):
        """Call at the end of the trace, after the last high phase."""
        if self.mode == "activation":
            self._error("ACT", f"activation stopped at {self.size} bits")
        elif not self.selected and not self.selection_error:
            self._error("ACT", "no complete activation")
        elif self.mode == "scan" and self.phase:
            self._error("PACKET", f"only {self.phase} of 3 clocks")
