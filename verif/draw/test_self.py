"""Cocotb self-tests for the random protocol engine on wires.v.

1. Round-trip 500 drawn protocols at +/- clock error and jitter limits (with proper CLK ownership).
2. Negative controls covering every property of the family (bit, chip, check, 2x rate, late reply, diff, gap).
3. Regression tests for every reported engine/spec fault.
"""
import math
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import NullTrigger

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import Report, Timebase, delay, pin, set_wire, settle  # noqa: E402
from draw import Rng, draw_protocols, render_spec_md  # noqa: E402
from engine import (  # noqa: E402
    CLOCKED_WIRES,
    ONE_CHIP_CODES,
    Checker,
    ClockSource,
    ErrorInjection,
    Receiver,
    Transmitter,
    clk_period_ns,
    encode_frame_bits,
    encode_segments,
    idle_gap_bits,
)


def _setup_wires(dut, spec, clk_owner="tx"):
    """Wire pins on wires.v. clk_owner: 'tx' (tx drives CLK) or 'rx' (rx drives CLK) or 'host_clk'."""
    w = spec["wires"]
    kind = w["kind"]
    idle = w["idle"]
    if kind == "open_drain":
        set_wire(dut, 0, pull=1, rise_ns=w["rise_ns"])
        tx_pins = {"data": pin(dut, 0, 0)}
        rx_pins = {"data": pin(dut, 0)}
        chk_pins = {"data": pin(dut, 0)}
        return tx_pins, rx_pins, chk_pins, None
    if kind == "diff":
        set_wire(dut, 0, pull=idle)
        set_wire(dut, 1, pull=1 - idle)
        tx_pins = {"dp": pin(dut, 0, 0), "dn": pin(dut, 1, 0)}
        rx_pins = {"dp": pin(dut, 0), "dn": pin(dut, 1)}
        chk_pins = {"dp": pin(dut, 0), "dn": pin(dut, 1)}
        return tx_pins, rx_pins, chk_pins, None
    if kind in CLOCKED_WIRES:
        set_wire(dut, 0, pull=idle)
        set_wire(dut, 1, pull=0)
        if clk_owner == "tx":
            tx_pins = {"data": pin(dut, 0, 0), "clk": pin(dut, 1, 0)}
            rx_pins = {"data": pin(dut, 0), "clk": pin(dut, 1)}
            clk_drv = None
        elif clk_owner == "rx":
            tx_pins = {"data": pin(dut, 0, 0), "clk": pin(dut, 1)}
            rx_pins = {"data": pin(dut, 0), "clk": pin(dut, 1, 1)}
            clk_drv = None
        else:  # host_clk
            tx_pins = {"data": pin(dut, 0, 0), "clk": pin(dut, 1)}
            rx_pins = {"data": pin(dut, 0), "clk": pin(dut, 1)}
            clk_drv = pin(dut, 1, 2)
        chk_pins = {"data": pin(dut, 0), "clk": pin(dut, 1)}
        return tx_pins, rx_pins, chk_pins, clk_drv
    set_wire(dut, 0, pull=idle)
    tx_pins = {"data": pin(dut, 0, 0)}
    rx_pins = {"data": pin(dut, 0)}
    chk_pins = {"data": pin(dut, 0)}
    return tx_pins, rx_pins, chk_pins, None


async def _send_and_check(dut, spec, payloads, ppm=None, jitter_ns=None, inject=None, resp_gap_ns=None):
    wkind = spec["wires"]["kind"]
    tb_ppm = spec["clock"]["ppm"] if ppm is None else ppm
    tb_jit = spec["clock"]["jitter_ns"] if jitter_ns is None else jitter_ns
    tb = Timebase(tb_ppm, tb_jit, seed=spec["id"] + 17)

    # On clk_chip, host drives CLK while device transmits DATA; on clk_dev, device drives CLK+DATA.
    clk_owner = "host_clk" if wkind == "clk_chip" else "tx"
    tx_pins, rx_pins, chk_pins, clk_drv = _setup_wires(dut, spec, clk_owner=clk_owner)
    report = Report()
    tx = Transmitter(spec, tx_pins, tb, role="device")
    rx = Receiver(spec, rx_pins, role="passive")
    chk = Checker(spec, chk_pins, report)
    clk_src = ClockSource(spec, clk_drv, Timebase(tb_ppm, tb_jit, seed=spec["id"] + 31)) if clk_drv else None

    tx.idle()
    if clk_src:
        clk_src.idle()
    t_bit = 1e9 / spec["rate_bps"]
    await delay(max(2.0 * t_bit, 50.0))

    chk_task = cocotb.start_soon(chk.run())
    rx_frames = []
    for i, payload in enumerate(payloads):
        rx_task = cocotb.start_soon(rx.receive_frame())
        inj = inject if (inject is not None and i == 0) else None
        if clk_src:
            await clk_src.clock_while(tx.send_frame(payload, inject=inj), extra_cycles=0)
        else:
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
    tx.release()
    if clk_src:
        clk_src.release()
    await delay(5)
    return rx_frames, chk.frames, report


