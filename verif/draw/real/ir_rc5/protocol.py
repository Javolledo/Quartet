"""The program of examples/ir_rc5 meets the remote control of verif/devices/ir_rc5."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "ir_rc5")]

from bench import Chip                                                                      # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.ir_rc5.device import Rc5Behaviour, Rc5Checker, Rc5Frame, Rc5Receiver, Rc5Transmitter      # noqa: E402,F401
from drawn import Fields                                                                    # noqa: E402
from ir_rc5 import Rc5, add                                                                 # noqa: E402
from quartet.board import Board                                                             # noqa: E402

HZ = 3_600_000                  # the same program with a slow clock: 113.8 ms for each frame
PINS = {"uo0": 0, "uio0": 1, "ui3": 2}


def frames():
    bits = Fields("ir_rc5")
    return [(bits.take(5), bits.take(6), bits.take(1)) for _ in range(21)]


FRAMES = frames()


def read(frame):
    return frame.address, frame.command, frame.toggle


@cocotb.test()
async def chip_sends(dut):
    """The two outputs, with and without carrier."""
    board = Board()
    add(board, hz=HZ)
    chip = Chip(dut, PINS, hz=HZ, host_hz=HZ / 8)
    async with chip:
        await chip.load(board)
        ends = []
        for pin, carrier, polarity in (("uo0", True, "active-high"), ("uio0", False, "active-low")):
            checker = Rc5Checker(chip.wire(pin), chip.report, polarity=polarity, carrier=carrier)
            receiver = Rc5Receiver(chip.wire(pin), polarity=polarity, carrier=carrier)
            chip.spawn(checker.run())
            chip.spawn(receiver.run())
            ends.append((checker, receiver))
        await chip.host(lambda link: Rc5(link).send(FRAMES))
        await delay(len(FRAMES) * 114e6 + 5e6)
        for checker, receiver in ends:
            assert [read(f) for f in receiver.frames] == FRAMES, receiver.errors
            assert [read(f) for f in checker.frames] == FRAMES
        chip.report.clean()


async def listen(dut, carrier, ppm, spoil=None):
    board = Board()
    add(board, hz=HZ, active="high" if carrier else "low")
    chip = Chip(dut, PINS, hz=HZ, host_hz=HZ / 8)
    if carrier:
        chip.pull("ui3", 0)
    async with chip:
        remote = Rc5Transmitter(chip.wire("ui3", 0), Timebase(ppm=ppm), polarity="active-high" if carrier else "active-low",
                                carrier=carrier)
        remote.idle()
        await chip.load(board)
        for number, frame in enumerate(FRAMES):
            levels = list(Rc5Frame(*frame).halves)
            if number == spoil:
                levels[10:12] = levels[10:12][::-1]             # one bit turned over
            await remote.send_halves(levels)
            await delay(85e6)
        await delay(5e6)
        got = await chip.host(lambda link: [tuple(f) for f in Rc5(link).receive()])
    return got


@cocotb.test()
async def chip_receives(dut):
    """From an infrared receiver, 1 % slow."""
    assert await listen(dut, False, 10_000) == FRAMES


@cocotb.test()
async def chip_receives_carrier(dut):
    """The bursts themselves, 1 % fast."""
    assert await listen(dut, True, -10_000) == FRAMES


@cocotb.test()
async def wrong_bit(dut):
    """The comparison notices one wrong bit in one frame."""
    got = await listen(dut, False, 0, spoil=6)
    assert got != FRAMES and len(got) == len(FRAMES) and sum(a != b for a, b in zip(got, FRAMES)) == 1
