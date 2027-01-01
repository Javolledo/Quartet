"""The programs of examples/em4305 meet the tag and the reader of verif/devices/em4305. Field of 125 kHz, bi-phase, RF/32."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "em4305")]

import em4305 as lib                                                                        # noqa: E402
from bench import Chip                                                                      # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.em4305 import device as dev                                                    # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from traffic import HELD, PASSWORD, WRITTEN                                                 # noqa: E402

COMMANDS = [dev.Command(dev.LOGIN, None, PASSWORD)] + [dev.Command(dev.WRITE, *pair) for pair in WRITTEN.items()] \
    + [dev.Command(dev.READ, address) for address in HELD]
CONFIG = dev.Config(carrier=True)                       # the wire is the field itself, a square wave that stops


async def reader(dut, spoil=False):
    """The chip logs in, writes three words and reads three."""
    board = Board()
    lib.add(board, role="reader", pins=("uo0", "uio1"))
    chip = Chip(dut, {"uo0": 0, "uio1": 1})
    chip.pull("uio1", 0)
    async with chip:
        reply = chip.wire("uio1", 0)
        reply.drive(0)
        await chip.load(board)
        tag = dev.Tag(chip.wire("uo0"), reply, CONFIG, Timebase(ppm=100))
        checker = dev.Checker(chip.wire("uo0"), chip.report, CONFIG, chip.wire("uio1"))
        chip.spawn(checker.run())
        heard = []

        async def answers():
            held = iter(HELD.values())
            for command in COMMANDS:
                value = next(held) ^ (1 << 9 if spoil else 0) if command.opcode == dev.READ else None
                heard.append(await tag.answer(dev.Reply(True, value)))
        chip.spawn(answers())

        def talk(link):
            port = lib.Reader(link)
            port.login(PASSWORD)
            for address, value in WRITTEN.items():
                port.write(address, value)
            return [port.read(address) for address in HELD]
        read = await chip.host(talk)
        await delay(4_000_000)
        assert heard == COMMANDS == checker.commands
        assert len(checker.replies) == len(COMMANDS) and all(answer.ok for answer in checker.replies)
        chip.report.clean()
        return read


@cocotb.test()
async def chip_reader(dut):
    assert await reader(dut) == list(HELD.values())


@cocotb.test()
async def reader_wrong_bit(dut):
    """One bit of each answer is wrong, with its parity right, and the comparison notices."""
    assert await reader(dut, spoil=True) != list(HELD.values())


@cocotb.test()
async def chip_tag(dut):
    """The chip is the tag, in the field of a reader whose clock is 100 ppm slow, with 50 ns of jitter."""
    board = Board()
    lib.add(board, role="tag", pins=("uio2", "uo0"), words={2: PASSWORD, **HELD})
    chip = Chip(dut, {"uio2": 0, "uo0": 1})
    chip.pull("uio2", 0)
    async with chip:
        host = dev.Reader(chip.wire("uio2", 0), chip.wire("uo0"), CONFIG, Timebase(ppm=-100, jitter_ns=50))
        checker = dev.Checker(chip.wire("uio2"), chip.report, CONFIG)
        host.wire.drive(0)
        await chip.load(board)
        chip.spawn(checker.run())
        await host.field(True, 1000)                    # 8 ms until the tag is ready
        replies = []
        for command in COMMANDS:
            replies.append(await host.exchange(command))
            await host.field(True, 200)

        def look(link):
            tag = lib.Tag(link)
            return tag.received(), {address: tag.word(address) for address in WRITTEN}
        received, words = await chip.host(look)
        assert replies == [dev.Reply(True, HELD[c.address] if c.opcode == dev.READ else None) for c in COMMANDS]
        assert words == WRITTEN
        assert [(c.address, c.data, c.accepted) for c in received] == [(c.address, c.data, True) for c in COMMANDS]
        assert checker.commands == COMMANDS
        chip.report.clean()
