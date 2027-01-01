"""A sender that makes the whole wave in the chip: the host only leaves the bytes of each frame. One thread and one line unit.

The eFPGA does the scrambling, the stuffing and the line code. Every code of chips is a table: {bit: (chips, next state)} for each state, and
the chips that end a frame there. machine() gives it.

    tx_bit -> scrambled -> stuffed -> chips of the next bit -> line

Each step needs the one before, so the wire is behind the line unit: one bit, or one tick for the codes with more than two chips. A frame ends
with a bit more, that only gives the last chips the time to leave.

The program sends each frame twice. The first time nothing shows on the wire and the CRC register counts the bytes, two clocks for each bit: that
gives a check of any width and in any order, and a parity is a CRC of one bit. The second time the same register is the scrambler.
"""
from dataclasses import dataclass
from math import ceil

from quartet.asm import assemble

import clockwire
import frame as wire
import rehearse
import send
import timing
from linecode import Design, chips_of, clocked, illegal_word, table_expression, taps_polynomial
from timing import NoFit, _encode

END, BODY, DRY = 1, 2, 4            # TXC, tag: the symbol that ends a frame, bits with stuffing and scrambling, only for the check
TAG = 4                             # TXC: where the tag begins
TICKS = {3: 3, 4: 2}                # periods of the line unit in a bit, for the codes with so many chips. One for the others
FAST = 2                            # clocks of a bit that is only for the check: 32 for a word, and the loop needs 28
MSB = 4                             # CTRL
CHECK_BIT = 48                      # clocks that _taken() needs for each bit
SIZES = (2, 4, 8, 16, 3, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15)       # of the pattern of timing.uneven(), the cheap ones first
CHECKS = 2, 3                       # words of the page for the check
TABLED = ("nrz", "nrzi_1", "nrzi_0", "manchester_01", "manchester_10", "biphase_mark", "biphase_space", "invented",
          "rz")                     # its pulse is a chip that ends early


def machine(spec):
    """[({bit: (chips, next state)}, (chips, next state) with the tag END, or None)] for each state. A frame begins in the first one."""
    kind, idle = spec["line_code"]["kind"], spec["wires"]["idle"]
    names, rows, todo = {(0, idle): 0}, [], [(0, idle)]
    for state in todo:                              # it grows while it runs
        ways = {}
        for bit in (0, 1):
            chips, after = ([bit ^ idle], state) if kind == "rz" else _encode(spec, state, bit)
            after = after if kind == "invented" or kind[:3] in ("nrz", "bip") and kind != "nrz" else (0, idle)
            if after not in names:
                names[after] = len(names)
                todo.append(after)
            ways[bit] = tuple(chips), names[after]
        rows.append((ways, _ending(spec, *state)))
    if chips_of(spec) < 3:
        return _merged([(ways, end and (end, 0)) for ways, end in rows])
    # the last bit shows the chips of its own word too, so that word has to be quiet
    rest = (idle,) * chips_of(spec)
    if not has_end(spec):
        return _merged([(ways, (rest, 0)) for ways, _ in rows])
    over = len(rows)
    return _merged([(ways, (end, over)) for ways, end in rows] + [({bit: (rest, over) for bit in (0, 1)}, (rest, over))])


def has_end(spec):
    """A symbol of its own ends the frame."""
    return _ending(spec, 0, 0) is not None


def _ending(spec, state, level):
    kind, idle, high, size = spec["line_code"]["kind"], spec["wires"]["idle"], 1 - spec["wires"]["idle"], chips_of(spec)
    if spec["frame"]["length_mode"] == "illegal_symbol":
        if kind == "invented":
            return tuple(illegal_word(spec["line_code"], state, idle))
        return (high,) if kind == "rz" else (level if kind.startswith("biphase") else high, high)
    if spec["frame"]["length_mode"] == "end_of_signal" and not clocked(spec):
        return (high,) + (idle,) * (size - 1)
    return None


def _merged(rows):
    """Without the states that do the same as another one."""
    while True:
        first = [rows.index(row) for row in rows]
        kept = sorted(set(first))
        if len(kept) == len(rows):
            return rows
        named = lambda way: way and (way[0], kept.index(first[way[1]]))
        rows = [({bit: named(way) for bit, way in rows[n][0].items()}, named(rows[n][1])) for n in kept]


