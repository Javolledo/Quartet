"""Rehearses a program and its eFPGA before the chip gets them: a simulation of the threads and the line units, written from the specification.

It is a part of the compiler, not a test. The wires come from frame.py, a little worse than the description allows: every edge is off by the
whole jitter, and the silence between two frames is shorter. If the frames do not arrive, it looks for the limit that the program can keep.
"""
from math import ceil, floor
from pathlib import Path
import random
import re
import subprocess
import tempfile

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
MOST_BITS = 2600                    # of all the frames of a rehearsal
CLOCKS = 250_000                    # a rehearsal gets more frames until it lasts so long: at high rates some errors need a rare phase
ENDINGS, ENDINGS_TRIED = 40, 600    # different ends of a frame, and random payloads to find them
TRIES = 3000                        # random payloads, to find one that ends with a stuffed bit
HARSH = 3                           # clocks that the silence is shorter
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
    now, out = 40 * clock + 6 * bit, [(0, idle)]
    for payload in frames:
        changes, length = wire.edges(spec, payload)
        for time, level in changes:
            at = now + time * bit + rng.choice((-jitter, jitter)) + (rise if level else 0)
            out.append((max(floor(at / clock) + 1, out[-1][0]), level))
        now += (length + gap) * bit - HARSH * clock + rng.random() * clock
    return out, floor((now + 20 * bit) / clock) + 800


def rehearsal_clocks(spec, clock):
    """[(hz, div, mid)]: the clock of the chip. If a bit is long, two slower ones: in the first the program is busy during some chips, and in the
    second it always finishes within one, as with any longer bit. The program is made again for each."""
    hz, run = clock[0], timing.longest_run(spec)
    if hz / spec["rate_bps"] <= 2 * BUSY:
        return [clock]
    found, chips = [], linecode.chips_of(spec)
    for wanted in (BUSY, RELAXED * chips):
        for more in (1, 1.3, 1.6, 2, 3, 5):
            slow = min(hz, round(wanted * more / chips) * chips * spec["rate_bps"])
            window = timing.receive_window(spec, slow, run)
            if window:
                found.append((slow, *window))
                break
    return found or [clock]


def simulate(spec, r, changes, last):
    """Lines of the simulation of a Receiver."""
    curves = r.curves + [(0, 0)] * (2 - len(r.curves))
    settings = dict(MID=r.mid, SYNC=r.sync, POLY0=curves[0][0], SEED0=curves[0][1], POLY1=curves[1][0], SEED1=curves[1][1])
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
        return subprocess.run(["vvp", "-n", "sim"], cwd=folder, capture_output=True, text=True, timeout=50).stdout.split("\n")


def shortened(spec, most=2):
    """The same protocol with a smaller fixed length: where a frame ends and what comes after it do not depend on the length."""
    fixed = spec["frame"]["fixed_length"]
    return spec | {"frame": spec["frame"] | {"fixed_length": min(fixed, most)}} if fixed else spec


def trials(spec, clock):
    """[(protocol, clock, frames(rng), signs)] of the rehearsal of a receiver."""
    first, *slow = rehearsal_clocks(spec, clock)
    short = shortened(spec)
    yield spec, first, lambda rng: payloads(spec, rng, False), (1, -1)
    yield short, first, lambda rng: endings(short, rng) + more(short, rng, CLOCKS * spec["rate_bps"] / first[0]), (1, -1)
    for scaled in slow:
        yield short, scaled, lambda rng: payloads(short, rng, True), (1,)


def heard(spec, make, clock, gap):
    """None if every frame arrives, or what goes wrong."""
    for protocol, scaled, frames_of, signs in trials(spec, clock):
        r = make(protocol, scaled)
        for sign in signs:
            rng = random.Random(spec["rate_bps"] + sign)
            frames = frames_of(rng)
            changes, last = wave(protocol, frames, scaled[0], sign, gap, rng)
            problem = judge(r, frames, simulate(protocol, r, changes, last))
            if problem:
                return problem
    return None


