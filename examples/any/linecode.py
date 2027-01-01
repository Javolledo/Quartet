"""Verilog of the eFPGA for a drawn protocol: clock recovery, line code, stuffing and scrambling, from its tables.

Receiving has three ways, from the cheapest:
  whole        one line unit does everything. With scrambling its CRC register is the descrambler (see descramble).
  whole + sum  the same, and the other unit only computes the CRC, from the lines 2 and 3 of the first one.
  front + back the first unit finds the bits, the second one takes out stuffing and scrambling. The CRC goes back to the first.
Sending needs no more than a shift register of chips, because the host prepares them.

The fabric is reset between frames: the thread writes CTRL twice, with FABEN and RXEN at 0 and then at 1.
"""
from dataclasses import dataclass, field
from itertools import product
import re

CHIPS = {"nrz": 1, "nrzi_1": 1, "nrzi_0": 1, "manchester_01": 2, "manchester_10": 2, "biphase_mark": 2,
         "biphase_space": 2, "ppm4": 2}
WIDTH = {"pin": 4, "pin_q": 2, "tag": 4, "line": 4, "ev": 2}
INPUTS = ("pin", "pin_q", "tx_bit", "tx_end", "tx_half", "tx_act", "rx_mid", "rx_end", "crc_msb", "rx_hunt", "rx_last", "tag")
OUTPUTS = ("line", "rx_bit", "rx_valid", "tx_stall", "restart", "ev", "crc_bit", "crc_valid", "rx_cut")
CLOCKED = ("clk_dev", "clk_chip")  # who makes CLK


def clocked(spec):
    return spec["wires"]["kind"] in CLOCKED


def chips_of(spec):
    code = spec["line_code"]
    return code["chips"] if code["kind"] == "invented" else CHIPS.get(code["kind"], 1)


@dataclass
class Design:
    """A module being written: assignments, registers {name: (width, statement)}, and the hard counter."""
    assigns: dict = field(default_factory=dict)
    wires: list = field(default_factory=list)
    regs: dict = field(default_factory=dict)
    counter: tuple = None

    def stretch(self, pattern, on):
        """Some ticks of the receive bit timer last one clock more: it starts again while it is still at 0. pattern: see timing.period(). The
        counter of the ticks in a bit gives the place in the pattern, or one of its own that is 0 while `on` is. If something else has the hard
        counter, that one is made of flip-flops."""
        if not pattern:
            return
        size, last = (len(pattern) - 1).bit_length(), len(pattern) - 1
        if not self.counter:
            self.counter = ("rx_end", f"~{on}", last, "turn", 0)
        if self.counter[3] in ("turn", "tick"):
            names = [f"{self.counter[3]}_q[{bit}]" for bit in range(size)]
        else:
            names = [f"turn[{bit}]" for bit in range(size)] if size > 1 else ["turn"]
            self.regs["turn"] = (size, f"if (~{on}) turn <= 0; else if (rx_end) turn <= (turn == {last}) ? 0 : turn + 1;")
        longer = table_expression({tuple(n >> bit & 1 for bit in range(len(names))): one for n, one in enumerate(pattern)}, names)
        self.regs["began"] = (1, "began <= rx_end;")
        again = f"(began & {longer})"
        self.assigns["restart"] = f"({self.assigns['restart']}) | {again}" if "restart" in self.assigns else again

    def text(self, title):
        body = [f"   {w}" for w in self.wires]
        if self.counter:
            enable, clear, limit, name, *free = self.counter      # free: 0 if the clear does not wait for the enable
            body.append(f"   fabric_counter #(.LIMIT({limit}), .CLR_EN({free[0] if free else 1})) u_{name} (.clk(clk), .rst_n(rst_n), .en({enable}), "
                        f".clr({clear}), .q({name}_q), .tc({name}_end));")
        for name, (width, step) in self.regs.items():
            size = f"[{width - 1}:0] " if width > 1 else ""
            body += [f"   reg {size}{name};", "   always @(posedge clk or negedge rst_n)",
                     f"      if (!rst_n) {name} <= 0;", f"      else begin {step} end"]
        lines = {}
        for target, value in self.assigns.items():
            name = target.split("[")[0]
            lines.setdefault(name, []).append((target, value))
            body.append(f"   assign {target} = {value};")
        if self.counter:
            body.insert(0, f"   wire [3:0] {self.counter[3]}_q; wire {self.counter[3]}_end;")
        used = set(re.findall(r"\b[a-z]\w*", "\n".join(body)))
        ports = ["input clk", "input rst_n"] + [f"input {size_of(p)}{p}" for p in INPUTS if p in used]
        for name in OUTPUTS:
            if name in lines:
                bits = [int(t.split("[")[1][:-1]) for t, _ in lines[name] if "[" in t]
                ports.append(f"output {size_of(name)}{name}")
                body += [f"   assign {name}[{b}] = 1'b0;" for b in range(WIDTH.get(name, 0)) if bits and b not in bits]
        # registers are declared before the assignments that use them
        order = [b for b in body if b.lstrip().startswith(("reg ", "wire [3:0]"))] + [f"   {w}" for w in self.wires]
        rest = [b for b in body if b not in order]
        return f"// {title}\nmodule fabric (\n   " + ", ".join(ports) + ");\n" + "\n".join(order + rest) + "\nendmodule\n"


