"""Random sessions of the SPI controller. PLAN.md has the requirements and the bins, ../common.py what all protocols share.

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/spi

The other end is a device of verif/devices/spi: a target that answers with words that the seed chose, or the flash
memory. The host side is the driver of examples/spi. A listener of its own measures every clock edge.
"""
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[2] / "examples/spi"
sys.path.insert(0, str(EXAMPLE))
spec = importlib.util.spec_from_file_location("sessions", HERE.parent / "common.py")
sessions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sessions)

import spi as lib                                   # noqa: E402  the driver of the example
from bench import Chip                              # noqa: E402
from common import Timebase, delay                  # noqa: E402
from devices.spi import device                      # noqa: E402
from quartet import isa                             # noqa: E402
from quartet.asm import assemble                    # noqa: E402
from quartet.board import Board                     # noqa: E402

HZ = 60_000_000
CLOCK = 1e9 / HZ                        # ns
CUT = ("WORD", "LAG")                   # rules that a transfer breaks when the host stops the thread in its middle

# Errors planted on purpose, QUARTET_PLANT=name: (file of the example, text, text that replaces it).
PLANTS = {
    # the input is sampled one clock early: only a device that answers late shows it
    "early": ("spi.v", "rx_valid <= d[2];", "rx_valid <= d[1];"),
    # the select goes high after every call, also when the host asked to keep it
    "hold": ("spi.s", "        bnz   free\n        hi    CS\nfree:", "        hi    CS\nfree:"),
    # the last word of a burst still says that another one follows
    "more": ("spi.s", "        st    r1, LU.TXC   ; clear MORE for the final word\n", ""),
}
# And one of the device, "answer": the target sends one wrong bit in its fifth word.

MODE = [0, 1, 2, 3]
WIDTH = {"8": 8, "9 to 15": (9, 15), "16": 16, "17 to 31, odd": frozenset(range(17, 32, 2)),
         "18 to 30, even": frozenset(range(18, 32, 2)), "32": 32}
DIV = {"2": 2, "3": 3, "4": 4, "5 to 16": (5, 16), "17 to 256": (17, 256), "257 to 4095": (257, 4095), "4096": 4096}
DATA = {"zeros": "zeros", "ones": "ones", "alternating": "alternating", "one bit": "one bit", "other": "other"}

SETUP = sessions.Group("spi.setup", {
    "mode": MODE, "width": WIDTH, "first bit": ["highest", "lowest"],
    "div": {name: value for name, value in DIV.items() if name != "2"},     # the README names no word for div 2: spi.outside
    "first half": ["half", "shorter", "longer"],
    "answer delay": {"at once": (0, 0.1), "middle": (0.1, 0.9), "at the limit": (0.9, 1)},
    "chip ppm": [-100, 0, 100], "turn": sessions.TURN, "part": sessions.PART,
    "thread": [0, 1, 2, 3], "cluster": [0, 1], "group": [0, 1, 2, 3],
    "input at rest": [0, 1], "others on the wire": [False, True], "neighbours": [False, True],
    "host reads": [False, True],
}, crosses=[("mode", "width"), ("mode", "div"), ("div", "answer delay"), ("mode", "first bit"), ("div", "turn"),
            ("div", "part"), ("mode", "first half"), ("div", "chip ppm"), ("div", "neighbours")])
