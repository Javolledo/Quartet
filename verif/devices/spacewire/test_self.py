"""Self-test for the SpaceWire Node and Checker (ECSS-E-ST-50-12C)."""
import cocotb
from cocotb.triggers import Timer

from common import Report, pin, set_wire, settle
from device import Checker, Node, NodeConfig, Packet, State, TimeCode


async def setup(dut, cfg_a: NodeConfig | None = None, cfg_b: NodeConfig | None = None,
                *, check_both: bool = False, rate_margin_ns: float = 0.2):
    """Wire Node A (bench peer, drv 0 -> wires 0,1) against Node B (chip under test, drv 1 -> wires 2,3)."""
    for i in range(4):
        set_wire(dut, i, pull=0)

    a = Node(pin(dut, 0, 0), pin(dut, 1, 0), pin(dut, 2), pin(dut, 3), cfg_a)
    b = Node(pin(dut, 2, 1), pin(dut, 3, 1), pin(dut, 0), pin(dut, 1), cfg_b)
    await settle()

    rep_b = Report()
    chk_b = Checker(pin(dut, 0), pin(dut, 1), pin(dut, 2), pin(dut, 3), rep_b,
                    rate_margin_ns=rate_margin_ns)
    tasks = [
        cocotb.start_soon(chk_b.run()),
        cocotb.start_soon(a.run()),
        cocotb.start_soon(b.run()),
    ]
    rep_a = None
    if check_both:
        rep_a = Report()
        chk_a = Checker(pin(dut, 2), pin(dut, 3), pin(dut, 0), pin(dut, 1), rep_a,
                        rate_margin_ns=rate_margin_ns)
        tasks.append(cocotb.start_soon(chk_a.run()))
    await settle()
    return a, b, chk_b, rep_b, rep_a, tasks


async def stop(tasks):
    await Timer(20, "ns")
    for t in tasks:
        t.cancel()
    await settle()


@cocotb.test()
async def full_duplex_packets_and_time(dut):
    """Full duplex at asymmetric Run rates (20 Mb/s vs 2 Mb/s) with ppm, jitter, skew, EOP, EEP, and time-codes."""
    await settle()
    cfg_a = NodeConfig(run_mbps=20.0, ppm=500.0, jitter_ns=2.0, skew_ns=3.0, seed=11)
    cfg_b = NodeConfig(run_mbps=2.0, ppm=-500.0, jitter_ns=2.0, skew_ns=-3.0, seed=22)
    # 2 Mb/s + 500 ppm = 500.25 ns plus 2*jitter + skew = 7 ns worst-case single-bit margin.
    a, b, chk_b, rep_b, rep_a, tasks = await setup(dut, cfg_a, cfg_b, check_both=True, rate_margin_ns=10.0)
    await a.wait_run()
    await b.wait_run()

    long_pkt = bytes(range(70))  # Exceeds 56-char credit window to force FCT replenishment.
    t_a = cocotb.start_soon(a.send_packet(long_pkt, end="EOP"))
    t_b = cocotb.start_soon(b.send_packet(b"hello-spw", end="EOP"))
    await Timer(5, "us")
    assert await a.send_time(17)
    assert await b.send_time(42, flags=2)
    assert await t_a
    assert await t_b

    assert await a.send_packet(b"err", end="EEP")
    assert await b.send_packet(b"", end="EOP")  # Empty packet.
    await Timer(15, "us")
    await stop(tasks)

    rep_a.clean()
    rep_b.clean()
    assert b.packets() == [Packet(long_pkt, "EOP"), Packet(b"err", "EEP")]
    assert a.packets() == [Packet(b"hello-spw", "EOP"), Packet(b"", "EOP")]
    assert chk_b.packets == [Packet(b"hello-spw", "EOP"), Packet(b"", "EOP")]
    assert b.time_codes() == [TimeCode(17, 0)]
    assert a.time_codes() == [TimeCode(42, 2)]
    assert chk_b.time_codes == [TimeCode(42, 2)]


@cocotb.test()
async def autostart_and_slow_credit(dut):
    """AutoStart from Ready and slow receiver credit pacing (8-char cap, 3 us per FCT)."""
    await settle()
    cfg_a = NodeConfig(link_start=True, auto_start=False, run_mbps=10.0)
    cfg_b = NodeConfig(link_start=False, auto_start=True, rx_credit_max=8, fct_delay_ns=3000.0)
    a, b, _, rep_b, rep_a, tasks = await setup(dut, cfg_a, cfg_b, check_both=True)
    await a.wait_run()
    await b.wait_run()

    payload = bytes(range(25))
    assert await a.send_packet(payload, end="EOP")
    await Timer(5, "us")
    await stop(tasks)

    rep_a.clean()
    rep_b.clean()
    assert b.packets() == [Packet(payload, "EOP")]


