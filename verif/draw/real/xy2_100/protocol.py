"""The programs of examples/xy2_100 meet the scan head and the controller of verif/devices/xy2_100."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "xy2_100")]

import xy2_100 as xy                                                                        # noqa: E402
from bench import Chip                                                                      # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.xy2_100 import device as dev                                                   # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from traffic import BACK, FRAMES                                                            # noqa: E402

NAMES = ("clk", "sync", "x", "y", "x_status", "y_status")


def bench(dut, pins):
    chip = Chip(dut, {pins[name]: wire for wire, name in enumerate(NAMES)})
    chip.pull(pins["clk"], 0)
    return chip


def words(frame):
    """A frame for the device: two Word."""
    return tuple(dev.pos16(v) if kind == "position" else dev.command(*v) for kind, v in frame)


def fields(frame):
    """The same for the driver of the chip."""
    return tuple(v if kind == "position" else xy.command(*v) for kind, v in frame)


async def controller(dut, spoil=False):
    """The chip sends the frames. Returns the status words that it gives to the host, one for each frame."""
    board, pins = Board(), xy.CONTROLLER_PINS
    xy.add_controller(board, repeat=False)
    async with bench(dut, pins) as chip:
        status = [dev.Status(value) for value in BACK]
        if spoil:
            status[3] = dev.Status(BACK[3] ^ 0x0400)
        data = [chip.wire(pins[n]) for n in ("x", "y")]
        head = dev.Receiver(chip.wire(pins["clk"]), chip.wire(pins["sync"]), data, chip.wire(pins["x_status"], 0), status)
        chip.wire(pins["y_status"], 0).drive(0)
        checker = dev.Checker(chip.wire(pins["clk"]), chip.wire(pins["sync"]), data, chip.report, modes=("pos16", "command"))
        chip.spawn(head.run())
        chip.spawn(checker.run())
        await chip.load(board)

        def talk(link):
            port = xy.Controller(link)
            port.send([fields(frame) for frame in FRAMES])
            return port.receive(len(FRAMES), "raw")
        got = await chip.host(talk)
        await delay(20_000)
        assert head.frames == [words(frame) for frame in FRAMES]
        assert checker.frames == head.frames and head.errors == 0
        chip.report.clean()
        assert [x >> 18 for x, _ in got] == [0b01] * len(FRAMES)
        return [x >> 2 & 0xFFFF for x, _ in got]


@cocotb.test()
async def chip_controller(dut):
    """Positions and commands on both axes."""
    await controller(dut)


@cocotb.test()
async def controller_status(dut):
    """What the head answers meanwhile. The manual of Novanta (SMC, 10.5) has 001, 16 bits and the parity. The program has
    01, 16 bits and 00 of Raylase. It is the same wire: one counts the clocks from the edge before. The parity is not read."""
    assert await controller(dut) == BACK


@cocotb.test()
async def controller_wrong_bit(dut):
    """One bit of one status is wrong, and the comparison notices."""
    assert await controller(dut, spoil=True) != BACK


async def head(dut, **wires):
    """The chip gives the host the frames. Returns the status words that the controller reads, and the rules broken."""
    board, pins = Board(), xy.HEAD_PINS
    xy.add_head(board)                                  # its first status, before the host says anything, is 0
    async with bench(dut, pins) as chip:
        sender = dev.Transmitter(chip.wire(pins["clk"], 0), chip.wire(pins["sync"], 0),
                                 [chip.wire(pins[n], 0) for n in ("x", "y")], status=chip.wire(pins["x_status"]), **wires)
        sender.idle()
        await chip.load(board)
        await chip.host(lambda link: xy.Head(link).send_status([(value, value) for value in BACK[1:]], "16"))
        checker = dev.Checker(chip.wire(pins["clk"]), chip.wire(pins["sync"]), [chip.wire(pins[n]) for n in ("x", "y")],
                              chip.report, status=chip.wire(pins["x_status"]), modes=("pos16", "command"))
        chip.spawn(checker.run())
        await delay(5_000)
        heard = await sender.send([words(frame) for frame in FRAMES])
        await sender.send_bits([1], [[0], [0]])         # sigrok gives a frame at the next rising edge
        got = await chip.host(lambda link: xy.Head(link).receive(len(FRAMES)))
        assert got == list(FRAMES)
        broken = sorted({v.rule for v in chip.report.violations})
        assert not [rule for rule in broken if not rule.startswith("XY-STATUS")], broken
        return heard, broken


@cocotb.test()
async def chip_head(dut):
    """Positions and commands on both axes, with a clock that is off by 100 ppm."""
    await head(dut, timebase=Timebase(ppm=100))


@cocotb.test()
async def head_status(dut):
    """Its status, read by a controller of Novanta. Without parity: the chip sends 0 in its place."""
    heard, broken = await head(dut)
    print("rules of the checker:", broken)
    assert heard[1:] == [dev.Status(value) for value in BACK[1:]]
