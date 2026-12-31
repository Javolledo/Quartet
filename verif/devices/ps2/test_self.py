"""The models against each other, and one mistake on purpose for each rule of the checker."""
import cocotb

from common import Report, Timebase, delay, pin, set_wire, settle
from device import Ps2Checker, Ps2Device, Ps2DeviceBehaviour, Ps2Host, Ps2HostBehaviour


async def start(dut, device=None, host=None, rise_ns=0, times=(None, None), replies=None):
    await settle()
    for wire in (0, 1):
        set_wire(dut, wire, rise_ns=rise_ns)
        for number in range(4):
            pin(dut, wire, number).release()
    await delay(100e3)
    report = Report()
    checker = Ps2Checker(pin(dut, 0), pin(dut, 1), report)
    keyboard = Ps2Device(pin(dut, 0, 0), pin(dut, 1, 0), times[0], device, replies)
    tasks = [cocotb.start_soon(job.run()) for job in (checker, keyboard)]
    await delay(1)
    return keyboard, Ps2Host(pin(dut, 0, 1), pin(dut, 1, 1), times[1], host), checker, report, tasks


async def stop(tasks, ns=21e6):
    await delay(ns)
    for task in tasks:
        task.cancel()
    await delay(1)


def frames(checker):
    return [(frame.from_host, frame.data) for frame in checker.frames]


@cocotb.test()
async def both_directions_at_the_limits(dut):
    """Slowest and fastest clock, every edge of the device as early and as late as it may be, and the same for the host."""
    behaviours = [Ps2DeviceBehaviour(low, high, setup, 50.1e3, sample, answer, reply)
                  for low, high, setup, sample, answer, reply in (
                      (30.2e3, 30.2e3, 5.2e3, 5.1e3, 1e3, 0), (30.2e3, 30.2e3, 24.7e3, 24.5e3, 9.9e6, 19.8e6),
                      (49.8e3, 49.8e3, 5.2e3, 24.5e3, 1e3, 0), (49.8e3, 49.8e3, 24.7e3, 5.1e3, 9.9e6, 19.8e6))]
    for behaviour in behaviours:
        for host in (Ps2HostBehaviour(60.5e3, 0.1e3), Ps2HostBehaviour(5e6, 29e3)):
            keyboard, computer, checker, report, tasks = await start(
                dut, behaviour, host, 50, (Timebase(1000, 20), Timebase(-1000, 20, seed=2)), {0xFF: [0xFA, 0xAA]})
            keyboard.queue += [0x1C, 0xF0, 0x00]
            for data in (0x1C, 0xF0, 0x00):
                frame = await computer.receive()
                assert frame.data == data and frame.parity_ok and frame.stop_ok
            for data in (0xED, 0x00, 0xFF):
                assert await computer.send(data)
                assert (await computer.receive(25e6)).data == 0xFA
            assert (await computer.receive()).data == 0xAA
            await stop(tasks, 1e6)
            report.clean()
            assert [frame.data for frame in keyboard.received] == [0xED, 0x00, 0xFF]
            assert frames(checker) == [(False, 0x1C), (False, 0xF0), (False, 0x00), (True, 0xED), (False, 0xFA),
                                       (True, 0x00), (False, 0xFA), (True, 0xFF), (False, 0xFA), (False, 0xAA)]


@cocotb.test()
async def host_stops_the_device(dut):
    """In every clock where it may, with and without a byte of its own, and the device sends its byte again."""
    for clocks in range(1, 10):
        for sends in (False, True):
            keyboard, computer, checker, report, tasks = await start(dut)
            keyboard.queue.append(0x5A)
            for _ in range(clocks):
                await computer.clk.falling()
                await computer.clk.rising()
            await delay(10e3)
            if sends:
                assert await computer.send(0xF4)
                assert (await computer.receive()).data == 0xFA
            else:
                await computer.inhibit(100e3)
            assert (await computer.receive()).data == 0x5A
            await stop(tasks, 1e6)
            report.clean()
            assert checker.aborted == 1 and frames(checker)[-1] == (False, 0x5A)