def _valid_resp_gap(spec):
    t_bit = 1e9 / spec["rate_bps"]
    min_gap = spec["conversation"].get("response_min_ns", 2.0 * t_bit)
    max_gap = spec["conversation"].get("response_max_ns", min_gap * 2.0)
    return min(max(min_gap + 0.5 * t_bit, 2.2 * t_bit), 0.85 * max_gap)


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
            raise AssertionError(
                f"proto {i} ({spec['wires']['kind']}/{spec['line_code']['kind']}/{lmode}): {report.violations}"
            )
        assert [f.payload for f in rx_frames] == payloads, f"proto {i} rx mismatch"
        assert [f.payload for f in chk_frames] == payloads, f"proto {i} chk mismatch"


def _select_covering_protocols():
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

    chosen, covered = [], set()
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


# --- Regression tests for all reported faults ---

@cocotb.test()
async def reg_clk_dev_device_clocks_while_listening(dut):
    """clk_dev: device Receiver drives CLK while host Transmitter sends DATA."""
    await settle()
    specs, _ = draw_protocols("reg-clk-dev", 60)
    spec = next(s for s in specs if s["wires"]["kind"] == "clk_dev" and s["frame"]["length_mode"] in ("fixed", "in_frame"))
    payload = b"\xA5\x5A\x0F\xF0"[:spec["frame"]["fixed_length"]] if spec["frame"]["fixed_length"] else b"\xA5\x5A\x0F\xF0"

    tx_pins, rx_pins, chk_pins, _ = _setup_wires(dut, spec, clk_owner="rx")
    report = Report()
    host_tx = Transmitter(spec, tx_pins, Timebase(0.0, 0.0), role="host")
    dev_rx = Receiver(spec, rx_pins, Timebase(spec["clock"]["ppm"], spec["clock"]["jitter_ns"]), role="device")
    chk = Checker(spec, chk_pins, report)
    assert dev_rx.drives_clk and host_tx.ext_clk

    host_tx.idle()
    rx_pins["clk"].drive(0)
    await delay(max(2.0 * (1e9 / spec["rate_bps"]), 50.0))

    chk_task = cocotb.start_soon(chk.run())
    tx_task = cocotb.start_soon(host_tx.send_frame(payload))
    frame = await dev_rx.receive_frame()
    await tx_task
    await delay(max(2.0 * (1e9 / spec["rate_bps"]), 50.0))
    chk_task.cancel()
    await NullTrigger()
    host_tx.release()
    rx_pins["clk"].release()
    await delay(5)

    assert frame.payload == payload
    report.clean()


@cocotb.test()
async def reg_clk_chip_device_speaks_on_host_clk(dut):
    """clk_chip: host drives CLK while device Transmitter drives only DATA with data_delay_ns."""
    await settle()
    specs, _ = draw_protocols("reg-clk-chip", 60)
    spec = next(s for s in specs if s["wires"]["kind"] == "clk_chip" and s["wires"]["data_delay_ns"] > 0)
    plen = spec["frame"]["fixed_length"] or 5
    payload = bytes(range(1, plen + 1))
    rx_f, chk_f, report = await _send_and_check(dut, spec, [payload])
    assert rx_f[0].payload == payload and chk_f[0].payload == payload
    report.clean()


@cocotb.test()
async def reg_min_gap_bits_clean_and_short(dut):
    """send_frames at exact min_gap_bits passes; a shorter gap triggers GAP in Checker."""
    await settle()
    specs, _ = draw_protocols("reg-gap", 60)
    spec = next(
        s for s in specs
        if s["wires"]["kind"] == "single"
        and s["conversation"]["mode"] != "cmd_resp"
        and s["frame"]["min_gap_bits"] >= 6
        and s["frame"]["length_mode"] in ("fixed", "in_frame")
    )
    plen = spec["frame"]["fixed_length"] or 4
    p1, p2 = bytes([0x11] * plen), bytes([0x22] * plen)
    t_bit = 1e9 / spec["rate_bps"]

    for gap_bits, expect_gap in ((spec["frame"]["min_gap_bits"], False), (max(2.5, spec["frame"]["min_gap_bits"] * 0.4), True)):
        tx_pins, rx_pins, chk_pins, _ = _setup_wires(dut, spec)
        report = Report()
        tx = Transmitter(spec, tx_pins, Timebase(0.0, 0.0), role="device")
        chk = Checker(spec, chk_pins, report)
        tx.idle()
        await delay(2.0 * t_bit)
        chk_task = cocotb.start_soon(chk.run())
        await tx.send_frames([p1, p2], gap_bits=gap_bits)
        await delay(max(4.0 * t_bit, spec["frame"]["min_gap_bits"] * t_bit))
        chk_task.cancel()
        await NullTrigger()
        tx.release()
        await delay(5)
        if expect_gap:
            assert "GAP" in {v.rule for v in report.violations}, f"expected GAP, got {report.violations}"
        else:
            report.clean()
            assert [f.payload for f in chk.frames] == [p1, p2]


