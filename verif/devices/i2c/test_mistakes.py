"""Mistakes that the program of a chip could make, played on the wires without the model of that role, and who notices them."""
import cocotb
from cocotb.triggers import SimTimeoutError, with_timeout

from common import Report, delay, pin, set_wire, settle
from device import I2cChecker, I2cController, I2cRegisterSensor

ADDRESS, REGISTER, DATA = 0x48, 0x10, [0xA7, 0x2C]
WRITE, READ = ADDRESS << 1, ADDRESS << 1 | 1


# The chip is the controller: steps (wire, level, ns until the next step). Fast mode, the bus begins and ends free.
def bit(level, low=1400, high=1200, data=300):
    return [("scl", 0, data), ("sda", level, low - data), ("scl", 1, high)]


def byte(value, ack=1, clocks=8, **times):
    return [step for i in range(clocks) for step in bit(value >> (7 - i) & 1 if i < 8 else 1, **times)] + bit(ack, **times)


def many(*values, **times):
    return [step for value in values for step in byte(value, **times)]


def start(hold=700):
    return [("sda", 0, hold)]


def again(setup=700, hold=700):
    return [("scl", 0, 300), ("sda", 1, 1100), ("scl", 1, setup), ("sda", 0, hold)]


def stop(setup=700, free=1500):
    return [("scl", 0, 300), ("sda", 0, 1100), ("scl", 1, setup), ("sda", 1, free)]


def reversed_bits(value):
    return int(f"{value:08b}"[::-1], 2)


def write(**times):
    return start() + many(WRITE, REGISTER, *DATA, **times) + stop()


SET = start() + many(WRITE, REGISTER)
READ_BYTES = byte(0xFF, ack=0) + byte(0xFF)
MOVES_WHILE_HIGH = [("scl", 0, 1400), ("scl", 1, 600), ("sda", 0, 600)]

CONTROLLER_WRITES = {
    "no_start": [("sda", 1, 700)] + write()[1:],
    "no_stop": write()[:-4],
    "stop_after_the_start": start() + [("sda", 1, 1500)] + write(),
    "stop_in_a_byte": start() + many(WRITE, REGISTER) + byte(DATA[0])[:12] + stop() + write(),
    "no_acknowledge_clock": start() + [s for v in (WRITE, REGISTER, *DATA) for s in byte(v)[:24]] + stop(),
    "ten_clocks_in_each_byte": write(clocks=9),
    "seven_data_bits": write(clocks=7),
    "least_significant_bit_first": start() + many(WRITE, REGISTER, *map(reversed_bits, DATA)) + stop(),
    "address_not_shifted": start() + many(ADDRESS, REGISTER, *DATA) + stop(),
    "wrong_direction": start() + many(READ, REGISTER, *DATA) + stop(),
    "lost_byte": start() + many(WRITE, REGISTER, DATA[1]) + stop(),
    "repeated_byte": start() + many(WRITE, REGISTER, DATA[0], *DATA) + stop(),
    "goes_on_after_a_nack": start() + many(WRITE + 2, REGISTER) + stop() + write(),
    "data_moves_while_the_clock_is_high": start() + many(WRITE, REGISTER) + MOVES_WHILE_HIGH + byte(DATA[0])[3:]
    + byte(DATA[1]) + stop(),
    "data_moves_before_the_clock_falls": start() + [s for v in (WRITE, REGISTER, *DATA) for i in range(9) for s in
                                                    [("scl", 0, 1400), ("scl", 1, 1100),
                                                     ("sda", v >> (6 - i) & 1 if i < 7 else 1, 100)]] + stop(),
    "low_period_too_short": write(low=1200, high=1500),
    "high_period_too_short": write(low=2100, high=500),
    "clock_too_fast": write(low=1400, high=700),
    "setup_of_the_data_too_short": write(low=1400, data=1340),
    "data_valid_too_late": write(data=1000),
    "start_hold_too_short": start(500) + write()[1:],
    "stop_setup_too_short": write()[:-4] + stop(setup=500),
    "bus_free_time_too_short": start() + many(WRITE, REGISTER) + stop(free=1100) + write(),
}
CONTROLLER_READS = {
    "restart_setup_too_short": SET + again(setup=500) + byte(READ) + READ_BYTES + stop(),
    "restart_hold_too_short": SET + again(hold=500) + byte(READ) + READ_BYTES + stop(),
    "last_byte_acknowledged": SET + again() + byte(READ) + byte(0xFF, ack=0) * 2 + stop(),
    "first_byte_refused": SET + again() + byte(READ) + byte(0xFF) * 2 + stop(),
    "sda_driven_while_it_reads": SET + again() + byte(READ) + byte(0x0F, ack=0) + byte(0xFF) + stop(),
    "one_clock_too_few": SET + again() + byte(READ) + byte(0xFF, ack=0, clocks=7) + byte(0xFF) + stop(),
    "stop_instead_of_restart": SET + stop() + start() + byte(READ) + READ_BYTES + stop(),
    "write_direction_after_the_restart": SET + again() + byte(WRITE) + READ_BYTES + stop(),
}


