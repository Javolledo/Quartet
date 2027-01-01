"""Receives the frames of a drawn protocol: one thread and one line unit, or two when one eFPGA is too small.

The eFPGA gives bits without line code, stuffing and scrambling. The program takes them in bytes, compares the CRC register at the end of the
payload with the check that follows, and leaves the frame in a ring for the host. add() rehearses the program before it accepts a protocol.
"""
from dataclasses import dataclass
import hashlib
from math import ceil
from pathlib import Path
import re
import tempfile

from quartet import isa
from quartet.asm import assemble
from quartet.fabric import FabricError, cached_words

import clockwire
import frame as wire
import linecode
import rehearse
import timing
from timing import Fault, NoFit

HEAD, TAIL, LOST, ON, ON_LAST, INVERT, LISTEN = 0, 1, 2, 3, 4, 5, 7      # words of the page
NOT_LISTENING = 12                  # CTRL of a second unit that makes CLK, while nobody receives
SNAPSHOTS = 32                      # CRC register, or parity, after each byte: two words
REVERSED = 128                      # lengths by their reversed bits, without the last one
SLOTS, SLOT_WORDS = 3, 80           # one of them is being filled
GOOD = 0x8000                       # in the first word of a slot, with the bytes of the payload
LONGEST = 64
CLOCKS = 4                          # clocks of an instruction
FULL = 13                           # flip-flops of an eFPGA that leave no hope for the rest of the logic
TRIES = 8                           # variants of the Verilog for each way
SOON = 64                           # with fewer clocks between two bits, the program cannot change the size of a word within its first bit
CRC_SOONEST, CRC_READ = 5, 8        # clocks from the last bit of a word until the program has read the high half of the CRC register
FAR = 32767                         # longest wait of one instruction
RXEN, MSB, HUNT, CRCSYNC, FABEN = 2, 4, 8, 16, 0x80
OFF = HUNT                          # CTRL of a unit that rests. With 0, its eFPGA would see one clock without rx_hunt when it starts
RXNB_SHIFT = 8
TXSYNC = clockwire.TXSYNC
PARITY_READ = 6                     # instructions from k_poll, when the bit is there, until the receiver goes off
CLOCK_STOPS = 1.3                   # cycles: CLK ends its last one, and data goes to its idle level
FLAG_RXF, FLAG_EV1 = 2, 8           # of the own unit. The other one: 16 times more


