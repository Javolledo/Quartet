"""Random sessions of the SWD host. PLAN.md has the requirements (S1 to S31) that the bins belong to.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/swd"""
from collections import Counter
import os
from pathlib import Path
import sys

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange

from bench import Chip
from common import Timebase, delay
from devices.swd.device import Checker, Target
from quartet.asm import assemble
from quartet.board import Board
from reference import FAULT, OK, READOK, STICKYERR, WAIT, Port, host_clocks, parity

sys.path.append(str(Path(__file__).resolve().parents[1]))
from planted import clear_memory, cut, driver, raises, sessions     # noqa: E402

PLANTS = {
    "no_data_after_fault": ("swd.s", "        tsti  r0, FLAG_OVERRUN\n        bz    idle8\n", "        jmp   idle8\n"),
    "turn_of_3_is_2": ("swd.s", "        andi  r1, 3\n", "        andi  r1, 1\n"),
    "parity_not_told": ("swd.s", "        st    r4, [11]\n", ""),
    "resend_forgets": (None, None, None),               # the target gives the value before the last one
}
swd = driver("swd", PLANTS)
RTL = os.getenv("CHIP") == "rtl"
DPIDR, IDR = 0x2BA01477, 0x24770011
KNOWN = set(os.getenv("KNOWN", "").split())             # faults that wait for their correction: counted, and the session goes on
known = Counter()

HOWS = ("connect", "connect with switch", "reset and DPIDR")
ACKS = {"OK": OK, "WAIT": WAIT, "FAULT": FAULT, "000": 0, "011": 3, "101": 5, "110": 6, "111": 7}
RATES = {"2": 2, "3": 3, "4": 4, "5-16": (5, 16), "17-300": (17, 300)}
EVENTS = ["none", "wait", "fault", "bad read parity", "bad write parity", "bit of the data", "garbled ack", "reserved ack", "request"]
REQUESTS = [f"{p} {d} {a:x}" for p in ("DP", "AP") for d in ("read", "write") for a in (0, 4, 8, 12)]

TRANSFER = sessions.Group("swd.transfer", {
    "request": REQUESTS, "ack": ACKS, "turnaround": [1, 2, 3, 4], "overrun": [False, True], "port": ["DP", "AP"],
    "read": [True, False], "event": EVENTS, "rate": RATES, "turn": sessions.TURN,
    "data": ["zeros", "ones", "one bit", "random", "none"]},
    crosses=[("ack", "port", "read"), ("ack", "turnaround", "read"), ("ack", "overrun", "read"), ("rate", "turn", "read"),
             ("data", "read"), ("turnaround", "rate"), ("event", "port", "read")])
NEXT = sessions.Group("swd.next", {"before": list(ACKS) + ["bad parity"], "read": [True, False], "port": ["DP", "AP"]},
                      crosses=[("before", "port", "read")])
WAITS = sessions.Group("swd.waits", {"in_row": [1, 2, 3, (4, 12)], "after": ["retry", "abort", "give up"], "read": [True, False]},
                       crosses=[("in_row", "after")])
RECOVER = sessions.Group("swd.recover", {
    "from": ["start", "silent", "ack", "work", "unplugged", "thread stopped"], "how": ["connect", "connect with switch", "reset and DPIDR"],
    "overrun": [False, True]}, crosses=[("from", "how"), ("how", "overrun")])
START = sessions.Group("swd.start", {"target": ["JTAG", "SWD"], "switch": [True, False], "dirty": [True, False]},
                       crosses=[("target", "switch"), ("switch", "dirty")])
UNPLUG = sessions.Group("swd.unplug", {"line": ["low", "high"], "when": ["idle", "in a transfer"], "call": ["transfer", "connect"]},
                        crosses=[("line", "when"), ("line", "call")])
CUT = sessions.Group("swd.cut", {"what": ["call", "thread"], "read": [True, False], "told": [True, False]}, crosses=[("what", "read")])
STOP = sessions.Group("swd.gap", {"length": {"none": (0, 99), "short": (100, 20_000), "long": (20_001, 2e6)}})
SETTINGS = sessions.Group("swd.set", {
    "thread": list(range(8)), "delay": {"2 ns": (0, 2), "middle": (2.0001, 1e3), "half a period": (-1, -1)}, "rate": RATES,
    "pull": ["low", "fast", "slow"], "neighbours": [True, False], "reading": [True, False], "turn": sessions.TURN, "part": sessions.PART},
    crosses=[("rate", "delay"), ("neighbours", "reading"), ("turn", "part")])
