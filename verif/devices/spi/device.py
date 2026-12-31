"""Four-wire SPI. Pins in order /CS, SCK, MOSI, MISO."""
from dataclasses import dataclass

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer, ValueChange


def now():
    return get_sim_time("ps") / 1000


@dataclass(frozen=True)
class Timing:
    cycle: float
    lead: float
    lag: float
    idle: float
    setup: float
    hold: float
    output: float
    earliest: float
    disable: float
    duty: float = 0
    fast_cycle: float | None = None
    read_idle: float | None = None


LIS3DH = Timing(100, 5, 20, 0, 5, 15, 50, 5, 50)
W25Q64 = Timing(20, 3, 3, 50, 2, 3, 6, 1.5, 7, .45, 1000 / 133, 10)


@dataclass(frozen=True)
class Format:
    mode: int = 3
    width: int = 8
    lsb: bool = False

    def __post_init__(self):
        if self.mode not in range(4) or not 4 <= self.width <= 32:
            raise ValueError(self)

    @property
    def idle(self):
        return self.mode >> 1

    @property
    def phase(self):
        return self.mode & 1

    def index(self, i):
        return i if self.lsb else self.width - 1 - i


class Controller:
    def __init__(self, pins, time, fmt=Format(), period=120, lead=60, lag=30, idle=60, high=None):
        self.cs, self.ck, self.si, self.so = pins
        self.time, self.fmt = time, fmt
        self.lead, self.lag, self.idle = lead, lag, idle
        high = period / 2 if high is None else high
        self.pulse = [period - high, high]
        self.cs.drive(1)
        self.ck.drive(fmt.idle)
        self.si.drive(0)

    async def transfer(self, words, truncate=0):
        """One selection. truncate drops trailing clocks for fault injection."""
        f = self.fmt
        bits = [word >> f.index(i) & 1 for word in words for i in range(f.width)]
        await self.time.wait(self.idle)
        self.cs.drive(0)
        if not f.phase and bits:
            self.si.drive(bits[0])
        await self.time.wait(self.lead)
        received = []
        word = 0
        for n in range(len(bits) - truncate):
            self.ck.drive(1 - f.idle)
            if f.phase:
                self.si.drive(bits[n])
            else:
                word |= self.so.read() << f.index(n % f.width)
            await self.time.wait(self.pulse[1 - f.idle])
            self.ck.drive(f.idle)
            if f.phase:
                word |= self.so.read() << f.index(n % f.width)
            elif n + 1 < len(bits):
                self.si.drive(bits[n + 1])
            if (n + 1) % f.width == 0:
                received.append(word)
                word = 0
            if n + 1 < len(bits) - truncate:
                await self.time.wait(self.pulse[f.idle])
        await self.time.wait(self.lag)
        self.cs.drive(1)
        await self.time.wait(1)
        return received


class Target:
    """By default returns the preceding word, with a configurable initial word."""
    def __init__(self, pins, time, fmt=Format(), delay=10, disable=2, initial=0):
        self.cs, self.ck, self.si, self.so = pins
        self.time, self.fmt = time, fmt
        self.delay, self.disable, self.initial = delay, disable, initial
        self.transactions = []

    def next_word(self, words):
        return words[-1] if words else self.initial

    def finish(self, words):
        pass

    def cleanup(self):
        pass

    async def output(self, out, index):
        # The input shifter keeps running even if MISO misses its deadline.
        await self.time.wait(self.delay)
        if not self.cs.read():
            if out is None:
                self.so.release()
            else:
                self.so.drive(out >> index & 1)

    async def run(self):
        f = self.fmt
        pending = None
        try:
            while True:
                if self.cs.read():
                    await self.cs.falling()
                words = []
                n = word = 0
                out = self.next_word(words)
                launch = not f.phase
                while True:
                    if launch:
                        if pending and not pending.done():
                            pending.cancel()
                        pending = cocotb.start_soon(self.output(out, f.index(n)))
                    await First(self.ck.change(), self.cs.rising())
                    if self.cs.read():
                        break
                    launch = (self.ck.read() != f.idle) == f.phase
                    if not launch:
                        word |= self.si.read() << f.index(n)
                        n += 1
                        if n == f.width:
                            words.append(word)
                            n = word = 0
                            out = self.next_word(words)
                if pending and not pending.done():
                    pending.cancel()
                self.transactions.append(words)
                if not n:
                    self.finish(words)
                if self.cs.read():
                    await First(self.time.wait(self.disable), self.cs.falling())
                    if self.cs.read():
                        self.so.release()
        finally:
            if pending and not pending.done():
                pending.cancel()
            self.cleanup()