@dataclass
class Shape:
    """What the program needs to know of the description, and of the way that was chosen."""
    spec: dict
    bit: float                      # clocks
    way: str
    tail: object
    crc: object                     # linecode.Crc
    close: int                      # clocks between two bits, at least
    reply: object = None            # what comes after a good check, instead of only leaving the frame to the host: see answer.py

    def __post_init__(self):
        frame, check, spec = self.spec["frame"], self.spec["check"], self.spec
        self.mode, self.kind, self.fixed = frame["length_mode"], check["kind"], frame["fixed_length"]
        self.open = linecode.ends_open(spec)
        self.width = {"none": 0, "parity": 1}.get(self.kind, check.get("width", 0))
        self.words, self.last = -(-self.width // 8), (self.width - 1) % 8 + 1 if self.width else 8
        self.crc_lsb = self.kind == "crc" and check["bit_order"] == "lsb_first"
        # The check has to come out in the order of the register, and a parity bit at bit 0. The host can turn the payload.
        self.msb = {"crc": not self.crc_lsb, "parity": False, "none": frame["bit_order"] == "msb_first"}[self.kind]
        self.turned = self.msb != (frame["bit_order"] == "msb_first")
        self.stuffed = spec["stuffing"]["mode"] != "none"
        self.odd = int(self.kind == "parity" and check["odd"])
        self.invert = (0xFFFFFFFF << 32 - self.width & 0xFFFFFFFF) if self.kind == "crc" and check["final_invert"] else 0
        self.early = linecode.early_pattern(spec)
        self.unit, self.summer = {"whole + sum": ("LU", "LUX"), "front + back": ("LUX", "LU")}.get(self.way, ("LU", "LU"))
        self.units = ("LU",) if self.unit == self.summer else ("LU", "LUX")
        shift = 0 if self.unit == "LU" else 4
        self.rxf, self.ev1 = FLAG_RXF << shift, FLAG_EV1 << shift
        self.flags = f"{self.unit}.RXF | {self.unit}.EV1"
        self.stale = self.flags + (" | LU.EV0" if self.early else "")
        self.quick = self.close < SOON
        # registers that hold a value for CTRL, to turn the receiver on again sooner
        spare = [] if self.width > 16 else ["r6"] if self.kind == "crc" or (self.kind == "parity" and self.open) else ["r6", "r5"]
        self.keeps = dict(zip(("on", "zero"), spare))


def program(s, pins, ring):
    """The assembly of the thread. ring: address of the slots."""
    text = [f".equ HEAD, {HEAD}", f".equ TAIL, {TAIL}", f".equ LOST, {LOST}", f".equ ON, {ON}", f".equ ON_LAST, {ON_LAST}",
            f".equ LISTEN, {LISTEN}", f".equ INVERT, {INVERT}", f".equ REVERSED, {REVERSED - 256}", f".equ ODD, {s.odd}",
            f".equ RING, {ring}", f".equ RING_END, {ring + SLOTS * SLOT_WORDS}", f".pin DATA, {pins[0]}", f".pin CLK, {pins[1]}",
            f".equ SNAPSHOTS, {SNAPSHOTS}", f".equ SLOT, {SLOT_WORDS}", f".equ NOT_LISTENING, {NOT_LISTENING}",
            "; r4: slot being filled, r1: next word in it, r5 and r6: CRC register after the payload",
            "        ldi r0, 0", "        st r0, [HEAD]", "        li r4, RING"]
    text += [f"        ld {s.keeps['on']}, [ON]"] if "on" in s.keeps else []
    text += [f"        ldi {s.keeps['zero']}, {OFF}"] if "zero" in s.keeps else []
    if clockwire.makes_clock(s.spec):
        text += ["        ld r0, [NOT_LISTENING]", "        st r0, LUX.CTRL", f"        ldi r0, {clockwire.LISTEN}", "        st r0, LUX.TXC"]
    text += s.off + s.on                            # the first frame finds the unit as any other one
    text += ["frame:"] + (_listen_late(s) if s.early else [])
    text += _open_ended(s) if s.open else _counted(s)
    text += _check(s)
    text += s.reply(s) if s.reply else _publish(s)
    return "\n".join(text) + "\n"


# ---------------------------------------------------------------- pieces
def _read_crc(s):
    if s.kind != "crc":
        return []
    return [f"        ld r5, {s.summer}.CRCH"] + ([f"        ld r6, {s.summer}.CRCL"] if s.width > 16 else [])


def _hold(s, on):
    """The CRC register stops at the end of the next word, or goes on. CLK, if this unit makes it, does not notice."""
    clock = clockwire.LISTEN if clockwire.makes_clock(s.spec) and s.unit == "LUX" else 0
    return [f"        ldi r0, {clock | on << 4 + linecode.HOLD_TAG}", f"        st r0, {s.unit}.TXC"]


def crc_way(spec, hz, div):
    """linecode.Crc: how the program gets the CRC register of a byte before the next bit changes it. Raises NoFit if it cannot."""
    if spec["check"]["kind"] != "crc":
        return linecode.Crc()
    need, have = CRC_READ + CLOCKS * (spec["check"]["width"] > 16), timing.closest_bits(spec, hz, div)
    if have >= need:
        return linecode.Crc()
    if not linecode.ends_open(spec):
        return linecode.Crc(hold=True)
    if need - have <= CRC_SOONEST - 1:              # the other unit has each bit one clock later without any register
        return linecode.Crc(late=need - have - 1, apart=True)
    least = need - CRC_SOONEST + 1
    rate = round(spec["rate_bps"] * max(have, 0) / least)
    raise NoFit("rate", spec["rate_bps"], rate, f"only the end of the frame tells which bits are the check, so the program keeps the CRC register of "
                f"each byte. It needs {least} clocks between two bits and has {have}: about {rate} bit/s, and this is {spec['rate_bps']}")


def _pause(clocks, register):
    """Instructions that last at least so many clocks."""
    if clocks <= 8 * CLOCKS:
        return ["        nop"] * max(ceil(clocks / CLOCKS), 0)
    times = ceil(clocks / FAR)
    return [f"        li {register}, {ceil(clocks / times)}", f"        sync {register}"] + [f"        waitt {register}"] * times


def _last_size(s, passed):
    """The size of the last word, after the first bit of the word before it. passed: instructions since that word could begin."""
    first = s.bit * (timing.bit_steps(s.spec)[1] * (1 + s.stuffed) + 0.3)       # a stuffed bit may come before it
    return _pause(first - passed * CLOCKS, "r0") + ["        ld r0, [ON_LAST]", f"        st r0, {s.unit}.CTRL"]


def _rearm(s):
    """(off, on). The eFPGA forgets everything while it is off. It may not see the end of this frame as the start of the next one."""
    free = "r3" if s.kind != "parity" and not s.open else "r7"
    zero, on = s.keeps.get("zero", free), s.keeps.get("on", "r7")
    own, stops = clockwire.makes_clock(s.spec), clockwire.makes_clock(s.spec) and not clockwire.free_running(s.spec)
    off = [] if "zero" in s.keeps else [f"        ldi {zero}, {OFF}"]
    off += [f"        st {zero}, {unit}.CTRL" for unit in s.units if unit == "LU" or not own]
    off += ["        ld r0, [NOT_LISTENING]", "        st r0, LUX.CTRL"] if own and "LUX" in s.units else []       # CLK goes on
    kind, chips, rest = s.spec["line_code"]["kind"], linecode.chips_of(s.spec), 0
    if s.mode != "end_of_signal":
        if kind == "invented" or (kind.startswith("biphase") and s.open):
            rest = (chips - 1) * s.bit / chips      # the symbol may go on after the chip that tells what it is
        if s.stuffed and not s.open:
            rest += s.bit * timing.bit_steps(s.spec)[1]         # the last bits may ask for a stuffed one after them
    if rest:                                        # the last edge of a slow device comes later, and after this it is a bit of the next frame
        clock = s.spec["clock"]
        rest = rest / (1 - clock["ppm"] * 1e-6) + 2 * clock["jitter_ns"] * s.bit * s.spec["rate_bps"] * 1e-9
    # instructions between the last bit and the one that turns the receiver on, besides this pause: to read a parity, off, waitp and st
    passed = PARITY_READ * (s.kind == "parity" and not s.open) + len(off) + 2
    s.rest = _pause(rest - passed * CLOCKS, "r0")
    text = [] if s.reply else list(s.rest)
    if stops:                                       # CLK ends its cycle, and data may not start it again before it has come to rest
        text += [f"        st {zero}, LUX.TXC"] + _pause(CLOCK_STOPS * clockwire.cycle_bits(s.spec) * s.bit + 8 - 2 * CLOCKS, "r0")
    else:
        text += [f"        waitp DATA, {s.spec['wires']['idle']}"]
    again = ([] if "on" in s.keeps else [f"        ld {on}, [ON]"]) + [f"        st {on}, {unit}.CTRL" for unit in s.units]
    clock = [f"        ldi r0, {clockwire.LISTEN}", "        st r0, LUX.TXC"]
    # after an answer: the other unit makes CLK for the device again
    s.back = ([] if "LUX" in s.units else ["        ld r0, [NOT_LISTENING]", "        st r0, LUX.CTRL"]) + again + clock
    return off, text + again + (clock if stops else [])


def _listen_late(s):
    """The start pattern also comes earlier in the header: the receiver looks for it only after that."""
    header, first = s.spec["frame"]["preamble_bits"] + s.spec["frame"]["start_bits"], 0.0
    # the first edge that the receiver looks at, in bits from the start of the frame
    by_clock = linecode.takes_clock(s.spec) and clockwire.follows_clock(s.spec)
    first = clockwire.cycle_bits(s.spec) / 2 if by_clock else wire.edges(s.spec, bytes(s.fixed or 1))[0][0][0]
    known = linecode.known(s.spec, header)
    soonest, latest = known[s.early - 8], known[-8]                     # bits that the receiver may not see, and has to see
    wait = ((soonest + latest) / 2 - first) * s.bit - 11
    if wait < 40:
        raise NoFit("early pattern", 40, round(wait), f"{wait:.0f} clocks from the first edge until the receiver has to look, and it needs 40")
    room, clock = (latest - soonest) / 2 * s.bit, s.spec["clock"]
    off = wait * clock["ppm"] * 1e-6 + 2 * clock["jitter_ns"] * s.bit * s.spec["rate_bps"] * 1e-9 + CLOCKS
    if off > room:
        raise NoFit("early pattern", round(off), round(room), f"the start pattern also comes {(latest - soonest) * s.bit:.0f} clocks sooner, and "
                    f"when the receiver has to look for it the two sides can be {off:.0f} clocks apart: {room:.0f} is the limit")
    times = ceil(wait / FAR)
    return ["        waite LU.EV0", "        ld r0, LU.CAP", "        at r0", f"        li r0, {round(wait / times)}"] + (
        ["        waitt r0"] * (times + 1)) + ["        ld r0, [LISTEN]"] + [f"        st r0, {unit}.CTRL" for unit in s.units]


# ---------------------------------------------------------------- the length is known, or comes in the first byte
def _counted(s):
    text = ["        mov r1, r4", "        addi r1, 1"] + (["        ldi r3, 0"] if s.kind == "parity" else [])
    parity = lambda register: [f"        xor r3, {register}"] if s.kind == "parity" else []
    if s.mode == "fixed":
        text += [f"        ldi r2, {s.fixed}"]
    else:
        text += [f"        waite {s.unit}.RXF", f"        ld r2, {s.unit}.RXD"] + parity("r2")
        if s.turned:                                # the page has the lengths in the other order
            text += ["        shr r2, r2", "        addi r2, REVERSED", "        own r2, r2", "        ld r2, [r2]"]
        text += ["        cmpi r2, 0", "        bz wrong", f"        cmpi r2, {LONGEST + 1}", "        bnn wrong"]
    text += ["        st r2, [r4]"]
    resize = s.kind == "crc" and s.last != 8
    early, hold = s.quick and resize and s.words == 1, s.crc.hold
    if early and s.mode == "fixed" and s.fixed == 1:
        raise NoFit("size of a word", 2, 1, "a check shorter than a byte after a payload of one byte, at this rate")
    if hold and s.mode == "fixed" and s.fixed == 1:
        text += _hold(s, True)
    last = lambda passed: (_hold(s, True) if hold else []) + (_last_size(s, passed + 2 * hold) if early else [])      # the next byte is the last
    if (early or hold) and s.mode == "in_frame":
        text += ["        cmpi r2, 1", "        bnz k_byte"] + last(8)
    text += [f"k_byte: waite {s.unit}.RXF"] + ([] if hold else _read_crc(s)) + [f"        ld r0, {s.unit}.RXD", "        st r0, [r1]",
                                                                               "        addi r1, 1"]
    text += parity("r0") + (["        cmpi r2, 2", "        bz soon"] if early or hold else []) + ["next:   djnz r2, k_byte"]
    text += _read_crc(s) + _hold(s, False) if hold else []
    if s.kind == "parity":                          # it stays at bit 0 of the shift register, whatever comes behind it
        text += [f"k_poll: ld r0, {s.unit}.STAT", "        swap r0, r0", "        tsti r0, 15", "        bz k_poll", f"        ld r0, {s.unit}.RXS",
                 "        andi r0, 1", "        xor r3, r0"] + s.arm
    else:
        for number in range(s.words):
            if s.quick and resize and number == s.words - 2:
                text += _last_size(s, 3)
            if number == s.words - 1 and resize and not s.quick:        # within the first bit of the last word
                text += ["        ld r0, [ON_LAST]", f"        st r0, {s.unit}.CTRL"]
            text += [f"        waite {s.unit}.RXF"]
            if number < s.words - 1:
                text += [f"        ld r0, {s.unit}.RXD", f"        st r0, [r1+{number}]"]
        text += s.arm                               # RXD keeps the last word
        if s.words:
            text += [f"        ld r0, {s.unit}.RXD", f"        st r0, [r1+{s.words - 1}]"]
    text += ["        teste LU.EV0"] if s.early else []
    text += ["        jmp check"]
    text += ["soon:"] + last(7) + ["        jmp next"] if early or hold else []
    return text + _wrong(s) if s.mode == "in_frame" else text


def _wrong(s):
    """A frame with an impossible length: the host gets no payload."""
    return ["wrong:"] + s.arm + [f"        teste {s.stale}", "over:   ldi r0, 0", "        st r0, [r4]", "        jmp bad"]


# ---------------------------------------------------------------- the wire tells the end
def _open_ended(s):
    """The check is what came last, so the CRC register is kept after each byte. The end may look like a few bits more: s.tail."""
    kept = s.kind != "none"
    text = ["        mov r1, r4", "        addi r1, 1", f"        ldi r2, {SLOT_WORDS - 2}"]
    text += ["        ldi r3, SNAPSHOTS", "        own r3, r3"] if kept else []
    text += ["        ldi r5, 0"] if s.kind == "parity" else []
    text += [f"k_byte: waite {s.flags}, get"] + _read_crc(s) + [f"        ld r0, {s.unit}.RXD", f"        tsti r7, {s.ev1}", "        bnz ended"]
    text += ["        xor r5, r0"] if s.kind == "parity" else []
    text += ["        st r5, [r3]"] if kept else []
    text += ["        st r6, [r3+1]"] if s.width > 16 else []
    text += ["        addi r3, 2"] if kept else []
    text += ["        st r0, [r1]", "        addi r1, 1", "        djnz r2, k_byte", "        jmp wrong               ; longer than any frame"]
    flags = "r7" if "zero" in s.keeps else "r2"
    text += ["ended:"] + ([] if flags == "r7" else ["        mov r2, r7"]) + s.arm
    text += [f"        teste {s.stale}   ; the quiet line may look like one more end", f"        tsti {flags}, {s.rxf}"]
    return text + _split(s) + ["        jmp check"] + _wrong(s)


def _split(s):
    """Where the payload ends. r1 - r4 - 1 bytes and the bits of a short word have come."""
    after = s.width + s.tail.least                  # bits after the payload, at least
    spread, whole, rest = s.tail.most - s.tail.least, after // 8, after % 8
    if rest and rest + spread < 8:
        return _split_short(s, spread, whole, rest)
    text = ["        ldi r2, 0", "        bz split"] + _short_word(s) + ["        addi r2, 1"] + _first_bit_on_top(s, None)
    text += ["        st r0, [r1]", "        cmpi r2, 8              ; a whole byte that came together with the end", "        bnz split",
             "        addi r1, 1", "        ldi r2, 0"]
    text += ["split:  mov r0, r1", "        sub r0, r4", f"        addi r0, -{whole + 1}"]
    if rest:
        text += [f"        addi r2, -{rest}", "        bnn enough", "        addi r0, -1", "        addi r2, 8"]
    text += [f"enough: cmpi r2, {spread + 1}", "        bnn over", "        cmpi r0, 1", "        bn over", f"        cmpi r0, {LONGEST + 1}",
             "        bnn over", "        st r0, [r4]"]
    if s.kind != "none":
        text += ["        mov r1, r4", "        add r1, r0", "        addi r1, 1", "        shl r0, r0", "        addi r0, SNAPSHOTS - 2",
                 "        own r3, r0"]
    return text + _snapshot(s, 0)


def _split_short(s, spread, whole, rest):
    """The same when a short word always comes last, and never a whole one more: half the instructions."""
    text = ["        bz over"] + _short_word(s) + [f"        addi r2, {1 - rest}", f"        cmpi r2, {spread + 1}", "        bnn over"]
    if s.kind != "none":
        text += _first_bit_on_top(s, None if spread else 8 - rest) + ["        st r0, [r1]"]
    text += ["        mov r0, r1", "        sub r0, r4", f"        addi r0, -{whole + 1}", "        cmpi r0, 1", "        bn over",
             f"        cmpi r0, {LONGEST + 1}", "        bnn over", "        st r0, [r4]"]
    text += [f"        addi r1, -{whole}"] if whole else []
    return text + _snapshot(s, whole + 1)


def _short_word(s):
    """r0: the word. r2: its bits, minus one."""
    return [f"        ld r2, {s.unit}.STAT", "        ror4 r2, r2", "        swap r2, r2", "        andi r2, 15", f"        ld r0, {s.unit}.RXD"]


def _first_bit_on_top(s, places):
    """The first bit goes to bit 7, as in a whole byte. places: how far, if it is always the same."""
    if s.kind != "crc" or not s.msb:
        return []
    if places is not None:
        return ["        shl r0, r0"] * places
    return [f"        ld r2, {s.unit}.STAT", "        ror4 r2, r2", "        swap r2, r2", "        andi r2, 15", "        addi r2, 1",
            "        mov r7, r2", "align:  cmpi r7, 8", "        bnn on_top", "        shl r0, r0",
            "        addi r7, 1", "        jmp align", "on_top:"]


def _snapshot(s, back):
    """The CRC register, or the parity, as it was so many bytes before the end. r3: after the last one."""
    if s.kind == "none":
        return []
    text = [f"        addi r3, -{2 * back}"] if back else []
    text += ["        ld r5, [r3]"] + (["        ld r6, [r3+1]"] if s.width > 16 else [])
    return text + (["        ld r3, [r1]", "        andi r3, 1", "        xor r3, r5"] if s.kind == "parity" else [])


# ---------------------------------------------------------------- both
def _check(s):
    """Falls into good, or jumps to bad."""
    text = ["check:"]
    if s.kind == "parity":
        text += ["        par r3, r3", "        cmpi r3, ODD", "        bnz bad"]
    if s.kind == "crc":
        text += _together(s)
        text += ["        ld r0, [INVERT]", "        xor r5, r0", "        cmp r5, r2", "        bnz bad"]
        text += ["        ld r0, [INVERT+1]", "        xor r6, r0", "        cmp r6, r3", "        bnz bad"] if s.width > 16 else []
    return text


def _together(s):
    """The received check in r2 and r3, in the place that it has in the CRC register: the high bits."""
    if not s.crc_lsb:
        def byte(number, register):                 # its bits begin at bit 7
            text = [f"        ld {register}, [r1+{number}]"]
            if number < s.words - 1 or s.last == 8:
                return text
            if s.open:                              # bits of the end of the frame may follow
                return text + [f"        andi {register}, {0xFF << 8 - s.last & 0xFF}"]
            return text + [f"        shl {register}, {register}"] * (8 - s.last)

        def pair(high, low, where):
            return byte(high, where) + [f"        swap {where}, {where}"] + (byte(low, "r0") + [f"        or {where}, r0"] if low < s.words else [])
        return pair(0, 1, "r2") + (pair(2, 3, "r3") if s.words > 2 else ["        ldi r3, 0"] if s.width > 16 else [])
    pair = lambda low, high, where: ([f"        ld {where}, [r1+{low}]"]
                                     + ([f"        ld r0, [r1+{high}]", "        swap r0, r0", f"        or {where}, r0"] if high < s.words else []))
    if s.width <= 16:
        return pair(0, 1, "r2") + ["        shl r2, r2"] * (16 - s.width)
    text = pair(0, 1, "r3") + pair(2, 3, "r2")
    for number in range(32 - s.width):
        text += ["        shl r2, r2", "        or r3, r3", f"        bnn low{number}", "        addi r2, 1", f"low{number}:  shl r3, r3"]
    return text


def _publish(s):
    """The slot goes to the host. If the ring is full the frame is lost and its slot is used again."""
    return ["good:   ld r0, [r4]", "        li r2, 0x8000", "        or r0, r2", "        jmp put",
            "bad:    ld r0, [r4]",
            "put:    st r0, [r4]", "        ld r0, [HEAD]", "        ld r2, [TAIL]",
            "        sub r2, r0", f"        addi r2, {SLOTS - 1}", "        bz full",
            "        addi r0, 1", "        st r0, [HEAD]", "        notify 1", "        addi r4, SLOT",
            "        li r0, RING_END", "        cmp r4, r0", "        bnz frame",
            "        li r4, RING", "        jmp frame",
            "full:   ld r0, [LOST]", "        addi r0, 1", "        st r0, [LOST]", "        jmp frame"]


@dataclass
class Receiver:
    """What add() decided, and what the host needs to read the frames."""
    program: object
    shape: Shape
    way: str
    hz: int
    div: int
    mid: int
    data: dict                      # words of the page
    sync: int
    curves: list                    # (POLY, SEED) of each unit
    cluster: int = 0
    thread: int = 0
    ring: int = 0
    units: object = None            # linecode.Units
    other_div: int = 1              # of the second unit, if it makes CLK

    @property
    def turned(self):
        return self.shape.turned


def polynomials(spec, way):
    """[(POLY, SEED)] of the first and the second unit."""
    check, taps = spec["check"], spec["scrambling"]["taps"]
    place = 32 - check.get("width", 0)
    crc = (check["poly"] << place, check["init"] << place) if check["kind"] == "crc" else (0, 0)
    mix = (linecode.taps_polynomial(taps), 0) if taps else (0, 0)
    if way in ("whole + sum", "front + back"):
        return [mix, crc] if way == "whole + sum" else [crc, mix]
    return [mix if taps and way == "whole" else crc]


def build(spec, way, units, clock, thread=0, cluster=0, pins=("uio0", "uio1"), reply=None, turn=0):
    """The program and the registers for one way. clock: (hz, div, mid), and div of the second unit if it makes CLK. reply, turn: see answer.py."""
    hz, div, mid, *other = clock
    s = Shape(spec, hz / spec["rate_bps"], way, units.tail, units.crc, timing.closest_bits(spec, hz, div), reply)
    s.off, s.on = _rearm(s)
    last = s.rest + ["        ldi r0, 0", "        st r0, LUX.TXC"] if clockwire.makes_clock(spec) else []       # CLK stops for the answer
    times = max(ceil(turn / FAR), 1)
    s.arm = s.off + (last + [f"        li r0, {ceil(turn / times)}", "        sync r0"] if reply else s.on)
    s.waits = [f"        li r0, {ceil(turn / times)}"] * (times > 1) + ["        waitt r0"] * (times - 1)      # the rest of a long wait
    ring = isa.data_address(thread ^ 1)
    header = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]
    code = assemble(program(s, pins, ring), "receive.s")
    listen = RXEN | FABEN | HUNT | CRCSYNC | (MSB if s.msb else 0) | (TXSYNC if clockwire.makes_clock(spec) else 0)
    pattern = header[-8:] if s.msb else header[:-9:-1]
    first = listen & ~RXEN if s.early else listen
    data = {HEAD: 0, TAIL: 0, LOST: 0, ON: first | 7 << RXNB_SHIFT, ON_LAST: listen | s.last - 1 << RXNB_SHIFT, INVERT: s.invert >> 16,
            INVERT + 1: s.invert & 0xFFFF, LISTEN: listen | 7 << RXNB_SHIFT, NOT_LISTENING: FABEN | TXSYNC | HUNT}
    if s.mode == "in_frame" and s.turned:
        data |= {REVERSED + n: int(f"{2 * n:08b}"[::-1], 2) for n in range(128)}
    return Receiver(code, s, way, hz, div, mid, data, int("".join(map(str, pattern)), 2), polynomials(spec, way), cluster, thread, ring, units,
                    *other[:1])


