"""Rehearses a program and its eFPGA before the chip gets them: a simulation of the threads and the line units, written from the specification.

It is a part of the compiler, not a test. The wires come from frame.py, a little worse than the description allows: every edge is off by the
whole jitter, and the silence between two frames is shorter. If the frames do not arrive, it looks for the limit that the program can keep.
"""
from bisect import bisect_right
from math import ceil, floor
from pathlib import Path
import random
import re
import subprocess
import tempfile

import clockwire
import frame as wire
import linecode
import timing
from timing import NoFit

HERE = Path(__file__).resolve().parent
COUNTER = HERE.parents[1] / "sw" / "quartet" / "fabric" / "counter.v"
ALL_PORTS = {"clk": 1, "rst_n": 1, "pin": 4, "pin_q": 2, "tx_bit": 1, "tx_end": 1, "tx_half": 1, "tx_act": 1, "rx_mid": 1, "rx_end": 1,
             "crc_msb": 1, "rx_hunt": 1, "rx_last": 1, "tag": 4}
ALL_OUTPUTS = {"line": 4, "rx_bit": 1, "rx_valid": 1, "tx_stall": 1, "restart": 1, "ev": 2, "crc_bit": 1, "crc_valid": 1, "rx_cut": 1}
EMPTY = "module fabric (\n   input clk);\nendmodule\n"
BUSY, RELAXED = 72, 160             # clocks in a bit, and in a chip, for the rehearsal of slow protocols
LIMIT = 900                         # seconds of a simulation: a busy computer needs more than the usual minute
MOST_BITS = 2600                    # of all the frames of a rehearsal
CLOCKS = 250_000                    # a rehearsal gets more frames until it lasts so long: at high rates some errors need a rare phase
ENDINGS, ENDINGS_TRIED = 40, 600    # different ends of a frame, and random payloads to find them
SILENT = 100_000                    # clocks without any change, besides the silence between two frames, until a simulation gives up
REAL = 8                            # frames with the real clock, if slower ones have had the others
TRIES = 3000                        # random payloads, to find one that ends with a stuffed bit
FORGET, ASKS = 128, 64              # a device that follows CLK: it looks for an edge from now on, and it waits for the next one
SHOWN = 32                          # a change of the wires that waits until the chip shows a first level
START = 1500                        # clocks until a device gives the first CLK: the program has a frame ready by then
HARSH = 3                           # clocks that the silence is shorter: one for the rounding of each end, and one for the phase
GAPS = (2, 2.5, 3, 3.5, 4, 5, 6, 8, 11, 16, 23, 32, 45, 64)
RATES = (0.95, 0.9, 0.8, 0.7, 0.6, 0.5, 0.35, 0.2)


def with_all_ports(text, name):
    """The same fabric with every port, the missing outputs at 0."""
    have = set(re.findall(r"(?:input|output) (?:\[\d+:0\] )?(\w+)", text))
    inside = text[text.index(");\n") + 3:].rsplit("endmodule", 1)[0]
    size = lambda w: f"[{w - 1}:0] " if w > 1 else ""
    ports = [f"input {size(w)}{p}" for p, w in ALL_PORTS.items()] + [f"output {size(w)}{p}" for p, w in ALL_OUTPUTS.items()]
    missing = "".join(f"   assign {p} = 0;\n" for p in ALL_OUTPUTS if p not in have)
    return f"module {name} (" + ", ".join(ports) + ");\n" + inside + missing + "endmodule\n"


def payloads(spec, rng, few):
    """Short frames, one of the longest, and contents that stuff every bit that can be stuffed, or none. If a frame can end with a stuffed bit,
    the second one does, and the third one does not."""
    plain = contents(spec, rng, few)
    if spec["stuffing"]["mode"] != "none":
        for place, wanted in ((1, True), (2, False)):
            tries = (bytes(rng.randrange(256) for _ in plain[place]) for _ in range(TRIES))
            plain[place] = next((p for p in tries if wire.ends_stuffed(spec, p) == wanted), plain[place])
    return plain


def endings(spec, rng):
    """Short frames that end in all the different ways that some random ones show."""
    fixed, found = spec["frame"]["fixed_length"], {}
    for _ in range(ENDINGS_TRIED):
        payload = bytes(rng.randrange(256) for _ in range(fixed or 1 + rng.randrange(2)))
        found.setdefault(wire.ending(spec, payload), payload)
    return [found[key] for key in sorted(found, key=str)][:ENDINGS]


