"""The description of a protocol: a dictionary written by hand with describe(), or drawn by verif/draw. check() refuses what makes no sense.

Something that makes sense and does not fit in the chip is not refused here: that is NoFit, with the limit, from fit().
"""
import clockwire
import linecode

MODES = ("only_speak", "only_listen", "cmd_resp")
WIRES = ("single", "open_drain", "diff", "clk_chip", "clk_dev")
NAMED = ("nrz", "nrzi_1", "nrzi_0", "manchester_01", "manchester_10", "biphase_mark", "biphase_space", "rz", "pwm", "pdm", "ppm4")
ORDERS = ("msb_first", "lsb_first")
ENDS = ("in_frame", "fixed", "illegal_symbol", "end_of_signal")
NO_ILLEGAL = ("nrz", "nrzi_1", "nrzi_0")        # every level is a bit
WORST_PPM = 100_000                 # a clock that is off by more has no rate
SYNC = 8                            # bits that the line unit looks for


class Nonsense(ValueError):
    """The description contradicts itself, or a value has no meaning."""


def describe(*, rate_bps, mode, start, preamble="10101010", wires="single", idle=0, line_code="nrz", stuffing=("none", 0), taps=(),
             bit_order="msb_first", length="in_frame", check=("none",), ppm=100, jitter_ns=2.0, rise_ns=0, response_ns=None,
             min_gap_bits=4, clk_edge="rising", data_delay_ns=0):
    """The dictionary of a protocol, for a person who writes it by hand.

    line_code: a name, or a dictionary with its numbers. length: "in_frame", "illegal_symbol", "end_of_signal" or a number of bytes.
    wires: "single", "open_drain", "diff", or with a clock wire: "clk_chip" if the chip makes CLK, and "clk_dev" if the other device does.
    clk_edge: the one that samples. data_delay_ns: of the data after CLK, with "clk_chip". response_ns: (shortest, longest) time to an answer.
    check: ("none",), ("parity", odd) or ("crc", width, polynomial, first value, inverted at the end). taps: of the scrambler."""
    _number("rate_bps", rate_bps, 1)
    fixed = None if isinstance(length, str) else length
    checks = {"none": lambda: {}, "parity": lambda odd: {"odd": odd},
              "crc": lambda width, poly, init, invert=False, order=bit_order: {"width": width, "poly": poly, "init": init,
                                                                               "final_invert": bool(invert), "bit_order": order}}
    _one_of("check", check[0], checks)
    spec = {
        "wires": {"kind": wires, "idle": idle} | ({"rise_ns": rise_ns} if wires == "open_drain" else {}),
        "line_code": {"kind": line_code} if isinstance(line_code, str) else dict(line_code),
        "rate_bps": round(rate_bps),
        "clock": {"ppm": ppm, "jitter_ns": jitter_ns},
        "stuffing": {"mode": stuffing[0], "n": stuffing[1]},
        "scrambling": {"mode": "lfsr" if taps else "none", "taps": list(taps)},
        "frame": {"preamble_bits": _bits("preamble", preamble), "start_bits": _bits("start", start), "bit_order": bit_order,
                  "length_mode": length if fixed is None else "fixed", "fixed_length": fixed, "min_gap_bits": min_gap_bits},
        "check": {"kind": check[0]} | checks[check[0]](*check[1:]),
        "conversation": {"mode": mode},
    }
    if wires in linecode.CLOCKED:
        quarter = round(0.25 * clockwire.cycle_ns(spec), 2)
        spec["wires"] |= {"clk_edge": clk_edge} | ({"data_delay_ns": data_delay_ns} if wires == "clk_chip" else
                                                   {"setup_ns": quarter, "hold_ns": quarter})
    if mode == "cmd_resp":
        if not response_ns:
            raise Nonsense("commands and answers need response_ns")
        spec["conversation"] |= dict(zip(("response_min_ns", "response_max_ns"), response_ns))
    check_all(spec)
    return spec


def _bits(name, text):
    if not isinstance(text, str) or set(text) - set("01"):
        raise Nonsense(f"{name} is a text of 0 and 1, not {text!r}")
    return [int(bit) for bit in text]


