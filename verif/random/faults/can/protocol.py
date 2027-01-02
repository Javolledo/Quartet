"""The smallest case of each fault that the random sessions found in examples/can. Each test fails as long as the fault is there.

    COCOTB_TEST_FILTER=overload_when_alone .venv/bin/python -B verif/bench/run.py verif/random/faults/can
"""
import os
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import Event, First
from cocotb.utils import get_sim_time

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


@cocotb.test()
@cocotb.parametrize(bit=(2, 4, 7), rate=(500_000, 666_667, 800_000, 1_000_000))
async def error_in_the_delimiter_when_alone(dut, bit, rate):
    """An error passive node sends a frame and nobody gives the acknowledge. That costs nothing (12.2, rule 3, exception 1). Then one bit of the
    delimiter after its flag is dominant. That is a form error of a sender, not an acknowledge error: 8 more (rule 3)."""
    async with Rig(dut, rate) as rig:
        await rig.counters(130, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)           # a good frame, after which the program looks at the counters
        fall = cocotb.start_soon(falling(rig.wire))
        await rig.host("start", 0x123, b"a")
        await fall
        cancel = cocotb.start_soon(rig.host("cancel"))
        end = len(device.encode(FRAME)[0]) - 8          # the acknowledge delimiter, where the flag begins
        await delay((end + 6 + bit - 1 + .02) * rig.bit)
        await rig.play([0])
        await cancel
        await delay(60 * rig.bit)
        status = await rig.host("status")
        assert (status.transmit_errors, status.errors) == (138, 2), status


@cocotb.test()
@cocotb.parametrize(rate=(500_000, 666_667, 800_000, 1_000_000), equal=(3, 4, 5), changes=(0, 1, 2, 3, 4, 5))
async def passive_flag_after_changes(dut, rate, equal, changes):
    """An error passive receiver finds a wrong CRC. In its flag the bus changes some times, then has a few equal recessive bits, and then 6 dominant
    ones. The flag ends with 6 equal bits (3.2.3.1), so those 6 are its end: REC 1 more, and no bit after the flag is dominant."""
    async with Rig(dut, rate) as rig:
        await rig.counters(130, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)           # a good frame, after which the program looks at the counters
        frame = list(device.encode(FRAME, "CRC")[0])[:-7]            # up to the acknowledge delimiter
        await rig.play(frame + [1, 0, 0] + [1, 0] * changes + [1] * equal + [0] * 6 + [1] * 30)
        status = await rig.host("status")
        assert (status.receive_errors, status.errors) == (1, 1), status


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


@cocotb.test()
@cocotb.parametrize(rate=(125_000, 250_000, 500_000, 1_000_000), place=(8, 9, 10))
async def silent_after_a_long_flag(dut, rate, place):
    """A node with a transmit counter of 240 sends, and a recessive bit of its data is dominant on the bus: 248. The others hold the bus for 8
    bits more than its flag, which takes the counter to 256. So it is bus-off. Then a bit from the 8th one after the flag on is dominant, which
    for the others is an overload frame. The node has no influence on the bus any more: 12.1."""
    async with Rig(dut, rate) as rig:
        await rig.counters(240, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)           # a good frame, after which the program looks at the counters
        fall = cocotb.start_soon(falling(rig.wire))
        await rig.host("start", 0x100, b"\x55")
        await fall
        wire = device.encode(Frame(0x100, b"\x55"))[0]
        bit = next(i for i in range(25, 60) if wire[i - 1:i + 1] == [0, 1])
        await delay(bit * rig.bit)
        cocotb.start_soon(rig.play([0] * 15 + [1] * (place - 1) + [0] * 6 + [1] * 30))
        await delay(15.5 * rig.bit)
        low = 0
        for _ in range(3000):
            await delay(.01 * rig.bit)
            low += 1 - tx(rig)
        status = await rig.host("status")
        assert status[:2] == ("bus-off", 256) and not low, (low / 100, status)


@cocotb.test()
@cocotb.parametrize(rate=(500_000, 666_667, 800_000))
async def passive_flag_of_five(dut, rate):
    """An error passive receiver finds a wrong CRC, and the others hold the bus for a bit more than its flag, which counts 8. Bit 2 of its
    delimiter is dominant, which is the next error. In the flag for that one the bus has 2 dominant bits, 5 recessive ones, and 6 dominant
    ones. The flag ends with 6 equal bits (3.2.3.1), so the last 6 are its end and no bit after it is dominant: 1 + 8 + 1, and two errors."""
    async with Rig(dut, rate) as rig:
        await rig.counters(130, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)           # a good frame, after which the program looks at the counters
        frame = list(device.encode(FRAME, "CRC")[0])[:-7]           # up to the acknowledge delimiter
        await rig.play(frame + [0] * 7 + [1, 0] + [0] * 2 + [1] * 5 + [0] * 6 + [1] * 30)
        status = await rig.host("status")
        assert (status.receive_errors, status.errors) == (10, 2), status


