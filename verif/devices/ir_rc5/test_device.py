"""The models against each other, and one mistake on purpose for each rule of the checker."""
import cocotb

from common import Report, Timebase, delay, pin, set_wire, settle
from device import (BIT_NS, CARRIER_NS, HALF_NS, Rc5Behaviour, Rc5Checker, Rc5Error, Rc5Frame, Rc5Receiver,
                    Rc5Transmitter, segments)

FRAMES = [Rc5Frame(0, 0), Rc5Frame(31, 63, 1), Rc5Frame(5, 53), Rc5Frame(21, 42, 1), Rc5Frame(10, 21),
          Rc5Frame(0, 64), Rc5Frame(31, 127, 1), Rc5Frame(5, 0x55)]
QUIET_NS = 5e6


async def start(dut, behaviour=None, timebase=None, receiver_time=None, polarity=None, carrier=False, **checker):
    await settle()
    idle = int(polarity == "active-low" or polarity is None and not carrier)
    set_wire(dut, 0, pull=idle)
    for number in range(4):
        pin(dut, 0, number).release()
    await delay(QUIET_NS)
    report = Report()
    sender = Rc5Transmitter(pin(dut, 0, 0), timebase, behaviour, polarity, carrier)
    sender.idle()
    receiver = Rc5Receiver(pin(dut, 0), receiver_time, polarity, carrier)
    listener = Rc5Checker(pin(dut, 0), report, polarity, carrier, **checker)
    await delay(1)
    tasks = [cocotb.start_soon(receiver.run()), cocotb.start_soon(listener.run())]
    return sender, receiver, listener, report, tasks


async def stop(tasks):
    await delay(QUIET_NS)
    for task in tasks:
        task.cancel()
    await delay(1)


async def transfer(dut, frames=FRAMES, **kwargs):
    sender, receiver, listener, report, tasks = await start(dut, **kwargs)
    for frame in frames:
        await sender.send(frame)
    await stop(tasks)
    report.clean()
    assert receiver.frames == frames, (receiver.frames, receiver.errors)
    assert listener.frames == frames and not receiver.errors, receiver.errors


@cocotb.test()
async def the_bits_of_a_frame(dut):
    """Address 5, command 53: the example of SB-Projects."""
    assert Rc5Frame(5, 53).bits == [1, 1, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1]
    assert Rc5Frame(5, 53 + 64).bits == [1, 0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1, 0, 1]
    for frame in FRAMES:
        assert Rc5Frame.from_bits(frame.bits) == frame


@cocotb.test()
async def both_polarities_and_the_carrier(dut):
    await transfer(dut)
    await transfer(dut, polarity="active-high")
    await transfer(dut, carrier=True)
    await transfer(dut, FRAMES[:3], carrier=True, polarity="active-low")


@cocotb.test()
async def clock_off_jitter_and_demodulator_at_the_same_time(dut):
    """4 % of clock error both ways, 50 us of jitter, marks 111 us (4 carrier periods) too long or too short."""
    for ppm in (-40_000, 40_000):
        for stretch in (-111e3, 111e3):
            await transfer(dut, behaviour=Rc5Behaviour(stretch_ns=stretch), timebase=Timebase(ppm, 50e3, seed=3))
    for ppm in (-40_000, 40_000):
        await transfer(dut, receiver_time=Timebase(ppm, 20e3))
    for alternate in (-60e3, 60e3):
        await transfer(dut, behaviour=Rc5Behaviour(alternate_ns=alternate))
    await transfer(dut, carrier=True, behaviour=Rc5Behaviour(duty=0.33), timebase=Timebase(15_000, 20e3))
    await transfer(dut, carrier=True, timebase=Timebase(-15_000, 20e3))


@cocotb.test()
async def keys_repeat_and_toggle(dut):
    sender, receiver, listener, report, tasks = await start(dut, held=True)
    sent = [await sender.press(0, 16, frames=3), await sender.press(0, 16, frames=2), await sender.press(20, 53)]
    await stop(tasks)
    report.clean()
    assert [frame.toggle for frame in sent] == [0, 1, 0]
    assert receiver.frames == listener.frames == [sent[0]] * 3 + [sent[1]] * 2 + [sent[2]]


def changed(frame, number, length_ns):
    parts = segments(frame.halves)
    parts[number][1] = length_ns
    return parts


