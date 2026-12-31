#!/usr/bin/env python3
"""Pure-Python checks: spec-only decoder (150 protocols), determinism, and 1,000-protocol stats."""
from collections import Counter
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from draw import draw_protocols, generate_vectors, render_spec_md, write_draw  # noqa: E402
from spec_decoder import decode_vector_frame  # noqa: E402


def check_spec_decoder(count=150):
    specs, _ = draw_protocols("verify-spec-150", count)
    max_words = 0
    total_frames = 0
    for spec in specs:
        md = render_spec_md(spec)
        words = len(md.split())
        assert words <= 250, f"proto {spec['id']} spec.md has {words} words (> 250)"
        max_words = max(max_words, words)
        vec = generate_vectors(spec, "verify-spec-150", count=4)
        for frame in vec["frames"]:
            got = decode_vector_frame(md, frame["transitions"])
            exp = bytes.fromhex(frame["payload_hex"])
            assert got == exp, f"proto {spec['id']} frame {frame['index']}: got {got.hex()}, exp {exp.hex()}"
            total_frames += 1
    print(f"spec_decoder: {count} protocols, {total_frames} frames decoded OK (max spec.md words: {max_words})")


def check_determinism():
    with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
        write_draw("determinism-check-seed", 10, d1)
        write_draw("determinism-check-seed", 10, d2)
        p1, p2 = Path(d1), Path(d2)
        files1 = sorted(f.relative_to(p1) for f in p1.rglob("*") if f.is_file())
        files2 = sorted(f.relative_to(p2) for f in p2.rglob("*") if f.is_file())
        assert files1 == files2
        for rel in files1:
            assert (p1 / rel).read_bytes() == (p2 / rel).read_bytes(), f"mismatch in {rel}"
    print("determinism: 10 protocols byte-identical across two runs")


def print_distribution(count=1000):
    specs, redraws = draw_protocols("verify-dist-1000", count)
    total_attempts = count + sum(redraws.values())
    print(f"\nDistribution over {count} protocols ({sum(redraws.values())} redraws / {total_attempts} draws = "
          f"{100.0 * sum(redraws.values()) / total_attempts:.1f}%): {redraws}")

    buckets = {
        "Wires": Counter(s["wires"]["kind"] for s in specs),
        "Line code": Counter(s["line_code"]["kind"] for s in specs),
        "Stuffing": Counter(s["stuffing"]["mode"] for s in specs),
        "Scrambling": Counter(s["scrambling"]["mode"] for s in specs),
        "Length mode": Counter(s["frame"]["length_mode"] for s in specs),
        "Check": Counter(s["check"]["kind"] for s in specs),
        "Conversation": Counter(s["conversation"]["mode"] for s in specs),
    }
    for name, cnt in buckets.items():
        items = ", ".join(f"{k}={v}" for k, v in sorted(cnt.items()))
        print(f"  {name}: {items}")

    print("\nSample drawn protocols:")
    for s in specs[:3]:
        lc = s["line_code"]["kind"]
        if lc == "invented":
            lc = f"invented({s['line_code']['states']}s/{s['line_code']['chips']}c)"
        ck = s["check"]["kind"]
        if ck == "crc":
            ck = f"CRC-{s['check']['width']}"
        print(
            f"  #{s['id']:03d}: {s['wires']['kind']}, {lc}, {s['rate_bps']} bit/s "
            f"(+/-{s['clock']['ppm']} ppm), stuff={s['stuffing']['mode']}, "
            f"scram={s['scrambling']['mode']}, len={s['frame']['length_mode']}, "
            f"check={ck}, conv={s['conversation']['mode']}"
        )


if __name__ == "__main__":
    check_spec_decoder(150)
    check_determinism()
    print_distribution(1000)
