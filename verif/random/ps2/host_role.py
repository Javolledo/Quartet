"""The chip is the host, and a keyboard outside does what it wants."""
from collections import Counter
import os

from cocotb.simtime import get_sim_time

from bench import Chip
from common import Timebase, delay
from devices.ps2.device import Ps2Checker
from keyboard_outside import LOST, Frame, Keyboard, Take
from planted import raises, sessions

# Faults that were found and wait for their correction: the sessions count them and go on. KNOWN= (empty) makes them fail.
# early_answer: command() takes what comes before its byte has gone out for the answer to it
KNOWN = set(os.getenv("KNOWN", "").split())
known = Counter()
EDGES = list(range(1, 12))
FRAMES = sessions.Group("ps2.host.frame", {
    "error": ["none", "parity", "stop", "start"], "in_row": [1, 2, (3, 8), (9, 200)], "byte": {"prefix": [0xE0, 0xE1, 0xF0], "other": (0, 255)}},
    crosses=[("error", "in_row")])
STALL = sessions.Group("ps2.host.stall", {"at": EDGES, "level": ["low", "high"], "long": {"patience": (0, 149_999), "broken": (250_000, 1e7)},
                                          "direction": ["out", "in"]}, crosses=[("at", "level", "long", "direction")])
COLLIDE = sessions.Group("ps2.host.collision", {"at": ["idle"] + EDGES, "result": ["first ours", "first the keyboard's"]}, crosses=[("at", "result")])
SEND = sessions.Group("ps2.host.send", {"result": ["good", "no acknowledge", "no clock"], "late": {"fast": (0, 999), "middle": (1_000, 13_900),
                      "15 ms": (13_901, 15_000), "never": (15_001, 1e6)}}, crosses=[("result", "late")])
COMMAND = sessions.Group("ps2.host.command", {
    "byte": [0xED, 0xEE, 0xF0, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xFF], "answer": ["good", "FE", "parity", "stop", "broken", "none"],
    "part": ["first", "second"], "keys": ["no", "waiting", "bad one"]}, crosses=[("answer", "part"), ("answer", "keys")])
RING = sessions.Group("ps2.host.ring", {"waiting": {"some": (0, 63), "full": (64, 1000)}, "then": ["receive", "send"]}, crosses=[("waiting", "then")])
GLITCH = sessions.Group("ps2.host.glitch", {"wire": ["CLK", "DATA"], "level": ["low", "high"], "where": ["idle", "frame"]},
                        crosses=[("wire", "where")])
HOST_SET = sessions.Group("ps2.host.set", {
    "low": {"30 us": (30_000, 31_700), "middle": (31_701, 47_999), "50 us": (48_000, 50_000)}, "high": {"30 us": (30_000, 31_700),
    "middle": (31_701, 47_999), "50 us": (48_000, 50_000)}, "setup": {"5 us": (5_000, 6_700), "middle": (6_701, 23_999), "25 us": (24_000, 25_000)},
    "thread": list(range(8)), "turn": sessions.TURN, "part": sessions.PART}, crosses=[("low", "high"), ("turn", "part")])


def limits(s, low, high):
    """One of the two limits, or something in the middle."""
    return s.choice((low, high, s.rng.randint(low, high)))


