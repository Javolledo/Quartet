"""The programs of examples/dcf77 meet the receiver and the transmitter of verif/devices/dcf77.

The chip runs at 60 kHz, so that the seconds on the wire are seconds and three minutes do not take half an hour of computer."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "dcf77")]

import dcf77 as lib                                                                         # noqa: E402
from bench import Chip                                                                      # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.dcf77 import device as dev                                                     # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from traffic import MINUTES                                                                 # noqa: E402

HZ = 60_000
SECOND = 1e9
TIMES = [dev.Time.of(when, civil=civil, call=bool(call)) for when, civil, call in MINUTES]
WANT = [lib.Minute(when.year % 100, when.month, when.day, when.hour, when.minute, info=civil, call=bool(call),
                   weekday=when.isoweekday()) for when, civil, call in MINUTES]


def slow(dut, wire):
    return Chip(dut, {wire: 0}, hz=HZ, host_hz=HZ / 6)


async def sender(dut, spoil=False):
    board = Board()
    lib.add(board, role="send", hz=HZ)
    async with slow(dut, "uio0") as chip:
        chip.pull("uio0", 0)
        receiver = dev.Dcf77Receiver(chip.wire("uio0"))
        checker = dev.Dcf77Checker(chip.wire("uio0"), chip.report)
        await chip.load(board, longest=3)
        chip.spawn(checker.run())
        heard = []

        async def listen():
            for _ in TIMES:
                heard.append(await receiver.receive_minute())
        task = chip.spawn(listen())
        want = list(WANT)
        if spoil:
            want[1] = want[1]._replace(info=want[1].info ^ 1 << 6)
        await chip.host(lambda link: lib.Dcf77Sender(link, hz=HZ).send(want))
        await task
        await delay(3 * SECOND)
        assert [list(minute) for minute in checker.minutes] == [list(minute) for minute in heard]
        chip.report.clean()
        return [dev.Time.from_bits(minute) for minute in heard]


@cocotb.test()
async def chip_sends(dut):
    assert await sender(dut) == TIMES


@cocotb.test()
async def sender_wrong_bit(dut):
    """One of the free bits is wrong, which breaks no rule, and the comparison notices."""
    assert await sender(dut, spoil=True) != TIMES


async def receiver(dut, **transmitter):
    board = Board()
    lib.add(board, role="receive", hz=HZ)
    async with slow(dut, "ui3") as chip:
        sender = dev.Dcf77Transmitter(chip.wire("ui3", 0), **transmitter)
        checker = dev.Dcf77Checker(chip.wire("ui3"), chip.report)
        await chip.load(board, longest=3)
        chip.spawn(checker.run())
        await delay(2 * SECOND)
        await sender.sync()
        for time in TIMES:
            await sender.send_minute(time)
        await delay(3 * SECOND)
        got = await chip.host(lambda link: lib.Dcf77Receiver(link, hz=HZ).receive())
        assert len(checker.minutes) == len(TIMES)
        chip.report.clean()
        good = [item for item in got if item.minute is not None]
        assert [item.minute for item in good] == WANT, got
        assert all(not item.errors for item in good), got


@cocotb.test()
async def chip_receives(dut):
    """The other end is 100 ppm fast and has 0.3 ms of jitter at each edge."""
    await receiver(dut, timebase=Timebase(ppm=100, jitter_ns=300_000))


@cocotb.test()
async def chip_receives_short_and_long(dut):
    """The shortest and the longest pulses that the checker allows, as receiver modules make them."""
    await receiver(dut, widths_ms=(52, 228))
