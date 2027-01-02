"""Random sessions of the chip as a JTAG device, at any place of a chain. PLAN.md has the requirements (T1 to T24).

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/jtag_target

The reference is the chain of verif/random/jtag/reference.py, written from the standard. It has nothing of the soft_tap.py of the example."""
from collections import deque
import os
from pathlib import Path
import sys

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board, BoardError

sys.path.append(str(Path(__file__).resolve().parents[1]))
from planted import clear_memory, driver, load, sessions     # noqa: E402

PLANTS = {
    "one_bit_late": (None, None, None),                 # the chain of the test has one bit more in the chip
    "update_twice": (None, None, None),                 # the reference counts each Update-DR of the chip once too often
    "old_value": ("jtag_target.py", "[*seed, buffer, row + 1]", "[seed[0], 0, buffer, row + 1]"),   # one half of a new value is lost
}
target = driver("jtag_target", PLANTS)
chain = load("chain_reference", Path(__file__).resolve().parents[1] / "jtag/reference.py")
RTL = os.getenv("CHIP") == "rtl"
SHORT, LONG = 34, 52                                    # clocks of the chip in one of TCK, from the README
OUTPUT_NS = 67

WIDTHS = {"1": 1, "2-15": (2, 15), "16": 16, "17-31": (17, 31), "32": 32, "33-63": (33, 63), "64": 64}
STEP = sessions.Group("jtag_target.step", {"state": list(chain.STATES), "tms": [0, 1]}, crosses=[("state", "tms")])
SCAN = sessions.Group("jtag_target.scan", {
    "column": ["ir", "dr"], "register": ["ir", "IDCODE", "BYPASS", "unused", "plain", "keep", "box"], "width": WIDTHS,
    "length": ["zero", "shorter", "equal", "longer"], "place": ["alone", "first", "middle", "last"], "from": ["idle", "select"]},
    crosses=[("register", "length"), ("width", "length"), ("register", "place"), ("column", "from")])
PAUSE = sessions.Group("jtag_target.pause", {"column": ["ir", "dr"], "after": {"none": (0, 0), "1": 1, "2-15": (2, 15), "16": 16, "17-31": (17, 31),
                       "32": 32, "more": (33, 1000)}, "clocks": {"1": 1, "some": (2, 20), "many": (21, 200)}}, crosses=[("column", "after")])
RESET = sessions.Group("jtag_target.reset", {"how": ["five ones", "TRST", "power-up", "thread stopped"], "state": list(chain.STATES),
                       "home": ["IDCODE", "BYPASS"]}, crosses=[("how", "state"), ("how", "home")])
STOP = sessions.Group("jtag_target.tck_stop", {"state": list(chain.STATES), "level": ["low", "high"], "moving": [True, False]},
                      crosses=[("state", "level"), ("level", "moving")])
RATE = sessions.Group("jtag_target.rate", {"clocks": {"limit": (34, 36), "near": (36.001, 60), "middle": (60.001, 300), "slow": (300.001, 5000)},
                      "duty": {"30 %": (0, 35), "50 %": (36, 64), "70 %": (65, 100)}, "window": [True, False], "turn": sessions.TURN},
                      crosses=[("clocks", "duty"), ("clocks", "turn"), ("clocks", "window")])
HOST = sessions.Group("jtag_target.host", {"call": ["write", "read", "send", "receive"], "state": list(chain.STATES)}, crosses=[("call", "state")])
WRITTEN = sessions.Group("jtag_target.capture", {"value": ["old", "new", "the only one"], "width": WIDTHS}, crosses=[("value", "width")])
BOX = sessions.Group("jtag_target.box", {"room": [True, False], "word": [True, False], "keep": [True, False], "have": [True, False]},
                     crosses=[("room", "word"), ("keep", "have")])
SETTINGS = sessions.Group("jtag_target.set", {
    "ir_width": {"2": 2, "3-8": (3, 8), "9-16": (9, 16), "17-31": (17, 31), "32": 32}, "thread": list(range(8)), "trst": [True, False],
    "long": [True, False], "box": [True, False], "neighbours": [True, False], "turn": sessions.TURN, "part": sessions.PART},
    crosses=[("long", "box"), ("turn", "part")])