class HostRole:
    def __init__(self, s, ps2, chip, pins, place, rise):
        self.rise = rise
        self.s, self.ps2, self.chip, self.pins = s, ps2, chip, pins
        self.cluster, self.thread = place
        self.got, self.allowed, self.taken = [], set(), 0

    async def start(self):
        s, chip = self.s, self.chip
        data, clk = self.pins
        # The slow pull-up makes the low part longer and the high one shorter. 0.1 us of margin for the jitter of the keyboard
        low, high = limits(s, 30_100, 49_900 - self.rise), limits(s, 30_100 + self.rise, 49_900)
        setup = limits(s, 5_100 + self.rise, min(24_900, high - 7_000))
        sample = s.rng.randint(5_100, 25_000)
        self.keyboard = Keyboard(chip.wire(data, 0), chip.wire(clk, 0), Timebase(ppm=s.choice((-500, 0, 500)), jitter_ns=20, seed=s.seed), low, high,
                                 setup, s.choice((51_000, 55_000, 200_000)), sample, s.choice((10_000, 100_000, 1_000_000)))
        self.keyboard.reply_ns = s.choice((1_000, 200_000, 3_000_000, 19_000_000 if s.chance(0.2) else 50_000))
        self.noise = {"CLK": chip.wire(clk, 1), "DATA": chip.wire(data, 1)}
        self.checker = Ps2Checker(chip.wire(data), chip.wire(clk), chip.report)
        s.note(f"keyboard: {low} ns low, {high} high, {setup} set-up, samples after {sample}, answers after {self.keyboard.reply_ns}")
        s.cover(HOST_SET, low=low, high=high, setup=setup, thread=self.cluster * 4 + self.thread, turn=int(s.phase), part=s.phase % 1)
        chip.spawn(self.checker.run())
        await delay(s.rng.uniform(1_000, 50_000))
        chip.spawn(self.keyboard.run())
        self.host = await chip.host(lambda link: self.ps2.Ps2Host(link, cluster=self.cluster, thread=self.thread))

    async def call(self, name, *args, **kw):
        def run(link):
            self.host.link = link
            return getattr(self.host, name)(*args, **kw)
        return await self.chip.host(run)

    async def fails(self, name, *args, **kw):
        def run(link):
            self.host.link = link
            return raises(self.ps2.Ps2Error, getattr(self.host, name), *args, **kw)
        return await self.chip.host(run)

    async def settle(self, *kinds):
        """Until the keyboard has nothing more to send. Then host and keyboard agree on all that has happened."""
        limit = get_sim_time("ns") + 300e6
        while self.keyboard.queue or self.keyboard.direction:
            await delay(200_000)
            self.got += [tuple(code) for code in await self.call("receive")]
            assert get_sim_time("ns") < limit, f"the keyboard cannot send: {len(self.keyboard.queue)} frames wait"
        await delay(900_000)                                    # a frame that stopped: 200 us of patience and 120 of inhibit
        self.got += [tuple(code) for code in await self.call("receive")]
        expected, events = [], [event for event in self.keyboard.events if event[2:] != ("used",)]
        for event in events:
            # A clock that stays low after our byte has failed can be told once more, as a frame that stopped
            if event[2:] != ("maybe",) or self.got[len(expected):len(expected) + 1] == [LOST]:
                expected.append(event[:2])
        # The byte of a frame with a wrong start, parity or stop is not promised to be right, only that it is told
        mine = [(data, ok) if ok or data is None else ("bad", ok) for data, ok in self.got]
        want = [(data, ok) if ok or data is None else ("bad", ok) for data, ok in expected]
        first = next((i for i, (a, b) in enumerate(zip(mine, want)) if a != b), min(len(mine), len(want)))
        assert mine == want, f"the host has {self.got[first:first + 3]} from number {first} of {len(mine)}, and not {events[first:first + 3]} " \
                             f"(of {len(want)})"
        self.got.clear()
        self.keyboard.events.clear()
        broken = [v for v in self.chip.report.violations if v.rule not in self.allowed]
        assert not broken, f"broken rules {[(v.rule, v.text) for v in broken[:3]]}"
        self.chip.report.violations.clear()
        self.allowed.clear()

    def key(self, error="none", stall=None):
        s = self.s
        byte = s.choice((0xE0, 0xF0, 0xE1, 0, 0xFF, *[s.rng.randrange(256)] * 5))
        if byte in (0xFA, 0xFE):
            byte = 0x1C                                         # never the code of a key, and a command would take it
        if error != "none":
            self.may_stall()                                    # the checker follows the bits, and these mislead it
        return Frame(byte, start=int(error == "start"), parity=int(error == "parity"), stop=int(error != "stop"), stall=stall)

    def may_stall(self):
        self.allowed |= {"PS2-CLK-HI", "PS2-CLK-LO", "PS2-HOLD", "PS2-SETUP", "PS2-GAP", "PS2-START", "PS2-PARITY", "PS2-STOP", "PS2-ACK",
                         "PS2-REPLY", "PS2-STABLE", "PS2-INHIBIT"}

    def stall(self, first=1):
        s = self.s
        at, level = s.rng.randint(1, 11), s.choice(("low", "high"))
        if at < first:
            level = "low"                                       # before the first clock of our byte it is a late start, see SEND
        long = s.choice((s.rng.randint(10_000, 120_000), s.rng.randint(260_000, 2_000_000)))
        return at, level, long

    # ---- what a session does --------------------------------------------------------------------------------------
    async def do_keys(self):
        s = self.s
        count = s.choice((1, 2, 3, s.rng.randint(4, 12)))
        for _ in range(count):
            error = s.choice(("none",) * 9 + ("parity", "stop", "start"))
            self.keyboard.queue.append(self.key(error))
            s.cover(FRAMES, error=error, in_row=count, byte=self.keyboard.queue[-1].byte)
        if s.chance(0.5) and not any(f.start or f.parity or not f.stop for f in self.keyboard.queue):
            self.got += [tuple(code) for code in await self.call("receive", s.rng.randint(1, count))]
        s.note(f"{count} keys")

    async def do_stalled_keys(self):
        """A keyboard that stands still at any edge. Up to 150 us the host waits, and after 200 it tells it."""
        s = self.s
        for _ in range(s.rng.randint(1, 4)):
            self.keyboard.queue.append(self.key())
        stall = self.stall()
        place = s.rng.randrange(len(self.keyboard.queue))
        self.keyboard.queue[place] = self.keyboard.queue[place]._replace(stall=stall)
        self.may_stall()
        s.note(f"stall {stall} in key {place + 1} of {len(self.keyboard.queue)}")
        s.cover(STALL, at=stall[0], level=stall[1], long=stall[2], direction="out")
        await self.settle()

    async def do_send(self):
        """One byte, while the keyboard may be sending."""
        s, keyboard = self.s, self.keyboard
        while keyboard.hangs:                                   # it holds the clock since the last byte, and then send() has to fail
            await delay(20_000)
        byte = s.rng.randrange(256)
        for _ in range(s.choice((0, 1, 2))):
            keyboard.queue.append(self.key())
        busy = bool(keyboard.queue)
        if busy:
            await delay(s.rng.uniform(0, 1_500_000))
        kind = s.choice(("good", "good", "good", "no acknowledge", "late", "never", "stall"))
        replies = [Frame(s.choice((0xFA, 0xEE, 0xAA)), kind="raw reply")]
        late = s.choice((14_900_000, s.rng.randint(1_000_000, 14_900_000))) if kind == "late" or s.chance(0.2) else keyboard.answer
        if kind == "late":
            keyboard.takes.append(Take(replies, late=late))
        elif kind == "stall":
            stall = self.stall(2)
            keyboard.takes.append(Take(replies, stall=stall, late=late))
            self.may_stall()
            s.cover(STALL, at=stall[0], level=stall[1], long=stall[2], direction="in")
            kind = f"stall {stall}"
        elif kind == "never":
            keyboard.takes.append(Take(replies, stall=(1, "high", 1)))
            self.may_stall()
            late = 2e7
        else:
            keyboard.takes.append(Take(replies, acknowledge=kind == "good", late=late))
            self.allowed |= {"PS2-ACK"} if kind != "good" else set()
        self.allowed.add("PS2-REPLY")                           # a key can come before the reply
        arriving = keyboard.queue[0] if keyboard.queue else None
        count, at = len(keyboard.received), keyboard.edge if keyboard.direction == "out" else 0
        s.note(f"send {byte:02x}, {kind}, late {late}, the keyboard is at clock {at} of a frame")
        bad = await self.fails("send", byte)
        broken = kind == "never" or kind == "no acknowledge" or kind.startswith("stall") and stall[2] > 200_000
        # A keyboard that holds the clock in the last pulse has acknowledged already
        if kind.startswith("stall") and stall[0] == 11 and stall[1] == "low" and broken:
            broken = bad
        assert bad == broken, f"send() {'raises' if bad else 'does not raise'}, and the keyboard: {kind}"
        if kind in ("good", "late", "no acknowledge") or not broken:
            assert keyboard.received[count:] == [(byte, True)], f"the keyboard has {keyboard.received[count:]}, and we sent {byte:02x}"
        s.cover(COLLIDE, at=at or "idle", result="first ours" if not at or any(f is arriving for f in keyboard.queue) else "first the keyboard's")
        keyboard.overridden.clear()
        s.cover(SEND, result="good" if not bad else "no acknowledge" if kind == "no acknowledge" else "no clock", late=late // 1000)

    async def do_command(self):
        """command() with everything that can come back. Codes of keys stay for receive(), and no answer does."""
        s, keyboard = self.s, self.keyboard
        await self.settle()
        byte = s.choice((0xED, 0xEE, 0xF0, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xFF))
        if byte in (0xEE, 0xF2):                                # EE is answered with EE, and the two of F2 stay for receive()
            byte = 0xF2
        value = s.rng.randrange(8) if byte in (0xED, 0xF0, 0xF3) else None
        parts = (byte,) if value is None else (byte, value)
        keys = s.choice(("no", "no", "waiting", "waiting", "bad one"))
        for n in range(0 if keys == "no" else s.rng.randint(1, 3)):
            keyboard.queue.append(self.key("parity" if keys == "bad one" and not n else "none"))
        tries, sent, good, silent = s.choice((1, 2, 3, 3)), [], False, False
        keyboard.takes.clear()
        for _ in range(tries):
            good = True
            for number, part in enumerate(parts):
                answer = s.choice(("good",) * 6 + ("FE", "parity", "stop", "broken") + ("none",) * s.chance(0.3))
                s.cover(COMMAND, byte=byte, answer=answer, part=("first", "second")[number], keys=keys)
                reply = Frame(0xFE if answer == "FE" else 0xFA, parity=int(answer == "parity"), stop=int(answer != "stop"), kind="reply",
                              stall=(s.rng.randint(2, 11), "high", 1_000_000) if answer == "broken" else None)
                more = [Frame(0xAB, kind="key"), Frame(0x83, kind="key")] if byte == 0xF2 and answer == "good" else []
                keyboard.takes.append(Take([reply] * (answer != "none") + more))
                sent.append((part, True))
                silent = answer == "none"
                good = answer == "good"
                if not good:
                    break
            if good or silent:
                break
        self.allowed |= {"PS2-PARITY", "PS2-STOP", "PS2-GAP", "PS2-CLK-HI", "PS2-REPLY"}
        self.may_stall()
        if keyboard.queue and (keys == "bad one" and silent):
            # With no reply, a bad-parity key arriving after send() looks like a bad reply (H2, H12)
            while any(f.parity for f in keyboard.queue):
                await delay(200_000)
        elif keyboard.queue and s.chance(0.7):
            await delay(s.rng.uniform(0, 2_000_000))
        plans = list(keyboard.takes)
        count, mark = len(keyboard.received), len(keyboard.events)
        text = [(len(t.replies) and (f"{t.replies[0].byte:02x}", t.replies[0].parity, t.replies[0].stop, t.replies[0].stall)) for t in keyboard.takes]
        s.note(f"command {byte:02x} {value}, tries {tries}, keys {keys}, the answers will be {text}")
        bad = await self.fails("command", byte, value, tries=tries)
        right = bad != good and keyboard.received[count:] == sent
        early = "early_answer" in KNOWN and (keys == "bad one" or any(t.replies and t.replies[0].stall for t in plans))
        if early and not right:
            return await self.forget("early_answer")
        assert bad != good, f"command() {'raises' if bad else 'does not raise'}, and the answers were {text}"
        assert right, f"the keyboard has {keyboard.received[count:]}, and it should be {sent}"
        # command() keeps the answers for itself, except a retried reply after its last try has given up (H5)
        await self.drain()
        skip = [i for i, event in enumerate(keyboard.events) if i >= mark and (event[2:] == ("reply",) or event == LOST)]
        if bad and plans[-1].replies and plans[-1].replies[0].stall:
            last_lost = max((i for i in skip if keyboard.events[i] == LOST), default=-1)
            skip = [i for i in skip if not (i > last_lost and keyboard.events[i][2:] == ("reply",))]
        for i in skip:
            keyboard.events[i] = (*keyboard.events[i][:2], "used")
        try:
            await self.settle()
        except AssertionError:
            if not early:
                raise
            await self.forget("early_answer")

    async def forget(self, fault):
        """A fault that we know: count it, and begin again with empty lists."""
        known[fault] += 1
        self.s.note(f"known fault: {fault}")
        await self.drain()
        await delay(2_000_000)
        await self.call("receive")
        self.got.clear(), self.keyboard.events.clear(), self.keyboard.takes.clear()

    async def drain(self):
        while self.keyboard.queue or self.keyboard.direction:
            await delay(200_000)
            self.got += [tuple(code) for code in await self.call("receive")]

    async def do_full_ring(self):
        """More codes than the ring has, and nobody reads them. None may be lost, and a command still goes out."""
        s, keyboard = self.s, self.keyboard
        await self.settle()
        count = s.rng.randint(60, 75)
        keyboard.queue += [self.key() for _ in range(count)]
        s.note(f"{count} keys that nobody reads")
        await delay(count * 1_150_000 + 2_000_000)
        then = s.choice(("receive", "send"))
        s.cover(RING, waiting=count, then=then)
        if then == "send":
            await self.do_send()

    async def do_glitch(self):
        """A pulse shorter than the filter. Between frames nothing happens. In a frame it is told, and the code comes again."""
        s, keyboard = self.s, self.keyboard
        await self.settle()
        name, where = s.choice(("CLK", "DATA")), s.choice(("idle", "frame"))
        if where == "frame":
            keyboard.queue += [self.key(), self.key()]
            self.may_stall()
        await delay(s.rng.uniform(100_000, 900_000))
        wire = self.noise[name]
        self.may_stall()                                        # the checker takes it for a start bit
        high, inside = bool(wire.read()), keyboard.direction == "out" and keyboard.edge > 0
        s.note(f"a pulse of noise on {name}, {'high' if high else 'low'} before, at clock {keyboard.edge} of a frame")
        s.cover(GLITCH, wire=name, level="high" if high else "low", where="frame" if inside else "idle")
        if not high:
            return                                              # an open drain cannot be pulled up by the noise of this bench
        events, overridden = len(keyboard.events), len(keyboard.overridden)
        wire.open_drain(0)
        await delay(s.rng.uniform(250, 1_800 - self.rise))      # with the pull-up it stays below the 2 us of the filter
        wire.release()
        await delay(600_000)                                    # the host stops the frame if it has seen the pulse, and else it goes on
        if name == "CLK" and inside and len(keyboard.overridden) > overridden:
            keyboard.events.insert(events, LOST)
        if name == "DATA" and inside:
            await self.drain()
            self.got += [tuple(code) for code in await self.call("receive")]
            # A pulse on DATA at the sample edge flips a bit (violating P4); parity or stop reports it (H2, H3)
            if events < len(self.got) and events < len(keyboard.events) and not self.got[events][1] and self.got[events][0] is not None:
                keyboard.events[events] = (keyboard.events[events][0], False, keyboard.events[events][2])
        await self.settle()
        keyboard.overridden.clear()

    async def run(self, steps):
        kinds = {"keys": 6, "stalled_keys": 8, "send": 10, "command": 8, "full_ring": 0.3, "glitch": 3}
        for _ in range(steps):
            await delay(self.s.choice((0.001, self.s.rng.uniform(0, 3_000_000))))
            await getattr(self, "do_" + self.s.rng.choices(list(kinds), kinds.values())[0])()
            if self.s.chance(0.5):
                await self.settle()
        await self.settle()
