"""The eFPGA for a protocol with a clock wire.

With clk_chip the chip makes CLK: own_clock(). To receive, the program asks for it with tag[1], and the device answers to it.
With clk_dev the chip follows the clock of the device: follow().

One period of CLK is a cycle. Its first half is low if data is sampled at the rising edge, and high if it is sampled at the falling one, so data
changes where a cycle begins and is sampled in the middle.
"""
from math import ceil, floor

from linecode import chips_of

TXSYNC = 1 << 12                    # CTRL: the sender follows the receive timer
LISTEN = 1 << 5                     # TXC: tag[1]
PULSES = ("rz", "pwm")              # the eFPGA makes the pulse of each bit
FEW_TICKS = 16
EDGE_ERROR = 0.025                  # of a bit: a pulse may be this much longer or shorter than the description says
FOLLOW_ERROR = 0.05                 # the same, when the time of a bit comes from the other side
FOLLOW_HOLD = 0.35                  # of a cycle: the last chip stays so long after its sample
SETUP = HOLD = 0.25                 # of a cycle, if the description says nothing
REACTION = 3                        # clocks from an edge of CLK until the pin of data has changed, at most. A pulse has two more
STARTS = 4                          # clocks from the first level of a device until CLK begins, at most. If the unit also sends, one more
LOOKS = 0.05                        # of a cycle: a device that waits for the first level of a frame begins with CLK so much later


def makes_clock(spec):
    return spec["wires"]["kind"] == "clk_chip"


def follows_clock(spec):
    return spec["wires"]["kind"] == "clk_dev"


def rising(spec):
    """Data is sampled at the rising edge."""
    return spec["wires"]["clk_edge"] == "rising"


def shows_start(spec):
    """Data leaves its idle level where a frame begins, before the first edge of CLK. If not, the device has to know when to start CLK."""
    import frame
    return rising(spec) and frame.edges(spec, bytes(spec["frame"]["fixed_length"] or 1))[0][0][0] == 0


def free_running(spec):
    """The chip gives CLK all the time while it listens, because the device waits for an edge or its first level does not show."""
    return makes_clock(spec) and not shows_start(spec)


def cycle_ns(spec):
    return cycle_bits(spec) * 1e9 / spec["rate_bps"]


def last_edge(spec):
    """Cycles from the end of a command to its last edge, with the delay of the data, less the ones from the begin of an answer to its first."""
    code, late = spec["line_code"], spec["wires"].get("data_delay_ns", 0) / cycle_ns(spec)
    wide = {"rz": code.get("duty_pct", 0) / 100, "pwm": code.get("w1_pct", 0) / 100, "ppm4": 1}.get(code["kind"])
    wide = 1 if wide and spec["frame"]["length_mode"] == "illegal_symbol" else wide
    clock = 0 if rising(spec) else -0.5             # CLK falls
    data = late + clock if wide is None else late + wide - 1
    return max(clock, data) - (0.5 if rising(spec) and not shows_start(spec) else 0)


def unclear_end(spec):
    """Bits that data can be quiet inside a frame, if that is so long that the other side takes it for the end and CLK does not stop. Or None."""
    from frame import QUIET
    from timing import longest_quiet
    if spec["frame"]["length_mode"] != "end_of_signal" or spec["line_code"]["kind"] == "ppm4":      # each symbol of 4-PPM has a pulse
        return None
    quiet = longest_quiet(spec)
    return quiet if quiet >= QUIET else None


def cycle_bits(spec):
    """Length of a cycle, in bits."""
    kind = spec["line_code"]["kind"]
    return 2 if kind == "ppm4" else 1 if kind in PULSES else 1 / chips_of(spec)


def widths(spec):
    """Parts of a bit that the pulse of a 0 and of a 1 last."""
    code = spec["line_code"]
    return (0, code["duty_pct"] / 100) if code["kind"] == "rz" else (code["w0_pct"] / 100, code["w1_pct"] / 100)


def pulse_ticks(spec):
    """(ticks in a bit, ends of the pulses of a 0 and of a 1), or None. With a clock of its own there is a tick in the middle."""
    wanted = widths(spec)
    for ticks in range(4, FEW_TICKS + 1, 2 if makes_clock(spec) else 1):
        if all(abs(w * ticks - round(w * ticks)) / ticks <= EDGE_ERROR for w in wanted):
            return ticks, tuple(round(w * ticks) for w in wanted)
    return None


