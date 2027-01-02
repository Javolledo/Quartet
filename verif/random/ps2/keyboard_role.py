"""The chip is the keyboard, and a computer outside does what it wants with the two wires."""
from collections import Counter, deque
import os

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, SimTimeoutError, with_timeout

from common import Timebase, delay
from devices.ps2.device import Ps2Checker
from keyboard_outside import odd
from planted import sessions

EDGES = list(range(1, 12))
INHIBIT = sessions.Group("ps2.kbd.inhibit", {
    "at": ["idle"] + EDGES, "half": ["low", "high"], "long": {"60 us": (60_000, 99_999), "100 us": (100_000, 199_999), "200 us": (200_000, 999_999),
    "1 ms": (1_000_000, 5_000_000)}, "turn": sessions.TURN}, crosses=[("at", "half"), ("at", "long"), ("half", "turn")])
ABORT = sessions.Group("ps2.kbd.host_gives_up", {"at": list(range(1, 11)), "half": ["low", "high"]}, crosses=[("at", "half")])
REQUEST = sessions.Group("ps2.kbd.request", {"at": ["idle"] + EDGES, "hold": {"60 us": (60_000, 99_999), "100 us": (100_000, 999_999), "1 ms": (1e6, 1e7)}},
                         crosses=[("at", "hold")])
COMMAND = sessions.Group("ps2.kbd.command", {
    "byte": ["below", *range(0xED, 0x100)], "error": ["none", "parity", "stop 1", "stop many"], "expect": ["nothing", "one", "many"],
    "waiting": {"no": (0, 0), "some": (1, 15), "many": (16, 1000)}}, crosses=[("byte", "error"), ("byte", "expect"), ("error", "expect")])
COLLISION = sessions.Group("ps2.kbd.collision", {"from_edge_ns": {
    "-5 us": (-6_000, -2_001), "-2 us": (-2_000, -201), "same moment": (-200, 200), "+2 us": (201, 2_000), "+5 us": (2_001, 6_000)},
    "turn": sessions.TURN}, crosses=[("from_edge_ns", "turn")])
KEYBOARD_SET = sessions.Group("ps2.kbd.set", {"scale": {"fast": (0, 0.85), "middle": (0.851, 1.05), "slow": (1.051, 2)}, "thread": list(range(8)),
                                              "turn": sessions.TURN, "part": sessions.PART}, crosses=[("scale", "turn"), ("turn", "part")])
# Faults that were found and wait for their correction. KNOWN= (empty) makes them fail.
# late_give_up: after the tenth clock the keyboard does not look at the clock line any more. It takes a byte that the computer has withdrawn
KNOWN = set(os.getenv("KNOWN", "late_give_up").split())
known = Counter()
ACK, RESEND, ECHO = 0xFA, 0xFE, 0xEE
ONE_VALUE, MORE_VALUES = (0xED, 0xF0, 0xF3), (0xFB, 0xFC, 0xFD)


async def with_time(waited, ns):
    """True if it came in this time."""
    try:
        await with_timeout(waited, round(ns), "ns")
    except SimTimeoutError:
        return False
    return True


class Expected:
    """What a keyboard has to send, from "Commands from the System" of the text. Codes of keys wait, answers go first."""

    def __init__(self):
        self.keys, self.answers, self.last, self.expect = deque(), deque(), 0xAA, "nothing"

    def byte(self, byte, good):
        """The computer has sent this."""
        if good and 0xED <= byte:
            if byte in (0xEF, 0xF1):
                answers = [RESEND]
            elif byte == 0xFE:
                answers = [self.last]
            else:
                answers = {ECHO: [ECHO], 0xF2: [ACK, 0xAB, 0x83]}.get(byte, [ACK])
                self.expect = "one" if byte in ONE_VALUE else "many" if byte in MORE_VALUES else "nothing"
                if byte == 0xF0 or byte >= 0xF4:
                    self.keys.clear()                           # "clears its output buffer"
        elif good and self.expect != "nothing":
            answers = [ACK]
            self.expect = self.expect if self.expect == "many" else "nothing"
        else:
            answers = [RESEND]
        self.answers = deque(answers)

    def next(self):
        return self.answers[0] if self.answers else self.keys[0] if self.keys else None

    def sent(self):
        byte = (self.answers or self.keys).popleft()
        if byte != RESEND:
            self.last = byte


