"""Longest runs, bit timer and chip clock for a drawn protocol."""
from math import ceil, floor

from linecode import chips_of, clocked, ends_by_clock, ends_by_silence, takes_clock

RUN_LIMIT = 2300                    # chips: more than the longest frame has
FASTEST = 60_000_000
SLOWEST = 1_000_000
STOPPED = 1.35                      # cycles without an edge of CLK, until the clock of the device has stopped
DIV_MOST = 4096                     # written as 0
SHORTEST_UNEVEN = 2                 # clocks: a timer of one clock has no moment to start it again


class NoFit(Exception):
    """The chip cannot do it. key: short reason for the tables. need, have: the numbers."""

    def __init__(self, key, need, have, text):
        super().__init__(text)
        self.key, self.need, self.have = key, need, have


class Fault(Exception):
    """A mistake of this compiler, and not a limit of the chip: its Verilog does not compile, or its own rehearsal fails and no number says why."""


def register(div):
    """DIV as the line unit wants it: 12 bits, and 4096 is written as 0."""
    assert 1 <= div <= DIV_MOST, f"DIV {div}"
    return 0 if div == DIV_MOST else div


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
    kind = spec["line_code"]["kind"]
    if kind == "ppm4":
        return 6
    return 1 if kind in ("pwm", "pdm") else _longest(spec, lambda length, chip, level: length + 1 if chip == level else 1)


def longest_quiet(spec):
    """Most bits in a row at the idle level between two other levels of a frame, or after the last one."""
    kind, idle = spec["line_code"]["kind"], spec["wires"]["idle"]
    if kind in ("pwm", "pdm", "ppm4"):
        return {"pwm": 1, "pdm": 1, "ppm4": 3}[kind]
    if kind == "rz":
        return longest_run(spec) - spec["line_code"]["duty_pct"] / 100
    return _longest(spec, lambda length, chip, level: length + 1 if chip == idle else 0) / chips_of(spec)


def _longest(spec, count):
    """Largest count over the chips of any legal frame. count(before, chip, the chip before it)."""
    idle, mode, n = spec["wires"]["idle"], spec["stuffing"]["mode"], spec["stuffing"]["n"]
    header = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]
    pulses = spec["line_code"]["kind"] == "rz"

    def step(line, run, chips):
        best, (level, length) = 0, run
        for chip in chips:
            length = (1 if chip else length + 1) if pulses else count(length, chip, level)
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


def bit_steps(spec):
    """(shortest, longest) time between two bits that the eFPGA gives one right after the other, in bits. 4-PPM knows the two bits of a symbol in
    its last two slots, and a 0 of pulse distance is shorter than a 1."""
    return {"ppm4": (0.5, 1.5), "pdm": (2 / 3, 4 / 3)}.get(spec["line_code"]["kind"], (1, 1))


def closest_bits(spec, hz, div):
    """Clocks between two of those bits, at least: with a fast device, all the jitter, one clock of phase, and a timer whose period is a whole
    number of clocks. It is right again at each edge, and after the longest run it is most clocks away from the chips of the wire."""
    clock, kind = 1e9 / hz, spec["line_code"]["kind"]
    fast, shake = 1 / (1 + spec["clock"]["ppm"] * 1e-6), 2 * spec["clock"]["jitter_ns"] + spec["wires"].get("rise_ns", 0)
    away = 0
    if not takes_clock(spec) and kind not in ("pwm", "pdm"):
        chip = chip_ns(spec) * fast / clock
        away = max((longest_run(spec) - 1) * (div - chip), chip - div, 0)
    return floor(bit_steps(spec)[0] * 1e9 / spec["rate_bps"] * fast / clock - shake / clock - away - 1)


def chip_ns(spec):
    """The time that the receive timer counts: a chip, or a bit for the codes of one pulse per bit."""
    return 1e9 / spec["rate_bps"] / chips_of(spec)


def receive_window(spec, hz, run):
    """(div, mid) that find every bit, or None. Both fit their registers: 4096 clocks at most."""
    found = _receive_window(spec, hz, run)
    return found if found and found[0] <= DIV_MOST and found[1] < DIV_MOST else None


def _receive_window(spec, hz, run):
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
        other = (1 if clocked(spec) else 1.25) if bad else 2           # bits until the next thing: the end of a long pulse, or the next one
        div = _between(last(code["w1_pct"] / 100 * chip + rise), first(other * chip - rise), wanted=round(0.87 * chip / clock))
        return (div, mid) if mid is not None and div is not None and div > mid else None
    if kind == "pdm":
        div = _between(last(chip * 2 / 3), first(chip * 4 / 3))
        mid = _between(last(chip / 3 + rise), first(chip - rise)) if bad else 1
        return (div, mid) if div is not None and mid is not None and mid < div else None
    if takes_clock(spec):
        if first(min_half_period(spec)) < 2:
            return None
        if ends_by_clock(spec):                     # a cycle and a part of the next one
            return max(round(STOPPED * chip / clock), last(chip) + 2), 0
        if kind == "rz" and bad:
            mid = _between(last(code["duty_pct"] / 100 * chip + rise), first(chip - rise))
            return None if mid is None else (4095, mid)
        return 1, 0
    skew = 0 if kind == "rz" else rise
    near = floor(chip / clock)
    for div in sorted((near, near + 1), key=lambda d: abs(d - chip / clock)):
        if not 2 <= div <= DIV_MOST:
            continue
        low, high = 0, div - 1
        for count in range(1, run + 1):
            high = min(high, first(count * chip - skew) - 1 - (count - 1) * div)
            low = max(low, last(count * chip + skew) - count * div)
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


