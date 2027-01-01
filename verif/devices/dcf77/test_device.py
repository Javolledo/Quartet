"""The two ends against each other, and one mistake on purpose for each rule of the checker.

    .venv/bin/python verif/devices/dcf77/test_device.py
"""
import datetime as dt
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import cocotb  # noqa: E402
from cocotb.triggers import NullTrigger  # noqa: E402

from common import Report, Timebase, delay, pin, run_self_test, set_wire, settle  # noqa: E402
from device import (  # noqa: E402
    Dcf77Checker,
    Dcf77Receiver,
    Dcf77Transmitter,
    Time,
    bits_to_bytes,
    bytes_to_bits,
)

S = 1e9
NOON = dt.datetime(2027, 1, 1, 12, 34)


def minutes(count, first=NOON, **flags):
    return [Time.of(first + dt.timedelta(minutes=i), **flags) for i in range(count)]


def flip(bits, *places):
    return tuple(bit ^ (i in places) for i, bit in enumerate(bits))


def put(time, first, values, parity):
    """time.bits() with other values from bit `first`, and the parity bit changed to fit."""
    bits = list(time.bits())
    changed = sum(a != b for a, b in zip(bits[first:], values))
    bits[first:first + len(values)] = values
    bits[parity] ^= changed % 2
    return tuple(bits)


async def start(dut, ppm=0, jitter_ns=0, second_ns=S, active=1, **checker):
    await settle()
    set_wire(dut, 0, pull=int(not active))
    for device in range(4):
        pin(dut, 0, device).release()
    await delay(1000)
    report = Report()
    listener = Dcf77Checker(pin(dut, 0), report, second_ns, active, **checker)
    task = cocotb.start_soon(listener.run())
    sender = Dcf77Transmitter(pin(dut, 0, 0), Timebase(ppm, jitter_ns), second_ns, active=active)
    return sender, listener, report, task


async def stop(*tasks, second_ns=S):
    await delay(3 * second_ns)
    for task in tasks:
        task.cancel()
    await NullTrigger()


@cocotb.test()
async def bits_of_the_standard(dut):
    """The minute and hour of the example 19.35 h of the U4221B data sheet, page 8, and places of TF.583-5 Figure 7."""
    time = Time.of(dt.datetime(2027, 1, 1, 19, 35))
    bits = time.bits()
    assert "".join(map(str, bits[20:36])) == "1" "1010110" "0" "100110" "1"
    assert "".join(map(str, bits[36:59])) == "100000" "101" "10000" "11100100" "0"
    assert (len(bits), bits[0], bits[17], bits[18]) == (59, 0, 0, 1)
    summer = Time.of(dt.datetime(2028, 7, 9, 23, 59), cest=True, change=True, leap=True, call=True, civil=0x2A5C)
    assert Time.from_bits(summer.bits()) == summer and summer.bits()[15:20] == (1, 1, 1, 0, 1)
    assert bits_to_bytes(bytes_to_bits(b"\x00\xa5\xff")) == b"\x00\xa5\xff"


@cocotb.test()
async def minutes_with_clocks_off(dut):
    """Sender 500 ppm off with jitter, receiver 1 % off, three minutes over midnight and a new year."""
    times = minutes(3, dt.datetime(2026, 12, 31, 23, 58))
    for ppm, receiver_ppm in ((500, -10_000), (-500, 10_000)):
        sender, checker, report, task = await start(dut, ppm, 200_000)
        receiver = Dcf77Receiver(pin(dut, 0), timebase=Timebase(receiver_ppm))

        async def read():
            return [await receiver.receive_minute(200 * S) for _ in times]

        reader = cocotb.start_soon(read())
        await delay(1000)
        await sender.sync()
        for time in times:
            await sender.send_minute(time)
        assert [Time.from_bits(bits) for bits in await reader] == times
        await stop(task)
        report.clean()
        assert checker.minutes == [time.bits() for time in times]


@cocotb.test()
async def short_seconds_and_inverted_wire(dut):
    for active, second_ns in ((1, 100_000), (0, 100_000)):
        sender, checker, report, task = await start(dut, second_ns=second_ns, active=active)
        receiver = Dcf77Receiver(pin(dut, 0), second_ns, active=active)
        reader = cocotb.start_soon(receiver.receive_minute(100 * second_ns))
        await delay(1000)
        await sender.sync()
        await sender.send_minute(minutes(1)[0])
        assert await reader == minutes(1)[0].bits()
        await stop(task, second_ns=second_ns)
        report.clean()
        assert len(checker.minutes) == 1


@cocotb.test()
async def free_bytes_and_free_pulses(dut):
    data = bytes(range(0x40, 0x4B))                    # 88 bits: two minutes
    sender, checker, report, task = await start(
        dut, ignore=("DCF-M", "DCF-S", "DCF-ZONE", "DCF-P1", "DCF-P2", "DCF-P3", "DCF-RANGE", "DCF-DATE"))
    receiver = Dcf77Receiver(pin(dut, 0))

    async def read():
        return await receiver.receive_minute(100 * S) + await receiver.receive_minute(100 * S)

    reader = cocotb.start_soon(read())
    await delay(1000)
    await sender.sync()
    await sender.send_bytes(data)
    assert bits_to_bytes(await reader)[:len(data)] == data
    await stop(task)
    report.clean()
    raw = cocotb.start_soon(Dcf77Receiver(pin(dut, 0)).receive_bits(3, 20 * S))
    await delay(1000)
    await sender.send_bits((1, 0, 1))
    assert await raw == (1, 0, 1)