def _number(name, value, least, most=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value >= least or most is not None and value > most:
        raise Nonsense(f"{name} is {value!r}, and it has to be a number from {least}" + (f" to {most}" if most is not None else ""))


def _whole(name, value, least, most=None):
    _number(name, value, least, most)
    if value != int(value):
        raise Nonsense(f"{name} is {value!r}, and it has to be a whole number")


def _one_of(name, value, options):
    if value not in options:
        raise Nonsense(f"{name} is {value!r}, and it has to be one of {', '.join(map(str, options))}")


def check_all(spec):
    """Raises Nonsense with the name of the first value that has no meaning."""
    _whole("rate_bps", spec["rate_bps"], 1)
    _one_of("mode", spec["conversation"]["mode"], MODES)
    _line_code(spec["line_code"])
    _wires(spec)
    _number("ppm", spec["clock"]["ppm"], 0, WORST_PPM)
    _number("jitter_ns", spec["clock"]["jitter_ns"], 0)
    _stuffing(spec)
    _frame(spec)
    _check_word(spec["check"])
    if spec["conversation"]["mode"] == "cmd_resp":
        soonest, latest = (spec["conversation"].get(f"response_{name}_ns", 0) for name in ("min", "max"))
        _number("the shortest answer time", soonest, 0)
        _number("the longest answer time", latest, soonest)
    if not _header_moves(spec):
        raise Nonsense("preamble and start pattern leave the line at rest, so nothing shows where a frame begins")


def _line_code(code):
    kind = code["kind"]
    _one_of("line_code", kind, (*NAMED, "invented"))
    missing = {"rz": {"duty_pct"}, "pwm": {"w0_pct", "w1_pct"}, "invented": {"states", "chips", "table"}}.get(kind, set()) - set(code)
    if missing:
        raise Nonsense(f"the line code {kind} needs {', '.join(sorted(missing))}")
    if kind == "rz":
        _number("duty_pct", code["duty_pct"], 1, 99)
    if kind == "pwm":
        _number("w0_pct", code["w0_pct"], 1, 99)
        _number("w1_pct", code["w1_pct"], code["w0_pct"] + 1, 99)
    if kind == "invented":
        _table(code)


def _table(code):
    _whole("states", code["states"], 1, 4)
    _whole("chips", code["chips"], 1, 4)
    if len(code["table"]) != code["states"]:
        raise Nonsense(f"the table has {len(code['table'])} states, and states is {code['states']}")
    for number, row in enumerate(code["table"]):
        words = [list(way["out"]) for way in row]
        if len(words) != 2 or words[0] == words[1]:
            raise Nonsense(f"state {number} needs two different words, one for each bit")
        for way in row:
            _whole(f"the next state of state {number}", way["next"], 0, code["states"] - 1)
            if len(way["out"]) != code["chips"] or set(way["out"]) - {0, 1}:
                raise Nonsense(f"a word of state {number} is {way['out']}, and it has to be {code['chips']} chips of 0 and 1")


def _wires(spec):
    wires = spec["wires"]
    _one_of("wires", wires["kind"], WIRES)
    _one_of("idle", wires["idle"], (0, 1))
    bit = 1e9 / spec["rate_bps"]
    if wires["kind"] == "open_drain":
        _one_of("idle of an open drain", wires["idle"], (1,))
        _number("rise_ns", wires.get("rise_ns", 0), 0, bit)
    if wires["kind"] in linecode.CLOCKED:
        if spec["line_code"]["kind"] == "pdm":
            raise Nonsense("the bits of pdm have different lengths, so they cannot follow a clock wire")
        _one_of("clk_edge", wires["clk_edge"], ("rising", "falling"))
        _number("data_delay_ns", wires.get("data_delay_ns", 0), 0, clockwire.cycle_ns(spec) / 2)


def _stuffing(spec):
    mode, n = spec["stuffing"]["mode"], spec["stuffing"]["n"]
    _one_of("stuffing", mode, ("none", "ones", "equal"))
    if mode != "none":                              # after each single bit, "equal" would stuff for ever
        _whole("the number of bits before a stuffed one", n, 2 if mode == "equal" else 1)
    _one_of("scrambling", spec["scrambling"]["mode"], ("none", "lfsr"))
    for tap in spec["scrambling"]["taps"]:
        _whole("a tap of the scrambler", tap, 1)
    if len(set(spec["scrambling"]["taps"])) != len(spec["scrambling"]["taps"]):
        raise Nonsense("a tap of the scrambler comes twice, and that is the same as none")


def _frame(spec):
    frame, code = spec["frame"], spec["line_code"]
    _one_of("bit_order", frame["bit_order"], ORDERS)
    _one_of("length", frame["length_mode"], ENDS)
    if frame["length_mode"] == "fixed":
        _whole("length", frame["fixed_length"], 1)
    if frame["length_mode"] == "illegal_symbol":
        states = range(code["states"]) if code["kind"] == "invented" else ()
        if code["kind"] in NO_ILLEGAL or any(linecode.illegal_word(code, state, spec["wires"]["idle"]) is None for state in states):
            raise Nonsense(f"in the line code {code['kind']} every symbol is a legal one, so none of them can end a frame")
    _number("min_gap_bits", frame.get("min_gap_bits", 0), 0)
    header = frame["preamble_bits"] + frame["start_bits"]
    if set(header) - {0, 1}:
        raise Nonsense("preamble and start pattern are made of 0 and 1")
    if len(header) < SYNC:
        raise Nonsense(f"the receiver looks for {SYNC} bits: preamble and start pattern together are shorter")


def _check_word(check):
    _one_of("check", check["kind"], ("none", "parity", "crc"))
    if check["kind"] == "parity":
        _one_of("odd of the parity", check["odd"], (0, 1))
    if check["kind"] == "crc":
        _whole("the width of the CRC", check["width"], 1)
        _whole("the polynomial of the CRC, without its highest term,", check["poly"], 1, (1 << check["width"]) - 1)
        _whole("the first value of the CRC", check["init"], 0, (1 << check["width"]) - 1)
        _one_of("the order of the CRC", check["bit_order"], ORDERS)


def _header_moves(spec):
    import frame
    idle, plain = spec["wires"]["idle"], spec | {"frame": spec["frame"] | {"length_mode": "fixed"}}
    header = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]
    return any(level != idle for symbol in frame.symbols(plain, header) for _, level in symbol)