def stuffer(spec, d, mixed, step):
    """(the bit on the wire, when a stuffed one comes next or None). mixed: the bit after the scrambling."""
    mode, n, body = spec["stuffing"]["mode"], spec["stuffing"]["n"], f"tag[{BODY >> 1}]"
    if mode == "none":
        return mixed, None
    if mode == "ones":
        sent, limit, clear, full = f"~extra & ({mixed})", n - 1, f"~sent | ~{body}", f"run_end & sent & {body}"
    else:                                           # the run of a frame begins with the first bit of its body
        if "^" in mixed:                            # the control of the counter has four inputs
            d.regs["mixed"] = (1, f"mixed <= {mixed};")
            mixed = "mixed"
        sent, limit = f"extra ? ~last : {mixed}", n - 2
        d.regs["last"] = (1, f"if ({step}) last <= sent;")
        d.regs["counted"] = (1, f"if ({step}) counted <= {body};")
        clear, full = f"extra | ({mixed} ^ last) | ~counted", f"run_end & counted & {body} & ({mixed} ~^ last)" + " & ~extra" * (n == 2)
    d.counter = (step, clear, limit, "run")
    d.regs["extra"] = (1, f"if ({step}) extra <= {full};")
    return sent, full


def logic(spec, dry=True):
    """Design of the sender. Tags: END, BODY, DRY. dry: there is a check.

    The CRC register is the scrambler: what enters it is tx_bit ^ crc_msb, which is the scrambled bit, and each tap is a one in the polynomial."""
    if spec["line_code"]["kind"] not in TABLED or clocked(spec):
        raise NoFit("maker", 1, 0, "only codes of chips without a clock wire")
    d, size, mixes = Design(), chips_of(spec), bool(spec["scrambling"]["taps"])
    loud = f" & ~tag[{DRY >> 1}]" if dry else ""
    last = {3: " & (part == 2)", 4: " & part"}.get(size, "")          # the last part of a bit
    if size > 2:
        d.regs["part"] = (2, "if (tx_end) part <= (part == 2) ? 0 : part + 1;") if size == 3 else (1, "if (tx_end) part <= ~part;")
    step = f"tx_end{last}{loud}"
    d.wires.append("wire sent;")
    sent, full = stuffer(spec, d, "tx_bit ^ crc_msb" if mixes else "tx_bit", step)
    d.assigns["sent"] = sent
    holds = ([full] if full else []) + {3: ["(part != 2)"], 4: ["~part"]}.get(size, [])
    if holds:
        d.assigns["tx_stall"] = " | ".join(f"({h})" for h in holds)
    _chips(spec, d, size, step, f"tx_end{loud}")
    if mixes or dry:
        counts = [f"tag[{BODY >> 1}]{' & ~extra' if full else ''}"] * mixes + [f"tag[{DRY >> 1}]"] * dry
        d.assigns["crc_bit"], d.assigns["crc_valid"] = "tx_bit", f"tx_end{last} & ({' | '.join(f'({c})' for c in counts)})"
    return d


def _chips(spec, d, size, step, tick):
    idle, rows = spec["wires"]["idle"], machine(spec)
    bits, ends = (len(rows) - 1).bit_length(), rows[0][1] is not None
    state = [f"state[{b}]" for b in range(bits)] if bits > 1 else ["state"] * bits
    inputs = state + ["sent"] + [f"tag[{END >> 1}]"] * ends
    table = {}
    for n, (ways, end) in enumerate(rows):
        for bit in (0, 1):
            for over in range(1 + ends):
                chips, after = end if over else ways[bit]
                table[tuple(n >> b & 1 for b in range(bits)) + (bit,) + (over,) * ends] = [chip ^ idle for chip in chips], after
    column = lambda pick: table_expression({key: pick(*value) for key, value in table.items()}, inputs)
    if bits:
        new = ", ".join(reversed([column(lambda _, after, b=b: after >> b & 1) for b in range(bits)]))
        d.regs["state"] = (bits, f"if ({step}) state <= {{{new}}};")
    chips = [column(lambda chips, _, n=n: chips[n]) for n in range(size)]
    if size == 3:
        chips = [f"(part == 0 ? {chips[0]} : part == 1 ? {chips[1]} : {chips[2]})"]
    if size == 4:
        chips = [f"(part ? {chips[n + 2]} : {chips[n]})" for n in (0, 1)]
    for n, chip in enumerate(chips):
        d.regs[f"chip{n}"] = (1, f"if ({tick}) chip{n} <= {chip};")
    d.assigns["line[0]"] = "tx_act & (tx_half ? chip0 : chip1)" if len(chips) == 2 else "tx_act & chip0"
    if spec["line_code"]["kind"] == "rz":
        wide = spec["frame"]["length_mode"] == "illegal_symbol"       # the end is a pulse as long as a bit
        if wide:
            d.regs["wide"] = (1, f"if ({tick}) wide <= tag[{END >> 1}];")
        d.assigns["line[0]"] += " & (tx_half | wide)" if wide else " & tx_half"


