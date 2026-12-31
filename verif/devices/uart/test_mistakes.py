"""Mistakes that the program of a chip could make, played on the wire without any of the models, and who notices them."""
import cocotb
from cocotb.triggers import NullTrigger

from common import Report, delay, pin, set_wire, settle
from device import UartChecker, UartConfig, UartReceiver

BIT = 1e9 / 115_200
SENT = (0x35, 0xC2, 0x00, 0xFF)


def frame(byte, data_bits=8, odd=0, stop=1.0, start=1.0):
    """8E1 frame as (level, length in bits) pairs."""
    bits = [(byte >> i) & 1 for i in range(data_bits)]
    return [(0, start)] + [(b, 1.0) for b in bits] + [(sum(bits) % 2 ^ odd, 1.0), (1, stop)]


def frames(data=SENT, **changes):
    return [part for byte in data for part in frame(byte, **changes)]


def changed(position, *parts):
    """The good waveform with one element replaced."""
    wave = frames()
    return wave[:position] + list(parts) + wave[position + 1:]


# Element 0 is the start bit of 0x35 and elements 1 to 8 are its data: 1 0 1 0 1 1 0 0.
MISTAKES = {
    "most_significant_bit_first": frames([int(f"{b:08b}"[::-1], 2) for b in SENT]),
    "one_data_bit_too_few": frames(data_bits=7),
    "one_data_bit_too_many": frames(data_bits=9),
    "inverted_data": frames([b ^ 0xFF for b in SENT]),
    "odd_parity_instead_of_even": frames(odd=1),
    "no_parity_bit": [part for byte in SENT for part in frame(byte)[:9] + [(1, 1.0)]],
    "stop_bit_of_three_quarters": frames(stop=0.75),
    "no_stop_bit": frames(stop=0.0),
    "start_bit_too_short": frames(start=0.7),
    "start_bit_too_long": frames(start=1.3),
    "one_data_bit_too_long": changed(2, (0, 1.3)),
    "one_data_bit_too_short": changed(2, (0, 0.7)),
    "bit_3.3_percent_too_short": [(level, 0.967 * bits) for level, bits in frames()],
    "bit_3.3_percent_too_long": [(level, 1.033 * bits) for level, bits in frames()],
    "pulse_inside_a_bit": changed(2, (0, 0.35), (1, 0.3), (0, 0.35)),
    "lost_byte": frames(SENT[1:]),
    "repeated_byte": frames(SENT[:1] + SENT),
    "stops_in_the_middle_of_a_frame": frames()[:3],
    "wire_left_low": frames()[:-1] + [(0, 20.0), (1, 2.0)],
}


async def quiet(dut, pulls):
    """Starts from wires that nobody drives."""
    await settle()
    for wire, pull in enumerate(pulls):
        set_wire(dut, wire, pull=pull)
        for device in range(4):
            pin(dut, wire, device).release()


async def unnoticed(listen, dut, mistakes):
    return [name for name, mistake in mistakes.items() if not await listen(dut, *mistake)]


async def play(wire, wave):
    for level, bits in wave:
        wire.drive(level)
        if bits:
            await delay(bits * BIT)
    wire.drive(1)
    await delay(14 * BIT)


async def listen(dut, wave):
    """True when the checker reports a rule or when it, or the receiver, reads something else than SENT."""
    await quiet(dut, [1])
    report, config = Report(), UartConfig(115_200, 8, "even", 1)
    checker = UartChecker(pin(dut, 0), report, config)
    receiver = UartReceiver(pin(dut, 0), config)
    pin(dut, 0, 0).drive(1)
    tasks = [cocotb.start_soon(checker.run()), cocotb.start_soon(receiver.receive_n(len(SENT)))]
    await delay(2 * BIT)
    await play(pin(dut, 0, 0), wave)
    for task in tasks:
        task.cancel()
    await NullTrigger()
    read = [[f.data for f in end.frames] for end in (checker, receiver)]
    return bool(report.violations) or read != [list(SENT)] * 2


@cocotb.test()
async def right_waveform_is_not_a_mistake(dut):
    for ppm in (0, 22_000, -24_000):                  # nearly the largest legal error, V.14 clause 3
        assert not await listen(dut, [(level, bits / (1 + ppm * 1e-6)) for level, bits in frames()]), ppm


@cocotb.test()
async def every_mistake_is_noticed(dut):
    missed = await unnoticed(listen, dut, {name: (wave,) for name, wave in MISTAKES.items()})
    assert not missed, ", ".join(missed)


# --- RS-485: the driver enable is wire 1, and wire 2 is the enable of the device that answers ---

def enabled(before=1.0, after=0.5, hole=None):
    """Times in bits from the first start bit at which the enable changes."""
    end = 11.0 * len(SENT)
    return [(-before, 1), (end + after, 0)] if hole is None else [(-before, 1), (hole, 0), (hole + 0.2, 1), (end + after, 0)]


DE_MISTAKES = {                                       # changes of the enable, and start of the answer after the last stop bit
    "never_enabled": ([], 3.0),
    "enabled_with_the_start_bit": (enabled(before=0.0), 3.0),
    "enabled_after_the_start_bit": (enabled(before=-0.4), 3.0),
    "disabled_during_the_last_stop_bit": (enabled(after=-0.3), 3.0),
    "disabled_when_the_last_stop_bit_starts": (enabled(after=-1.0), 3.0),
    "disabled_for_a_moment_in_a_data_bit": (enabled(hole=3.4), 3.0),
    "disabled_for_a_moment_between_bytes": (enabled(hole=21.8), 3.0),
    "still_enabled_when_the_answer_starts": (enabled(after=5.0), 3.0),
    "answer_too_early": (enabled(), 0.8),
}


async def listen_rs485(dut, changes, answer):
    await quiet(dut, [1, 0, 0])
    report = Report()
    checker = UartChecker(pin(dut, 0), report, UartConfig(115_200, 8, "even", 1), de_pins=[pin(dut, 1), pin(dut, 2)],
                          min_de_setup_ns=0.5 * BIT, min_turnaround_ns=1.0 * BIT)
    for wire in (1, 2):
        pin(dut, wire, 0).drive(0)
    pin(dut, 0, 0).drive(1)
    tasks = [cocotb.start_soon(checker.run())]
    if hasattr(checker, "monitor_de"):
        tasks.append(cocotb.start_soon(checker.monitor_de()))

    async def enable():
        now = -2.0
        for when, level in changes:
            await delay((when - now) * BIT)
            pin(dut, 1, 0).drive(level)
            now = when

    async def other_enable():
        await delay((2.0 + 11.0 * len(SENT) + answer) * BIT)
        pin(dut, 2, 0).drive(1)
        await delay(4 * BIT)
        pin(dut, 2, 0).drive(0)

    tasks += [cocotb.start_soon(enable()), cocotb.start_soon(other_enable())]
    await delay(2 * BIT)
    await play(pin(dut, 0, 0), frames())
    for task in tasks:
        task.cancel()
    await NullTrigger()
    return bool(report.violations)


@cocotb.test()
async def right_enable_is_not_a_mistake(dut):
    assert not await listen_rs485(dut, enabled(), 3.0)
    assert not await listen_rs485(dut, enabled(before=0.51, after=0.0), 1.01)


@cocotb.test()
async def every_enable_mistake_is_noticed(dut):
    missed = await unnoticed(listen_rs485, dut, DE_MISTAKES)
    assert not missed, ", ".join(missed)
