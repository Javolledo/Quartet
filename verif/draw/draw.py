#!/usr/bin/env python3
"""Deterministic generator of random serial protocols from a seed.

Usage:
    python3 draw.py SEED N [OUT_DIR]

Uses SHA-256 counter mode and fixed-precision Decimal arithmetic so the same
seed produces byte-identical output on any machine with Python 3.11+.
"""
from argparse import ArgumentParser
from decimal import Context
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from engine import (  # noqa: E402
    CLOCKED_WIRES,
    ONE_CHIP_CODES,
    chips_per_bit,
    has_unbounded_idle_run,
    idle_gap_bits,
    min_level_ns,
    waveform_events,
)

MIN_LEVEL_NS = 75.0  # 4.5 clocks at 60 MHz
DEC = Context(prec=40)
NAMED_CODES = (
    "nrz", "nrzi_1", "nrzi_0",
    "manchester_01", "manchester_10",
    "biphase_mark", "biphase_space",
    "rz", "pwm", "pdm", "ppm4",
)
WIRE_KINDS = ("single", "clk_dev", "clk_chip", "diff", "open_drain")
STUFF_MODES = ("none", "equal", "ones")
LENGTH_MODES = ("fixed", "in_frame", "end_of_signal", "illegal_symbol")
CHECK_KINDS = ("none", "parity", "crc", "crc")  # 25% none, 25% parity, 50% crc
CONV_MODES = ("only_listen", "only_speak", "cmd_resp")


class Rng:
    """Platform-independent PRNG using SHA-256 in counter mode."""

    def __init__(self, seed):
        self._key = hashlib.sha256(str(seed).encode("utf-8")).digest()
        self._counter = 0
        self._buf = b""

    def _next_u64(self):
        if len(self._buf) < 8:
            block = hashlib.sha256(self._key + self._counter.to_bytes(8, "big")).digest()
            self._counter += 1
            self._buf += block
        val = int.from_bytes(self._buf[:8], "big")
        self._buf = self._buf[8:]
        return val

    def randbelow(self, n):
        assert n > 0
        limit = (1 << 64) - ((1 << 64) % n)
        while True:
            x = self._next_u64()
            if x < limit:
                return x % n

    def randint(self, a, b):
        return a + self.randbelow(b - a + 1)

    def choice(self, seq):
        return seq[self.randbelow(len(seq))]

    def log_uniform_int(self, lo, hi):
        """Log-uniform integer in [lo, hi] using exact Decimal arithmetic."""
        if lo >= hi:
            return lo
        u = DEC.divide(DEC.create_decimal(self.randbelow(1 << 53)), DEC.create_decimal(1 << 53))
        d_lo = DEC.ln(DEC.create_decimal(lo))
        d_hi = DEC.ln(DEC.create_decimal(hi))
        val = DEC.exp(DEC.add(d_lo, DEC.multiply(u, DEC.subtract(d_hi, d_lo))))
        return max(lo, min(hi, int(val.to_integral_value())))

    def randbytes(self, n):
        return bytes(self.randbelow(256) for _ in range(n))


def _draw_invented_code(rng, idle):
    """Draw a 2..4 state, 2..4 chip/bit Mealy machine that is always decodable."""
    n_states = rng.randint(2, 4)
    c = rng.randint(2, 4)
    all_words = [[(v >> (c - 1 - i)) & 1 for i in range(c)] for v in range(1 << c)]
    active = 1 - idle
    while True:
        table = []
        for _ in range(n_states):
            i0 = rng.randbelow(len(all_words))
            i1 = rng.randbelow(len(all_words) - 1)
            if i1 >= i0:
                i1 += 1
            table.append([
                {"out": list(all_words[i0]), "next": rng.randbelow(n_states)},
                {"out": list(all_words[i1]), "next": rng.randbelow(n_states)},
            ])
        # Ensure all states are reachable from state 0
        seen = {0}
        stack = [0]
        while stack:
            s = stack.pop()
            for b in (0, 1):
                nxt = table[s][b]["next"]
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        if len(seen) != n_states:
            continue
        # Ensure state 0 has at least one output starting with active (clean frame start)
        if table[0][0]["out"][0] != active and table[0][1]["out"][0] != active:
            continue
        # Ensure at least two states have distinct output pairs
        pairs = {(tuple(row[0]["out"]), tuple(row[1]["out"])) for row in table}
        if len(pairs) < 2:
            continue
        return {"kind": "invented", "states": n_states, "chips": c, "table": table}


