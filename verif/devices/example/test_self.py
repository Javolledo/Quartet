import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Timer

from common import Report, Timebase, pin, set_wire, settle
from device import check, generate


@cocotb.test()
async def square_wave_in_limits(dut):
    await settle()
    report = Report()
    task = cocotb.start_soon(check(pin(dut, 0), report, 500, 0.01, 50))
    await generate(pin(dut, 0, 1), Timebase(ppm=2000, jitter_ns=1), 500, 60)
    assert task.done()
    report.clean()


@cocotb.test()
async def slow_square_wave_is_reported(dut):
    await settle()
    report = Report()
    cocotb.start_soon(check(pin(dut, 0), report, 500, 0.01, 50))
    await generate(pin(dut, 0, 1), Timebase(ppm=-20000), 500, 60)
    report.expect("EX-1")


@cocotb.test()
async def fight_between_two_drivers_is_seen(dut):
    await settle()
    pin(dut, 1, 0).drive(0)
    pin(dut, 1, 1).drive(1)
    await Timer(1, "ns")
    try:
        pin(dut, 1).read()
    except AssertionError:
        return
    raise AssertionError("the fight was not seen")


@cocotb.test()
async def released_wire_rises_slowly(dut):
    await settle()
    set_wire(dut, 2, rise_ns=300)
    a = pin(dut, 2, 0)
    a.drive(0)
    await Timer(1000, "ns")
    a.release()
    start = get_sim_time("ns")
    await a.rising()
    assert abs(get_sim_time("ns") - start - 300) < 0.01
    a.drive(0)                                   # driven down at once
    await Timer(1, "ns")
    assert a.read() == 0
    a.release()
    await Timer(100, "ns")
    a.drive(0)                                   # released for less than its rise time: it never gets high
    await Timer(500, "ns")
    assert a.read() == 0
    a.drive(1)                                   # driven up at once
    await Timer(1, "ns")
    assert a.read() == 1


@cocotb.test()
async def wire_with_pull_down(dut):
    await settle()
    set_wire(dut, 3, pull=0)
    b = pin(dut, 3, 0)
    b.drive(1)
    await Timer(5, "ns")
    assert b.read() == 1
    b.release()
    await Timer(5, "ns")
    assert b.read() == 0


@cocotb.test()
async def wire_released_high_stays_high(dut):
    """The wire was already up, so letting it go must not move it, not even for an instant."""
    await settle()
    a = pin(dut, 4, 0)
    for rise_ns in (0, 300):
        set_wire(dut, 4, rise_ns=rise_ns)
        for wait_ns in (1, 1000):                # released before and after the rise time of the wire
            a.drive(0)
            await Timer(1000, "ns")
            a.drive(1)
            await Timer(wait_ns, "ns")
            moved = cocotb.start_soon(edge(a))
            a.release()
            await Timer(1000, "ns")
            assert not moved.done(), f"the wire moved, rise {rise_ns} ns, driven for {wait_ns} ns"
            moved.cancel()


async def edge(wire):
    await wire.change()


@cocotb.test()
async def long_waits_keep_their_picoseconds(dut):
    """Delays that a float in nanoseconds cannot hold exactly."""
    await settle()
    start = get_sim_time("ps")
    await Timebase(ppm=0).wait(1053286.853)
    assert get_sim_time("ps") - start == 1053286853
    set_wire(dut, 5, pull=0)
    await Timer(1, "ns")
    start = get_sim_time("ps")
    assert not await pin(dut, 5).wait_level(1, timeout_ns=1053286.853)
    assert get_sim_time("ps") - start == 1053286853


@cocotb.test()
async def who_drives_can_be_seen(dut):
    """A wire driven to the level of its resistor looks released. `used` tells them apart."""
    await settle()
    listener, a, b = pin(dut, 6), pin(dut, 6, 0), pin(dut, 6, 1)
    assert int(listener.used.value) == 0
    a.drive(1)
    b.drive(1)
    await Timer(1, "ns")
    assert (listener.read(), int(listener.used.value)) == (1, 0b11)
    a.release()
    await Timer(1, "ns")
    assert int(listener.used.value) == 0b10