@cocotb.test()
async def error_recovery(dut):
    """Peer injects each fault; chip node detects, resets cleanly, and recovers to Run."""
    await settle()
    for fault in ("parity", "silence", "credit_data", "credit_fct", "esc_esc", "esc_eop", "early_data"):
        cfg_a = NodeConfig(rx_credit_max=8 if fault == "credit_data" else 56)
        cfg_b = NodeConfig(rx_credit_max=8 if fault == "credit_data" else 56)
        a, b, _, rep_b, _, tasks = await setup(dut, cfg_a, cfg_b)

        if fault == "early_data":
            # Keep A from sending FCT so B stays in Connecting, then A injects DATA early.
            a.cfg.rx_credit_max = 0
            await b.wait_state(State.CONNECTING)
            await a.inject_early("DATA", State.CONNECTING)
            a.cfg.rx_credit_max = 56
            await b.wait_state(State.ERROR_RESET)
            await a.wait_run()
            await b.wait_run()
        else:
            await a.wait_run()
            await b.wait_run()
            await Timer(5, "us")
            if fault == "parity":
                await a.inject_parity_error()
            elif fault == "silence":
                await a.inject_silence(1500.0)
            elif fault == "credit_data":
                await a.inject_credit_error("data")
            elif fault == "credit_fct":
                await a.inject_credit_error("fct")
            elif fault == "esc_esc":
                await a.inject_escape_error("ESC")
            elif fault == "esc_eop":
                await a.inject_escape_error("EOP")
            await b.wait_state(State.ERROR_RESET)
            await a.wait_run()
            await b.wait_run()

        assert await a.send_packet(b"ok", end="EOP")
        await Timer(3, "us")
        await stop(tasks)
        rep_b.clean()
        assert b.packets()[-1] == Packet(b"ok", "EOP")