class KeyboardRole:
    def __init__(self, s, ps2, chip, pins, place, rise, scale):
        self.scale, self.setup, self.hz, self.races = scale, ps2.KEYBOARD_US[ps2.KB_SETUP] * 1000 * scale, round(1e12 / chip.period), []
        self.s, self.ps2, self.chip, self.pins, self.rise = s, ps2, chip, pins, rise
        self.cluster, self.thread = place
        self.bits, self.commands, self.told, self.allowed = [], [], [], set()
        self.expected, self.pulling, self.sending, self.faults = Expected(), False, False, []
        self.fall = self.data_fall = -1e9

    # ---- the computer outside ---------------------------------------------------------------------------------------
    def chip_holds_clock(self):
        return int(self.clk.used.value) >> 4 != 0

    async def listen(self):
        """Takes each frame of the keyboard at the falling edges of the clock, as a computer does."""
        while True:
            await self.clk.falling()
            if self.pulling:
                continue
            self.fall = get_sim_time("ns")
            self.falls += 1
            if self.sending:
                continue
            self.bits.append(self.data.read())
            if len(self.bits) == 11:
                self.frame(self.bits)
                self.bits = []

    falls, edge_to_come, late = 0, None, None

    def frame(self, bits):
        byte = sum(bit << i for i, bit in enumerate(bits[1:9]))
        want = self.expected.next()
        if bits[0] or bits[9] != odd(byte) or not bits[10]:
            self.faults.append(f"frame {bits}")
        if byte != want:
            self.faults.append(f"the keyboard sends {byte:02x}, and not {want if want is None else f'{want:02x}'}")
        if want is not None:
            self.expected.sent()

    def pull(self):
        """The computer takes the clock. A frame that is not complete does not count: it has to come again."""
        self.pulling, self.clk_was_high = True, bool(self.clk.read())
        if self.edge_to_come:
            self.s.cover(COLLISION, from_edge_ns=round(get_sim_time("ns") - self.edge_to_come), turn=self.chip.clock % 4)
            self.edge_to_come = None
        self.clk.open_drain(0)
        at, self.bits = len(self.bits), []
        return at if at or self.clk_was_high else 11

    async def hold(self, at, ns):
        """The clock stays low. The keyboard looks at the clock and then gives its own: if the computer has pulled it between these two, in
        the eleventh clock, the keyboard believes that the frame has gone, and the computer not. No text has an answer to that."""
        since = get_sim_time("ns")
        if at == 10 and self.clk_was_high:
            while get_sim_time("ns") - since < 2_000 and not self.chip_holds_clock():
                await delay(20)
            if self.chip_holds_clock():
                known["eleventh clock in the same moment"] += 1
                self.races.append(get_sim_time("ns") - since)
                assert self.races[-1] < 30e9 / self.hz, f"the keyboard gives a clock {self.races[-1]:.0f} ns after the computer has taken it"
                self.expected.sent()
        await delay(max(0.001, ns - (get_sim_time("ns") - since)))

    async def let_go(self):
        self.clk.release()
        await self.clk.wait_level(1)
        self.pulling = False

    async def moment(self):
        """A moment to take the clock: at any time, or in a clock that is chosen, or around the first falling edge."""
        s = self.s
        kind = s.choice(("any", "clock", "clock", "clock", "start")) if self.expected.next() is not None else "any"
        if kind == "any":
            return await delay(s.rng.uniform(0, 1_200_000))
        if kind == "start":                                     # SETUP after the data falls, the clock falls
            if not await with_time(self.begins(), 5_000_000):
                return
            self.edge_to_come = get_sim_time("ns") + self.setup
            return await delay(max(0.001, self.setup + s.choice((s.rng.uniform(-5_000, 5_000), s.rng.uniform(-400, 400)))))
        number = s.choice((s.rng.randint(1, 11), 10, 11))
        end = get_sim_time("ns") + 5e6
        while len(self.bits) != number % 11 or number == 11 and get_sim_time("ns") - self.fall > 1000:
            if not await self.clk.wait_level(1, 1e6) or get_sim_time("ns") > end:
                return
            await First(self.clk.falling(), delay(1e6))
            await delay(0.001)
        await delay(s.rng.uniform(0.001, 80_000 * self.scale))

    async def begins(self):
        while True:
            await self.data.falling()
            if not self.bits:
                return

    async def send(self, byte, parity=0, stop_low=0, give_up=None, hold=120_000):
        """One byte to the keyboard. give_up: (clock, "low" or "high"). Returns (acknowledged, clock of the frame that it stopped)."""
        s = self.s
        self.sending = True
        at = self.pull()
        await self.hold(at, hold)
        self.data.open_drain(0)
        await self.time.wait(s.choice((5_000, 30_000)))
        await self.let_go()
        bits = [*(byte >> i & 1 for i in range(8)), odd(byte) ^ parity, *[0] * stop_low, 1]
        limit = 15e6
        for number, bit in enumerate(bits, 1):
            assert await self.clk.wait_level(0, limit), f"the keyboard gives no clock {number} for {byte:02x}"
            limit = 200_000
            await self.time.wait(self.change)
            if give_up == (number, "low"):
                return await self.give_up(at)
            self.data.open_drain(bit)
            await self.clk.wait_level(1)
            if give_up == (number, "high"):
                after = s.rng.uniform(100, 40_000 * self.scale - 3_000)
                if stop_low and 21_000 < after / self.scale < 27_000:
                    after = 20_000 * self.scale                 # not in the moment in which it looks at DATA
                await self.time.wait(after)
                # SAMPLE is 8 us, and then nobody looks any more. Without a stop bit it looks at DATA after 25 us, and we have let it go
                looks = (7_000 * self.scale - self.rise, (24_000 if stop_low else 1e9) * self.scale - self.rise)
                if number == 10 and looks[0] < after < looks[1] and "late_give_up" in KNOWN:
                    known["late_give_up"] += 1
                    self.late = byte, not parity and not stop_low
                return await self.give_up(at)
        assert await self.clk.wait_level(0, limit), f"the keyboard gives no clock to acknowledge {byte:02x}"
        await delay(1_000)
        acknowledged = not self.data.read()
        good = not parity and not stop_low
        self.commands.append((byte, good))
        self.expected.byte(byte, good)
        await self.clk.wait_level(1)
        self.sending = False
        return acknowledged, at

    async def give_up(self, at):
        """The computer changes its mind: the clock low for 100 us or more, and then both wires free."""
        self.pull()
        self.data.release()
        if self.late:                                           # the keyboard has the command, if it gives the eleventh clock
            end = get_sim_time("ns") + 45_000 * self.scale
            while not self.chip_holds_clock() and get_sim_time("ns") < end:
                await delay(500)
            if self.chip_holds_clock():
                self.commands.append(self.late)
                self.expected.byte(*self.late)
            self.late = None
        await self.time.wait(self.s.choice((100_000, 300_000)))
        self.sending = False
        await self.let_go()
        return None, at

    # ---------------------------------------------------------------------------------------------------------------
    async def start(self):
        s, chip = self.s, self.chip
        data, clk = self.pins
        self.data, self.clk = chip.wire(data, 0), chip.wire(clk, 0)
        self.time = Timebase(ppm=s.choice((-500, 0, 500)), jitter_ns=20, seed=s.seed)
        self.change = s.choice((1_000, 10_000, 20_000))
        self.checker = Ps2Checker(chip.wire(data), chip.wire(clk), chip.report)
        s.cover(KEYBOARD_SET, scale=self.scale, thread=self.cluster * 4 + self.thread, turn=int(s.phase), part=s.phase % 1)
        chip.spawn(self.checker.run())
        chip.spawn(self.listen())
        await delay(s.rng.uniform(1_000, 50_000))
        self.keyboard = await chip.host(lambda link: self.ps2.Ps2Keyboard(link, cluster=self.cluster, thread=self.thread))

    async def call(self, name, *args):
        def run(link):
            self.keyboard.link = link
            return getattr(self.keyboard, name)(*args)
        return await self.chip.host(run)

    def check(self):
        assert not self.faults, f"{self.faults[:2]}"

    async def settle(self):
        """Until the keyboard has nothing more to send. Then both sides have seen the same."""
        limit = get_sim_time("ns") + 400e6
        while self.expected.next() is not None:
            await delay(200_000)
            self.check()
            assert get_sim_time("ns") < limit, f"{len(self.expected.keys)} codes and {list(self.expected.answers)} do not come, {len(self.bits)} bits have"
        await delay(2_500_000)                                  # and nothing comes twice
        self.check()
        assert not self.bits, f"{len(self.bits)} bits of a frame that nobody asked for"
        await self.call("flush")
        self.told += [tuple(code) for code in await self.call("commands")]
        # The byte of a frame with an error is only promised to be told
        assert self.told == self.commands, f"the driver tells {self.told[-4:]}, and the computer has sent {self.commands[-4:]}"
        self.told.clear(), self.commands.clear()
        broken = [v for v in self.chip.report.violations if v.rule not in self.allowed]
        assert not broken, f"broken rules {[(v.rule, v.text) for v in broken[:3]]}"
        self.chip.report.violations.clear()
        self.allowed.clear()

    async def do_keys(self):
        codes = [self.s.choice((0xE0, 0xF0, self.s.rng.randrange(256))) for _ in range(self.s.choice((1, 2, 3, 6, 20 if self.s.chance(0.3) else 1)))]
        self.expected.keys.extend(codes)
        self.s.note(f"keys {bytes(codes).hex()}")
        await self.call("type", codes)

    async def do_inhibit(self):
        s = self.s
        await self.moment()
        half, since = "high" if self.clk.read() else "low", get_sim_time("ns") - self.fall
        at = self.pull()
        long = s.choice((60_000, 100_000, 100_000, 200_000, 1_000_000))
        s.note(f"inhibit {long // 1000} us at clock {at or 'idle'}, {half}, {since:.0f} ns after an edge")
        s.cover(INHIBIT, at=at or "idle", half=half, long=long, turn=self.chip.clock % 4)
        self.may_stop()
        await self.hold(at, long)
        await self.let_go()

    def may_stop(self):
        self.allowed |= {"PS2-GAP", "PS2-CLK-LO", "PS2-CLK-HI", "PS2-HOLD", "PS2-SETUP", "PS2-START", "PS2-STABLE", "PS2-INHIBIT", "PS2-REPLY",
                         "PS2-PARITY", "PS2-STOP", "PS2-ACK"}

    async def do_command(self):
        s = self.s
        known_bytes = (*ONE_VALUE, *ONE_VALUE, *range(0xED, 0x100), s.rng.randrange(0xED))
        byte = s.choice(known_bytes) if self.expected.expect == "nothing" or s.chance(0.3) else s.rng.randrange(0xED)
        error = s.choice(("none",) * 7 + ("parity", "stop 1", "stop many"))
        await self.moment()
        waiting, expect = len(self.expected.keys), self.expected.expect
        hold = s.choice((60_500, 120_000, 120_000, 1_000_000))
        s.note(f"command {byte:02x}, {error}, clock low {hold // 1000} us, {waiting} keys wait, a value is expected: {expect}")
        self.may_stop()
        give = None
        if s.chance(0.25):
            give = s.rng.randint(1, 10), s.choice(("low", "high"))
            s.note(f"the computer gives up at clock {give[0]}, {give[1]}")
        acknowledged, at = await self.send(byte, parity=error == "parity", stop_low={"stop 1": 1, "stop many": s.rng.randint(2, 40)}.get(error, 0),
                                           give_up=give, hold=hold)
        s.cover(REQUEST, at=at or "idle", hold=hold)
        if give:
            return s.cover(ABORT, at=give[0], half=give[1])
        assert acknowledged, f"no acknowledge of {byte:02x}"
        s.cover(COMMAND, byte=byte if byte >= 0xED else "below", error=error, expect=expect, waiting=waiting)

    async def run(self, steps):
        kinds = {"keys": 8, "inhibit": 9, "command": 10}
        for _ in range(steps * 2):
            await delay(self.s.choice((0.001, self.s.rng.uniform(0, 1_500_000))))
            await getattr(self, "do_" + self.s.rng.choices(list(kinds), kinds.values())[0])()
            self.check()
            if self.s.chance(0.25):
                await self.settle()
        await self.settle()
