"""Longest runs, bit timer and chip clock for a drawn protocol."""
from dataclasses import dataclass
from math import ceil, floor

from linecode import chips_of, clocked, ends_by_silence

RUN_LIMIT = 2300                    # chips: more than the longest frame has
FASTEST = 60_000_000
SLOWEST = 1_000_000
DIV_MOST = 4096                     # written as 0


class NoFit(Exception):
    """The chip cannot do it. key: short reason for the tables. need, have: the numbers."""

    def __init__(self, key, need, have, text):
        super().__init__(text)
        self.key, self.need, self.have = key, need, have


def register(div):
    """DIV as the line unit wants it: 12 bits, and 4096 is written as 0."""
    assert 1 <= div <= DIV_MOST, f"DIV {div}"
    return 0 if div == DIV_MOST else div


@dataclass(frozen=True)
class Fraction:
    """A bit timer with a fraction: a bit lasts DIV clocks, and one more when the accumulator overflows. A restart clears the accumulator.
    own_sender: the transmit timer has one too. If not, a sender takes the receive timer with TXSYNC."""
    bits: int = 4
    own_sender: bool = True


def fraction_steps(clocks, fraction):
    """(DIV, numerator) around a period in clocks."""
    size = 1 << fraction.bits if fraction else 1
    near = floor(clocks * size)
    return [divmod(n, size) for n in (near, near + 1)]


def _next_stuff(mode, n, state, bit):
    """Run of equal bits, or of ones, after a bit. state = (value, length)."""
    value, length = state
    if mode == "none":
        return state
    if mode == "ones":
        return (1, length + 1) if bit else (1, 0)
    return (bit, length + 1) if bit == value else (bit, 1)


def _forced(mode, n, state):
    """The stuffed bit that has to come now, or None."""
    if mode == "none" or state[1] < n:
        return None
    return 0 if mode == "ones" else 1 - state[0]


def _encode(spec, line, bit):
    """Chips of a bit and the state of the line code after it. line = (state of the machine, level)."""
    kind, (state, level) = spec["line_code"]["kind"], line
    if kind == "invented":
        way = spec["line_code"]["table"][state][bit]
        return way["out"], (way["next"], way["out"][-1])
    if kind == "nrz":
        return [bit], (0, bit)
    if kind in ("nrzi_1", "nrzi_0"):
        level ^= bit if kind == "nrzi_1" else 1 - bit
        return [level], (0, level)
    if kind.startswith("manchester"):
        first = bit if kind == "manchester_01" else 1 - bit
        return [first, 1 - first], (0, 1 - first)
    if kind.startswith("biphase"):
        middle = bit if kind == "biphase_mark" else 1 - bit
        return [1 - level, 1 - level ^ middle], (0, 1 - level ^ middle)
    raise ValueError(kind)


def longest_run(spec):
    """Most equal chips in a row in any legal frame. For return-to-zero, most bits from one pulse to the next."""
    kind, idle = spec["line_code"]["kind"], spec["wires"]["idle"]
    mode, n = spec["stuffing"]["mode"], spec["stuffing"]["n"]
    if kind == "ppm4":
        return 6
    if kind in ("pwm", "pdm"):
        return 1
    header = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]
    pulses = kind == "rz"

    def step(line, run, chips):
        best, (level, length) = 0, run
        for chip in chips:
            length = (1 if chip else length + 1) if pulses else (length + 1 if chip == level else 1)
            level = chip
            best = max(best, length)
        return line, (level, length), best

    line, run, best = (0, idle), (None, 0), 0
    for bit in header:
        chips, line = ([bit], line) if pulses else _encode(spec, line, bit)
        line, run, longest = step(line, run, chips)
        best = max(best, longest)
    seen, todo = set(), [(line, (None, 0), run)]
    while todo:
        here = todo.pop()
        if here in seen:
            continue
        seen.add(here)
        line, stuff, run = here
        forced = _forced(mode, n, stuff)
        for bit in (0, 1) if forced is None else (forced,):
            chips, after = ([bit], line) if pulses else _encode(spec, line, bit)
            after, run2, longest = step(after, run, chips)
            best = max(best, longest)
            if best >= RUN_LIMIT:
                length = spec["frame"]["fixed_length"] or 64
                return min(RUN_LIMIT, (length * 8 + 40) * chips_of(spec))
            if forced is not None:
                stuff2 = (1, 0) if mode == "ones" else (forced, 1)
            else:
                stuff2 = _next_stuff(mode, n, stuff, bit)
            todo.append((after, stuff2, run2))
    return best


def chip_ns(spec):
    """The time that the receive timer counts: a chip, or a bit for the codes of one pulse per bit."""
    return 1e9 / spec["rate_bps"] / chips_of(spec)


def receive_window(spec, hz, run, fraction=None):
    """(div, mid) that find every bit, or None. Both fit their registers: 4096 clocks at most."""
    found = _receive_window(spec, hz, run, fraction)
    return found if found and found[0] <= DIV_MOST and found[1] < DIV_MOST else None