SELECT = sessions.Group("spi.select", {
    "calls": [1, 2, 3],                 # calls of the host under one select
    "words": {"1": 1, "2": 2, "3 to 16": (3, 16), "17 to 248": (17, 248), "more than a buffer": (249, 2000)},
    "mode": MODE,
    "mode before": MODE,
    "rate": ["the same", "changed in the select", "changed before"],
    "pause": ["none", "between calls", "between buffers"],      # of the clock while the select is low
    "lead": {"under 32 clocks": (0, 32), "32 to 100 clocks": (32, 100), "more": (100, 1e9)},
    "rest before": {"under 100 us": (0, 100), "more": (100, 1e9)},
}, crosses=[("mode before", "mode"), ("calls", "mode"), ("words", "mode"), ("pause", "mode")])
WORD = sessions.Group("spi.word", {"sent": DATA, "received": {**DATA, "nobody drives": "nobody drives"}})
STOP = sessions.Group("spi.stop", {
    "when": ["before the first bit", "in the words", "between two calls of a select", "at rest"],
    "host": ["told", "right data"], "started again": ["in the call", "after the call"],
}, crosses=[("when", "host")])
OUTSIDE = sessions.Group("spi.outside", {"div": [2, 3], "host": ["told", "right data"]}, crosses=[("div", "host")])
FLASH = sessions.Group("spi.flash", {
    "call": ["identity", "status", "read", "program", "erase", "write enable"],
    "length": {"none": 0, "1": 1, "2 to 255": (2, 255), "256": 256, "more than a page": (257, 2000)},
    "place": ["start of the memory", "over a page border", "end of the memory", "other"],
    "mode": [0, 3],
}, crosses=[("call", "mode")])
# Only a program and an erase make the flash busy
BUSY = sessions.Group("spi.busy", {"call": ["program", "erase"], "busy": ["short", "long", "for ever"]},
                      crosses=[("call", "busy")])


def planted(name):
    """A copy of the example with one change. The driver then takes its program and its Verilog from the copy."""
    folder = Path(tempfile.mkdtemp(prefix="plant-"))
    for path in EXAMPLE.glob("spi.*"):
        shutil.copy(path, folder)
    file, old, new = PLANTS[name]
    text = (folder / file).read_text()
    assert old in text, f"the planted error '{name}' no longer fits {file}"
    (folder / file).write_text(text.replace(old, new))
    return folder


# Faults that the sessions found and that nobody has corrected yet, each with its smallest case in faults/protocol.py.
# While a name is here the sessions let it pass, so that they can look for the next one. Take it out to try again.
#   "cut": the thread starts again between two calls of one select, just after the driver has looked for that, or
#          between two buffers of one call, where the driver does not look. CS has gone high, the rest makes a new
#          select, and the host is told nothing
OPEN_FAULTS = sessions.open_faults("cut")