def size_of(port):
    return f"[{WIDTH[port] - 1}:0] " if port in WIDTH else ""


# ---------------------------------------------------------------- invented codes: which chips have to be looked at
def illegal_word(code, state, idle):
    """The word that ends a frame. The same choice as the drawing engine."""
    size = code["chips"]
    used = {tuple(way["out"]) for way in code["table"][state]}
    best, quiet = None, (idle,) * size
    for value in range(1 << size):
        word = tuple(value >> (size - 1 - i) & 1 for i in range(size))
        if word in used:
            continue
        if word[-1] != idle:
            return word
        if best is None or best == quiet != word:
            best = word
    return best


def looks(code, idle, illegal, limit=4, silent=False):
    """Choices of the chips that tell the words of each state apart: [{state: positions}], the simplest first.
    illegal: they also tell the word that ends a frame. silent: they also tell a quiet line, in the states where it is not a word."""
    options = []
    for state, row in enumerate(code["table"]):
        words = [tuple(way["out"]) for way in row] + ([illegal_word(code, state, idle)] if illegal else [])
        if silent and (idle,) * code["chips"] not in words:
            words.append((idle,) * code["chips"])
        fits = []
        for mask in range(1, 1 << code["chips"]):
            places = tuple(i for i in range(code["chips"]) if mask >> i & 1)
            if len({tuple(w[i] for i in places) for w in words}) == len(words) and len(places) <= 2:
                fits.append(places)
        options.append(fits)
    found = {}
    for choice in product(*options):
        used = sorted({i for places in choice for i in places})
        cost = (used[-1] - used[0], len(used), sum(map(len, choice)), used[-1])      # flip-flops first
        found.setdefault(tuple(used), (cost, choice))
    return [choice for _, choice in sorted(found.values())[:limit]]


def table_expression(rows, inputs):
    """Sum of products for a function given as {input values: 0 or 1}. The tool simplifies it."""
    ones = [key for key, value in rows.items() if value]
    if not ones:
        return "1'b0"
    return "(" + " | ".join("(" + " & ".join(n if v else f"~{n}" for n, v in zip(inputs, key)) + ")" for key in ones) + ")"


