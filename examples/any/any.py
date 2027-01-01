"""From the description of a protocol to a chip that speaks it.

    spec = describe(rate_bps=1_000_000, line_code="manchester_10", start="11010101", check=("crc", 8, 0x07, 0), mode="only_speak")
    how = fit(spec)                         # or NoFit, with the limit in numbers
    on_chip = add(board, spec, found=how)
    port = open_port(link, on_chip)         # on the host: receive(), send(payload) or change(number, answer)

fit() compiles the eFPGA, writes the program and rehearses both together, so a protocol that it accepts has already been through a simulation
with the worst clock and the worst jitter of its description.
"""
from dataclasses import dataclass
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "sw"), str(HERE)]

import answer  # noqa: E402
import maker  # noqa: E402
import receive  # noqa: E402
import send  # noqa: E402
from description import Nonsense, check_all, describe  # noqa: E402,F401
from timing import Fault, NoFit  # noqa: E402,F401

MODES = {"only_speak": receive.receiver, "only_listen": maker.sender, "cmd_resp": answer.answerer}
PORTS = {receive.Receiver: receive.Port, send.Sender: send.Port, maker.Maker: send.Port, answer.Answerer: answer.Port}


@dataclass
class Fit:
    """How the chip does it."""
    spec: dict
    found: object                   # what add() needs, so that nothing is compiled twice
    hz: int                         # clock of the chip
    threads: int
    line_units: int
    words: int                      # of program

    def __str__(self):
        return (f"{self.threads} thread, {self.line_units} line unit{'s' * (self.line_units > 1)}, {self.words} instructions, "
                f"chip at {self.hz / 1e6:.6g} MHz")


def fit(spec):
    """Fit, or NoFit with the reason in numbers. Nonsense: the description has no meaning. Fault: a mistake of this compiler."""
    check_all(spec)
    for key, have, most, text in registers(spec):
        if have > most:
            raise NoFit(key, have, most, f"{text} {have}, and the chip has room for {most}")
    mode = spec["conversation"]["mode"]
    try:
        found = MODES[mode](spec)
    except NoFit as error:
        if error.key != "rehearsal":
            raise
        # the simulation goes wrong, and no slower rate and no longer silence helps: that says nothing about the chip
        raise Fault(f"the rehearsal fails and shows no limit: {error}") from None
    if mode == "only_listen":
        return Fit(spec, found, found.hz, 1, 1, len(found.program.words))
    if mode == "only_speak":
        return Fit(spec, found, found[0].hz, 1, len(found[1]), len(found[0].program.words))
    way, units, clock, turn, shape = found[0]
    longest = [bytes(spec["frame"]["fixed_length"] or 1)] * 4
    return Fit(spec, found, clock[0], 1, 2, len(answer.build(spec, way, units, clock, longest, turn, shape).receiver.program.words))


def registers(spec):
    """(key, what the protocol wants, what the chip has, text) of what does not depend on time."""
    frame, stuffing = spec["frame"], spec["stuffing"]
    return [("length", frame["fixed_length"] or 0, receive.LONGEST, "the bytes of a payload are"),
            ("check", spec["check"].get("width", 0), 32, "the bits of the CRC are"),
            ("scrambler", max(spec["scrambling"]["taps"], default=0), 32, "the highest tap of the scrambler is"),
            ("stuffing", stuffing["n"] - (stuffing["mode"] == "equal") if stuffing["mode"] != "none" else 0, 15, "a counter of bits goes to")]


def add(board, spec, *, answers=None, cluster=0, thread=0, group=0, pins=("uio0", "uio1"), found=None):
    """Puts the protocol on a Board. The line unit is the one of the thread. A receiver also takes the data memory of the thread beside it, and
    its eFPGA may need the second line unit. A sender takes two pages of data. With answers it takes the two line units and all the data memory.
    pins: the data wire, and the second one of a pair. answers: four payloads, for a protocol of commands and answers."""
    place = dict(cluster=cluster, thread=thread, group=group, pins=pins, found=(found or fit(spec)).found)
    mode = spec["conversation"]["mode"]
    if mode == "cmd_resp":
        return answer.add(board, spec, answers, **place)
    return (send if mode == "only_listen" else receive).add(board, spec, unit=thread // 2, **place)


def program_of(on_chip):
    """The program, for Chip.load({thread: program}) or the loader of the host."""
    return on_chip.receiver.program if isinstance(on_chip, answer.Answerer) else on_chip.program


def open_port(link, on_chip, **options):
    return PORTS[type(on_chip)](link, on_chip, **options)