def more(spec, rng, bits):
    """Random short frames that last so many bits."""
    fixed, frames = spec["frame"]["fixed_length"], []
    while bits > 0:
        frames.append(bytes(rng.randrange(256) for _ in range(fixed or rng.randint(1, 8))))
        bits -= wire.edges(spec, frames[-1])[1] + wire.min_gap_bits(spec)
    return frames


def contents(spec, rng, few):
    fixed = spec["frame"]["fixed_length"]
    if few:
        lengths = [fixed] * 6 if fixed else [2] + [1] * 8       # many ends: what comes after the last bit depends on the data
        return [bytes(rng.randrange(256) for _ in range(n)) for n in lengths]
    lengths = [fixed] * max(4, min(12, MOST_BITS // (8 * fixed + 40))) if fixed else [1, 1, 2, 3, 1, 2, 7, 5, 64, 1, 2, 11, 4, 1]
    plain = [bytes(rng.randrange(256) for _ in range(n)) for n in lengths]
    plain[1], plain[3] = bytes(lengths[1]), b"\xff" * lengths[3]
    return plain


def wave(spec, frames, hz, sign, gap, rng):
    """[(clock, level)] and the last clock. The device is fast (sign 1) or slow, and every edge has the whole jitter."""
    clock, jitter = 1e9 / hz, spec["clock"]["jitter_ns"]
    bit = 1e9 / spec["rate_bps"] / (1 + sign * spec["clock"]["ppm"] * 1e-6)
    idle, rise = spec["wires"]["idle"], spec["wires"].get("rise_ns", 0)
    now, out, clocks = 40 * clock + 6 * bit, [(0, idle)], [(0, 0)]
    tick = lambda time, before: max(floor((now + time * bit + rng.choice((-jitter, jitter))) / clock) + 1, before)
    for payload in frames:
        changes, length = wire.edges(spec, payload)
        for time, level in changes:
            out.append((tick(time + (rise / bit if level else 0), out[-1][0]), level))
        if clockwire.follows_clock(spec):
            for time, level in wire.clock_edges(spec, payload):
                clocks.append((tick(time, clocks[-1][0]), level))
        now += (length + gap) * bit - HARSH * clock + rng.random() * clock
    return with_clock(out, clocks), floor((now + 20 * bit) / clock) + 800


def symbol_changes(spec, payload, bad=False):
    """[[(time in bits from the start of the cycle, level)] of each cycle], and one more cycle that takes the wire to its idle level."""
    cycle, out = clockwire.cycle_bits(spec), [[] for _ in range(wire.cycles(spec, payload, bad) + 1)]
    for time, level in wire.edges(spec, payload, bad)[0]:
        place = min(int(time / cycle + 1e-6), len(out) - 1)
        out[place].append((max(time - place * cycle, 0), level))
    return out


def asked_wave(spec, frames, hz, sign, gap, rng):
    """wave() for a device that follows the clock of the chip: [(clock, levels and flags)] and the last clock."""
    bit = hz / spec["rate_bps"] / (1 + sign * spec["clock"]["ppm"] * 1e-6)
    now, out = START + 6 * bit, [(0, spec["wires"]["idle"])]
    for payload in frames:
        now = asked_frame(spec, symbol_changes(spec, payload), now, hz, bit, rng, out)
        now += gap * bit - HARSH + rng.random()
    return out, ceil(now + 20 * bit) + 800


def asked_frame(spec, symbols, now, hz, bit, rng, out):
    """Adds a frame that begins now, and gives its end. Each cycle waits for its edge of CLK, and the times after it count from there. The jitter
    may be longer than the delay of the data, but nothing moves before the edge that it follows."""
    cycle, idle = clockwire.cycle_bits(spec) * hz / spec["rate_bps"], spec["wires"]["idle"]
    jitter, late = spec["clock"]["jitter_ns"] * hz * 1e-9, spec["wires"].get("data_delay_ns", 0) * hz * 1e-9
    first, end = clockwire.rising(spec), len(symbols) - 1      # the first symbol does not wait, if the device shows it before CLK moves
    level = out[-1][1] & 1
    out.append((ceil(now), level | FORGET))
    for number, changes in enumerate(symbols):
        waits, edge = number > 0 or not first, 0
        if number == end and not first:             # the last sample is over, and nobody knows if CLK goes on
            waits, edge = False, cycle * (1 if clockwire.has_shape(spec) else 0.5) + 1
        if waits:
            now = max(now, out[-1][0] + 1)
            out.append((ceil(now), level | ASKS))
            now = ceil(now)
        for time, level in changes:
            at = now + edge + time * bit + late * (waits or edge > 0) + rng.choice((-jitter, jitter))
            out.append((max(ceil(at), ceil(now + edge), out[-1][0]), level))
    assert level == idle
    return now if first else now + cycle


def with_clock(data, clocks):
    """[(clock, levels)]: data on bit 0 and CLK on bit 1."""
    out, levels = [], [data[0][1], 0]
    for at, place, level in sorted([(at, 0, level) for at, level in data] + [(at, 1, level) for at, level in clocks], key=lambda c: c[0]):
        levels[place] = level
        out.append((at, levels[0] | levels[1] << 1))
    return out


def rehearsal_clocks(spec, clock, shape=None):
    """[clock]: (hz, div, mid, ...) of the chip. If a bit is long, two slower ones: in the first the program is busy during some chips, and in the
    second it always finishes within one, as with any longer bit. The program is made again for each. shape: of the pulses, if the chip follows
    a clock."""
    hz, run = clock[0], timing.longest_run(spec)
    if hz / spec["rate_bps"] <= 2 * BUSY:
        return [clock]
    found, chips = [], linecode.chips_of(spec)
    if clockwire.makes_clock(spec):
        return timing.slower_clocks(spec, clock, 1 / clockwire.cycle_bits(spec), (BUSY, RELAXED * chips)) or [clock]
    for wanted in (BUSY, RELAXED * chips):
        for more in (1, 1.1, 1.2, 1.3, 1.45, 1.6, 1.8, 2, 3, 5):
            slow = min(hz, round(wanted * more / chips) * chips * spec["rate_bps"])
            window = timing.receive_window(spec, slow, run)
            if window and (not shape or clockwire.shape_fills(spec, slow, shape)):
                found.append((slow, *window))
                break
    return found or [clock]


def phases(spec):
    """CLK that the chip gives all the time keeps for ever the phase to the thread that it got when the chip started, and the thread has one turn
    in four. Each simulation of a rehearsal takes another one."""
    return 4 if clockwire.free_running(spec) else 1


def simulate(spec, r, changes, last, phase=0):
    """Lines of the simulation of a Receiver. phase: clocks that the timer of CLK is ahead of the thread."""
    curves = r.curves + [(0, 0)] * (2 - len(r.curves))
    settings = dict(MID=r.mid, SYNC=r.sync, POLY0=curves[0][0], SEED0=curves[0][1], POLY1=curves[1][0], SEED1=curves[1][1])
    if clockwire.makes_clock(spec):
        settings |= dict(ASKED=1, EDGE=int(not clockwire.rising(spec)), DIV1=timing.register(r.other_div), MID1=r.other_div // 2)
        settings["PHASE"] = phase % r.other_div
    times = [at for at, _ in changes]               # it does not give up during the longest silence
    settings["PATIENCE"] = SILENT + 2 * max(after - before for before, after in zip(times, times[1:]))
    return run(r.program, r.data, r.units, changes, dict(LAST=last, DIV=timing.register(r.div), **settings))


def run(program, page, units, changes, settings):
    """The simulation. page: {address: word} of the data memory. The rest of the memory has random words, as at power-up."""
    settings = dict(N=len(changes), RUN=1, PAGE=0, TWO=len(units) - 1) | settings
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        words = list(program.words)
        rng = random.Random(1)
        data = [rng.randrange(65536) for _ in range(1024)]
        for at, value in page.items():
            data[at] = value
        (folder / "prog.hex").write_text("\n".join(f"{w:04x}" for w in words + [0] * (1024 - len(words))))
        (folder / "data.hex").write_text("\n".join(f"{w:04x}" for w in data))
        (folder / "wave.hex").write_text("\n".join(f"{at:08x}{level:04x}" for at, level in changes))
        texts = [with_all_ports(units[0], "fabric_a"), with_all_ports(units[1] if len(units) > 1 else EMPTY, "fabric_b")]
        (folder / "fabrics.v").write_text("\n".join(texts))
        command = ["iverilog", "-g2012", "-o", "sim", "-s", "rehearse"]
        command += [f"-Prehearse.{k}={v}" if v < 1 << 31 else f"-Prehearse.{k}=32'd{v}" for k, v in settings.items()]
        done = subprocess.run(command + [str(HERE / "rehearse.v"), str(COUNTER), "fabrics.v"], cwd=folder, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError("the rehearsal does not compile: " + done.stderr[:500])
        return subprocess.run(["vvp", "-n", "sim"], cwd=folder, capture_output=True, text=True, timeout=LIMIT).stdout.split("\n")


def shortened(spec, most=2):
    """The same protocol with a smaller fixed length: where a frame ends and what comes after it do not depend on the length."""
    fixed = spec["frame"]["fixed_length"]
    return spec | {"frame": spec["frame"] | {"fixed_length": min(fixed, most)}} if fixed else spec


def trials(spec, clock, few, real=False):
    """[(protocol, frames(rng), signs)] of the rehearsal of a receiver with one clock. few: another clock has had all the others. real: only some
    frames, with a stuffed bit at the end if there can be one. They are equal, because the jitter of two edges has to go against each other."""
    short = shortened(spec)
    if real:
        return [(short, lambda rng: payloads(short, rng, True)[1:2] * REAL, (1, -1))]
    if few:
        return [(short, lambda rng: payloads(short, rng, True), (1,))]
    return [(spec, lambda rng: payloads(spec, rng, False), (1, -1)),
            (short, lambda rng: endings(short, rng) + more(short, rng, CLOCKS * spec["rate_bps"] / clock[0]), (1, -1))]


def heard(spec, make, clock, gap):
    """None if every frame arrives, or what goes wrong. With the slowest clock the program has the least time in a bit and the wires are the
    coarsest. If it fails, the next one has to do it all. Then the real clock: the instructions around a wait are long with a slow one, and hide
    that it is too short by a small part of a bit."""
    passed, problem = False, None
    for scaled in rehearsal_clocks(spec, clock):
        problem = _heard(spec, make, scaled, gap, passed)
        if problem and passed:
            return problem
        passed = not problem
    return _heard(spec, make, clock, gap, False, True) if passed and scaled[0] != clock[0] else problem


def _heard(spec, make, clock, gap, few, real=False):
    phase = 0
    for protocol, frames_of, signs in trials(spec, clock, few, real):
        r = make(protocol, clock)
        for sign in signs * (1 if len(signs) * len(signs) >= phases(spec) else phases(spec)):
            rng = random.Random(spec["rate_bps"] + sign)
            frames = frames_of(rng)
            signals = asked_wave if clockwire.makes_clock(spec) else wave
            changes, last = signals(protocol, frames, clock[0], sign, gap, rng)
            problem = judge(r, frames, simulate(protocol, r, changes, last, phase))
            if problem:
                return problem
            phase += 1
    return None


def reader(r):
    """How the lines with errors of its unit begin. Nobody reads the words of a unit that only computes the CRC."""
    return "error 1" if r.shape.unit == "LUX" else "error 0"


def left(r, line):
    """What the thread leaves for the host: the payload if its check is right, or None."""
    first, body = line.split(" ", 3)[3].split(":")
    data = bytes(int(word, 16) & 0xFF for word in body.split())
    data = bytes(int(f"{b:08b}"[::-1], 2) for b in data) if r.turned else data
    return data if int(first, 16) == 0x8000 | len(data) else None


def stray_bits(r, lines):
    """None, or what is wrong: a bit that came after the end of a frame counts for the next one, and some headers look finished too soon then."""
    if clockwire.free_running(r.shape.spec):        # CLK goes on between the frames, and an idle wire gives bits too
        return None
    header = len(r.shape.spec["frame"]["preamble_bits"] + r.shape.spec["frame"]["start_bits"])
    most = max((int(line.split()[2]) for line in lines if line.startswith("sync " + reader(r)[-1])), default=0)
    return f"the receiver gets {most} bits until the start pattern is over, and a frame has {header}" if most > header else None


def commands_arrive(r, commands, silent, lines):
    """Raises NoFit if the host does not get each command as it was. Without a check in the protocol nothing else would notice."""
    if stray_bits(r, lines):
        raise NoFit("rehearsal", 1, 0, stray_bits(r, lines))
    frames = [line for line in lines if line.startswith("frame")]
    for number, (payload, line) in enumerate(zip(commands, frames)):
        if left(r, line) != (None if number in silent else payload):
            raise NoFit("rehearsal", 1, 0, f"command {number} of {len(payload)} bytes arrives wrong")
    if len(frames) != len(commands):
        raise NoFit("rehearsal", 1, 0, f"{len(frames)} commands of {len(commands)}")


def judge(r, frames, lines):
    if stray_bits(r, lines):
        return stray_bits(r, lines)
    wrong = [line for line in lines if line.startswith(reader(r))]
    got = [line for line in lines if line.startswith("frame")]
    for number, (payload, line) in enumerate(zip(frames, got)):
        if left(r, line) != payload:
            return f"frame {number} of {len(payload)} bytes arrives wrong"
    if len(got) != len(frames):
        return f"{len(got)} frames of {len(frames)}"
    return wrong[0] if wrong else None


def smallest(values, good):
    """The first of the ordered values that is good, or None. Those after a good one are good too."""
    if not good(values[-1]):
        return None
    low, high = 0, len(values) - 1
    while low < high:
        middle = (low + high) // 2
        low, high = (low, middle) if good(values[middle]) else (middle + 1, high)
    return values[low]


def receiving(spec, make, clock):
    """Raises NoFit, with the limit, if the program that make(spec, clock) builds does not get every frame."""
    gap = wire.min_gap_bits(spec)
    problem = heard(spec, make, clock, gap)
    if not problem:
        return
    longer = smallest([g for g in GAPS if g > gap] or [gap], lambda g: not heard(spec, make, clock, g))
    if longer:
        raise NoFit("gap", longer, gap, f"the receiver is ready again {longer} bits after a frame, and the next one may come after {gap:.3g}")

    def at(part):
        slower = spec | {"rate_bps": round(spec["rate_bps"] * part)}
        if clockwire.makes_clock(spec):
            found = next(timing.both_clocks(slower, 1 / clockwire.cycle_bits(spec), clock[4]), None)
        else:
            found = timing.receive_clock(slower)
            found = found and found[:3]
        try:
            return found and not heard(slower, make, found, gap)
        except NoFit:
            return False
    part = smallest(RATES, at)
    if part:
        rate = round(spec["rate_bps"] * part)
        raise NoFit("rate", spec["rate_bps"], rate, f"the program keeps up to {rate} bit/s, and this is {spec['rate_bps']}: {problem}")
    raise NoFit("rehearsal", 1, 0, f"the rehearsal fails at any rate: {problem}")


def sending(spec, s, slot):
    """Raises NoFit if the edges on the wire are not where the description puts them. s: Sender. slot(payload): its words."""
    frames = a_few(spec, s.slots)
    page = memory_of(s, frames, slot)
    bit, now = s.hz / spec["rate_bps"], 0.0
    for payload in frames:
        now += (wire.edges(spec, payload)[1] + wire.min_gap_bits(spec)) * bit + s.before
    settings = dict(LAST=ceil(now * 1.02 + 2000), DIV=timing.register(s.div), MID=s.mid, CTRL=s.ctrl, WATCH=1)
    lines = run(s.program, page, s.units, [(0, 0)], settings)
    bring_in_time(lines)
    seen = line_edges(lines, spec["wires"]["idle"])
    for number, payload in enumerate(frames):
        count = len(wire.edges(spec, payload)[0])
        same_edges(spec, bit, payload, seen[:count], f"frame {number}")
        seen = seen[count:]
    if clockwire.makes_clock(spec):
        clock = line_edges(lines, 0, 1)
        for number, payload in enumerate(frames):
            count = len(wire.clock_edges(spec, payload))
            same_clock(spec, bit, payload, clock[:count], f"CLK of frame {number}")
            clock = clock[count:]


def following(spec, s, slot):
    """Raises NoFit if a device that gives the clock does not find the frames on the wire. s: Sender. slot(payload): its words."""
    frames = a_few(spec, s.slots)
    page = memory_of(s, frames, slot)
    for sign in (1, -1):
        rng = random.Random(spec["rate_bps"] + sign)
        cycles, changes, last = given_clock(spec, frames, s.hz, sign, rng)
        settings = dict(LAST=last, DIV=timing.register(s.div), MID=s.mid, CTRL=s.ctrl, WATCH=1)
        lines = run(s.program, page, s.units, changes, settings)
        bring_in_time(lines)
        begins = started([at for at, level in changes if level & SHOWN], lines)
        if clockwire.shows_start(spec) and len(begins) != len(frames):
            raise NoFit("rehearsal", 1, 0, f"{len(begins)} frames of {len(frames)}")
        levels = [(at + 1, level) for at, level in line_edges(lines, spec["wires"]["idle"])]
        for number, payload in enumerate(frames):
            offset = begins[number] if clockwire.shows_start(spec) else 0
            times = [(begin + offset, sample + offset) for begin, sample in cycles[number]]
            taken_in_time(spec, s.hz, payload, times, levels, f"frame {number}")
            if clockwire.shows_start(spec) and number:
                end = begins[number - 1] + cycles[number - 1][-1][0] + clockwire.cycle_bits(spec) * s.hz / spec["rate_bps"]
                gap = (times[0][0] - end) * spec["rate_bps"] / s.hz
                if gap < wire.gap_bits(spec) * 0.98 - 0.1:
                    raise NoFit("gap", wire.gap_bits(spec), gap, f"only {gap:.2f} bits of silence before frame {number}")


def a_few(spec, most):
    rng = random.Random(spec["rate_bps"])
    frames = payloads(spec, rng, True)[:most]
    if not spec["frame"]["fixed_length"]:
        frames[-1] = bytes(rng.randrange(256) for _ in range(20))
    return frames


def memory_of(s, frames, slot):
    """The data memory of a sender that has these frames to send."""
    page = {0: len(frames), 1: 0}
    for number, payload in enumerate(frames):
        page |= {s.ring + number * s.size + i: word for i, word in enumerate(slot(payload))}
    return page


def given_clock(spec, frames, hz, sign, rng):
    """([[(begin, sample) of each cycle] of each frame], changes of CLK, last clock). If data is sampled at the rising edge, each frame begins
    when the chip shows its first level: the times count from there, see started()."""
    bit = hz / spec["rate_bps"] / (1 + sign * spec["clock"]["ppm"] * 1e-6)
    gap, waits = wire.gap_bits(spec), clockwire.shows_start(spec)
    jitter, now, changes, out = spec["clock"]["jitter_ns"] * hz * 1e-9, 1 if waits else START + (2 + gap) * bit, [(0, 0)], []
    for payload in frames:
        if waits:
            changes.append((floor(now) - 1, SHOWN))
            now += clockwire.LOOKS * clockwire.cycle_bits(spec) * bit
        edges = wire.clock_edges(spec, payload, wire.quiet_cycles(spec))
        edges = [(now + time * bit + rng.choice((-jitter, jitter)), level) for time, level in edges]
        changes += [(floor(at) - 1, level << 1) for at, level in edges]
        begins = [now] + [at for at, level in edges if not level][:-1] if clockwire.rising(spec) else [at for at, level in edges if level]
        cycles = list(zip(begins, [at for at, level in edges if level == clockwire.rising(spec)]))
        out.append(cycles[:wire.cycles(spec, payload)])
        # a device that waits for the chip looks a little before the silence is over
        now += (wire.cycles(spec, payload) * clockwire.cycle_bits(spec) + gap - 0.3 * waits) * bit
    return out, changes, ceil(now + 20 * bit) + 400


def started(markers, lines):
    """Clocks between the plan of each frame and what happened."""
    return [int(line.split()[1]) - at for at, line in zip(markers, [line for line in lines if line.startswith("resume")])]


class Levels:
    """Level of a wire at any time. changes: [(time, level)]."""

    def __init__(self, changes, first):
        self.times, self.levels = [at for at, _ in changes], [first] + [level for _, level in changes]

    def at(self, time):
        return self.levels[bisect_right(self.times, time)]


def taken_in_time(spec, hz, payload, cycles, levels, name):
    """Raises NoFit if the device does not read this frame. cycles: (begin, sample) in clocks. levels: changes of the wire of data."""
    begin = lambda time: cycles[min(int(time + 1e-6), len(cycles) - 1)][0] + (time - min(int(time + 1e-6), len(cycles) - 1)) * size
    size = hz / spec["rate_bps"] * clockwire.cycle_bits(spec)
    wanted = [(begin(time / clockwire.cycle_bits(spec)), level) for time, level in wire.edges(spec, payload)[0]]
    if not clockwire.has_shape(spec):
        setup, hold = (spec["wires"].get(name, part * size * 1e9 / hz) * hz * 1e-9 for name, part in (("setup_ns", 0.25), ("hold_ns", 0.25)))
        idle = spec["wires"]["idle"]
        plan, seen = Levels(wanted, idle), Levels(levels, idle)
        for begins, sample in cycles:
            want = plan.at(begins + 0.01)
            if {seen.at(t) for t in (sample - setup, sample, sample + hold)} != {want}:
                raise NoFit("rehearsal", 1, 0, f"{name}: the device reads a wrong level at {sample - cycles[0][0]:.0f} clocks")
        return
    got = [change for change in levels if cycles[0][0] - size / 4 <= change[0] <= cycles[-1][0] + 1.3 * size]
    if [level for _, level in got] != [level for _, level in wanted]:
        raise NoFit("rehearsal", 1, 0, f"{name} has other edges")
    nominal = [time * hz / spec["rate_bps"] for time, _ in wire.edges(spec, payload)[0]]
    width = size * (0.08 if spec["line_code"]["kind"] == "ppm4" else 0.1) + 1       # a slot is a quarter of a cycle
    place = clockwire.half_step_ns(spec) * hz * 1e-9 - 1
    for before, here in [(n - 1, n) for n in range(1, len(got), 2)] + [(n - 2, n) for n in range(2, len(got), 2)]:
        off = got[here][0] - got[before][0] - nominal[here] + nominal[before]
        # two pulses of 4-PPM can touch, and then the end belongs to another cycle
        joined = spec["line_code"]["kind"] == "ppm4" and nominal[here] - nominal[before] > 0.3 * size
        most = place if here - before > 1 or joined else width
        if abs(off) > most:
            raise NoFit("edges", round(abs(off), 1), round(most, 1), f"{name}: an edge is {off:.1f} clocks away from its place, and {most:.1f} is "
                        "the limit")


def bring_in_time(lines, r=None):
    """r: the receiver, if there is one."""
    late = [line for line in lines if line.startswith("error") and "received" not in line or r and line.startswith(reader(r))]
    if late:
        raise NoFit("rehearsal", 1, 0, "the thread does not bring or take the words in time: " + late[0])


def line_edges(lines, idle, number=0):
    """[(clock, level of the wire)] at each change of a line that is 1 while its wire is not at its idle level."""
    out, level = [], idle
    for line in lines:
        if line.startswith("line"):
            _, at, bits = line.split()
            new = int(bits[-1 - number] == "1") ^ idle
            if new != level:
                out.append((int(at), new))
                level = new
    return out


def same_clock(spec, bit, payload, got, name):
    """The same for CLK, that the chip makes: each edge in its place, and in the middle of a cycle up to half a clock off."""
    want = wire.clock_edges(spec, payload)
    if [level for _, level in got] != [level for _, level in want]:
        raise NoFit("rehearsal", 1, 0, f"{name} has other edges")
    for (at, _), (time, _) in zip(got, want):
        off = abs(at - got[0][0] - (time - want[0][0]) * bit)
        if off > 2 + time * bit * spec["clock"]["ppm"] * 1e-6:
            raise NoFit("rehearsal", 1, 0, f"{name}: an edge is {off:.1f} clocks away from its place")


def same_edges(spec, bit, payload, got, name):
    """Half a clock for the rounding of each edge, and the error of the clock that the device allows."""
    want = [(time * bit, level) for time, level in wire.edges(spec, payload)[0]]
    if [level for _, level in got] != [level for _, level in want]:
        raise NoFit("rehearsal", 1, 0, f"{name} has other edges")
    for (at, _), (time, _) in zip(got, want):
        off = abs(at - got[0][0] - (time - want[0][0]))
        slip = 1.5 + time * spec["clock"]["ppm"] * 1e-6 + shape_error(spec) * bit
        if off > slip:
            raise NoFit("rehearsal", 1, 0, f"{name}: an edge is {off:.1f} clocks away from its place")


def shape_error(spec):
    """Part of a bit that the end of a pulse may be off: only its middle or its start count."""
    return 0.03 if spec["line_code"]["kind"] in ("pwm", "rz") else 0


def conversation(spec, commands, silent, hz, sign, gap, patience, rng):
    """The wires of a device that sends a command, waits for the answer and goes on after the shortest silence. silent: commands with a wrong
    bit, which get no answer. Gives (changes, end of each command, last clock)."""
    clock, jitter = 1e9 / hz, spec["clock"]["jitter_ns"]
    bit = 1e9 / spec["rate_bps"] / (1 + sign * spec["clock"]["ppm"] * 1e-6)
    idle, rise = spec["wires"]["idle"], spec["wires"].get("rise_ns", 0)
    now, out, ends = 60 * clock + 6 * bit, [(0, idle)], []
    for number, payload in enumerate(commands):
        changes, length = wire.edges(spec, payload, bad=number in silent)
        for time, level in changes:
            at = now + time * bit + rng.choice((-jitter, jitter)) + (rise if level else 0)
            out.append((max(floor(at / clock) + 1, out[-1][0]), level))
        now += length * bit
        ends.append(now / clock)
        if number in silent:
            now += patience * bit
        else:
            out.append((floor(now / clock), 16))
        now += gap * bit - HARSH * clock + rng.random() * clock
    return out, ends, floor((now + 20 * bit) / clock) + 800


def answers_of(lines, idle):
    """(edges of each answer, clocks in which the device went on)."""
    groups, resumed, part = [], [], []
    for line in lines:
        if line.startswith("line"):
            part.append(line)
        if line.startswith("resume") or line.startswith("end"):
            edges = line_edges(part, idle)
            if edges:
                groups.append(edges)
            part = []
            if line.startswith("resume"):
                resumed.append(int(line.split()[1]))
    return groups, resumed


def exchange(spec, a, commands, silent, sign, gap, limit, phase=0):
    """Runs commands against an Answerer. Gives the silences before its answers, in bits: from the end of the command, and from its last edge.
    Raises NoFit if a command or an answer is wrong."""
    rng, bit = random.Random(spec["rate_bps"] + sign), a.hz / spec["rate_bps"]
    changes, ends, last = conversation(spec, commands, silent, a.hz, sign, gap - 1 / a.ticks, limit + gap, rng)
    r = a.receiver
    curves = r.curves + [(0, 0)] * (2 - len(r.curves))
    settings = dict(LAST=last, DIV=timing.register(r.div), MID=r.mid, SYNC=r.sync, POLY0=curves[0][0], SEED0=curves[0][1], POLY1=curves[1][0],
                    SEED1=curves[1][1], DIV1=timing.register(a.div), MID1=a.mid, ANSWER=1, IDLE=spec["wires"]["idle"],
                    DRAIN=int(spec["wires"]["kind"] == "open_drain"), PATIENCE=ceil((3 * limit + 700 * 2) * bit) + 3000)
    lines = run(r.program, a.page, a.units, changes, settings)
    bring_in_time(lines, a.receiver)
    groups, resumed = answers_of(lines, spec["wires"]["idle"])
    asked = [number for number in range(len(commands)) if number not in silent]
    commands_arrive(r, commands, silent, lines)
    if len(groups) != len(asked):
        raise NoFit("rehearsal", 1, 0, f"{len(groups)} answers of {len(asked)}")
    shake = spec["clock"]["jitter_ns"] * a.hz * 1e-9 + 2        # the last edge may come so much after the end
    markers = [at for at, level in changes if level & 16]
    offsets, found = [0] + [now - at for now, at in zip(resumed, markers)], []
    for count, (number, edges) in enumerate(zip(asked, groups)):
        same_edges(spec, bit, a.answers[commands[number][0] & 3], edges, f"the answer to command {number}")
        early = max(at for at, level in changes if at <= ends[number] + shake and level < 16)
        found.append(((edges[0][0] - offsets[count] - ends[number]) / bit, (edges[0][0] - offsets[count] - early) / bit))
    return found