# ---------------------------------------------------------------- the chip makes the clock
def turns(spec, listens, sends=True):
    """(lengths that the pattern of timing.uneven() may have, which tick of it a frame begins with)."""
    counted = spec["line_code"]["kind"] in PULSES or spec["line_code"]["kind"] == "ppm4"
    sizes = range(2, FEW_TICKS + 1)
    if sends and counted:
        sizes = (4 if spec["line_code"]["kind"] == "ppm4" else (pulse_ticks(spec) or (1,))[0],)
    return sizes, ("any" if free_running(spec) else "run") if listens else "load"


def own_clock(spec, d, listens, sends=True, pattern=()):
    """Adds CLK on line[1], and data on line[0]. listens: also while the device speaks. pattern: see timing.period().

    The receive timer gives the time then, and TXSYNC has to be 1. To send it has to be 0, so that a frame begins at once, if there is no
    pattern."""
    kind, count, on = spec["line_code"]["kind"], None, "tx_act"
    if listens:
        on = "(run | tx_act)" if sends else "run"
    if sends and (kind in PULSES or kind == "ppm4"):
        _free_counter(d)
        count = "(run & rx_end) | tx_end" if listens else "tx_end"
        last = 3 if kind == "ppm4" else pulse_ticks(spec)[0] - 1
        d.counter = (count, f"~{on}", last, "tick", 0)
        late_half = "tick_q[1]" if kind == "ppm4" else f"(tick_q >= {(last + 1) // 2})"
    else:
        late_half = "~tx_half"
    half = late_half if rising(spec) else f"~{late_half}".replace("~~", "")
    if sends and kind in PULSES:
        d.regs["beat"] = (1, f"beat <= {on} & {half};")
        d.assigns["line[1]"] = "beat"
    else:
        d.assigns["line[1]"] = f"{on} & {half}"
    if sends:
        _data(spec, d, kind)
    if listens:
        _run(spec, d, count)
    d.stretch(pattern, on)


def _data(spec, d, kind):
    if kind not in PULSES:
        d.assigns["line[0]"] = "tx_act & tx_bit"
        return
    zero, one = pulse_ticks(spec)[1]
    d.assigns["tx_stall"] = "~tick_end"
    d.regs["pulse"] = (1, f"pulse <= tx_act & ({_short(zero, one)} | tag[0]);")
    d.assigns["line[0]"] = "pulse"


def _short(zero, one):
    """The pulse of this bit still lasts. tag[0], where it is used, makes it last the whole bit."""
    return f"(tx_bit ? tick_q < {one} : tick_q < {zero})" if zero else f"(tx_bit & tick_q < {one})"


def _run(spec, d, counted):
    """run: cycles go on for the device. It changes only where a cycle begins."""
    over = "rx_end & (tick_end | ~run)" if counted else "rx_end"
    if not free_running(spec):                      # the device shows its first symbol, and then wants the first edge
        active = "~pin[2]" if spec["wires"]["idle"] else "pin[2]"
        d.regs["run"] = (1, f"run <= tag[1] ? run | {active} : run & ~({over});")
        d.assigns["restart"] = "tag[1] & ~run"
    else:
        d.regs["run"] = (1, f"if ({over}) run <= tag[1];")


# ---------------------------------------------------------------- the device makes the clock
def spare(spec, hz, steps=None):
    """Clocks between the moment when data has changed and the one when the device wants it. Without steps the change follows the edge that begins a
    cycle. With them it comes so many clocks later than a change that follows the sample before."""
    clock, drift, cycle = 1e9 / hz, 1 + spec["clock"]["ppm"] * 1e-6, cycle_ns(spec)
    setup, shake = spec["wires"].get("setup_ns", SETUP * cycle), 2 * spec["clock"]["jitter_ns"]
    if has_shape(spec):
        return (pulse_room(spec) / drift - shake) / clock - REACTION - 2
    return ((cycle if steps else cycle / 2) / drift - shake - setup) / clock - REACTION - (steps or 0)


def half_step_ns(spec):
    """A pulse that is so far from its place has come to the next one: half a slot, or half a bit if there is one pulse in each bit."""
    return 1e9 / spec["rate_bps"] / (4 if spec["line_code"]["kind"] == "ppm4" else 2)