@cocotb.test()
@cocotb.parametrize(size=(1, 2), place=(0, 12, 13))
async def flag_of_six_bits(dut, size, place):
    """The chip sends, and does not see its start bit (0), its dominant RTR bit (12) or IDE bit (13), and with `size` 2 also not the bit after it. Its error
    flag begins with the next bit and has 6 dominant bits: 3.2.3.1. Which of the two bits is wrong depends on the rate and on the turn of
    the thread, so the phase goes with the bit."""
    rate, turn = 800_000, {0: 0, 12: 3, 13: 0}[place]
    chip, board, bit = Chip(dut, {"ui3": 0, "uio5": 1}), Board(), 1e9 / rate
    port = can.add(board, rate=rate, pins=("ui3", "uio5"))
    chip.pull("uio5", rise_ns=20)
    async with chip:
        await delay(turn * chip.period / 1000)
        out, back, change, hidden = chip.wire("uio5"), chip.wire("ui3", 0), Event(), False

        async def echo():
            while True:
                back.drive(1 if hidden else out.read())
                await First(out.change(), change.wait())
                change.clear()
        cocotb.start_soon(echo())
        await chip.load(board, {0: assemble_file(can.HERE / "can.s")})
        await delay(40 * bit)
        fall = cocotb.start_soon(out.falling())
        await chip.host(lambda link: can.Can(link, port).start(0x555, b""))      # no stuff bit before RTR
        hidden = not place
        await fall
        start = get_sim_time("ns")
        log = []

        async def edges():
            while True:
                await out.change()
                log.append((get_sim_time("ns"), out.read()))
        cocotb.start_soon(edges())
        if place:
            await delay((place - .05) * bit)
        hidden = True
        change.set()
        await delay(size * bit)
        hidden = False
        change.set()
        await delay(14 * bit)
        # Levels of the bits 13 to 24, which are the flag and what follows. Edges in bits from the start of frame
        line = [(round((at - start) / bit, 2), level) for at, level in log if at > start + (place + .5) * bit]
        ends = [at for at, level in line if level]
        flag = round(ends[0] - place - 1, 1)
        print(f"RESULT {flag} rate {rate}, place {place}, {size} bits not seen: {line}")
        assert abs(flag - 6) < .2, flag


async def falling(wire):
    await wire.falling()


@cocotb.test()
@cocotb.parametrize(rate=(250_000, 500_000, 800_000, 1_000_000), place=(0, 2, 6), next_bit=(0, 1))
async def passive_error_in_the_arbitration(dut, rate, place, next_bit):
    """An error passive sender does not see one of its own dominant bits in the arbitration (0 is the start bit), and another node is dominant
    in the bit after it, where the passive flag has begun. That is a bit error, and the transmit counter grows by 8: 12.2, rule 3. Exception 2
    is for a recessive stuff bit only."""
    chip, board, bit = Chip(dut, {"ui3": 0, "uio5": 1}), Board(), 1e9 / rate
    port = can.add(board, rate=rate, pins=("ui3", "uio5"))
    chip.pull("uio5", rise_ns=20)
    async with chip:
        out, back, change, other, hidden = chip.wire("uio5"), chip.wire("ui3", 0), Event(), 1, False

        async def echo():
            while True:
                back.drive(1 if hidden else out.read() & other)
                await First(out.change(), change.wait())
                change.clear()
        cocotb.start_soon(echo())
        await chip.load(board, {0: assemble_file(can.HERE / "can.s")})
        await chip.write(0, isa.data_address(0) + can.TEC, [140, 0])
        await delay(40 * bit)
        for other in device.encode(FRAME)[0] + [1] * 30:            # a good frame, after which the program looks at the counters
            change.set()
            await delay(bit)
        fall = cocotb.start_soon(out.falling())
        hidden = not place
        await chip.host(lambda link: can.Can(link, port).start(0x555, b""))
        await fall
        if place:
            await delay((place - .05) * bit)
            hidden = True
            change.set()
        await delay(bit)
        hidden, other = False, next_bit
        change.set()
        await delay(bit)
        other = 1
        change.set()
        await delay(7 * bit)                                        # the flag. The next try fails later, because nobody gives the acknowledge
        status = await chip.host(lambda link: can.Can(link, port).status())
        print(f"RESULT {rate} {place} {next_bit} {status.transmit_errors} {status.receive_errors} {status.errors}")
        assert (status.transmit_errors, status.errors) == (148, 1), status