# ---------------------------------------------------------------- receiving
def front(spec, design, choice=None, hard_phase=False):
    """Finds the bits. Returns when there is one, its value, and the end of a frame by an illegal symbol."""
    code, kind = spec["line_code"], spec["line_code"]["kind"]
    idle, silent = spec["wires"]["idle"], ends_by_silence(spec)
    wants_bad = spec["frame"]["length_mode"] == "illegal_symbol" or silent
    active = "~pin[0]" if idle else "pin[0]"
    held = "~pin_q[0]" if idle else "pin_q[0]"
    rise = f"({active} & ~{held})".replace("~~", "")
    now = "pin_q[0]"
    d, regs = design, design.regs
    edge = "(pin[1] & ~pin_q[1])" if spec["wires"].get("clk_edge") == "rising" else "(~pin[1] & pin_q[1])"
    by_clock, stopping = takes_clock(spec), ends_by_clock(spec)
    needs_busy = listens_to_line(spec)
    tick = edge if by_clock else "rx_mid"
    if stopping:                                    # the timer begins again at each edge of CLK, and only the end lets it finish
        d.assigns["restart"] = edge
        regs["going"] = (1, f"going <= {edge} | (going & ~rx_end);")
    stopped = "rx_end & going" if stopping else None
    if by_clock and not needs_busy and not stopping and early_pattern(spec):
        regs["going"] = (1, f"going <= going | {edge};")
    if needs_busy:
        regs["busy"] = (1, f"busy <= busy | {active};" if kind != "pdm" else f"busy <= busy | {rise};")
        tick += " & busy" if kind != "rz" or not by_clock else ""

    if kind == "pwm":                               # the level in the middle between the two widths, once after each edge
        d.assigns["restart"] = rise
        if not wants_bad or silent:                 # silence: the timer lasts longer than a bit, and only the end lets it finish
            regs["open"] = (1, f"open <= {rise} | (open & ~rx_mid);")
            return "rx_mid & open", held, "rx_end & ~rx_hunt" if silent else None
        regs["open"] = (1, f"open <= {rise} | (open & ~rx_end);")       # the bit waits until the pulse is known to be a legal one
        regs["wide"] = (1, f"if (rx_mid) wide <= {held};")
        return f"rx_end & open & ~{held}".replace("~~", ""), "wide", f"rx_end & {held}"
    if kind == "pdm":                               # the time between two pulses, known when the second one starts
        d.assigns["restart"] = rise
        regs["late"] = (1, f"late <= ~{rise} & (late | rx_end);")
        end = "rx_end & late & busy" if silent else f"rx_mid & {held} & busy"
        return f"busy & {rise}", "late", end if wants_bad else None
    if kind == "rz":                                # was there a pulse in this bit?
        if clocked(spec):
            regs["seen"] = (1, f"seen <= {rise} | (seen & ~{edge});")
            if not wants_bad:                       # a silence after many zeros looks like more zeros: see tail.py
                return edge, "seen", stopped
            d.assigns["restart"] = rise             # a pulse is known to be a legal one after the edge, so each bit leaves at the next one
            regs["begun"] = (1, f"begun <= begun | {edge};")
            regs["prior"] = (1, f"if ({edge}) prior <= seen;")
            return f"{edge} & begun", "prior", f"rx_mid & {held}"
        d.assigns["restart"] = rise
        regs["seen"] = (1, f"seen <= {rise} | (seen & ~rx_mid);")
        return tick, "seen", f"{tick} & {held}" if wants_bad and not silent else None

    if not by_clock:
        d.assigns["restart"] = "pin[0] ^ pin_q[0]"
    if kind == "nrz":
        return tick, now, stopped
    if kind in ("nrzi_1", "nrzi_0"):
        regs["last"] = (1, f"if ({tick}) last <= {now};")
        if idle:                                    # a flip-flop starts at 0, the line at 1
            regs["last"] = (1, f"if ({tick}) last <= ~{now};")
        toggles = f"({now} ^ last)" if not idle else f"({now} ~^ last)"
        return tick, toggles if kind == "nrzi_1" else f"(~{toggles})", stopped

    size = {"ppm4": 4}.get(kind, chips_of(spec))
    phase = phase_counter(design, size, tick, needs_busy, hard_phase, first_edge(spec) % size)
    if kind.startswith("manchester"):
        if wants_bad:
            regs["last"] = (1, f"if ({tick}) last <= {now};")
        value = now if kind == "manchester_10" else f"(~{now})"
        return f"{tick} & {phase(1)}", value, f"{tick} & {phase(1)} & (last ~^ {now})" if wants_bad else stopped
    if kind.startswith("biphase"):
        flip = "~" if idle else ""
        regs["last"] = (1, f"if ({tick}) last <= {flip}{now};")
        change = f"({now} ^ last)" if not idle else f"({now} ~^ last)"
        still = f"~{change}" if not silent else f"~last & {'' if idle else '~'}{now}"       # last: the level was not the idle one
        return (f"{tick} & {phase(1)}", change if kind == "biphase_mark" else f"(~{change})",
                f"{tick} & {phase(0)} & {still}" if wants_bad else stopped)
    if kind == "ppm4":
        # The first bit is known after two slots and the second one at the end, so they leave in the slots 2 and 3.
        regs["early"] = (1, f"if ({tick} & ~({phase('high')})) early <= {held} | (early & {phase('low')});")
        regs["odd"] = (1, f"if ({tick} & ~({phase('high')})) odd <= {held};")
        value = f"({phase('low')} ? (odd | {held}) : ~early)"
        bad = f"{tick} & {phase(1)} & early & {held}" if wants_bad else None
        if silent:                                  # a symbol without a pulse
            regs["blank"] = (1, f"if ({tick}) blank <= ({phase(0)} | blank) & ~{held};".replace("~~", ""))
            bad = f"{tick} & {phase(3)} & blank & ~{held}".replace("~~", "")
        return f"{tick} & {phase('high')}", value, bad
    valid, value, bad = invented(spec, design, choice, tick, phase, now, wants_bad)
    return valid, value, bad or stopped


