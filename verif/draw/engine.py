"""Common engine for randomly drawn serial protocols.

Pure-Python framing, scrambling, stuffing, error checks, line coding and waveform
analysis, plus cocotb Transmitter, Receiver and Checker wrappers for the bench.
"""
from dataclasses import dataclass, field
import math

try:
    import cocotb
    from cocotb.simtime import get_sim_time
    from cocotb.triggers import First
    from common import Timebase, delay
except ImportError:
    cocotb = None


CHIP_CODES = (
    "nrz", "nrzi_1", "nrzi_0",
    "manchester_01", "manchester_10",
    "biphase_mark", "biphase_space",
    "invented",
)
PULSE_CODES = ("rz", "pwm", "pdm", "ppm4")
ALL_CODES = CHIP_CODES + PULSE_CODES
ONE_CHIP_CODES = ("nrz", "nrzi_1", "nrzi_0")
CLOCKED_WIRES = ("clk_dev", "clk_chip")


def bytes_to_bits(data, msb_first=True):
    out = []
    order = range(7, -1, -1) if msb_first else range(8)
    for byte in data:
        for i in order:
            out.append((byte >> i) & 1)
    return out


def bits_to_bytes(bits, msb_first=True):
    out = bytearray()
    order = range(7, -1, -1) if msb_first else range(8)
    for pos in range(0, len(bits) - (len(bits) % 8), 8):
        val = 0
        for j, shift in enumerate(order):
            val |= bits[pos + j] << shift
        out.append(val)
    return bytes(out)


def compute_crc(bits, width, poly, init, final_invert, lsb_first):
    """Bit-serial CRC over wire-order bits."""
    mask = (1 << width) - 1
    reg = init & mask
    top_bit = 1 << (width - 1)
    for bit in bits:
        fb = ((reg >> (width - 1)) ^ bit) & 1
        reg = ((reg << 1) & mask) ^ (poly if fb else 0)
    if final_invert:
        reg ^= mask
    order = range(width) if lsb_first else range(width - 1, -1, -1)
    return [(reg >> i) & 1 for i in order]


def compute_check(spec, body_bits):
    chk = spec["check"]
    kind = chk["kind"]
    if kind == "none":
        return []
    if kind == "parity":
        ones = sum(body_bits) & 1
        return [ones ^ (1 if chk["odd"] else 0)]
    return compute_crc(
        body_bits, chk["width"], chk["poly"], chk["init"],
        chk["final_invert"], chk["bit_order"] == "lsb_first",
    )


def check_bit_len(spec):
    kind = spec["check"]["kind"]
    if kind == "none":
        return 0
    if kind == "parity":
        return 1
    return spec["check"]["width"]


def scramble(bits, taps):
    if not taps:
        return list(bits)
    deg = max(taps)
    reg = [0] * deg
    out = []
    for bit in bits:
        y = bit
        for t in taps:
            y ^= reg[t - 1]
        out.append(y)
        reg.insert(0, y)
        reg.pop()
    return out


def descramble(bits, taps):
    if not taps:
        return list(bits)
    deg = max(taps)
    reg = [0] * deg
    out = []
    for y in bits:
        x = y
        for t in taps:
            x ^= reg[t - 1]
        out.append(x)
        reg.insert(0, y)
        reg.pop()
    return out


def stuff(bits, mode, n):
    if mode == "none":
        return list(bits)
    out = []
    run_val, run_len = None, 0
    for b in bits:
        out.append(b)
        if mode == "equal":
            if b == run_val:
                run_len += 1
            else:
                run_val, run_len = b, 1
            if run_len == n:
                out.append(1 - b)
                run_val, run_len = 1 - b, 1
        else:  # ones
            if b == 1:
                run_len += 1
                if run_len == n:
                    out.append(0)
                    run_len = 0
            else:
                run_len = 0
    return out


def destuff(bits, mode, n, max_out=None):
    """Return (unstuffed_bits, consumed_raw_bits, ok)."""
    if mode == "none":
        if max_out is None:
            return list(bits), len(bits), True
        take = min(len(bits), max_out)
        return list(bits[:take]), take, True
    out = []
    run_val, run_len = None, 0
    i, total = 0, len(bits)
    ok = True
    while i < total and (max_out is None or len(out) < max_out):
        b = bits[i]
        i += 1
        out.append(b)
        if mode == "equal":
            if b == run_val:
                run_len += 1
            else:
                run_val, run_len = b, 1
            if run_len == n:
                if i >= total:
                    ok = False
                    break
                sb = bits[i]
                i += 1
                if sb != 1 - b:
                    ok = False
                run_val, run_len = sb, 1
        else:  # ones
            if b == 1:
                run_len += 1
                if run_len == n:
                    if i >= total:
                        ok = False
                        break
                    sb = bits[i]
                    i += 1
                    if sb != 0:
                        ok = False
                    run_len = 0
            else:
                run_len = 0
    return out, i, ok


def chips_per_bit(spec):
    lc = spec["line_code"]["kind"]
    if lc in ONE_CHIP_CODES:
        return 1
    if lc in ("manchester_01", "manchester_10", "biphase_mark", "biphase_space"):
        return 2
    if lc == "invented":
        return spec["line_code"]["chips"]
    return 1


def min_level_ns(spec):
    """Shortest wire level duration in nanoseconds, including CLK half-period."""
    t_bit = 1e9 / spec["rate_bps"]
    lc = spec["line_code"]
    kind = lc["kind"]
    if kind in CHIP_CODES:
        data_min = t_bit / chips_per_bit(spec)
        sym_min = data_min
    elif kind == "rz":
        d = lc["duty_pct"]
        data_min = t_bit * min(d, 100 - d) / 100.0
        sym_min = t_bit
    elif kind == "pwm":
        data_min = t_bit * min(lc["w0_pct"], 100 - lc["w1_pct"]) / 100.0
        sym_min = t_bit
    elif kind == "pdm":
        data_min = t_bit / 3.0
        sym_min = 2.0 * t_bit / 3.0
    else:  # ppm4
        data_min = 0.5 * t_bit
        sym_min = 2.0 * t_bit
    if spec["wires"]["kind"] in CLOCKED_WIRES:
        return min(data_min, sym_min / 2.0)
    return data_min