@cocotb.test()
@cocotb.parametrize(extra=(0, 1, 2, 3, 5, 6, 7, 8, 9, 16), rate=(500_000, 666_667, 800_000, 1_000_000), third=(True, False))
async def start_in_a_late_delimiter(dut, extra, rate, third):
    """The chip has a frame to send, and sends an error flag that others make longer by `extra` bits. Right after the intermission, or in its
    third bit, another node starts. The start bit of the chip may come together with that one, and not in the identifier of the other."""
    async with Rig(dut, rate) as rig:
        frame = list(device.encode(FRAME, "CRC")[0])[:-7]           # up to the acknowledge delimiter, and then the chip sends its flag
        wrong = []
        for late in range(-2, 10):                                  # tenths of a bit: where the other node is
            await rig.counters(0, 0)
            cocotb.start_soon(rig.play(frame + [1] * 6 + [0] * extra))
            begin = get_sim_time("ns")
            await delay(3 * rig.bit)
            await rig.host("start", 0x7F0, b"")                     # the bus is busy, so it waits
            await delay(begin - get_sim_time("ns") + (len(frame) + 6 + extra + (10 if third else 11) + late / 10) * rig.bit)
            cocotb.start_soon(rig.play([0, 1, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1]))
            drives = ""
            for _ in range(12):
                await delay(.95 * rig.bit)
                drives += str(tx(rig))
                await delay(.05 * rig.bit)
            if "0" in drives[1:5] and "00000" not in drives:        # an overload flag is another fault: the late delimiter itself
                wrong.append((late / 10, drives))
            await rig.host("cancel")
            await delay(300 * rig.bit)
        assert not wrong, wrong


# What is left of CAN-11, in bits after the flag: the header of can.s tells it
SHORT = {1_000_000: (9.45, 9.75), 800_000: (9.6, 9.8), 666_667: (9.65, 9.8)}


@cocotb.test()
@cocotb.parametrize(extra=(0, 1, 8), rate=(500_000, 666_667, 800_000, 1_000_000))
async def flag_of_one_bit(dut, extra, rate):
    """After an error flag that others make longer by `extra` bits, somebody pulls the bus down for 5 bits. It begins at any moment from bit 1 to
    bit 4 behind the delimiter. The chip answers with an overload flag of 6 bits, or takes it for a start bit and sends nothing."""
    async with Rig(dut, rate) as rig:
        frame = list(device.encode(FRAME, "CRC")[0])[:-7]           # up to the acknowledge delimiter, and then the chip sends its flag
        wrong = []
        for place in range(8 * 40, 12 * 40):                        # fortieths of a bit
            await rig.counters(0, 0)                                # a passive node has other flags
            cocotb.start_soon(rig.play(frame + [1] * 6 + [0] * extra))
            await delay((len(frame) + 6 + extra + place / 40) * rig.bit)
            cocotb.start_soon(rig.play([0] * 5))                 # the 6th one would be an error for who takes the first for a start bit
            low = 0
            for _ in range(200):
                await delay(rig.bit / 20)
                low += not tx(rig)
            await delay(40 * rig.bit)
            first, last = SHORT.get(rate, (0, 0))
            if 0 < low < 100 and not first <= place / 40 <= last:   # the flag starts up to 0.6 bits late, which the header of can.s tells
                wrong.append((place / 40, low / 20))
        assert not wrong, wrong


@cocotb.test()
@cocotb.parametrize(extra=(0, 1, 2, 5, 6, 8), rate=(500_000, 800_000, 1_000_000), before=((0, 0), (130, 0), (0, 127)))
async def frame_after_a_late_delimiter(dut, extra, rate, before):
    """The chip has nothing to send. After an error flag that others make longer by `extra` bits, a good frame starts right after the
    intermission, or up to 0.9 bits later. The chip receives it and counts nothing. before: TEC and REC."""
    async with Rig(dut, rate) as rig:
        frame = list(device.encode(FRAME, "CRC")[0])[:-7]           # up to the acknowledge delimiter, and then the chip sends its flag
        wrong, counted = [], 0
        for late in range(0, 20):                                   # twentieths of a bit
            await rig.counters(*before)
            await rig.play(device.encode(FRAME)[0] + [1] * 30)      # a good frame, after which the program looks at the counters
            cocotb.start_soon(rig.play(frame + [1] * 6 + [0] * extra))
            await delay((len(frame) + 6 + extra + 11 + late / 20) * rig.bit)
            await rig.play(device.encode(Frame(0x2AA, bytes([late])))[0])
            await delay(30 * rig.bit)
            status = await rig.host("status")
            got = 0
            while await rig.host("receive") is not None:
                got += 1
            if status.errors != counted + 1 or got != 2:
                wrong.append((late / 20, status.errors - counted, got))
            counted = status.errors
        assert not wrong, wrong


@cocotb.test()
@cocotb.parametrize(late=(0, 1, 2), size=(1, 3, 6), rate=(500_000, 800_000, 1_000_000))
async def dominant_after_a_passive_flag(dut, late, size, rate):
    """Error passive the chip sees a stuff error with a recessive level, then the 6 recessive bits of its flag, and then others hold the bus.
    Right after the flag that counts 8, and it is no new error: 12.2, rule 2, and 3.2.3. late: tenths of a bit."""
    async with Rig(dut, rate) as rig:
        await rig.counters(130, 0)
        await rig.play(device.encode(FRAME)[0] + [1] * 30)          # a good frame, after which the program looks at the counters
        await rig.play([0, 1, 0, 1, 1, 0, 1] + [0, 1, 1, 1, 1, 1, 1] + [1] * 6)
        await delay(late / 10 * rig.bit)
        await rig.play([0] * size + [1] * 40)
        status = await rig.host("status")
        assert (status.receive_errors, status.errors) == (9, 1), status
