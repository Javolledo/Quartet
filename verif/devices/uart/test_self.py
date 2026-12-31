import cocotb
from cocotb.triggers import NullTrigger

from common import Report, Timebase, delay, pin, set_wire, settle
from device import UartChecker, UartConfig, UartErrorInjection, UartReceiver, UartTransmitter


async def transfer(dut, config, payload, tx_time=None, rx_time=None, inject_at=None, gap_ns=0.0):
    """Sends the payload to a receiver and to a checker. Returns the frames of both and the report."""
    await settle()
    set_wire(dut, 0)
    report = Report()
    tx = UartTransmitter(pin(dut, 0, 0), config, tx_time)
    rx = UartReceiver(pin(dut, 0), config, rx_time)
    checker = UartChecker(pin(dut, 0), report, config)
    tx.idle()
    await delay(2 * config.bit_ns)
    tasks = [cocotb.start_soon(checker.run()), cocotb.start_soon(rx.receive_n(len(payload) + 1))]
    if payload == ["break"]:
        await tx.send_break()
    else:
        await tx.send_bytes(payload, gap_ns, inject_at)
    await delay(4 * config.bit_ns)
    await stop(*tasks)
    return rx.frames, checker.frames, report


async def stop(*tasks):
    for task in tasks:
        task.cancel()
    await NullTrigger()


async def transfer_is_clean(dut, config, payload, *args, **kwargs):
    *ends, report = await transfer(dut, config, payload, *args, **kwargs)
    for frames in ends:
        assert [f.data for f in frames] == payload
        assert all(f.parity_ok and f.framing_ok and not f.is_break for f in frames)
    report.clean()


@cocotb.test()
async def baud_rates_300_to_3mbps(dut):
    for baud in (300, 9600, 115_200, 921_600, 3_000_000):
        config = UartConfig(baud)
        jitter = min(5.0, 0.01 * config.bit_ns)
        await transfer_is_clean(dut, config, [0x55, 0xA3, 0x00, 0xFF],
                                Timebase(2000, jitter, seed=1), Timebase(-2000, jitter, seed=2))


@cocotb.test()
async def every_format(dut):
    for data_bits in (5, 6, 7, 8, 9):
        for parity in ("none", "even", "odd", "mark", "space"):
            for stop_bits in (1, 1.5, 2):
                mask = (1 << data_bits) - 1
                config = UartConfig(data_bits=data_bits, parity=parity, stop_bits=stop_bits)
                await transfer_is_clean(dut, config, [0, mask, 0x155 & mask, 0x0AA & mask, 1])


@cocotb.test()
async def largest_clock_error_and_jitter(dut):
    """The limits of V.14 for the sender, every edge moved by almost 1/16 of a bit, with and without gaps."""
    for stop_bits in (1, 2):
        config = UartConfig(data_bits=9, parity="even", stop_bits=stop_bits)
        jitter = 0.03 * config.bit_ns                 # the length between two edges moves by twice the jitter
        for ppm in (23_000, -25_000):
            for gap_ns in (0.0, 0.3 * config.bit_ns):
                await transfer_is_clean(dut, config, [0x000, 0x155, 0x180, 0x1FF, 0x001, 0x0FE],
                                        Timebase(ppm, jitter, seed=3), gap_ns=gap_ns)
    config = UartConfig(data_bits=8, parity="none", stop_bits=2)
    await transfer_is_clean(dut, config, [0x00, 0x55, 0xAA, 0xFF, 0x01], rx_time=Timebase(-25_000))


@cocotb.test()
async def silence_is_an_error(dut):
    await settle()
    set_wire(dut, 0)
    line = pin(dut, 0, 0)
    for level in (1, 0):
        line.drive(level)
        await delay(1)
        try:
            await UartReceiver(pin(dut, 0), UartConfig()).receive_frame(timeout_ns=50_000)
        except TimeoutError:
            continue
        raise AssertionError(f"no error with the line at {level}")
    line.drive(1)
    await delay(1000)


# --- RS-485: shared wire 0, enables on wires 1 and 2 ---

