"""The models against each other, and one mistake on purpose for each rule of the checker."""
import cocotb
from cocotb.triggers import NullTrigger

from common import Report, Timebase, delay, pin, set_wire, settle
from device import (
    LinChecker,
    LinCommander,
    LinHeaderInjection,
    LinResponder,
    LinResponseInjection,
    compute_checksum,
    make_pid,
)

BAUD = 19_200
BIT = 1e9 / BAUD


async def start(dut, baud=BAUD, ppm=0, jitter_ns=0, **checker):
    await settle()
    set_wire(dut, 0)
    for device in range(4):
        pin(dut, 0, device).release()
    await delay(5e9 / baud)
    report = Report()
    listener = LinChecker(pin(dut, 0), report, baud, **checker)
    task = cocotb.start_soon(listener.run())
    return LinCommander(pin(dut, 0, 0), baud, Timebase(ppm, jitter_ns)), listener, report, task


async def stop(*tasks, bits=150, baud=BAUD):
    await delay(bits * 1e9 / baud)
    for task in tasks:
        task.cancel()
    await NullTrigger()


@cocotb.test()
async def numbers_of_the_specification(dut):
    """Example of 2.8.3, and the identifiers of the diagnostic frames of 2.3.3.4."""
    assert compute_checksum([0x4A, 0x55, 0x93, 0xE5], enhanced=False) == 0xE6
    assert compute_checksum([0x55, 0x93, 0xE5], pid=0x4A) == 0xE6
    assert (make_pid(0x3C), make_pid(0x3D)) == (0x3C, 0x7D)


@cocotb.test()
async def every_kind_of_frame_at_the_limits_of_the_clocks(dut):
    """Commander 0.5 % off, responder 14 % off before the synchronization, both with jitter."""
    long = [0x01, 0x06, 0xB2, 0xFF, 0x00, 0xFF, 0x55, 0xAA]
    for baud, master, slave in ((1_000, 4_700, 139_000), (2_400, -4_700, -139_000), (9_600, 4_700, -139_000),
                                (19_200, -4_700, 139_000), (20_000, 4_700, 0)):
        jitter = 0.001 * 1e9 / baud
        commander, checker, report, task = await start(dut, baud, master, jitter, checksum_enhanced={0x25: False})
        responder = LinResponder(pin(dut, 0, 1), baud, Timebase(slave, jitter, seed=2),
                                 publishes={0x12: ([0x11, 0x80], True), 0x3D: (long, False), 0x25: ([0xAA], False)},
                                 listens={0x05: (3, True)})
        responder_task = cocotb.start_soon(responder.run())
        for frame_id, enhanced, data in ((0x12, True, [0x11, 0x80]), (0x3D, None, long), (0x25, False, [0xAA])):
            frame = await commander.request(frame_id, len(data), enhanced)
            assert frame.checksum_ok and frame.data == data, frame
            await delay(2e9 / baud)
        await commander.publish(0x05, [0xDE, 0xAD, 0xBE])
        assert (await commander.request(0x1F, 4)).no_response
        await commander.publish(0x05, [0x00, 0x00, 0x00])
        await stop(task, responder_task, baud=baud)
        report.clean()
        assert [f.frame_id for f in checker.frames] == [0x12, 0x3D, 0x25, 0x05, 0x1F, 0x05]
        assert [f.checksum_ok for f in checker.frames] == [True, True, True, True, False, True]
        assert [f.data for f in responder.received if f.frame_id == 0x05] == [[0xDE, 0xAD, 0xBE], [0, 0, 0]]


@cocotb.test()
async def wake_up_is_not_a_break(dut):
    """2.6.2: a dominant pulse of 250 us to 5 ms, and later the header."""
    for length_ns in (250e3, 5e6):
        commander, checker, report, task = await start(dut)
        node = pin(dut, 0, 1)
        node.open_drain(0)
        await delay(length_ns)
        node.release()
        await delay(100 * BIT)
        await commander.publish(0x05, [0x01])
        await stop(task)
        report.clean()
        assert checker.wake_ups == 1 and len(checker.frames) == 1


@cocotb.test()
async def new_break_ends_the_response(dut):
    """2.3.1.1: a break in the middle of a frame starts another one."""
    commander, checker, report, task = await start(dut)
    responder = LinResponder(pin(dut, 0, 1), listens={0x05: (2, True)})
    responder_task = cocotb.start_soon(responder.run())
    await commander.send_header(0x05)
    await commander.publish(0x05, [0x12, 0x34])
    await stop(task, responder_task)
    report.clean()
    assert [f.data for f in checker.frames] == [[], [0x12, 0x34]]
    assert responder.received[-1].checksum_ok


@cocotb.test()
async def commander_does_not_wait_for_ever(dut):
    commander, _, _, task = await start(dut)
    assert (await commander.request(0x12, 8)).no_response
    pin(dut, 0, 1).open_drain(0)
    frame = await commander.request(0x12, 8)
    assert not frame.checksum_ok
    await stop(task)


async def broken(dut, rule, header=None, response=None, data=(0x42, 0x55), ppm=0, **checker):
    commander, _, report, task = await start(dut, ppm=ppm, **checker)
    await commander.publish(0x10, data, header=header, response=response)
    await stop(task)
    report.expect(rule)


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    header, response = LinHeaderInjection, LinResponseInjection
    await broken(dut, "LIN-BRK-LEN", header(break_bits=12.8))
    await broken(dut, "LIN-BRK-DELIM", header(delimiter_bits=0.9))
    await broken(dut, "LIN-SYNC", header(sync=0x54))
    await broken(dut, "LIN-MASTER-CLK", ppm=6_000)
    await broken(dut, "LIN-MASTER-CLK", ppm=-6_000)
    await broken(dut, "LIN-PID-PARITY", header(pid_flip=0x40))
    await broken(dut, "LIN-HDR-TIME", header(space_bits=12.8))
    await broken(dut, "LIN-FRAME-ERR", response=response(framing_error_byte=0, inter_byte_bits=1.0))
    await broken(dut, "LIN-SPACE", response=response(inter_byte_bits=-0.3))
    await broken(dut, "LIN-SLAVE-CLK", response=response(clock_ppm=21_000))
    await broken(dut, "LIN-SLAVE-CLK", response=response(clock_ppm=-21_000))
    await broken(dut, "LIN-RESP-TIME", response=response(space_bits=12.2))
    await broken(dut, "LIN-DATA-LEN", data=(0x42,), response=response(omit_checksum=True))
    await broken(dut, "LIN-DATA-LEN", data_lengths={0x10: 3})
    await broken(dut, "LIN-CHKSUM", response=response(checksum_flip=0x01))


@cocotb.test()
async def responder_ignores_wrong_headers(dut):
    """2.3.1.3 and 2.7: no answer to a wrong parity, a missing stop bit or a wrong sync field."""
    commander, _, _, task = await start(dut)
    responder = LinResponder(pin(dut, 0, 1), publishes={0x12: ([0x01], True)})
    responder_task = cocotb.start_soon(responder.run())
    for wrong in (LinHeaderInjection(pid_flip=0x80), LinHeaderInjection(pid_framing_error=True),
                  LinHeaderInjection(break_bits=10.0)):
        assert (await commander.request(0x12, 1, header=wrong)).no_response, wrong
        await delay(20 * BIT)
    assert (await commander.request(0x12, 1)).checksum_ok
    await stop(task, responder_task)
