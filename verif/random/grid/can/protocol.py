"""Every place of a CAN frame where a bit can be wrong, times every place where something else can happen after it.

    COCOTB_TEST_FILTER=grid/rate=500000 .venv/bin/python -B verif/bench/run.py verif/random/grid/can

The random sessions find these places by luck. Here each one comes once. The judge is theirs: `reference.py`, from the standard, looks at every
bit of the chip and at its counters. A test does not stop at the first fault. It lists them all: place of the wrong bit, and the event after it.
"""
import importlib.util
import os
import random
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
SESSIONS = ROOT / "verif/random/can"
sys.path.insert(0, str(SESSIONS))
spec = importlib.util.spec_from_file_location("can_sessions", SESSIONS / "protocol.py")
can_sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(can_sessions)
Monitor, Rig, can, delay, ns = (getattr(can_sessions, name) for name in ("Monitor", "Rig", "can", "delay", "ns"))

from reference import Message, raw_bits, stuff, wire_of

FLAGS = "flag", "passive_flag"
ACK = -9                                            # from the end of `wire_of`: CRC delimiter, acknowledge, its delimiter, 7 bits of EOF
SECOND = [None] + [(place, size) for place in range(17) for size in (1, 6)]     # 6 bits of the flag, 8 of the delimiter, 3 more


def frame(number, size, extended, stuffed):
    """The first frame of this kind with a stuff bit behind its CRC, or without one."""
    for value in range(number, number + 10000):
        m = Message(value, bytes((value + 0x53 * i) & 255 for i in range(size)), extended, dlc=size)
        if stuff(raw_bits(m))[1][-1][1] == stuffed:
            return m


FRAMES = {"short": frame(0x2C5, 0, False, False), "short3": frame(0x15A, 3, False, False), "long": frame(0xA5B3C1, 0, True, False),
          "long3": frame(0x1234567, 3, True, False), "stuffed": frame(0x123, 1, False, True)}
OTHER = Message(0x400, b"")                         # a good frame, after which the program looks at counters that were written from outside


class Notes:
    """What the sessions want to have for their texts and their coverage."""

    def __init__(self, seed):
        self.rng, self.notes = random.Random(seed), []

    def note(self, text):
        self.notes.append(text)
        del self.notes[:-40]

    def cover(self, *_, **__):
        pass