async def two_nodes(dut, setup=0.5, hold=0.5, turnaround=1.2, first_stop=1.0):
    """Node A sends two bytes and node B answers with two. Times in bits."""
    await settle()
    config = UartConfig(250_000, parity="even")
    bit_ns = config.bit_ns
    for wire, pull in ((0, 1), (1, 0), (2, 0)):
        set_wire(dut, wire, pull=pull)
    report = Report()
    a, b = [UartTransmitter(pin(dut, 0, i), config, Timebase(ppm), pin(dut, 1 + i, i), setup * bit_ns, hold * bit_ns)
            for i, ppm in ((0, 1000), (1, -1000))]
    rx = UartReceiver(pin(dut, 0), config)
    checker = UartChecker(pin(dut, 0), report, config, de_pins=[pin(dut, 1), pin(dut, 2)],
                          min_de_setup_ns=0.4 * bit_ns, min_turnaround_ns=bit_ns)
    a.idle()
    b.idle()
    await delay(2 * bit_ns)
    tasks = [cocotb.start_soon(checker.run()), cocotb.start_soon(rx.receive_n(5))]
    await a.send_bytes([0x12, 0x34], inject_at={1: UartErrorInjection(stop_bits=first_stop)})
    await delay(turnaround * bit_ns)
    await b.send_bytes([0x56, 0x78])
    await delay(3 * bit_ns)
    await stop(*tasks)
    return rx.frames, report


@cocotb.test()
async def rs485_half_duplex_turnaround(dut):
    frames, report = await two_nodes(dut)
    assert [f.data for f in frames] == [0x12, 0x34, 0x56, 0x78]
    report.clean()


# --- Negative controls: one per rule ---

async def wrong_frame(dut, config, payload=(0x55, 0x0F), **inject):
    return await transfer(dut, config, list(payload), inject_at={0: UartErrorInjection(**inject)})


@cocotb.test()
async def neg_uart_start_glitch(dut):
    config = UartConfig()
    frames, _, report = await wrong_frame(dut, config, glitch_ns=0.2 * config.bit_ns)
    assert [f.data for f in frames] == [0x55, 0x0F]
    report.expect("UART-START")


@cocotb.test()
async def neg_uart_bit_rate_error(dut):
    for ppm in (32_000, -36_000):
        *_, report = await transfer(dut, UartConfig(parity="odd"), [0x00], Timebase(ppm))
        report.expect("UART-BIT")


@cocotb.test()
async def neg_uart_parity_error(dut):
    frames, _, report = await wrong_frame(dut, UartConfig(parity="even"), parity_error=True)
    assert [f.parity_ok for f in frames] == [False, True]
    report.expect("UART-PARITY")


@cocotb.test()
async def neg_uart_framing_error(dut):
    frames, _, report = await wrong_frame(dut, UartConfig(), framing_error=True)
    assert [f.framing_ok for f in frames] == [False, True] and not frames[0].is_break
    report.expect("UART-FRAME")


@cocotb.test()
async def neg_uart_stop_too_short(dut):
    for stop_bits, sent in ((1, 0.8), (1.5, 1.3), (2, 1.0)):
        *_, report = await wrong_frame(dut, UartConfig(stop_bits=stop_bits), stop_bits=sent)
        report.expect("UART-STOP")


@cocotb.test()
async def neg_uart_break_condition(dut):
    frames, heard, report = await transfer(dut, UartConfig(parity="odd"), ["break"])
    assert [f.is_break for f in frames + heard] == [True, True]
    report.expect("UART-BREAK")


@cocotb.test()
async def neg_rs485_de_pre_short(dut):
    _, report = await two_nodes(dut, setup=0.3)
    report.expect("RS485-DE-PRE")


@cocotb.test()
async def neg_rs485_de_hold_dropped_early(dut):
    _, report = await two_nodes(dut, hold=0.0, first_stop=0.85)
    report.expect("RS485-DE-HOLD")


@cocotb.test()
async def neg_rs485_turnaround_too_short(dut):
    _, report = await two_nodes(dut, turnaround=0.9)
    report.expect("RS485-TURN")
