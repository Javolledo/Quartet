"""Mistakes that the program of a chip could make, played on the bus without the model of that role, and who notices them."""
import cocotb
from cocotb.triggers import NullTrigger

from common import Report, delay, pin, set_wire, settle
from device import LinChecker, LinCommander, LinResponder, compute_checksum, make_pid

BIT = 1e9 / 19_200
ID, DATA = 0x12, [0x35, 0x00, 0xC2]
PID = make_pid(ID)
CHECKSUM = compute_checksum(DATA, PID)


def byte(value, bits=8, start=1.0, stop=1.0):
    return [(0, start)] + [((value >> i) & 1, 1.0) for i in range(bits)] + [(1, stop)]


def many(values, **changes):
    return [part for value in values for part in byte(value, **changes)]


def reversed_bits(value):
    return int(f"{value:08b}"[::-1], 2)


def header(low=13.5, delimiter=1.5, sync=0x55, pid=PID, space=0.0, **changes):
    return [(0, low), (1, delimiter)] + byte(sync) + [(1, space)] + byte(pid, **changes)


def scaled(wave, factor):
    return [(level, bits * factor) for level, bits in wave]


RESPONSE = many(DATA + [CHECKSUM])
SPACE = [(1, 1.0)]

# The chip is the commander and publishes: header and response.
COMMANDER_MISTAKES = {
    "break_one_bit_too_short": header(low=12.0) + SPACE + RESPONSE,
    "break_like_a_byte": header(low=9.0) + SPACE + RESPONSE,
    "delimiter_too_short": header(delimiter=0.7) + SPACE + RESPONSE,
    "no_break": header()[2:] + SPACE + RESPONSE,
    "wrong_sync": header(sync=0xAA) + SPACE + RESPONSE,
    "wrong_first_parity_bit": header(pid=PID ^ 0x40) + SPACE + RESPONSE,
    "wrong_second_parity_bit": header(pid=PID ^ 0x80) + SPACE + RESPONSE,
    "identifier_without_parity": header(pid=ID) + SPACE + RESPONSE,
    "identifier_with_the_high_bit_first": header(pid=reversed_bits(PID)) + SPACE + RESPONSE,
    "short_stop_after_the_identifier": header(stop=0.7) + RESPONSE,
    "short_stop_after_the_sync": [(0, 13.5), (1, 1.5)] + byte(0x55, stop=0.7) + byte(PID) + SPACE + RESPONSE,
    "short_stop_between_bytes": header() + SPACE + many(DATA + [CHECKSUM], stop=0.7),
    "clock_1_percent_slow": scaled(header(low=14) + SPACE + RESPONSE, 1.01),
    "identifier_with_another_clock": header()[:12] + scaled(header()[12:], 1.04) + SPACE + RESPONSE,
    "one_long_bit_in_the_identifier": header()[:15] + [(header()[15][0], 1.3)] + header()[16:] + SPACE + RESPONSE,
    "header_too_long": header(low=30) + SPACE + RESPONSE,
    "stops_after_the_break": [(0, 13.5), (1, 1.0)],
    "stops_after_the_sync": header()[:12],
    "stops_in_the_identifier": header()[:16],
    "bus_left_dominant": [(0, 13.5), (1, 1.5)] + byte(0x55) + [(0, 100.0)],
}