class Ours(chain.Device):
    """The chip, as the reference sees it. `values`: what Capture may give for each register: one value, or two while the host writes."""

    def __init__(self, tap):
        self.tap, self.names = tap, {code: name for name, code in tap.codes.items()}
        super().__init__(tap.ir_width, {}, tap.codes["BYPASS" if tap.idcode is None else "IDCODE"])
        self.values = {name: [r.value] for name, r in tap.registers.items()}
        self.updates = {name: [(0, None)] for name in tap.registers}          # (number, the values that it can have) of each Update
        self.waits = None                                                     # the options of a Capture that is not decided
        self.shown = self.wild = 0
        self.to_host, self.to_controller, self.captures = [], deque(), []
        self.writing, self.mixed, self.count = None, False, 0

    @property
    def name(self):
        return self.names.get(self.ir, "BYPASS")

    def width(self):
        return 1 if self.name == "BYPASS" else 32 if self.name == "IDCODE" else self.tap.registers[self.name].width

    def capture(self):
        name, width = self.name, self.width()
        self.waits, self.out = None, []
        if name in ("BYPASS", "IDCODE"):
            value = 0 if name == "BYPASS" else self.tap.idcode
        elif name == self.tap.mailbox:
            self.waits = (name, None)
            return [None] * width
        else:
            options = self.values[name]
            if len(options) > 1:
                self.waits = (name, list(options))
                same = [all(v >> i & 1 == options[0] >> i & 1 for v in options) for i in range(width)]
                return [options[0] >> i & 1 if same[i] else None for i in range(width)]
            self.captures.append((name, "the only one"))
            value = options[0]
        cells = [value >> i & 1 for i in range(width)]
        return cells + [0] if sessions.PLANT == "one_bit_late" and name == "BYPASS" else cells

    def sees(self, bit):
        """A bit that came out at TDO of the chip, in Shift-DR."""
        self.out.append(bit)
        if not self.waits or len(self.out) != self.width():
            return
        (name, options), value = self.waits, sum(b << i for i, b in enumerate(self.out))
        if options is None:
            return self.box_shows(value)
        assert value in options, f"{name} gives 0x{value:x}: it is none of {[hex(v) for v in options]}"
        self.captures.append((name, "new" if value == options[-1] else "old"))
        self.waits = None
        if self.writing != name:
            self.values[name] = [value]

    def box_shows(self, value):
        self.shown = value >> 16
        if self.shown & 2:
            assert self.to_controller, f"the mailbox gives 0x{value & 0xFFFF:04x}, and the host has sent nothing"
            assert value & 0xFFFF == self.to_controller[0], f"the mailbox gives 0x{value & 0xFFFF:04x}, and the next word is 0x{self.to_controller[0]:04x}"

    def update(self, cells):
        name = self.name
        if name in ("BYPASS", "IDCODE"):
            return
        value = None if None in cells else sum(b << i for i, b in enumerate(cells))
        if name == self.tap.mailbox:
            if len(self.out) < 18 or value is None:
                self.wild += 1                                  # nobody has seen the flags, so nobody knows if the answer counts
                return
            answer = value >> 16 & self.shown
            if answer & 1:
                self.to_host.append(value & 0xFFFF)
            if answer & 2:
                self.to_controller.popleft()
            return
        # A short scan can leave bits of a value that the host was changing: then there are two possible ones
        found, n = [value], len(self.out)
        if value is None:
            found = [v for v in self.waits[1] if all(v >> i & 1 == bit for i, bit in enumerate(self.out))]
            found = [sum((v >> i + n & 1 if c is None else c) << i for i, c in enumerate(cells)) for v in found]
        for _ in range(2 if sessions.PLANT == "update_twice" else 1):
            self.count += 1                                     # one number for all the registers together
            self.updates[name].append((self.count, found))
        if self.tap.registers[name].keep:
            # A value of the host that waits for the end of the scan comes after this one
            # With a call of the host at the same time nobody knows which one is the last, until the next Capture shows it
            self.values[name] = found if self.writing != name else [*found, self.values[name][-1]]
            self.mixed |= self.writing == name


