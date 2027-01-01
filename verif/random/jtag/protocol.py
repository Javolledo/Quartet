"""Random sessions of the JTAG controller. PLAN.md has the requirements (J1 to J24) that the bins belong to.

    SEED=7 SESSIONS=20 .venv/bin/python -B verif/bench/run.py verif/random/jtag

One seed gives everything in a session. FAULT=<name> plants an error (FAULTS), and then the sessions have to fail."""
from collections import Counter
import importlib.util
import os
from pathlib import Path
import random
import shutil
import tempfile

import cocotb
from cocotb_coverage.coverage import CoverCross, CoverPoint

from bench import Chip
from common import Timebase, delay
from devices.jtag.device import Checker, Tap, Timing
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board
from reference import ARCS, STATES, Chain, Device, path

ROOT = Path(__file__).resolve().parents[3]
RTL = os.getenv("CHIP") == "rtl"
SEED, SESSIONS = int(os.getenv("SEED", "1")), int(os.getenv("SESSIONS", "2" if RTL else "12"))
FAULT = os.getenv("FAULT")

# name: (file of the example, or None for the device; text that is there once; what goes in its place. Or several of each)
FAULTS = {
    "sample_late": ("jtag.v", ("reg [2:0] d;", "3'b000", "{d[1:0],", "<= d[2]"), ("reg [3:0] d;", "4'b0000", "{d[2:0],", "<= d[3]")),
    "size_of_last_word": ("jtag.s", "        andi  r3, 0x0F\n", "        andi  r3, 0x07\n"),
    "bit_15_stays": (None, None, None),             # the TAP does not store bit 15 of its register
}