def compiled(text):
    """Configuration words of a fabric. FabricError: it is too big. A refusal takes the compiler up to half a minute, so it is kept too."""
    kept = Path(tempfile.gettempdir()) / "quartet-any" / (hashlib.sha256(text.encode()).hexdigest() + ".txt")
    if kept.exists():
        raise _too_big(kept.read_text(), text)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "fabric.v"
        path.write_text(text)
        try:
            return cached_words(path)
        except FabricError as error:
            found = _too_big(str(error), text)
            if isinstance(found, FabricError) and "timed out" not in str(error):        # those two can come from a busy computer
                kept.parent.mkdir(exist_ok=True)
                kept.write_text(str(error))
            raise found


def _too_big(message, text):
    """FabricError for a design that the eFPGA cannot hold. Any other message means that the Verilog is wrong, and that is a Fault."""
    if re.search(r"LUT|mapping|placement|four inputs|timed out", message):
        return FabricError(message)
    return Fault(f"the Verilog of the eFPGA does not compile: {message}\n{text}")


def flip_flops(text):
    return sum(int(high or 0) + 1 for high in re.findall(r"^   reg (?:\[(\d+):0\] )?\w+;", text, re.M))


def ways(spec, clock, drive=None):
    """(way, units, configuration words) that the compiler accepts, the cheapest first. One for each way. clock: (hz, div, ...). drive(design):
    what the second unit does besides, see send.drive()."""
    if linecode.ends_by_silence(spec) and not linecode.ways_to_end(spec):
        raise NoFit("end of the frame", *linecode.unclear_end(spec))
    reason = "every variant needs more flip-flops than an eFPGA has"
    for way, variants in linecode.receivers(spec, drive, crc_way(spec, *clock[:2])):
        for units in [u for u in variants if max(map(flip_flops, u)) <= FULL][:TRIES]:
            try:
                units = linecode.Units([*units, linecode.alone(drive)], units.tail, units.crc) if drive and len(units) == 1 else units
                yield way, units, [compiled(text) for text in units]
                break
            except FabricError as error:
                reason = str(error).split(":", 2)[-1].strip()
    raise NoFit("eFPGA", 17, 16, f"the eFPGA is too small: {reason}")