@cocotb.test()
async def checker_negatives(dut):
    """Isolated negative control for every Checker rule (and sub-cases)."""
    await settle()

    cases = [
        "DS",
        "RATE-init-slow",
        "RATE-init-fast",
        "RATE-early-change",
        "RATE-run-slow",
        "PARITY-char",
        "PARITY-first-bit",
        "ESC",
        "ORDER-fct-in-started",
        "ORDER-data-in-connecting",
        "ORDER-time-in-connecting",
        "CREDIT_TX",
        "CREDIT_MAX",
        "SILENCE-peer-disconnect",
        "SILENCE-peer-parity",
        "SILENCE-started-timeout",
        "SILENCE-connecting-timeout",
        "SILENCE-nonzero-idle",
        "WAIT",
        "WAIT-error-in-ErrorWait",
        "RESET-slow",
        "RESET-fast",
    ]

    for case in cases:
        rule = case.split("-")[0]
        cfg_a = NodeConfig()
        cfg_b = NodeConfig()

        if case == "RATE-init-slow":
            cfg_b.init_mbps = 8.5
        elif case == "RATE-init-fast":
            cfg_b.init_mbps = 11.5
        elif case == "RATE-early-change":
            cfg_a.rx_credit_max = 0  # Keep B in Connecting (no FCT from A).
            cfg_b.early_rate_mbps = 20.0
        elif case == "RATE-run-slow":
            cfg_b.run_mbps = 1.8
        elif case == "ORDER-fct-in-started":
            cfg_a.link_disabled = True
        elif case in ("ORDER-data-in-connecting", "ORDER-time-in-connecting"):
            cfg_a.rx_credit_max = 0
        elif case == "CREDIT_TX":
            cfg_a.rx_credit_max = 8
            cfg_a.fct_delay_ns = 50_000.0  # Hold back next FCT so B's 9th byte truly lacks credit.
        elif case in ("SILENCE-peer-disconnect", "SILENCE-peer-parity", "SILENCE-nonzero-idle"):
            cfg_b.ignore_errors = True
        elif case == "SILENCE-started-timeout":
            cfg_a.link_disabled = True
            cfg_b.timeout_ns = 25000.0
        elif case == "SILENCE-connecting-timeout":
            cfg_a.rx_credit_max = 0  # A sends NULLs only, never FCT.
            cfg_b.timeout_ns = 25000.0

        a, b, _, rep_b, _, tasks = await setup(dut, cfg_a, cfg_b)

        if case == "DS":
            await b.wait_run()
            await b.inject_ds_error()
        elif case in ("RATE-init-slow", "RATE-init-fast"):
            await b.wait_state(State.STARTED)
            await Timer(2, "us")
        elif case == "RATE-early-change":
            await b.wait_state(State.CONNECTING)
            await Timer(2, "us")
        elif case == "RATE-run-slow":
            await b.wait_run()
            await Timer(4, "us")
        elif case == "PARITY-char":
            await b.wait_run()
            await b.inject_parity_error()
            await Timer(1, "us")
        elif case == "PARITY-first-bit":
            await b.inject_first_bit_error()
            await Timer(1, "us")
        elif case == "ESC":
            await b.wait_run()
            await b.inject_escape_error("EOP")
            await Timer(1, "us")
        elif case == "ORDER-fct-in-started":
            await b.wait_state(State.STARTED)
            await b.inject_early("FCT", State.STARTED)
            await Timer(1, "us")
        elif case == "ORDER-data-in-connecting":
            await b.wait_state(State.CONNECTING)
            await b.inject_early("DATA", State.CONNECTING)
            await Timer(1, "us")
        elif case == "ORDER-time-in-connecting":
            await b.wait_state(State.CONNECTING)
            await b.inject_early("TIME", State.CONNECTING)
            await Timer(1, "us")
        elif case == "CREDIT_TX":
            await b.wait_run()
            await b.inject_credit_error("data")
            await Timer(1, "us")
        elif case == "CREDIT_MAX":
            await b.wait_run()
            await Timer(4, "us")
            await b.inject_credit_error("fct")
            await Timer(1, "us")
        elif case == "SILENCE-peer-disconnect":
            await b.wait_run()
            await a.inject_silence(1500.0)
            await Timer(4, "us")
        elif case == "SILENCE-peer-parity":
            await b.wait_run()
            await a.inject_parity_error()
            await Timer(4, "us")
        elif case == "SILENCE-started-timeout":
            await b.wait_state(State.STARTED)
            await Timer(18, "us")
        elif case == "SILENCE-connecting-timeout":
            await b.wait_state(State.CONNECTING)
            await Timer(18, "us")
        elif case == "SILENCE-nonzero-idle":
            await b.wait_run()
            # Keep B silent past 1000 ns without resuming so only SILENCE (not WAIT) fires.
            s_task = cocotb.start_soon(b.inject_silence(5000.0, hold_levels=True))
            await Timer(2500, "ns")
            s_task.cancel()
        elif case == "WAIT":
            await b.wait_run()
            # Shorten reset timers so B restarts after 6 us (< 17.46 us minimum).
            b.cfg.error_reset_ns = 3000.0
            b.cfg.error_wait_ns = 3000.0
            await a.inject_parity_error()
            await b.wait_state(State.ERROR_RESET)
            await b.wait_state(State.STARTED)
            await Timer(1, "us")
        elif case == "WAIT-error-in-ErrorWait":
            await error_in_error_wait(a, b, ignore=True)
        elif case.startswith("RESET"):
            await b.wait_run()
            b.cfg.line_reset_ns = 700.0 if case == "RESET-slow" else 40.0
            for n in range(6):                  # with data, so that a wire is high in some of them
                cocotb.start_soon(b.send_packet(bytes(range(7 * n, 50))))
                await Timer(3000 + 700 * n, "ns")
                await a.inject_parity_error()
                await b.wait_state(State.ERROR_RESET)
                await b.wait_run()

        await stop(tasks)
        rep_b.expect(rule)

    # A chip that starts both delays again is right.
    a, b, _, rep_b, _, tasks = await setup(dut)
    await error_in_error_wait(a, b, ignore=False)
    await stop(tasks)
    rep_b.clean()


async def error_in_error_wait(a, b, ignore):
    """A starts first, and its error comes while B is still in ErrorWait (8.5.2.3e)."""
    await b.wait_run()
    b.cfg.error_wait_ns = 25_000.0
    await a.inject_parity_error()
    await b.wait_state(State.ERROR_RESET)
    await a.wait_state(State.STARTED)
    b.cfg.ignore_errors = ignore
    await Timer(1, "us")
    assert b.state == State.ERROR_WAIT
    await a.inject_early("FCT", State.STARTED)
    while b.state in (State.ERROR_RESET, State.ERROR_WAIT):
        await Timer(100, "ns")
    await Timer(1, "us")


