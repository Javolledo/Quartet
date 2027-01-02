"""The smallest case of each fault that the random sessions found in examples/can. Each test fails as long as the fault is there.

    COCOTB_TEST_FILTER=overload_when_alone .venv/bin/python -B verif/bench/run.py verif/random/faults/can
"""
import os
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "examples/can"))

from bench import Chip
from common import Timebase, delay
from devices.can import device
from devices.can.device import Frame
from quartet import isa
from quartet.asm import assemble_file
from quartet.board import Board

import can

FRAME = Frame(0x123, b"a")


class Rig:
    """The chip and one node on one wire, and a hand that can pull it down."""

    def __init__(self, dut, rate=500_000):
        self.chip, self.board, self.bit = Chip(dut, {"uio0": 0}), Board(), 1e9 / rate
        self.port = can.add(self.board, rate=rate)
        self.rate = rate

    async def __aenter__(self):
        self.chip.pull("uio0", rise_ns=20)
        await self.chip.__aenter__()
        self.wire, self.hand = self.chip.wire("uio0"), self.chip.wire("uio0", 3)
        self.node = device.Node(self.chip.wire("uio0", 0), Timebase(), device.Timing(rate=self.rate))
        await self.chip.load(self.board, {0: assemble_file(can.HERE / "can.s")})
        await delay(40 * self.bit)
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    async def host(self, name, *args):
        return await self.chip.host(lambda link: getattr(can.Can(link, self.port), name)(*args))

    async def counters(self, transmit, receive):
        await self.chip.write(0, isa.data_address(0) + can.TEC, [transmit, receive])

    async def play(self, levels):
        """These levels, one for each bit, without a look at the bus."""
        for level in levels:
            self.hand.open_drain(level)
            await delay(self.bit)
        self.hand.open_drain(1)

    async def passive(self):
        """Nobody gives an acknowledge until the chip is error passive, as in the real life of a node that is alone."""
        await self.counters(120, 0)
        await self.host("start", 0x100, b"")
        for _ in range(1000):
            await delay(20 * self.bit)
            if (await self.host("status")).transmit_errors >= 128:
                break
        await self.host("cancel")
        await delay(200 * self.bit)
        status = await self.host("status")
        assert status[:2] == ("passive", 128), status


@cocotb.test()
@cocotb.parametrize(after=range(1, 12), length=(6, 20))
async def error_after_a_loss(dut, after, length):
    """The chip loses the arbitration in the second bit of the identifier, and so many bits later six equal bits come. It is a receiver then:
    its receive counter grows, and its transmit counter does not. 12.2, rules 1 and 2."""
    async with Rig(dut) as rig:
        fall = cocotb.start_soon(falling(rig.wire))
        await rig.host("start", 0x7D5, b"")
        await fall
        cancel = cocotb.start_soon(rig.host("cancel"))
        await delay(.1 * rig.bit)
        levels = [0] + [1, 0] * 8                       # the start bit, the first bit of the identifier, and the lost one
        await rig.play(levels[:2 + after] + [0] * length)
        await cancel
        await delay(40 * rig.bit)
        status = await rig.host("status")
        assert status.transmit_errors == 0 and status.receive_errors > 0, (after, length, status)


@cocotb.test()
@cocotb.parametrize(length=(6, 7, 9))
async def overload_when_alone(dut, length):
    """An error passive node sends a frame, nobody gives the acknowledge, and somebody asks for a pause with an overload flag. The
    transmit counter stays at 128: 12.2, rule 3, exception 1."""
    async with Rig(dut) as rig:
        await rig.passive()
        fall = cocotb.start_soon(falling(rig.wire))
        await rig.host("start", 0x123, b"a")
        await fall
        cancel = cocotb.start_soon(rig.host("cancel"))
        end = len(device.encode(FRAME)[0]) - 8          # the acknowledge delimiter, where the flag begins
        await delay((end + 6 + 8 + .02) * rig.bit)      # flag, delimiter
        await rig.play([0] * length)
        await cancel
        await delay(60 * rig.bit)
        status = await rig.host("status")
        assert status[:3] == ("passive", 128, 0), status


def tx(rig):
    """What the chip sends on the shared wire."""
    return int(not int(rig.wire.used.value) >> 4)