def receiver(spec):
    """(Receiver, configuration words of its units), rehearsed, or NoFit with the limit."""
    if clockwire.makes_clock(spec):
        clear_end(spec)
        clocks = clockwire.starting_in_time(
            spec, lambda s: timing.choices(s, 1 / clockwire.cycle_bits(s), *clockwire.turns(s, True, sends=False)))
    else:
        clocks = [clock[:3] for clock in (timing.receive_clock(spec),) if clock]
    return first_that_fits(spec, clocks, _receiver)


def first_that_fits(spec, clocks, make):
    """make(spec, clock) with the first of the clocks that does not raise NoFit."""
    reasons = [] if clocks else [timing.why_no_clock(spec)]
    for clock in clocks:
        try:
            return make(spec, clock)
        except NoFit as reason:
            reasons.append(reason)
    raise nearest(reasons)


def nearest(reasons):
    """The NoFit that misses by the least. The eFPGA only counts if there is no other one."""
    return min(reasons, key=lambda r: (r.key == "eFPGA", r.need / max(r.have, 1e-9)))


def _receiver(spec, clock):
    drive, reasons = None, []
    if clockwire.makes_clock(spec):
        drive = lambda d: clockwire.own_clock(spec, d, True, sends=False, pattern=clock[4])
    try:
        for way, units, words in ways(spec, clock, drive):
            try:
                found = build(spec, way, units, clock)
                rehearse.receiving(spec, lambda s, c: build(s, way, units, c), clock)
                return found, words
            except NoFit as error:
                reasons.append(error)
    except NoFit as error:
        reasons.append(error)
    raise nearest(reasons)