# ---------------------------------------------------------------- a tick that is not a whole number of clocks
def period(div, pattern):
    """Mean clocks of a tick. pattern: for each tick in turn, 1 if it lasts one clock more than DIV. Empty: none of them."""
    return div + (sum(pattern) / len(pattern) if pattern else 0)


def _spread(ones, size):
    """A pattern with so many longer ticks, as evenly as possible."""
    place = [(2 * n * ones + size) // (2 * size) for n in range(size + 1)]
    return tuple(after - before for before, after in zip(place, place[1:]))


def away_from_place(pattern, start):
    """Most clocks between an edge and its place, seen from the first edge. start: see uneven()."""
    size, mean = len(pattern), sum(pattern) / len(pattern)
    place = [0]
    for longer in (pattern[1 if start == "run" else 0:] + pattern)[:2 * size]:
        place.append(place[-1] + longer - mean)
    if start == "run":                              # the first tick is never a longer one
        place = [0] + [at - mean for at in place[:-1]]
    if start == "any":
        return max(place) - min(place)
    return max(map(abs, place + [at - place[1] for at in place[1:]]))


def uneven(spec, ticks, sizes, start):
    """(DIV, pattern) that gives so many ticks in a bit at 60 MHz, inside the tolerance and the jitter of the description, or None. sizes: lengths
    that the pattern may have. start: what of the pattern a frame begins with. "load": its first tick. "run": the same, and that tick is not
    longer. "any": any of them."""
    ideal, error = FASTEST / (spec["rate_bps"] * ticks), spec["clock"]["ppm"] * 1e-6
    jitter, div = spec["clock"]["jitter_ns"] * FASTEST * 1e-9, int(ideal)
    if not SHORTEST_UNEVEN <= div < DIV_MOST:
        return None
    for size in sizes:
        for ones in (int((ideal - div) * size), int((ideal - div) * size) + 1):
            pattern = _spread(ones, size)
            if abs(period(div, pattern) / ideal - 1) <= error:
                turns = [pattern[n:] + pattern[:n] for n in range(size)]
                best = min(turns, key=lambda turn: away_from_place(turn, start))
                if away_from_place(best, start) <= jitter:
                    return div, best
    return None


def both_clocks(spec, ticks, pattern=()):
    """(hz, div, mid, div of the second unit, pattern): clocks of the chip that receive this, and give ticks periods in a bit to the other unit,
    which sends or makes CLK. The fastest first. pattern: of the other unit, see period()."""
    run, rate, error = longest_run(spec), spec["rate_bps"] * ticks, spec["clock"]["ppm"] * 1e-6
    div = round(FASTEST / rate)
    if not pattern and 1 <= div <= DIV_MOST and abs(FASTEST / div / rate - 1) <= error:
        window = receive_window(spec, FASTEST, run)
        if window:
            yield FASTEST, *window, div, ()
    for div in range(min(int(FASTEST / rate), DIV_MOST), SHORTEST_UNEVEN - 1 if pattern else 0, -1):
        hz = round(period(div, pattern) * rate)
        if hz < SLOWEST:
            return
        window = hz <= FASTEST and receive_window(spec, hz, run)
        if window:
            yield hz, *window, div, pattern


def choices(spec, ticks, sizes, start):
    """Clocks of both_clocks() to try: 60 MHz, or 60 MHz with a pattern and then the fastest one of its own. See uneven()."""
    plain = next(both_clocks(spec, ticks), None)
    if plain and plain[0] == FASTEST:
        return [plain]
    found, window = uneven(spec, ticks, sizes, start), receive_window(spec, FASTEST, longest_run(spec))
    return ([(FASTEST, *window, *found)] if found and window else []) + ([plain] if plain else [])


def slower_clocks(spec, clock, ticks, wanted):
    """Of both_clocks(), for a rehearsal: with about so many clocks in a bit, and slower than this clock."""
    found, run, pattern = [], longest_run(spec), clock[4]
    for clocks in wanted:
        for more in (1, 1.3, 1.6, 2, 3, 5):
            div = round(clocks * more / ticks)
            hz = round(period(div, pattern) * ticks * spec["rate_bps"])
            window = div and hz < clock[0] and receive_window(spec, hz, run)
            if window:
                found.append((hz, *window, div, pattern))
                break
    return found


def why_no_clock(spec):
    """NoFit for a protocol that no clock of the chip receives."""
    run, ppm = longest_run(spec), spec["clock"]["ppm"]
    drift = run * ppm * 1e-6
    if drift > 0.4:
        return NoFit("clock drift", round(drift, 2), 0.5, f"the wire can stay at one level for {run} chips, and with {ppm} ppm the two clocks are "
                     f"{drift:.2f} chips apart at the end: with the rounding, a receiver has less than half a chip")
    chip, shake = chip_ns(spec), 2 * spec["clock"]["jitter_ns"] + spec["wires"].get("rise_ns", 0)
    return NoFit("clock, receive", round(1e9 / FASTEST + shake, 1), round(chip, 1), f"the shortest level lasts {chip:.3g} ns, its edges move up to "
                 f"{shake:.3g} ns against each other, and the chip looks every {1e9 / FASTEST:.3g} ns")


def send_clocks(spec, ticks, sizes):
    """[(hz, div, pattern)] to send with so many ticks per bit. The mean rate has to be inside the tolerance. 60 MHz first."""
    rate, error = spec["rate_bps"] * ticks, spec["clock"]["ppm"] * 1e-6
    div = round(FASTEST / rate)
    if 1 <= div <= DIV_MOST and abs(FASTEST / div / rate - 1) <= error:
        return [(FASTEST, div, ())]
    found, div = uneven(spec, ticks, sizes, "load"), min(FASTEST // rate, DIV_MOST)
    own = [(div * rate, div, ())] if div >= 1 and div * rate >= SLOWEST else []
    return ([(FASTEST, *found)] if found else []) + own
