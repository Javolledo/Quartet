import cocotb
from cocotb.triggers import NullTrigger, Timer

from common import Report, Timebase, pin, set_wire, settle
from device import Ps2Checker, Ps2Device, Ps2ErrorInjection, Ps2Host


async def _stop(*tasks):
    for t in tasks:
        t.cancel()
    await NullTrigger()


def _release_bus(dut):
    for w in (0, 1):
        for d in range(4):
            pin(dut, w, d).release()


@cocotb.test()
async def d2h_and_h2d_across_clock_limits(dut):
    """Test Device-to-Host and Host-to-Device at 10.2 kHz (min limit), 12.5 kHz, and 16.4 kHz (max limit)."""
    for freq in (10_200.0, 12_500.0, 16_400.0):
        await settle()
        _release_bus(dut)
        set_wire(dut, 0, pull=1, rise_ns=100)  # DATA
        set_wire(dut, 1, pull=1, rise_ns=100)  # CLK
        report = Report()

        dev = Ps2Device(
            pin(dut, 0, 0), pin(dut, 1, 0), clk_freq_hz=freq,
            timebase=Timebase(ppm=5000, jitter_ns=50.0, seed=1),
            auto_reply={0xEE: [0xEE], 0xFF: [0xFA, 0xAA]},
        )
        host = Ps2Host(pin(dut, 0, 1), pin(dut, 1, 1), timebase=Timebase(ppm=-5000, jitter_ns=50.0, seed=2))
        chk = Ps2Checker(pin(dut, 0), pin(dut, 1), report)
        dev.idle()
        host.idle()
        await Timer(5_000, "ns")

        chk_task = cocotb.start_soon(chk.run())
        await Timer(500, "ns")

        # 1. Keyboard -> Host scancodes (e.g. 'A' make 0x1C, break 0xF0 0x1C)
        rx_task = cocotb.start_soon(host.receive_byte())
        ok = await dev.send_byte(0x1C)
        assert ok
        f = await rx_task
        assert f is not None and f.data == 0x1C and f.parity_ok and f.stop_ok

        # 2. Host -> Keyboard command (0xFF Reset) + Keyboard replies 0xFA (ACK), 0xAA (BAT)
        resp_task = cocotb.start_soon(dev.run_responder())
        await Timer(500, "ns")
        acked = await host.send_byte(0xFF)
        assert acked
        f_ack = await host.receive_byte()
        f_bat = await host.receive_byte()
        assert f_ack.data == 0xFA and f_bat.data == 0xAA

        await Timer(50_000, "ns")
        await _stop(chk_task, resp_task)
        assert [(fr.direction, fr.data) for fr in chk.frames] == [
            ("d2h", 0x1C),
            ("h2d", 0xFF),
            ("d2h", 0xFA),
            ("d2h", 0xAA),
        ]
        report.clean()


@cocotb.test()
async def host_inhibit_mid_frame_and_retransmit(dut):
    """Host pulls CLK low for 120 us mid-frame; device aborts and cleanly retransmits after release."""
    await settle()
    _release_bus(dut)
    set_wire(dut, 0, pull=1, rise_ns=50)
    set_wire(dut, 1, pull=1, rise_ns=50)
    report = Report()

    dev = Ps2Device(pin(dut, 0, 0), pin(dut, 1, 0), clk_freq_hz=12_500.0)
    host = Ps2Host(pin(dut, 0, 1), pin(dut, 1, 1))
    chk = Ps2Checker(pin(dut, 0), pin(dut, 1), report)
    await Timer(5_000, "ns")

    chk_task = cocotb.start_soon(chk.run())
    await Timer(500, "ns")

    send_task = cocotb.start_soon(dev.send_byte(0x5A, retry_on_inhibit=True))
    # Let 3 clock pulses happen, then inhibit for 120 us
    for _ in range(3):
        await host.clk.falling()
        await host.clk.rising()
    await host.inhibit(120_000.0)

    # Now receive the cleanly retransmitted byte!
    f = await host.receive_byte()
    assert await send_task
    assert f is not None and f.data == 0x5A and f.parity_ok and f.stop_ok

    await Timer(20_000, "ns")
    await _stop(chk_task)
    assert len(chk.frames) == 1 and chk.frames[0].data == 0x5A
    report.clean()


# --- Negative controls: one per rule ---

async def _setup_ps2(dut):
    await settle()
    _release_bus(dut)
    set_wire(dut, 0, pull=1, rise_ns=0)
    set_wire(dut, 1, pull=1, rise_ns=0)
    report = Report()
    dev = Ps2Device(pin(dut, 0, 0), pin(dut, 1, 0), clk_freq_hz=12_500.0)
    host = Ps2Host(pin(dut, 0, 1), pin(dut, 1, 1))
    chk = Ps2Checker(pin(dut, 0), pin(dut, 1), report)
    await Timer(5_000, "ns")
    ct = cocotb.start_soon(chk.run())
    await Timer(500, "ns")
    return report, dev, host, ct


@cocotb.test()
async def neg_ps2_clk_low_too_short(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x33, inject=Ps2ErrorInjection(clk_low_ns=20_000.0, clk_high_ns=40_000.0))
    await rx
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-CLK-LO")


@cocotb.test()
async def neg_ps2_clk_high_too_long(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x33, inject=Ps2ErrorInjection(clk_low_ns=40_000.0, clk_high_ns=65_000.0))
    await rx
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-CLK-HI")


@cocotb.test()
async def neg_ps2_setup_too_short(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x55, inject=Ps2ErrorInjection(data_setup_ns=2_000.0))
    await rx
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-SETUP")


@cocotb.test()
async def neg_ps2_hold_too_short(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x55, inject=Ps2ErrorInjection(data_hold_ns=2_000.0))
    await rx
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-HOLD")


@cocotb.test()
async def neg_ps2_bad_start(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x55, inject=Ps2ErrorInjection(bad_start=True))
    await rx
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-START")


@cocotb.test()
async def neg_ps2_bad_parity(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x55, inject=Ps2ErrorInjection(bad_parity=True))
    f = await rx
    assert f is not None and not f.parity_ok
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-PARITY")


@cocotb.test()
async def neg_ps2_bad_stop(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    rx = cocotb.start_soon(host.receive_byte())
    await dev.send_byte(0x55, inject=Ps2ErrorInjection(bad_stop=True))
    f = await rx
    assert f is not None and not f.stop_ok
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-STOP")


@cocotb.test()
async def neg_ps2_missing_ack(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    dev_rx = cocotb.start_soon(dev.receive_from_host(inject=Ps2ErrorInjection(no_ack=True)))
    await Timer(500, "ns")
    acked = await host.send_byte(0xED)
    await dev_rx
    assert not acked
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-ACK")


@cocotb.test()
async def neg_ps2_inhibit_too_short(dut):
    report, dev, host, ct = await _setup_ps2(dut)
    dev_rx = cocotb.start_soon(dev.receive_from_host())
    await Timer(500, "ns")
    # Host inhibits CLK for only 60 us (< 100 us minimum) before RTS
    acked = await host.send_byte(0xEE, inject=Ps2ErrorInjection(inhibit_ns=60_000.0))
    await dev_rx
    assert acked
    await Timer(10_000, "ns")
    await _stop(ct)
    report.expect("PS2-INHIBIT")