def clear_end(spec):
    """Raises NoFit if a frame can look finished in its middle. Only for a frame that does not stop CLK at its end."""
    quiet = clockwire.unclear_end(spec)
    if quiet:
        raise NoFit("end of the frame", round(quiet, 2), wire.QUIET, f"data can be at rest for {quiet:.3g} bits inside a frame, CLK goes on, and "
                    f"{wire.QUIET} bits of silence are the end")


def selects(pins):
    """PSEL of the first and of the second unit: the pins and the two crossed lines."""
    data, clock = (isa.READ_PINS.index(p) for p in pins)
    return [data | clock << 4 | 13 << 8 | 14 << 12, 13 | 14 << 4 | data << 8 | clock << 12]


def add(board, spec, *, cluster=0, thread=0, unit=0, group=0, pins=("uio0", "uio1"), found=None):
    """Puts a receiver of the protocol on a thread and a line unit of the same half. pins: (data, clock). Raises NoFit.
    found: what receiver(spec) gave, to use it again."""
    if thread // 2 != unit:
        raise ValueError("the line unit has to be the one of the thread")
    found, words = found or receiver(spec)
    r = build(spec, found.way, found.units, (found.hz, found.div, found.mid, found.other_div), thread, cluster,
              pins)
    board.thread(thread, r.program, data=r.data, group=group, cluster=cluster)
    board.memory(r.ring, size=SLOTS * SLOT_WORDS, group=group, cluster=cluster)
    for number, (cfg, (poly, seed)) in enumerate(zip(words, r.curves + [(0, 0)])):
        div, mid = (r.other_div, r.other_div // 2) if number and clockwire.makes_clock(spec) else (r.div, r.mid)
        board.line_unit(unit ^ number, group=group, cluster=cluster, cfg=cfg, ctrl=0, div=timing.register(div), mid=mid,
                        sync=r.sync, psel=selects(pins)[number], poly=poly, seed=seed)
    if clockwire.makes_clock(spec):
        board.pin(pins[1], enable="always", idle=0, line=(unit ^ 1, 1), group=group, cluster=cluster)
    return r


class Port:
    """The host side."""

    def __init__(self, link, receiver):
        self.link, self.r, self.page = link, receiver, isa.data_address(receiver.thread)
        self.tail = link.read_word(receiver.cluster, self.page + TAIL)
        self.unit = receiver.thread // 2 ^ (receiver.shape.unit == "LUX")

    def receive(self):
        """The frames that have arrived: [(payload, True if its check is right)]. A frame with an impossible length has no payload."""
        r, found = self.r, []
        waiting = (self.link.read_word(r.cluster, self.page + HEAD) - self.tail) & 0xFFFF
        for _ in range(waiting):
            slot = r.ring + self.tail % SLOTS * SLOT_WORDS
            first = self.link.read_word(r.cluster, slot)
            count = first & 0xFF
            body = self.link.read(r.cluster, slot + 1, count) if count else []
            payload = bytes(int(f"{b:08b}"[::-1], 2) if r.turned else b for b in body)
            found.append((payload, bool(first & GOOD)))
            self.tail = self.tail + 1 & 0xFFFF
            self.link.write(r.cluster, self.page + TAIL, self.tail)
        return found

    def lost(self):
        """Frames that found no place, and whether the line unit lost a word."""
        errors = self.link.read_word(self.r.cluster, isa.sys_address("ERR2")) >> self.unit & 1
        return self.link.read_word(self.r.cluster, self.page + LOST), bool(errors)
