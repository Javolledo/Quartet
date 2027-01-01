"""The wire of a frame, from the description of the protocol. The host prepares with it what the chip sends, and rehearse.py what it receives.

It is written from the text of the description and shares nothing with the devices that test the chip.
"""
from linecode import chips_of, clocked, illegal_word

SILENCE = {"ppm4": 4.5, "manchester_01": 3, "manchester_10": 3, "biphase_mark": 3, "biphase_space": 3, "pwm": 3, "pdm": 3}


def min_gap_bits(spec):
    """Bits of silence between two frames, at least."""
    if "min_gap_bits" in spec["frame"]:
        return spec["frame"]["min_gap_bits"]
    if spec["frame"]["length_mode"] != "end_of_signal" or clocked(spec):
        return 2.5
    if spec["line_code"]["kind"] in SILENCE:
        return SILENCE[spec["line_code"]["kind"]] + 0.5
    if spec["stuffing"]["mode"] == "equal":
        return max(spec["stuffing"]["n"], len(spec["frame"]["start_bits"])) + 2.5
    return 12.5


def byte_bits(data, msb_first):
    return [value >> (7 - i if msb_first else i) & 1 for value in data for i in range(8)]


def check_bits(spec, bits):
    check = spec["check"]
    if check["kind"] == "none":
        return []
    if check["kind"] == "parity":
        return [(sum(bits) + check["odd"]) & 1]
    width = check["width"]
    value, mask = check["init"], (1 << width) - 1
    for bit in bits:
        value = (value << 1 & mask) ^ (check["poly"] if (value >> width - 1) ^ bit else 0)
    value ^= mask if check["final_invert"] else 0
    out = [value >> i & 1 for i in range(width)]
    return out if check["bit_order"] == "lsb_first" else out[::-1]


def scrambled(spec, bits):
    taps, out = spec["scrambling"]["taps"], []
    for bit in bits:
        for tap in taps:
            bit ^= out[-tap] if tap <= len(out) else 0
        out.append(bit)
    return out


def stuffed(spec, bits):
    mode, n = spec["stuffing"]["mode"], spec["stuffing"]["n"]
    if mode == "none":
        return bits
    out, run, last = [], 0, None
    for bit in bits:
        run = (run + 1 if bit else 0) if mode == "ones" else (run + 1 if bit == last else 1)
        out.append(bit)
        last = bit
        if run == n:
            last = 0 if mode == "ones" else 1 - bit
            out.append(last)
            run = 0 if mode == "ones" else 1
    return out


def frame_bits(spec, payload, bad=False):
    """bad: a bit of the payload is wrong, and the check does not know it."""
    frame = spec["frame"]
    data = bytes([len(payload)]) + payload if frame["length_mode"] == "in_frame" else payload
    body = byte_bits(data, frame["bit_order"] == "msb_first")
    checked = body + check_bits(spec, body)
    checked[len(body) - 3] ^= bad
    return frame["preamble_bits"] + frame["start_bits"] + stuffed(spec, scrambled(spec, checked))


def ends_stuffed(spec, payload):
    """A stuffed bit comes after the last bit of the frame, so the frame is longer than its last word shows."""
    frame = spec["frame"]
    data = bytes([len(payload)]) + payload if frame["length_mode"] == "in_frame" else payload
    body = byte_bits(data, frame["bit_order"] == "msb_first")
    bits = scrambled(spec, body + check_bits(spec, body))
    return len(stuffed(spec, bits)) - len(stuffed(spec, bits[:-1])) == 2


def ending(spec, payload):
    """What the signal after a frame can depend on: its last bits, the state of the line code and the room in the last symbol."""
    from timing import _encode
    bits, line, run = frame_bits(spec, payload), (0, spec["wires"]["idle"]), 1
    if spec["line_code"]["kind"] not in ("rz", "pwm", "pdm", "ppm4"):
        for bit in bits:
            _, line = _encode(spec, line, bit)
    while run < 8 and bits[-run - 1] == bits[-1]:
        run += 1
    return line, bits[-1], run, len(bits) % 2, ends_stuffed(spec, payload)


def symbols(spec, bits):
    """[[(length in bits, level)] of each symbol of the line code], with the end of the frame."""
    code, idle, mode = spec["line_code"], spec["wires"]["idle"], spec["frame"]["length_mode"]
    kind, high = code["kind"], 1 - idle
    illegal, pulse = mode == "illegal_symbol", mode == "end_of_signal" and not clocked(spec)
    if kind == "rz":
        duty = code["duty_pct"] / 100
        one, zero = [(duty, high), (1 - duty, idle)], [(1, idle)]
        return [one if bit else zero for bit in bits] + [[(1, high)]] * illegal + [one] * pulse
    if kind == "pwm":
        width = [code["w0_pct"] / 100, code["w1_pct"] / 100]
        return [[(width[bit], high), (1 - width[bit], idle)] for bit in bits] + [[(1.25, high)]] * illegal
    if kind == "pdm":
        return [[(1 / 3, high), (1 if bit else 1 / 3, idle)] for bit in bits] + [[(1 if illegal else 1 / 3, high)]]
    if kind == "ppm4":
        padded = bits + [0] * (len(bits) % 2)
        out = [[(0.5, high if slot == 2 * a + b else idle) for slot in range(4)] for a, b in zip(padded[::2], padded[1::2])]
        return out + [[(1.5, high), (0.5, idle)]] * illegal
    out, level, state, size = [], idle, 0, chips_of(spec)
    for bit in bits:
        if kind == "invented":
            way = code["table"][state][bit]
            word, state = list(way["out"]), way["next"]
        elif kind == "nrz":
            word = [bit]
        elif kind.startswith("nrzi"):
            word = [level ^ (bit == (kind == "nrzi_1"))]
        elif kind.startswith("manchester"):
            word = [bit, 1 - bit] if kind == "manchester_01" else [1 - bit, bit]
        else:
            word = [1 - level, (1 - level) ^ (bit == (kind == "biphase_mark"))]
        level = word[-1]
        out.append(word)
    if illegal:
        out.append(list(illegal_word(code, state, idle)) if kind == "invented" else [level if kind.startswith("biphase") else high, high])
    if pulse:
        out.append([high])
    return [[(1 / size, int(chip)) for chip in word] for word in out]


def edges(spec, payload, bad=False):
    """([(time in bits, level)] of the data wire, length of the frame in bits)."""
    out, level, now = [], spec["wires"]["idle"], 0.0
    for symbol in symbols(spec, frame_bits(spec, payload, bad)):
        for length, new in symbol:
            if new != level:
                out.append((now, new))
                level = new
            now += length
    if level != spec["wires"]["idle"]:
        out.append((now, spec["wires"]["idle"]))
    return out, now