# ---------------------------------------------------------------- what runs in the chip
def checked(spec):
    """(width, POLY, SEED, inverted, the highest bit goes first) of the check, or None."""
    check = spec["check"]
    if check["kind"] == "none":
        return None
    if check["kind"] == "parity":
        return 1, 1 << 31, check["odd"] << 31, False, True
    place = 32 - check["width"]
    return check["width"], check["poly"] << place, check["init"] << place, check["final_invert"], check["bit_order"] == "msb_first"


def halves(bits):
    """Sizes of the words for so many bits. No short one if it can be avoided: the thread needs the time to bring the next."""
    words = ceil(bits / send.WORD)
    return [(bits + words - 1 - n) // words for n in range(words)]


def _curve(poly, seed):
    """Gives the CRC register its polynomial and its first value."""
    words = ((poly, "POLYL"), (poly >> 16, "POLYH"), (seed, "SEEDL"), (seed >> 16, "SEEDH"))
    return "".join(f"        li r0, {value & 0xFFFF}\n        st r0, LU.{name}\n" for value, name in words) + "        st r0, LU.CRCL\n"


def _begin(div, ctrl):
    """The flip-flops of the eFPGA are 0 again, and the unit is ready to send."""
    return f"""\
        ldi r0, 0
        st r0, LU.CTRL
        li r0, {div}
        st r0, LU.DIV
        li r0, {ctrl}
        st r0, LU.CTRL
"""


def _body(name, tag, more):
    """Sends the bytes of the slot. more: other words follow."""
    return f"""\
        ld r3, [r4+{send.TAIL}]
        li r0, {tag << TAG | more}
        or r3, r0
        li r0, {tag << TAG | send.MORE | send.WORD - 1}
        st r0, LU.TXC
        mov r1, r4
        addi r1, {send.FIRST}
        ld r2, [r4+{send.FULL}]
        cmpi r2, 0
        bz {name}_last
{name}:  ld r0, [r1]
        st r0, LU.TXD
        addi r1, 1
        waite LU.TXE
        djnz r2, {name}
{name}_last:
        st r3, LU.TXC
        ld r0, [r1]
        st r0, LU.TXD
        waite LU.TXE
"""


def _taken(spec, msb):
    """Takes the check out of the CRC register, as words for the line unit."""
    width, _, _, inverted, high_first = checked(spec)
    sizes = halves(width)
    words = list(zip(CHECKS, sizes)) if high_first else list(zip(CHECKS, sizes))[::-1]
    out = ["seen:   ld r0, LU.STAT", "        andi r0, 1", "        bnz seen", "        ld r2, LU.CRCH", "        ld r3, LU.CRCL"]
    out += ["        not r2, r2", "        not r3, r3"] * inverted
    for number, (place, size) in enumerate(words):
        # the highest bit that is left enters at the end of the word that travels last, or at the other one
        up = msb == high_first
        out += [f"        li r7, {1 << size - 1}"] * (not up) + ["        ldi r1, 0", f"        ldi r0, {size}"]
        out += [f"bit{number}:   {'shl' if up else 'shr'} r1, r1", "        or r2, r2", f"        bnn no{number}"]
        out += ["        addi r1, 1" if up else "        or r1, r7", f"no{number}:    shl r2, r2"]
        if number < len(words) - 1:
            out += ["        or r3, r3", f"        bnn low{number}", "        addi r2, 1", f"low{number}:   shl r3, r3"]
        out += [f"        djnz r0, bit{number}", f"        st r1, [{place}]"]
    return "\n".join(out) + "\n"


def _word(size, tag, value, more=send.MORE):
    return f"""\
        li r0, {tag << TAG | more | size - 1}
        st r0, LU.TXC
        {value}
        st r0, LU.TXD
        waite LU.TXE
"""


def _header(spec, msb):
    bits, out = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"], ""
    for size in halves(len(bits)):
        part, bits = bits[:size], bits[size:]
        out += _word(size, 0, f"li r0, {_number(part, msb)}")
    return out


def _number(bits, msb):
    return sum(bit << (len(bits) - 1 - place if msb else place) for place, bit in enumerate(bits))


def program(spec, div, ctrl, size, slots):
    """div, ctrl: registers for the wire. size, slots: of the ring, as in send.py."""
    check, taps, msb = checked(spec), spec["scrambling"]["taps"], bool(ctrl & MSB)
    mix = _curve(taps_polynomial(taps), 0) if taps else ""
    dry = _begin(FAST, ctrl & ~clockwire.TXSYNC) + _curve(*check[1:3]) + _body("count", DRY, 0) + _taken(spec, msb) if check else ""
    both = check and taps                           # the register has two lives
    wave = (mix if both else "        st r0, LU.CRCL\n" if taps else "") + _header(spec, msb) + _body("give", BODY, send.MORE)
    for place, bits in zip(CHECKS, halves(check[0]) if check else ()):
        wave += _word(bits, BODY, f"ld r0, [{place}]")
    wave += _word(1 + has_end(spec), END * (has_end(spec) or chips_of(spec) > 2), "ldi r0, 0", 0)
    frame = dry + _begin(div, ctrl) + wave + send.silence("the last bit, and the silence after the frame")
    return send.ring_program(slots, size, "" if both else mix, frame)


@dataclass
class Maker(send.Sender):
    """A Sender whose slots have the bytes of the frames."""

    @property
    def before(self):
        return FAST * send.WORD * self.size + CHECK_BIT * 32 if checked(self.spec) else 0

    def words(self, payload, gap=None):
        return slot(self.spec, payload, self.hz, self.size, gap)


def slot(spec, payload, hz, size, gap=None):
    """Whole words, bits of the last one less one, the silence in two numbers, and the bytes."""
    frame, bit = spec["frame"], hz / spec["rate_bps"]
    data = bytes([len(payload)]) + payload if frame["length_mode"] == "in_frame" else payload
    order = "big" if frame["bit_order"] == "msb_first" else "little"
    words = [int.from_bytes(data[at:at + 2], order) for at in range(0, len(data), 2)]
    pause = ceil((1 + has_end(spec) + (wire.min_gap_bits(spec) if gap is None else gap)) * bit) + 8
    times = max(ceil(pause / send.FAR), 1)
    out = [len(words) - 1, 7 if len(data) % 2 else send.WORD - 1, ceil(pause / times), times, *words]
    if len(out) > size:
        raise ValueError(f"the frame needs {len(out)} words and there are {size}")
    return out


def build(spec, clock):
    """clock: (hz, DIV, pattern), see timing.send_clocks()."""
    hz, div, pattern = clock
    design = logic(spec, bool(checked(spec)))
    design.stretch(pattern, "tx_act")
    frame = spec["frame"]
    size = send.FIRST + ceil(((frame["fixed_length"] or send.LONGEST) + (frame["length_mode"] == "in_frame")) / 2)
    ctrl = send.TXEN | send.FABEN | (MSB if frame["bit_order"] == "msb_first" else 0) | (clockwire.TXSYNC if pattern else 0)
    slots = min(send.SPACE // size, 16)
    code = assemble(program(spec, timing.register(div), ctrl, size, slots), "maker.s")
    middle = round(div * spec["line_code"].get("duty_pct", 50) / 100) if spec["line_code"]["kind"] == "rz" else div // 2
    return Maker(spec, code, hz, div, middle, size, slots, ctrl, pattern, [design.text("Makes the wave")])


def sender(spec):
    """Maker or Sender, or NoFit. At 60 MHz if one of them can, because then the protocol lives together with others."""
    found = None
    for clock in _clocks(spec):
        if clock[0] != timing.FASTEST:
            found = found or _by_host(spec)
            if not isinstance(found, NoFit) and found.hz == timing.FASTEST:
                return found
        try:
            return _rehearsed(spec, clock)
        except NoFit:
            pass
    found = found or _by_host(spec)
    if isinstance(found, NoFit):
        raise found
    return found


def _by_host(spec):
    try:
        return send.sender(spec)
    except NoFit as error:
        return error


def _clocks(spec):
    """Of timing.send_clocks(), those with the middle of a tick in its place, if two chips share it."""
    if spec["line_code"]["kind"] not in TABLED or clocked(spec):
        return []
    size, out = chips_of(spec), []
    ticks = TICKS.get(size, 1)
    for hz, div, pattern in timing.send_clocks(spec, ticks, SIZES):
        if size in (2, 4) and _middle_off(div, pattern) > spec["clock"]["jitter_ns"] * hz * 1e-9:
            if hz == timing.FASTEST or div < 3:
                continue
            hz, div = (div - 1) * spec["rate_bps"] * ticks, div - 1      # an even number, so nothing is rounded
        out.append((hz, div, pattern))
    return out


def _middle_off(div, pattern):
    """Most clocks between an edge in the middle of a tick and its place."""
    return abs(div // 2 - timing.period(div, pattern) / 2) + (timing.away_from_place(pattern, "load") if pattern else 0)


def _rehearsed(spec, clock):
    from receive import compiled
    made = build(spec, clock)
    send.too_big(compiled, made.units[0])
    div = min(made.div, send.RELAXED * 2)           # two chips in a tick
    ticks = TICKS.get(chips_of(spec), 1)
    slow = round(timing.period(div, made.pattern) * spec["rate_bps"] * ticks)
    trial = made if div == made.div else build(spec, (slow, div, made.pattern))
    rehearse.sending(spec, trial, trial.words)
    return made
