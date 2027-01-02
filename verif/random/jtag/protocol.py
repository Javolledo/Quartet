"""Random sessions of the JTAG controller. PLAN.md has the requirements (J1 to J24) that the bins belong to.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/jtag"""
import os
from pathlib import Path
import sys

import cocotb

from bench import Chip
from common import Timebase, delay
from devices.jtag.device import Checker, Tap, Timing
from quartet.asm import assemble
from quartet.board import Board
from reference import ARCS, STATES, Chain, Device, path

sys.path.append(str(Path(__file__).resolve().parents[1]))
from planted import clear_memory, driver, raises, sessions     # noqa: E402

RTL = os.getenv("CHIP") == "rtl"
PLANTS = {
    "sample_late": ("jtag.v", ("reg [2:0] d;", "3'b000", "{d[1:0],", "<= d[2]"), ("reg [3:0] d;", "4'b0000", "{d[2:0],", "<= d[3]")),
    "size_of_last_word": ("jtag.s", "        andi  r3, 0x0F\n", "        andi  r3, 0x07\n"),
    "bit_15_stays": (None, None, None),             # the TAP does not store bit 15 of its register
}

jtag = driver("jtag", PLANTS)

# ---- coverage ----------------------------------------------------------------------------------------------------------
LENGTHS = {"0": 0, "1": 1, "2": 2, "3-14": (3, 14), "15": 15, "16": 16, "17": 17, "18-30": (18, 30), "31": 31, "32": 32, "33": 33, "34": 34,
           "35": 35, "36-46": (36, 46), "47": 47, "48": 48, "49": 49, "50-62": (50, 62), "63": 63, "64": 64, "65": 65, "66-127": (66, 127),
           "128-400": (128, 400), "401-1968": (401, 1968), "1969 or more": (1969, 5000)}
KINDS = ["reset", "ir", "dr", "zero ir", "zero dr", "idle", "walk", "cut call", "thread stopped", "unplugged"]
RATES = {"fastest": 4, "5-8": (5, 8), "9-64": (9, 64), "65 or more": (65, 1000)}

STEP = sessions.Group("jtag.step", {"state": list(STATES), "tms": [0, 1]}, crosses=[("state", "tms")])      # J1
RESET = sessions.Group("jtag.reset5", {"from": list(STATES)})                                               # J2
# J9, J11, J12, J16, J17, J20, J21. turn: turn of the chip at the first edge of TCK, from the one of the thread
SCAN = sessions.Group("jtag.scan", {
    "ir": [True, False], "length": LENGTHS, "mod16": list(range(16)), "rate": RATES, "data": ["zeros", "ones", "alternate", "one bit", "random"],
    "devices": [1, 2, 3, 4, 5], "bypassed": ["none", "some", "all"], "turn": [0, 1, 2, 3]},
    crosses=[("length", "rate"), ("length", "data"), ("length", "devices"), ("turn", "rate", "mod16")])
PAIR = sessions.Group("jtag.pair", {"before": KINDS, "after": KINDS}, crosses=[("before", "after")])        # J24
SETTINGS = sessions.Group("jtag.set", {                                                                     # J6, J7, J21, J23
    "delay": {"zero": (0, 0.999), "middle": (1, 13), "longest": (13.001, 15)}, "rate": RATES, "thread": list(range(8)), "pull": [0, 1],
    "neighbours": [True, False], "reading": [True, False], "turn": sessions.TURN, "part": sessions.PART},
    crosses=[("delay", "rate"), ("neighbours", "reading", "rate"), ("turn", "part")])
AFTER_RESET = sessions.Group("jtag.after_reset", {"first": ["idcode", "bypass", "both kinds in the chain"]})  # J4: a DR scan, no IR scan before
STOP = sessions.Group("jtag.tck_stop", {"where": ["idle", "inside a scan", "other state"], "us": {"short": (0, 19), "long": (20, 1000)}},
                      crosses=[("where", "us")])                                                            # J8
IDLE = sessions.Group("jtag.idle", {"clocks": {"1": 1, "2-15": (2, 15), "16": 16}})                         # J18
STUCK = sessions.Group("jtag.stuck", {"level": [0, 1], "call": ["ids", "ir", "dr"]}, crosses=[("level", "call")])   # J22


