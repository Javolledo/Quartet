"""Mistakes that the program of a chip could make, played on the wires without the model of that role, and who notices them."""
import cocotb

from common import Report, delay, pin, set_wire, settle
from device import Ps2Checker, Ps2Device, Ps2Host, odd_parity

BYTES = [0xF0, 0x1C]
COMMAND = 0x34
SENT = [*(COMMAND >> i & 1 for i in range(8)), odd_parity(COMMAND), 1]


# The chip is the device: steps (wire, level, microseconds until the next step).
def frame(byte, low=40, high=40, setup=20, start=(0,), parity=None, stop=(1,), order=range(8), gap=100):
    parity = [odd_parity(byte)] if parity is None else parity
    steps = []
    for bit in (*start, *(byte >> i & 1 for i in order), *parity, *stop):
        steps += [("data", bit, setup), ("clk", 0, low), ("clk", 1, high - setup)]
    return steps + [("data", 1, gap)]


def both(**changes):
    return [step for byte in BYTES for step in frame(byte, **changes)]


def edges_moved(low, wait):
    """DATA changes `wait` us after CLK rises, or while it is low if `low`."""
    steps = [("data", 0, 20)]
    for byte in BYTES:
        bits = [*(byte >> i & 1 for i in range(8)), odd_parity(byte), 1, 1]
        for bit in bits:
            steps += [("clk", 0, wait), ("data", bit, 40 - wait), ("clk", 1, 40)] if low else \
                [("clk", 0, 40), ("clk", 1, wait), ("data", bit, 40 - wait)]
        steps += [("data", 1, 100), ("data", 0, 20)]
    return steps[:-1]


DEVICE_SENDS = {
    "clock_low_too_short": both(low=25),
    "clock_low_too_long": both(low=55),
    "clock_high_too_short": both(high=25),
    "clock_high_too_long": both(high=55),
    "data_too_late_before_the_clock": both(setup=3),
    "data_too_soon_before_the_clock": both(high=45, setup=30),
    "data_too_soon_after_the_clock": edges_moved(False, 2),
    "data_moves_while_the_clock_is_low": edges_moved(True, 10),
    "data_moves_with_the_falling_edge": edges_moved(True, 0),
    "no_start_bit": both(start=()),
    "start_bit_of_1": both(start=(1,)),
    "even_parity": frame(BYTES[0], parity=[1 ^ odd_parity(BYTES[0])]) + frame(BYTES[1]),
    "no_parity": both(parity=()),
    "stop_bit_of_0": both(stop=(0,)),
    "no_stop_bit": both(stop=()),
    "two_stop_bits": both(stop=(1, 1)),
    "most_significant_bit_first": both(order=range(7, -1, -1)),
    "bits_inverted": frame(0x0F) + frame(0xE3),
    "seven_data_bits": both(order=range(7)),
    "lost_byte": frame(BYTES[1]),
    "repeated_byte": frame(BYTES[0]) * 2 + frame(BYTES[1]),
    "no_gap_between_frames": both(gap=0),
    "gap_too_short": both(gap=20),
    "stops_in_the_middle": frame(BYTES[0]) + frame(BYTES[1])[:15],
    "clock_left_low": frame(BYTES[0]) + frame(BYTES[1])[:14] + [("clk", 0, 5000)],
}

# The chip is the device and takes a byte: options of chip_takes
DEVICE_TAKES = {
    "no_clocks": dict(clocks=0),
    "clocks_too_late": dict(wait=16_000),
    "no_acknowledge": dict(acknowledge=99),
    "acknowledge_one_clock_early": dict(acknowledge=9),
    "acknowledge_one_clock_late": dict(acknowledge=11, clocks=12),
    "acknowledge_never_released": dict(release=False),
    "one_clock_too_few": dict(clocks=10),
    "one_clock_too_many": dict(clocks=12),
    "stops_in_the_middle": dict(clocks=5),
    "clock_too_fast": dict(low=25, high=25),
    "clock_too_slow": dict(low=60, high=60),
    "clock_high_too_long": dict(high=52),
    "no_reply": dict(reply=[]),
    "wrong_reply": dict(reply=[0xFE]),
    "reply_too_late": dict(reply_wait=20_500),
    "reply_without_gap": dict(reply_wait=20),
    "sends_its_own_byte": dict(wait=20, own=True),
}

# The chip is the host and sends a byte: options of chip_sends
HOST_SENDS = {
    "inhibit_too_short": dict(inhibit=50),
    "no_inhibit": dict(inhibit=0),
    "no_request": dict(start=1),
    "data_changes_after_the_rising_edge": dict(change=44),
    "data_changes_in_the_middle_of_the_high_period": dict(change=60),
    "data_released_too_soon": dict(bits=SENT[:6]),
    "first_bit_one_clock_late": dict(bits=[0, *SENT]),
    "first_bit_one_clock_early": dict(bits=SENT[1:]),
    "most_significant_bit_first": dict(bits=SENT[7::-1] + SENT[8:]),
    "bits_inverted": dict(bits=[1 - bit for bit in SENT[:8]] + [1 - SENT[8], 1]),
    "even_parity": dict(bits=SENT[:8] + [1 - SENT[8], 1]),
    "no_parity": dict(bits=SENT[:8] + [1]),
    "stop_bit_of_0": dict(bits=SENT[:9] + [0, 1]),
    "data_never_released": dict(bits=SENT[:9] + [0] * 30),
    "clock_held_in_the_middle": dict(hold=5),
    "sent_twice": dict(times=2),
}