class Scripted(device.Target):
    """A target that answers with the words that the session chose. None: it lets go of the wire for that word."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.answers = []

    def next_word(self, words):
        # asked once more than there are words: after the last one, for a word that never comes
        answer = self.answers.pop(0) if self.answers else None
        if sessions.PLANT == "answer" and answer is not None and len(words) == 4:
            answer ^= 2
        return answer


def kind_of(word, width):
    mask = (1 << width) - 1
    if word == 0:
        return "zeros"
    if word == mask:
        return "ones"
    if word in (0x55555555 & mask, 0xAAAAAAAA & mask):
        return "alternating"
    return "one bit" if word & (word - 1) == 0 else "other"


def draw_word(s, width):
    mask = (1 << width) - 1
    return s.choice((0, mask, 0x55555555 & mask, 0xAAAAAAAA & mask, 1 << s.rng.randrange(width),
                     *[s.rng.getrandbits(width) for _ in range(5)]))


def promised(div, width):
    """True if the README promises this rate for such words: div 4 for all, div 3 for words of 10 to 16 bits or of two
    halves of 10 bits or more. For div 2 it names no word."""
    return div >= 4 or (div == 3 and (10 <= width <= 16 or (width >= 20 and width % 2 == 0)))


def draw_format(s):
    """Mode, word and rate of one select. Most are inside what the README promises, and promised() tells."""
    mode, lsb = s.choice(MODE), s.chance(0.3)
    width = s.choice((8, 8, s.rng.randint(9, 15), 16, s.rng.randrange(17, 32, 2), s.rng.randrange(18, 32, 2), 32))
    div = s.choice((2, 3, 4, 4, 4, s.rng.randint(5, 16), s.rng.randint(5, 16), s.rng.randint(17, 256),
                    s.rng.randint(257, 4095), 4096))
    if width > 16 and width % 2 and div < 4:
        div = 4                         # the driver refuses these: a ValueError, which test_settings has
    mid = s.choice((None, None, s.rng.randint(1, div - 1)))
    return dict(mode=mode, lsb=lsb, width=width, div=div, mid=div // 2 if mid is None else mid)


class Bus:
    """The four wires with a device on them, and everything that went over them."""

    def __init__(self, chip, s, place):
        self.chip, self.s, self.place = chip, s, place
        self.pins = [chip.wire(place[name], 0) for name in ("cs", "sck", "mosi", "miso")]
        self.time = Timebase(ppm=s.choice((-500, 0, 500)), jitter_ns=s.choice((0, 0.3)), seed=s.rng.randrange(1 << 30))
        self.target = self.checker = None
        self.tasks = []
        self.selects = []               # (select falls ns, [(ns, level) of every clock edge], select rises ns)
        self.fmt = None
        self.last_rise = None
        self.live = []                  # the clock edges of the select that is low now
        chip.spawn(self.listen())

    async def listen(self):
        cs, sck = self.pins[0], self.pins[1]
        while True:
            if cs.read():
                await cs.falling()
            fall, edges = get_sim_time("ns"), []
            self.live = edges
            while not cs.read():
                await First(sck.change(), cs.rising())
                if not cs.read():
                    edges.append((get_sim_time("ns"), sck.read()))
            self.selects.append((fall, edges, get_sim_time("ns")))

    def device(self, fmt, answer_ns, flash=None):
        """A target and a checker for this mode and word. The old ones go: they would judge the wires by the old mode."""
        for task in self.tasks:
            task.cancel()
        self.fmt = device.Format(mode=fmt["mode"], width=fmt["width"], lsb=fmt["lsb"])
        if flash is None:
            self.target = Scripted(self.pins, self.time, self.fmt, delay=answer_ns, disable=2)
            # What the controller must keep is that of the flash memory. What the device may take is the window that
            # the README gives, and another device may use the input wire while this one is not selected.
            limits = device.Timing(20, 3, 3, 50, 2, 3, 1e9, 0, 1e12, .45, 1000 / 133, 10)
        else:
            self.target = device.Flash(self.pins, self.time, fmt=self.fmt, delay=answer_ns, disable=3, **flash)
            limits = device.W25Q64
        self.checker = device.Checker(self.pins, self.chip.report, self.fmt, limits)
        self.tasks = [self.chip.spawn(self.target.run()), self.chip.spawn(self.checker.run())]

    async def others(self, wire):
        """Another device uses the input wire while ours is not selected, and lets go when the select falls."""
        cs, rng = self.pins[0], sessions.random.Random(self.s.rng.random())
        while True:
            if not cs.read():
                await cs.rising()
                await delay(60)
            wire.drive(rng.getrandbits(1))
            await First(cs.falling(), delay(rng.uniform(20, 3000)))
            if not cs.read():
                wire.release()

    def check_clock(self, select, calls):
        """Every clock period of one select against the settings of each call: length, its two parts, no period too
        many or too few, and a pause only where the host gave the next words late."""
        fall, edges, rise = select
        period = self.chip.period / 1000
        times = [t for t, _ in edges]
        bits = sum(sum(call["halves"]) for call in calls)
        assert len(times) == 2 * bits, f"{len(times)} clock edges in a select of {bits} bits"
        at, pause = 0, "none"
        for number, call in enumerate(calls):
            active = (call["div"] - call["mid"]) if call["mode"] % 2 == 0 else call["mid"]
            buffer = lib.MAX_WORDS - lib.MAX_WORDS % (2 if call["width"] > 16 else 1)      # as the driver cuts them
            for index, width in enumerate(call["halves"]):
                for bit in range(width):
                    lead, trail = times[2 * at], times[2 * at + 1]
                    assert edges[2 * at][1] == 1 - (call["mode"] >> 1), f"bit {at}: the clock leaves its rest level wrongly"
                    assert abs(trail - lead - active * period) < 0.01, \
                        f"bit {at}: the clock is away from rest for {trail - lead:.2f} ns, not {active} clocks"
                    if at + 1 < bits:
                        length = times[2 * at + 2] - lead
                        last_of_call = index + 1 == len(call["halves"]) and bit + 1 == width
                        last_of_buffer = bit + 1 == width and (index + 1) % buffer == 0
                        if last_of_call or last_of_buffer:
                            assert length > call["div"] * period - 0.01, f"bit {at}: a period of {length:.2f} ns"
                            if length > (call["div"] + 0.5) * period:
                                pause = "between calls" if last_of_call else "between buffers"
                        else:
                            assert abs(length - call["div"] * period) < 0.01, \
                                f"bit {at}, word {index} of call {number}: a period of {length:.2f} ns, not {call['div']} clocks"
                    at += 1
        return pause, (times[0] - fall) / period if times else 0


def draw_place(s, clusters):
    names = list(isa.DRIVE_PINS)
    cs, sck, mosi = s.rng.sample(names, 3)
    miso = s.choice([name for name in isa.READ_PINS[:13] if name not in (cs, sck, mosi)])
    return dict(cs=cs, sck=sck, mosi=mosi, miso=miso, thread=s.choice(range(4)), cluster=s.choice(range(clusters)),
                group=s.choice(range(4)), chip_ppm=s.choice((-100, 0, 100)), pull=s.choice((0, 1)),
                others=s.chance(0.3), neighbours=s.chance(0.4), host_reads=s.chance(0.3))


async def load(chip, s, place, fmt):
    board = Board(n_cluster=chip.clusters)
    folder, lib.HERE = lib.HERE, planted(sessions.PLANT) if sessions.PLANT in PLANTS else lib.HERE
    try:
        lib.add(board, cluster=place["cluster"], threads=place["thread"], group=place["group"],
                pins={name: place[name] for name in ("cs", "sck", "mosi", "miso")},
                mode=fmt["mode"], width=fmt["width"], lsb=fmt["lsb"], div=fmt["div"], mid=fmt["mid"])
    finally:
        lib.HERE = folder
    if place["neighbours"]:
        others = [t for t in range(4) if t != place["thread"]]
        sessions.busy_neighbours(board, assemble, others, place["cluster"], group=(place["group"] + 1) % 4)
    await chip.load(board)


def cover_setup(s, place, fmt, answer):
    half = fmt["div"] // 2
    s.cover(SETUP, mode=fmt["mode"], width=fmt["width"], div=fmt["div"], turn=int(s.phase), part=s.phase % 1,
            thread=place["thread"], cluster=place["cluster"], group=place["group"], neighbours=place["neighbours"],
            **{"first bit": "lowest" if fmt["lsb"] else "highest", "chip ppm": place["chip_ppm"],
               "first half": "half" if fmt["mid"] == half else "shorter" if fmt["mid"] < half else "longer",
               "answer delay": answer, "input at rest": place["pull"], "others on the wire": place["others"],
               "host reads": place["host_reads"]})


def halves(width, count):
    """The words as the line unit sends them: one of up to 16 bits, or two halves."""
    return [width] * count if width <= 16 else [width // 2, width - width // 2] * count


async def words_session(s, chip, place):
    """Selects with words that the seed chose, in any mode, with changes of mode and rate between them."""
    bus = Bus(chip, s, place)
    fmt = draw_format(s)
    await load(chip, s, place, fmt)
    if place["host_reads"]:
        chip.spawn(sessions.host_reads(chip, s, place["cluster"]))
    if place["others"]:
        chip.spawn(bus.others(chip.wire(place["miso"], 1)))
    where = dict(cluster=place["cluster"], thread=place["thread"])
    spi = await chip.host(lambda link: lib.Spi(link, mode=fmt["mode"], width=fmt["width"], lsb=fmt["lsb"], **where))
    mode_before, div_before = fmt["mode"], fmt["div"]
    budget = 6e6                         # ns of wire in a session
    for number in range(s.between(2, 8)):
        if number and s.chance(0.5):
            fmt = draw_format(s)
        if s.chance(0.1):
            # the program of the host starts again, and finds the rate in the chip
            spi = await chip.host(lambda link: lib.Spi(link, mode=fmt["mode"], width=fmt["width"], lsb=fmt["lsb"], **where))
            fmt = {**fmt, "div": spi._div, "mid": spi._mid}
            if fmt["width"] > 16 and fmt["width"] % 2 and fmt["div"] < 4:
                fmt["div"], fmt["mid"] = 4, 2
        width, mask = fmt["width"], (1 << fmt["width"]) - 1
        # one select: up to three calls of the host, the last one lets the select go
        calls, rate = [], "the same" if fmt["div"] == div_before else "changed before"
        for call in range(s.choice((1, 1, 1, 2, 3))):
            div, mid = fmt["div"], fmt["mid"]
            if call and s.chance(0.3) and not (width > 16 and width % 2):
                div = s.choice((4, s.rng.randint(5, 16), s.rng.randint(17, 64)))
                mid, rate = s.choice((div // 2, s.rng.randint(1, div - 1))), "changed in the select"
            longest = max(1, min(600, int(budget / 4 / (width * div * CLOCK))))
            count = min(longest, s.choice((1, 2, s.between(3, 16), s.between(3, 16), s.between(17, 248), s.between(249, 600))))
            calls.append(dict(words=[draw_word(s, width) for _ in range(count)], div=div, mid=mid, width=width,
                              mode=fmt["mode"], halves=halves(width, count)))
        # The device may answer until one clock before the end of the bit. That is the window of the README.
        window = (min(call["div"] for call in calls) - 1) * CLOCK * (1 - 700e-6) - 0.7
        answer = s.choice((0.0, s.rng.uniform(0.1, 0.9), s.rng.uniform(0.9, 1), 1.0))
        bus.device(fmt, max(answer * window, 0.001))
        given = [word for call in calls for word in call["words"]]
        answers = [None if s.chance(0.05) else draw_word(s, width) for _ in given]
        bus.target.answers = answers + [None]
        outside = not all(promised(call["div"], width) for call in calls)
        s.note(f"select {number}: mode {fmt['mode']}, {width} bits, " + ("lowest" if fmt["lsb"] else "highest") + " first, " +
               ", ".join(f"{len(c['words'])} words at div {c['div']} mid {c['mid']}" for c in calls) +
               f", the device answers after {answer * window:.1f} ns" + (", outside the README" if outside else ""))
        before, seen = len(bus.selects), len(bus.checker.transactions)
        idle = None if bus.last_rise is None else (get_sim_time("ns") - bus.last_rise) / 1000
        got, told = [], None
        stop = None
        if s.chance(0.12):
            stop = chip.spawn(stopper(s, chip, place, calls, bus))
        for index, call in enumerate(calls):
            keep = index + 1 < len(calls)

            def talk(link, call=call, keep=keep):
                return spi.transfer(call["words"], mode=fmt["mode"], width=width, lsb=fmt["lsb"], div=call["div"],
                                    mid=call["mid"], hold_cs=keep, poll_addr=s.choice((None, 0x300)))
            try:
                got += await chip.host(talk)
            except lib.SpiError as error:
                told = str(error)
                break
            budget -= len(call["words"]) * width * call["div"] * CLOCK
        if stop is not None:
            when, again = await stop
        await delay(3 * CLOCK * fmt["div"] * 16 + 200)
        if told is not None and bus.pins[0].read() == 0:
            # After an error the select can stay low: the README says that the next call begins with a new selection.
            # A call without words is the shortest one.
            await chip.host(lambda link: spi.transfer([], width=8, mode=fmt["mode"]))
            await delay(200)
        assert bus.pins[0].read() == 1, "the select is still low after the last call of the select"
        # A select that was stopped before its first bit has left the clock where the mode before had it
        rest = {fmt["mode"] >> 1} if told is None else {fmt["mode"] >> 1, mode_before >> 1}
        assert bus.pins[1].read() in rest, f"the clock is not at its rest level after the select. The host was told: {told}"
        bus.last_rise = get_sim_time("ns")
        rules = [v.rule for v in chip.report.violations]
        if told is not None:
            # The host was told. That is right if somebody stopped the thread, or if the README does not promise this
            # rate. What went over the wire before is part of what the host gave, and the next select works.
            assert stop is not None or outside, f"the call of the host ends with: {told}"
            assert set(rules) <= set(CUT), chip.report.violations[:3]
            chip.report.violations.clear()
            for words in bus.checker.transactions[seen:]:
                sent = [mosi for mosi, _ in words]
                assert sent == given[:len(sent)], f"the wire carried words that the host did not give: {sent[:4]}"
            if stop is not None:
                s.cover(STOP, when=when, host="told", **{"started again": again})
            else:
                s.cover(OUTSIDE, div=min(call["div"] for call in calls), host="told")
            bus.target.answers = []
            mode_before, div_before = fmt["mode"], calls[-1]["div"]
            fmt = {**fmt, "div": spi._div, "mid": spi._mid}
            continue
        parts = sum(-(-len(call["halves"]) // lib.MAX_WORDS) for call in calls)     # buffers that the driver gives
        if "cut" in OPEN_FAULTS and stop is not None and parts > 1 and len(bus.selects) == before + 2:
            s.note("open fault 'cut': the select was cut between two calls or buffers and the host was told nothing")
            chip.report.violations.clear()
            bus.target.answers = []
            mode_before, div_before = fmt["mode"], calls[-1]["div"]
            fmt = {**fmt, "div": calls[-1]["div"], "mid": calls[-1]["mid"]}
            continue
        chip.report.clean()
        # Nothing lost, nothing twice, nothing invented, in both directions
        assert len(bus.selects) == before + 1, (f"{len(bus.selects) - before} selects on the wire for one of the host: "
                                                f"{[str(select)[:90] for select in bus.selects[before:]]}")
        wire = bus.checker.transactions[seen:]
        assert len(wire) == 1, wire
        level = mask if place["pull"] else 0
        want = [level if answer is None else answer for answer in answers]
        assert [mosi for mosi, _ in wire[0]] == given, "the wire did not carry the words of the host"
        assert bus.target.transactions[-1] == given, "the device did not get the words of the host"
        # The checker reads the answer where the standard says, at the other clock edge. The chip reads it at the end
        # of the bit, so a device that is later than that edge is still right for the chip, and only the host can tell.
        if all(answer * window < call["mid"] * CLOCK - 1 for call in calls):
            assert [miso for _, miso in wire[0]] == want, "the device did not send what the session chose"
        assert got == want, (f"the host got {len(got)} words and the device sent {len(want)}; the first difference is at "
                             + str(next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), min(len(got), len(want)))))
        pause, lead = bus.check_clock(bus.selects[-1], calls)
        if stop is not None:
            s.cover(STOP, when=when, host="right data", **{"started again": again})
        if outside:
            s.cover(OUTSIDE, div=min(call["div"] for call in calls), host="right data")
        else:
            cover_setup(s, place, fmt, answer)
            s.cover(SELECT, calls=len(calls), words=len(given), mode=fmt["mode"], pause=pause, lead=lead, rate=rate,
                    **{"mode before": mode_before, "rest before": 1e9 if idle is None else idle})
            for sent, answer in zip(given[:40], answers):
                s.cover(WORD, sent=kind_of(sent, width),
                        received="nobody drives" if answer is None else kind_of(answer, width))
        mode_before, div_before = fmt["mode"], calls[-1]["div"]
        fmt = {**fmt, "div": calls[-1]["div"], "mid": calls[-1]["mid"]}


async def stopper(s, chip, place, calls, bus):
    """The host stops the thread at some moment of a select, and starts it again. Where it fell, and when it started."""
    words = sum(len(call["words"]) for call in calls)
    wire = sum(len(call["words"]) * call["width"] * call["div"] for call in calls) * CLOCK
    before = len(bus.selects)
    await delay(s.rng.uniform(0, 1.2 * (words * 2_000 * 2 + wire) + 30_000))
    if bus.pins[0].read():
        when = "before the first bit" if len(bus.selects) == before else "at rest"
    else:
        ends, total = [], 0
        for call in calls[:-1]:
            total += 2 * sum(call["halves"])
            ends.append(total)              # clock edges when a call is over and the select stays low
        when = "between two calls of a select" if len(bus.live) in ends else "in the words"
    asked = get_sim_time("ns")
    await chip.stop(place["thread"], place["cluster"])
    again = s.choice(("in the call", "in the call", "after the call"))
    s.note(f"the host stops the thread from {asked:.0f} to {get_sim_time('ns'):.0f} ns, {when}, and starts it {again}")
    await delay(s.rng.uniform(1_000, 100_000) if again == "in the call" else 6_500_000)
    await chip.start(place["thread"], place["cluster"])
    return when, again


async def flash_session(s, chip, place):
    """The flash memory through its driver, against a memory of the session's own."""
    bus = Bus(chip, s, place)
    mode = s.choice((0, 3))
    div = s.choice((4, 4, s.rng.randint(5, 16), s.rng.randint(17, 48)))
    fmt = dict(mode=mode, lsb=False, width=8, div=div, mid=div // 2)
    await load(chip, s, place, fmt)
    if place["host_reads"]:
        chip.spawn(sessions.host_reads(chip, s, place["cluster"]))
    busy = s.choice(("short", "short", "long"))
    times = dict(program_ns=3_000 if busy == "short" else 400_000, erase_ns=3_000 if busy == "short" else 1_500_000)
    bus.device(fmt, s.rng.uniform(2.5, 5), flash=times)
    where = dict(cluster=place["cluster"], thread=place["thread"])
    flash = await chip.host(lambda link: lib.W25Q64(lib.Spi(link, mode=mode, width=8, **where)))
    memory = {}                         # address -> byte: what the session knows. The rest is erased, 0xFF
    size, budget = flash.SIZE, 10e6 / (8 * div * CLOCK)     # bytes on the wire
    s.note(f"flash: mode {mode}, div {div}, busy {busy}")

    def draw_address(length):
        place_ = s.choice(("start of the memory", "over a page border", "end of the memory", "other", "other"))
        if memory and s.chance(0.5):
            base = s.choice(sorted(memory)) & ~0xFF       # where something was written before
        else:
            base = s.rng.randrange(size >> 8) << 8
        if place_ == "start of the memory":
            return 0, place_
        if place_ == "end of the memory":
            return size - length, place_
        if place_ == "over a page border" and length > 1:
            return min(base + 256 - s.rng.randint(1, min(length - 1, 255)), size - length), place_
        address = min(base + s.rng.randrange(256), size - length)
        return address, "over a page border" if (address & 0xFF) + length > 256 and length > 1 else "other"

    for number in range(s.between(3, 9)):
        call = s.choice(("identity", "status", "read", "read", "program", "program", "erase", "write enable"))
        length = min(int(budget), s.choice((1, 2, s.between(2, 255), s.between(2, 40), 256, s.between(257, 400))))
        if budget < 8:
            break
        length = max(length, 1)
        last = call in ("program", "erase") and s.chance(0.08)      # a memory that never ends its work
        s.note(f"flash {number}: {call}" + (f" of {length} bytes" if call in ("read", "program") else "")
               + (", and the flash stays busy" if last else ""))
        if call == "identity":
            assert await chip.host(lambda link: flash.jedec_id()) == (0xEF, 0x40, 0x17)
            length, where_ = 0, "other"
        elif call == "status":
            assert await chip.host(lambda link: flash.status()) & 1 == 0, "busy after a call that waited for it"
            length, where_ = 0, "other"
        elif call == "write enable":
            await chip.host(lambda link: flash.write_enable())
            assert await chip.host(lambda link: flash.status()) == 2
            length, where_ = 0, "other"
        elif call == "read":
            address, where_ = draw_address(length)
            got = await chip.host(lambda link: flash.read(address, length))
            want = bytes(memory.get(address + i, 0xFF) for i in range(length))
            assert got == want, f"read of {length} bytes at 0x{address:06X}: byte {next(i for i in range(length) if got[i] != want[i])} is wrong"
            budget -= length
        elif call == "program":
            address, where_ = draw_address(length)
            data = bytes(s.rng.getrandbits(8) for _ in range(length))
            if last:
                bus.target.duration[2] = 1e15
                try:
                    await chip.host(lambda link: flash.page_program(address, data, timeout_s=0.0004))
                except lib.SpiError as error:
                    assert "busy" in str(error), error
                else:
                    raise AssertionError("page_program() returned although the flash never ended its work")
            else:
                await chip.host(lambda link: flash.page_program(address, data))
                for i, byte in enumerate(data):
                    memory[address + i] = memory.get(address + i, 0xFF) & byte      # a flash only clears bits
            budget -= length
        else:
            address, where_ = draw_address(1)
            length = 0
            if last:
                bus.target.duration[0x20] = 1e15
                try:
                    await chip.host(lambda link: flash.sector_erase(address, timeout_s=0.0004))
                except lib.SpiError as error:
                    assert "busy" in str(error), error
                else:
                    raise AssertionError("sector_erase() returned although the flash never ended its work")
            else:
                await chip.host(lambda link: flash.sector_erase(address))
                for known in [a for a in memory if a >> 12 == address >> 12]:
                    del memory[known]
        s.cover(FLASH, call=call, length=length, place=where_, mode=mode)
        if call in ("program", "erase"):
            s.cover(BUSY, call=call, busy="for ever" if last else busy)
        if last:
            break
    await delay(500)
    chip.report.clean()
    # The memory of the device holds what the session wrote, and nothing anywhere else
    wrong = [a for a, byte in memory.items() if bus.target.mem[a] != byte]
    assert not wrong, f"the flash holds 0x{bus.target.mem[wrong[0]]:02X} at 0x{wrong[0]:06X}, and the session wrote 0x{memory[wrong[0]]:02X}"
    written = size - bus.target.mem.count(0xFF)
    assert written == sum(byte != 0xFF for byte in memory.values()), "the flash has bytes that the session did not write"
    cover_setup(s, place, fmt, 0.05)


async def session(dut, s):
    clusters = 2 if sessions.MODEL else int(os.environ.get("CLUSTERS", "1"))
    place = draw_place(s, clusters)
    flash = s.chance(0.25)
    s.note("place: " + ", ".join(f"{k}={v}" for k, v in place.items()))
    routes = {place[name]: number for number, name in enumerate(("cs", "sck", "mosi", "miso"))}
    async with Chip(dut, routes, ppm=place["chip_ppm"], clusters=clusters) as chip:
        chip.pull(place["cs"])
        chip.pull(place["miso"], place["pull"])
        chip.spawn(s.watch(chip))
        await (flash_session if flash else words_session)(s, chip, place)


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "spi", session, limit_ms=400)