# The chip is the responder and answers to the header of the model.
RESPONDER_MISTAKES = {
    "no_response": [],
    "classic_checksum": SPACE + many(DATA + [compute_checksum(DATA, enhanced=False)]),
    "checksum_not_inverted": SPACE + many(DATA + [CHECKSUM ^ 0xFF]),
    "checksum_without_the_carry": SPACE + many(DATA + [~(PID + sum(DATA)) & 0xFF]),
    "no_checksum": SPACE + many(DATA),
    "lost_byte": SPACE + many(DATA[1:] + [CHECKSUM]),
    "repeated_byte": SPACE + many(DATA[:1] + DATA + [CHECKSUM]),
    "one_byte_too_many": SPACE + many(DATA + [CHECKSUM, 0x00]),
    "bytes_in_reverse_order": SPACE + many(DATA[::-1] + [CHECKSUM]),
    "most_significant_bit_first": SPACE + many([reversed_bits(b) for b in DATA + [CHECKSUM]]),
    "seven_data_bits": SPACE + many(DATA + [CHECKSUM], bits=7),
    "response_too_late": [(1, 20.0)] + RESPONSE,
    "response_before_the_end_of_the_header": [(1, -0.4)] + RESPONSE,
    "spaces_too_long": SPACE + many(DATA + [CHECKSUM], stop=7.0),
    "clock_not_synchronized": SPACE + scaled(RESPONSE, 1.04),
    "one_long_bit": SPACE + [(0, 1.3)] + RESPONSE[1:],
    "pulse_in_a_bit": SPACE + [(0, 1.0), (1, 0.35), (0, 0.3), (1, 0.35)] + RESPONSE[2:],
    "bus_left_dominant_after_the_checksum": SPACE + RESPONSE[:-1] + [(0, 30.0)],
    "stop_bit_missing": SPACE + byte(DATA[0])[:-1] + [(0, 1.0), (1, 1.0)] + many(DATA[1:] + [CHECKSUM]),
    "stops_after_two_bytes": SPACE + many(DATA[:2]),
}


async def play(wire, wave):
    for level, bits in wave:
        wire.open_drain(level)
        if bits:
            await delay(bits * BIT)
    wire.release()


async def bus(dut):
    await settle()
    set_wire(dut, 0)
    for device in range(4):
        pin(dut, 0, device).release()
    report = Report()
    checker = LinChecker(pin(dut, 0), report, data_lengths={ID: len(DATA)})
    await delay(5 * BIT)
    return report, checker, cocotb.start_soon(checker.run())


async def finish(*tasks):
    await delay(140 * BIT)                              # the checker needs 126 bits of silence to close a frame
    for task in tasks:
        task.cancel()
    await NullTrigger()


async def commander_noticed(dut, wave):
    report, checker, task = await bus(dut)
    model = LinResponder(pin(dut, 0, 1), listens={ID: (len(DATA), True)})
    model_task = cocotb.start_soon(model.run())
    await play(pin(dut, 0, 0), wave)
    await finish(task, model_task)
    right = [(ID, DATA)]
    return bool(report.violations) or [(f.frame_id, f.data) for f in checker.frames] != right \
        or [(f.frame_id, f.data) for f in model.received if f.checksum_ok] != right


async def responder_noticed(dut, wave):
    report, checker, task = await bus(dut)
    commander = LinCommander(pin(dut, 0, 1))

    async def answer():                                # 1.0 is the end of the stop bit of the identifier
        await delay((13.5 + 1.5 + 20 + (wave[0][1] if wave else 0)) * BIT)
        await play(pin(dut, 0, 0), wave[1:])

    chip = cocotb.start_soon(answer())
    frame = await commander.request(ID, len(DATA))
    await finish(task, chip)
    return bool(report.violations) or frame.data != DATA or not frame.checksum_ok


async def unnoticed(noticed, dut, mistakes):
    return ", ".join([name for name, wave in mistakes.items() if not await noticed(dut, wave)])


@cocotb.test()
async def right_waveforms_are_not_mistakes(dut):
    """Also at the limits: master clock of +-0.5 %, responder at +-2 % of it, no space at all or as much as is allowed."""
    for master in (1.0, 1.00499, 0.99501):
        for wave in (header(low=13.1, delimiter=1.0) + RESPONSE, header(delimiter=13.8) + [(1, 15.5)] + RESPONSE):
            assert not await commander_noticed(dut, scaled(wave, master)), (master, wave[:2])
    for slave in (1.0, 1.0199, 0.9801):
        for space in (0.0, 1.0, 14.0):
            assert not await responder_noticed(dut, [(1, space)] + scaled(RESPONSE, slave)), (slave, space)
        assert not await responder_noticed(dut, [(1, 0.0)] + scaled(many(DATA + [CHECKSUM], stop=4.5), slave)), slave


@cocotb.test()
async def every_commander_mistake_is_noticed(dut):
    missed = await unnoticed(commander_noticed, dut, COMMANDER_MISTAKES)
    assert not missed, missed


@cocotb.test()
async def every_responder_mistake_is_noticed(dut):
    missed = await unnoticed(responder_noticed, dut, RESPONDER_MISTAKES)
    assert not missed, missed
