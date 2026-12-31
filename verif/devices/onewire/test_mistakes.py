"""Mistakes that the program of a chip could make, played on the wire without the model of that role, and who notices them."""
import cocotb

from common import Report, delay, pin, set_wire, settle
from device import Ds18b20, Ds2431, OneWireChecker, OneWireController, crc8, crc16, make_rom

SETTINGS = [0x2D, 0x0A, 0x5F]
SCRATCHPAD = [0x50, 0x05, *SETTINGS, 0xFF, 0x0C, 0x10]
SCRATCHPAD.append(crc8(SCRATCHPAD))
ROM = make_rom(0x28, 0x010203040506)
ROW = [0x08, 0x00, *range(0x11, 0x19)]


# The chip is the controller: pulses (low, high) in microseconds.
def reset(low=490, high=490):
    return [(low, high)]


def bits(values, one=6, zero=62, slot=72):
    return [(low, slot - low) for low in (one if bit else zero for bit in values)]


def write(*data, count=8, **times):
    return bits([byte >> i & 1 for byte in data for i in range(count)], **times)


def read(count, low=6, slot=72):
    return [(low, slot - low)] * 8 * count


def reversed_bits(value):
    return int(f"{value:08b}"[::-1], 2)


def messages(first=None, second=None, **times):
    """Right one: the settings of a thermometer are written and read back."""
    first = write(0xCC, 0x4E, *SETTINGS, **times) if first is None else first
    second = write(0xCC, 0xBE, **times) + read(9) if second is None else second
    return reset() + first + reset() + second


CONTROLLER_MISTAKES = {
    "reset_too_short": reset(470) + messages()[1:],
    "no_reset": messages()[1:],
    "no_second_reset": reset() + write(0xCC, 0x4E, *SETTINGS) + write(0xCC, 0xBE) + read(9),
    "slots_too_soon_after_the_presence": reset(high=400) + messages()[1:],
    "slots_before_the_presence_ends": reset(high=100) + messages()[1:],
    "write_0_too_short": messages(zero=55),
    "write_0_too_long": messages(zero=125, slot=130),
    "write_1_too_long": messages(one=17),
    "write_1_too_short": messages(one=0.7),
    "write_0_between_both": messages(zero=40),
    "slot_too_short": messages(slot=60.5, zero=55),
    "slot_of_ones_too_short": messages(first=write(0xCC, 0x4E, *SETTINGS) + write(0xFF, slot=50)),
    "recovery_too_short": messages(zero=71.5),
    "most_significant_bit_first": messages(write(0xCC, 0x4E, *map(reversed_bits, SETTINGS))),
    "bits_inverted": messages(write(0xCC, 0x4E, *(byte ^ 0xFF for byte in SETTINGS))),
    "seven_bits_in_each_byte": messages(write(0xCC, 0x4E, *SETTINGS, count=7)),
    "nine_bits_in_each_byte": messages(write(0xCC, 0x4E, *SETTINGS, count=9)),
    "lost_byte": messages(write(0xCC, 0x4E, *SETTINGS[1:])),
    "repeated_byte": messages(write(0xCC, 0x4E, SETTINGS[0], *SETTINGS[:2])),
    "lost_bit": messages(write(0xCC, 0x4E, *SETTINGS)[:-1]),
    "no_rom_command": messages(write(0x4E, *SETTINGS)),
    "wrong_rom": messages(write(0x55, *ROM[:7], ROM[7] ^ 1, 0x4E, *SETTINGS)),
    "read_low_too_long": messages(second=write(0xCC, 0xBE) + read(9, low=20)),
    "read_low_too_short": messages(second=write(0xCC, 0xBE) + read(9, low=0.5)),
    "one_byte_too_few": messages(second=write(0xCC, 0xBE) + read(8)),
    "bus_left_low": [*messages(), (6000, 10)],
    "search_in_the_wrong_direction": reset() + write(0xF0) + (read(1)[:2] + bits([1])) * 64 + messages(),
}
FAST = dict(one=1.2, zero=7, slot=10)


