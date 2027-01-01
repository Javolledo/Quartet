"""Independent, slow decoder driven solely by the plain-English text of spec.md.

Does not import engine.py or draw.py. Parses spec.md text, decodes the raw wire
transitions from vectors.json, verifies CRC/parity, and returns payload bytes.
"""
import re


def parse_spec_text(text):
    """Parse all protocol rules from the English text of spec.md."""
    p = {}

    # Wires
    m_w = re.search(r"- \*\*Wires\*\*: (.+?)\.\n", text)
    wline = m_w.group(1)
    if "device always drives CLK" in wline or "device drives CLK" in wline:
        p["wire"] = "clk_dev"
        p["hold_ns"] = float(re.search(r">= ([0-9.]+) ns hold", wline).group(1))
        p["setup_ns"] = float(re.search(r">= ([0-9.]+) ns setup", wline).group(1))
    elif "host always drives CLK" in wline or "host drives CLK" in wline:
        p["wire"] = "clk_chip"
        p["data_delay_ns"] = float(re.search(r"updates DATA ([0-9.]+) ns", wline).group(1))
    elif "differential pair" in wline:
        p["wire"] = "diff"
    elif "open-drain" in wline:
        p["wire"] = "open_drain"
    else:
        p["wire"] = "single"
    if p["wire"] in ("clk_dev", "clk_chip"):
        p["idle"] = int(re.search(r"idle DATA ([01])", wline).group(1))
    else:
        p["idle"] = int(re.search(r"idle ([01])", wline).group(1))
    m_edge = re.search(r"sample on (rising|falling) CLK edge", wline)
    p["clk_edge"] = m_edge.group(1) if m_edge else None

    # Line code
    m_lc = re.search(r"- \*\*Line code\*\*: (.+?)\.\n", text)
    lcline = m_lc.group(1)
    if lcline.startswith("NRZ ("):
        p["lc"] = ("nrz",)
    elif lcline.startswith("NRZI on ones"):
        p["lc"] = ("nrzi_1",)
    elif lcline.startswith("NRZI on zeros"):
        p["lc"] = ("nrzi_0",)
    elif lcline.startswith("Manchester 0->01"):
        p["lc"] = ("manchester_01",)
    elif lcline.startswith("Manchester 0->10"):
        p["lc"] = ("manchester_10",)
    elif lcline.startswith("biphase mark"):
        p["lc"] = ("biphase_mark",)
    elif lcline.startswith("biphase space"):
        p["lc"] = ("biphase_space",)
    elif lcline.startswith("return-to-zero"):
        duty = int(re.search(r"duty (\d+)%", lcline).group(1))
        p["lc"] = ("rz", duty)
    elif lcline.startswith("pulse-width"):
        m = re.search(r"width (\d+)% for 0 and (\d+)% for 1", lcline)
        p["lc"] = ("pwm", int(m.group(1)), int(m.group(2)))
    elif lcline.startswith("pulse-distance"):
        p["lc"] = ("pdm",)
    elif lcline.startswith("4-PPM"):
        p["lc"] = ("ppm4",)
    elif lcline.startswith("state machine"):
        c = int(re.search(r"(\d+) chips/bit", lcline).group(1))
        table = {}
        for sm in re.finditer(r"S(\d+): 0->([01]+)\(S(\d+)\) 1->([01]+)\(S(\d+)\)", lcline):
            s = int(sm.group(1))
            table[s] = (
                ([int(x) for x in sm.group(2)], int(sm.group(3))),
                ([int(x) for x in sm.group(4)], int(sm.group(5))),
            )
        p["lc"] = ("invented", c, table)
    else:
        raise ValueError(f"Unrecognized line code: {lcline}")

    # Bit rate
    p["rate_bps"] = int(re.search(r"- \*\*Bit rate\*\*: (\d+) bit/s", text).group(1))

    # Scrambling
    m_sc = re.search(r"- \*\*Scrambling\*\*: (.+?)\.\n", text)
    scline = m_sc.group(1)
    if scline == "none":
        p["taps"] = []
    else:
        p["taps"] = [int(x) for x in re.search(r"taps ([0-9,]+)", scline).group(1).split(",")]

    # Bit stuffing
    m_st = re.search(r"- \*\*Bit stuffing\*\*: (.+?)\s*\(", text)
    stline = m_st.group(1)
    if stline == "none":
        p["stuff"] = ("none", 0)
    elif "equal bits" in stline:
        p["stuff"] = ("equal", int(re.search(r"after (\d+) equal", stline).group(1)))
    else:
        p["stuff"] = ("ones", int(re.search(r"after (\d+) consecutive ones", stline).group(1)))

    # Frame
    m_fr = re.search(r"- \*\*Frame\*\*: (.+?)\.\n", text)
    frline = m_fr.group(1)
    p["preamble"] = [int(x) for x in re.search(r"preamble `([01]+)`", frline).group(1)]
    p["start"] = [int(x) for x in re.search(r"start `([01]+)`", frline).group(1)]
    p["msb"] = re.search(r"byte order (msb_first|lsb_first)", frline).group(1) == "msb_first"
    p["min_gap_bits"] = int(re.search(r"min gap (\d+) bit times", frline).group(1))
    if "length fixed " in frline:
        p["lmode"] = ("fixed", int(re.search(r"length fixed (\d+) bytes", frline).group(1)))
    elif "1-byte length field" in frline:
        p["lmode"] = ("in_frame",)
    elif "end-of-signal" in frline:
        p["lmode"] = ("end_of_signal", "1-chip active" in frline)
    elif "illegal line-code symbol" in frline:
        p["lmode"] = ("illegal_symbol",)
    else:
        raise ValueError(f"Unrecognized frame length: {frline}")

    # Check
    m_ck = re.search(r"- \*\*Check\*\*: (.+?)\s*\(over ", text)
    ckline = m_ck.group(1)
    if ckline == "none":
        p["check"] = ("none",)
    elif "parity" in ckline:
        p["check"] = ("parity", "odd" in ckline)
    else:
        mc = re.search(
            r"CRC-(\d+) \(poly 0x([0-9A-Fa-f]+), init 0x([0-9A-Fa-f]+), final invert (yes|no), sent (msb_first|lsb_first)\)",
            ckline,
        )
        p["check"] = (
            "crc",
            int(mc.group(1)),
            int(mc.group(2), 16),
            int(mc.group(3), 16),
            mc.group(4) == "yes",
            mc.group(5) == "lsb_first",
        )
    return p