POSTED = sessions.Group("swd.ap_reads", {"in_row": [1, 2, (3, 50)], "then": ["RDBUFF", "other DP read", "DP write", "AP write"]},
                        crosses=[("in_row", "then")])
RESEND = sessions.Group("swd.resend", {"after": ["AP read", "RDBUFF"], "parity": ["good", "bad"]}, crosses=[("after", "parity")])


class Wires:
    """What the target has of the two wires: they can break, and a bit can arrive wrong."""

    def __init__(self, ck, io):
        self.ck, self.io = ck, io
        self.plugged, self.flip, self.at = True, frozenset(), None      # at: bits since the start bit, None before it

    def expect(self, flip=()):
        """From the next start bit on, the bits with these numbers arrive wrong."""
        self.flip, self.at = frozenset(flip), None
        self.armed = True

    armed = False
    # A target that comes back in the middle of its answer drives against the host: nobody can avoid that. The bench stops at a wire
    # without a level, so here the host wins, as it does with a resistor in the line of the target.
    polite = False

    async def rising(self):
        while True:
            await self.ck.rising()
            if self.plugged:
                return

    def read(self):
        bit = self.io.read()
        if self.armed:
            if self.at is not None:
                self.at += 1
            elif bit:
                self.at = 0
            if self.at in self.flip:
                return 1 - bit
        return bit

    def chip_drives(self):
        return int(self.io.used.value) >> 4 != 0

    def drive(self, level):
        if self.plugged and not (self.polite and self.chip_drives()):
            self.io.drive(level)

    def release(self):
        self.io.release()


class Device(Target):
    """The target of verif/devices. Its answer can be changed on the wire, without the target knowing it."""
    garble = None

    async def transmit(self, seq):
        if self.garble is not None:
            seq = [self.garble >> i & 1 for i in range(3)] + seq[3:]
            self.garble = None
        await super().transmit(seq)

    def access(self, ap, read, addr, data=0):
        old = self.resend
        value = super().access(ap, read, addr, data)
        if sessions.PLANT == "resend_forgets" and read and (ap or addr == 12):
            self.resend = old
        return value


class Rules(Checker):
    """The checker of verif/devices takes an answer at the falling edge of SWCLK. A target may still be late there, if the high part
    of the clock is short. The driver takes it just before the next rising edge, and so does this one."""

    async def sample(self, owner="host"):
        level = await super().sample(owner)
        return self.io.read() if owner == "target" else level


