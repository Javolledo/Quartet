"""The smallest case of each fault that the random sessions found in examples/can. Each test fails as long as the fault is there.

    COCOTB_TEST_FILTER=overload_when_alone .venv/bin/python -B verif/bench/run.py verif/random/faults/can
"""
import os
import sys
from pathlib import Path

import cocotb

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

FIRST = Frame(0x123, b"a")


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
        end = len(device.encode(FIRST)[0]) - 8          # the acknowledge delimiter, where the flag begins
        await delay((end + 6 + 8 + .02) * rig.bit)      # flag, delimiter
        await rig.play([0] * length)
        await cancel
        await delay(60 * rig.bit)
        status = await rig.host("status")
        assert status[:3] == ("passive", 128, 0), status


async def falling(wire):
    await wire.falling()