def _extract_data_transitions(p, transitions):
    """Return [(t_ns, data_level)] and optional clocked samples [(t_ns, data_level)]."""
    wire = p["wire"]
    if wire in ("clk_dev", "clk_chip"):
        data_tr = []
        samples = []
        target = 1 if p["clk_edge"] == "rising" else 0
        prev_c = 0
        for row in transitions:
            t, d, c = row[0], row[1], row[2]
            if not data_tr or data_tr[-1][1] != d:
                data_tr.append((t, d))
            if c == target and prev_c != target:
                samples.append((t, d))
            prev_c = c
        return data_tr, samples
    if wire == "diff":
        tr = []
        for t, dp, dn in transitions:
            if dp == dn:
                raise ValueError("Differential pair fault")
            if not tr or tr[-1][1] != dp:
                tr.append((t, dp))
        return tr, None
    return [(t, d) for t, d in transitions], None


def _decode_line(p, data_tr, clk_samples):
    """Decode wire transitions to (raw_bits, saw_illegal)."""
    t_bit = 1e9 / p["rate_bps"]
    idle = p["idle"]
    active = 1 - idle
    kind = p["lc"][0]
    clocked = p["wire"] in ("clk_dev", "clk_chip")
    lmode = p["lmode"][0]

    chip_codes = ("nrz", "nrzi_1", "nrzi_0", "manchester_01", "manchester_10", "biphase_mark", "biphase_space", "invented")
    if kind in chip_codes:
        c = 1 if kind in ("nrz", "nrzi_1", "nrzi_0") else (2 if kind != "invented" else p["lc"][1])
        t_chip = t_bit / c
        if clocked:
            chips = [d for _, d in clk_samples]
        else:
            chips = []
            for i in range(len(data_tr) - 1):
                dt = data_tr[i + 1][0] - data_tr[i][0]
                chips.extend([data_tr[i][1]] * max(1, round(dt / t_chip)))
            if lmode == "end_of_signal" and p["lmode"][1] and chips:
                chips.pop()
            elif lmode == "illegal_symbol":
                chips.extend([idle] * c)
            elif lmode in ("fixed", "in_frame"):
                chips.extend([idle] * 4096)
        return _chips_to_bits(p, chips)

    # Pulse-based codes
    pulses = []
    start = None
    for t, lvl in data_tr:
        if lvl == active and start is None:
            start = t
        elif lvl != active and start is not None:
            pulses.append((start, t))
            start = None

    saw_illegal = False
    bits = []
    if kind == "rz":
        d = p["lc"][1] / 100.0
        t0 = pulses[0][0]
        cur = 0
        for ps, pe in pulses:
            pos = round((ps - t0) / t_bit)
            while cur < pos:
                bits.append(0)
                cur += 1
            if (pe - ps) / t_bit > d + 0.5 * (1.0 - d):
                saw_illegal = True
                break
            bits.append(1)
            cur += 1
        if lmode == "end_of_signal" and p["lmode"][1] and bits:
            bits.pop()
        elif clocked and clk_samples and not saw_illegal:
            while len(bits) < len(clk_samples):
                bits.append(0)
        elif lmode in ("fixed", "in_frame"):
            bits.extend([0] * 1200)
    elif kind == "pwm":
        w0, w1 = p["lc"][1] / 100.0, p["lc"][2] / 100.0
        mid = 0.5 * (w0 + w1)
        ill_thr = w1 + 0.5 * (1.0 - w1)
        for ps, pe in pulses:
            w = (pe - ps) / t_bit
            if w > ill_thr:
                saw_illegal = True
                break
            bits.append(1 if w >= mid else 0)
    elif kind == "pdm":
        p_w = t_bit / 3.0
        g_mid = 2.0 * t_bit / 3.0
        for i, (ps, pe) in enumerate(pulses):
            if pe - ps > 2.0 * p_w:
                saw_illegal = True
                break
            if i + 1 < len(pulses):
                bits.append(1 if (pulses[i + 1][0] - pe) >= g_mid else 0)
    elif kind == "ppm4":
        slot = 0.5 * t_bit
        t0 = pulses[0][0]
        runs = [(round((ps - t0) / slot), max(1, round((pe - ps) / slot))) for ps, pe in pulses]
        n_syms = (max(s + n for s, n in runs) + 3) // 4
        occ = [[0, 0, 0, 0] for _ in range(n_syms)]
        for s, n in runs:
            for k in range(s, s + n):
                if k // 4 < n_syms:
                    occ[k // 4][k % 4] = 1
        for sym in occ:
            if sum(sym) != 1:
                saw_illegal = True
                break
            v = sym.index(1)
            bits.extend([(v >> 1) & 1, v & 1])
    return bits, saw_illegal


def _chips_to_bits(p, chips):
    kind = p["lc"][0]
    idle = p["idle"]
    bits = []
    if kind == "nrz":
        return list(chips), False
    if kind in ("nrzi_1", "nrzi_0"):
        prev = idle
        for ch in chips:
            tog = ch != prev
            bits.append(1 if (tog if kind == "nrzi_1" else not tog) else 0)
            prev = ch
        return bits, False
    if kind in ("manchester_01", "manchester_10"):
        z = (0, 1) if kind == "manchester_01" else (1, 0)
        for i in range(0, len(chips) - 1, 2):
            pair = (chips[i], chips[i + 1])
            if pair == z:
                bits.append(0)
            elif pair == (1 - z[0], 1 - z[1]):
                bits.append(1)
            else:
                return bits, True
        return bits, False
    if kind in ("biphase_mark", "biphase_space"):
        prev = idle
        for i in range(0, len(chips) - 1, 2):
            c0, c1 = chips[i], chips[i + 1]
            if c0 == prev:
                return bits, True
            mid = c1 != c0
            bits.append(1 if (mid if kind == "biphase_mark" else not mid) else 0)
            prev = c1
        return bits, False
    # invented
    _, c, table = p["lc"]
    st = 0
    for i in range(0, len(chips) - c + 1, c):
        w = chips[i:i + c]
        (o0, n0), (o1, n1) = table[st]
        if w == o0:
            bits.append(0)
            st = n0
        elif w == o1:
            bits.append(1)
            st = n1
        else:
            return bits, True
    return bits, False


def _destuff(bits, mode, n, limit=None):
    if mode == "none":
        return bits[:limit] if limit is not None else list(bits)
    out = []
    rv, rl = None, 0
    i = 0
    while i < len(bits) and (limit is None or len(out) < limit):
        b = bits[i]
        i += 1
        out.append(b)
        if mode == "equal":
            rl = rl + 1 if b == rv else 1
            rv = b
            if rl == n:
                if i >= len(bits):
                    break
                rv, rl = bits[i], 1
                i += 1
        else:
            if b == 1:
                rl += 1
                if rl == n:
                    if i >= len(bits):
                        break
                    i += 1
                    rl = 0
            else:
                rl = 0
    return out


def _descramble(bits, taps):
    if not taps:
        return list(bits)
    reg = [0] * max(taps)
    out = []
    for y in bits:
        x = y
        for t in taps:
            x ^= reg[t - 1]
        out.append(x)
        reg = [y] + reg[:-1]
    return out


def _to_bytes(bits, msb):
    out = bytearray()
    order = range(7, -1, -1) if msb else range(8)
    for pos in range(0, len(bits), 8):
        v = 0
        for j, sh in enumerate(order):
            v |= bits[pos + j] << sh
        out.append(v)
    return bytes(out)


def _check_ok(chk, data_bits, rx_chk):
    if chk[0] == "none":
        return True
    if chk[0] == "parity":
        exp = (sum(data_bits) & 1) ^ (1 if chk[1] else 0)
        return rx_chk == [exp]
    _, width, poly, init, inv, lsb = chk
    mask = (1 << width) - 1
    reg = init & mask
    for b in data_bits:
        fb = ((reg >> (width - 1)) ^ b) & 1
        reg = ((reg << 1) & mask) ^ (poly if fb else 0)
    if inv:
        reg ^= mask
    order = range(width) if lsb else range(width - 1, -1, -1)
    return rx_chk == [(reg >> i) & 1 for i in order]


def decode_vector_frame(spec_text, transitions):
    """Decode one frame's transitions using only spec_text. Returns payload bytes."""
    p = parse_spec_text(spec_text)
    data_tr, clk_samples = _extract_data_transitions(p, transitions)
    raw_bits, saw_illegal = _decode_line(p, data_tr, clk_samples)

    start = p["start"]
    idx = -1
    for i in range(1, len(raw_bits) - len(start) + 1):
        if raw_bits[i:i + len(start)] == start:
            idx = i + len(start)
            break
    if idx < 0:
        raise ValueError("Start pattern not found")
    body = raw_bits[idx:]
    smode, sn = p["stuff"]
    chk = p["check"]
    clen = 0 if chk[0] == "none" else (1 if chk[0] == "parity" else chk[1])
    lmode = p["lmode"][0]

    if lmode == "fixed":
        need = p["lmode"][1] * 8 + clen
        plain = _descramble(_destuff(body, smode, sn, need), p["taps"])
        data_bits, rx_chk = (plain[:-clen], plain[-clen:]) if clen else (plain, [])
        assert _check_ok(chk, data_bits, rx_chk), "Check failed"
        return _to_bytes(data_bits, p["msb"])

    if lmode == "in_frame":
        len_bits = _descramble(_destuff(body, smode, sn, 8), p["taps"])
        plen = _to_bytes(len_bits, p["msb"])[0]
        need = 8 + plen * 8 + clen
        plain = _descramble(_destuff(body, smode, sn, need), p["taps"])
        data_bits, rx_chk = (plain[:-clen], plain[-clen:]) if clen else (plain, [])
        assert _check_ok(chk, data_bits, rx_chk), "Check failed"
        return _to_bytes(data_bits[8:], p["msb"])

    if lmode == "illegal_symbol" and not saw_illegal:
        raise ValueError("Expected illegal symbol terminator")
    cands = [body, body[:-1]] if p["lc"][0] == "ppm4" and body else [body]
    for cand in cands:
        un = _destuff(cand, smode, sn)
        if len(un) < 8 + clen or (len(un) - clen) % 8 != 0:
            continue
        plain = _descramble(un, p["taps"])
        data_bits, rx_chk = (plain[:-clen], plain[-clen:]) if clen else (plain, [])
        if _check_ok(chk, data_bits, rx_chk):
            return _to_bytes(data_bits, p["msb"])
    raise ValueError("Variable-length frame decode failed")