def answer(*values, first=9):
    """The chip is the target: falling edge of SCL -> level of SDA that it puts. Edge 1 is the one after the START."""
    levels = {first: 0, first + 1: 1}
    for number, value in enumerate(values):
        for i in range(8):
            levels[first + 1 + 9 * number + i] = value >> (7 - i) & 1
        levels[first + 9 + 9 * number] = 1
    return levels


ACKS = {9: 0, 10: 1, 18: 0, 19: 1, 27: 0, 28: 1, 36: 0, 37: 1}
READ_ANSWER = answer(*DATA)

TARGET_WRITES = {
    "no_acknowledge": {},
    "acknowledge_one_clock_early": {k - 1: v for k, v in ACKS.items()},
    "acknowledge_one_clock_late": {k + 1: v for k, v in ACKS.items()},
    "only_the_address_acknowledged": {9: 0, 10: 1},
    "acknowledge_never_released": {9: 0},
    "acknowledge_too_late": (ACKS, 1000),
    "acknowledge_without_setup": (ACKS, 1290),
    "acknowledge_after_the_clock_rises": (ACKS, 1700),
    "acknowledge_released_while_the_clock_is_high": {**ACKS, 9.5: 1},
    "clock_held_for_ever": {**ACKS, "hold_scl": 12},
    "clock_pulled_in_the_high_period": {**ACKS, "cut_scl": 12},
    "sda_moves_when_the_clock_is_released": {**ACKS, "late_scl": 18},
}
TARGET_READS = {
    "no_answer": {},
    "data_one_clock_late": {9: 0, 10: 1, **{k + 1: v for k, v in READ_ANSWER.items() if k > 9}},
    "data_one_clock_early": {9: 0, **{k - 1: v for k, v in READ_ANSWER.items() if k > 10}},
    "data_with_the_least_significant_bit_first": answer(*map(reversed_bits, DATA)),
    "data_after_the_clock_rises": (READ_ANSWER, 1700),
    "data_valid_too_late": (READ_ANSWER, 1000),
    "sda_not_released_for_the_acknowledge": {**READ_ANSWER, 27: 0, 28: 1},
    "another_byte_after_the_nack": {**READ_ANSWER, 28: 0},
    "lost_byte": answer(DATA[1]),
    "repeated_byte": answer(DATA[0], DATA[0]),
}


async def bus(dut):
    await settle()
    for wire in (0, 1):
        set_wire(dut, wire, rise_ns=0)
        for device in range(4):
            pin(dut, wire, device).release()
    await delay(5000)
    report = Report()
    checker = I2cChecker(pin(dut, 0), pin(dut, 1), report, mode="fast")
    return report, checker, cocotb.start_soon(checker.run())


def decoded(checker):
    return [[(s.head, s.data) for s in segments] for segments in checker.transactions]


async def controller_plays(dut, steps, right):
    """The report, and whether everybody reads the right data."""
    report, checker, task = await bus(dut)
    sensor = I2cRegisterSensor(pin(dut, 0, 1), pin(dut, 1, 1), ADDRESS, mode="fast",
                               registers=dict(enumerate([*DATA, 0xFF], REGISTER)) if len(right[0]) > 1 else {})
    model = cocotb.start_soon(sensor.run())
    await delay(1)
    wires = {"sda": pin(dut, 0, 0), "scl": pin(dut, 1, 0)}
    for wire, level, ns in steps:
        wires[wire].open_drain(level)
        if ns:
            await delay(ns)
    await delay(5000)
    seen = decoded(checker), list(sensor.registers[REGISTER:REGISTER + 2])
    for wire in wires.values():
        wire.release()
    task.cancel()
    model.cancel()
    await delay(1)
    return report, seen == (right, DATA)