def fast_messages(low=60, high=50, wait=7, **times):
    """Right one: a row is written to the memory in overdrive, and another reset at the end."""
    times = {**FAST, **times}
    row = write(*ROW, **times) + read(2, 1, times["slot"])
    slots = write(0xCC, 0x0F, **times) + row
    slots[-1] = slots[-1][0], wait
    return reset() + write(0x3C) + reset(low, high) + slots + reset(low, high)


OVERDRIVE_MISTAKES = {
    "overdrive_reset_too_short": fast_messages(low=45),
    "overdrive_reset_too_long": fast_messages(low=90),
    "overdrive_reset_high_too_short": fast_messages(high=40),
    "overdrive_write_0_too_short": fast_messages(zero=5),
    "overdrive_write_0_too_long": fast_messages(zero=17, slot=20),
    "overdrive_write_1_too_long": fast_messages(one=2.5),
    "overdrive_slot_too_short": fast_messages(slot=7.5, zero=5.4),
    "overdrive_recovery_too_short": fast_messages(slot=8.5),
    "overdrive_recovery_before_the_reset_too_short": fast_messages(wait=3),
    "slots_at_standard_speed": reset() + write(0x3C, 0x0F, *ROW) + read(2) + reset(60, 50),
}

# The chip is a thermometer that answers to Read ROM: (options of chip_as_device, bytes that it sends)
DEVICE_MISTAKES = {
    "no_presence": dict(low=0),
    "presence_too_soon": dict(high=10),
    "presence_too_late": dict(high=65),
    "presence_much_too_late": dict(high=200),
    "presence_too_short": dict(low=50),
    "presence_too_long": dict(low=250),
    "presence_without_end": dict(low=5000),
    "zero_too_short": dict(hold=11),
    "zero_too_long": dict(hold=67),
    "zero_much_too_long": dict(hold=90),
    "zero_that_starts_late": dict(late=8),
    "one_slot_late": dict(first=9),
    "one_slot_early": dict(first=7),
    "most_significant_bit_first": dict(data=bytes(map(reversed_bits, ROM))),
    "bits_inverted": dict(data=bytes(byte ^ 0xFF for byte in ROM)),
    "wrong_crc": dict(data=ROM[:7] + bytes([ROM[7] ^ 0x80])),
    "crc_missing": dict(data=ROM[:7] + b"\xff"),
    "lost_byte": dict(data=ROM[1:] + b"\xff"),
    "repeated_byte": dict(data=ROM[:1] + ROM[:7]),
    "bytes_in_reverse_order": dict(data=ROM[::-1]),
    "stops_in_the_middle": dict(data=ROM[:4] + b"\xff" * 4),
    "wire_left_low": dict(hold=1e5),
}


async def bus(dut):
    await settle()
    set_wire(dut, 0, rise_ns=0)
    for device in range(4):
        pin(dut, 0, device).release()
    await delay(500e3)
    report = Report()
    checker = OneWireChecker(pin(dut, 0), report)
    return report, checker, cocotb.start_soon(checker.run())


def decoded(checker):
    return [(m.presence, m.rom_command, m.command, list(m.data)) for m in checker.messages]


async def controller_plays(dut, pulses, device, right):
    """The report, and whether the checker reads the right messages."""
    report, checker, task = await bus(dut)
    model = cocotb.start_soon(device.run())
    await delay(1)
    for low, high in pulses:
        pin(dut, 0, 0).open_drain(0)
        await delay(low * 1000)
        pin(dut, 0, 0).release()
        await delay(high * 1000)
    await delay(500e3)
    task.cancel()
    model.cancel()
    await delay(1)
    return report, decoded(checker) == right


async def thermometer_noticed(dut, pulses):
    right = [(True, 0xCC, 0x4E, SETTINGS), (True, 0xCC, 0xBE, SCRATCHPAD)]
    report, good = await controller_plays(dut, pulses, Ds18b20(pin(dut, 0, 1)), right)
    return bool(report.violations) or not good