def judge(r, frames, lines):
    reader = "error 1" if r.shape.unit == "LUX" else "error 0"      # nobody reads the words of a unit that only computes the CRC
    wrong = [line for line in lines if line.startswith(reader)]
    got = [line for line in lines if line.startswith("frame")]
    for number, (payload, line) in enumerate(zip(frames, got)):
        first, body = line.split(" ", 3)[3].split(":")
        data = bytes(int(word, 16) & 0xFF for word in body.split())
        data = bytes(int(f"{b:08b}"[::-1], 2) for b in data) if r.turned else data
        if (int(first, 16), data) != (0x8000 | len(payload), payload):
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
        found = timing.receive_clock(slower)
        try:
            return found and not heard(slower, make, found[:3], gap)
        except NoFit:
            return False
    part = smallest(RATES, at)
    if part:
        rate = round(spec["rate_bps"] * part)
        raise NoFit("rate", spec["rate_bps"], rate, f"the program keeps up to {rate} bit/s, and this is {spec['rate_bps']}: {problem}")
    raise NoFit("rehearsal", 1, 0, f"the rehearsal fails at any rate: {problem}")


def sending(spec, s, slot):
    """Raises NoFit if the edges on the wire are not where the description puts them. s: Sender. slot(payload): its words."""
    rng = random.Random(spec["rate_bps"])
    frames = payloads(spec, rng, True)[:s.slots]
    if not spec["frame"]["fixed_length"]:
        frames[-1] = bytes(rng.randrange(256) for _ in range(20))
    page = {0: len(frames), 1: 0}
    for number, payload in enumerate(frames):
        page |= {s.ring + number * s.size + i: word for i, word in enumerate(slot(payload))}
    bit, now = s.hz / spec["rate_bps"], 0.0
    for payload in frames:
        now += (wire.edges(spec, payload)[1] + wire.min_gap_bits(spec)) * bit
    settings = dict(LAST=ceil(now * 1.02 + 2000), DIV=timing.register(s.div), MID=s.mid, CTRL=0x81, WATCH=1)
    lines = run(s.program, page, s.units, [(0, 0)], settings)
    bring_in_time(lines)
    seen = line_edges(lines, spec["wires"]["idle"])
    for number, payload in enumerate(frames):
        count = len(wire.edges(spec, payload)[0])
        same_edges(spec, bit, payload, seen[:count], f"frame {number}")
        seen = seen[count:]


def bring_in_time(lines):
    late = [line for line in lines if line.startswith("error") and "received" not in line]
    if late:
        raise NoFit("rate", 0, 0, "the thread does not bring the words in time: " + late[0])


def line_edges(lines, idle):
    """[(clock, level of the wire)] at each change of line 0, which is 1 while the wire is not at its idle level."""
    out, level = [], idle
    for line in lines:
        if line.startswith("line"):
            _, at, bits = line.split()
            new = int(bits[-1] == "1") ^ idle
            if new != level:
                out.append((int(at), new))
                level = new
    return out


def same_edges(spec, bit, payload, got, name):
    """Half a clock for the rounding of each edge, and the error of the clock that the device allows."""
    want = [(time * bit, level) for time, level in wire.edges(spec, payload)[0]]
    if [level for _, level in got] != [level for _, level in want]:
        raise NoFit("rehearsal", 1, 0, f"{name} has other edges")
    for (at, _), (time, _) in zip(got, want):
        off = abs(at - got[0][0] - (time - want[0][0]))
        slip = 1.5 + time * spec["clock"]["ppm"] * 1e-6 + shape_error(spec) * bit
        if off > slip:
            raise NoFit("edges", round(off), round(slip), f"{name}: an edge is {off:.1f} clocks away from its place")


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


def exchange(spec, a, commands, silent, sign, gap, limit):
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
    bring_in_time(lines)
    groups, resumed = answers_of(lines, spec["wires"]["idle"])
    asked = [number for number in range(len(commands)) if number not in silent]
    frames = [line for line in lines if line.startswith("frame")]
    for number, line in enumerate(frames[:len(commands)]):
        if (int(line.split()[3][:4], 16) >> 15 == 1) != (number not in silent):
            raise NoFit("rehearsal", 1, 0, f"command {number} of {len(commands[number])} bytes arrives wrong")
    if len(groups) != len(asked) or len(frames) != len(commands):
        raise NoFit("rehearsal", 1, 0, f"{len(groups)} answers of {len(asked)}")
    markers = [at for at, level in changes if level & 16]
    offsets, found = [0] + [now - at for now, at in zip(resumed, markers)], []
    for count, (number, edges) in enumerate(zip(asked, groups)):
        same_edges(spec, bit, a.answers[commands[number][0] & 3], edges, f"the answer to command {number}")
        early = max(at for at, level in changes if at <= ends[number] + 1 and level < 16)
        found.append(((edges[0][0] - offsets[count] - ends[number]) / bit, (edges[0][0] - offsets[count] - early) / bit))
    return found