def first_edge(spec):
    """Chips, or slots, from the start of a frame to its first edge: the receiver begins to count there, or at the first edge of CLK."""
    from frame import edges
    size = {"ppm4": 2}.get(spec["line_code"]["kind"], chips_of(spec))
    if takes_clock(spec) and spec["wires"]["kind"] == "clk_dev":
        return 0
    return round(edges(spec, bytes(spec["frame"]["fixed_length"] or 1))[0][0][0] * size)


def phase_counter(design, size, tick, needs_busy, hard, skipped=0):
    """Which chip of the symbol comes next. Returns a function from a number to the expression that recognises it.
    skipped: chips of the first symbol that had passed when the count began."""
    if hard:
        design.counter = (tick.replace(" & busy", ""), "~busy" if needs_busy else "1'b0", size - 1, "phase")
        q = "phase_q"
    else:
        steps = {2: "phase <= ~phase;", 3: "phase <= {phase[0], ~phase[1] & ~phase[0]};", 4: "phase <= phase + 1;"}
        if size == 4:
            steps[4] = "phase <= {phase[1] ^ phase[0], ~phase[0]};"
        design.regs["phase"] = (1 if size == 2 else 2, f"if ({tick}) {steps[size]}")
        q = "phase"

    def is_at(n):
        if n in ("high", "low"):                    # the two bits of the number of a slot
            if n == "low":
                return f"{'~' * (skipped & 1)}{q}[0]"
            return f"({q}[1] ^ {q}[0])" if skipped == 1 else f"({q}[1] ~^ {q}[0])" if skipped == 3 else f"{'~' * (skipped >> 1)}{q}[1]"
        n = (n - skipped) % size
        if size == 2:
            bit = f"{q}[0]" if hard else q
            return bit if n else f"~{bit}"
        if size == 3:                               # 0, 1, 2: each one has a bit of its own
            return f"{q}[1]" if n == 2 else f"{q}[0]" if n == 1 else f"(~{q}[1] & ~{q}[0])"
        return f"({'' if n & 2 else '~'}{q}[1] & {'' if n & 1 else '~'}{q}[0])"
    return is_at


def invented(spec, design, choice, tick, phase, now, wants_bad):
    code, idle = spec["line_code"], spec["wires"]["idle"]
    choice = choice or looks(code, idle, wants_bad)[0]
    used = sorted({i for places in choice for i in places})
    end = used[-1]
    depth = end - used[0]
    if depth:                                       # chips that have to be remembered, the newest in bit 0
        design.regs["past"] = (depth, f"if ({tick}) past <= {{past, {now}}};" if depth > 1 else f"if ({tick}) past <= {now};")
    name = {end: now} | {i: (f"past[{end - i - 1}]" if depth > 1 else "past") for i in used if i != end}
    bits = 1 if code["states"] == 2 else 2
    state = [f"state[{b}]" for b in range(bits)] if bits > 1 else ["state"]
    inputs = state + [name[i] for i in used]
    rows = {"bit": {}, "bad": {}, "n0": {}, "n1": {}}
    for s, row in enumerate(code["table"]):
        words = [tuple(way["out"]) for way in row]
        places = choice[s]
        for seen in product((0, 1), repeat=len(used)):
            chips = dict(zip(used, seen))
            match = [all(chips[i] == w[i] for i in places) for w in words]
            key = tuple(s >> b & 1 for b in range(bits)) + seen
            value = int(match[1]) if any(match) else int(sum(chips[i] == words[1][i] for i in places) > sum(chips[i] == words[0][i] for i in places))
            rows["bit"][key], rows["bad"][key] = value, int(not any(match))
            for b in range(bits):
                rows[f"n{b}"][key] = row[value]["next"] >> b & 1
    here = f"{tick} & {phase(end)}"
    new = [table_expression(rows[f"n{b}"], inputs) for b in range(bits)]
    design.regs["state"] = (bits, f"if ({here}) state <= {{{', '.join(reversed(new))}}};")
    return here, table_expression(rows["bit"], inputs), f"{here} & {table_expression(rows['bad'], inputs)}" if wants_bad else None