@cocotb.test()
async def leap_second_and_summer_time(dut):
    """PTB and TF.583-5: 61 s, 0 in second 59; and CET to CEST at 02:00 with A1."""
    leap = [Time.of(dt.datetime(2029, 1, 1, 1, 0), leap=True), Time.of(dt.datetime(2029, 1, 1, 1, 1))]
    spring = [Time.of(dt.datetime(2027, 3, 28, 1, 59), change=True),
              Time.of(dt.datetime(2027, 3, 28, 3, 0), cest=True, change=True),
              Time.of(dt.datetime(2027, 3, 28, 3, 1), cest=True)]
    for times, leaps in ((leap, (True, False)), (spring, (False, False, False))):
        sender, checker, report, task = await start(dut)
        await sender.sync()
        for time, second in zip(times, leaps):
            await sender.send_minute(time, second)
        await stop(task)
        report.clean()
        assert [len(m) for m in checker.minutes] == [59 + second for second in leaps]


async def broken(dut, rule, *sent, widths_ms=(100, 200), ppm=0, then=None):
    """sent: bits of the minutes. then: what else to do with the sender."""
    sender, _, report, task = await start(dut, ppm)
    sender.widths_ms = widths_ms
    await sender.sync()
    for bits in sent:
        await sender.send_bits(bits)
    if then:
        await then(sender)
    await stop(task)
    report.expect(rule)


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    time = minutes(1)[0]                               # Friday 2027-01-01 12:34 CET
    good, after = time.bits(), minutes(2)[1].bits()
    for widths in ((49, 200), (111, 200), (100, 149), (100, 231)):
        await broken(dut, "DCF-WIDTH", good, widths_ms=widths)

    async def stuck(sender):
        await sender.pulse(1500, 2000)

    await broken(dut, "DCF-WIDTH", then=stuck)
    for period in (998.5, 1001.5, 1500, 3500):
        async def off(sender, period=period):
            await sender.pulse(100, period)
            await sender.pulse(100)

        await broken(dut, "DCF-PERIOD", then=off)
    await broken(dut, "DCF-PERIOD", good, ppm=1_100)
    await broken(dut, "DCF-PERIOD", good, ppm=-1_100)
    await broken(dut, "DCF-LENGTH", good[:58], after)

    async def no_marker(sender):
        for _ in range(70):
            await sender.pulse(100)

    await broken(dut, "DCF-LENGTH", then=no_marker)
    await broken(dut, "DCF-LEAP", good + (0,))                                      # A2 not set
    await broken(dut, "DCF-LEAP", Time.of(NOON.replace(minute=0), leap=True).bits() + (1,))
    await broken(dut, "DCF-LEAP", Time.of(NOON, leap=True).bits() + (0,))           # not the end of an hour
    await broken(dut, "DCF-M", flip(good, 0))
    await broken(dut, "DCF-S", flip(good, 20))
    await broken(dut, "DCF-ZONE", flip(good, 17))
    await broken(dut, "DCF-ZONE", flip(good, 18))
    await broken(dut, "DCF-P1", flip(good, 28))
    await broken(dut, "DCF-P2", flip(good, 35))
    await broken(dut, "DCF-P3", flip(good, 58))
    await broken(dut, "DCF-RANGE", put(time, 21, (0, 1, 0, 1, 1, 1, 0), 28))        # units 10
    await broken(dut, "DCF-RANGE", put(time, 29, (0, 0, 1, 0, 0, 1), 35))           # hour 24
    await broken(dut, "DCF-RANGE", put(time, 42, (0, 0, 0), 58))                    # weekday 0
    await broken(dut, "DCF-DATE", put(time, 42, (0, 0, 1), 58))                     # Thursday
    await broken(dut, "DCF-DATE", Time(34, 12, 30, 2, 2, 27).bits())                # 30 February
    await broken(dut, "DCF-NEXT", good, good)
    await broken(dut, "DCF-NEXT", good, minutes(3)[2].bits())
    await broken(dut, "DCF-NEXT", Time.of(dt.datetime(2027, 3, 28, 1, 59)).bits(),  # no A1
                 Time.of(dt.datetime(2027, 3, 28, 3, 0), cest=True).bits())


@cocotb.test()
async def receiver_does_not_wait_for_ever(dut):
    sender, _, _, task = await start(dut)
    receiver = Dcf77Receiver(pin(dut, 0))
    assert await receiver.receive_minute(5 * S) is None
    assert await receiver.receive_bits(1, 5 * S) == ()
    reader = cocotb.start_soon(receiver.receive_bits(2, 10 * S))
    await delay(1000)
    await sender.pulse(30)
    await sender.pulse(135)
    assert await reader == (None, None)
    await stop(task)


if __name__ == "__main__":
    run_self_test(HERE, "test_device")
