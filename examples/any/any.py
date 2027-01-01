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
import clockwire  # noqa: E402
import linecode  # noqa: E402
import receive  # noqa: E402
import send  # noqa: E402
from timing import NoFit  # noqa: E402,F401

HOST_WORD_NS = 2000                 # 16 bits at 8 MHz
HOST_WORDS = {"only_speak": 10, "only_listen": 4}       # words of the host for each frame, besides its data
MODES = {"only_speak": receive.receiver, "only_listen": send.sender, "cmd_resp": answer.answerer}
PORTS = {receive.Receiver: receive.Port, send.Sender: send.Port, answer.Answerer: answer.Port}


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
    """Fit, or NoFit with the reason in numbers."""
    mode = spec["conversation"]["mode"]
    found = MODES[mode](spec)
    if mode == "only_listen":
        return Fit(spec, found, found.hz, 1, 1, len(found.program.words))
    if mode == "only_speak":
        return Fit(spec, found, found[0].hz, 1, len(found[1]), len(found[0].program.words))
    way, units, clock, turn, shape = found[0]
    longest = [bytes(spec["frame"]["fixed_length"] or 1)] * 4
    return Fit(spec, found, clock[0], 1, 2, len(answer.build(spec, way, units, clock, longest, turn, shape).receiver.program.words))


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


def host_limit(spec, payload):
    """Payload bits per second that a host at 8 MHz can take or give, for frames of so many bytes, whatever the wire can do."""
    mode = spec["conversation"]["mode"]
    data = payload if mode == "only_speak" else send.slot_words(spec, payload)
    return payload * 8e9 / ((HOST_WORDS[mode] + data) * HOST_WORD_NS)


def describe(*, rate_bps, mode, start, preamble="10101010", wires="single", idle=0, line_code="nrz", stuffing=("none", 0), taps=(),
             bit_order="msb_first", length="in_frame", check=("none",), ppm=100, jitter_ns=2.0, rise_ns=0, response_ns=None,
             min_gap_bits=4, clk_edge="rising", data_delay_ns=0):
    """The dictionary of a protocol, for a person who writes it by hand.

    line_code: a name, or a dictionary with its numbers. length: "in_frame", "illegal_symbol", "end_of_signal" or a number of bytes.
    wires: "single", "open_drain", "diff", or with a clock wire: "clk_chip" if the chip makes CLK, and "clk_dev" if the other device does.
    clk_edge: the one that samples. data_delay_ns: of the data after CLK, with "clk_chip". response_ns: (shortest, longest) time to an answer.
    check: ("none",), ("parity", odd) or ("crc", width, polynomial, first value, inverted at the end). taps: of the scrambler."""
    fixed = length if isinstance(length, int) else None
    checks = {"none": lambda: {}, "parity": lambda odd: {"odd": bool(odd)},
              "crc": lambda width, poly, init, invert=False, order=bit_order: {"width": width, "poly": poly, "init": init,
                                                                               "final_invert": bool(invert), "bit_order": order}}
    bits = lambda text: [int(bit) for bit in text]
    spec = {
        "wires": {"kind": wires, "idle": idle} | ({"rise_ns": rise_ns} if wires == "open_drain" else {}),
        "line_code": {"kind": line_code} if isinstance(line_code, str) else dict(line_code),
        "rate_bps": round(rate_bps),
        "clock": {"ppm": ppm, "jitter_ns": jitter_ns},
        "stuffing": {"mode": stuffing[0], "n": stuffing[1]},
        "scrambling": {"mode": "lfsr" if taps else "none", "taps": list(taps)},
        "frame": {"preamble_bits": bits(preamble), "start_bits": bits(start), "bit_order": bit_order,
                  "length_mode": "fixed" if fixed else length, "fixed_length": fixed},
        "check": {"kind": check[0]} | checks[check[0]](*check[1:]),
        "conversation": {"mode": mode},
    }
    spec["frame"]["min_gap_bits"] = min_gap_bits
    if wires in linecode.CLOCKED:
        quarter = round(0.25e9 * clockwire.cycle_bits(spec) / rate_bps, 2)
        spec["wires"] |= {"clk_edge": clk_edge} | ({"data_delay_ns": data_delay_ns} if wires == "clk_chip" else
                                                   {"setup_ns": quarter, "hold_ns": quarter})
    if len(preamble + start) < 8:
        raise ValueError("the receiver looks for 8 bits: preamble and start pattern together are shorter")
    if mode == "cmd_resp":
        if not response_ns:
            raise ValueError("commands and answers need response_ns")
        spec["conversation"] |= dict(zip(("response_min_ns", "response_max_ns"), response_ns))
    return spec