class Sensor(Target):
    def __init__(self, pins, time, **kw):
        super().__init__(pins, time, **kw)
        self.reg = bytearray(64)
        self.reg[0x0f] = 0x33
        self.reg[0x20] = 7

    def next_word(self, words):
        if not words:
            return None
        cmd = words[0]
        address = (cmd + (len(words) - 1 if cmd & 64 else 0)) & 63
        if cmd & 128:
            return self.reg[address]
        if len(words) > 1:
            prev = (address - int(bool(cmd & 64))) & 63
            if prev != 15:
                self.reg[prev] = words[-1]
        return None


class Flash(Target):
    def __init__(self, pins, time, program_ns=400_000, erase_ns=45_000_000, **kw):
        kw.setdefault("delay", 4)
        super().__init__(pins, time, **kw)
        self.mem = bytearray([255]) * (1 << 23)
        self.duration = {2: program_ns, 0x20: erase_ns}
        self.busy = self.wel = False
        self.ignored_read = False
        self._commit = None

    def cleanup(self):
        if self._commit and not self._commit.done():
            self._commit.cancel()

    def next_word(self, words):
        if not words:
            self.ignored_read = False
            return None
        op = words[0]
        if len(words) == 1 and op in (3, 0x0b):
            # Finishing a program during the address must not revive an ignored read.
            self.ignored_read = self.busy
        if op == 5:
            return int(self.busy) | (self.wel << 1)
        if self.busy or self.ignored_read:
            return None
        if op == 0x9f and len(words) <= 3:
            return [0xef, 0x40, 0x17][len(words) - 1]
        if op in (3, 0x0b):
            # Fast Read gives the array eight more clocks before the first byte.
            header = 5 if op == 0x0b else 4
            if len(words) < header:
                return None
            addr = int.from_bytes(words[1:4], 'big')
            return self.mem[(addr + len(words) - header) % len(self.mem)]
        return None

    def finish(self, words):
        if not words or self.busy:
            return
        if words in ([6], [4]):
            self.wel = words == [6]
        elif self.wel and ((words[0] == 2 and len(words) >= 5) or
                           (words[0] == 0x20 and len(words) == 4)):
            self.busy = True
            self._commit = cocotb.start_soon(self.commit(words))

    async def commit(self, words):
        await self.time.wait(self.duration[words[0]])
        addr = int.from_bytes(words[1:4], 'big') % len(self.mem)
        if words[0] == 2:
            page = {(addr + i) % 256: b for i, b in enumerate(words[4:])}
            for offset, value in page.items():
                self.mem[(addr & ~255) + offset] &= value
        else:
            start = addr & ~4095
            self.mem[start:start + 4096] = b'\xff' * 4096
        self.busy = self.wel = False


