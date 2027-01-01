"""What the eFPGA sees after the last bit of a frame, until it can tell that the frame is over.

A quiet line is not a legal signal for ever: it breaks the rule of the line code or the rule of the stuffing. Until then it may look like a few
bits more. This module follows the decoder from every state in which a frame can end, and gives the smallest and the largest number of them.
"""
from dataclasses import dataclass

from linecode import chips_of, marks_end

FAR = 64                            # chips of silence after which the end is taken as not visible


@dataclass(frozen=True)
class Tail:
    least: int                      # extra bits that reach the program
    most: int
    late: float                     # chips from the end of the frame to the chip that shows it, at worst


def read_word(code, places, state, chips):
    """(bit, legal) as the eFPGA reads a symbol of an invented code: it looks at some of the chips only."""
    words = [way["out"] for way in code["table"][state]]
    match = [all(chips[i] == word[i] for i in places) for word in words]
    if any(match):
        return int(match[1]), True
    near = [sum(chips[i] == word[i] for i in places) for word in words]
    return int(near[1] > near[0]), False


def _states(spec):
    """(state of the line code, level of the last chip, run of the stuffing) after any legal body."""
    from timing import _encode, _forced, _next_stuff
    mode, n = spec["stuffing"]["mode"], spec["stuffing"]["n"]
    line = (0, spec["wires"]["idle"])
    for bit in spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]:
        _, line = _encode(spec, line, bit)
    seen, todo = set(), [(line, (None, 0))]
    while todo:
        here = todo.pop()
        if here in seen:
            continue
        seen.add(here)
        line, run = here
        forced = _forced(mode, n, run)
        for bit in (0, 1) if forced is None else (forced,):
            _, after = _encode(spec, line, bit)
            if forced is not None:
                left = (1, 0) if mode == "ones" else (forced, 1)
            else:
                left = _next_stuff(mode, n, run, bit)
            todo.append((after, left))
    return {(line, run) for line, run in seen if run != (None, 0) or mode == "none" if _forced(mode, n, run) is None}


def _symbols(spec, line, places):
    """Bits that the decoder reads from the pulse at the end, if there is one, and the silence, one by one: (bit, legal, chips so far)."""
    kind, (state, level), idle = spec["line_code"]["kind"], line, spec["wires"]["idle"]
    size, wire = chips_of(spec), [1 - idle] * marks_end(spec) + [idle] * FAR
    for start in range(0, FAR - size, size):
        chips, done = wire[start:start + size], start + size
        if kind == "nrz":
            yield chips[0], True, done
        elif kind in ("nrzi_1", "nrzi_0"):
            yield int((chips[0] != level) == (kind == "nrzi_1")), True, done
        elif kind.startswith("manchester"):
            yield int(chips[1] == (kind == "manchester_10")), chips[0] != chips[1], done
        elif kind.startswith("biphase"):
            legal = chips[0] != level or chips[0] != idle      # only a quiet line is the end
            yield int((chips[1] != chips[0]) == (kind == "biphase_mark")), legal, done if legal else start + 1
        else:
            bit, legal = read_word(spec["line_code"], places[state], state, chips)
            yield bit, legal, start + 1 + max(i for p in places for i in p)
            state = spec["line_code"]["table"][state][bit]["next"]
        level = chips[-1]


def _follow(spec, line, run, places, strict):
    """(extra bits, chips) until the end shows, or None. strict: a wrong stuffed bit also ends the frame."""
    from timing import _forced, _next_stuff
    mode, n, extra = spec["stuffing"]["mode"], spec["stuffing"]["n"], 0
    for bit, legal, chips in _symbols(spec, line, places):
        if not legal:
            return extra, chips
        forced = _forced(mode, n, run)
        if forced is None:
            extra, run = extra + 1, _next_stuff(mode, n, run, bit)
        elif strict and bit != forced:
            return extra, chips
        else:
            run = (1, 0) if mode == "ones" else (bit, 1)
    return None


def silence(spec, places=None, strict=False):
    """Tail of a frame that ends in silence, or None if the end does not show in every case."""
    kind, stuffed = spec["line_code"]["kind"], spec["stuffing"]["mode"] != "none"
    if kind == "pwm":
        return Tail(0, 0, 0.5)                      # DIV is one bit and a half, from the last pulse
    if kind == "pdm":
        return Tail(0, 0, 2)
    if kind == "ppm4":
        return Tail(0 if stuffed else 1, 2, 3.5)    # a bit that fills the last symbol, and the first bit of an empty one
    if kind == "rz":
        n = spec["stuffing"]["n"]
        return Tail(n - 1, n + 1, n + 1.5) if marks_end(spec) and strict and spec["stuffing"]["mode"] == "equal" else None
    found = [_follow(spec, line, run, places, strict) for line, run in _states(spec)]
    if None in found:
        return None
    return Tail(min(e for e, _ in found), max(e for e, _ in found), max(c for _, c in found) - 1.5)