# ---- the outside -------------------------------------------------------------------------------------------------------
class Plug(Tap):
    """The TAP of verif/devices. Without IDCODE a reset selects BYPASS. And the wire of TDO can break."""
    plugged = True

    def __init__(self, *args, has_id=True, **kw):
        super().__init__(*args, **kw)
        if not has_id:
            self.IDCODE = self.ir = float("nan")    # no instruction is equal to this one, not even itself
        real = self.do

        class Wire:
            def drive(_, level):
                if self.plugged:
                    real.drive(level)

            def release(_):
                real.release()
        self.do = Wire()

    def __setattr__(self, name, value):
        if name == "data" and sessions.PLANT == "bit_15_stays":
            value = value & ~0x8000 | self.__dict__.get("data", 0) & 0x8000
        super().__setattr__(name, value)


def pattern(pick, n):
    """(name, value) of n bits."""
    name = pick.choice(("zeros", "ones", "alternate", "one bit", "random", "random", "random"))
    ones = (1 << n) - 1
    return name, {"zeros": 0, "ones": ones, "alternate": int("01" * (n // 2 + 1), 2) & ones,
                  "one bit": 1 << pick.randrange(n) if n else 0, "random": pick.getrandbits(n) if n else 0}[name]


def lists(n):
    """How many lists the driver makes of a scan of n bits: pairs of words to enter, for the data, for the last bit and to leave."""
    return -(-(3 + -(-(n - 1) // 16)) // jtag.MAX_PAIRS)


class Talk:
    def __init__(self, dut, s):
        self.dut, self.s, self.seed, self.pick = dut, s, s.seed, s.rng
        pick = self.pick
        self.clusters = 1 if RTL else pick.choice((1, 2))
        self.cluster, self.thread = pick.randrange(self.clusters), pick.randrange(4)
        self.div = pick.choice((4, 4, 4, 5, 6, 7, 8, pick.randrange(9, 65), pick.randrange(65, 300)))
        # Each half of TCK has to be 20 ns or more, and MID is 2 to div - 2
        self.mid = pick.choice((None, 2, self.div - 2, pick.randrange(2, self.div - 1)))
        self.devices = pick.choice((1, 1, 2, 2, 3, 4, 5))
        self.delay_ns = pick.choice((0.3, pick.uniform(1, 13), 14.4))
        self.pull = pick.randrange(2)
        self.neighbours, self.reading = pick.random() < 0.5, pick.random() < 0.5
        self.before, self.fresh = "reset", False
        self.choose_pins()

    def choose_pins(self):
        pick = self.pick
        outs = pick.sample([f"uio{i}" for i in range(8)] + ["uo0", "uo1", "uo4", "uo5", "uo6", "uo7"], 3)
        tdo = pick.choice([p for p in [f"uio{i}" for i in range(8)] + [f"ui{i}" for i in range(3, 8)] if p not in outs])
        self.pins = dict(zip(("tck", "tms", "tdi", "tdo"), outs + [tdo]))

    def build(self):
        pick, board = self.pick, Board(self.clusters)
        group = pick.randrange(4)
        program = jtag.add(board, cluster=self.cluster, threads=self.thread, group=group, pins=self.pins, div=self.div, mid=self.mid)
        sources = {(self.cluster, self.thread): program}
        if self.neighbours:
            for c in range(self.clusters):
                sessions.busy_neighbours(board, assemble, [t for t in range(4) if (c, t) != (self.cluster, self.thread)], c, (group + 1) % 4)
        return board, sources

    def plug(self, chip):
        """The chain. Wires 4 and up join one device to the next, and the last one in `taps` is next to TDI."""
        pick, wire = self.pick, chip.wire
        tck, tms, tdi = (wire(self.pins[n]) for n in ("tck", "tms", "tdi"))
        self.tdo = wire(self.pins["tdo"], 0)
        free = [n for n in chip.routes if chip.routes[n] > 3 and n.startswith("ui")]
        joints = [wire(n, 0) for n in free[:self.devices - 1]]
        self.taps, devices, start = [], [], pick.choice(STATES)
        for k in range(self.devices):
            ir_width, width = pick.choice((2, 3, 4, 5, 8, 15, 16, 17)), pick.choice((1, 2, 7, 8, 15, 16, 17, 31, 32, 33, 35, 48, 64))
            has_id, code = pick.random() < 0.75, pick.getrandbits(32) | 1
            tap = Plug([tck, tms, joints[k] if k < self.devices - 1 else tdi, joints[k - 1] if k else self.tdo],
                       Timebase(ppm=pick.choice((-1000, 0, 1000)), jitter_ns=min(0.2, self.delay_ns / 2), seed=self.seed + k),
                       idcode=code, ir_width=ir_width, data_width=width, delay=self.delay_ns, has_id=has_id)
            tap.state = start
            tap.width, tap.shift = (ir_width, 1) if start.endswith("ir") else (1, 0)    # it was there before we came
            registers = {Tap.DATA: [width, 0, True]}
            if has_id:
                registers[Tap.IDCODE] = [32, code, False]
            self.taps.append(tap)
            devices.append(Device(ir_width, registers, Tap.IDCODE if has_id else None))
        self.chain = Chain(devices, start)
        self.chain.cells = [[tap.shift >> i & 1 for i in range(tap.width)] for tap in self.taps]
        self.checker = Checker([tck, tms, tdi, self.tdo], chip.report, Timing(), tdo_driven=self.tdo.used)
        self.checker.state = start
        for tap in self.taps:
            chip.spawn(tap.run())
        chip.spawn(self.checker.run())
        self.tck = tck

    async def call(self, name, *args, **kw):
        """A call of the driver, as blocking code of the host computer."""
        return await self.chip.host(lambda link: getattr(self.driver(link), name)(*args, **kw))

    def driver(self, link):
        return jtag.Jtag(link, cluster=self.cluster, thread=self.thread)

    def rate(self):
        """Sometimes a new rate, with the call."""
        if self.pick.random() < 0.15:
            self.div = self.pick.choice((4, 4, 5, 6, 8, self.pick.randrange(9, 90)))
            self.mid = self.pick.choice((None, self.pick.randrange(2, self.div - 1)))
            return {"div": self.div, "mid": self.mid}
        return {}

    # ---- what a session does --------------------------------------------------------------------------------------
    async def do_reset(self):
        rate = self.rate()
        self.s.cover(RESET, **{"from": self.chain.state})
        await self.call("reset", **rate)
        self.chain.walk((1, 1, 1, 1, 1, 0))
        self.fresh = True

    async def do_scan(self, ir, n, value, data, check=True):
        rate, chain = self.rate(), self.chain
        turn = self.chip.spawn(self.first_edge())
        selected = [d.selected() for d in chain.devices]
        bypassed = sum(s[0] == 1 and not s[2] for s in selected)
        expected = chain.scan(value, n, ir)
        kw = {"check_capture": check} if ir else {}
        got = await self.call("scan_ir" if ir else "scan_dr", value, n, **kw, **rate)
        assert got == expected, f"{'IR' if ir else 'DR'} scan of {n} bits: 0x{got:x}, not 0x{expected:x}"
        self.s.cover(SCAN, ir=ir, length=n, mod16=n % 16, rate=self.div, data=data, devices=self.devices, turn=await turn,
                     bypassed="none" if not bypassed else "all" if bypassed == self.devices else "some")
        if self.fresh and not ir:
            kinds = {d.home is None for d in chain.devices}
            self.s.cover(AFTER_RESET, first="both kinds in the chain" if len(kinds) == 2 else "bypass" if kinds.pop() else "idcode")
        self.fresh = False

    async def first_edge(self):
        await self.tck.rising()
        return (self.chip.clock - self.thread) % 4

    async def do_ir(self):
        value = position = 0
        for device in self.chain.devices:
            ones = (1 << device.ir_width) - 1
            code = self.pick.choice((Tap.DATA, Tap.DATA, Tap.IDCODE, ones, self.pick.randrange(ones)))
            value |= code << position
            position += device.ir_width
        extra = self.pick.choice((0, 0, 0, self.pick.randrange(1, 20)))    # bits that fall out at TDO again
        await self.do_scan(True, position + extra, value << extra | self.pick.getrandbits(extra) if extra else value, "random")

    async def do_dr(self):
        pick = self.pick
        total = sum(d.selected()[0] for d in self.chain.devices)
        n = pick.choice((total, total, total, pick.choice((1, 2, 15, 16, 17, 31, 32, 33, 34, 35, 47, 48, 49, 63, 64, 65)),
                         pick.randrange(1, 130), pick.randrange(1, 130 if RTL or self.div > 64 else 400)))
        if not RTL and self.div < 9 and pick.random() < 0.02:
            n = pick.randrange(1965, 2100)                              # more than one list of the thread
        data, value = pattern(pick, n)
        await self.do_scan(False, n, value, data)

    async def do_zero_ir(self):
        await self.do_scan(True, 0, 0, "zeros")

    async def do_zero_dr(self):
        await self.do_scan(False, 0, 0, "zeros")

    async def do_idle(self):
        n = self.pick.choice((1, 2, self.pick.randrange(3, 16), 16))
        await self.call("tms", 0, n, **self.rate())
        self.chain.walk([0] * n)
        self.s.cover(IDLE, clocks=n)

    async def do_walk(self):
        """Any way through the states, in words of TMS. It can stop anywhere, and then a reset or a way to Idle follows."""
        pick, ones = self.pick, self.pick.choice((0.3, 0.5, 0.5, 0.7))
        for _ in range(pick.randrange(1, 12)):
            n = pick.randrange(1, 17)
            levels = [int(pick.random() < ones) for _ in range(n)]
            await self.call("tms", sum(b << i for i, b in enumerate(levels)), n)
            self.chain.walk(levels)
            if pick.random() < 0.2:
                us = pick.choice((1, 5, 50))
                await delay(us * 1000)
                self.s.cover(STOP, us=us, where="inside a scan" if self.chain.state[:5] in ("shift", "pause") else
                             "idle" if self.chain.state == "idle" else "other state")
        self.fresh = False
        if pick.random() < 0.5:
            return await self.do_reset()
        levels = path(self.chain.state, "idle")
        if levels:
            await self.call("tms", sum(b << i for i, b in enumerate(levels)), len(levels))
            self.chain.walk(levels)

    async def adopt(self):
        """After a scan that somebody cut: a reset, and then what the devices hold is the truth."""
        await self.call("reset")
        await delay(300)
        assert all(tap.state == "idle" for tap in self.taps), [tap.state for tap in self.taps]
        self.chain.state, self.chain.scans = "idle", []
        self.checker.scans.clear()
        for tap, device in zip(self.taps, self.chain.devices):
            device.ir = device.home
            device.registers[Tap.DATA][1] = tap.data
        self.fresh = True

    async def do_cut_call(self):
        """The computer interrupts a call before one of its transfers. The next one waits, and nothing mixes."""
        total = sum(d.selected()[0] for d in self.chain.devices)
        value, other = self.pick.getrandbits(total), self.pick.getrandbits(total)
        after = self.pick.randrange(14)

        def cut(link):
            real, left = link.transfer, [after]

            def transfer(frame):
                if not left[0]:
                    raise KeyboardInterrupt
                left[0] -= 1
                return real(frame)
            link.transfer = transfer
            try:
                return not raises(KeyboardInterrupt, self.driver(link).scan_dr, value, total)
            finally:
                link.transfer = real

        complete = await self.chip.host(cut)
        # The scan has gone out whole, or not at all. So the next one may see two things
        registers, scans = [d.selected() for d in self.chain.devices], self.chain.scans
        before = [register[1] for register in registers]
        not_run = self.chain.scan(other, total)
        alone = scans.pop()
        for register, value_before in zip(registers, before):
            register[1] = value_before
        self.chain.scan(value, total)
        run = self.chain.scan(other, total)
        got = await self.chip.host(self.attempt, other, total)
        if got is None:
            assert not complete and lists(total) > 1, "an error after a scan that was complete"
            return await self.adopt()
        await delay(300)
        if not complete and len(self.checker.scans) == 1:
            scans[:] = [alone]
            run = not_run
        assert got == run, f"after a cut before transfer {after}: 0x{got:x}, not 0x{run:x}"
        self.fresh = False

    async def do_thread_stopped(self):
        """RUN 0 and 1 at any moment of a scan: the call gives the right data or an error, and after a reset all is right."""
        n = self.pick.randrange(1, 130)
        value = self.pick.getrandbits(n)
        job = self.chip.spawn(self.chip.host(self.attempt, value, n))
        await delay(self.pick.randrange(1000, 90_000 + n * self.div * 17))
        await self.chip.stop(self.thread, self.cluster)
        await delay(self.pick.randrange(100, 60_000))
        await self.chip.start(self.thread, self.cluster)
        got = await job
        if got is None:
            self.s.note(f"cut: {n} bits, {lists(n)} lists, {self.said}")
            return await self.adopt()
        expected = self.chain.scan(value, n)
        assert got == expected, (f"the thread was stopped, no error, and 0x{got:x} instead of 0x{expected:x}. Sent 0x{value:x}, "
                                 f"on the wire {self.checker.scans[-1:]}")
        self.fresh = False

    def attempt(self, link, value, n):
        try:
            return self.driver(link).scan_dr(value, n)
        except jtag.JtagError as error:
            self.said = str(error)
            return None

    async def do_unplugged(self):
        """The wire of TDO breaks, and comes back."""
        self.taps[0].plugged = False
        self.taps[0].do.release()
        self.chain.stuck = self.pull
        known = len(self.chip.report.violations)
        for call in self.pick.sample(("ids", "ir", "dr"), 2):
            self.s.cover(STUCK, level=self.pull, call=call)
            if call == "dr":
                await self.do_scan(False, 20, 0x5A5A5, "random")
                continue
            if call == "ids":
                failed = await self.chip.host(lambda link: raises(jtag.JtagError, self.driver(link).read_idcodes, 1))
                self.chain.walk((1, 1, 1, 1, 1, 0))
                self.chain.scan(0, 32)
            else:
                failed = await self.chip.host(lambda link: raises(jtag.JtagError, self.driver(link).scan_ir, 2, 4))
                self.chain.scan(2, 4, True)
            assert failed, f"TDO stays at {self.pull} and nobody tells it: {call}"
        await delay(300)
        new = self.chip.report.violations[known:]
        assert all(v.rule == "IR-CAP" for v in new), new
        del self.chip.report.violations[known:]                         # the checker sees the broken wire too
        self.taps[0].plugged, self.chain.stuck = True, None
        await self.do_reset()

    # ----------------------------------------------------------------------------------------------------------------
    async def compare(self):
        """Every scan of the wires is one that we asked for, once, in order. And the devices hold what we sent."""
        await delay(300)
        assert self.checker.scans == self.chain.scans, f"scans on the wire {self.checker.scans[-3:]}, asked {self.chain.scans[-3:]}"
        self.chain.scans.clear()
        self.checker.scans.clear()
        for k, (tap, device) in enumerate(zip(self.taps, self.chain.devices)):
            assert tap.data == device.registers[Tap.DATA][1], f"device {k} holds 0x{tap.data:x}"
        self.chip.report.clean()
        for state, tms in self.chain.seen:
            self.s.cover(STEP, state=state, tms=tms)
        self.chain.seen.clear()

    async def run(self, steps):
        pick = self.pick
        board, sources = self.build()
        routes = {self.pins[n]: k for k, n in enumerate(("tck", "tms", "tdi", "tdo"))}
        options = {} if RTL else {"aperture_ps": pick.choice((0, 100)), "seed": self.seed}
        self.s.note(str(self))
        self.s.cover(SETTINGS, delay=self.delay_ns, rate=self.div, thread=self.cluster * 4 + self.thread, pull=self.pull, neighbours=self.neighbours,
                     reading=self.reading, turn=int(self.s.phase), part=self.s.phase % 1)
        longest = jtag.MAX_PAIRS
        jtag.MAX_PAIRS = pick.choice((longest, longest, pick.randrange(3, 12)))     # short lists: TCK stops inside of a scan
        try:
            async with Chip(self.dut, routes, clusters=self.clusters, ppm=pick.choice((-100, 0, 100)),
                            host_hz=pick.choice((1e6, 8e6, 8e6, 9.9e6)), **options) as chip:
                self.chip = chip
                chip.pull(self.pins["tdo"], self.pull, pick.choice((0, 5)))
                chip.spawn(self.s.watch(chip))
                await clear_memory(chip, self.clusters)
                await chip.load(board, sources)
                self.plug(chip)
                await delay(pick.uniform(100, 400))
                if self.reading:
                    chip.spawn(sessions.host_reads(chip, self.s, self.cluster))
                await self.do_reset()
                await delay(300)
                self.chain.scans.clear()                                # in the first state nobody knows what was in the chain
                self.checker.scans.clear()
                assert all(v.rule == "IR-CAP" for v in chip.report.violations), chip.report.violations
                chip.report.violations.clear()
                for _ in range(steps):
                    await delay(pick.choice((0.001, pick.uniform(0, 100), pick.uniform(0, 30_000))))
                    kind = pick.choices(KINDS, (3, 12, 24, 1.5, 1.5, 2, 4, 2, 2, 1))[0]
                    self.s.cover(PAIR, before=self.before, after=kind)
                    self.s.note(f"{kind}, from {self.chain.state}")
                    await getattr(self, "do_" + kind.replace(" ", "_"))()
                    self.before = kind
                    await self.compare()
        finally:
            jtag.MAX_PAIRS = longest

    def __str__(self):
        return (f"cluster {self.cluster} thread {self.thread}, div {self.div} mid {self.mid}, {self.devices} devices, "
                f"TDO after {self.delay_ns:.1f} ns, pull {self.pull}, neighbours {self.neighbours}, reading {self.reading}")


async def session(dut, s):
    await Talk(dut, s).run(12 if RTL else 60)


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "jtag", session, limit_ms=400)