class Checker:
    """Optional so_driven is a signal handle or callable reporting whether MISO is driven."""
    def __init__(self, pins, report, fmt=Format(), timing=LIS3DH, so_driven=None):
        self.pins, self.report, self.fmt, self.t = pins, report, fmt, timing
        self.so_driven = so_driven
        self.transactions = []

    def _is_driven(self):
        if self.so_driven is None:
            return None
        if callable(self.so_driven):
            return bool(self.so_driven())
        return bool(int(self.so_driven.value))

    async def run(self):
        cs, ck, si, so = self.pins
        f, t, r = self.fmt, self.t, self.report
        end = sample = data = -1e12
        idle_limit = t.idle
        last_si, last_so, ck_level = si.read(), so.read(), ck.read()
        has_handle = self.so_driven is not None and hasattr(self.so_driven, "value")
        last_drv = self._is_driven()
        selected = False
        z_deadline = None
        edges = [None, None]
        if cs.read() and last_drv:
            r.add("SO-Z", "MISO driven while deselected")
        while True:
            triggers = [cs.change(), ck.change(), si.change(), so.change()]
            if has_handle and not selected:
                triggers.append(ValueChange(self.so_driven))
            if z_deadline is not None:
                left = max(1, round((z_deadline - now()) * 1000))
                triggers.append(Timer(left, "ps"))
            event = await First(*triggers)
            stamp = now()
            sig = getattr(event, "signal", None)
            if z_deadline is not None and stamp >= z_deadline:
                z_deadline = None
                if not selected and self._is_driven():
                    r.add("SO-Z", f"MISO still driven {t.disable:.1f} ns after deselection")
            # Compare actual levels too, since MOSI/MISO and clock edges may coincide.
            si_now = si.read()
            if si_now != last_si or sig is si.wire:
                data = stamp
                r.at_least("SI-H", round(stamp - sample, 3), t.hold)
            last_si = si_now

            cs_now = cs.read()
            ck_now = ck.read()
            was_selected = selected
            if not cs_now and not selected:
                selected = True
                z_deadline = None
                start = launch = stamp
                last = None
                shortest = min_pulse = float("inf")
                edges = [None, None]
                bits, pair, words = 0, [0, 0], []
                r.at_least("IDLE", round(start - end, 3), idle_limit)
                level = ck_level
                if level != f.idle:
                    r.add("CPOL", "clock not idle on select")

            if selected and ck_now != level:
                level = ck_now
                if last is None and not t.fast_cycle:
                    r.at_least("LEAD", round(stamp - start, 3), t.lead)
                if t.fast_cycle and level and edges[1] is None:
                    r.at_least("LEAD", round(stamp - start, 3), t.lead)
                if last is not None:
                    min_pulse = min(min_pulse, round(stamp - last, 3))
                if edges[level] is not None:
                    shortest = min(shortest, round(stamp - edges[level], 3))
                edges[level] = last = stamp
                if (level != f.idle) == f.phase:
                    launch = stamp
                else:
                    sample = stamp
                    r.at_least("SI-S", round(stamp - data, 3), t.setup)
                    for i, p in enumerate((si, so)):
                        pair[i] |= p.read() << f.index(bits)
                    bits += 1
                    if bits == f.width:
                        words.append(tuple(pair))
                        bits, pair = 0, [0, 0]

            if cs_now and selected:
                end = stamp
                selected = False
                if last is not None:
                    ref = edges[1] if t.fast_cycle and edges[1] is not None else last
                    r.at_least("LAG", round(end - ref, 3), t.lag)
                if bits or level != f.idle:
                    r.add("WORD", "incomplete transfer")
                op = words[0][0] if words else None
                limit = t.cycle if op == 3 or not t.fast_cycle else t.fast_cycle
                r.at_least("PERIOD", shortest, limit)
                if t.duty:
                    r.at_least("DUTY", min_pulse, round(limit * t.duty, 4))
                idle_limit = t.read_idle if t.read_idle and op in (3, 5, 0x0b, 0x9f) else t.idle
                self.transactions.append(words)
                if self._is_driven():
                    z_deadline = end + t.disable + 0.001

            ck_level = ck_now
            so_now = so.read()
            if so_now != last_so or sig is so.wire:
                if selected:
                    delta = round(stamp - launch, 3)
                    r.at_most("SO-V", delta, t.output)
                    if launch != start:
                        r.at_least("SO-H", delta, t.earliest)
                elif end >= 0 and self.so_driven is None:
                    r.at_most("SO-Z", round(stamp - end, 3), t.disable)
            last_so = so_now

            if self.so_driven is not None:
                drv = self._is_driven()
                if not selected and not was_selected:
                    if drv and not last_drv:
                        r.add("SO-Z", "MISO driven while deselected")
                    elif not drv and last_drv and end >= 0:
                        z_deadline = None
                        # A callable may first reveal an on-time release at the
                        # deadline probe. Only a signal gives the actual edge time.
                        if has_handle:
                            r.at_most("SO-Z", round(stamp - end, 3), t.disable)
                last_drv = drv