def load_driver(name):
    """The driver of examples/<name>, or a copy of it with the planted error."""
    folder = ROOT / "examples" / name
    if FAULT and FAULTS[FAULT][0]:
        file, old, new = FAULTS[FAULT]
        copy = Path(tempfile.mkdtemp()) / name
        shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("__pycache__", "protocol.py"))
        text = (copy / file).read_text()
        for before, after in zip(old, new) if isinstance(old, tuple) else ((old, new),):
            assert text.count(before) == 1, f"{FAULT}: the text to break is {text.count(before)} times in {file}"
            text = text.replace(before, after)
        (copy / file).write_text(text)
        folder = copy
    spec = importlib.util.spec_from_file_location(name, folder / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


jtag = load_driver("jtag")
# Faults that were found and wait for their correction. The sessions count them and go on. KNOWN= (empty) makes them fail.
KNOWN = set(os.getenv("KNOWN", "lists").split())
known = Counter()

# ---- coverage ----------------------------------------------------------------------------------------------------------
LENGTHS = ["0", "1", "2", "3-14", "15", "16", "17", "18-30", "31", "32", "33", "34", "35", "36-46", "47", "48", "49", "50-62",
           "63", "64", "65", "66-127", "128-400", "1969 or more"]
KINDS = ["reset", "ir", "dr", "zero ir", "zero dr", "idle", "walk", "cut call", "thread stopped", "unplugged"]
RATES = ["fastest", "5-8", "9-64", "65 or more"]


def length_bin(n):
    for name in LENGTHS:
        low, _, high = name.partition("-")
        if name.isdigit() and n == int(name) or high and int(low) <= n <= int(high):
            return name
    return "1969 or more" if n >= 1969 else None


def rate_bin(div):
    return RATES[0] if div == 4 else RATES[1] if div < 9 else RATES[2] if div < 65 else RATES[3]


@CoverPoint("jtag.arc", xf=lambda state, tms: (state, tms), bins=[(s, t) for s in STATES for t in (0, 1)])
def cover_step(state, tms):
    """J1"""


@CoverPoint("jtag.reset5_from", bins=list(STATES))
def cover_reset(state):
    """J2"""


@CoverPoint("jtag.scan.ir", xf=lambda ir, n, div, data, devices, bypassed, turn: ir, bins=[False, True])
@CoverPoint("jtag.scan.length", xf=lambda ir, n, div, data, devices, bypassed, turn: length_bin(n), bins=LENGTHS)
@CoverPoint("jtag.scan.mod16", xf=lambda ir, n, div, data, devices, bypassed, turn: n % 16, bins=list(range(16)))
@CoverPoint("jtag.scan.rate", xf=lambda ir, n, div, data, devices, bypassed, turn: rate_bin(div), bins=RATES)
@CoverPoint("jtag.scan.data", xf=lambda ir, n, div, data, devices, bypassed, turn: data,
            bins=["zeros", "ones", "alternate", "one bit", "random"])
@CoverPoint("jtag.scan.devices", xf=lambda ir, n, div, data, devices, bypassed, turn: devices, bins=[1, 2, 3, 4, 5])
@CoverPoint("jtag.scan.bypassed", xf=lambda ir, n, div, data, devices, bypassed, turn: bypassed, bins=["none", "some", "all"])
@CoverPoint("jtag.scan.turn", xf=lambda ir, n, div, data, devices, bypassed, turn: turn, bins=[0, 1, 2, 3])
@CoverCross("jtag.scan.length_rate", items=["jtag.scan.length", "jtag.scan.rate"])
@CoverCross("jtag.scan.length_data", items=["jtag.scan.length", "jtag.scan.data"])
@CoverCross("jtag.scan.length_devices", items=["jtag.scan.length", "jtag.scan.devices"])
@CoverCross("jtag.scan.turn_rate_mod16", items=["jtag.scan.turn", "jtag.scan.rate", "jtag.scan.mod16"])
def cover_scan(ir, n, div, data, devices, bypassed, turn):
    """J9, J11, J12, J16, J17, J20, J21. turn: TIME mod 4 minus the thread at the first edge of TCK."""


@CoverPoint("jtag.pair.before", xf=lambda before, after: before, bins=KINDS)
@CoverPoint("jtag.pair.after", xf=lambda before, after: after, bins=KINDS)
@CoverCross("jtag.pair_both", items=["jtag.pair.before", "jtag.pair.after"])
def cover_pair(before, after):
    """J24"""


@CoverPoint("jtag.set.delay", xf=lambda delay_ns, *_: "zero" if delay_ns < 1 else "middle" if delay_ns < 13 else "longest",
            bins=["zero", "middle", "longest"])
@CoverPoint("jtag.set.rate", xf=lambda d, div, *_: rate_bin(div), bins=RATES)
@CoverPoint("jtag.set.thread", xf=lambda d, div, thread, *_: thread, bins=list(range(8)))
@CoverPoint("jtag.set.pull", xf=lambda d, div, thread, pull, *_: pull, bins=[0, 1])
@CoverPoint("jtag.set.neighbours", xf=lambda d, div, thread, pull, neighbours, reading: neighbours, bins=[False, True])
@CoverPoint("jtag.set.reading", xf=lambda d, div, thread, pull, neighbours, reading: reading, bins=[False, True])
@CoverCross("jtag.set.delay_rate", items=["jtag.set.delay", "jtag.set.rate"])
@CoverCross("jtag.set.load", items=["jtag.set.neighbours", "jtag.set.reading", "jtag.set.rate"])
def cover_settings(delay_ns, div, thread, pull, neighbours, reading):
    """J6, J7, J21, J23"""


@CoverPoint("jtag.after_reset", bins=["idcode", "bypass", "both kinds in the chain"])
def cover_after_reset(kind):
    """J4: a DR scan with no IR scan since the reset."""


@CoverPoint("jtag.tck_stop", xf=lambda where, us: (where, "short" if us < 20 else "long"),
            bins=[(w, t) for w in ("idle", "inside a scan", "other state") for t in ("short", "long")])
def cover_stop(where, us):
    """J8"""


@CoverPoint("jtag.idle", xf=lambda n: n if n < 2 else "2-15" if n < 16 else "16", bins=[1, "2-15", "16"])
def cover_idle(n):
    """J18"""


@CoverPoint("jtag.stuck", xf=lambda level, call: (level, call), bins=[(v, c) for v in (0, 1) for c in ("ids", "ir", "dr")])
def cover_stuck(level, call):
    """J22"""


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
        if name == "data" and FAULT == "bit_15_stays":
            value = value & ~0x8000 | self.__dict__.get("data", 0) & 0x8000
        super().__setattr__(name, value)


NOISE = """
top:    ld    r0, [0]
        st    r0, [1]
        st    r0, [2]
        addi  r0, 7
        ld    r1, SYS.PINS
        ld    r2, [3]
        jmp   top
"""
BUS_ONLY = "top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n"
SAFE = [isa.sys_address(n) for n in ("TIMEL", "TIMEH", "PINS", "PC0", "FLAGS", "HEV")] + [0x403, 0x404, 0x503, 0x504]


def pattern(pick, n):
    """(name, value) of n bits."""
    name = pick.choice(("zeros", "ones", "alternate", "one bit", "random", "random", "random"))
    ones = (1 << n) - 1
    return name, {"zeros": 0, "ones": ones, "alternate": int("01" * (n // 2 + 1), 2) & ones,
                  "one bit": 1 << pick.randrange(n) if n else 0, "random": pick.getrandbits(n) if n else 0}[name]


def lists(n):
    """How many lists the driver makes of a scan of n bits: pairs of words to enter, for the data, for the last bit and to leave."""
    return -(-(3 + -(-(n - 1) // 16)) // jtag.MAX_PAIRS)


def raises(error, function, *args, **kw):
    try:
        function(*args, **kw)
    except error:
        return True
    return False


class Session:
    def __init__(self, dut, seed):
        self.dut, self.seed, self.pick = dut, seed, random.Random(seed)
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
        self.before, self.now, self.fresh = "reset", "start", False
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
            noise = assemble(pick.choice((NOISE, BUS_ONLY)))
            for c in range(self.clusters):
                for t in range(4):
                    if (c, t) != (self.cluster, self.thread):
                        board.thread(t, noise, group=(group + 1) % 4, cluster=c)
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
        if os.getenv("TELL"):
            chip.spawn(self.tell(tck, tms, tdi))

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
        cover_reset(self.chain.state)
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
        cover_scan(ir, n, self.div, data, self.devices,
                   "none" if not bypassed else "all" if bypassed == self.devices else "some", await turn)
        if self.fresh and not ir:
            kinds = {d.home is None for d in chain.devices}
            cover_after_reset("both kinds in the chain" if len(kinds) == 2 else "bypass" if kinds.pop() else "idcode")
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
        cover_idle(n)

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
                cover_stop("inside a scan" if self.chain.state[:5] in ("shift", "pause") else "idle" if self.chain.state == "idle"
                           else "other state", us)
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
        if os.getenv("TELL"):
            print(f"stopped at {self.chip.clock}", flush=True)
        await delay(self.pick.randrange(100, 60_000))
        await self.chip.start(self.thread, self.cluster)
        if os.getenv("TELL"):
            print(f"started at {self.chip.clock}", flush=True)
        got = await job
        if got is None:
            await self.adopt()
            if os.getenv("TELL"):
                print(f"cut: {n} bits, {lists(n)} lists, {self.said}, {self.chip.report.violations}", flush=True)
            return
        expected = self.chain.scan(value, n)
        if got != expected and lists(n) > 1 and "lists" in KNOWN:
            known["lists"] += 1
            await self.adopt()
            return self.chip.report.violations.clear()                  # the TAP went anywhere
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
            cover_stuck(self.pull, call)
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
    async def tell(self, tck, tms, tdi):
        """TELL=1: each clock of TCK, to look at one seed."""
        while True:
            await tck.rising()
            print(f"{self.chip.clock}: TMS {tms.read()} TDI {tdi.read()} {self.checker.state}", flush=True)

    async def read_all_the_time(self):
        pick = random.Random(self.seed + 1)
        while True:
            await delay(pick.choice((1, pick.randrange(1, 20_000))))
            await self.chip.read(pick.randrange(self.clusters), pick.choice(SAFE))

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
            cover_step(state, tms)
        self.chain.seen.clear()

    async def run(self, steps):
        pick = self.pick
        phase = pick.choice((pick.randrange(4), pick.uniform(0, 4)))
        os.environ["QUARTET_PHASE"] = f"{phase:.4f}"
        os.environ["QUARTET_SEED"] = str(self.seed)
        board, sources = self.build()
        routes = {self.pins[n]: k for k, n in enumerate(("tck", "tms", "tdi", "tdo"))}
        options = {} if RTL else {"aperture_ps": pick.choice((0, 100)), "seed": self.seed}
        cover_settings(self.delay_ns, self.div, self.cluster * 4 + self.thread, self.pull, self.neighbours, self.reading)
        longest = jtag.MAX_PAIRS
        jtag.MAX_PAIRS = pick.choice((longest, longest, pick.randrange(3, 12)))     # short lists: TCK stops inside of a scan
        try:
            async with Chip(self.dut, routes, clusters=self.clusters, ppm=pick.choice((-100, 0, 100)),
                            host_hz=pick.choice((1e6, 8e6, 8e6, 9.9e6)), **options) as chip:
                self.chip = chip
                chip.pull(self.pins["tdo"], self.pull, pick.choice((0, 5)))
                await chip.load(board, sources)
                self.plug(chip)
                await delay(pick.uniform(100, 400))
                if self.reading:
                    chip.spawn(self.read_all_the_time())
                await self.do_reset()
                await delay(300)
                self.chain.scans.clear()                                # in the first state nobody knows what was in the chain
                self.checker.scans.clear()
                assert all(v.rule == "IR-CAP" for v in chip.report.violations), chip.report.violations
                chip.report.violations.clear()
                for _ in range(steps):
                    await delay(pick.choice((0.001, pick.uniform(0, 100), pick.uniform(0, 30_000))))
                    kind = pick.choices(KINDS, (3, 12, 24, 1.5, 1.5, 2, 4, 2, 2, 1))[0]
                    cover_pair(self.before, kind)
                    self.now = kind
                    await getattr(self, "do_" + kind.replace(" ", "_"))()
                    self.before = kind
                    await self.compare()
        finally:
            jtag.MAX_PAIRS = longest

    def __str__(self):
        return (f"seed {self.seed}: cluster {self.cluster} thread {self.thread}, div {self.div} mid {self.mid}, {self.devices} devices, "
                f"TDO after {self.delay_ns:.1f} ns, pull {self.pull}, neighbours {self.neighbours}, reading {self.reading}")


@cocotb.test()
async def sessions(dut):
    failed = []
    for seed in range(SEED, SEED + SESSIONS):
        session = Session(dut, seed)
        text = str(session)
        print(f"session {text}", flush=True)
        try:
            await session.run(12 if RTL else 60)
        except Exception as error:
            failed.append(seed)
            print(f"FAILED {text}\n   {session.now} after {session.before}: {type(error).__name__}: {str(error)[:400]}", flush=True)
    print(f"known faults seen: {dict(known)}", flush=True)
    assert not failed, f"{len(failed)} of {SESSIONS} sessions failed: {failed}"


# ---- faults that were found, each as the smallest case. FOUND=1 runs them, and they fail until somebody corrects it -------
@cocotb.test(skip=not os.getenv("FOUND"))
async def first_list_cut(dut):
    """A scan of 2,000 bits needs two lists. RUN 0 and 1 in the first one: the driver returns data, and no error.

    The thread writes FLAG_INSIDE (2) to say that it was cut, and the driver has written the same 2 to say that more lists follow."""
    board = Board()
    program = jtag.add(board)
    async with Chip(dut, {"uio0": 0, "uio1": 1, "uio2": 2, "ui3": 3}) as chip:
        await chip.load(board, {0: program})
        pins = [chip.wire(name, 0 if name == "ui3" else None) for name in ("uio0", "uio1", "uio2", "ui3")]
        chip.spawn(Tap(pins, Timebase(), idcode=0x12345001).run())
        await delay(100)
        value = random.Random(1).getrandbits(2000)

        def scan(link):
            j = jtag.Jtag(link)
            j.reset()
            j.scan_ir(0xF, 4)
            try:
                return j.scan_dr(value, 2000)
            except jtag.JtagError as error:
                return str(error)

        whole = await chip.host(scan)
        assert whole == value << 1 & (1 << 2000) - 1
        job = chip.spawn(chip.host(scan))
        await chip.wire("uio0").rising()
        await delay(640_000)                                            # the first list begins after 620 us
        await chip.stop(0)
        await chip.start(0)
        got = await job
        assert isinstance(got, str), f"no error, and {(got ^ whole).bit_count()} of 2000 bits are wrong"