@cocotb.test()
@cocotb.parametrize(bit=range(8, 11), rate=(500_000, 1_000_000), passive=(False, True), extra=(0, 1, 2))
async def overload_after_a_silent_flag(dut, bit, rate, passive, extra):
    """The chip receives a frame with a wrong CRC, and nobody else complains, or the bus stays dominant for `extra` bits after its flag. In bit 8 of its error delimiter, or in one of the first two of
    the intermission, somebody begins an overload flag. The chip sends one too, of 6 bits, from the next bit on: 7.1, point 3, and 3.2.4."""
    async with Rig(dut, rate) as rig:
        await rig.counters(130 if passive else 0, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)           # a good frame, after which the program looks at the counters
        frame = list(device.encode(FRAME, "CRC")[0])[:-7]           # up to the acknowledge delimiter
        cocotb.start_soon(rig.play(frame + [1] * 6 + [0] * extra + [1] * (bit - 1) + [0] * 7))
        await delay((len(frame) + 6 + extra + bit - 1 + .02) * rig.bit)     # the first dominant bit begins
        start = 0
        while tx(rig) and start < 20:
            await delay(.1 * rig.bit)
            start += 1
        await delay(40 * rig.bit)
        status = await rig.host("status")
        assert start <= 16 and status.errors == 1 and status.receive_errors == (9 if extra else 1), (start / 10, status)


@cocotb.test()
@cocotb.parametrize(first=(4, 5, 6), size=(1, 2), rate=(500_000, 1_000_000))
async def own_flag_not_seen(dut, first, size, rate):
    """The chip is alone with a transceiver. Nobody gives the acknowledge, and in its error flag it sees a recessive level in bits that it
    sends dominant. Then it has to leave 8 bits of delimiter and 3 of intermission before it repeats the frame: 3.2.3.2, and 7.1, point 6."""
    chip, board, bit = Chip(dut, {"ui3": 0, "uio5": 1}), Board(), 1e9 / rate
    port = can.add(board, rate=rate, pins=("ui3", "uio5"))
    chip.pull("uio5", rise_ns=20)
    async with chip:
        out, back = chip.wire("uio5"), chip.wire("ui3", 0)
        hidden = False

        async def echo():
            while True:
                back.drive(1 if hidden else out.read())
                await First(out.change(), change.wait())
                change.clear()
        change = Event()
        cocotb.start_soon(echo())
        await chip.load(board, {0: assemble_file(can.HERE / "can.s")})
        await delay(40 * bit)
        fall = cocotb.start_soon(out.falling())
        await chip.host(lambda link: can.Can(link, port).start(FRAME.identifier, FRAME.data))
        await fall
        await delay((len(device.encode(FRAME)[0]) - 8 + first - 1) * bit)   # the flag begins in the acknowledge delimiter
        hidden = True
        change.set()
        await delay(size * bit)
        hidden = False
        change.set()
        await delay(.5 * bit)
        levels = []
        for _ in range(40):
            levels.append(out.read())
            await delay(bit / 2)
        text = "".join(map(str, levels))
        free = len(text[text.index("1"):].split("0")[0]) / 2
        assert free >= 11, free


@cocotb.test()
@cocotb.parametrize(rate=(125_000, 250_000, 500_000, 1_000_000))
async def silent_in_bus_off(dut, rate):
    """An error passive node with a transmit counter of 250 sends, and a recessive bit of its data is dominant on the bus. Its counter goes to
    258: it is bus-off and has no influence on the bus any more: 12.1, and 12.2, rule 10."""
    async with Rig(dut, rate) as rig:
        await rig.counters(250, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)           # a good frame, after which the program looks at the counters
        fall = cocotb.start_soon(falling(rig.wire))
        await rig.host("start", 0x100, b"\x55")
        await fall
        wire = device.encode(Frame(0x100, b"\x55"))[0]
        place = next(i for i in range(25, 60) if wire[i - 1:i + 1] == [0, 1])
        await delay(place * rig.bit)
        rig.hand.open_drain(0)
        await delay(rig.bit)
        rig.hand.open_drain(1)
        low = 0
        for _ in range(200):
            await delay(.1 * rig.bit)
            low += 1 - tx(rig)
        status = await rig.host("status")
        assert status[:2] == ("bus-off", 258) and not low, (low / 10, status)


async def falling(wire):
    await wire.falling()