def pulse_room(spec):
    """Time that a pulse may come late without that. All of them follow their edge of CLK, but the first one of a frame may come before any edge,
    and a device begins with CLK a little after it: to the device the other pulses are later by that, too."""
    return half_step_ns(spec) - LOOKS * cycle_ns(spec) * rising(spec)


def late_start(spec, hz):
    """(ns from the first level of a device until CLK begins, how much later than its place the second pulse can be), at most. The first pulse
    comes before any edge of CLK and the others follow theirs."""
    begins = (STARTS + (spec["conversation"]["mode"] == "cmd_resp")) * 1e9 / hz
    return begins, begins + spec["wires"]["data_delay_ns"] + 2 * spec["clock"]["jitter_ns"]


def starting_in_time(spec, choose):
    """The clocks of choose(spec) with which the second pulse of a device is less than half a step late, and so not in the next place. NoFit if
    there is none, with the rate that has one."""
    clocks = choose(spec)
    if not makes_clock(spec) or not has_shape(spec) or spec["line_code"]["kind"] == "pwm" or free_running(spec):       # PWM only counts pulses
        return clocks
    good = lambda spec, clocks: [clock for clock in clocks if late_start(spec, clock[0])[1] <= half_step_ns(spec)]
    found, rate = good(spec, clocks), spec["rate_bps"]
    if found or not clocks:
        return found
    slower = ((spec | {"rate_bps": part * rate // 100}) for part in range(99, 0, -1))
    kept = next((slow["rate_bps"] for slow in slower if good(slow, choose(slow))), 0)
    begins, late = late_start(spec, max(clock[0] for clock in clocks))
    from timing import NoFit
    raise NoFit("rate", rate, kept, f"CLK begins up to {begins:.0f} ns after the first pulse of the device, so the second one can be {late:.0f} ns "
                f"late, and after {half_step_ns(spec):.0f} ns it is in the place of another one: it keeps about {kept} bit/s")


def steps(spec, hz):
    """For a clock so fast that an answer to its edge comes too late: see spare(). Data still changes after the edge that begins the cycle, because
    CLK is regular. None: that is not needed, or nothing shows the chip when to change the first chip."""
    if has_shape(spec) or not rising(spec) or spare(spec, hz) >= 0:
        return None
    first = ceil(cycle_ns(spec) / 2 * hz * 1e-9) - REACTION + 1
    return first if first > 1 and spare(spec, hz, first) >= 0 else None


def follow(spec, d, shape=None, pin=1):
    """Adds data on line[0], after the edge of CLK that begins a cycle, and line[1]: a frame leaves. shape: see follow_shape(). pin: where CLK
    enters."""
    kind, now, before = spec["line_code"]["kind"], f"pin[{pin}]", f"pin_q[{pin}]"
    if pin > 1:                                     # only the first two pins have their last value
        d.regs["was"] = (1, f"was <= {now};")
        before = "was"
    up, down = f"({now} & ~{before})", f"(~{now} & {before})"
    begins, samples = (down, up) if rising(spec) else (up, down)
    d.assigns["line[1]"] = "tx_act"
    if kind in PULSES or kind == "ppm4":
        _timed_symbols(spec, d, kind, begins, shape)
    elif rising(spec):                              # the next chip is ready when its cycle begins. The first one waits on the wire for CLK
        d.assigns["tx_stall"] = f"~{samples}"
        from timing import FASTEST
        late = steps(spec, FASTEST)
        if late:
            d.regs["late"] = (late, f"late <= {{late[{late - 2}:0], {samples}}};")
            begins = f"late[{late - 1}]"
        d.wires.append(f"wire change = {begins} | ~alive;")
        d.regs["alive"] = (1, "if (change) alive <= tx_act;")
        d.regs["level"] = (1, "if (change) level <= tx_act & tx_bit;")
        d.assigns["line[0]"] = "change ? tx_act & tx_bit : level"
        d.assigns["line[1]"] = "change ? tx_act : alive"
    else:                                           # after the last edge the chip stays for the time of the timer, and no edge ends it
        d.assigns["restart"] = samples
        d.regs["taken"] = (1, f"taken <= {samples} | (taken & ~rx_end);")
        d.assigns["tx_stall"] = "~taken"
        d.regs["level"] = (1, f"level <= tx_act & ({begins} ? tx_bit : level);")
        d.assigns["line[0]"] = f"tx_act & ({begins} ? tx_bit : level)"


def _timed_symbols(spec, d, kind, begins, shape):
    """Symbols with a shape inside a cycle: a timer starts with each cycle and ends a little before it."""
    start = begins
    if rising(spec):                                # nothing on CLK shows where the first cycle begins
        d.regs["begun"] = (1, "begun <= tx_act;")
        d.wires.append(f"wire start = {begins} | (tx_act & ~begun);")
        start = "start"
    _free_counter(d)
    ticks, places = shape
    d.counter = ("rx_end", start, ticks - 1, "tick", 0)
    d.assigns["restart"] = start
    d.regs["on"] = (1, f"on <= {start} | (on & ~(rx_end & tick_end));")
    if kind == "ppm4":
        d.assigns["tx_stall"] = "~on"
        d.regs["level"] = (1, "level <= tx_act & (on ? tx_bit : level);")       # the last slot lasts until the next cycle begins
        d.assigns["line[0]"] = "level & tx_act"
    else:
        d.assigns["tx_stall"] = "~(on & tick_end)"
        d.regs["pulse"] = (1, f"pulse <= on & tx_act & ({_short(*places)} | tag[0]);")
        d.assigns["line[0]"] = "pulse"


def _free_counter(d):
    if d.counter:
        from timing import NoFit
        raise NoFit("eFPGA", 2, 1, "the stuffing and the symbols to send both need the counter of an eFPGA")


def _room(spec, hz):
    """Clocks that a symbol may last, to end before the next edge of a fast device."""
    cycle = hz / spec["rate_bps"] * cycle_bits(spec)
    return cycle / (1 + spec["clock"]["ppm"] * 1e-6) - 2 * spec["clock"]["jitter_ns"] * hz * 1e-9 - 1


def follow_shape(spec, hz):
    """(ticks in a symbol, ends of the pulses of a 0 and of a 1), or None if the clock of the chip is too slow for it."""
    if spec["line_code"]["kind"] == "ppm4":
        return (4, None) if _room(spec, hz) >= 0.88 * hz / spec["rate_bps"] * 2 else None
    cycle, illegal, found = hz / spec["rate_bps"], spec["frame"]["length_mode"] == "illegal_symbol", []
    for ticks in range(4, FEW_TICKS + 1):
        div = floor(_room(spec, hz) / ticks)
        if div < 1 or illegal and ticks * div < 0.9 * cycle:
            continue
        places = tuple(round(w * cycle / div) for w in widths(spec))
        off = max(abs(p * div / cycle - w) for p, w in zip(places, widths(spec)))
        if off <= FOLLOW_ERROR and places[1] < ticks:
            found.append((off > EDGE_ERROR, ticks, places))
    return min(found)[1:] if found else None


def no_shape(spec, hz):
    """NoFit for a protocol without follow_shape(), with the rate that has one."""
    from timing import NoFit
    rate, room = spec["rate_bps"], _room(spec, hz)
    kept = next((part * rate // 100 for part in range(99, 0, -1) if follow_shape(spec | {"rate_bps": part * rate // 100}, hz)), 0)
    return NoFit("rate", rate, kept, f"the edges of CLK leave {room:.3g} clocks of each cycle for its pulses, and no whole number of clocks for a "
                 f"step gives their lengths: it keeps about {kept} bit/s")


def shape_fills(spec, hz, shape):
    """Whether whole clocks for each tick give nearly the same pulses with this clock of the chip."""
    room = _room(spec, hz)
    return shape[0] * (room // shape[0]) >= 0.96 * room


def follow_timer(spec, hz, shape):
    """(DIV, MID, bits of CTRL) to follow a clock."""
    if shape:
        return max(floor(_room(spec, hz) / shape[0]), 1), 0, follow_bits(spec)
    return 1 if rising(spec) else max(round(FOLLOW_HOLD * hz / spec["rate_bps"] * cycle_bits(spec)), 1), 0, follow_bits(spec)


def follow_bits(spec):
    """Bits of CTRL to follow a clock."""
    return TXSYNC if has_shape(spec) or not rising(spec) else 0


def has_shape(spec):
    return spec["line_code"]["kind"] in (*PULSES, "ppm4")