def _receive_window(spec, hz, run, fraction):
    """Values of DIV and MID that find every bit, for any payload, phase, clock error and jitter: (div, mid), or None.

    Distances are in clocks from the first sample after an edge, and the next edge is `count` chips later."""
    clock = 1e9 / hz
    wires, kind, code = spec["wires"], spec["line_code"]["kind"], spec["line_code"]
    chip, error, shake = chip_ns(spec), spec["clock"]["ppm"] * 1e-6, 2 * spec["clock"]["jitter_ns"]
    first = lambda ns: floor((ns / (1 + error) - shake) / clock + 1e-9)
    last = lambda ns: ceil((ns / (1 - error) + shake) / clock - 1e-9)
    rise = wires.get("rise_ns", 0)
    bad, silent = spec["frame"]["length_mode"] == "illegal_symbol", ends_by_silence(spec)
    if kind == "pwm" and silent:                    # a bit and a half
        mid = _between(last(code["w0_pct"] / 100 * chip + rise), first(code["w1_pct"] / 100 * chip - rise))
        return (max(ceil(1.5 * chip / clock), last(chip) + 2), mid) if mid is not None else None
    if kind == "pwm":
        mid = _between(last(code["w0_pct"] / 100 * chip + rise), first(code["w1_pct"] / 100 * chip - rise))
        div = _between(last(code["w1_pct"] / 100 * chip + rise), first((1.25 if bad else 2) * chip - rise), wanted=round(0.87 * chip / clock))
        return (div, mid) if mid is not None and div is not None and div > mid else None
    if kind == "pdm":
        div = _between(last(chip * 2 / 3), first(chip * 4 / 3))
        mid = _between(last(chip / 3 + rise), first(chip - rise)) if bad else 1
        return (div, mid) if div is not None and mid is not None and mid < div else None
    if clocked(spec) and kind != "ppm4":
        if kind == "rz" and bad:
            mid = _between(last(code["duty_pct"] / 100 * chip + rise), first(chip - rise))
            return None if mid is None else (4095, mid)
        return (1, 0) if first(min_half_period(spec)) >= 2 else None
    skew = 0 if kind == "rz" else rise
    size = 1 << fraction.bits if fraction else 1
    for div, part in sorted(fraction_steps(chip / clock, fraction), key=lambda t: abs(t[0] + t[1] / size - chip / clock)):
        if not 2 <= div <= DIV_MOST:
            continue
        low, high = 0, div - 1
        for count in range(1, run + 1):
            high = min(high, first(count * chip - skew) - 1 - (count - 1) * div - (count - 1) * part // size)
            low = max(low, last(count * chip + skew) - count * div - count * part // size)
        if kind == "rz" and bad:
            low = max(low, last(code["duty_pct"] / 100 * chip + rise))
        if low <= high:
            return div, (low + high) // 2
    return None


def min_half_period(spec):
    chips = 2 if spec["line_code"]["kind"] == "pdm" else 1
    return chip_ns(spec) / 2 / chips


def _between(low, high, wanted=None):
    """A sample from low to high - 1, near the wanted place."""
    if low > high - 1:
        return None
    return min(max(wanted if wanted is not None else (low + high) // 2, low), high - 1)


def receive_clock(spec):
    """(hz, div, mid, own): the fastest clock of the chip that receives this. own: 60 MHz does not work."""
    run = longest_run(spec)
    found = receive_window(spec, FASTEST, run)
    if found:
        return FASTEST, *found, False
    rate = spec["rate_bps"] * chips_of(spec)
    for div in range(FASTEST // rate, 2, -1):       # a whole number of clocks in each chip
        hz = div * rate
        if hz < SLOWEST:
            break
        found = receive_window(spec, hz, run)
        if found:
            return hz, *found, True
    return None


def why_no_clock(spec):
    """NoFit for a protocol that no clock of the chip receives."""
    run, ppm = longest_run(spec), spec["clock"]["ppm"]
    drift = run * ppm * 1e-6
    if drift > 0.4:
        return NoFit("clock drift", round(drift, 2), 0.5, f"the wire can stay at one level for {run} chips, and with {ppm} ppm the two clocks are "
                     f"{drift:.2f} chips apart at the end: with the rounding, a receiver has less than half a chip")
    return NoFit("clock, receive", 0, 0, "no clock of the chip samples every chip")


def send_clock(spec, ticks):
    """(hz, div, own) to send with so many ticks per bit. The mean rate has to be inside the tolerance."""
    rate, error = spec["rate_bps"] * ticks, spec["clock"]["ppm"] * 1e-6
    div = round(FASTEST / rate)
    if 1 <= div <= DIV_MOST and abs(FASTEST / div / rate - 1) <= error:
        return FASTEST, div, False
    div = min(FASTEST // rate, DIV_MOST)
    return (div * rate, div, True) if div >= 1 and div * rate >= SLOWEST else None