async def memory_noticed(dut, pulses):
    row = ROW + list(crc16([0x0F, *ROW]))
    right = [(True, 0x3C, None, []), (True, 0xCC, 0x0F, row), (True, None, None, [])]
    report, good = await controller_plays(dut, pulses, Ds2431(pin(dut, 0, 1)), right)
    return bool(report.violations) or not good


async def chip_as_device(wire, high=30, low=120, first=8, data=ROM, hold=30, late=0):
    await wire.rising()                                # end of the reset pulse
    await delay(high * 1000)
    if low:
        wire.open_drain(0)
        await delay(low * 1000)
        wire.release()
        await delay(10)
    sent = [1] * first + [byte >> i & 1 for byte in data for i in range(8)]
    for bit in sent:
        await wire.falling()
        if not bit:
            await delay(late * 1000 + 1)
            wire.open_drain(0)
            await delay((hold - late) * 1000)
            wire.release()
            await delay(10)


async def device_noticed(dut, mistake):
    report, checker, task = await bus(dut)
    chip = cocotb.start_soon(chip_as_device(pin(dut, 0, 0), **mistake))
    try:
        rom = await OneWireController(pin(dut, 0, 1)).read_rom()
    except TimeoutError:
        rom = None
    await delay(500e3)
    for job in (task, chip):
        job.cancel()
    await delay(1)
    return bool(report.violations) or rom != ROM or checker.messages[0].rom != ROM


async def unnoticed(noticed, dut, mistakes):
    return ", ".join([name for name, mistake in mistakes.items() if not await noticed(dut, mistake)])


@cocotb.test()
async def right_waveforms_are_not_mistakes(dut):
    """Also at the limits."""
    for times in ({}, dict(one=1, zero=60, slot=61), dict(one=15, zero=120, slot=121)):
        assert not await thermometer_noticed(dut, messages(**times)), times
    assert not await thermometer_noticed(dut, [(480, 480) if low > 400 else (low, high) for low, high in messages()])
    for times in ({}, dict(low=48, high=48, wait=6.1, one=1, zero=6, slot=8), dict(low=80, one=2, zero=15.5, slot=17.5)):
        assert not await memory_noticed(dut, fast_messages(**times)), times
    for options in ({}, dict(high=15, low=60, hold=15), dict(high=60, low=240, hold=60)):
        assert not await device_noticed(dut, options), options


@cocotb.test()
async def every_controller_mistake_is_noticed(dut):
    missed = await unnoticed(thermometer_noticed, dut, CONTROLLER_MISTAKES)
    assert not missed, missed


@cocotb.test()
async def every_overdrive_mistake_is_noticed(dut):
    missed = await unnoticed(memory_noticed, dut, OVERDRIVE_MISTAKES)
    assert not missed, missed


@cocotb.test()
async def search_and_presence_have_their_negative_controls(dut):
    thermometer = Ds18b20(pin(dut, 0, 1))
    wrong_way = reset() + write(0xF0) + read(1)[:2] + bits([1])      # the first bit of the family 0x28 is 0
    report, _ = await controller_plays(dut, wrong_way, thermometer, [])
    report.expect("OW-SEARCH")
    report, _ = await controller_plays(dut, write(0xCC), thermometer, [])
    report.expect("OW-PRESENCE")


@cocotb.test()
async def slots_without_a_device_are_noticed(dut):
    report, _, task = await bus(dut)
    for low, high in messages():
        pin(dut, 0, 0).open_drain(0)
        await delay(low * 1000)
        pin(dut, 0, 0).release()
        await delay(high * 1000)
    task.cancel()
    await delay(1)
    assert {violation.rule for violation in report.violations} == {"OW-PRESENCE", "OW-CRC8"}


@cocotb.test()
async def every_device_mistake_is_noticed(dut):
    missed = await unnoticed(device_noticed, dut, DEVICE_MISTAKES)
    assert not missed, missed