class Talk:
    def __init__(self, dut, s):
        self.dut, self.s = dut, s
        self.clusters = 1 if RTL else s.choice((1, 2))
        self.cluster, self.thread = s.rng.randrange(self.clusters), s.rng.randrange(4)

    def registers(self):
        s = self.s
        while True:
            ir_width = s.choice((2, 32, s.rng.randint(3, 8), s.rng.randint(3, 8), s.rng.randint(9, 16), s.rng.randint(17, 31)))
            found, long, self.box = {}, s.chance(0.35), s.chance(0.35)
            code = lambda: s.rng.randrange((1 << ir_width) - 1)                                    # noqa: E731
            for n in range(s.rng.randint(1, 4)):
                width = s.choice((1, s.rng.randint(2, 15), 16, s.rng.randint(17, 31), 32))
                found[f"r{n}"] = target.Register(code(), width, s.rng.getrandbits(width), keep=s.chance(0.5))
            if long:
                width = s.choice((64, s.rng.randint(33, 63)))
                found["long"] = target.Register(code(), width, s.rng.getrandbits(width))
            if self.box:
                found["box"] = target.Mailbox(code())
            try:
                tap = target.Tap(ir_width, None if s.chance(0.2) else s.rng.getrandbits(31) << 1 | 1, code(), found)
            except ValueError:
                continue
            self.slow = long or self.box
            return tap

    # ---- one clock of TCK -----------------------------------------------------------------------------------------
    async def pulse(self, tms, tdi=0):
        """One clock. All that the chip does with TDO is compared with the reference, from 67 ns after the falling edge."""
        s, time = self.s, self.time
        state, place = self.chain.state, self.place
        cells = self.chain.cells[place]
        expected = cells[0] if state.startswith("shift") else "free"
        shift = state == "shift_dr"
        if s.chance(self.stops):
            await self.stand_still("low", state)
        if self.window:                                         # outside of 17 ns before and after the edge both wires are wrong
            self.ms.drive(1 - tms)
            self.di.drive(1 - tdi)
            await time.wait(self.low - 18)
        self.ms.drive(tms)
        self.di.drive(tdi)
        await time.wait(18 if self.window else self.low)
        driven, bit = int(self.do.used.value) != 0, self.do.read()
        assert driven == (expected != "free"), f"TDO is {'driven' if driven else 'released'} in {state}"
        if driven:
            assert expected is None or bit == expected, f"TDO is {bit} and not {expected} in {state}, {self.ours.name}, bit {len(self.ours.out)}"
            if shift:
                self.ours.sees(bit)
        late = self.changed - self.fall
        assert self.changed < self.rise or late <= OUTPUT_NS, f"TDO moves {late:.1f} ns after the falling edge of TCK"
        self.ck.drive(1)
        self.rise = get_sim_time("ns")
        if expected is None:                                    # the next devices of the chain get what the chip gave
            cells[0] = bit
        self.chain.step(tms, tdi)
        s.cover(STEP, state=state, tms=tms)
        if self.window:
            await time.wait(18)
            self.ms.drive(1 - tms)
            self.di.drive(1 - tdi)
            await time.wait(self.high - 18)
        else:
            await time.wait(self.high)
        if s.chance(self.stops):
            await self.stand_still("high", state)
        assert self.changed < self.rise, f"TDO moves {self.changed - self.rise:.1f} ns after the rising edge of TCK"
        self.ck.drive(0)
        self.fall = get_sim_time("ns")
        return self.end.read() if state.startswith("shift") else None

    async def stand_still(self, level, state):
        moving = self.s.chance(0.5)
        self.s.cover(STOP, state=self.chain.state, level=level, moving=moving)
        for _ in range(self.s.rng.randint(1, 6)):
            if moving:
                self.ms.drive(self.s.rng.randrange(2))
                self.di.drive(self.s.rng.randrange(2))
            await delay(self.s.rng.uniform(100, 5_000))

    async def watch_output(self):
        while True:
            await ValueChange(self.do.wire)
            self.changed = get_sim_time("ns")

    async def neighbour(self, k, tdi, tdo):
        """Another device of the chain. The reference says what its TDO is after each falling edge."""
        while True:
            await self.ck.falling()
            await delay(9)
            cells = self.chain.cells[k]
            if self.chain.state.startswith("shift") and cells[0] is not None:
                tdo.drive(cells[0])
            else:
                tdo.release()

    # ---- paths ----------------------------------------------------------------------------------------------------
    async def go(self, goal):
        for tms in chain.path(self.chain.state, goal):
            await self.pulse(tms, self.s.rng.randrange(2))

    async def scan(self, bits, ir=False, end=None):
        """A scan with pauses. bits: what goes in, the first one first. It ends in Run-Test/Idle, or in Select-DR-Scan."""
        s, column = self.s, "ir" if ir else "dr"
        where = "select" if self.chain.state == "select_dr" else "idle"
        name = self.ours.name
        await self.go("capture_" + column)
        if not ir:
            self.before = name
        pauses = {s.rng.randrange(len(bits) + 1) for _ in range(s.choice((0, 0, 1, 2)))} if bits else set()
        if not bits:
            await self.pulse(1)
        else:
            await self.pulse(0)
            for n, bit in enumerate(bits, 1):
                last = n == len(bits)
                await self.pulse(int(last or n in pauses), bit)
                if n in pauses and not last:
                    await self.pause(column, n)
                    await self.pulse(1)
                    await self.pulse(0)
        if len(bits) in pauses or not bits and s.chance(0.3):
            await self.pause(column, len(bits))
            await self.pulse(1)
        await self.pulse(1)
        kind = "ir" if ir else name if name in ("IDCODE", "BYPASS", "box") else "keep" if self.tap.registers[name].keep else "plain"
        if kind == "BYPASS" and self.ours.ir != self.tap.codes["BYPASS"] and not ir:
            kind = "unused"
        width = self.tap.ir_width if ir else self.ours.width()
        total = len(bits) - sum(self.others(ir))
        s.cover(SCAN, column=column, register=kind, width=width, place=self.where, **{"from": where},
                length="zero" if not bits else "shorter" if total < width else "equal" if total == width else "longer")
        await self.pulse(s.choice((0, 0, 1)) if end is None else end)

    def others(self, ir):
        """Bits of the other devices in a scan."""
        return [d.ir_width if ir else len(d.capture()) for k, d in enumerate(self.chain.devices) if k != self.place]

    async def pause(self, column, after):
        clocks = self.s.choice((1, 2, self.s.rng.randint(3, 20), self.s.rng.randint(21, 60) if self.s.chance(0.2) else 1))
        self.s.cover(PAUSE, column=column, after=after, clocks=clocks)
        for _ in range(clocks):
            await self.pulse(0, self.s.rng.randrange(2))

    async def select(self, code):
        """An instruction for the chip, and BYPASS or a register for the others."""
        bits = []
        for k, device in enumerate(self.chain.devices):
            value = code if k == self.place else self.s.choice((*device.registers, (1 << device.ir_width) - 1))
            bits += [value >> i & 1 for i in range(device.ir_width)]
        await self.scan(bits, ir=True)

    # ---- what a session does --------------------------------------------------------------------------------------
    async def do_scan(self):
        s, tap = self.s, self.tap
        name = s.choice([n for n in tap.codes if n != "box"] + ["unused"])
        if s.chance(0.75):
            code = tap.codes.get(name, s.rng.randrange(1 << tap.ir_width))
            if code == tap.codes.get("box"):
                code = tap.codes["BYPASS"]
            await self.select(code)
        if self.ours.name == "box":
            return
        for _ in range(s.choice((1, 1, 2, 3))):
            total = self.ours.width() + sum(self.others(False))
            length = s.choice((0, total, total, total, s.rng.randint(1, total), total + s.rng.randint(1, 70)))
            await self.scan([s.rng.randrange(2) for _ in range(length)])

    async def do_walk(self):
        """Any path. Runs of the same level, so that it comes everywhere."""
        s, tms = self.s, 0
        for _ in range(s.rng.randint(5, 80)):
            tms = tms if s.chance(0.6) else 1 - tms
            if self.ours.name == "box" and self.chain.state in ("exit1_dr", "exit2_dr", "select_dr"):
                tms = 1 if self.chain.state == "select_dr" else 0       # the answers of a mailbox need a whole scan
                if self.chain.state == "exit2_dr":
                    await self.go_reset()
                    return
            await self.pulse(tms, s.rng.randrange(2))

    async def go_reset(self):
        s = self.s
        s.cover(RESET, how="five ones", state=self.chain.state, home=self.home)
        if self.ours.name == "box" and self.chain.state in ("shift_dr", "exit1_dr", "pause_dr", "exit2_dr", "capture_dr"):
            self.ours.wild += 1
        for _ in range(5):
            await self.pulse(1, s.rng.randrange(2))
        assert self.chain.state == "reset"

    async def do_reset(self):
        for _ in range(self.s.rng.randint(0, 12)):
            await self.pulse(self.s.rng.randrange(2), self.s.rng.randrange(2))
            if self.ours.name == "box":
                break
        await self.go_reset()
        await self.read_first()

    async def read_first(self):
        """After a reset the first scan gives the IDCODE of each device, or the 0 of its BYPASS."""
        await self.scan([self.s.rng.randrange(2) for _ in range(self.ours.width() + sum(self.others(False)))])

    async def do_trst(self):
        s = self.s
        if self.trst is None:
            return
        for _ in range(s.rng.randint(0, 25)):
            if self.ours.name == "box" and self.chain.state.startswith(("exit", "pause", "shift", "capture")):
                break
            await self.pulse(s.rng.randrange(2), s.rng.randrange(2))
        s.cover(RESET, how="TRST", state=self.chain.state, home=self.home)
        s.note(f"TRST in {self.chain.state}")
        await delay(s.choice((20, s.rng.uniform(70, 5_000))))
        self.trst.drive(0)
        await delay(200)
        assert not int(self.do.used.value), "TDO is driven 200 ns after TRST"
        await delay(s.choice((1, s.rng.uniform(1, 5_000))))
        self.trst.drive(1)
        self.chain.state = "reset"
        for device in self.chain.devices:
            device.ir = device.home
        await delay(9_000)
        self.rise = self.fall = get_sim_time("ns")
        await self.read_first()

    async def do_box(self):
        """Whole scans of the mailbox. What it shows says if the answer counts."""
        s, ours = self.s, self.ours
        if not self.box:
            return
        await self.select(self.tap.codes["box"])
        before = sum(self.others(False)[:self.place]) if self.place else 0
        for _ in range(s.rng.randint(1, 20)):
            keep, have, word = s.chance(0.6), s.chance(0.6), s.rng.getrandbits(16)
            bits = [s.rng.randrange(2) for _ in range(before)]
            bits += [(word | keep << 16 | have << 17) >> i & 1 for i in range(18)]
            bits += [s.rng.randrange(2) for _ in range(sum(self.others(False)) - before)]
            await self.scan(bits)
            s.cover(BOX, room=bool(ours.shown & 1), word=bool(ours.shown & 2), keep=keep, have=have)
            for _ in range(s.choice((0, 0, 12))):
                await self.pulse(0 if self.chain.state == "idle" else int(self.chain.state != "update_dr"))
                if self.chain.state not in ("idle", "update_dr"):
                    break

    async def do_thread_stopped(self):
        """RUN 0 and 1 in any state, with clocks meanwhile. After a reset and clear_errors() all is right again."""
        s, ours = self.s, self.ours
        if self.ours.name == "box":
            return
        await self.go("idle")                                   # a new value waits for the end of a scan
        await self.pause_host()
        for _ in range(s.rng.randint(0, 20)):
            await self.pulse(s.rng.randrange(2), s.rng.randrange(2))
            if self.ours.name == "box":
                await self.go_reset()
        s.cover(RESET, how="thread stopped", state=self.chain.state, home=self.home)
        s.note(f"thread stopped in {self.chain.state}")
        await self.chip.stop(self.thread, self.cluster)
        await delay(s.rng.uniform(10, 20_000))
        await self.chip.start(self.thread, self.cluster)
        await delay(10_000)
        for _ in range(5):                                      # nobody promises what TDO does here
            self.ms.drive(1)
            await self.time.wait(self.low)
            self.ck.drive(1)
            await self.time.wait(self.high)
            self.ck.drive(0)
        self.chain.state = "reset"
        for device in self.chain.devices:
            device.ir = device.home
        await delay(10_000)
        self.rise = self.fall = get_sim_time("ns")
        await self.call("clear_errors")
        ours.count = 0                                          # the thread begins to count again
        for name in ours.updates:
            if name != "box":
                ours.updates[name] = [(0, None)]
                await self.write(name)
        self.host_may_go = True
        await self.read_first()

    # ---- the host -------------------------------------------------------------------------------------------------
    async def call(self, name, *args, **kw):
        def run(link):
            self.target.link = link
            return getattr(self.target, name)(*args, **kw)
        return await self.chip.host(run)

    async def write(self, name):
        """While the call runs, Capture can give the old value or the new one."""
        ours, width = self.ours, self.tap.registers[name].width
        value = self.s.rng.getrandbits(width) if self.writer is None else self.writer.getrandbits(width)
        ours.values[name] = [*ours.values[name], value]
        ours.writing, ours.mixed = name, False
        try:
            await self.call("write", name, value)
        except target.JtagTargetError:                          # TCK stands still, or it is slow. The value comes later
            self.late.add(name)
            while await self.chip.read(self.cluster, self.target._base + target.REQUEST):
                await delay(5_000)
        ours.writing = None
        if not ours.mixed:
            ours.values[name] = [value]

    async def read(self, name):
        ours = self.ours
        first = len(ours.updates[name]) - 1
        number, value = await self.call("read", name)
        # The thread needs up to 254 clocks to give an Update to the host
        recent = ours.updates[name][max(0, first - 3):]
        found = [v for n, v in recent if n & 0xFFFF == number]
        assert found, f"read({name}) gives Update number {number}, and there have been {recent[-1][0]}"
        assert found[0] is None or value in found[0], f"read({name}) gives 0x{value:x}, and Update {number} brought {[hex(v) for v in found[0]]}"

    async def host_at_work(self):
        """Calls of the host at any moment of the scans. It has a generator of its own: how many fit depends on the speed."""
        import random
        rng = self.writer = random.Random(self.s.rng.random())
        names = [n for n in self.tap.registers if n != "box"]
        while True:
            self.host_idle = True
            await delay(rng.choice((500, rng.uniform(1_000, 200_000))))
            if not self.host_may_go:
                continue
            self.host_idle = False
            call = rng.choice(("write", "read", "send", "receive") if self.box else ("write", "read"))
            self.s.cover(HOST, call=call, state=self.chain.state)
            if call == "write":
                await self.write(rng.choice(names))
            elif call == "read":
                await self.read(rng.choice(names))
            elif call == "send":
                await self.send([rng.getrandbits(16) for _ in range(rng.choice((1, 2, 5, 40)))])
            else:
                await self.receive()

    async def send(self, words):
        ours = self.ours
        ours.to_controller.extend(words)                        # the first ones can be read before the call ends
        count = await self.call("send", words)
        for _ in range(len(words) - count):
            ours.to_controller.pop()

    async def receive(self):
        ours = self.ours
        words = await self.call("receive")
        if not ours.wild:
            assert words == ours.to_host[:len(words)], f"the host receives {words[:4]}, and the controller has sent {ours.to_host[:4]}"
        del ours.to_host[:len(words)]

    async def pause_host(self):
        self.host_may_go = False
        while not self.host_idle:
            await delay(1_000)

    async def settle(self):
        """Nobody does anything: then the host has each last value, the number of Updates, and every word."""
        await self.go("idle")
        await self.pause_host()
        await delay(10_000)
        for name in self.tap.registers:
            if name == "box":
                await self.receive()
                assert self.ours.wild or not self.ours.to_host, f"{len(self.ours.to_host)} words have not come to the host"
            else:
                number, _ = await self.call("read", name)
                assert number == self.ours.updates[name][-1][0] & 0xFFFF, \
                    f"{name}: {number} Updates at the host, and {self.ours.updates[name][-1][0]} on the wires"
                await self.read(name)
        await self.call("check_errors")
        for k, kind in self.ours.captures:
            self.s.cover(WRITTEN, value=kind, width=self.tap.registers[k].width)
        self.ours.captures.clear()
        self.host_may_go = True

    # ---------------------------------------------------------------------------------------------------------------
    def pins(self):
        names = self.s.rng.sample([f"ui{i}" for i in range(3, 8)] + [f"uio{i}" for i in range(1, 8)], 4)
        return dict(zip(("tck", "tdi", "tms", "trst"), names)) | {"tdo": "uio0"}

    async def run(self, steps):
        s = self.s
        trst = s.chance(0.5)
        while True:
            self.tap, board, pins, group = self.registers(), Board(self.clusters), self.pins(), s.rng.randrange(4)
            try:
                programs = target.add(board, self.tap, cluster=self.cluster, thread=self.thread, group=group,
                                      pins={k: v for k, v in pins.items() if trst or k != "trst"})
                board.plan()
                break
            except (ValueError, BoardError):                    # it does not fit
                continue
        tap, self.home = self.tap, "BYPASS" if self.tap.idcode is None else "IDCODE"
        neighbours, pair = s.chance(0.5), self.thread // 2
        if neighbours:                                          # with a long register or a mailbox the program goes on in the next page
            sessions.busy_neighbours(board, assemble, [t for t in range(4) if t // 2 != pair and not (self.slow and t == self.thread + 1)], self.cluster, (group + 1) % 4)
        limit = LONG if self.slow else SHORT
        clocks = s.choice((limit * 1.001, limit * 1.001, s.rng.uniform(limit * 1.001, 60), s.rng.uniform(60, 300), s.rng.uniform(300, 1_500)))
        duty = s.choice((0.3, 0.5, 0.7, s.rng.uniform(0.3, 0.7)))
        period = clocks * 1e3 / 60
        self.high, self.low = period * duty, period * (1 - duty)
        self.window, self.stops = s.chance(0.5), s.choice((0, 0.005, 0.03))
        self.time = Timebase(ppm=s.choice((-100, 0, 100)), jitter_ns=s.choice((0, 0.3)), seed=s.seed)
        before, after = s.choice(((0, 0), (0, 1), (1, 0), (1, 1), (2, 1)))
        self.place, self.where = before, "alone" if not before + after else "last" if not before else "first" if not after else "middle"
        s.note(f"cluster {self.cluster} thread {self.thread} group {group} {pins} trst {trst}, ir {tap.ir_width} bits, idcode {tap.idcode}, registers "
               + ", ".join(f"{n}:{r.width}{'k' if r.keep else ''}={tap.codes[n]:x}" for n, r in tap.registers.items()))
        s.note(f"TCK {clocks:.1f} clocks, {duty:.2f} high, window {self.window}, stops {self.stops}, {before} devices after and {after} before, "
               f"phase {s.phase:.3f}, neighbours {neighbours}")
        s.cover(SETTINGS, ir_width=tap.ir_width, thread=self.cluster * 4 + self.thread, trst=trst, long=tap.long is not None, box=self.box,
                neighbours=neighbours, turn=int(s.phase), part=s.phase % 1)
        s.cover(RATE, clocks=clocks, duty=round(duty * 100), window=self.window, turn=int(s.phase))

        others = []
        for _ in range(before + after):
            width = s.rng.randint(2, 9)
            size = s.choice((1, 8, 32, 40))
            others.append(chain.Device(width, {1: [size, s.rng.getrandbits(size), True]}, s.choice((1, (1 << width) - 1))))
        self.ours = Ours(tap)
        self.chain = chain.Chain(others[:before] + [self.ours] + others[before:])
        routes = {name: n for n, name in enumerate([pins[k] for k in ("tck", "tms", "tdi", "tdo", "trst")])}
        free = [name for name in [f"ui{i}" for i in range(3, 8)] + [f"uio{i}" for i in range(1, 8)] if name not in routes]
        between = {free[n]: 5 + n for n in range(before + after)}           # wires from device to device
        async with Chip(self.dut, {**routes, **between}, clusters=self.clusters, ppm=s.choice((-100, 0, 100)),
                        host_hz=s.choice((1e6, 8e6, 8e6))) as chip:
            self.chip = chip
            chip.spawn(s.watch(chip))
            self.ck, self.ms, self.do = chip.wire(pins["tck"], 0), chip.wire(pins["tms"], 0), chip.wire(pins["tdo"])
            # From the controller: `after` devices, the chip, and `before` devices. chain.devices has the one next to TDO first
            wires = list(between)
            self.trst = chip.wire(pins["trst"], 0) if trst else None
            if trst:
                self.trst.drive(1)
            else:
                chip.wire(pins["trst"], 0).drive(s.rng.randrange(2))
            path_in = [*wires[:after], pins["tdi"]]
            self.di = chip.wire(path_in[0], 0)
            for n in range(after):
                chip.spawn(self.neighbour(before + after - n, chip.wire(path_in[n]), chip.wire(path_in[n + 1], 1)))
            path_out = [pins["tdo"], *wires[after:after + before]]
            for n in range(before):
                chip.spawn(self.neighbour(before - 1 - n, chip.wire(path_out[n]), chip.wire(path_out[n + 1], 1)))
            self.end = chip.wire(path_out[-1])
            self.ck.drive(0)
            self.ms.drive(1)
            self.di.drive(0)
            running = s.chance(0.3)
            if running:                                         # TCK runs while the chip gets its program
                clock = chip.spawn(self.free_clock())
            self.changed = self.rise = self.fall = -1e9
            await clear_memory(chip, self.clusters)
            await chip.load(board, {(self.cluster, t): p for t, p in programs.items()})
            await delay(s.rng.uniform(6_000, 10_000))
            if running:
                self.running = False
                await clock
            chip.spawn(self.watch_output())
            self.target = target.JtagTarget(None, tap, cluster=self.cluster, thread=self.thread)
            self.late, self.writer, self.host_may_go, self.host_idle = set(), None, True, True
            self.rise = self.fall = get_sim_time("ns")
            s.cover(RESET, how="power-up", state="reset", home=self.home)
            if running:
                await self.go_reset()
                await self.call("clear_errors")
            await self.read_first()
            if s.chance(0.7):
                chip.spawn(self.host_at_work())
            kinds = {"scan": 14, "walk": 8, "reset": 2, "trst": 3, "box": 6, "thread_stopped": 0.7}
            for _ in range(steps if clocks < 300 else steps // 3):
                await getattr(self, "do_" + s.rng.choices(list(kinds), kinds.values())[0])()
                if s.chance(0.1):
                    await self.settle()
            await self.settle()

    async def free_clock(self):
        self.running = True
        while self.running:
            self.ms.drive(1)
            await self.time.wait(self.low)
            self.ck.drive(1)
            await self.time.wait(self.high)
            self.ck.drive(0)


async def session(dut, s):
    await Talk(dut, s).run(6 if RTL else 50)


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "jtag_target", session, limit_ms=200)