async def bus(dut):
    await settle()
    for wire in (0, 1):
        set_wire(dut, wire, rise_ns=0)
        for device in range(4):
            pin(dut, wire, device).release()
    await delay(200e3)
    report = Report()
    checker = Ps2Checker(pin(dut, 0), pin(dut, 1), report)
    return report, checker, cocotb.start_soon(checker.run())


async def finish(dut, *tasks):
    await delay(21e6)
    for task in tasks:
        task.cancel()
    await delay(1)


def decoded(checker):
    return [(f.from_host, f.data) for f in checker.frames]


async def play(dut, steps):
    wires = {"data": pin(dut, 0, 0), "clk": pin(dut, 1, 0)}
    for wire, level, us in steps:
        wires[wire].open_drain(level)
        if us:
            await delay(us * 1000)
    for wire in wires.values():
        wire.release()


async def device_plays(dut, steps):
    """The report, and whether everybody reads the right bytes."""
    report, checker, task = await bus(dut)
    host = Ps2Host(pin(dut, 0, 1), pin(dut, 1, 1))
    chip = cocotb.start_soon(play(dut, steps))
    try:
        read = [(await host.receive()).data for _ in BYTES]
    except TimeoutError:
        read = None
    await finish(dut, task, chip)
    return report, read == BYTES and decoded(checker) == [(False, byte) for byte in BYTES]


async def device_noticed(dut, steps):
    report, right = await device_plays(dut, steps)
    return bool(report.violations) or not right


async def chip_takes(dut, wait=200, clocks=11, low=40, high=40, acknowledge=10, release=True, reply=(0xFA,),
                     reply_wait=500, own=False):
    data, clk = pin(dut, 0, 0), pin(dut, 1, 0)
    await clk.falling()
    if own:
        await delay(wait * 1000)
        await play(dut, frame(0x1C))
        return
    await clk.rising()
    await delay(wait * 1000)
    for number in range(1, clocks + 1):
        clk.open_drain(0)
        await delay(low * 1000)
        clk.release()
        await delay(high * 500)
        if number == acknowledge:
            data.open_drain(0)
        elif number == acknowledge + 1 and release:
            data.release()
        await delay(high * 500)
    if release:
        data.release()
    await delay(max(reply_wait - high, 0) * 1000)
    for byte in reply:
        await play(dut, frame(byte))


async def taking_noticed(dut, mistake):
    report, checker, task = await bus(dut)
    host = Ps2Host(pin(dut, 0, 1), pin(dut, 1, 1))
    chip = cocotb.start_soon(chip_takes(dut, **mistake))
    try:
        good = await host.send(COMMAND) and (await host.receive()).data == 0xFA
    except TimeoutError:
        good = False
    await finish(dut, task, chip)
    return bool(report.violations) or not good or decoded(checker) != [(True, COMMAND), (False, 0xFA)]


async def chip_sends(dut, inhibit=120, start=0, bits=SENT, change=10, hold=None, times=1):
    data, clk = pin(dut, 0, 0), pin(dut, 1, 0)
    for _ in range(times):
        if inhibit:
            clk.open_drain(0)
            await delay(inhibit * 1000)
        data.open_drain(start)
        await delay(5000)
        clk.release()
        await delay(1)
        for number, bit in enumerate(bits):
            await clk.falling()
            await delay(change * 1000)
            data.open_drain(bit)
            if number == hold:
                clk.open_drain(0)
                await delay(300e3)
                clk.release()
        data.release()
        await delay(3e6)


async def sending_noticed(dut, mistake):
    report, checker, task = await bus(dut)
    keyboard = Ps2Device(pin(dut, 0, 1), pin(dut, 1, 1))
    model = cocotb.start_soon(keyboard.run())
    chip = cocotb.start_soon(chip_sends(dut, **mistake))
    await finish(dut, task, model, chip)
    pin(dut, 0, 0).release()
    pin(dut, 1, 0).release()
    return bool(report.violations) or [f.data for f in keyboard.received] != [COMMAND] \
        or decoded(checker) != [(True, COMMAND), (False, 0xFA)]


async def unnoticed(noticed, dut, mistakes):
    return ", ".join([name for name, mistake in mistakes.items() if not await noticed(dut, mistake)])


@cocotb.test()
async def right_waveforms_are_not_mistakes(dut):
    """Also at the limits."""
    for times in ({}, dict(low=30, high=30, setup=5), dict(low=30, high=30, setup=25), dict(low=50, high=50, setup=25),
                  dict(low=50, high=50, setup=5), dict(high=40, setup=20, gap=50)):
        assert not await device_noticed(dut, both(**times)), times
    for options in ({}, dict(wait=1), dict(wait=14_900), dict(low=30, high=30), dict(low=50, high=50),
                    dict(reply_wait=19_900)):
        assert not await taking_noticed(dut, options), options
    for options in ({}, dict(inhibit=61), dict(inhibit=5000), dict(change=0), dict(change=40.5)):
        assert not await sending_noticed(dut, options), options


@cocotb.test()
async def data_that_moves_while_the_clock_is_low(dut):
    report, _ = await device_plays(dut, edges_moved(True, 10))
    report.expect("PS2-HOLD")


@cocotb.test()
async def every_mistake_of_a_device_that_sends_is_noticed(dut):
    missed = await unnoticed(device_noticed, dut, DEVICE_SENDS)
    assert not missed, missed


@cocotb.test()
async def every_mistake_of_a_device_that_takes_a_byte_is_noticed(dut):
    missed = await unnoticed(taking_noticed, dut, DEVICE_TAKES)
    assert not missed, missed


@cocotb.test()
async def every_mistake_of_a_host_is_noticed(dut):
    missed = await unnoticed(sending_noticed, dut, HOST_SENDS)
    assert not missed, missed
