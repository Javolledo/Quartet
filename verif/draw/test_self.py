"""Cocotb self-tests for the random protocol engine on wires.v.

1. Round-trip 500 drawn protocols at +/- clock error and jitter limits.
2. Negative controls (wrong bit, wrong chip, wrong CRC/parity, 2x clock error,
   late answer, differential fault) covering every property of the family.
"""
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import NullTrigger

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import Report, Timebase, delay, pin, set_wire, settle  # noqa: E402
from draw import Rng, draw_protocols  # noqa: E402
from engine import (  # noqa: E402
    CLOCKED_WIRES,
    ONE_CHIP_CODES,
    Checker,
    ErrorInjection,
    Receiver,
    Transmitter,
    idle_gap_bits,
)


def _setup_wires(dut, spec):
    w = spec["wires"]
    kind = w["kind"]
    idle = w["idle"]
    if kind == "open_drain":
        set_wire(dut, 0, pull=1, rise_ns=w["rise_ns"])
        tx_pins = {"data": pin(dut, 0, 0)}
        rx_pins = {"data": pin(dut, 0)}
    elif kind == "diff":
        set_wire(dut, 0, pull=idle)
        set_wire(dut, 1, pull=1 - idle)
        tx_pins = {"dp": pin(dut, 0, 0), "dn": pin(dut, 1, 0)}
        rx_pins = {"dp": pin(dut, 0), "dn": pin(dut, 1)}
    elif kind in CLOCKED_WIRES:
        set_wire(dut, 0, pull=idle)
        set_wire(dut, 1, pull=0)
        tx_pins = {"data": pin(dut, 0, 0), "clk": pin(dut, 1, 0)}
        rx_pins = {"data": pin(dut, 0), "clk": pin(dut, 1)}
    else:
        set_wire(dut, 0, pull=idle)
        tx_pins = {"data": pin(dut, 0, 0)}
        rx_pins = {"data": pin(dut, 0)}
    return tx_pins, rx_pins


async def _release_all(tx):
    tx.release()
    await delay(5)


async def _send_and_check(dut, spec, payloads, ppm=None, jitter_ns=None, inject=None, resp_gap_ns=None):
    tx_pins, rx_pins = _setup_wires(dut, spec)
    report = Report()
    tb_ppm = spec["clock"]["ppm"] if ppm is None else ppm
    tb_jit = spec["clock"]["jitter_ns"] if jitter_ns is None else jitter_ns
    tx = Transmitter(spec, tx_pins, Timebase(tb_ppm, tb_jit, seed=spec["id"] + 17))
    rx = Receiver(spec, rx_pins)
    chk = Checker(spec, rx_pins, report)

    tx.idle()
    t_bit = 1e9 / spec["rate_bps"]
    await delay(max(2.0 * t_bit, 50.0))

    chk_task = cocotb.start_soon(chk.run())
    rx_frames = []
    for i, payload in enumerate(payloads):
        rx_task = cocotb.start_soon(rx.receive_frame())
        inj = inject if (inject is not None and i == 0) else None
        await tx.send_frame(payload, inject=inj)
        t_tx_end = get_sim_time("ns")
        frame = await rx_task
        rx_frames.append(frame)
        if i + 1 < len(payloads):
            gap = resp_gap_ns if resp_gap_ns is not None else _valid_resp_gap(spec)
            rem = gap - (get_sim_time("ns") - t_tx_end)
            if rem > 0:
                await delay(rem)

    await delay(max(2.0 * t_bit, 50.0))
    chk_task.cancel()
    await NullTrigger()
    await _release_all(tx)
    return rx_frames, chk.frames, report


def _valid_resp_gap(spec):
    t_bit = 1e9 / spec["rate_bps"]
    min_gap = (idle_gap_bits(spec) + 0.5) * t_bit if spec["frame"]["length_mode"] == "end_of_signal" else 2.5 * t_bit
    max_gap = spec["conversation"].get("response_max_ns", min_gap * 2.0)
    return min(min_gap, 0.8 * max_gap)


@cocotb.test()
async def roundtrip_500_protocols(dut):
    """Transmitter, Receiver and Checker agree on 500 drawn protocols at clock/jitter limits."""
    await settle()
    specs, _ = draw_protocols("verify-roundtrip-500", 500)
    rng = Rng("verify-payloads-500")
    for i, spec in enumerate(specs):
        lmode = spec["frame"]["length_mode"]
        plen = spec["frame"]["fixed_length"] if lmode == "fixed" else rng.randint(1, 12)
        payload = rng.randbytes(plen)
        payloads = [payload]
        if spec["conversation"]["mode"] == "cmd_resp":
            plen2 = spec["frame"]["fixed_length"] if lmode == "fixed" else rng.randint(1, 12)
            payloads.append(rng.randbytes(plen2))
        sign = 1 if (i % 2 == 0) else -1
        rx_frames, chk_frames, report = await _send_and_check(
            dut, spec, payloads,
            ppm=sign * spec["clock"]["ppm"],
            jitter_ns=spec["clock"]["jitter_ns"],
        )
        if report.violations:
            raise AssertionError(f"proto {i} ({spec['wires']['kind']}/{spec['line_code']['kind']}/{spec['frame']['length_mode']}): {report.violations}")
        report.clean()
        assert [f.payload for f in rx_frames] == payloads, f"proto {i} rx mismatch"
        assert [f.payload for f in chk_frames] == payloads, f"proto {i} chk mismatch"