class Grid:
    def __init__(self, rig, tec):
        self.rig, self.bit, self.tec = rig, rig.bit, tec
        for m in (*FRAMES.values(), OTHER):
            rig.all.add(m.plain())
            rig.raws.append(raw_bits(m))

    @property
    def refs(self):
        return self.rig.monitor.refs

    def check(self):
        if self.rig.failure:
            raise self.rig.failure

    async def idle(self):
        """Until the chip has nothing to do. Its counters have to be right then, and all frames be there."""
        rig = self.rig
        for _ in range(600):
            await delay(self.bit)
            self.check()
            if rig.bus.read() and all(r.state == "idle" and r.quiet >= 12 for r in self.refs):
                break
        else:
            rig.monitor.fail("the bus does not come to rest")
        rig.monitor.counted(*rig.monitor.has())
        while rig.expected:
            await rig.take()
        self.check()

    async def prepare(self):
        """Counters that keep the chip in its state for one case more."""
        rig, ref = self.rig, self.rig.ref
        if self.tec <= ref.tec < self.tec + 72 and ref.rec < 72 and len(self.refs) == 1:
            return
        for ref in self.refs:
            ref.tec, ref.rec = self.tec + 8 * bool(self.tec), 0
        await rig.chip.write(0, rig.page + can.TEC, [ref.tec, 0])
        await self.bits(OTHER, False, None, None)
        await self.idle()

    async def bits(self, m, sender, at, second):
        """One frame, with the bit `at` wrong, and after the flag for it the second event. True if there was a flag."""
        rig, bit, wire = self.rig, self.bit, wire_of(m)
        slot, base, cancel = len(wire) + ACK, None, None
        if sender:
            rig.want(m)
            fall = rig.out.falling()
            await rig.host("start", m.identifier, m.data, m.extended)
            if rig.out.read():
                await fall
            cancel = rig.spawn(self.cancel())
        start = ns()
        for i in range(len(wire) + 60):
            if base is None and i and any(r.state in FLAGS for r in self.refs):
                base = i
            hand, flip = 1, False
            if base is None:
                level = wire[i] if i < len(wire) else 1
                if i == slot:
                    level = 0
                    hand = 0 if sender and (at is None or at > slot) else 1
                    flip = i == at and not sender
                elif i == at:
                    hand, flip = (0, False) if level else (1, sender)
                elif not sender:
                    hand = level
            elif second and second[0] <= i - base < second[0] + second[1]:
                hand = 0
            rig.hand.open_drain(hand)
            rig.flip(flip)
            await delay(start + (i + 1) * bit - ns())
            self.check()
            if base is not None and (not second or i - base >= sum(second)) or base is None and i > max(len(wire), at or 0) + 12:
                break
        rig.hand.open_drain(1)
        rig.flip(False)
        if cancel:
            await cancel
        return base is not None

    async def cancel(self):
        await self.rig.host("cancel")
        self.rig.want(None)

    async def again(self):
        """After a fault: a new judge, when the bus is at rest."""
        rig = self.rig
        rig.hand.open_drain(1)
        rig.flip(False)
        rig.watch.cancel()
        await rig.host("cancel")
        await rig.chip.write(0, rig.page + can.TEC, [self.tec + 8 * bool(self.tec), 0])
        rig.hand.open_drain(1)
        await delay(40 * self.bit)
        for level in wire_of(OTHER):
            rig.hand.open_drain(level)
            await delay(self.bit)
        await delay(40 * self.bit)
        while await rig.host("receive"):
            pass
        rig.failure, rig.expected = None, []
        rig.failed.clear()
        rig.monitor = Monitor(rig, rig.reference(*(rig.peek(word) for word in (can.TEC, can.REC))))
        rig.ref.errors = rig.peek(can.ERRORS)
        rig.watch = rig.spawn(rig.monitor.run())

    async def run(self, m, sender, places):
        rig, wrong, cases = self.rig, {}, 0
        for at in places:
            for second in SECOND:
                cases += 1
                try:
                    await self.prepare()
                    await delay(rig.rng.random() * self.bit)            # any phase between the clocks
                    flag = await self.bits(m, sender, at, second)
                    await self.idle()
                    if not flag:
                        break                                           # nothing was wrong, so there is no second event
                except AssertionError as error:
                    wrong.setdefault(at, []).append((second, str(error).partition(": ")[2] or str(error)))
                    await self.again()
        return wrong, cases


def parts(m, part, count):
    """The bits from the start bit to the third one of the intermission."""
    return range(len(wire_of(m)) + 3)[part::count]


@cocotb.test()
@cocotb.parametrize(rate=(500_000, 1_000_000), role=("sender", "receiver"), state=("active", "passive"), kind=tuple(FRAMES), part=range(4))
async def grid(dut, rate, role, state, kind, part):
    """One bit is wrong for the chip, from the start bit to the third one of the intermission: a recessive bit that is dominant, or a dominant one
    that the chip does not see. If that is not an error at once, the frame goes on until it is one. Then others are dominant for 1 or 6 bits, from
    each bit of the flag, of the delimiter and of the first three bits after it on, or not at all. At 1 Mbit/s the limits of `OPEN` are allowed.

    Not here: a second wrong bit in the same frame; the sender that goes on with its frame during a passive flag (`long_passive_flag`); others
    that are dominant for 2 to 5 bits or for more than 6, or from the middle of a bit on; late edges and clocks that are not equal; an
    arbitration against another frame; remote frames; a node that is passive because of REC; bus-off. The random sessions have all of these."""
    m = FRAMES[kind]
    notes = Notes(f"{rate} {role} {state} {kind} {part}")
    c = dict(rate=rate, pins="two", thread=0, neighbours=0, chip_ppm=0, nodes=1, node_ppm=[0, 0, 0], jitter=0, delay=0, tec=0, rec=0, slow_host=500)
    async with Rig(dut, notes, c) as rig:
        test = Grid(rig, 132 if state == "passive" else 0)
        wrong, cases = await test.run(m, role == "sender", parts(m, part, 4))
        names = {at: at - len(wire_of(m)) for at in wrong}
        lines = [f"bit {at} ({names[at]}): {len(found)} of {len(SECOND)}, {found[:int(os.getenv('SHOW', '2'))]}" for at, found in wrong.items()]
        print(f"GRID {rate} {role} {state} {kind} {part}: {sum(map(len, wrong.values()))} of {cases} wrong", *lines, sep="\n    ", flush=True)
        assert not wrong, f"{sum(map(len, wrong.values()))} of {cases} cases: " + "; ".join(lines)
        await rig.check()