def encode_frame_bits(spec, payload, bad_bit=False, bad_check=False):
    """Build full bit sequence (preamble + start + stuffed(scrambled(body + check)))."""
    msb = spec["frame"]["bit_order"] == "msb_first"
    body = []
    if spec["frame"]["length_mode"] == "in_frame":
        body.extend(bytes_to_bits(bytes([len(payload)]), msb))
    body.extend(bytes_to_bits(payload, msb))
    chk = compute_check(spec, body)
    if bad_check and chk:
        chk[-1] ^= 1
    raw_body = body + chk
    if bad_bit and raw_body:
        raw_body[len(raw_body) // 2] ^= 1
    scrambled = scramble(raw_body, spec["scrambling"]["taps"])
    stuffed = stuff(scrambled, spec["stuffing"]["mode"], spec["stuffing"]["n"])
    header = spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"]
    return header + stuffed


def encode_chips(spec, bits, append_illegal=False, bad_chip=False):
    """Encode bit list into chip list for chip-based codes."""
    lc = spec["line_code"]
    kind = lc["kind"]
    idle = spec["wires"]["idle"]
    chips = []
    state = 0
    lvl = idle
    for b in bits:
        if kind == "nrz":
            chips.append(b)
        elif kind == "nrzi_1":
            if b == 1:
                lvl ^= 1
            chips.append(lvl)
        elif kind == "nrzi_0":
            if b == 0:
                lvl ^= 1
            chips.append(lvl)
        elif kind == "manchester_01":
            chips.extend([0, 1] if b == 0 else [1, 0])
        elif kind == "manchester_10":
            chips.extend([1, 0] if b == 0 else [0, 1])
        elif kind == "biphase_mark":
            lvl ^= 1
            c0 = lvl
            if b == 1:
                lvl ^= 1
            chips.extend([c0, lvl])
        elif kind == "biphase_space":
            lvl ^= 1
            c0 = lvl
            if b == 0:
                lvl ^= 1
            chips.extend([c0, lvl])
        elif kind == "invented":
            entry = lc["table"][state][b]
            chips.extend(entry["out"])
            state = entry["next"]
    if bad_chip and len(chips) > 4:
        c = chips_per_bit(spec)
        hdr_chips = (len(spec["frame"]["preamble_bits"]) + len(spec["frame"]["start_bits"])) * c
        pos = min(hdr_chips + c, len(chips) - c)
        if kind in ("manchester_01", "manchester_10"):
            chips[pos + 1] = chips[pos]
        elif kind in ("biphase_mark", "biphase_space"):
            prev = chips[pos - 1] if pos > 0 else idle
            chips[pos] = prev
            chips[pos + 1] = 1 - prev
        elif kind == "invented":
            # Corrupt one symbol in the body to an illegal word for its state.
            st = 0
            idx = pos // c
            for b in bits[:idx]:
                st = lc["table"][st][b]["next"]
            illegal = _invented_illegal(lc, st, idle)
            chips[idx * c:(idx + 1) * c] = illegal
        else:
            chips[pos] ^= 1
    if append_illegal:
        last = chips[-1] if chips else idle
        active = 1 - idle
        if kind in ("manchester_01", "manchester_10"):
            chips.extend([active, active])
        elif kind in ("biphase_mark", "biphase_space"):
            chips.extend([last, active])
        elif kind == "invented":
            chips.extend(_invented_illegal(lc, state, idle))
    return chips


def _invented_illegal(lc, state, idle):
    c = lc["chips"]
    active = 1 - idle
    used = {tuple(lc["table"][state][0]["out"]), tuple(lc["table"][state][1]["out"])}
    all_idle = (idle,) * c
    best = None
    for v in range(1 << c):
        w = tuple((v >> (c - 1 - i)) & 1 for i in range(c))
        if w not in used:
            if w[-1] == active:
                return list(w)
            if best is None or (best == list(all_idle) and w != all_idle):
                best = list(w)
    return best


def encode_segments(spec, bits, bad_chip=False):
    """Return nominal (duration_ns, data_level, clk_pulses) segments for a frame.

    Returns (data_segs, clk_segs) where each is a list of (start_ns, end_ns, level),
    and total_ns is the nominal frame duration.
    """
    t_bit = 1e9 / spec["rate_bps"]
    lc = spec["line_code"]
    kind = lc["kind"]
    idle = spec["wires"]["idle"]
    active = 1 - idle
    clocked = spec["wires"]["kind"] in CLOCKED_WIRES
    lmode = spec["frame"]["length_mode"]
    append_illegal = lmode == "illegal_symbol"
    hdr_bits = len(spec["frame"]["preamble_bits"]) + len(spec["frame"]["start_bits"])

    data_segs = []  # (t_start, t_end, level)
    sym_bounds = []  # (t_start, t_end) for clock generation on clocked wires
    t = 0.0

    if kind in CHIP_CODES:
        c = chips_per_bit(spec)
        t_chip = t_bit / c
        chips = encode_chips(spec, bits, append_illegal=append_illegal, bad_chip=bad_chip)
        if lmode == "end_of_signal" and not clocked:
            chips.append(active)
        for ch in chips:
            data_segs.append((t, t + t_chip, ch))
            sym_bounds.append((t, t + t_chip))
            t += t_chip
    elif kind == "rz":
        d = lc["duty_pct"] / 100.0
        bad_idx = min(hdr_bits + 1, len(bits) - 1) if bad_chip else -1
        for i, b in enumerate(bits):
            if i == bad_idx:
                data_segs.append((t, t + t_bit, active))
            elif b == 1:
                data_segs.append((t, t + d * t_bit, active))
                data_segs.append((t + d * t_bit, t + t_bit, idle))
            else:
                data_segs.append((t, t + t_bit, idle))
            sym_bounds.append((t, t + t_bit))
            t += t_bit
        if append_illegal:
            data_segs.append((t, t + t_bit, active))
            sym_bounds.append((t, t + t_bit))
            t += t_bit
        elif lmode == "end_of_signal" and not clocked:
            data_segs.append((t, t + d * t_bit, active))
            data_segs.append((t + d * t_bit, t + t_bit, idle))
            t += t_bit
    elif kind == "pwm":
        w0, w1 = lc["w0_pct"] / 100.0, lc["w1_pct"] / 100.0
        bad_idx = min(hdr_bits + 1, len(bits) - 1) if bad_chip else -1
        for i, b in enumerate(bits):
            if i == bad_idx:
                data_segs.append((t, t + t_bit, active))
            else:
                w = w1 if b == 1 else w0
                data_segs.append((t, t + w * t_bit, active))
                data_segs.append((t + w * t_bit, t + t_bit, idle))
            sym_bounds.append((t, t + t_bit))
            t += t_bit
        if append_illegal:
            data_segs.append((t, t + t_bit, active))
            sym_bounds.append((t, t + t_bit))
            t += t_bit
    elif kind == "pdm":
        p = t_bit / 3.0
        g0, g1 = t_bit / 3.0, t_bit
        bad_idx = min(hdr_bits + 1, len(bits) - 1) if bad_chip else -1
        for i, b in enumerate(bits):
            pw = 3.0 * p if i == bad_idx else p
            gap = g1 if b == 1 else g0
            data_segs.append((t, t + pw, active))
            data_segs.append((t + pw, t + pw + gap, idle))
            sym_bounds.append((t, t + pw + gap))
            t += pw + gap
        end_pw = 3.0 * p if append_illegal else p
        data_segs.append((t, t + end_pw, active))
        sym_bounds.append((t, t + end_pw))
        t += end_pw
    elif kind == "ppm4":
        slot = 0.5 * t_bit
        padded = list(bits) + ([0] if len(bits) % 2 else [])
        bad_sym = min((hdr_bits // 2) + 1, (len(padded) // 2) - 1) if bad_chip else -1
        for s_idx in range(0, len(padded), 2):
            sym = (padded[s_idx] << 1) | padded[s_idx + 1]
            if (s_idx // 2) == bad_sym:
                data_segs.append((t, t + 3.0 * slot, active))
                data_segs.append((t + 3.0 * slot, t + 4.0 * slot, idle))
            else:
                for k in range(4):
                    data_segs.append((t + k * slot, t + (k + 1) * slot, active if k == sym else idle))
            sym_bounds.append((t, t + 4.0 * slot))
            t += 4.0 * slot
        if append_illegal:
            data_segs.append((t, t + 3.0 * slot, active))
            data_segs.append((t + 3.0 * slot, t + 4.0 * slot, idle))
            sym_bounds.append((t, t + 4.0 * slot))
            t += 4.0 * slot

    # For clk_chip, device updates DATA data_delay_ns after each non-sampling CLK edge.
    delay_ns = spec["wires"].get("data_delay_ns", 0.0) if spec["wires"]["kind"] == "clk_chip" else 0.0
    if delay_ns > 0.0 and clocked:
        rising = spec["wires"]["clk_edge"] == "rising"
        shifted = []
        for idx_s, (s, e, lvl) in enumerate(data_segs):
            # When rising-edge sampling, chip 0 is ready at t=0 before the first rising edge;
            # subsequent chips update data_delay_ns after the falling edge.
            off_s = 0.0 if (rising and s == 0.0) else delay_ns
            shifted.append((s + off_s, e + delay_ns, lvl))
        data_segs = shifted

    # Coalesce adjacent data segments with equal level
    merged = []
    for s, e, lvl in data_segs:
        if merged and merged[-1][2] == lvl:
            merged[-1] = (merged[-1][0], e, lvl)
        else:
            merged.append((s, e, lvl))
    # Return to idle at end
    end_d = t + delay_ns if (delay_ns > 0.0 and clocked) else t
    merged.append((end_d, end_d, idle))

    clk_segs = []
    if clocked:
        rising = spec["wires"]["clk_edge"] == "rising"
        for s, e in sym_bounds:
            mid = 0.5 * (s + e)
            if rising:
                clk_segs.append((s, mid, 0))
                clk_segs.append((mid, e, 1))
            else:
                clk_segs.append((s, mid, 1))
                clk_segs.append((mid, e, 0))
        clk_segs.append((t, t, 0))
    return merged, clk_segs, t


def waveform_events(spec, payload, bad_bit=False, bad_check=False, bad_chip=False):
    """Nominal wire transition list for vectors.json: [(time_ns, ...wire_levels)]."""
    bits = encode_frame_bits(spec, payload, bad_bit=bad_bit, bad_check=bad_check)
    data_segs, clk_segs, total_ns = encode_segments(spec, bits, bad_chip=bad_chip)
    wkind = spec["wires"]["kind"]
    idle = spec["wires"]["idle"]

    # Collect transition timestamps
    if wkind in CLOCKED_WIRES:
        times = sorted({round(s, 3) for s, _, _ in data_segs} | {round(s, 3) for s, _, _ in clk_segs})
        d_map = {round(s, 3): lvl for s, _, lvl in data_segs}
        c_map = {round(s, 3): lvl for s, _, lvl in clk_segs}
        events = []
        d_cur, c_cur = idle, 0
        for tm in times:
            if tm in d_map:
                d_cur = d_map[tm]
            if tm in c_map:
                c_cur = c_map[tm]
            if not events or events[-1][1:] != [d_cur, c_cur]:
                events.append([tm, d_cur, c_cur])
        return bits, events, round(total_ns, 3)

    events = []
    for s, _, lvl in data_segs:
        tm = round(s, 3)
        row = [tm, lvl, 1 - lvl] if wkind == "diff" else [tm, lvl]
        if not events or events[-1][1:] != row[1:]:
            events.append(row)
    return bits, events, round(total_ns, 3)


def _fit_rate(pts, max_ppm, jitter_ns):
    """Check whether (nom_ns, obs_ns) edges fit within +/-max_ppm and +/-jitter_ns."""
    if len(pts) < 2:
        return True
    n0, o0 = pts[0]
    rel = [(n - n0, o - o0) for n, o in pts if n > n0]
    if not rel:
        return True
    # Scale S = nominal_rate / actual_rate = 1 / (1 + ppm * 1e-6)
    s_lo = 1.0 / (1.0 + max_ppm * 1e-6)
    s_hi = 1.0 / (1.0 - max_ppm * 1e-6)

    def margin(scale, tol):
        hi = min(obs + tol - scale * nom for nom, obs in rel)
        lo = max(obs - tol - scale * nom for nom, obs in rel)
        return hi - lo

    # Fast exact check when edges have essentially zero jitter
    nom_last, obs_last = rel[-1]
    s_est = obs_last / nom_last
    if margin(s_est, 0.05) >= 0.0:
        return s_lo - 1e-7 <= s_est <= s_hi + 1e-7

    # Golden-section search over [s_lo, s_hi] with jitter + simulator quantization margin
    tol = jitter_ns + 0.5
    phi = 0.6180339887498949
    a, b = s_lo, s_hi
    c, d = b - phi * (b - a), a + phi * (b - a)
    fc, fd = margin(c, tol), margin(d, tol)
    for _ in range(28):
        if fc < fd:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = margin(d, tol)
        else:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = margin(c, tol)
    best = max(fc, fd, margin(0.5 * (a + b), tol))
    return best >= 0.0


def decode_chips(spec, chips):
    """Decode chip list to (bits, saw_illegal, chip_ok)."""
    lc = spec["line_code"]
    kind = lc["kind"]
    idle = spec["wires"]["idle"]
    bits = []
    saw_illegal = False
    chip_ok = True
    if kind == "nrz":
        return list(chips), False, True
    if kind in ("nrzi_1", "nrzi_0"):
        prev = idle
        for ch in chips:
            toggled = ch != prev
            bits.append(1 if (toggled if kind == "nrzi_1" else not toggled) else 0)
            prev = ch
        return bits, False, True
    if kind in ("manchester_01", "manchester_10"):
        zero_pair = (0, 1) if kind == "manchester_01" else (1, 0)
        for i in range(0, len(chips) - 1, 2):
            pair = (chips[i], chips[i + 1])
            if pair == zero_pair:
                bits.append(0)
            elif pair == (1 - zero_pair[0], 1 - zero_pair[1]):
                bits.append(1)
            else:
                saw_illegal = True
                break
        return bits, saw_illegal, True
    if kind in ("biphase_mark", "biphase_space"):
        prev = idle
        for i in range(0, len(chips) - 1, 2):
            c0, c1 = chips[i], chips[i + 1]
            if c0 == prev:
                saw_illegal = True
                break
            mid_toggle = c1 != c0
            bits.append(1 if (mid_toggle if kind == "biphase_mark" else not mid_toggle) else 0)
            prev = c1
        return bits, saw_illegal, True
    if kind == "invented":
        c = lc["chips"]
        state = 0
        for i in range(0, len(chips) - c + 1, c):
            w = chips[i:i + c]
            t0 = lc["table"][state][0]
            t1 = lc["table"][state][1]
            if w == t0["out"]:
                bits.append(0)
                state = t0["next"]
            elif w == t1["out"]:
                bits.append(1)
                state = t1["next"]
            else:
                saw_illegal = True
                break
        return bits, saw_illegal, True
    return bits, False, False


def decode_body(spec, raw_bits, saw_illegal):
    """Extract payload and status flags from decoded bit stream."""
    pre = spec["frame"]["preamble_bits"]
    start = spec["frame"]["start_bits"]
    hdr = pre + start
    # Locate start pattern after at least 1 preamble bit
    idx = -1
    for i in range(1, len(raw_bits) - len(start) + 1):
        if raw_bits[i:i + len(start)] == start:
            idx = i + len(start)
            break
    if idx < 0:
        return None, {"frame_ok": False, "stuff_ok": True, "check_ok": True}

    body_raw = raw_bits[idx:]
    smode = spec["stuffing"]["mode"]
    sn = spec["stuffing"]["n"]
    taps = spec["scrambling"]["taps"]
    lmode = spec["frame"]["length_mode"]
    msb = spec["frame"]["bit_order"] == "msb_first"
    c_len = check_bit_len(spec)

    if lmode == "fixed":
        need = spec["frame"]["fixed_length"] * 8 + c_len
        unstuffed, consumed, s_ok = destuff(body_raw, smode, sn, max_out=need)
        if len(unstuffed) < need:
            return None, {"frame_ok": False, "stuff_ok": s_ok, "check_ok": True}
        plain = descramble(unstuffed[:need], taps)
        data_bits, chk_bits = plain[:-c_len] if c_len else plain, plain[-c_len:] if c_len else []
        payload = bits_to_bytes(data_bits, msb)
        chk_ok = compute_check(spec, data_bits) == chk_bits
        return payload, {"frame_ok": True, "stuff_ok": s_ok, "check_ok": chk_ok, "used_bits": idx + consumed}

    if lmode == "in_frame":
        len_un, c1, s1 = destuff(body_raw, smode, sn, max_out=8)
        if len(len_un) < 8:
            return None, {"frame_ok": False, "stuff_ok": s1, "check_ok": True}
        len_plain = descramble(len_un, taps)
        plen = bits_to_bytes(len_plain, msb)[0]
        if not 1 <= plen <= 64:
            return None, {"frame_ok": False, "stuff_ok": s1, "check_ok": True}
        need = 8 + plen * 8 + c_len
        unstuffed, consumed, s_ok = destuff(body_raw, smode, sn, max_out=need)
        if len(unstuffed) < need:
            return None, {"frame_ok": False, "stuff_ok": s_ok, "check_ok": True}
        plain = descramble(unstuffed[:need], taps)
        data_bits = plain[:-c_len] if c_len else plain
        chk_bits = plain[-c_len:] if c_len else []
        payload = bits_to_bytes(data_bits[8:], msb)
        chk_ok = compute_check(spec, data_bits) == chk_bits
        return payload, {"frame_ok": True, "stuff_ok": s_ok, "check_ok": chk_ok, "used_bits": idx + consumed}

    # Variable length: end_of_signal or illegal_symbol
    if lmode == "illegal_symbol" and not saw_illegal:
        return None, {"frame_ok": False, "stuff_ok": True, "check_ok": True}
    # For ppm4, up to 1 trailing padding bit may have been added to make total bits even.
    candidates = [body_raw]
    if spec["line_code"]["kind"] == "ppm4" and len(body_raw) > 0:
        candidates.append(body_raw[:-1])
    best = None
    for cand in candidates:
        unstuffed, consumed, s_ok = destuff(cand, smode, sn)
        if len(unstuffed) < 8 + c_len or (len(unstuffed) - c_len) % 8 != 0:
            continue
        plain = descramble(unstuffed, taps)
        data_bits = plain[:-c_len] if c_len else plain
        chk_bits = plain[-c_len:] if c_len else []
        payload = bits_to_bytes(data_bits, msb)
        if not 1 <= len(payload) <= 64:
            continue
        chk_ok = compute_check(spec, data_bits) == chk_bits
        res = (payload, {"frame_ok": True, "stuff_ok": s_ok, "check_ok": chk_ok, "used_bits": idx + consumed})
        if chk_ok and s_ok:
            return res
        if best is None:
            best = res
    if best is not None:
        return best
    return None, {"frame_ok": False, "stuff_ok": True, "check_ok": True}


def idle_gap_bits(spec):
    """Minimum idle silence (in bit times) that marks end_of_signal."""
    if spec["wires"]["kind"] in CLOCKED_WIRES:
        return 2.5
    lc = spec["line_code"]["kind"]
    if lc == "ppm4":
        return 4.5
    if lc in ("manchester_01", "manchester_10", "biphase_mark", "biphase_space", "pwm", "pdm"):
        return 3.0
    if spec["stuffing"]["mode"] == "equal":
        hdr_guard = len(spec["frame"]["start_bits"]) + 2
        return float(max(spec["stuffing"]["n"] + 2, hdr_guard))
    return 12.0


def has_unbounded_idle_run(spec):
    """True if an unclocked protocol can stay at idle indefinitely inside a frame."""
    if spec["wires"]["kind"] in CLOCKED_WIRES:
        return False
    lc = spec["line_code"]["kind"]
    if lc in ("manchester_01", "manchester_10", "biphase_mark", "biphase_space", "pwm", "pdm", "ppm4"):
        return False
    if spec["stuffing"]["mode"] == "equal":
        return False
    return True


def _estimate_scale(pts, max_ppm):
    """Estimate actual/nominal time scale from edge timestamps, clamped to legal band."""
    s_min = 1.0 / (1.0 + max_ppm * 1e-6)
    s_max = 1.0 / (1.0 - max_ppm * 1e-6)
    if len(pts) >= 2 and pts[-1][0] > pts[0][0]:
        s_est = (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0])
        return max(s_min, min(s_max, s_est))
    return s_max


def _nominal_duration_ns(spec, raw_bits, used_bits):
    """Nominal duration in ns from bit 0 start to end of last bit/terminator."""
    t_bit = 1e9 / spec["rate_bps"]
    kind = spec["line_code"]["kind"]
    lmode = spec["frame"]["length_mode"]
    clocked = spec["wires"]["kind"] in CLOCKED_WIRES
    n = used_bits if used_bits > 0 else len(raw_bits)
    if kind in CHIP_CODES:
        c = chips_per_bit(spec)
        t_chip = t_bit / c
        total_chips = n * c
        if lmode == "illegal_symbol":
            total_chips += c
        elif lmode == "end_of_signal" and not clocked:
            total_chips += 1
        return total_chips * t_chip
    if kind == "rz":
        extra = 1 if (lmode == "illegal_symbol" or (lmode == "end_of_signal" and not clocked)) else 0
        return (n + extra) * t_bit
    if kind == "pwm":
        extra = 1 if lmode == "illegal_symbol" else 0
        return (n + extra) * t_bit
    if kind == "pdm":
        p = t_bit / 3.0
        bits = raw_bits[:n]
        dur = sum(p + (t_bit if b else p) for b in bits)
        return dur + (3.0 * p if lmode == "illegal_symbol" else p)
    # ppm4
    n_syms = (n + 1) // 2 + (1 if lmode == "illegal_symbol" else 0)
    return n_syms * 2.0 * t_bit


def decode_waveform(spec, transitions, clk_samples=None):
    """Decode wire transitions [(t_ns, data_lvl), ...] (and optional clk_samples) into a frame dict."""
    t_bit = 1e9 / spec["rate_bps"]
    lc = spec["line_code"]
    kind = lc["kind"]
    idle = spec["wires"]["idle"]
    active = 1 - idle
    clocked = spec["wires"]["kind"] in CLOCKED_WIRES
    lmode = spec["frame"]["length_mode"]

    # Compensate known pull-up rise time on open_drain rising transitions
    if spec["wires"]["kind"] == "open_drain" and spec["wires"].get("rise_ns", 0):
        rise = float(spec["wires"]["rise_ns"])
        transitions = [
            (t - rise if (i > 0 and lvl == 1 and transitions[i - 1][1] == 0) else t, lvl)
            for i, (t, lvl) in enumerate(transitions)
        ]

    rate_pts = []
    chip_ok = True
    saw_illegal = False

    if clocked and kind in CHIP_CODES:
        # clk_samples: list of (t_ns, data_lvl) sampled on active clock edge
        chips = [lvl for _, lvl in clk_samples]
        t_chip = t_bit / chips_per_bit(spec)
        for i, (ts, _) in enumerate(clk_samples):
            rate_pts.append((i * t_chip, ts))
        raw_bits, saw_illegal, chip_ok = decode_chips(spec, chips)
        if saw_illegal and lmode != "illegal_symbol":
            chip_ok = False
    elif kind in CHIP_CODES:
        c = chips_per_bit(spec)
        t_chip = t_bit / c
        chips = []
        nom_t = 0.0
        for i in range(len(transitions) - 1):
            t0, lvl = transitions[i]
            t1, _ = transitions[i + 1]
            dt = t1 - t0
            n_ch = max(1, round(dt / t_chip))
            rate_pts.append((nom_t, t0))
            chips.extend([lvl] * n_ch)
            nom_t += n_ch * t_chip
        if transitions:
            rate_pts.append((nom_t, transitions[-1][0]))
        if lmode == "end_of_signal":
            if chips:
                chips.pop()  # remove 1-chip active end mark
        elif lmode == "illegal_symbol":
            chips.extend([idle] * c)
        elif lmode in ("fixed", "in_frame"):
            if kind in ("manchester_01", "manchester_10"):
                if len(chips) % 2:
                    chips.append(idle)
            elif kind in ("biphase_mark", "biphase_space"):
                chips.extend([idle] * (2 + (len(chips) % 2)))
            else:
                # Trailing idle chips may be omitted after the last transition; pad generously.
                max_bits = 32 + (66 * 8 + 32) * 2
                pad = max(0, max_bits * c - len(chips))
                if pad:
                    chips.extend([idle] * pad)
        raw_bits, saw_illegal, chip_ok = decode_chips(spec, chips)
        if saw_illegal and lmode != "illegal_symbol":
            chip_ok = False
    elif kind == "rz":
        d = lc["duty_pct"] / 100.0
        pulses = _active_pulses(transitions, active)
        if not pulses:
            return _fail_result("FRAME")
        raw_bits = []
        bit_idx = 0
        prev_ps = pulses[0][0]
        prev_pos = 0
        for i_p, (ps, pe) in enumerate(pulses):
            w = (pe - ps) / t_bit
            pos = 0 if i_p == 0 else prev_pos + max(1, round((ps - prev_ps) / t_bit))
            prev_ps, prev_pos = ps, pos
            while bit_idx < pos:
                raw_bits.append(0)
                bit_idx += 1
            rate_pts.append((pos * t_bit, ps))
            if w > d + 0.5 * (1.0 - d):
                saw_illegal = True
                break
            raw_bits.append(1)
            bit_idx += 1
        if lmode == "end_of_signal" and not clocked and raw_bits:
            raw_bits.pop()  # remove end-of-signal pulse
        elif clocked and clk_samples and not saw_illegal:
            while len(raw_bits) < len(clk_samples):
                raw_bits.append(0)
        elif lmode in ("fixed", "in_frame"):
            raw_bits.extend([0] * 1200)
        if saw_illegal and lmode != "illegal_symbol":
            chip_ok = False
    elif kind == "pwm":
        w0, w1 = lc["w0_pct"] / 100.0, lc["w1_pct"] / 100.0
        mid = 0.5 * (w0 + w1)
        ill_thr = w1 + 0.5 * (1.0 - w1)
        pulses = _active_pulses(transitions, active)
        if not pulses:
            return _fail_result("FRAME")
        raw_bits = []
        for idx_p, (ps, pe) in enumerate(pulses):
            w = (pe - ps) / t_bit
            rate_pts.append((idx_p * t_bit, ps))
            if w > ill_thr:
                saw_illegal = True
                break
            raw_bits.append(1 if w >= mid else 0)
        if saw_illegal and lmode != "illegal_symbol":
            chip_ok = False
    elif kind == "pdm":
        p = t_bit / 3.0
        g0, g1 = t_bit / 3.0, t_bit
        g_mid = 0.5 * (g0 + g1)
        pulses = _active_pulses(transitions, active)
        if len(pulses) < 2:
            return _fail_result("FRAME")
        raw_bits = []
        nom_t = 0.0
        for i, (ps, pe) in enumerate(pulses):
            pw = pe - ps
            rate_pts.append((nom_t, ps))
            if pw > 2.0 * p:
                saw_illegal = True
                break
            if i + 1 < len(pulses):
                gap = pulses[i + 1][0] - pe
                b = 1 if gap >= g_mid else 0
                raw_bits.append(b)
                nom_t += p + (g1 if b == 1 else g0)
        if saw_illegal and lmode != "illegal_symbol":
            chip_ok = False
    elif kind == "ppm4":
        slot = 0.5 * t_bit
        pulses = _active_pulses(transitions, active)
        if not pulses:
            return _fail_result("FRAME")
        # Convert pulses to active slot indices incrementally (immune to 2% clock drift)
        slot_runs = []
        prev_ps = pulses[0][0]
        prev_s0 = 0
        for i_p, (ps, pe) in enumerate(pulses):
            s0 = 0 if i_p == 0 else prev_s0 + max(1, round((ps - prev_ps) / slot))
            prev_ps, prev_s0 = ps, s0
            n_s = max(1, round((pe - ps) / slot))
            rate_pts.append((s0 * slot, ps))
            slot_runs.append((s0, n_s))
        # Build per-symbol slot occupancy
        max_slot = max(s0 + n_s for s0, n_s in slot_runs)
        n_syms = (max_slot + 3) // 4
        occ = [[0, 0, 0, 0] for _ in range(n_syms)]
        for s0, n_s in slot_runs:
            for k in range(s0, s0 + n_s):
                if k // 4 < n_syms:
                    occ[k // 4][k % 4] = 1
        raw_bits = []
        for sym_slots in occ:
            cnt = sum(sym_slots)
            if cnt != 1:
                saw_illegal = True
                break
            s_val = sym_slots.index(1)
            raw_bits.extend([(s_val >> 1) & 1, s_val & 1])
        if saw_illegal and lmode != "illegal_symbol":
            chip_ok = False

    if clocked and kind in PULSE_CODES and clk_samples:
        t_clk = clk_period_ns(spec)
        rate_pts = [(i * t_clk, ts) for i, (ts, _) in enumerate(clk_samples)]

    payload, flags = decode_body(spec, raw_bits, saw_illegal)
    # Ignore trailing idle-pad illegal symbols that occur only after a complete fixed/in_frame payload
    if not chip_ok and saw_illegal and lmode in ("fixed", "in_frame") and flags["frame_ok"]:
        if len(raw_bits) >= flags.get("used_bits", 0):
            chip_ok = True
    rate_ok = _fit_rate(rate_pts, spec["clock"]["ppm"], spec["clock"]["jitter_ns"])
    used = flags.get("used_bits", 0)
    s_est = _estimate_scale(rate_pts, spec["clock"]["ppm"])
    dur_ns = _nominal_duration_ns(spec, raw_bits, used) * s_est
    return {
        "payload": payload,
        "frame_ok": flags["frame_ok"],
        "stuff_ok": flags["stuff_ok"],
        "check_ok": flags["check_ok"],
        "chip_ok": chip_ok,
        "rate_ok": rate_ok,
        "raw_bits": raw_bits,
        "used_bits": used,
        "saw_illegal": saw_illegal,
        "duration_ns": dur_ns,
        "s_est": s_est,
    }


def _active_pulses(transitions, active):
    pulses = []
    start = None
    for t, lvl in transitions:
        if lvl == active and start is None:
            start = t
        elif lvl != active and start is not None:
            pulses.append((start, t))
            start = None
    return pulses


def _fail_result(reason):
    return {
        "payload": None,
        "frame_ok": reason != "FRAME",
        "stuff_ok": True,
        "check_ok": True,
        "chip_ok": reason != "CHIP",
        "rate_ok": True,
        "raw_bits": [],
        "used_bits": 0,
        "saw_illegal": False,
        "duration_ns": 0.0,
        "s_est": 1.0,
    }


def clk_period_ns(spec):
    """Constant CLK period in ns for clocked protocols."""
    t_bit = 1e9 / spec["rate_bps"]
    kind = spec["line_code"]["kind"]
    if kind in CHIP_CODES:
        return t_bit / chips_per_bit(spec)
    if kind == "ppm4":
        return 2.0 * t_bit
    return t_bit


# --- Cocotb bench classes ---

@dataclass
class Frame:
    payload: bytes | None
    start_ns: float
    end_ns: float
    frame_ok: bool = True
    stuff_ok: bool = True
    check_ok: bool = True
    chip_ok: bool = True
    rate_ok: bool = True


@dataclass
class ErrorInjection:
    bad_bit: bool = False
    bad_chip: bool = False
    bad_check: bool = False
    diff_fault: bool = False


class ClockSource:
    """Drives a constant-period CLK wire for clocked protocols."""

    def __init__(self, spec, clk_pin, timebase=None):
        self.spec = spec
        self.clk = clk_pin
        self.time = timebase or Timebase(0.0, 0.0, seed=1)
        self.rising = spec["wires"].get("clk_edge") == "rising"
        self.half_ns = 0.5 * clk_period_ns(spec)

    def idle(self):
        self.clk.drive(0)

    def release(self):
        self.clk.release()

    async def step_cycle(self):
        if self.rising:
            self.clk.drive(0)
            await self.time.wait(self.half_ns)
            self.clk.drive(1)
            await self.time.wait(self.half_ns)
            self.clk.drive(0)
        else:
            self.clk.drive(1)
            await self.time.wait(self.half_ns)
            self.clk.drive(0)
            await self.time.wait(self.half_ns)

    async def run_cycles(self, count):
        for _ in range(count):
            await self.step_cycle()
        self.clk.drive(0)

    async def clock_while(self, coro, extra_cycles=1):
        """Clock continuously while `coro` runs, then stop CLK at idle 0."""
        done = False

        async def _clk():
            while not done:
                await self.step_cycle()
            for _ in range(extra_cycles):
                await self.step_cycle()
            self.clk.drive(0)

        task = cocotb.start_soon(_clk())
        try:
            return await coro
        finally:
            done = True
            await task


class Transmitter:
    """Drives protocol frames onto bench pins with clock error and jitter.

    role="device" (default): drives CLK only on clk_dev; clocks off external CLK on clk_chip.
    role="host": drives CLK only on clk_chip; clocks off external CLK on clk_dev.
    """

    def __init__(self, spec, pins, timebase=None, role="device"):
        self.spec = spec
        self.pins = pins
        self.role = role
        self.time = timebase or Timebase(spec["clock"]["ppm"], spec["clock"]["jitter_ns"], seed=1)
        self.wkind = spec["wires"]["kind"]
        self.idle_lvl = spec["wires"]["idle"]
        self.drives_clk = (
            (self.wkind == "clk_dev" and role == "device")
            or (self.wkind == "clk_chip" and role == "host")
        )
        self.ext_clk = (self.wkind in CLOCKED_WIRES) and not self.drives_clk

    def _drive_data(self, lvl):
        if self.wkind == "open_drain":
            self.pins["data"].open_drain(lvl)
        elif self.wkind == "diff":
            self.pins["dp"].drive(lvl)
            self.pins["dn"].drive(1 - lvl)
        else:
            self.pins["data"].drive(lvl)

    def idle(self):
        self._drive_data(self.idle_lvl)
        if self.drives_clk and "clk" in self.pins and self.pins["clk"].driver is not None:
            self.pins["clk"].drive(0)

    def release(self):
        if self.wkind == "open_drain":
            self.pins["data"].release()
        elif self.wkind == "diff":
            self.pins["dp"].release()
            self.pins["dn"].release()
        else:
            self.pins["data"].release()
        if self.drives_clk and "clk" in self.pins and self.pins["clk"].driver is not None:
            self.pins["clk"].release()

    async def send_frame(self, payload, inject=None):
        inj = inject or ErrorInjection()
        bits = encode_frame_bits(self.spec, payload, bad_bit=inj.bad_bit, bad_check=inj.bad_check)
        if self.ext_clk:
            await self._send_ext_clocked(bits, inj)
            return

        data_segs, clk_segs, _ = encode_segments(self.spec, bits, bad_chip=inj.bad_chip)
        events = {}
        for s, _, lvl in data_segs:
            key = round(s, 6)
            events.setdefault(key, [None, None])[0] = lvl
        if self.drives_clk:
            for s, _, lvl in clk_segs:
                key = round(s, 6)
                events.setdefault(key, [None, None])[1] = lvl

        times = sorted(events)
        t_prev = 0.0
        fault_done = False
        for i, tm in enumerate(times):
            dt = tm - t_prev
            if dt > 0:
                await self.time.wait(dt)
            d_lvl, c_lvl = events[tm]
            if d_lvl is not None:
                if inj.diff_fault and self.wkind == "diff" and not fault_done and i > 2:
                    self.pins["dp"].drive(1)
                    self.pins["dn"].drive(1)
                    fault_done = True
                else:
                    self._drive_data(d_lvl)
            if c_lvl is not None and self.drives_clk and "clk" in self.pins:
                self.pins["clk"].drive(c_lvl)
            t_prev = tm

    async def _send_ext_clocked(self, bits, inj):
        """Transmit DATA synced to an external CLK driven by the other side."""
        clk = self.pins["clk"]
        rising = self.spec["wires"]["clk_edge"] == "rising"
        d_ns = self.spec["wires"].get("data_delay_ns", 0.0) if (self.wkind == "clk_chip" and self.role == "device") else 0.0
        kind = self.spec["line_code"]["kind"]
        lmode = self.spec["frame"]["length_mode"]
        append_illegal = lmode == "illegal_symbol"
        t_bit = 1e9 / self.spec["rate_bps"]
        active = 1 - self.idle_lvl

        if kind in CHIP_CODES:
            chips = encode_chips(self.spec, bits, append_illegal=append_illegal, bad_chip=inj.bad_chip)
            if rising:
                self._drive_data(chips[0])
                for ch in chips[1:]:
                    await clk.falling()
                    if d_ns > 0:
                        await delay(d_ns)
                    self._drive_data(ch)
                await clk.falling()
                if d_ns > 0:
                    await delay(d_ns)
                self._drive_data(self.idle_lvl)
            else:
                for ch in chips:
                    await clk.rising()
                    if d_ns > 0:
                        await delay(d_ns)
                    self._drive_data(ch)
                await clk.falling()
                hold = self.spec["wires"].get("hold_ns", d_ns)
                if hold > 0:
                    await delay(hold)
                self._drive_data(self.idle_lvl)
            return

        # Pulse codes (rz, pwm, ppm4) synced to external symbol-rate CLK.
        # Track non-sampling edges with a counter so a pulse shifted by d_ns never misses the next edge.
        edge_count = 0
        edge_ev = cocotb.triggers.Event()
        stop_watch = False

        async def _count_edges():
            nonlocal edge_count
            non_trig = clk.falling if rising else clk.rising
            while not stop_watch:
                await non_trig()
                if stop_watch:
                    return
                edge_count += 1
                edge_ev.set()

        watch = cocotb.start_soon(_count_edges())

        async def _wait_sym_edge(need):
            while edge_count < need:
                edge_ev.clear()
                await edge_ev.wait()

        hdr_bits = len(self.spec["frame"]["preamble_bits"]) + len(self.spec["frame"]["start_bits"])
        try:
            if kind == "rz":
                d = self.spec["line_code"]["duty_pct"] / 100.0
                bad_idx = min(hdr_bits + 1, len(bits) - 1) if inj.bad_chip else -1
                syms = [(1.0 if i == bad_idx else (d if b else 0.0)) for i, b in enumerate(bits)]
                if append_illegal:
                    syms.append(1.0)
                for idx_s, frac in enumerate(syms):
                    need = idx_s if rising else idx_s + 1
                    if need > 0:
                        await _wait_sym_edge(need)
                        if d_ns > 0:
                            await delay(d_ns)
                    if frac > 0.0:
                        self._drive_data(active)
                        await self.time.wait(frac * t_bit)
                        self._drive_data(self.idle_lvl)
                    else:
                        self._drive_data(self.idle_lvl)
            elif kind == "pwm":
                w0 = self.spec["line_code"]["w0_pct"] / 100.0
                w1 = self.spec["line_code"]["w1_pct"] / 100.0
                bad_idx = min(hdr_bits + 1, len(bits) - 1) if inj.bad_chip else -1
                syms = [(1.0 if i == bad_idx else (w1 if b else w0)) for i, b in enumerate(bits)]
                if append_illegal:
                    syms.append(1.0)
                for idx_s, frac in enumerate(syms):
                    need = idx_s if rising else idx_s + 1
                    if need > 0:
                        await _wait_sym_edge(need)
                        if d_ns > 0:
                            await delay(d_ns)
                    self._drive_data(active)
                    await self.time.wait(frac * t_bit)
                    self._drive_data(self.idle_lvl)
            elif kind == "ppm4":
                slot = 0.5 * t_bit
                padded = list(bits) + ([0] if len(bits) % 2 else [])
                bad_sym = min((hdr_bits // 2) + 1, (len(padded) // 2) - 1) if inj.bad_chip else -1
                syms = [(0, 3) if (k // 2) == bad_sym else (((padded[k] << 1) | padded[k + 1]), 1) for k in range(0, len(padded), 2)]
                if append_illegal:
                    syms.append((0, 3))
                for idx_s, (s_pos, s_len) in enumerate(syms):
                    need = idx_s if rising else idx_s + 1
                    if need > 0:
                        was_ready = edge_count >= need
                        await _wait_sym_edge(need)
                        if d_ns > 0 and not was_ready:
                            await delay(d_ns)
                    if s_pos > 0:
                        self._drive_data(self.idle_lvl)
                        await self.time.wait(s_pos * slot)
                    self._drive_data(active)
                    await self.time.wait(s_len * slot)
                    self._drive_data(self.idle_lvl)
        finally:
            stop_watch = True
            watch.cancel()
        self._drive_data(self.idle_lvl)

    async def send_frames(self, payloads, gap_bits=None, inject_at=None):
        """Send multiple frames separated by exact `gap_bits` (default: SPEC min_gap_bits)."""
        gb = self.spec["frame"].get("min_gap_bits", 4) if gap_bits is None else gap_bits
        gap_ns = gb * (1e9 / self.spec["rate_bps"])
        for i, payload in enumerate(payloads):
            if i > 0 and gap_ns > 0:
                await self.time.wait(gap_ns)
            await self.send_frame(payload, inject=(inject_at or {}).get(i))


class Receiver:
    """Listens on bench pins and decodes frames.

    role="device" (default): drives CLK while listening on clk_dev (if clk pin has a driver).
    role="host": drives CLK while listening on clk_chip (if clk pin has a driver).
    role="passive": never drives any pin (used by Checker).
    """

    def __init__(self, spec, pins, timebase=None, role="device"):
        self.spec = spec
        self.pins = pins
        self.role = role
        self.time = timebase or Timebase(spec["clock"]["ppm"], spec["clock"]["jitter_ns"], seed=2)
        self.wkind = spec["wires"]["kind"]
        self.idle_lvl = spec["wires"]["idle"]
        self.drives_clk = (
            role != "passive"
            and "clk" in pins
            and pins["clk"].driver is not None
            and (
                (self.wkind == "clk_dev" and role == "device")
                or (self.wkind == "clk_chip" and role == "host")
            )
        )
        self.frames = []

    def _read_data(self):
        if self.wkind == "diff":
            dp, dn = self.pins["dp"].read(), self.pins["dn"].read()
            return dp, dp == dn
        return self.pins["data"].read(), False

    def _idle_gap_ns(self):
        t_bit = 1e9 / self.spec["rate_bps"]
        if self.spec["frame"]["length_mode"] == "end_of_signal":
            return idle_gap_bits(self.spec) * t_bit
        lc = self.spec["line_code"]["kind"]
        if lc == "ppm4":
            return 4.5 * t_bit
        if lc == "pdm":
            return 2.0 * t_bit
        if lc in ("manchester_01", "manchester_10", "biphase_mark", "biphase_space", "pwm"):
            return 3.0 * t_bit
        hdr_guard = len(self.spec["frame"]["start_bits"]) + 3.0
        if self.spec["stuffing"]["mode"] == "equal":
            return max(hdr_guard, self.spec["stuffing"]["n"] + 2.5) * t_bit
        return 40.0 * t_bit

    async def receive_frame(self, timeout_ns=None, report=None):
        t_bit = 1e9 / self.spec["rate_bps"]
        timeout_ns = timeout_ns or max(2000.0 * t_bit, 2_000_000.0)
        end_wait = get_sim_time("ns") + timeout_ns
        clocked = self.wkind in CLOCKED_WIRES
        rising = self.spec["wires"].get("clk_edge") == "rising"

        if clocked and self.drives_clk:
            return await self._receive_driving_clk(rising, report)
        if clocked:
            return await self._receive_clocked(end_wait, rising, report)
        return await self._receive_unclocked(end_wait, report)

    async def _receive_driving_clk(self, rising, report):
        """Drive CLK while listening, stopping CLK at 0 once the frame completes."""
        clk = self.pins["clk"]
        data = self.pins["data"]
        t_clk = clk_period_ns(self.spec)
        half_ns = 0.5 * t_clk
        lmode = self.spec["frame"]["length_mode"]
        kind = self.spec["line_code"]["kind"]
        c = chips_per_bit(self.spec)
        is_pulse = kind in PULSE_CODES
        min_gap_cycles = max(2, int(math.ceil(self.spec["frame"].get("min_gap_bits", 4) * (1e9 / self.spec["rate_bps"]) / t_clk)))
        eos_cycles = max(2, int(math.ceil(idle_gap_bits(self.spec) * (1e9 / self.spec["rate_bps"]) / t_clk)))

        transitions = [(get_sim_time("ns"), data.read())]
        watching = True

        async def _watch_data():
            while watching:
                await data.change()
                if not watching:
                    return
                d_val = data.read()
                if d_val != transitions[-1][1]:
                    transitions.append((get_sim_time("ns"), d_val))

        watch_task = cocotb.start_soon(_watch_data())
        clk_samples = []
        start_ns = get_sim_time("ns")
        saw_activity = data.read() != self.idle_lvl
        idle_run = 0
        max_cycles = 4000

        try:
            for cyc in range(max_cycles):
                if rising:
                    clk.drive(0)
                    await self.time.wait(half_ns)
                    clk.drive(1)
                    now = get_sim_time("ns")
                    d_val = data.read()
                    clk_samples.append((now, d_val))
                    await self.time.wait(half_ns)
                    clk.drive(0)
                else:
                    clk.drive(1)
                    await self.time.wait(half_ns)
                    clk.drive(0)
                    now = get_sim_time("ns")
                    d_val = data.read()
                    clk_samples.append((now, d_val))
                    await self.time.wait(half_ns)

                if d_val != self.idle_lvl or len(transitions) > 1:
                    saw_activity = True
                    idle_run = 0 if d_val != self.idle_lvl else idle_run + 1
                else:
                    idle_run += 1

                if not saw_activity and idle_run >= min_gap_cycles:
                    continue
                if len(clk_samples) >= 12 and (cyc % max(1, c) == c - 1 or lmode == "end_of_signal"):
                    tr_check = transitions + ([(get_sim_time("ns"), self.idle_lvl)] if transitions[-1][1] != self.idle_lvl else [])
                    dec_try = decode_waveform(self.spec, tr_check, clk_samples=clk_samples)
                    if lmode == "illegal_symbol" and dec_try["saw_illegal"]:
                        break
                    if lmode in ("fixed", "in_frame") and dec_try["frame_ok"]:
                        need_cyc = ((dec_try["used_bits"] + 1) // 2) if kind == "ppm4" else (dec_try["used_bits"] * (1 if is_pulse else c))
                        if len(clk_samples) >= need_cyc:
                            break
                    if lmode == "end_of_signal" and saw_activity and idle_run >= eos_cycles:
                        # Trim trailing idle clock samples past the end of the frame
                        if not is_pulse and idle_run > 0:
                            clk_samples = clk_samples[:-idle_run]
                        break
            clk.drive(0)
        finally:
            watching = False
            watch_task.cancel()

        end_ns = get_sim_time("ns")
        if transitions[-1][1] != self.idle_lvl:
            transitions.append((end_ns, self.idle_lvl))
        dec = decode_waveform(self.spec, transitions, clk_samples=clk_samples)
        frame_end = start_ns + dec["duration_ns"] if dec["duration_ns"] > 0 else end_ns
        frame = Frame(
            dec["payload"], start_ns, frame_end,
            dec["frame_ok"], dec["stuff_ok"], dec["check_ok"], dec["chip_ok"], dec["rate_ok"],
        )
        self.frames.append(frame)
        if report is not None:
            _report_frame(report, frame)
        return frame

    async def _receive_clocked(self, end_wait, rising, report):
        clk = self.pins["clk"]
        data = self.pins["data"]
        t_bit = 1e9 / self.spec["rate_bps"]
        t_clk = clk_period_ns(self.spec)
        is_pulse = self.spec["line_code"]["kind"] in PULSE_CODES
        gap_ns = max(1.8 * t_clk, 20.0)
        edge = clk.rising if rising else clk.falling

        left = end_wait - get_sim_time("ns")
        if left <= 0:
            raise TimeoutError("no clock edge")
        if is_pulse:
            while data.read() == self.idle_lvl and clk.read() == 0:
                left = end_wait - get_sim_time("ns")
                if left <= 0:
                    raise TimeoutError("no activity")
                await First(edge(), data.change(), delay(left))
        else:
            res = await First(edge(), delay(left))
            if not isinstance(res, type(edge())):
                raise TimeoutError("no clock edge")

        first_ev = get_sim_time("ns")
        d0 = data.read()
        clk_samples = [] if is_pulse else [(first_ev, d0)]
        transitions = [(first_ev, d0)]
        last_d = d0
        last_ev = first_ev
        last_clk_lvl = clk.read()

        while True:
            await First(clk.change(), data.change(), delay(gap_ns))
            now = get_sim_time("ns")
            d = data.read()
            c_lvl = clk.read()
            changed = False
            if d != last_d:
                transitions.append((now, d))
                last_d = d
                last_ev = now
                changed = True
            if c_lvl != last_clk_lvl:
                last_clk_lvl = c_lvl
                last_ev = now
                changed = True
                if c_lvl == (1 if rising else 0):
                    clk_samples.append((now, d))
            if not changed and now - last_ev >= gap_ns - 0.05:
                if transitions[-1][1] != self.idle_lvl:
                    transitions.append((now, self.idle_lvl))
                break

        dec = decode_waveform(self.spec, transitions, clk_samples=clk_samples)
        s_est = dec["s_est"]
        start_ns = (first_ev - 0.5 * t_clk * s_est) if not is_pulse else first_ev
        end_ns = max(last_ev, start_ns + dec["duration_ns"]) if dec["duration_ns"] > 0 else last_ev
        frame = Frame(
            dec["payload"], start_ns, end_ns,
            dec["frame_ok"], dec["stuff_ok"], dec["check_ok"], dec["chip_ok"], dec["rate_ok"],
        )
        self.frames.append(frame)
        if report is not None:
            _report_frame(report, frame)
        return frame

    async def _receive_unclocked(self, end_wait, report):
        if self.wkind == "diff":
            trig = lambda: First(self.pins["dp"].change(), self.pins["dn"].change())
        else:
            trig = lambda: self.pins["data"].change()

        # Wait for first departure from idle
        while True:
            lvl, fault = self._read_data()
            if lvl != self.idle_lvl:
                break
            left = end_wait - get_sim_time("ns")
            if left <= 0:
                raise TimeoutError("line stayed idle")
            await First(trig(), delay(left))
            if self.wkind == "diff":
                await delay(0.001)

        start_ns = get_sim_time("ns") - (0.001 if self.wkind == "diff" else 0.0)
        lvl, diff_fault = self._read_data()
        transitions = [(start_ns, lvl)]
        gap_ns = self._idle_gap_ns()
        lmode = self.spec["frame"]["length_mode"]
        t_bit = 1e9 / self.spec["rate_bps"]
        jitter = self.spec["clock"]["jitter_ns"]
        # For fixed/in_frame/illegal_symbol, probe early after a short pause so a
        # quick cmd_resp answer is not merged into the command frame.
        base_probe = 1.5 * t_bit if self.spec["line_code"]["kind"] == "pdm" else 2.0 * t_bit
        probe_ns = min(gap_ns, base_probe) if lmode != "end_of_signal" else gap_ns

        while True:
            prev_t = transitions[-1][0]
            await First(trig(), delay(probe_ns))
            now = get_sim_time("ns")
            if self.wkind == "diff":
                await delay(0.001)
            lvl, fault = self._read_data()
            if fault:
                diff_fault = True
            if lvl != transitions[-1][1]:
                transitions.append((now, lvl))
                continue
            if now - prev_t >= probe_ns - 0.05:
                if probe_ns < gap_ns:
                    done_enough = False
                    dec_try = None
                    need_ns = 0.0
                    if transitions[-1][1] == self.idle_lvl:
                        dec_try = decode_waveform(self.spec, transitions)
                        need_ns = dec_try["duration_ns"] + 2.0 * jitter + 0.25 * t_bit
                        done_enough = dec_try["frame_ok"] and (
                            lmode == "illegal_symbol" or (now - start_ns) >= need_ns
                        )
                    if done_enough:
                        break
                    # Wait until either the expected frame end (using observed clock) or remaining gap_ns
                    rem = gap_ns - (now - prev_t)
                    if dec_try is not None and dec_try["frame_ok"] and lmode != "illegal_symbol":
                        to_end = need_ns - (now - start_ns)
                        if 0.0 < to_end < rem:
                            await First(trig(), delay(to_end))
                            now_e = get_sim_time("ns")
                            if self.wkind == "diff":
                                await delay(0.001)
                            lvl_e, fault_e = self._read_data()
                            if fault_e:
                                diff_fault = True
                            if lvl_e != transitions[-1][1]:
                                transitions.append((now_e, lvl_e))
                                continue
                            break
                    await First(trig(), delay(rem))
                    now2 = get_sim_time("ns")
                    if self.wkind == "diff":
                        await delay(0.001)
                    lvl2, fault2 = self._read_data()
                    if fault2:
                        diff_fault = True
                    if lvl2 != transitions[-1][1]:
                        transitions.append((now2, lvl2))
                        continue
                    if transitions[-1][1] != self.idle_lvl:
                        transitions.append((now2, self.idle_lvl))
                    break
                else:
                    if transitions[-1][1] != self.idle_lvl:
                        transitions.append((now, self.idle_lvl))
                    break

        dec = decode_waveform(self.spec, transitions)
        end_ns = max(transitions[-1][0], start_ns + dec["duration_ns"]) if dec["duration_ns"] > 0 else transitions[-1][0]
        frame = Frame(
            dec["payload"], start_ns, end_ns,
            dec["frame_ok"], dec["stuff_ok"], dec["check_ok"], dec["chip_ok"], dec["rate_ok"],
        )
        self.frames.append(frame)
        if report is not None:
            if diff_fault:
                report.add("DIFF", "differential pair had equal levels")
            _report_frame(report, frame)
        return frame


def _report_frame(report, frame):
    if not frame.chip_ok:
        report.add("CHIP", "illegal line-code symbol or pulse")
    if not frame.rate_ok:
        report.add("RATE", "signaling rate outside tolerance")
    if not frame.frame_ok:
        report.add("FRAME", "missing start pattern or bad frame length")
    if not frame.stuff_ok:
        report.add("STUFF", "bit-stuffing violation")
    if not frame.check_ok:
        report.add("CHECK", "CRC or parity mismatch")


class Checker:
    """Listens passively on bench pins and reports every broken rule, gap, and response time."""

    def __init__(self, spec, pins, report):
        self.spec = spec
        self.pins = pins
        self.report = report
        self.rx = Receiver(spec, pins, role="passive")
        self.frames = self.rx.frames

    async def run(self):
        conv = self.spec["conversation"]
        max_resp = conv.get("response_max_ns")
        min_resp = conv.get("response_min_ns", 0.0)
        t_bit = 1e9 / self.spec["rate_bps"]
        ppm = self.spec["clock"]["ppm"]
        jitter = self.spec["clock"]["jitter_ns"]
        min_gap_bits = self.spec["frame"].get("min_gap_bits", 0)
        min_gap_ns = min_gap_bits * t_bit / (1.0 + ppm * 1e-6) - 2.0 * jitter - 1.0
        expect_resp = False
        last_cmd_ok = True
        last_end = None
        while True:
            try:
                frame = await self.rx.receive_frame(timeout_ns=1e12, report=self.report)
            except TimeoutError:
                return
            cmd_ok = frame.frame_ok and frame.stuff_ok and frame.check_ok and frame.chip_ok
            if conv["mode"] == "cmd_resp":
                if expect_resp and last_end is not None:
                    gap = frame.start_ns - last_end
                    if not last_cmd_ok and gap > max_resp:
                        # Unanswered broken command timed out: treat this frame as a new command.
                        if min_gap_bits and gap < min_gap_ns:
                            self.report.add("GAP", f"inter-frame gap {gap:.1f} ns below {min_gap_bits} bits")
                        expect_resp = True
                        last_cmd_ok = cmd_ok
                        last_end = frame.end_ns
                        continue
                    if gap > max_resp:
                        self.report.add("RESP", f"answer started after {gap:.1f} ns, limit {max_resp:.1f} ns")
                    elif min_resp and gap < min_resp / (1.0 + ppm * 1e-6) - 2.0 * jitter - 1.0:
                        self.report.add("RESP", f"answer started after {gap:.1f} ns, min {min_resp:.1f} ns")
                    expect_resp = False
                    last_end = frame.end_ns
                else:
                    if last_end is not None and min_gap_bits:
                        gap = frame.start_ns - last_end
                        if gap < min_gap_ns:
                            self.report.add("GAP", f"inter-frame gap {gap:.1f} ns below {min_gap_bits} bits")
                    expect_resp = True
                    last_cmd_ok = cmd_ok
                    last_end = frame.end_ns
            else:
                if last_end is not None and min_gap_bits:
                    gap = frame.start_ns - last_end
                    if gap < min_gap_ns:
                        self.report.add("GAP", f"inter-frame gap {gap:.1f} ns below {min_gap_bits} bits")
                last_end = frame.end_ns