def _select_covering_protocols():
    """Pick drawn protocols covering every wire, line code, stuffing, scrambling, frame, check and conv."""
    specs, _ = draw_protocols("verify-neg-pool", 300)
    needed = set()
    for s in specs:
        needed.add(("wire", s["wires"]["kind"]))
        needed.add(("lc", s["line_code"]["kind"]))
        needed.add(("stuff", s["stuffing"]["mode"]))
        needed.add(("scram", s["scrambling"]["mode"]))
        needed.add(("lmode", s["frame"]["length_mode"]))
        needed.add(("check", s["check"]["kind"]))
        needed.add(("conv", s["conversation"]["mode"]))

    chosen = []
    covered = set()
    for s in specs:
        tags = {
            ("wire", s["wires"]["kind"]),
            ("lc", s["line_code"]["kind"]),
            ("stuff", s["stuffing"]["mode"]),
            ("scram", s["scrambling"]["mode"]),
            ("lmode", s["frame"]["length_mode"]),
            ("check", s["check"]["kind"]),
            ("conv", s["conversation"]["mode"]),
        }
        if tags - covered:
            chosen.append(s)
            covered |= tags
        if covered == needed:
            break
    # Also ensure we have at least one protocol with CRC and one with parity
    for kind in ("crc", "parity"):
        if not any(s["check"]["kind"] == kind for s in chosen):
            chosen.append(next(s for s in specs if s["check"]["kind"] == kind))
    return chosen


@cocotb.test()
async def negative_controls_all_properties(dut):
    """Every negative control is caught across all properties of the family."""
    await settle()
    chosen = _select_covering_protocols()
    rng = Rng("verify-neg-payloads")

    for spec in chosen:
        lmode = spec["frame"]["length_mode"]
        plen = spec["frame"]["fixed_length"] if lmode == "fixed" else rng.randint(4, 10)
        payload = rng.randbytes(plen)
        has_check = spec["check"]["kind"] != "none"
        lkind = spec["line_code"]["kind"]

        # 1. One wrong bit
        rx_f, _, rep = await _send_and_check(
            dut, spec, [payload], ppm=0.0, jitter_ns=0.0, inject=ErrorInjection(bad_bit=True),
        )
        rules = {v.rule for v in rep.violations}
        if has_check:
            assert "CHECK" in rules or "FRAME" in rules, f"bad_bit missed on {spec['id']}: {rules}"
        else:
            assert rx_f[0].payload != payload or rules, f"bad_bit missed on {spec['id']}"

        # 2. One wrong chip
        rx_f, _, rep = await _send_and_check(
            dut, spec, [payload], ppm=0.0, jitter_ns=0.0, inject=ErrorInjection(bad_chip=True),
        )
        rules = {v.rule for v in rep.violations}
        if lkind not in ONE_CHIP_CODES:
            assert "CHIP" in rules or "FRAME" in rules or "CHECK" in rules, f"bad_chip missed on {spec['id']}: {rules}"
        else:
            assert rx_f[0].payload != payload or rules, f"bad_chip missed on {spec['id']}"

        # 3. Wrong CRC or parity
        if has_check:
            _, _, rep = await _send_and_check(
                dut, spec, [payload], ppm=0.0, jitter_ns=0.0, inject=ErrorInjection(bad_check=True),
            )
            assert "CHECK" in {v.rule for v in rep.violations}, f"bad_check missed on {spec['id']}"

        # 4. Clock error of twice the limit
        _, _, rep = await _send_and_check(
            dut, spec, [payload], ppm=2.0 * spec["clock"]["ppm"], jitter_ns=0.0,
        )
        assert "RATE" in {v.rule for v in rep.violations}, f"2x rate missed on {spec['id']}: {rep.violations}"

        # 5. Answer too late (for cmd_resp)
        if spec["conversation"]["mode"] == "cmd_resp":
            plen2 = spec["frame"]["fixed_length"] if lmode == "fixed" else rng.randint(2, 8)
            p2 = rng.randbytes(plen2)
            late_ns = spec["conversation"]["response_max_ns"] * 1.25 + 100.0
            _, _, rep = await _send_and_check(
                dut, spec, [payload, p2], ppm=0.0, jitter_ns=0.0, resp_gap_ns=late_ns,
            )
            assert "RESP" in {v.rule for v in rep.violations}, f"late resp missed on {spec['id']}"

        # 6. Differential fault (for diff)
        if spec["wires"]["kind"] == "diff":
            _, _, rep = await _send_and_check(
                dut, spec, [payload], ppm=0.0, jitter_ns=0.0, inject=ErrorInjection(diff_fault=True),
            )
            assert "DIFF" in {v.rule for v in rep.violations}, f"diff fault missed on {spec['id']}"