async def controller_noticed(dut, steps, right):
    report, good = await controller_plays(dut, steps, right)
    return bool(report.violations) or not good


async def chip_as_target(sda, scl, levels, late_ns):
    edge = 0
    await sda.falling()
    while True:
        await scl.falling()
        edge += 1
        if edge == levels.get("hold_scl") or edge == levels.get("late_scl"):
            scl.drive(0)
            if edge == levels.get("hold_scl"):
                return
            await delay(3000)
            sda.open_drain(levels[edge])
            scl.release()
            continue
        if edge in levels:
            await delay(late_ns)
            sda.open_drain(levels[edge])
        if edge + 0.5 in levels:
            await scl.rising()
            await delay(300)
            sda.open_drain(levels[edge + 0.5])
        if edge == levels.get("cut_scl"):
            await scl.rising()
            await delay(300)
            scl.drive(0)
            await delay(1500)
            scl.release()


async def target_noticed(dut, levels, right):
    levels, late_ns = levels if isinstance(levels, tuple) else (levels, 300)
    report, checker, task = await bus(dut)
    controller = I2cController(pin(dut, 0, 1), pin(dut, 1, 1), mode="fast")
    sda, scl = pin(dut, 0, 0), pin(dut, 1, 0)
    chip = cocotb.start_soon(chip_as_target(sda, scl, levels, late_ns))
    try:
        result = await with_timeout(ask(controller, len(right[0][0][1])), 80, "ms")
    except SimTimeoutError:
        result = "hangs"
    except TimeoutError:
        result = None
    await delay(5000)
    good = result not in (None, "hangs") and all(result.acks) and decoded(checker) == right and result.data in ([], DATA)
    for job in (task, chip):
        job.cancel()
    sda.release()
    scl.release()
    await delay(1)
    assert result != "hangs", "the controller waits for ever"
    return bool(report.violations) or not good


def ask(controller, length):
    if length == 2:
        return controller.transfer(ADDRESS, read=2)
    return controller.transfer(ADDRESS, [REGISTER, *DATA])


WRITTEN = [[(WRITE, [REGISTER, *DATA])]]
READ_BACK = [[(WRITE, [REGISTER]), (READ, DATA)]]
ANSWERED = [[(READ, DATA)]]


async def unnoticed(noticed, dut, *groups):
    names = []
    for mistakes, right in groups:
        for name, mistake in mistakes.items():
            try:
                if not await noticed(dut, mistake, right):
                    names.append(name)
            except AssertionError as error:
                names.append(f"{name} ({error})")
    return ", ".join(names)


@cocotb.test()
async def right_waveforms_are_not_mistakes(dut):
    """Also at the limits of the mode, with SDA changing at the same instant as SCL falls."""
    limits = dict(low=1300, high=1200)
    for data in (0, 900):
        steps = start(600) + many(WRITE, REGISTER, *DATA, data=data, **limits) + stop(600)
        assert not await controller_noticed(dut, steps, WRITTEN), data
    assert not await controller_noticed(dut, SET + again(600, 600) + byte(READ) + READ_BYTES + stop(600), READ_BACK)
    slow = write(low=30_000, high=20_000, data=15_000)
    assert not await controller_noticed(dut, slow, WRITTEN)
    for late_ns in (1, 300, 899):
        assert not await target_noticed(dut, (ACKS, late_ns), WRITTEN)
        assert not await target_noticed(dut, (READ_ANSWER, late_ns), ANSWERED)


@cocotb.test()
async def format_has_its_negative_controls(dut):
    for name in ("no_start", "stop_after_the_start", "goes_on_after_a_nack"):
        report, _ = await controller_plays(dut, CONTROLLER_WRITES[name], WRITTEN)
        report.expect("I2C-FORMAT")
    for name in ("last_byte_acknowledged", "first_byte_refused"):
        report, _ = await controller_plays(dut, CONTROLLER_READS[name], READ_BACK)
        report.expect("I2C-FORMAT")


@cocotb.test()
async def every_controller_mistake_is_noticed(dut):
    missed = await unnoticed(controller_noticed, dut, (CONTROLLER_WRITES, WRITTEN), (CONTROLLER_READS, READ_BACK))
    assert not missed, missed


@cocotb.test()
async def every_target_mistake_is_noticed(dut):
    missed = await unnoticed(target_noticed, dut, (TARGET_WRITES, WRITTEN), (TARGET_READS, ANSWERED))
    assert not missed, missed