def destuff(spec, design, valid, bit, strict=False):
    """Returns when a bit is not a stuffed one, and when a stuffed one has the wrong value. strict: that ends the frame."""
    mode, n = spec["stuffing"]["mode"], spec["stuffing"]["n"]
    if mode == "none":
        return valid, None
    if mode == "ones":
        clear, limit, wrong = f"~({bit}) | rx_hunt", n, f"({bit})"
    else:                                           # the first bit after the start pattern begins a new run, whatever came before
        design.regs["newest"] = (1, f"if ({valid}) newest <= {bit};")
        design.regs["first"] = (1, f"if ({valid}) first <= rx_hunt;")
        clear, limit, wrong = f"({bit} ^ newest) | first", n - 1, f"~({bit} ^ newest)"
    design.counter = (valid, clear, limit, "run")
    return f"{valid} & ~run_end", f"{valid} & run_end & {wrong}" if strict else None


def descramble(spec, design, valid, bit, in_flops):
    """The CRC register is a descrambler of up to 32 positions: it is fed with its own output bit, so what enters it is the received bit,
    and each tap is a one in the polynomial (see taps_polynomial). In flops: the CRC register is free for the CRC."""
    taps = spec["scrambling"]["taps"]
    if not taps:
        return bit
    if not in_flops:
        return f"({bit} ^ crc_msb)"
    size = max(taps)
    design.regs["mix"] = (size, f"if (rx_hunt) mix <= 0; else if ({valid}) mix <= {{mix[{size - 2}:0], {bit}}};")
    return "(" + " ^ ".join([bit] + [f"mix[{t - 1}]" for t in taps]) + ")"


def taps_polynomial(taps):
    return sum(1 << (32 - t) for t in taps)


def registered(design, valid, bit, bad):
    """One clock later, so that the next step has fewer inputs."""
    design.regs["got"] = (1, f"got <= {valid};")
    design.regs["value"] = (1, f"value <= {bit};")
    return "got", "value", bad


def without_illegal(spec, valid, bad):
    """In some codes the illegal symbol is found at the place where a bit would count. It is not a bit."""
    kind = spec["line_code"]["kind"]
    if ends_by_clock(spec):
        return valid
    same_time = kind.startswith(("manchester", "invented")) or (kind == "rz" and not clocked(spec)) or (kind == "ppm4" and ends_by_silence(spec))
    return f"{valid} & ~({bad})" if bad and same_time else valid


def finish(design, valid, bit, bad):
    design.assigns["rx_valid"], design.assigns["rx_bit"] = valid, bit
    if bad:
        design.assigns["rx_cut"] = bad
        design.assigns["ev[1]"] = bad


def ends_by_silence(spec):
    """Nothing but a quiet line shows the end to a receiver. If the device stops CLK, that shows it."""
    return spec["frame"]["length_mode"] == "end_of_signal" and not ends_by_clock(spec)


def takes_clock(spec):
    """The receiver samples data with CLK. The codes with a shape inside a cycle show their own time."""
    return clocked(spec) and spec["line_code"]["kind"] not in ("pwm", "ppm4")


def ends_by_clock(spec):
    return spec["frame"]["length_mode"] == "end_of_signal" and spec["wires"]["kind"] == "clk_dev" and takes_clock(spec)


def marks_end(spec):
    """One more pulse follows the last bit, so that the silence has a beginning."""
    return spec["frame"]["length_mode"] == "end_of_signal" and not clocked(spec)


def early_pattern(spec):
    """Where the last 8 bits of the header also end earlier in it, or 0. The program then turns the receiver on in the middle."""
    header = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]
    return max([i for i in range(8, len(header)) if header[i - 8:i] == header[-8:]], default=0)