class Talk:
    def __init__(self, dut, s):
        self.dut, self.s = dut, s
        self.clusters = 1 if RTL else s.choice((1, 2))
        self.cluster, self.thread = s.rng.randrange(self.clusters), s.rng.randrange(4)
        self.slowest = s.choice((2, 3, 4, 4, 4, 8, 16, 60)) if not RTL else s.choice((3, 4, 4, 8))
        self.div = self.new_rate()
        self.mid = s.choice((None, 1, self.div - 1, s.rng.randint(1, self.div - 1)))
        # The checker lets a target answer in half a period. It holds its bit for 1 ns at least
        self.half = half = self.slowest * 1000 / 60 / 2
        self.delay_ns = s.choice((2, s.rng.uniform(2, half - 1), half - 1))
        self.jitter = 0.3
        self.pull = s.choice(("low", "fast", "slow", "slow"))
        self.neighbours, self.reading = s.chance(0.5), s.chance(0.5)
        self.swclk, self.swdio = self.pins()
        self.port, self.before, self.log, self.times, self.fights = Port(DPIDR, IDR), None, [], [], []
        self.ap_reads, self.turns = 0, [None]
        self.last_read = None                                           # for RESEND: what it was, and its parity

    def new_rate(self):
        low = self.slowest
        return self.s.choice((low, low, low, self.s.rng.randint(low, low + 12), self.s.rng.randint(low, 300 if not RTL else 20)))

    def pins(self):
        io = f"uio{self.s.rng.randrange(8)}"
        return self.s.choice([p for p in [f"uio{i}" for i in range(8)] + ["uo0", "uo1", "uo4", "uo5", "uo6", "uo7"] if p != io]), io

    # ---- the wires ------------------------------------------------------------------------------------------------
    async def record(self):
        """Each rising edge of SWCLK: (the host drives, level). And each moment in which both drive."""
        while True:
            await self.ck.rising()
            self.log.append((int(self.io.used.value) >> 4 != 0, self.io.read()))
            self.times.append(get_sim_time("ns"))
            if len(self.log) == 1:
                self.first_turn = (self.chip.clock - self.thread) % 4

    async def watch_fights(self):
        while True:
            await ValueChange(self.io.used)
            used = int(self.io.used.value)
            if used >> 4 and used & 15 and self.wires.polite:
                self.wires.release()
            elif used >> 4 and used & 15:
                self.fights.append(get_sim_time("ns"))

    def check_from_here(self, switch):
        """A checker that begins with the line reset that comes now."""
        if self.checker_task and not self.checker_task.done():
            self.checker.stopped()
            self.checker_task.cancel()
        self.checker = Rules([self.ck, self.io], self.chip.report, jtag=switch, enables=lambda: (
            int(self.io.used.value) >> 4 != 0, int(self.io.used.value) & 15 != 0))
        self.checker.bank, self.checker.overrun = self.port.bank, bool(self.port.ctrl & 1)
        self.checker.level, self.checker.last_io = self.ck.read(), self.io.read()
        self.checker_task = self.chip.spawn(self.checker.run())

    def only(self, *rules):
        """The checker has seen exactly these broken rules since the last look: errors that we made on purpose."""
        broken = [v for v in self.chip.report.violations if v.rule != "SLOW"]      # SWCLK may stand still between transfers
        seen, text = {v.rule for v in broken}, [(v.rule, v.text) for v in broken[:3]]
        assert seen <= set(rules), f"broken rules {text}, and only {rules} on purpose"
        self.chip.report.violations.clear()

    # ---- the driver -----------------------------------------------------------------------------------------------
    async def call(self, name, *args, **kw):
        def run(link):
            self.host.link = link
            return getattr(self.host, name)(*args, **kw)
        return await self.chip.host(run)

    def rate(self):
        if self.s.chance(0.1):
            self.div = self.new_rate()
            self.mid = self.s.choice((None, self.s.rng.randint(1, self.div - 1)))
            return {"div": self.div, "mid": self.mid}
        return {}

    async def gap(self):
        ns = self.s.choice((0.001, self.s.rng.uniform(0, 100), self.s.rng.uniform(100, 20_000), self.s.rng.uniform(100, 3_000)))
        if self.s.chance(0.02):
            ns = self.s.choice((300_000, 1_500_000))
        await delay(ns)
        self.s.cover(STOP, length=int(ns))

    async def connect(self, where, how=None, jtag=None):
        """A line reset and what follows. After it host and target have to agree."""
        names = {True: ("connect with switch", "reset and DPIDR"), False: ("connect", "reset and DPIDR"), None: HOWS}[jtag]
        how = how or self.s.choice(names)                                # jtag: the target needs the switch (or not), None: both work
        switch = jtag if jtag is not None else how == "connect with switch" or how != "connect" and self.s.chance(0.3)
        self.s.note(f"{how}, after {where}")
        self.s.cover(RECOVER, **{"from": where}, how=how, overrun=bool(self.port.ctrl & 1))
        await delay(50)
        self.check_from_here(switch)
        self.wires.expect()
        self.log.clear()
        port = self.port
        port.line_reset()
        if how.startswith("connect"):
            self.target.waits = self.s.choice((0, 0, 1, 2, 5))
            assert await self.call("connect", switch=switch, **self.rate()) == DPIDR
            port.select, port.sticky, port.ctrl = 0, 0, port.ctrl & ~1
            port.posted = port.resend = None
            self.target.waits = 0
        else:
            await self.call("reset", switch=switch, **self.rate())
            await delay(20)
            ones = [(True, 1)] * 56
            key = [(True, 0xE79E >> i & 1) for i in range(16)]
            assert self.log == (ones + key if switch else []) + ones + [(True, 0)] * 8, self.log
            self.log.clear()
            result = await self.call("read_dp", 0)
            assert result == swd.Result(OK, DPIDR, True), result
        await delay(20)
        self.only()
        self.agree()
        self.before, self.ap_reads, self.last_read = "OK", 0, None
        if self.s.chance(0.7):                                          # a line reset takes the turnaround back to 1
            await self.transfer(False, False, 8, "random", 1)
            await self.transfer(False, False, 4, "random", self.s.rng.randrange(4) << 8 | 0x40)
            await self.transfer(False, False, 8, "zeros", 0)
            await self.transfer(False, False, 4, "random", self.s.choice((0x50000000, 0x50000001)))

    def agree(self):
        """Host, target and reference have the same idea of the turnaround, the bank and ORUNDETECT."""
        t, h, p = self.target, self.host, self.port
        ours, theirs = (h.turn, h.bank, h.overrun), (t.turn, t.select & 15, bool(t.ctrl & 1))
        assert ours == theirs == (p.turn, p.bank, bool(p.ctrl & 1)), f"(turn, bank, overrun): host {ours}, target {theirs}"
        assert t.sticky == p.sticky, f"sticky flags of the target {t.sticky:x}, of the reference {p.sticky:x}"

    def adopt(self):
        """After something that nobody can know, such as a transfer that was cut: what the target holds is the truth."""
        t, p = self.target, self.port
        p.select, p.ctrl, p.sticky, p.turn, p.csw, p.tar = t.select, t.ctrl, t.sticky, t.turn, t.csw, t.tar
        p.memory = {a: int.from_bytes(t.mem[a:a + 4], "little") for a in range(0, 1024, 4)}
        p.posted = p.resend = None
        self.ap_reads, self.last_read = 0, None

    # ---- one transfer ---------------------------------------------------------------------------------------------
    def request(self):
        """(ap, read, address, name of the data, data) that makes sense in the state of the port."""
        s, port = self.s, self.port
        ap, read, addr = s.chance(0.5), s.chance(0.5), s.choice((0, 4, 8, 12))
        name = s.choice(("zeros", "ones", "one bit", "random", "random"))
        data = {"zeros": 0, "ones": 0xFFFFFFFF, "one bit": 1 << s.rng.randrange(32), "random": s.rng.getrandbits(32)}[name]
        if not read and not ap:
            if addr == 8:
                name, data = "random", s.choice((0, 0, 1, 1, 0xF0, 0xF1, 0x10, 1 << 24))
            elif addr == 4 and port.bank == 1:
                name, data = "random", s.rng.randrange(4) << 8 | 0x40
            elif addr == 4:
                name, data = "random", s.choice((0x50000000, 0x50000001, 0x10000001, 0))
        if not read and ap and addr == 4 and port.select >> 24 == 0 and port.select & 0xF0 == 0:
            name, data = "random", s.rng.randrange(256) * 4 if s.chance(0.93) else s.choice((2, 1024))
        if not read and not ap and addr == 0:
            name, data = "random", s.choice((0x1E, 0x1E, 4, 8, 16, 1))
        return ap, read, addr, name, data

    async def transfer(self, ap, read, addr, name, data, event="none", flip=None):
        """One transfer with everything compared: the result, the clocks of the host and the state of the target."""
        s, port, target = self.s, self.port, self.target
        turn, overrun = port.turn, bool(port.ctrl & 1)
        if event == "fault" and not (not ap and (addr == 0 or read and addr == 4 and port.bank == 0)):
            port.sticky |= STICKYERR                                    # the target finds an error of its own
            target.sticky |= STICKYERR
        silent = event == "request" or self.silent
        ack = None if silent else port.ack(ap, read, addr, target.waits)
        on_wire = ack
        if event == "garbled ack":
            on_wire = target.garble = flip
        elif event == "reserved ack":
            on_wire, target.bad_ack = 7, True
        elif event == "bad read parity":
            target.bad_read = True
        elif event == "request":
            port.protocol_error()
        flips = {flip} if event == "request" else {8 + 2 * turn + flip} if event == "bit of the data" else ()
        self.wires.expect(flips)
        self.log.clear()
        kw = {"bad_parity": True} if event == "bad write parity" else {}
        value = port.value(ap, addr) if read and ack == OK else None
        text = f"{'AP' if ap else 'DP'} {'read' if read else 'write'} {addr:x}"
        s.note(f"{text} {data:08x}, {event} {flip if flip is not None else ''}, turnaround {turn}, overrun {overrun}, div {self.div}")
        got = await self.call("transfer", ap, read, addr, data, **kw, **self.rate())
        await delay(20)
        if silent:
            on_wire = 0 if self.pull == "low" else 7                    # nobody answers, and the park bit was high
        target.bad_ack = target.bad_read = False

        # The clocks
        times = self.times[-len(self.log):]
        assert max(b - a for a, b in zip(times, times[1:])) < 20_000, "SWCLK stands still in a transfer"
        clocks = [level if host else None for host, level in self.log]
        bit = parity(data) ^ (event == "bad write parity")
        expected = host_clocks(ap, read, addr, turn, on_wire, overrun, data, bit)
        assert clocks == expected, f"{text}, ACK {on_wire}: the host gives {clocks}, not {expected}"
        # The result
        assert got.ack == on_wire, f"{text}: ACK {got.ack}, and on the wire {on_wire}"
        levels = [level for _, level in self.log]
        if read and on_wire == OK:
            word = levels[11 + turn:44 + turn]
            seen = sum(b << i for i, b in enumerate(word[:32]))
            good = parity(seen) == word[32]
            # The host samples each bit one edge after the target has given it, and the log is taken at that edge too
            assert got.data == seen and got.parity_ok == good, f"{text}: {got}, and on the wire 0x{seen:08x}, parity {good}"
            assert good == (event != "bad read parity"), f"{text}: parity {good}"
            hidden = READOK if not ap and addr == 4 and port.bank == 0 else 0
            assert value is None or seen & ~hidden == value & ~hidden, f"{text}: 0x{seen:08x}, not 0x{value:08x}"
        elif read:
            assert got.data is None, f"{text} with ACK {got.ack} gives data: {got}"
        # What the target has done with it
        if ack == OK and event != "reserved ack":
            if read:
                # Also after an ACK that arrived wrong: the target has given its data
                port.has_read(ap, addr, sum(b << i for i, b in enumerate(levels[11 + turn:43 + turn])))
            else:
                word = levels[11 + 2 * turn:44 + 2 * turn]              # also if the host has gone: the line gives something
                arrived = sum(b << i for i, b in enumerate(word[:32])) ^ (1 << flip if event == "bit of the data" and flip < 32 else 0)
                tail = word[32] ^ (event == "bit of the data" and flip == 32)
                port.has_written(ap, addr, arrived, parity(arrived) == tail)
        elif event == "reserved ack" and not read:
            port.posted = port.resend = None
        self.only(*(["DATA"] if event in ("bad read parity", "bad write parity") else []),
                  *(["ACK"] if on_wire not in (OK, WAIT, FAULT) or event == "garbled ack" else []))
        label = next(k for k, v in ACKS.items() if v == on_wire)
        kind = "none" if read and on_wire != OK else name if not read else "random" if seen not in (0, 0xFFFFFFFF) else "zeros" if not seen else "ones"
        if read and on_wire == OK and seen.bit_count() == 1:
            kind = "one bit"
        s.cover(TRANSFER, request=text, ack=on_wire, turnaround=turn, overrun=overrun, port=text[:2], read=read, event=event, rate=self.div,
                turn=self.first_turn, data=kind)
        if self.before is not None:
            s.cover(NEXT, before=self.before, read=read, port=text[:2])
        self.before = "bad parity" if event in ("bad read parity", "bad write parity", "bit of the data") else label
        self.count_reads(ap, read, addr, on_wire, event)
        return got

    def count_reads(self, ap, read, addr, ack, event):
        if ack != OK:
            return
        if ap and read:
            self.ap_reads += 1
        elif self.ap_reads:
            then = "RDBUFF" if read and addr == 12 else "other DP read" if read else "AP write" if ap else "DP write"
            self.s.cover(POSTED, in_row=min(self.ap_reads, 50), then=then)
            self.ap_reads = 0
        if read and not ap and addr == 8 and self.last_read:
            self.s.cover(RESEND, after=self.last_read[0], parity=self.last_read[1])
        if read and (ap or addr == 12):
            self.last_read = ("AP read" if ap else "RDBUFF", "bad" if event == "bad read parity" else "good")
        elif not read:
            self.last_read = None

    # ---- what a session does --------------------------------------------------------------------------------------
    async def do_transfer(self):
        await self.transfer(*self.request())
        if self.port.sticky and self.s.chance(0.6):
            await self.gap()
            await self.transfer(False, False, 0, "random", 0x1E)

    async def do_read_back(self):
        """Some words of memory written and read again, with the reads posted."""
        s, count = self.s, self.s.rng.randint(1, 5)
        if self.port.sticky:
            await self.transfer(False, False, 0, "random", 0x1E)
        await self.transfer(False, False, 8, "zeros", 0)
        await self.transfer(True, False, 0, "random", 0x10)
        start = s.rng.randrange(250) * 4
        await self.transfer(True, False, 4, "random", start)
        for _ in range(count):
            await self.transfer(True, False, 12, "random", s.rng.getrandbits(32))
        await self.transfer(True, False, 4, "random", start)
        for _ in range(count):
            await self.transfer(True, True, 12, "none", 0, s.choice(("none", "none", "bad read parity")))
            if s.chance(0.3):
                await self.transfer(False, True, 8, "none", 0)          # RESEND
        await self.transfer(False, True, 12, "none", 0, s.choice(("none", "bad read parity")))
        if s.chance(0.6):
            await self.transfer(False, True, 8, "none", 0)

    async def do_wait(self):
        s, (ap, read, addr, name, data) = self.s, self.request()
        always = not ap and (addr == 0 or read and addr == 4 and self.port.bank == 0)
        if self.port.sticky or always:
            return await self.transfer(ap, read, addr, name, data)
        count, after = s.choice((1, 2, 3, s.rng.randint(4, 12))), s.choice(("retry", "retry", "abort", "give up"))
        self.target.waits = count
        done = 0
        while self.target.waits and not self.port.sticky:
            await self.transfer(ap, read, addr, name, data, "wait")
            done += 1
        s.cover(WAITS, in_row=done, after=after, read=read)
        if after == "abort" or self.port.sticky:
            await self.transfer(False, False, 0, "random", 0x1F)        # DAPABORT, and the flags
        if after == "retry":
            await self.transfer(ap, read, addr, name, data)

    async def do_fault(self):
        s = self.s
        await self.transfer(*self.request(), "fault")
        for _ in range(s.rng.randrange(3)):
            await self.transfer(*self.request())
        await self.transfer(False, True, 4, "none", 0)
        await self.transfer(False, False, 0, "random", 0x1E)

    async def do_bad_parity(self):
        s, (ap, read, addr, name, data) = self.s, self.request()
        if read:
            return await self.transfer(ap, read, addr, name, data, "bad read parity" if self.answers(ap, read, addr) else "none")
        if not self.answers(ap, read, addr):
            return await self.transfer(ap, read, addr, name, data)
        if s.chance(0.5):
            await self.transfer(ap, read, addr, name, data, "bad write parity")
        else:
            await self.transfer(ap, read, addr, name, data, "bit of the data", s.choice((0, 31, 32, s.rng.randrange(33))))
            if not ap and addr in (4, 8):
                return await self.connect("work", "connect")            # the driver believes what it wrote, and it cannot know
        for _ in range(s.rng.randrange(3)):
            await self.transfer(*self.request())
        await self.transfer(False, False, 0, "random", 0x1E)

    def answers(self, ap, read, addr):
        """True if the next answer is OK."""
        return not self.port.sticky or not ap and (addr == 0 or read and addr == 4 and self.port.bank == 0)

    async def do_bad_ack(self):
        """An answer that is none of the three, or nothing at all. The host backs off, tells it, and a line reset repairs it."""
        s, (ap, read, addr, name, data) = self.s, self.request()
        kind = s.choice(("garbled ack", "garbled ack", "reserved ack", "request"))
        if kind != "request" and not self.answers(ap, read, addr):
            kind = "request"
        if kind == "garbled ack":
            await self.transfer(ap, read, addr, name, data, kind, s.choice((0, 3, 5, 6, 7)))
            if not read and not ap and addr in (4, 8):
                return await self.connect("ack", "connect")
            # The target believes that all went well. So the next transfer can come without a reset
            if s.chance(0.5):
                self.end_checker()
                for _ in range(s.rng.randint(1, 3)):
                    await self.transfer(*self.request())
        elif kind == "reserved ack":
            await self.transfer(ap, read, addr, name, data, kind)
        else:
            await self.transfer(ap, read, addr, name, data, kind, s.rng.randint(1, 7))
            self.silent = True
            self.end_checker()
            for _ in range(s.rng.randrange(3)):
                await self.transfer(*self.request())
            self.silent = False
            return await self.connect("silent")
        await self.connect("ack")

    def end_checker(self):
        if not self.checker_task.done():
            self.checker_task.cancel()

    async def do_reconnect(self):
        await self.connect("work")

    async def do_unplugged(self):
        s = self.s
        when, use = s.choice(("idle", "in a transfer")), s.choice(("transfer", "connect"))
        line = "low" if self.pull == "low" else "high"
        s.cover(UNPLUG, line=line, when=when, call=use)
        s.note(f"unplugged, {when}, {use}")
        self.end_checker()
        if when == "idle":
            self.wires.plugged = False
        else:
            ap, read, addr, name, data = self.request()
            job = self.chip.spawn(self.call("transfer", ap, read, addr, data))
            await self.ck.rising()
            await delay(s.rng.uniform(0, 50 * self.div * 1000 / 60))
            self.wires.plugged = False
            self.wires.release()
            await job
        for _ in range(s.rng.randint(1, 3)):
            if use == "connect":
                assert await self.chip.host(lambda link: raises(swd.SwdError, self.linked(link).connect, switch=s.chance(0.5)))
            else:
                ap, read, addr, name, data = self.request()
                result = await self.call("transfer", ap, read, addr, data)
                assert result.ack == (0 if line == "low" else 7) and result.data == (None if read else data), result
        self.wires.plugged = self.wires.polite = True
        await delay(100)
        # The target can be in the middle of an answer, and then it needs a second line reset
        for attempt in range(1 if when == "idle" else 3):
            self.adopt()
            if not await self.chip.host(lambda link: raises(swd.SwdError, self.linked(link).connect, switch=s.chance(0.5))):
                break
        else:
            raise AssertionError(f"connect() fails after the target is plugged in again ({when})")
        self.wires.polite = False
        self.adopt()
        await self.connect("unplugged")

    def linked(self, link):
        self.host.link = link
        return self.host

    async def do_cut_call(self):
        """The computer interrupts a call before one of its transfers. The next one waits for it, and the driver knows what it did."""
        s, (ap, read, addr, name, data) = self.s, self.request()
        after = s.rng.randrange(14)
        s.note(f"cut before transfer {after} of ap {ap} read {read} addr {addr} data {data:x}")
        self.end_checker()
        reached = await self.chip.host(lambda link: cut(link, after, self.linked(link).transfer, ap, read, addr, data))
        result = await self.call("read_dp", 0)
        assert result == swd.Result(OK, DPIDR, True), f"after a call that was cut: {result}"
        await delay(20)
        s.cover(CUT, what="call", read=read, told=reached)
        self.adopt()
        self.agree()
        self.only()
        await self.connect("work")

    async def do_thread_stopped(self):
        """RUN 0 and 1 in a transfer: the right result, or an error and then a new connection. Never two drivers at once."""
        s, (ap, read, addr, name, data) = self.s, self.request()
        self.end_checker()

        def attempt(link):
            try:
                return self.linked(link).transfer(ap, read, addr, data)
            except swd.SwdError:
                return None

        may_wait = self.target.waits > 0
        job = self.chip.spawn(self.chip.host(attempt))
        await delay(s.rng.uniform(1_000, 60_000 + 60 * self.div * 1000 / 60))
        await self.chip.stop(self.thread, self.cluster)
        await delay(s.rng.uniform(100, 40_000))
        await self.chip.start(self.thread, self.cluster)
        got = await job
        s.cover(CUT, what="thread", read=read, told=got is None)
        s.note(f"thread stopped: {got}")
        if got is None:
            again = await self.chip.host(lambda link: raises(swd.SwdError, self.linked(link).read_dp, 0))
            assert again, "a transfer before connect() after one that was cut"
        else:
            assert got.ack in (OK, FAULT, *[WAIT] * may_wait) and got.parity_ok, got
        self.only()
        self.adopt()
        await self.connect("thread stopped", "connect" if got is None else None)

    # ----------------------------------------------------------------------------------------------------------------
    async def run(self, steps):
        s = self.s
        board, group = Board(self.clusters), s.rng.randrange(4)
        program = swd.add(board, cluster=self.cluster, threads=self.thread, group=group, div=self.div, mid=self.mid,
                          pins={"swclk": self.swclk, "swdio": self.swdio})
        if self.neighbours:
            for c in range(self.clusters):
                sessions.busy_neighbours(board, assemble, [t for t in range(4) if (c, t) != (self.cluster, self.thread)], c, (group + 1) % 4)
        s.note(f"cluster {self.cluster} thread {self.thread}, {self.swclk} {self.swdio}, div {self.div} mid {self.mid}, answer after "
               f"{self.delay_ns:.1f} ns, pull {self.pull}, neighbours {self.neighbours}, reading {self.reading}, phase {s.phase:.3f}")
        s.cover(SETTINGS, thread=self.cluster * 4 + self.thread, delay=-1 if self.delay_ns == self.half - 1 else self.delay_ns, rate=self.div, pull=self.pull,
                neighbours=self.neighbours, reading=self.reading, turn=int(s.phase), part=s.phase % 1)
        options = {} if RTL else {"aperture_ps": s.choice((0, 100)), "seed": s.seed}
        host_hz = s.choice((1e6, 8e6, 8e6, 9.9e6))
        steps = steps // 4 if host_hz == 1e6 else steps                 # a slow SPI makes each transfer 3 ms with the other reads
        async with Chip(self.dut, {self.swclk: 0, self.swdio: 1}, clusters=self.clusters, ppm=s.choice((-100, 0, 100)),
                        host_hz=host_hz, **options) as chip:
            self.chip = chip
            chip.pull(self.swdio, int(self.pull != "low"), {"low": 0, "fast": 5, "slow": s.rng.uniform(500, 20_000)}[self.pull])
            chip.spawn(s.watch(chip))
            self.ck, self.io = chip.wire(self.swclk), chip.wire(self.swdio, 1)
            self.wires = Wires(self.ck, self.io)
            jtag, dirty = s.chance(0.5), s.chance(0.5)
            self.target = Device([self.wires, self.wires], Timebase(ppm=s.choice((-500, 0, 500)), jitter_ns=self.jitter, seed=s.seed),
                                 delay=self.delay_ns, jtag=jtag, dpidr=DPIDR)
            if dirty:                                                   # somebody has used it before
                self.target.ctrl, self.target.select = s.choice((0xF0000001, 0xF0000000)), s.choice((0, 1, 0xF1))
                self.target.turn, self.target.sticky = s.rng.randint(1, 4), s.choice((0, 2, 32, 128, 0xA2))
            await clear_memory(chip, self.clusters)
            await chip.load(board, {(self.cluster, self.thread): program})
            chip.spawn(self.target.run())
            chip.spawn(self.record())
            chip.spawn(self.watch_fights())
            if self.reading:
                chip.spawn(sessions.host_reads(chip, s, self.cluster))
            await delay(s.rng.uniform(100, 400))
            self.host = await chip.host(lambda link: swd.Swd(link, cluster=self.cluster, thread=self.thread))
            self.checker_task, self.silent = None, False
            self.adopt()
            if jtag and s.chance(0.3):                                  # without the switch nobody answers
                s.cover(START, target="JTAG", switch=False, dirty=dirty)
                assert await chip.host(lambda link: raises(swd.SwdError, self.linked(link).connect, switch=False))
            switch = jtag or s.chance(0.5)
            s.cover(START, target="JTAG" if jtag else "SWD", switch=switch, dirty=dirty)
            # A target that somebody has used keeps its SELECT and CTRL over a line reset: only connect() writes them
            await self.connect("start", ("connect with switch" if switch else "connect") if dirty else None, switch)
            kinds = {"transfer": 30, "read back": 5, "wait": 8, "fault": 4, "bad parity": 6, "bad ack": 7, "reconnect": 2, "unplugged": 1.5,
                     "cut call": 2, "thread stopped": 2}
            for _ in range(steps):
                await self.gap()
                kind = s.rng.choices(list(kinds), kinds.values())[0]
                await getattr(self, "do_" + kind.replace(" ", "_"))()
                assert not self.fights, f"chip and target drive SWDIO at once at {self.fights[:3]} ns, in {kind}"
            self.only()
            memory = {a: int.from_bytes(self.target.mem[a:a + 4], "little") for a in range(0, 1024, 4)}
            assert all(memory[a] == self.port.memory.get(a, 0) for a in memory), "the memory of the target is not what we wrote"


async def session(dut, s):
    await Talk(dut, s).run(12 if RTL else 80)


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "swd", session, limit_ms=400)
    print(f"known faults seen: {dict(known)}", flush=True)