@cocotb.test()
async def reg_checker_recovers_after_bad_cmd(dut):
    """Checker treats the next command after an unanswered bad-CRC command as a new command."""
    await settle()
    specs, _ = draw_protocols("reg-bad-cmd", 100)
    spec = next(
        s for s in specs
        if s["wires"]["kind"] == "single"
        and s["conversation"]["mode"] == "cmd_resp"
        and s["check"]["kind"] == "crc"
        and s["frame"]["length_mode"] in ("fixed", "in_frame")
    )
    plen = spec["frame"]["fixed_length"] or 4
    c1, c2, a2 = bytes([0xAA] * plen), bytes([0xBB] * plen), bytes([0xCC] * plen)
    t_bit = 1e9 / spec["rate_bps"]
    max_resp = spec["conversation"]["response_max_ns"]

    tx_pins, _, chk_pins, _ = _setup_wires(dut, spec)
    report = Report()
    tx = Transmitter(spec, tx_pins, Timebase(0.0, 0.0), role="device")
    chk = Checker(spec, chk_pins, report)
    tx.idle()
    await delay(2.0 * t_bit)
    chk_task = cocotb.start_soon(chk.run())

    # Send bad-CRC command 1 (unanswered), wait past response_max_ns and min_gap_bits, then send cmd 2 + timely ans 2
    await tx.send_frame(c1, inject=ErrorInjection(bad_check=True))
    await delay(max(max_resp * 1.3, (spec["frame"]["min_gap_bits"] + 2) * t_bit))
    await tx.send_frame(c2)
    await delay(_valid_resp_gap(spec))
    await tx.send_frame(a2)
    await delay(max(4.0 * t_bit, 100.0))

    chk_task.cancel()
    await NullTrigger()
    tx.release()
    await delay(5)

    rules = [v.rule for v in report.violations]
    assert rules == ["CHECK"], f"expected only ['CHECK'], got {report.violations}"


@cocotb.test()
async def reg_slow_sender_long_frame_and_id71(dut):
    """Slow sender (-ppm) on long fixed NRZI frames (x1798759565/12 & check-64f3f58d/71 style) is not truncated."""
    await settle()
    spec = {
        "version": 2,
        "wires": {"kind": "open_drain", "idle": 1, "rise_ns": 15},
        "line_code": {"kind": "nrzi_1"},
        "rate_bps": 28268,
        "clock": {"ppm": 4018, "jitter_ns": 707.51},
        "stuffing": {"mode": "equal", "n": 5},
        "scrambling": {"mode": "none", "taps": []},
        "frame": {
            "preamble_bits": [1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1],
            "start_bits": [0, 0, 1, 1, 1, 0, 1, 1, 1, 0, 0],
            "bit_order": "msb_first",
            "length_mode": "fixed",
            "fixed_length": 27,
            "min_gap_bits": 8,
        },
        "check": {"kind": "crc", "width": 31, "poly": 1474405381, "init": 102486882, "final_invert": True, "bit_order": "msb_first"},
        "conversation": {"mode": "cmd_resp", "response_min_ns": 35376, "response_max_ns": 632059},
        "id": 71,
    }
    rng = Rng("reg-id71-payloads")
    for k in range(4):
        p1, p2 = rng.randbytes(27), rng.randbytes(27)
        rx_f, chk_f, report = await _send_and_check(
            dut, spec, [p1, p2], ppm=-spec["clock"]["ppm"], jitter_ns=spec["clock"]["jitter_ns"],
        )
        report.clean()
        assert [f.payload for f in rx_f] == [p1, p2]