def known(spec, bits):
    """When the receiver knows each of these first bits of a frame, in bits from its start. Not all of them last the same: a pulse distance ends
    with the next pulse, and 4-PPM tells two bits in the last two slots of a symbol."""
    kind, now, out = spec["line_code"]["kind"], 0, []
    for number, bit in enumerate(bits):
        if kind == "pdm":
            now += 4 / 3 if bit else 2 / 3
            out.append(now)
        elif kind == "ppm4":
            out.append(number // 2 * 2 + 1.25 + number % 2 / 2)
        else:
            out.append(number + (0.5 if kind.startswith("nrz") else 0.75))
    return out


@dataclass(frozen=True)
class Crc:
    """How the CRC register keeps its value until the program reads it, when the next bit comes too soon."""
    hold: bool = False              # HOLD_TAG stops it at the end of a word. Only if the program knows which word is the last one
    late: int = 0                   # clocks that the second unit waits with each bit. The first unit cannot wait: it still hunts
    apart: bool = False             # the second unit computes it in any case, because its bits come a clock later


HOLD_TAG = 2


class Units(list):
    """Verilog of each unit. tail: what the end of a frame looks like, see tail.py. crc: a Crc."""

    def __init__(self, texts, tail, crc=Crc()):
        super().__init__(texts)
        self.tail, self.crc = tail, crc


def ways_to_end(spec):
    """[(chips to look at in an invented code, a wrong stuffed bit ends the frame, Tail)], the simplest first."""
    from tail import Tail, silence
    code, illegal, idle = spec["line_code"], spec["frame"]["length_mode"] == "illegal_symbol", spec["wires"]["idle"]
    choices = [None]
    if code["kind"] == "invented":
        choices = looks(code, idle, False, 99) + looks(code, idle, False, 99, True) if ends_by_silence(spec) else looks(code, idle, illegal)
    if not ends_by_silence(spec):                   # 4-PPM may have one bit more, to fill the last symbol
        return [(choice, False, Tail(0, int(illegal and code["kind"] == "ppm4"), 0)) for choice in choices]
    found = [(choice, strict, silence(spec, choice, strict)) for strict in (False, True) for choice in choices
             if not strict or spec["stuffing"]["mode"] != "none"]
    good = [way for way in found if way[2] and way[2].most - way[2].least < 8]
    return sorted(good, key=lambda way: way[2].late)[:4]


def unclear_end(spec):
    """(need, have, text) for NoFit, when no way_to_end() is left."""
    from tail import silence
    tails = [silence(spec, choice, True) for choice in (looks(spec["line_code"], spec["wires"]["idle"], False, 99, True)
                                                        if spec["line_code"]["kind"] == "invented" else [None])]
    spreads = [(t.most - t.least, t) for t in tails if t]
    if not spreads:
        return 1, 0, "the silence after a frame never breaks the line code or the stuffing in some case, so nothing shows the end"
    wide, tail = min(spreads, key=lambda pair: pair[0])
    return wide, 7, f"the silence after a frame looks like {tail.least} to {tail.most} more bits, so the number of bytes is not clear"


def receivers(spec, drive=None, crc=Crc()):
    """Candidates for receiving: (way, [Units]), the cheapest first. drive(design) makes the second unit send, too. crc: a Crc."""
    code = spec["line_code"]
    ends = [(*end, stops) for end in ways_to_end(spec)
            for stops in ((True, False) if ends_open(spec) and listens_to_line(spec) else (False,))]
    stuffed, mixed = spec["stuffing"]["mode"] != "none", bool(spec["scrambling"]["taps"])
    has_crc = spec["check"]["kind"] == "crc"
    simple = code["kind"] != "invented"
    pipes = (False,) if not stuffed else (False, True) if simple else (True, False)

    def either(bad, wrong):
        return f"({bad}) | ({wrong})" if bad and wrong else bad or wrong

    def quiet(d, over):
        """After the end of a frame nothing counts until the line moves again, so a short last word is not lost."""
        width, step = d.regs["busy"]
        d.regs["busy"] = (width, step.replace("busy <= ", "busy <= (").replace(";", f") & ~({over});"))

    def held(d, valid):
        """When a bit counts for the CRC."""
        if not crc.hold:
            return valid
        d.regs["kept"] = (1, f"kept <= tag[{HOLD_TAG}] & (kept | ({valid} & rx_last));")
        return f"{valid} & ~kept"

    def whole(end, pipe, in_flops, to_other, hard_phase):
        choice, strict, tail, stops = end
        d = Design()
        valid, bit, bad = front(spec, d, choice, hard_phase)
        valid = without_illegal(spec, valid, bad)
        if pipe:
            valid, bit, bad = registered(d, valid, bit, bad)
        valid, wrong = destuff(spec, d, valid, bit, strict=strict)
        plain = descramble(spec, d, valid, bit, in_flops)
        finish(d, valid, plain, either(bad, wrong))
        if stops:
            quiet(d, either(bad, wrong))
        if early_pattern(spec):
            d.assigns["ev[0]"] = next(name for name in ("busy", "going", "open") if name in d.regs)
        if (mixed and not in_flops) or has_crc:
            d.assigns["crc_bit"], d.assigns["crc_valid"] = plain, valid if to_other or not has_crc else held(d, valid)
        if to_other:
            d.assigns["line[2]"], d.assigns["line[3]"] = plain, held(d, valid)
        return d.text("Receives")

    variants = [(e, p, h) for h in ((False,) if stuffed else (True, False)) for e in ends for p in pipes]
    if mixed and has_crc:
        if not crc.apart:
            yield "whole, scrambler in flops", [Units([whole(e, p, True, False, h)], e[2], crc) for e, p, h in variants]
        yield "whole + sum", [Units([whole(e, p, False, True, h), adder(drive, crc.late)], e[2], crc) for e, p, h in variants]
    else:
        if not crc.apart:
            yield "whole", [Units([whole(e, p, False, False, h)], e[2], crc) for e, p, h in variants]
        if has_crc:                                 # the other unit gets each bit a clock later, and the program has it to read the register
            yield "whole + sum", [Units([whole(e, p, False, True, h), adder(drive, crc.late)], e[2], crc) for e, p, h in variants]

    def first(end, hard_phase, pipe):
        d = Design()
        valid, bit, bad = front(spec, d, end[0], hard_phase)
        valid = without_illegal(spec, valid, bad)
        if pipe:
            valid, bit, bad = registered(d, valid, bit, bad)
        d.assigns["line[2]"], d.assigns["line[3]"] = bit, valid
        if bad:                                     # a one without its valid tells the other unit that the frame is over
            d.regs["over"] = (1, f"over <= {bad};")
            d.assigns["line[2]"] = f"({valid}) ? {bit} : over"
            if end[3]:
                quiet(d, bad)
        if early_pattern(spec):
            d.assigns["ev[0]"] = next(name for name in ("busy", "going", "open") if name in d.regs)
        if has_crc:
            watch(d, "pin[2]", "pin[3]", crc.late)
        return d.text("Finds the bits")

    def second(end):
        d = Design()
        valid, wrong = destuff(spec, d, "pin[1]", "pin[0]", strict=end[1])
        plain = descramble(spec, d, valid, "pin[0]", False)
        finish(d, valid, plain, either("pin[0] & ~pin[1]" if spec["frame"]["length_mode"] != "fixed" and ends_open(spec) else None, wrong))
        if mixed:
            d.assigns["crc_bit"], d.assigns["crc_valid"] = plain, valid
        if has_crc:
            d.assigns["line[2]"], d.assigns["line[3]"] = plain, held(d, valid)
        if drive:
            drive(d)
        return d.text("Takes out stuffing and scrambling")
    if stuffed or mixed:
        yield "front + back", [Units([first(e, h, p), second(e)], e[2], crc) for e in ends for p in (False, True) for h in (True, False)]


def ends_open(spec):
    """The end of the frame comes from the wire and not from a length."""
    return spec["frame"]["length_mode"] in ("illegal_symbol", "end_of_signal")


def listens_to_line(spec):
    """The receiver waits for the first active level of the line: front() has a register for it."""
    kind, waits = spec["line_code"]["kind"], spec["wires"]["kind"] == "clk_chip"
    if takes_clock(spec) and kind == "rz":          # only to know when the header comes
        return waits and bool(early_pattern(spec))
    return kind != "pwm" and (waits or not takes_clock(spec))


def watch(design, bit, valid, late=0):
    """CRC of the bits of the other unit. It looks for the start pattern too, so that its CRC starts in the same bit. late: clocks of delay."""
    for name, source in (("bits", bit), ("valids", valid)) if late else ():
        design.regs[name] = (late, f"{name} <= {source};" if late == 1 else f"{name} <= {{{name}[{late - 2}:0], {source}}};")
    if late:
        bit, valid = (f"{name}[{late - 1}]" if late > 1 else name for name in ("bits", "valids"))
    for name in ("crc", "rx"):
        design.assigns[f"{name}_bit"], design.assigns[f"{name}_valid"] = bit, valid


def alone(drive):
    """A second unit that only has the work of drive(design)."""
    d = Design()
    drive(d)
    return d.text("Sends, or makes CLK")


def adder(drive, late=0):
    d = Design()
    watch(d, "pin[0]", "pin[1]", late)
    if drive:
        drive(d)
    return d.text("CRC of the other unit")