@cocotb.test()
async def inhibit_between_frames(dut):
    """Of any length, also shorter than a clock, and right after the last clock."""
    for length_ns in (1e3, 40e3, 70e3, 5e6):
        keyboard, computer, checker, report, tasks = await start(dut)
        keyboard.queue += [0x1C, 0x1D]
        assert (await computer.receive()).data == 0x1C
        await computer.inhibit(length_ns)
        assert (await computer.receive()).data == 0x1D
        await computer.inhibit(length_ns)
        await stop(tasks, 1e6)
        report.clean()
        assert frames(checker) == [(False, 0x1C), (False, 0x1D)]


@cocotb.test()
async def silence_and_stuck_wires_raise_an_error(dut):
    _, computer, _, _, tasks = await start(dut)
    tasks.pop().cancel()
    for stuck in (None, pin(dut, 0, 2), pin(dut, 1, 2)):
        for action in (computer.receive, lambda: computer.send(0xED)):
            if stuck:
                stuck.open_drain(0)
                await delay(1)
            try:
                await action()
            except TimeoutError:
                continue
            assert stuck is pin(dut, 1, 2), "no error"
        if stuck:
            stuck.release()
    await stop(tasks, 1e6)


@cocotb.test()
async def framing_error_of_the_host(dut):
    """The device gives clocks until DATA is high, acknowledges and asks for the byte again."""
    keyboard, computer, _, report, tasks = await start(dut, host=Ps2HostBehaviour(stop_bit=0))
    await computer.send(0xED)
    assert (await computer.receive()).data == 0xFE and not keyboard.received[0].stop_ok
    await stop(tasks)
    report.expect("PS2-STOP")


async def broken(dut, rule, send=None, host=None, **device):
    keyboard, computer, _, report, tasks = await start(dut, Ps2DeviceBehaviour(**device), Ps2HostBehaviour(**(host or {})))
    keyboard.queue += [0x55, 0x55]
    try:
        if send is None:
            await computer.receive()
            await computer.receive()
        else:
            keyboard.queue.clear()
            await computer.send(send)
            await computer.receive(30e6)
    except TimeoutError:
        pass
    await stop(tasks)
    report.expect(rule)


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    for low_ns in (29e3, 51e3):
        await broken(dut, "PS2-CLK-LO", low_ns=low_ns)
    for high_ns in (29e3, 51e3):
        await broken(dut, "PS2-CLK-HI", high_ns=high_ns)
        await broken(dut, "PS2-CLK-HI", 0xED, high_ns=high_ns)
    await broken(dut, "PS2-SETUP", setup_ns=4e3)
    await broken(dut, "PS2-SETUP", setup_ns=26e3)
    await broken(dut, "PS2-STABLE", 0xED, host=dict(change_ns=43e3), sample_ns=20e3)
    await broken(dut, "PS2-GAP", gap_ns=45e3)
    await broken(dut, "PS2-START", start_bit=1)
    await broken(dut, "PS2-PARITY", parity_flip=1)
    await broken(dut, "PS2-PARITY", 0xED, host=dict(parity_flip=1))
    await broken(dut, "PS2-STOP", stop_bit=0)
    await broken(dut, "PS2-ACK", 0xED, acknowledge=False)
    await broken(dut, "PS2-INHIBIT", 0xED, host=dict(inhibit_ns=50e3))
    await broken(dut, "PS2-REPLY", 0xED, reply_ns=21e6)


@cocotb.test()
async def short_clock_pulse_is_reported_not_fatal(dut):
    """A 500 ns open-drain clock pulse during a frame is reported as PS2-CLK-LO and does not stop the simulation."""
    keyboard, computer, _, report, tasks = await start(dut)
    glitch = pin(dut, 1, 2)
    keyboard.queue.append(0x5A)
    await computer.clk.falling()
    await computer.clk.rising()
    await delay(10e3)
    glitch.open_drain(0)
    await delay(500)
    glitch.release()
    await stop(tasks, 1e6)
    assert any(v.rule == "PS2-CLK-LO" for v in report.violations), report.violations