@cocotb.test()
async def late_peer_and_tx_only_checker(dut):
    """Late peer forces Started 12.8 us timeout + recovery; TX-only Checker (d_in=None) works cleanly."""
    await settle()
    for i in range(4):
        set_wire(dut, i, pull=0)
    a = Node(pin(dut, 0, 0), pin(dut, 1, 0), pin(dut, 2), pin(dut, 3), link_disabled=True)
    b = Node(pin(dut, 2, 1), pin(dut, 3, 1), pin(dut, 0), pin(dut, 1), run_mbps=5.0)
    await settle()

    rep_full = Report()
    rep_tx_only = Report()
    chk_full = Checker(pin(dut, 0), pin(dut, 1), pin(dut, 2), pin(dut, 3), rep_full)
    chk_tx_only = Checker(None, None, pin(dut, 2), pin(dut, 3), rep_tx_only)
    tasks = [
        cocotb.start_soon(chk_full.run()),
        cocotb.start_soon(chk_tx_only.run()),
        cocotb.start_soon(a.run()),
        cocotb.start_soon(b.run()),
    ]
    await settle()

    # Let B enter Started and time out after 12.8 us back to ErrorReset, then enable A.
    await b.wait_state(State.STARTED)
    await b.wait_state(State.ERROR_RESET)
    a.set_control(link_disabled=False)
    await a.wait_run()
    await b.wait_run()
    assert await b.send_packet(b"late-ok", end="EOP")
    await Timer(5, "us")
    await stop(tasks)

    rep_full.clean()
    rep_tx_only.clean()
    assert a.packets() == [Packet(b"late-ok", "EOP")]
    assert chk_tx_only.packets == [Packet(b"late-ok", "EOP")]


@cocotb.test()
async def boundaries_and_spill(dut):
    """Exact +-10 % startup rates, time-code at zero credit, partial-packet EEP spill, all bad ESC forms."""
    await settle()
    # Exact legal +-10 % startup extremes (9.0 and 11.0 Mb/s).
    for mbps in (9.0, 11.0):
        a, b, _, rep_b, _, tasks = await setup(dut, NodeConfig(init_mbps=mbps), NodeConfig(init_mbps=mbps))
        await a.wait_run()
        await b.wait_run()
        assert await b.send_packet(b"lim", end="EOP")
        await Timer(2, "us")
        await stop(tasks)
        rep_b.clean()
        assert a.packets() == [Packet(b"lim", "EOP")]

    # Time-code sent when tx_credit == 0 (must still pass with no credit) + partial-packet EEP spill on error.
    cfg_a = NodeConfig(rx_credit_max=8, fct_delay_ns=50_000.0)
    cfg_b = NodeConfig(rx_credit_max=8, fct_delay_ns=50_000.0)
    a, b, _, rep_b, _, tasks = await setup(dut, cfg_a, cfg_b)
    await a.wait_run()
    await b.wait_run()
    # Queue 12-byte packet from B while A only granted 8 credits -> B stalls at tx_credit == 0 after 8 bytes.
    pkt_task = cocotb.start_soon(b.send_packet(b"0123456789ab", end="EOP"))
    await Timer(12, "us")
    assert b.tx_credit == 0
    assert await b.send_time(63, flags=1)  # Must succeed even at zero credit.
    await Timer(3, "us")
    assert a.time_codes() == [TimeCode(63, 1)]
    # Induce link error mid-packet -> A spills the 8 received bytes with EEP.
    await a.inject_parity_error()
    await b.wait_state(State.ERROR_RESET)
    assert not await pkt_task
    await Timer(2, "us")
    await stop(tasks)
    rep_b.clean()
    assert a.packets() == [Packet(b"01234567", "EEP")]

    # Every illegal ESC follower (ESC, EOP, EEP) triggers ESC in the checker.
    for bad in ("ESC", "EOP", "EEP"):
        a, b, _, rep_b, _, tasks = await setup(dut)
        await b.wait_run()
        await b.inject_escape_error(bad)
        await Timer(1, "us")
        await stop(tasks)
        rep_b.expect("ESC")