def _preamble_bits(rng, lc, idle):
    length = rng.randint(4, 16)
    kind = lc["kind"]
    active = 1 - idle
    if kind == "ppm4":
        length = max(4, length & ~1)
        # Start with 00 (slot 0 active) so the frame begins with an edge at t=0.
        return [0, 0, 1, 0] * (length // 4) + ([0, 0] if length % 4 else [])
    if kind == "nrz":
        first = active
    elif kind == "nrzi_1":
        first = 1
    elif kind == "nrzi_0":
        first = 0
    elif kind == "manchester_01":
        first = 1 if idle == 0 else 0
    elif kind == "manchester_10":
        first = 0 if idle == 0 else 1
    elif kind == "rz":
        first = 1
    elif kind == "invented":
        first = 0 if lc["table"][0][0]["out"][0] == active else 1
    else:
        first = 1
    return [(first + i) & 1 for i in range(length)]


def _start_bits(rng, preamble):
    length = rng.randint(8, 16)
    while True:
        bits = [rng.randbelow(2) for _ in range(length)]
        if sum(bits) in (0, length):
            continue
        # Make sure the start pattern does not appear inside preamble + start[:-1]
        hay = preamble + bits[:-1]
        found = any(hay[i:i + length] == bits for i in range(1, len(hay) - length + 1))
        if not found:
            return bits


def _max_clock_ppm(wires, lc, stuffing, fixed_len, length_mode):
    if wires["kind"] in CLOCKED_WIRES:
        return 20_000
    kind = lc["kind"]
    if kind in ("manchester_01", "manchester_10", "biphase_mark", "biphase_space", "pwm", "pdm", "ppm4"):
        return 20_000
    c = lc["chips"] if kind == "invented" else 1
    if stuffing["mode"] == "equal":
        max_run = (stuffing["n"] + 1) * c
    else:
        max_bytes = fixed_len if length_mode == "fixed" else 64
        max_run = min(600, (max_bytes * 8 + 40) * c)
    return max(50, min(20_000, int(250_000 // max_run)))


def redraw_reason(spec):
    """Return None if feasible for a synchronous 60 MHz chip, else short reason key."""
    if min_level_ns(spec) < MIN_LEVEL_NS:
        return "too_fast_60mhz"
    if spec["frame"]["length_mode"] == "illegal_symbol" and spec["line_code"]["kind"] in ONE_CHIP_CODES:
        return "no_illegal_symbol"
    if spec["frame"]["length_mode"] == "end_of_signal" and has_unbounded_idle_run(spec):
        return "unbounded_idle_eos"
    if (
        spec["conversation"]["mode"] == "cmd_resp"
        and spec["frame"]["length_mode"] == "end_of_signal"
    ):
        t_bit = 1e9 / spec["rate_bps"]
        if spec["conversation"]["response_max_ns"] < (idle_gap_bits(spec) + 1.0) * t_bit:
            return "resp_before_eos"
    return None


def draw_one_candidate(rng):
    """Draw every property independently."""
    wkind = rng.choice(WIRE_KINDS)
    idle = 1 if wkind == "open_drain" else rng.randbelow(2)
    wires = {"kind": wkind, "idle": idle}
    if wkind in CLOCKED_WIRES:
        wires["clk_edge"] = rng.choice(("rising", "falling"))
    if wkind == "open_drain":
        wires["rise_ns"] = rng.choice((5, 10, 15))

    if rng.randbelow(3) == 0:
        lc = _draw_invented_code(rng, idle)
    else:
        lkind = rng.choice(NAMED_CODES)
        lc = {"kind": lkind}
        if lkind == "rz":
            lc["duty_pct"] = rng.choice((25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75))
        elif lkind == "pwm":
            lc["w0_pct"] = rng.choice((25, 30, 35))
            lc["w1_pct"] = rng.choice((65, 70, 75))

    rate_bps = rng.log_uniform_int(10_000, 10_000_000)

    smode = rng.choice(STUFF_MODES)
    stuffing = {"mode": smode, "n": rng.randint(3, 7) if smode != "none" else 0}

    if rng.randbelow(2) == 0:
        scrambling = {"mode": "none", "taps": []}
    else:
        deg = rng.randint(3, 9)
        inner = [t for t in range(1, deg) if rng.randbelow(2)]
        if not inner:
            inner = [rng.randint(1, deg - 1)]
        scrambling = {"mode": "lfsr", "taps": sorted(inner + [deg])}

    preamble = _preamble_bits(rng, lc, idle)
    start = _start_bits(rng, preamble)
    bit_order = rng.choice(("msb_first", "lsb_first"))
    lmode = rng.choice(LENGTH_MODES)
    fixed_len = rng.randint(1, 64) if lmode == "fixed" else None
    frame = {
        "preamble_bits": preamble,
        "start_bits": start,
        "bit_order": bit_order,
        "length_mode": lmode,
        "fixed_length": fixed_len,
    }

    ckind = rng.choice(CHECK_KINDS)
    if ckind == "none":
        check = {"kind": "none"}
    elif ckind == "parity":
        check = {"kind": "parity", "odd": bool(rng.randbelow(2))}
    else:
        width = rng.randint(4, 32)
        poly = (rng.randbelow(1 << (width - 1)) << 1) | 1
        init = rng.randbelow(1 << width)
        check = {
            "kind": "crc",
            "width": width,
            "poly": poly,
            "init": init,
            "final_invert": bool(rng.randbelow(2)),
            "bit_order": rng.choice(("msb_first", "lsb_first")),
        }

    cmode = rng.choice(CONV_MODES)
    t_bit = 1e9 / rate_bps
    conv = {"mode": cmode}
    if cmode == "cmd_resp":
        lo_ns = max(1, int(round(3.0 * t_bit)))
        hi_ns = max(lo_ns, 1_000_000)
        conv["response_max_ns"] = rng.log_uniform_int(lo_ns, hi_ns)

    spec = {
        "wires": wires,
        "line_code": lc,
        "rate_bps": rate_bps,
        "clock": {},
        "stuffing": stuffing,
        "scrambling": scrambling,
        "frame": frame,
        "check": check,
        "conversation": conv,
    }

    max_ppm = _max_clock_ppm(wires, lc, stuffing, fixed_len or 64, lmode)
    ppm = rng.log_uniform_int(50, max_ppm)
    ml = min_level_ns(spec)
    jitter_pct = rng.randint(1, 4)
    jitter_ns = round(ml * jitter_pct / 100.0, 2)
    spec["clock"] = {"ppm": ppm, "jitter_ns": jitter_ns}
    return spec


def draw_protocols(seed, count):
    """Draw `count` feasible protocols, returning (specs, redraw_counts)."""
    rng = Rng(seed)
    specs = []
    redraws = {}
    while len(specs) < count:
        cand = draw_one_candidate(rng)
        reason = redraw_reason(cand)
        if reason is not None:
            redraws[reason] = redraws.get(reason, 0) + 1
            continue
        cand["id"] = len(specs)
        specs.append(cand)
    return specs, redraws


def _bits_str(bits):
    return "".join(str(b) for b in bits)


def render_spec_md(spec):
    """Render plain-English datasheet (<= 250 words), completely self-contained."""
    w = spec["wires"]
    lc = spec["line_code"]
    st = spec["stuffing"]
    sc = spec["scrambling"]
    fr = spec["frame"]
    ck = spec["check"]
    cv = spec["conversation"]
    clk = spec["clock"]

    w_desc = {
        "single": f"one push-pull data wire (DATA), idle {w['idle']}",
        "clk_dev": f"two wires (DATA, CLK); device drives CLK, idle DATA {w['idle']}, sample on {w.get('clk_edge')} CLK edge",
        "clk_chip": f"two wires (DATA, CLK); host drives CLK, idle DATA {w['idle']}, sample on {w.get('clk_edge')} CLK edge",
        "diff": f"differential pair (D+, D-), logic 1 is (1,0), logic 0 is (0,1), idle {w['idle']}",
        "open_drain": f"one bidirectional open-drain wire (DATA) with pull-up, idle 1, rise time {w.get('rise_ns')} ns",
    }[w["kind"]]

    active = 1 - w["idle"]
    lkind = lc["kind"]
    if lkind == "nrz":
        lc_desc = "NRZ (0->0, 1->1)"
    elif lkind == "nrzi_1":
        lc_desc = "NRZI on ones (1 toggles level, 0 holds)"
    elif lkind == "nrzi_0":
        lc_desc = "NRZI on zeros (0 toggles level, 1 holds)"
    elif lkind == "manchester_01":
        lc_desc = "Manchester 0->01, 1->10 (2 chips/bit)"
    elif lkind == "manchester_10":
        lc_desc = "Manchester 0->10, 1->01 (2 chips/bit)"
    elif lkind == "biphase_mark":
        lc_desc = "biphase mark (toggle at bit start; 1 toggles mid-bit, 0 holds)"
    elif lkind == "biphase_space":
        lc_desc = "biphase space (toggle at bit start; 0 toggles mid-bit, 1 holds)"
    elif lkind == "rz":
        lc_desc = f"return-to-zero, active {active}, duty {lc['duty_pct']}% for 1, idle for 0"
    elif lkind == "pwm":
        lc_desc = f"pulse-width, active {active}, width {lc['w0_pct']}% for 0 and {lc['w1_pct']}% for 1"
    elif lkind == "pdm":
        lc_desc = f"pulse-distance, active {active} pulse T/3, idle gap T/3 for 0 and T for 1, trailing T/3 pulse"
    elif lkind == "ppm4":
        lc_desc = f"4-PPM (2 bits/symbol, 4 slots of T/2, active {active} in slot 2*b0+b1; pad odd bit with 0)"
    else:
        rows = []
        for s, row in enumerate(lc["table"]):
            o0, n0 = _bits_str(row[0]["out"]), row[0]["next"]
            o1, n1 = _bits_str(row[1]["out"]), row[1]["next"]
            rows.append(f"S{s}: 0->{o0}(S{n0}) 1->{o1}(S{n1})")
        lc_desc = f"state machine ({lc['states']} states, {lc['chips']} chips/bit, start S0): " + "; ".join(rows)

    st_desc = "none" if st["mode"] == "none" else (
        f"insert opposite bit after {st['n']} equal bits" if st["mode"] == "equal"
        else f"insert 0 after {st['n']} consecutive ones"
    )
    sc_desc = "none" if sc["mode"] == "none" else (
        "self-synchronising LFSR (init 0), taps " + ",".join(str(t) for t in sc["taps"])
    )

    lmode = fr["length_mode"]
    if lmode == "fixed":
        len_desc = f"fixed {fr['fixed_length']} bytes"
    elif lmode == "in_frame":
        len_desc = "1-byte length field before payload (1 to 64 bytes)"
    elif lmode == "end_of_signal":
        gap = idle_gap_bits(spec)
        mark = "" if w["kind"] in CLOCKED_WIRES or lkind in ("pwm", "pdm", "ppm4") else f" after 1-chip active ({active}) end mark"
        len_desc = f"end-of-signal ({gap:g} bit times idle{mark}, 1 to 64 bytes)"
    else:
        len_desc = "terminated by an illegal line-code symbol (1 to 64 bytes)"

    if ck["kind"] == "none":
        ck_desc = "none"
    elif ck["kind"] == "parity":
        ck_desc = f"1-bit {'odd' if ck['odd'] else 'even'} parity"
    else:
        hex_w = (ck["width"] + 3) // 4
        inv = "yes" if ck["final_invert"] else "no"
        ck_desc = (
            f"CRC-{ck['width']} (poly 0x{ck['poly']:0{hex_w}X}, init 0x{ck['init']:0{hex_w}X}, "
            f"final invert {inv}, sent {ck['bit_order']})"
        )

    if cv["mode"] == "only_speak":
        cv_desc = "device transmits only"
    elif cv["mode"] == "only_listen":
        cv_desc = "device receives only"
    else:
        cv_desc = f"command and answer; reply must start within {cv['response_max_ns']} ns"

    lines = [
        f"# Protocol {spec['id']:03d}",
        "",
        f"- **Wires**: {w_desc}.",
        f"- **Line code**: {lc_desc}.",
        f"- **Bit rate**: {spec['rate_bps']} bit/s; clock tolerance +/-{clk['ppm']} ppm, jitter +/-{clk['jitter_ns']} ns.",
        f"- **Scrambling**: {sc_desc}.",
        f"- **Bit stuffing**: {st_desc} (applied after scrambling, to body and check only).",
        f"- **Frame**: preamble `{_bits_str(fr['preamble_bits'])}`, start `{_bits_str(fr['start_bits'])}`, "
        f"byte order {fr['bit_order']}, length {len_desc}.",
        f"- **Check**: {ck_desc} (over length field if present and payload, bit-serial MSB-shift CRC).",
        f"- **Conversation**: {cv_desc}.",
    ]
    return "\n".join(lines) + "\n"


def render_device_py(spec):
    """Short bench wrapper around the shared engine."""
    spec_json = json.dumps(spec, indent=2)
    return (
        '"""Bench device wrapper for a drawn protocol."""\n'
        "from pathlib import Path\n"
        "import sys\n\n"
        "ENGINE = Path('verif', 'draw', 'engine.py')           # any folder of the repository can hold this file\n"
        "ROOT = next(folder for folder in Path(__file__).resolve().parents if (folder / ENGINE).is_file())\n"
        "sys.path.insert(0, str((ROOT / ENGINE).parent))\n\n"
        "from engine import Checker, ErrorInjection, Receiver, Transmitter  # noqa: E402\n\n"
        f"SPEC = {spec_json}\n\n\n"
        "def transmitter(pins, timebase=None):\n"
        "    return Transmitter(SPEC, pins, timebase=timebase)\n\n\n"
        "def receiver(pins):\n"
        "    return Receiver(SPEC, pins)\n\n\n"
        "def checker(pins, report):\n"
        "    return Checker(SPEC, pins, report)\n"
    )


def generate_vectors(spec, seed, count=4):
    """Generate deterministic test vectors for one protocol."""
    rng = Rng(f"{seed}:vec:{spec['id']}")
    wkind = spec["wires"]["kind"]
    wires = ["DATA", "CLK"] if wkind in CLOCKED_WIRES else (["D+", "D-"] if wkind == "diff" else ["DATA"])
    frames = []
    for i in range(count):
        if spec["frame"]["length_mode"] == "fixed":
            plen = spec["frame"]["fixed_length"]
        else:
            plen = rng.randint(1, 16)
        payload = rng.randbytes(plen)
        bits, events, dur_ns = waveform_events(spec, payload)
        role = ("command" if i % 2 == 0 else "answer") if spec["conversation"]["mode"] == "cmd_resp" else "frame"
        frames.append({
            "index": i,
            "role": role,
            "payload_hex": payload.hex(),
            "bits": _bits_str(bits),
            "duration_ns": dur_ns,
            "transitions": events,
        })
    return {"protocol_id": spec["id"], "wires": wires, "frames": frames}


def write_draw(seed, count, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    specs, redraws = draw_protocols(seed, count)
    for spec in specs:
        pdir = out / f"proto_{spec['id']:03d}"
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "spec.md").write_text(render_spec_md(spec), encoding="utf-8")
        (pdir / "device.py").write_text(render_device_py(spec), encoding="utf-8")
        vec = generate_vectors(spec, seed)
        (pdir / "vectors.json").write_text(json.dumps(vec, indent=2) + "\n", encoding="utf-8")
    return specs, redraws


def main(argv=None):
    parser = ArgumentParser(description="Draw N random serial protocols from SEED.")
    parser.add_argument("seed", help="Seed string (e.g. beacon randomness hex)")
    parser.add_argument("count", type=int, help="Number of protocols to draw")
    parser.add_argument("out_dir", nargs="?", default="drawn", help="Output folder (default: drawn)")
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("N must be at least 1")
    specs, redraws = write_draw(args.seed, args.count, args.out_dir)
    total_redraws = sum(redraws.values())
    print(f"Drew {len(specs)} protocols into {args.out_dir} ({total_redraws} redraws: {redraws})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