async def broken(dut, rule, parts=None, frames=1, carrier=False, held=False, **behaviour):
    sender, _, _, report, tasks = await start(dut, Rc5Behaviour(**behaviour), carrier=carrier, held=held)
    for _ in range(frames):
        if parts is None:
            await sender.send(Rc5Frame(5, 53))
        else:
            await sender.send_segments(parts)
    await stop(tasks)
    report.expect(rule)


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    frame = Rc5Frame(5, 53)                      # segments: 0 silence, 1 mark, 2 silence, 3 mark, all of half a bit
    for number in (2, 3):
        await broken(dut, "RC5-HALF", changed(frame, number, 600e3))
        await broken(dut, "RC5-HALF", changed(frame, number, 1190e3))
    ones = Rc5Frame(31, 63, 1)                   # 14 ones: every even segment starts between two bits
    whole = next(n for n, (_, ns) in enumerate(segments(frame.halves)) if ns > HALF_NS)
    await broken(dut, "RC5-FULL", changed(frame, whole, 1300e3))
    await broken(dut, "RC5-BIPHASE", changed(ones, 2, BIT_NS))
    await broken(dut, "RC5-STUCK", changed(frame, 3, 3e6))
    await broken(dut, "RC5-LEN", segments(frame.halves[:20]))
    await broken(dut, "RC5-LEN", segments(frame.halves[:26]))
    await broken(dut, "RC5-LEN", segments(frame.halves + [False, True]))
    await broken(dut, "RC5-LEN", segments(frame.halves + [True, False]))
    await broken(dut, "RC5-RATE", half_ns=HALF_NS * 1.08)
    await broken(dut, "RC5-RATE", half_ns=HALF_NS * 0.92)
    await broken(dut, "RC5-PERIOD", frames=2, period_ns=100e6)
    await broken(dut, "RC5-REPEAT", frames=2, held=True, period_ns=130e6)
    for hz in (34e3, 38e3):
        await broken(dut, "RC5-CARRIER", carrier=True, carrier_ns=1e9 / hz)
    for duty in (0.1, 0.6):
        await broken(dut, "RC5-DUTY", carrier=True, duty=duty)
    for pulses in (28, 36):
        await broken(dut, "RC5-BURST", carrier=True, pulses=pulses)
    await broken(dut, "RC5-STUCK", [[False, HALF_NS], [True, 3e6]], carrier=True, carrier_ns=CARRIER_NS)


def turned_over(frame, at_ns, length_ns):
    """The segments of the frame with exactly this time turned over: a pulse, or a part of the frame that is lost."""
    cuts = sorted({at_ns, at_ns + length_ns, *(n * HALF_NS for n in range(29))})
    parts = []
    for first, last in zip(cuts, cuts[1:]):
        middle = (first + last) / 2
        number = int(middle // HALF_NS)
        on = (number < 28 and frame.halves[number]) != (at_ns <= middle < at_ns + length_ns)
        if parts and parts[-1][0] == on:
            parts[-1][1] += last - first
        else:
            parts.append([on, last - first])
    return parts


@cocotb.test()
async def a_pulse_anywhere_gives_no_wrong_frame(dut):
    """Up to more than half a bit. A whole bit turned over is another frame: RC-5 has no parity."""
    frame = Rc5Frame(5, 53)
    for length_ns in (100, 20e3, 500e3, 889e3, 1100e3):
        for number in range(108):
            sender, receiver, listener, report, tasks = await start(dut)
            await sender.send_segments(turned_over(frame, 100e3 + number * 223e3, length_ns))
            await stop(tasks)
            assert all(got == frame for got in receiver.frames + listener.frames), (length_ns, number, listener.frames)
            assert report.violations or listener.frames == [frame], (length_ns, number)


@cocotb.test()
async def the_receiver_refuses_what_is_no_frame(dut):
    sender, receiver, _, _, tasks = await start(dut)
    for task in tasks:
        task.cancel()
    await delay(1)
    frame = Rc5Frame(5, 53)
    for parts in (segments(frame.halves[:20]), segments(frame.halves + [False, True]), changed(frame, 3, 3e6)):
        job = cocotb.start_soon(sender.send_segments(parts))
        try:
            await receiver.receive()
        except Rc5Error:
            pass
        else:
            raise AssertionError(f"taken: {parts}")
        await job
    job = cocotb.start_soon(sender.send(frame))
    assert await receiver.receive() == frame
    await job
    try:
        await receiver.receive(1e6)
    except TimeoutError:
        return
    raise AssertionError("a frame from a silent wire")