@cocotb.test()
async def reg_resp_time_from_end_of_last_bit(dut):
    """Answer time is measured from end of last bit, not last edge (trailing idle bits in NRZ/4-PPM)."""
    await settle()
    spec = {
        "version": 2,
        "wires": {"kind": "single", "idle": 0},
        "line_code": {"kind": "nrz"},
        "rate_bps": 100_000,
        "clock": {"ppm": 500, "jitter_ns": 100.0},
        "stuffing": {"mode": "none", "n": 0},
        "scrambling": {"mode": "none", "taps": []},
        "frame": {
            "preamble_bits": [1, 0, 1, 0, 1, 0, 1, 0],
            "start_bits": [1, 1, 0, 0, 1, 0, 1, 0],
            "bit_order": "msb_first",
            "length_mode": "fixed",
            "fixed_length": 4,
            "min_gap_bits": 4,
        },
        "check": {"kind": "none"},
        "conversation": {"mode": "cmd_resp", "response_min_ns": 10_000, "response_max_ns": 40_000},
        "id": 902,
    }
    # Last 2 bytes are 0x00 (16 trailing idle bits = 160,000 ns after last edge!)
    # Answer starts 30,000 ns after end of last bit (< 40,000 ns limit, but 190,000 ns after last edge).
    cmd, ans = b"\xFF\x01\x00\x00", b"\xAA\x55\x12\x34"
    rx_f, chk_f, report = await _send_and_check(
        dut, spec, [cmd, ans], ppm=0.0, jitter_ns=0.0, resp_gap_ns=30_000.0,
    )
    report.clean()
    assert [f.payload for f in rx_f] == [cmd, ans]


@cocotb.test()
async def reg_pdm_short_symbols_two_frames(dut):
    """PDM with all-zero payload (short 2/3 T symbols) does not merge two frames separated by 2.5 bits."""
    await settle()
    spec = {
        "version": 2,
        "wires": {"kind": "single", "idle": 1},
        "line_code": {"kind": "pdm"},
        "rate_bps": 106343,
        "clock": {"ppm": 6024, "jitter_ns": 31.35},
        "stuffing": {"mode": "none", "n": 0},
        "scrambling": {"mode": "none", "taps": []},
        "frame": {
            "preamble_bits": [1, 0, 1, 0, 1, 0],
            "start_bits": [1, 1, 0, 1, 0, 0, 1, 1],
            "bit_order": "msb_first",
            "length_mode": "in_frame",
            "fixed_length": None,
            "min_gap_bits": 2,
        },
        "check": {"kind": "none"},
        "conversation": {"mode": "only_listen"},
        "id": 146,
    }
    t_bit = 1e9 / spec["rate_bps"]
    tx_pins, _, chk_pins, _ = _setup_wires(dut, spec)
    report = Report()
    tx = Transmitter(spec, tx_pins, Timebase(0.0, 0.0), role="device")
    chk = Checker(spec, chk_pins, report)
    tx.idle()
    await delay(2.0 * t_bit)
    chk_task = cocotb.start_soon(chk.run())
    await tx.send_frames([b"\x00\x00", b"\x00\x00"], gap_bits=2.5)
    await delay(4.0 * t_bit)
    chk_task.cancel()
    await NullTrigger()
    tx.release()
    await delay(5)

    report.clean()
    assert [f.payload for f in chk.frames] == [b"\x00\x00", b"\x00\x00"]


@cocotb.test()
async def reg_invented_max_run_and_constant_clk(dut):
    """Invented codes report true max_run_chips (>600 when cyclic) and clocked protocols have constant CLK."""
    await settle()
    specs, _ = draw_protocols("reg-inv-clk", 300)
    # 1. Invented max_run_chips exceeds 600 when a 4-chip FSM has a constant-level cycle on 64 B
    inv_long = [
        s for s in specs
        if s["line_code"]["kind"] == "invented"
        and s["wires"]["kind"] not in CLOCKED_WIRES
        and s["line_code"]["max_run_chips"] > 600
    ]
    assert inv_long, "expected at least one invented code with max_run_chips > 600"
    for s in inv_long:
        assert s["clock"]["ppm"] <= max(50, 250_000 // s["line_code"]["max_run_chips"])
        assert f"max flat run {s['line_code']['max_run_chips']} chips" in render_spec_md(s)

    # 2. Clocked protocols never use PDM, and PWM + illegal_symbol keeps constant CLK period
    clocked = [s for s in specs if s["wires"]["kind"] in CLOCKED_WIRES]
    assert not any(s["line_code"]["kind"] == "pdm" for s in clocked)
    for s in clocked:
        t_clk = clk_period_ns(s)
        plen = s["frame"]["fixed_length"] or 4
        bits = encode_frame_bits(s, bytes([0x5A] * plen))
        _, clk_segs, _ = encode_segments(s, bits)
        # Check every half-period of CLK equals 0.5 * t_clk
        for s_t, e_t, _ in clk_segs[:-1]:
            assert abs((e_t - s_t) - 0.5 * t_clk) < 1e-6, f"variable CLK in proto {s['id']} ({s['line_code']['kind']})"
