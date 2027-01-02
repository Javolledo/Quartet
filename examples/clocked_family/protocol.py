"""The protocols of clocked_family, each one as the device and as the controller of its bus, with two busy neighbours.
The other end of the wires is a model in this file; what judges the wires is sigrok_cases.py."""
import os
import random

import cocotb
from cocotb.triggers import First, Timer
from cocotb.utils import get_sim_time

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import clocked_family as fam
import vectors

RTL = os.getenv("CHIP") == "rtl"
PPM = 100                               # of the chip; the other side is this much off in the other direction

NOISE = """
.pin P, uo4
        ldi   r0, 0
loop:   addi  r0, 1
        andi  r0, 0x3F                  ; words of the memory, never a register: a read of RXD would clear its flag
        lo    P
        ld    r1, [r0]
        hi    P
        jmp   loop
"""


def noise(board, threads=(1, 3), group=1):
    """Two neighbours that never rest. They only read the memory."""
    for thread, pin in zip(threads, ("uo4", "uo5")):
        board.thread(thread, assemble(NOISE, pins={"P": pin}), group=group)
        board.pin(pin, group=group)


def wires(*names):
    return {name: number for number, name in enumerate(names)}


def new_chip(dut, routes):
    return Chip(dut, routes, ppm=PPM)


def theirs(jitter_ns=2):
    return Timebase(ppm=-PPM, jitter_ns=jitter_ns)


UIO4 = ("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")


# ---------------------------------------------------------------- Microwire 93C46
class MwMaster:
    """A controller of a 93C46: SK low between the bits, DI moves while it is low, DO is read before each fall."""

    def __init__(self, chip, half):
        self.cs, self.sk, self.di = (chip.wire(name, 0) for name in ("uio0", "uio1", "uio2"))
        self.do, self.half, self.time = chip.wire("uio3"), half, theirs()
        for wire in (self.cs, self.sk, self.di):
            wire.drive(0)

    async def command(self, bits, count):
        """`count` clocks with CS high: the bits of `bits` (a string), then zeros. Returns DO of each clock."""
        got = []
        self.cs.drive(1)
        await self.time.wait(self.half)
        for bit in (bits + "0" * count)[:count]:
            self.di.drive(int(bit))
            await self.time.wait(self.half)
            self.sk.drive(1)
            await self.time.wait(self.half)
            got.append(self.do.read())
            self.sk.drive(0)
        await self.time.wait(self.half)
        self.cs.drive(0)
        self.di.drive(0)
        await self.time.wait(2 * self.half)
        return got

    async def status(self):
        """CS high with no clock: DO is low while the part programs, and high when it is over."""
        self.cs.drive(1)
        await self.time.wait(self.half)
        assert self.do.read() == 0, "busy"
        assert await self.do.wait_level(1, timeout_ns=2_000_000), "never ready"
        await self.time.wait(self.half)
        self.cs.drive(0)
        await self.time.wait(2 * self.half)


def word(bits):
    return int("".join(map(str, bits)), 2)


def mw_head(op, address):
    return "1%s%s" % (format(op, "02b"), format(address, "06b"))


async def run_eeprom(dut, half):
    board = Board()
    fam.Eeprom93C46.add(board, words=vectors.MW_WORDS, write_ms=0.25)
    noise(board)
    async with new_chip(dut, wires(*UIO4)) as chip:
        chip.pull("uio3", rise_ns=20)
        master = MwMaster(chip, half)
        await chip.load(board)
        await delay(3_000)
        expected = list(vectors.MW_WORDS)

        async def read(address, n=1):
            got = await master.command(mw_head(2, address), 9 + 16 * n)
            assert got[8] == 0, "the dummy bit"
            values = [word(got[9 + 16 * i:25 + 16 * i]) for i in range(n)]
            assert values == [expected[(address + i) % 64] for i in range(n)], (address, [hex(v) for v in values])

        for address in vectors.MW_READS:
            await read(address)
        address, value = vectors.MW_WRITE
        await master.command(mw_head(1, address) + format(value, "016b"), 25)     # not enabled: nothing happens
        await delay(5_000)
        await read(address)
        await master.command("100110000", 9)                                       # EWEN
        await master.command(mw_head(1, address) + format(value, "016b"), 25)
        expected[address] = value
        await master.status()
        await read(address - 1, 3)                                                 # sequential
        await master.command(mw_head(3, 7), 9)                                     # ERASE
        expected[7] = 0xFFFF
        await master.status()
        await read(7)
        await master.command("100010000" + format(vectors.MW_ALL, "016b"), 25)     # WRAL
        expected = [vectors.MW_ALL] * 64
        await master.status()
        await read(63, 2)
        await master.command("100100000", 9)                                       # ERAL
        expected = [0xFFFF] * 64
        await master.status()
        await master.command("100000000", 9)                                       # EWDS
        await master.command(mw_head(1, 3) + "0" * 16, 25)
        await delay(5_000)
        await read(3)
        got = await chip.host(lambda link: (fam.Eeprom93C46(link).read(), fam.Eeprom93C46(link).cycles()))
        assert got == (expected, 4), got[1]


@cocotb.test()
async def mw_eeprom(dut):
    """The chip is a 93C46, SK at 1 MHz."""
    await run_eeprom(dut, 500)


@cocotb.test(skip=RTL)
async def mw_eeprom_slow(dut):
    """The same at 250 kHz."""
    await run_eeprom(dut, 2_000)


class MwModel:
    """A 93C46 as its data sheet says it, 64 x 16."""

    def __init__(self, cs, sk, di, do, words, busy_ns=20_000):
        self.cs, self.sk, self.di, self.do = cs, sk, di, do
        self.words, self.busy_ns, self.enabled = list(words), busy_ns, False
        self.ready_at = 0

    async def run(self):
        self.do.release()
        while True:
            await self.cs.rising()
            bits, out, pending = [], None, None
            if self.ready_at:                           # the status, until a start bit
                left = round(self.ready_at - get_sim_time("ns"))
                self.do.drive(0 if left > 0 else 1)
                if left > 0:
                    await First(Timer(left, unit="ns"), self.cs.falling(), self.sk.rising())
                    if self.cs.read():
                        self.do.drive(1)
            while self.cs.read():
                await First(self.sk.rising(), self.cs.falling())
                if not self.cs.read():
                    break
                if not bits and not self.di.read():
                    continue                            # no start bit yet
                if self.ready_at:
                    self.ready_at = 0
                    self.do.release()
                bits.append(self.di.read())
                await Timer(100, unit="ns")
                if out is not None:
                    self.do.drive(out.pop(0))
                    if not out:
                        address = (address + 1) % 64
                        out = [int(b) for b in format(self.words[address], "016b")]
                elif len(bits) == 9:
                    op, address = word(bits[1:3]), word(bits[3:9])
                    if op == 2:
                        out = [int(b) for b in format(self.words[address], "016b")]
                        self.do.drive(0)
                if len(bits) >= 9:
                    pending = word(bits[1:3]), word(bits[3:9]), bits[9:]
            self.do.release()
            if pending and pending[0] != 2:
                self.execute(*pending)

    def execute(self, op, address, data):
        kind = address >> 4 if op == 0 else None
        if kind == 3 or kind == 0:
            self.enabled = kind == 3
            return
        if not self.enabled:
            return
        value = word(data) if len(data) == 16 else None
        if op == 3:
            self.words[address] = 0xFFFF
        elif op == 1 and value is not None:
            self.words[address] = value
        elif kind == 2:
            self.words = [0xFFFF] * 64
        elif kind == 1 and value is not None:
            self.words = [value] * 64
        else:
            return
        self.ready_at = get_sim_time("ns") + self.busy_ns


async def run_mw_controller(dut, hz):
    board = Board()
    fam.Eeprom93C46Controller.add(board, hz=hz)
    noise(board)
    async with new_chip(dut, wires(*UIO4)) as chip:
        chip.pull("uio3", rise_ns=20)
        model = MwModel(*(chip.wire(name) for name in ("uio0", "uio1", "uio2")), chip.wire("uio3", 0), vectors.MW_WORDS)
        chip.spawn(model.run())
        await chip.load(board)
        await delay(3_000)

        def work(link):
            eeprom = fam.Eeprom93C46Controller(link)
            got = [eeprom.read(address) for address in vectors.MW_READS]
            eeprom.write_enable()
            eeprom.write(*vectors.MW_WRITE)
            got.append(eeprom.read(vectors.MW_WRITE[0]))
            eeprom.erase(7)
            got.append(eeprom.read(7))
            eeprom.write_disable()
            return got

        got = await chip.host(work)
        assert got == [vectors.MW_WORDS[a] for a in vectors.MW_READS] + [vectors.MW_WRITE[1], 0xFFFF], got
        assert not model.enabled


@cocotb.test()
async def mw_controller(dut):
    """The chip reads and writes a 93C46 at 500 kHz."""
    await run_mw_controller(dut, 500_000)


# ---------------------------------------------------------------- SLE4442
SLE_WIRES = ("uio0", "uio1", "uio2", "uo4", "uo5")


class SleMaster:
    """A reader of the card: it moves RST and CLK, and I/O as an open drain."""

    def __init__(self, chip, half=10_000):
        self.rst, self.clk = chip.wire("uio0", 0), chip.wire("uio1", 0)
        self.io, self.half, self.time = chip.wire("uio2", 0), half, theirs(100)
        self.rst.drive(0)
        self.clk.drive(0)
        self.io.release()

    def level(self, value):
        self.io.open_drain(value)

    async def wait(self):
        await self.time.wait(self.half)

    async def pulse(self):
        """CLK high and low again. Returns I/O at the end of the high time."""
        self.clk.drive(1)
        await self.wait()
        value = self.io.read()
        self.clk.drive(0)
        await self.wait()
        return value

    async def bytes(self, count):
        out = []
        for _ in range(count):
            value = 0
            for i in range(8):
                value |= await self.pulse() << i
            out.append(value)
        return bytes(out)

    async def reset(self):
        self.rst.drive(1)
        await self.wait()
        await self.pulse()
        self.rst.drive(0)
        await self.wait()
        return await self.bytes(4)

    async def interrupt(self):
        self.rst.drive(1)
        await self.wait()
        self.rst.drive(0)
        await self.wait()

    async def command(self, control, address, data, extra=0):
        """extra: bits with a 0 that do not belong there."""
        self.clk.drive(1)
        await self.wait()
        self.level(0)                                   # START
        await self.wait()
        self.clk.drive(0)
        word = control | address << 8 | data << 16
        for i in range(24 + extra):
            self.level(word >> i & 1)
            await self.wait()
            await self.pulse()
        self.level(0)
        await self.wait()
        self.clk.drive(1)
        await self.wait()
        self.level(1)                                   # STOP
        await self.wait()
        self.clk.drive(0)
        await self.wait()

    async def processing(self):
        """Clocks until the card lets go of I/O."""
        for count in range(1, 400):
            if await self.pulse():
                return count
        raise AssertionError("the card stays busy")


async def sle_script(reader):
    """The same session for the model of the reader and (in the same order) for the chip as the reader."""
    code, (first, second) = vectors.SLE_CODE, vectors.SLE_UPDATE
    assert await reader.reset() == vectors.SLE_MEMORY[:4]
    await reader.command(0x30, 0x40, 0)
    assert await reader.bytes(8) == vectors.SLE_MEMORY[0x40:0x48]
    await reader.interrupt()
    await reader.command(0x31, 0, 0)
    assert await reader.bytes(4) == bytes([7, 0, 0, 0])
    await reader.command(0x38, *first)                  # without the code: nothing is written
    await reader.processing()
    for control, address, data in ((0x39, 0, 6), (0x33, 1, code[0]), (0x33, 2, code[1]), (0x33, 3, code[2]),
                                   (0x39, 0, 0xFF)):
        await reader.command(control, address, data)
        await reader.processing()
    await reader.command(0x31, 0, 0)
    assert await reader.bytes(4) == bytes([7]) + code
    for address, value in (first, second):
        await reader.command(0x38, address, value)
        assert 120 <= await reader.processing() <= 130
    await reader.command(0x30, 0x3F, 0)
    assert await reader.bytes(4) == bytes([vectors.SLE_MEMORY[0x3F], first[1], second[1], vectors.SLE_MEMORY[0x42]])
    await reader.interrupt()
    await reader.command(0x3C, 5, vectors.SLE_MEMORY[5])
    await reader.processing()
    await reader.command(0x38, 5, 0)                    # protected now
    await reader.processing()
    await reader.command(0x34, 0, 0)
    assert await reader.bytes(4) == bytes([0xDF, 0xFF, 0xFF, 0xFF])
    await reader.command(0x30, 0xFC, 0)
    assert await reader.bytes(4) == vectors.SLE_MEMORY[0xFC:]
    await reader.command(0x30, 5, 0)
    assert await reader.bytes(1) == vectors.SLE_MEMORY[5:6]
    await reader.interrupt()


async def sle_short(reader, busy):
    """Reset, the code, one update and its reading: what the RTL runs."""
    code, (address, value) = vectors.SLE_CODE, vectors.SLE_UPDATE[0]
    assert await reader.reset() == vectors.SLE_MEMORY[:4]
    for control, where, data in ((0x39, 0, 6), (0x33, 1, code[0]), (0x33, 2, code[1]), (0x33, 3, code[2]),
                                 (0x39, 0, 0xFF), (0x38, address, value)):
        await reader.command(control, where, data)
        assert busy - 3 <= await reader.processing() <= busy + 7
    await reader.command(0x30, address, 0)
    assert await reader.bytes(1) == bytes([value])
    await reader.interrupt()


@cocotb.test(skip=RTL)
async def sle_rates(dut):
    """The reader takes the rates at which its program is in time, and no other."""
    for hz, good in ((915, False), (916, True), (845_000, True), (850_000, False)):
        try:
            fam.Sle4442Reader.add(Board(), hz=hz)
            assert good, hz
        except ValueError:
            assert not good, hz


@cocotb.test()
async def sle_card(dut):
    """The chip is the card, CLK at 50 kHz. On the RTL, a short session at 200 kHz."""
    busy = 20 if RTL else 123
    board = Board()
    fam.Sle4442.add(board, memory=vectors.SLE_MEMORY, code=vectors.SLE_CODE, busy=busy)
    noise(board)
    chip = new_chip(dut, wires(*SLE_WIRES))
    chip.pull("uio0", level=0)                      # the resistors of a card holder
    chip.pull("uio2", rise_ns=1_000)
    async with chip:
        master = SleMaster(chip)
        await chip.load(board)
        await delay(5_000)
        if RTL:
            master.half = 2_500
            await sle_short(master, busy)
        else:
            await sle_script(master)
        memory, protected = await chip.host(lambda link: (fam.Sle4442(link).read(), fam.Sle4442(link).protected()))
        expected = bytearray(vectors.SLE_MEMORY)
        for address, value in vectors.SLE_UPDATE[:1] if RTL else vectors.SLE_UPDATE:
            expected[address] = value
        assert memory == bytes(expected) and protected == ([] if RTL else [5])


@cocotb.test()
async def sle_attempts(dut):
    """The code costs one bit of the counter for each attempt and its bytes come in order (data sheet, 2.4): whatever
    else is tried the card stays closed, and after three attempts it is closed for ever. A command of 25 bits is
    none."""
    board = Board()
    fam.Sle4442.add(board, memory=vectors.SLE_MEMORY, code=vectors.SLE_CODE, busy=5)
    chip = new_chip(dut, wires(*SLE_WIRES[:3]))
    chip.pull("uio0", level=0)
    chip.pull("uio2", rise_ns=200)
    async with chip:
        reader, code = SleMaster(chip, half=2_500), vectors.SLE_CODE
        await chip.load(board)
        await delay(5_000)
        assert await reader.reset() == vectors.SLE_MEMORY[:4]

        async def tries(counter, *compares):
            """What the security memory shows after a write of the counter and these compares."""
            for control, address, data in ([(0x39, 0, counter)] if counter is not None else []) + list(compares):
                await reader.command(control, address, data)
                await reader.processing()
            await reader.command(0x31, 0, 0)
            return await reader.bytes(4)

        right = [(0x33, n, value) for n, value in enumerate(code, 1)]
        closed = bytes(3)
        assert await tries(7, *right) == bytes([7]) + closed, "no bit of the counter"
        if not RTL:
            assert await tries(None, *right) == bytes([7]) + closed, "nothing before it"
        assert await tries(6, right[1], right[0], right[2]) == bytes([6]) + closed, "another order"
        wrong = (0x33, 1, code[0] ^ 1)
        assert await tries(4, wrong, *right) == bytes([4]) + closed, "a second guess for the same bit"
        await reader.command(0x38, 0x40, 0)
        await reader.processing()
        await reader.command(0x30, 0x40, 0)
        assert await reader.bytes(1) == vectors.SLE_MEMORY[0x40:0x41], "the card was open"
        await reader.interrupt()
        if not RTL:
            await reader.command(0x31, 0, 0, extra=1)
            assert reader.io.read() == 1 and await reader.bytes(1) == b"\xff", "a clock too many"
            await reader.interrupt()
            assert await tries(0, *right) == bytes([0]) + code, "the last bit, and the right code"
            await reader.command(0x39, 0, 0)
            await reader.processing()
        got = await chip.host(lambda link: (fam.Sle4442(link).counter(), fam.Sle4442(link).read()))
        assert got == (4 if RTL else 0, vectors.SLE_MEMORY), got[0]


@cocotb.test(skip=RTL)
async def sle_blocked(dut):
    """Three wrong codes: the right one does not open the card any more."""
    board = Board()
    fam.Sle4442.add(board, memory=vectors.SLE_MEMORY, code=vectors.SLE_CODE, busy=5)
    chip = new_chip(dut, wires(*SLE_WIRES[:3]))
    chip.pull("uio0", level=0)
    chip.pull("uio2", rise_ns=200)
    async with chip:
        reader, code = SleMaster(chip, half=2_500), vectors.SLE_CODE
        await chip.load(board)
        await delay(5_000)
        for counter, last in ((6, 1), (4, 1), (0, 1), (0, 0), (0, 0)):
            for control, address, data in ((0x39, 0, counter), (0x33, 1, code[0]), (0x33, 2, code[1]),
                                           (0x33, 3, code[2] ^ last), (0x39, 0, 0xFF)):
                await reader.command(control, address, data)
                await reader.processing()
            await reader.command(0x31, 0, 0)
            assert await reader.bytes(4) == bytes([counter, 0, 0, 0]), counter


async def sle_model(rst, clk, io, memory, code, busy=123):
    """A card SLE4442 as its data sheet says it. It is open after one bit of the counter and the three bytes in
    order."""
    memory, security, protection = bytearray(memory), bytearray([7, *code]), 0xFFFFFFFF
    step, fell, moved = 0, 0, 0                         # step 1 to 3: the byte that has to come, 4: open
    io.release()
    state = {"out": [], "busy": 0, "bits": None}

    def put(bit):
        io.open_drain(bit)

    while True:
        before = (rst.read(), clk.read(), io.read())
        await First(rst.change(), clk.change(), io.change())
        await Timer(100, unit="ns")
        now = (rst.read(), clk.read(), io.read())
        if state["bits"] is not None and not now[0]:    # t4 and t5: I/O is still for 1 us around the low time of CLK
            at = get_sim_time("ns")
            if before[2] != now[2]:
                moved = at
                assert now[1] or at - fell >= 1_000, ("I/O moved after the fall of CLK", at - fell)
            if now[1] and not before[1]:
                assert at - moved >= 1_000, ("I/O moved before the rise of CLK", at - moved)
        if before[1] and not now[1]:
            fell = get_sim_time("ns")
        if now[0]:
            if not before[0]:
                state["reset"] = False
            if now[1] and not before[1]:
                state["reset"] = True
            state.update(out=[], busy=0, bits=None)
            io.release()
        elif before[0]:
            if state.get("reset"):
                state["out"] = [memory[i // 8] >> i % 8 & 1 for i in range(32)]
                put(state["out"].pop(0))
                state["sending"] = True
        elif before[1] and now[1] and before[2] and not now[2] and not state["out"] and not state["busy"]:
            state["bits"] = []                          # START
        elif before[1] and now[1] and not before[2] and now[2] and state["bits"] is not None:
            bits = state["bits"]
            state["command"] = [sum(b << i for i, b in enumerate(bits[j:j + 8])) for j in (0, 8, 16)]
            state["bits"] = None
        elif now[1] and not before[1] and state["bits"] is not None:
            state["bits"].append(now[2])
        elif before[1] and not now[1]:
            if "command" in state:
                control, address, data = state.pop("command")
                verified = step == 4
                step = step if verified or control in (0x33, 0x39) else 0
                if control == 0x30:
                    state["out"] = [memory[i // 8] >> i % 8 & 1 for i in range(8 * address, 2048)]
                elif control in (0x31, 0x34):
                    shown = [security[0], *(security[1:] if verified else (0, 0, 0))]
                    shown = shown if control == 0x31 else list(protection.to_bytes(4, "little"))
                    state["out"] = [shown[i // 8] >> i % 8 & 1 for i in range(32)]
                else:
                    state["busy"] = busy + 1
                    if control == 0x33 and not verified:
                        step = step + 1 if 0 < step == address and security[address] == data else 0
                    elif control == 0x39 and verified:
                        security[address] = data & 7 if address == 0 else data
                    elif control == 0x39:
                        step = int(address == 0 and security[0] & ~data != 0)
                        security[0] &= data if address == 0 else 7
                    elif control == 0x38 and verified and (address >= 32 or protection >> address & 1):
                        memory[address] = data
                    elif control == 0x3C and verified and memory[address] == data:
                        protection &= ~(1 << address)
                if state["out"]:
                    state["sending"] = True
                    put(state["out"].pop(0))
                elif state["busy"]:
                    put(0)
                    state["busy"] -= 1
            elif state["out"]:
                put(state["out"].pop(0))
            elif state["busy"]:
                state["busy"] -= 1
                if not state["busy"]:
                    io.release()
            elif state.get("sending"):
                io.release()
                state["sending"] = False


async def run_sle_reader(dut, hz):
    board = Board()
    fam.Sle4442Reader.add(board, hz=hz)
    noise(board)
    chip = new_chip(dut, wires(*SLE_WIRES))
    chip.pull("uio0", level=0)
    chip.pull("uio2", rise_ns=200 if RTL else 1_000)    # at 200 kHz a quarter of CLK is only 1.25 us
    async with chip:
        chip.spawn(sle_model(chip.wire("uio0"), chip.wire("uio1"), chip.wire("uio2", 0), vectors.SLE_MEMORY,
                             vectors.SLE_CODE, busy=20 if RTL else 123))
        await chip.load(board)
        await delay(5_000)
        (first, second), code = vectors.SLE_UPDATE, vectors.SLE_CODE

        def work(link):
            card = fam.Sle4442Reader(link)
            got = [card.reset(), card.read(0x40, 8), card.security()]
            assert card.present(code)
            clocks = [card.update(*first), card.update(*second)]
            got += [card.read(0x3F, 4)]
            card.protect(5, vectors.SLE_MEMORY[5])
            got += [card.protection(), card.read(0xFC, 4)]
            return got, clocks

        def short(link):
            card = fam.Sle4442Reader(link)
            got = [card.reset()]
            assert card.present(code)
            clocks = card.update(*first)
            return got + [card.read(first[0], 1)], clocks

        if RTL:
            got, clocks = await chip.host(short)
            assert got == [vectors.SLE_MEMORY[:4], bytes([first[1]])] and 20 <= clocks <= 27, (got, clocks)
            return
        got, clocks = await chip.host(work)
        memory = vectors.SLE_MEMORY
        assert got == [memory[:4], memory[0x40:0x48], bytes([7, 0, 0, 0]),
                       bytes([memory[0x3F], first[1], second[1], memory[0x42]]), bytes([0xDF, 0xFF, 0xFF, 0xFF]),
                       memory[0xFC:]], got
        assert all(120 <= n <= 130 for n in clocks), clocks


@cocotb.test()
async def sle_reader(dut):
    """The chip reads and writes a card at 50 kHz; on the RTL, at 200 kHz and less of it."""
    await run_sle_reader(dut, 200_000 if RTL else 50_000)


# ---------------------------------------------------------------- TLC5620
TLC_WIRES = ("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")


def tlc_state(writes):
    state = [(False, 0)] * 4
    for channel, value, double in writes:
        state[channel] = (double, value)
    return state


async def run_dac(dut, half):
    board = Board()
    fam.Tlc5620.add(board)
    noise(board)
    async with new_chip(dut, wires(*TLC_WIRES)) as chip:
        load, clock, data, ldac = (chip.wire(name, 0) for name in TLC_WIRES[:4])
        load.drive(1)
        clock.drive(0)
        data.drive(0)
        ldac.drive(1)
        await chip.load(board)
        time = theirs()
        await delay(3_000)

        async def send(channel, value, double, extra=0):
            word = channel << 9 | double << 8 | value
            for i in range(10 + extra, -1, -1):
                await time.wait(70)                     # the hold time of the data sheet is 50 ns
                data.drive(word >> i & 1)
                await time.wait(half)
                clock.drive(1)
                await time.wait(half)
                clock.drive(0)
            await time.wait(half)
            load.drive(0)
            await time.wait(half)
            load.drive(1)
            await time.wait(2 * half)

        for write in vectors.TLC_HIGH:
            await send(*write)
        await delay(2_000)
        got = await chip.host(lambda link: (fam.Tlc5620(link).latched(), fam.Tlc5620(link).outputs()))
        assert got == (tlc_state(vectors.TLC_HIGH), tlc_state([])), got
        ldac.drive(0)
        await time.wait(2 * half)
        ldac.drive(1)
        await delay(2_000)
        assert await chip.host(lambda link: fam.Tlc5620(link).outputs()) == tlc_state(vectors.TLC_HIGH)
        ldac.drive(0)
        await time.wait(half)
        for write in vectors.TLC_LOW:
            await send(*write)
        await delay(2_000)
        got = await chip.host(lambda link: fam.Tlc5620(link).outputs())
        assert got == tlc_state(vectors.TLC_HIGH + vectors.TLC_LOW), got


@cocotb.test()
async def tlc_dac(dut):
    """The chip is the DAC, CLK at 1 MHz."""
    await run_dac(dut, 500)


@cocotb.test()
async def tlc_old_events(dut):
    """Edges on LOAD or LDAC while thread 0 is stopped do not latch stale RXS bits or update outputs on restart."""
    board = Board()
    fam.Tlc5620.add(board)
    async with new_chip(dut, wires(*TLC_WIRES)) as chip:
        load, clock, data, ldac = (chip.wire(name, 0) for name in TLC_WIRES[:4])
        load.drive(1)
        clock.drive(0)
        data.drive(0)
        ldac.drive(1)
        await chip.load(board)
        await delay(2_000)

        async def shift(word, bits=11):
            for i in range(bits - 1, -1, -1):
                data.drive(word >> i & 1)
                await delay(500)
                clock.drive(1)
                await delay(500)
                clock.drive(0)

        async def pulse(wire):
            wire.drive(0)
            await delay(500)
            wire.drive(1)
            await delay(500)

        # Latch channel 0 = 0x55 with LDAC high (outputs stay 0)
        await shift(0 << 9 | 0x55)
        await pulse(load)
        await delay(1_000)
        before = await chip.host(lambda link: (fam.Tlc5620(link).latched(), fam.Tlc5620(link).outputs()))
        assert before == ([(False, 0x55), (False, 0), (False, 0), (False, 0)], [(False, 0)] * 4), before

        # Old EV0: while stopped, LOAD falls then new bits shift into RXS without a LOAD fall
        await chip.stop(0)
        await pulse(load)
        await shift(0 << 9 | 0xAA)
        await chip.start(0)
        await delay(2_000)
        got = await chip.host(lambda link: fam.Tlc5620(link).latched())
        assert got == before[0], f"old EV0 latched stale bits: {got}"

        # Old EV1: while stopped, LDAC pulses low and returns high
        await chip.stop(0)
        await pulse(ldac)
        await chip.start(0)
        await delay(2_000)
        out = await chip.host(lambda link: fam.Tlc5620(link).outputs())
        assert out == before[1], f"old EV1 updated outputs with LDAC high: {out}"


async def tlc_model(clock, load, data, ldac, words):
    """What the DAC sees: the last 11 bits before each fall of LOAD, and the level of LDAC then. With LOAD low CLK does
    nothing."""
    bits = []
    while True:
        before = load.read()
        await First(clock.falling(), load.falling())
        if before and not load.read():
            words.append((sum(bit << i for i, bit in enumerate(reversed(bits[-11:]))), ldac.read()))
            bits = []
        elif load.read():
            bits.append(data.read())


@cocotb.test()
async def tlc_load_low(dut):
    """DATA is clocked in with LOAD high only (data sheet, data interface). CLK does not stop here: a fall of it with
    LOAD low, and the next bit 50 ns after the rise of LOAD, in several phases."""
    board = Board()
    fam.Tlc5620.add(board)
    noise(board)
    async with new_chip(dut, wires(*TLC_WIRES)) as chip:
        load, clock, data, ldac = (chip.wire(name, 0) for name in TLC_WIRES[:4])
        load.drive(1)
        clock.drive(0)
        data.drive(0)
        ldac.drive(0)
        await chip.load(board)
        await delay(3_000)
        for step in range(3 if RTL else 12):
            writes = [(n, 0x35 * (step + n) & 0xFF, bool(n & 1)) for n in range(4)]
            for channel, value, double in writes:
                for i in range(10, -1, -1):
                    data.drive((channel << 9 | double << 8 | value) >> i & 1)
                    clock.drive(1)
                    await delay(500)
                    clock.drive(0)
                    await delay(50)                     # hold
                    data.drive(1 - ((channel << 9 | double << 8 | value) >> i & 1))
                    await delay(450 if i else 0)
                load.drive(0)
                clock.drive(1)
                await delay(125)
                clock.drive(0)                          # this one does not count
                await delay(125 + step * 16.7 / 12)
                load.drive(1)
                await delay(50)
            await delay(3_000)
            got = await chip.host(lambda link: fam.Tlc5620(link).outputs())
            assert got == tlc_state(writes), (step, got, tlc_state(writes))


@cocotb.test()
async def tlc_writer(dut):
    """The chip writes a DAC at 1 MHz."""
    board = Board()
    fam.Tlc5620Writer.add(board)
    noise(board)
    chip = new_chip(dut, wires(*TLC_WIRES, "ui3"))
    chip.pull("uio0", level=0)                          # LOAD rests low
    async with chip:
        words = []
        await chip.load(board)
        chip.spawn(tlc_model(*(chip.wire(name) for name in ("uio1", "uio0", "uio2", "uio3")), words))
        await delay(3_000)

        def work(link):
            dac = fam.Tlc5620Writer(link)
            for write in vectors.TLC_HIGH:
                dac.write(*write)
            dac.update()
            dac.ldac(0)
            for write in vectors.TLC_LOW:
                dac.write(*write)
            dac.ldac(1)

        await chip.host(work)
        await delay(3_000)
        expected = [(c << 9 | d << 8 | v, 1) for c, v, d in vectors.TLC_HIGH]
        expected += [(c << 9 | d << 8 | v, 0) for c, v, d in vectors.TLC_LOW]
        assert words == expected, words


# ---------------------------------------------------------------- ST7735
ST_WIRES = ("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")


def st_picture():
    x, y, width, _ = vectors.ST_WINDOW
    return {(x + i % width, y + i // width): colour for i, colour in enumerate(vectors.ST_PIXELS)}


async def run_display(dut, half):
    board = Board()
    fam.St7735Display.add(board)
    noise(board, group=0)                   # the buffer takes the pages of the other threads
    chip = new_chip(dut, wires(*ST_WIRES))
    chip.pull("uio0", level=1)
    async with chip:
        cs, clock, data, dc = (chip.wire(name, 0) for name in ST_WIRES[:4])
        cs.drive(1)
        clock.drive(0)
        await chip.load(board)
        time = theirs(1)
        await delay(3_000)
        for command, payload in vectors.st_session():
            cs.drive(0)
            for number, byte in enumerate((command, *payload)):
                await time.wait(10)                     # D/CX stays after the last bit of the byte before
                dc.drive(1 if number else 0)
                for i in range(7, -1, -1):
                    data.drive(byte >> i & 1)
                    await time.wait(half)
                    clock.drive(1)
                    await time.wait(half)
                    clock.drive(0)
            await time.wait(half)
            cs.drive(1)
            await time.wait(4 * half)
        await delay(2_000)

        def work(link):
            display = fam.St7735Display(link)
            return display.commands(), display.picture(), display.lost()

        commands, picture, lost = await chip.host(work)
        assert commands == vectors.st_session() and picture == st_picture() and not lost, commands


@cocotb.test()
async def st_display(dut):
    """The chip is the display, SCL at 15 MHz, bytes without a gap."""
    await run_display(dut, 33.34)


async def st_model(cs, clock, data, dc, got):
    """A display that only takes bytes: eight bits at the rises of SCL, D/CX with the last one."""
    bits = []
    while True:
        await First(clock.rising(), cs.rising())
        if cs.read():
            bits = []
            continue
        bits.append(data.read())
        if len(bits) == 8:
            got.append((word(bits), dc.read()))
            bits = []


@cocotb.test()
async def st_driver(dut):
    """The chip drives a display at 15 MHz."""
    board = Board()
    fam.St7735Driver.add(board)
    noise(board)
    chip = new_chip(dut, wires(*ST_WIRES, "ui3"))
    chip.pull("uio0", level=1)
    async with chip:
        got = []
        await chip.load(board)
        chip.spawn(st_model(*(chip.wire(name) for name in ST_WIRES[:4]), got))
        await delay(3_000)

        def work(link):
            driver = fam.St7735Driver(link, hz=10_000)      # the 120 ms of st_sleep would be 20 us here
            driver.start()
            driver.window(*vectors.ST_WINDOW)
            driver.pixels(vectors.ST_PIXELS)
            driver.command(0x36, b"\xc0")

        await chip.host(work)
        await delay(3_000)
        expected = [(byte, int(number > 0)) for command, payload in vectors.st_session()
                    for number, byte in enumerate((command, *payload))]
        assert got == expected, got


@cocotb.test(skip=RTL)
async def st_sleep(dut):
    """After SLPOUT no command for 120 ms (ST7735 data sheet, 10.1.11)."""
    board = Board()
    fam.St7735Driver.add(board)
    chip = new_chip(dut, wires(*ST_WIRES[:4], "ui3"))
    chip.pull("uio0", level=1)
    async with chip:
        await chip.load(board)
        cs, edges = chip.wire("uio0"), []

        async def selects():
            while True:
                await cs.change()
                edges.append(get_sim_time("ns"))

        chip.spawn(selects())
        await chip.host(lambda link: fam.St7735Driver(link).start())
        assert len(edges) == 6 and 120e6 <= edges[2] - edges[1] < 122e6, edges


# ---------------------------------------------------------------- TDM audio
async def tdm_master(bclk, fsync, sdin, sdout, frames, half, width, got):
    """The one that drives the clocks: data and frame sync change as BCLK falls, both ends sample as it rises. The
    frame sync begins with the last bit of a frame and lasts `width` bits."""
    time = theirs(1)
    channels = len(frames[0])
    bits = [frame[c] >> i & 1 for frame in frames for c in range(channels) for i in range(15, -1, -1)]
    period = 16 * channels
    received = []
    for number, bit in enumerate([0] + bits):           # the first bit carries only the frame sync
        sdin.drive(bit)
        fsync.drive(int(number % period < width))
        await time.wait(half)
        bclk.drive(1)
        received.append(sdout.read())
        await time.wait(half)
        bclk.drive(0)
    for at in range(1, len(received) - 15, 16):
        got.append(word(received[at:at + 16]))


async def run_tdm_target(dut, channels, half, width):
    sent, answers = vectors.tdm_frames(channels, vectors.TDM_RUN, 0x5A00), vectors.tdm_frames(channels, 6, 0x00C3)
    board = Board()
    fam.TdmTarget.add(board, channels=channels, frames=answers)
    noise(board, group=0)                   # the rings take the page of thread 0 only
    async with new_chip(dut, wires("ui3", "ui4", "ui5", "uio0", "uo4", "uo5")) as chip:
        bclk, fsync, sdin = (chip.wire(name, 0) for name in ("ui3", "ui4", "ui5"))
        bclk.drive(0)
        fsync.drive(0)
        sdin.drive(0)
        await chip.load(board)
        await delay(5_000)
        got = []
        await tdm_master(bclk, fsync, sdin, chip.wire("uio0"), sent, half, width, got)
        flat = [value for frame in answers for value in frame]
        expected = flat + [0] * (len(got) - len(flat))
        assert got == expected, [hex(v) for v in got[:20]]

        def work(link):
            port = fam.TdmTarget(link, channels=channels)
            return port.receive(), port.counts()

        frames, counts = await chip.host(work)
        assert frames == sent[:len(frames)] and len(frames) == vectors.TDM_RUN, (len(frames), counts)
        assert counts[0] == 0 and counts[2] == 0, counts


@cocotb.test()
async def tdm_target(dut):
    """The chip follows 8 channels at 48 kHz (BCLK 6.144 MHz), frame sync of one bit."""
    await run_tdm_target(dut, 8, 81.38, 1)


@cocotb.test(skip=RTL)
async def tdm_target_4(dut):
    """4 channels at 48 kHz, frame sync of half a frame."""
    await run_tdm_target(dut, 4, 162.76, 32)


async def tdm_slave(bclk, fsync, sdout, sdin, frames, got):
    """The one that follows: a frame sync seen at a rise of BCLK, and the next bit is the first of channel 0."""
    bits = [frame[c] >> i & 1 for frame in frames for c in range(len(frame)) for i in range(15, -1, -1)]
    sdin.drive(0)
    last, running, value, count = 0, False, 0, 0
    while True:
        await bclk.rising()
        level = fsync.read()
        if running:
            value, count = value << 1 | sdout.read(), count + 1
            if count == 16:
                got.append(value)
                value, count = 0, 0
        if level and not last and not running:
            running = True
        last = level
        if running:
            await Timer(30, unit="ns")
            sdin.drive(bits.pop(0) if bits else 0)


async def run_tdm_controller(dut, channels):
    sent, answers = vectors.tdm_frames(channels, 6, 0x00C3), vectors.tdm_frames(channels, vectors.TDM_RUN, 0x5A00)
    board = Board()
    fam.TdmController.add(board, channels=channels, frames=sent)
    noise(board, group=0)
    async with new_chip(dut, wires("uio0", "uio1", "uio2", "ui3", "uo4", "uo5")) as chip:
        got = []
        bclk, fsync, sdout = (chip.wire(name) for name in ("uio0", "uio1", "uio2"))
        slave = chip.spawn(tdm_slave(bclk, fsync, sdout, chip.wire("ui3", 0), answers, got))
        await chip.load(board)
        rate = fam.tdm_divider(channels, 48_000)[3]
        assert abs(rate / 48_000 - 1) < 0.002, rate
        # Stop the thread near the end of frame 12: the line unit sends what it holds and the clocks stop, so that the
        # wires of every run of this test hold the same words
        await delay((vectors.TDM_RUN * channels - 3 * channels // 4) * 1e9 / rate / channels)
        await chip.stop(0)
        await delay(20_000)
        flat = [value for frame in sent for value in frame]
        assert len(got) == vectors.TDM_RUN * channels and got == flat + [0] * (len(got) - len(flat)), len(got)
        frames = await chip.host(lambda link: fam.TdmController(link, channels=channels).receive())
        assert len(frames) >= vectors.TDM_RUN - 2 and frames[:10] == answers[:10], (len(frames), frames[:2])


@cocotb.test()
async def tdm_controller(dut):
    """The chip drives 8 channels at 48 kHz."""
    await run_tdm_controller(dut, 8)


@cocotb.test(skip=RTL)
async def tdm_controller_4(dut):
    """The chip drives 4 channels at 48 kHz."""
    await run_tdm_controller(dut, 4)


# ---------------------------------------------------------------- SDA2506
SDA_WIRES = ("uio0", "uio1", "uio2", "uo4", "uo5")


async def run_sda(dut, half):
    board = Board()
    fam.Sda2506.add(board, content=vectors.SDA_CONTENT)
    noise(board)
    chip = new_chip(dut, wires(*SDA_WIRES))
    chip.pull("uio2", rise_ns=1_000)
    chip.pull("uio0", level=0)
    async with chip:
        ce, clock, d = (chip.wire(name, 0) for name in SDA_WIRES[:3])
        ce.drive(0)
        clock.drive(0)
        d.release()
        await chip.load(board)
        time = theirs(100)
        await delay(5_000)

        async def send(value, count):
            ce.drive(1)
            await time.wait(half)
            for i in range(count):
                await time.wait(half / 2)
                d.open_drain(value >> i & 1)
                await time.wait(half / 2)
                clock.drive(1)
                await time.wait(half)
                clock.drive(0)
            await time.wait(half)

        async def read(address):
            await send(address, 8)
            d.release()
            ce.drive(0)
            await time.wait(half)
            value = 0
            for i in range(8):
                clock.drive(1)
                await time.wait(half)
                clock.drive(0)
                await time.wait(half)
                value |= d.read() << i
            ce.drive(1)
            await time.wait(half)
            return value

        async def change(address, value, erase, start=True):
            await send(0x8000 | address << 8 | value, 16)
            d.open_drain(1 if erase else 0)
            await time.wait(half)
            ce.drive(0)
            if start:
                await time.wait(half)
                clock.drive(1)
                await time.wait(half)
                clock.drive(0)
            await delay(20_000)                                 # the programming cycle
            ce.drive(1)
            d.release()
            await time.wait(half)

        memory = bytearray(vectors.SDA_CONTENT)
        for address in vectors.SDA_READS:
            assert await read(address) == memory[address]
        for address, value in vectors.SDA_WRITES:
            await change(address, value, False)
            memory[address] = value
            assert await read(address) == value
        await change(vectors.SDA_ERASE, 0, True)
        memory[vectors.SDA_ERASE] = 0xFF
        assert await read(vectors.SDA_ERASE) == 0xFF
        got = await chip.host(lambda link: (fam.Sda2506(link).read(), fam.Sda2506(link).changes()))
        assert got == (bytes(memory), 3), got[1]


@cocotb.test()
async def sda_memory(dut):
    """The chip is the SDA2506, CLK at 100 kHz; 250 kHz on the RTL."""
    await run_sda(dut, 2_000 if RTL else 5_000)


@cocotb.test()
async def sda_hold(dut):
    """D as late and as short as the data sheet lets it be: still only from 2.5 us before to 2.5 us after each fall of
    CLK (tHD), and the other level in the rest of the bit. CLK at 100 kHz."""
    board = Board()
    fam.Sda2506.add(board, content=vectors.SDA_CONTENT)
    noise(board)
    chip = new_chip(dut, wires(*SDA_WIRES))
    chip.pull("uio2", rise_ns=100)
    chip.pull("uio0", level=0)
    async with chip:
        ce, clock, d = (chip.wire(name, 0) for name in SDA_WIRES[:3])
        ce.drive(0)
        clock.drive(0)
        d.release()
        await chip.load(board)
        await delay(5_000)

        async def send(value, count):
            ce.drive(1)
            await delay(5_000)
            for bit in (value >> i & 1 for i in range(count)):
                d.open_drain(1 - bit)
                clock.drive(1)
                await delay(2_500)
                d.open_drain(bit)
                await delay(2_500)
                clock.drive(0)
                await delay(2_500)
                d.open_drain(1 - bit)
                await delay(2_500)

        async def read(address):
            await send(address, 8)
            d.release()
            ce.drive(0)
            value = 0
            for i in range(8):
                await delay(5_000)
                clock.drive(1)
                await delay(5_000)
                clock.drive(0)
                await delay(2_500)                              # tDD
                value |= d.read() << i
            ce.drive(1)
            await delay(5_000)
            return value

        address, value = vectors.SDA_WRITES[0]
        for where in (1, address) if RTL else (*vectors.SDA_READS, 0x2A, address):
            got = await read(where)
            assert got == vectors.SDA_CONTENT[where], (where, got)
        await send(0x8000 | address << 8 | value, 16)
        d.open_drain(0)
        ce.drive(0)
        await delay(5_000)
        clock.drive(1)
        await delay(5_000)
        clock.drive(0)
        await delay(5_000)
        ce.drive(1)
        d.release()
        await delay(5_000)
        assert await read(address) == value
        assert await chip.host(lambda link: fam.Sda2506(link).changes()) == 1


@cocotb.test()
async def sda_start_pulse(dut):
    """What the radio of the recordings does when it is switched on: CE rises with CLK and D high and falls after that
    one clock, before CLK falls. Without a whole pulse of CLK after CE falls nothing is written (data sheet,
    Reset)."""
    board = Board()
    fam.Sda2506.add(board, content=vectors.SDA_CONTENT)
    chip = new_chip(dut, wires(*SDA_WIRES[:3]))
    chip.pull("uio2", rise_ns=1_000)
    chip.pull("uio0", level=0)
    async with chip:
        ce, clock, d = (chip.wire(name, 0) for name in SDA_WIRES[:3])

        async def moves(*levels):
            for what, level in levels:
                {"ce": ce.drive, "clock": clock.drive, "d": d.open_drain}[what](level)
                if what != "ce" or not level:                   # CE rises together with CLK
                    await delay(3_000)

        async def state():
            return await chip.host(lambda link: (fam.Sda2506(link).read(), fam.Sda2506(link).changes()))

        ce.drive(0)
        clock.drive(0)
        d.release()
        await chip.load(board)
        await delay(5_000)
        for level in (1, 0):                                    # an erase and a write
            await moves(("d", level), ("ce", 1), ("clock", 1), ("ce", 0), ("clock", 0), ("d", 0), ("d", 1))
            await moves(("ce", 1), ("d", 1), ("ce", 0), ("d", 1))               # and a select without a clock
            assert await state() == (vectors.SDA_CONTENT, 0), level
        # A whole command, 16 bits for address 3. CE goes up again without the start pulse, and then with it.
        await moves(("ce", 1), ("d", 1))
        for i in range(16):
            await moves(("d", 0x83A5 >> i & 1), ("clock", 1), ("clock", 0))
        await moves(("d", 0), ("ce", 0), ("ce", 1), ("d", 0))
        assert await state() == (vectors.SDA_CONTENT, 0)
        await moves(("ce", 0), ("clock", 1))
        assert await state() == (vectors.SDA_CONTENT, 0)
        await moves(("clock", 0))                               # the bits of the command are still there
        memory = bytearray(vectors.SDA_CONTENT)
        memory[3] = 0xA5
        assert await state() == (bytes(memory), 1)


SDA_STILL = 2_490                               # ns: tHD, 2.5 us, with the 100 ppm of the chip


async def sda_still(ce, clock, d):
    """D does not move for 2.5 us on both sides of a fall of CLK while CE is high, and CLK keeps its times: 2.5 to 60 us
    high, 5 us low. The data sheet: data hold before and after the falling edge, tH and tL."""
    moved = fell = -1e9
    rose = None
    while True:
        levels = ce.read(), clock.read(), d.read()
        await First(clock.change(), d.change())
        now = get_sim_time("ns")
        if levels[2] != d.read():
            assert not ce.read() or now - fell >= SDA_STILL, ("D after the fall", now - fell)
            moved = now
        if levels[1] and not clock.read() and rose is not None:
            assert not ce.read() or now - moved >= SDA_STILL, ("D before the fall", now - moved)
            assert SDA_STILL <= now - rose <= 60_010, ("CLK high", now - rose)
            fell = now
        elif clock.read() and not levels[1]:
            assert now - fell >= 2 * SDA_STILL, ("CLK low", now - fell)
            rose = now


async def sda_model(ce, clock, d, memory, program_ns):
    """The same memory, for the chip as its controller. It takes D at the falls of CLK, and a write or an erase only
    holds if CE stays low for program_ns and D says the same from the fall of CE to the end of the start pulse."""
    d.release()
    bits = []
    while True:
        before = ce.read()
        await First(clock.falling(), ce.change())
        if ce.read() and before:
            bits.append(d.read())
        elif ce.read():
            d.release()
        else:
            last = bits[-16:]
            value = sum(bit << i for i, bit in enumerate(last)) << 16 - len(last)
            address, bits = value >> 8 & 127, []
            if value >> 15:                                     # it begins at the end of the start pulse
                erase = d.read()
                await First(clock.falling(), ce.rising())
                if not ce.read():
                    assert d.read() == erase
                    start = get_sim_time("ns")
                    await ce.rising()
                    if get_sim_time("ns") - start >= program_ns:
                        memory[address] = 0xFF if erase else value & 0xFF
            else:
                for i in range(8):
                    await First(clock.falling(), ce.rising())
                    if ce.read():
                        break
                    await Timer(200, unit="ns")
                    d.open_drain(memory[address] >> i & 1)
                await ce.rising()
                d.release()


@cocotb.test()
async def sda_controller(dut):
    """The chip reads and writes an SDA2506 at 20 kHz; 100 kHz on the RTL."""
    board = Board()
    fam.Sda2506Controller.add(board, hz=100_000 if RTL else 20_000)
    noise(board)
    chip = new_chip(dut, wires(*SDA_WIRES, "uo6"))
    chip.pull("uio2", rise_ns=1_000)
    chip.pull("uio0", level=0)
    async with chip:
        memory = bytearray(vectors.SDA_CONTENT)
        pins = chip.wire("uio0"), chip.wire("uio1"), chip.wire("uio2", 0)
        chip.spawn(sda_model(*pins, memory, 100_000))
        chip.spawn(sda_still(*pins))
        await chip.load(board)
        await delay(5_000)

        def work(link):
            eeprom = fam.Sda2506Controller(link, program_ms=0.1)
            got = [eeprom.read(address) for address in vectors.SDA_READS]
            for address, value in vectors.SDA_WRITES:
                eeprom.write(address, value)
                got.append(eeprom.read(address))
            eeprom.erase(vectors.SDA_ERASE)
            got.append(eeprom.read(vectors.SDA_ERASE))
            return got

        got = await chip.host(work)
        expected = [vectors.SDA_CONTENT[a] for a in vectors.SDA_READS] + [v for _, v in vectors.SDA_WRITES] + [0xFF]
        assert got == expected, got


@cocotb.test(skip=RTL)
async def sda_programming(dut):
    """Left alone, the controller gives a write the 10 ms that the data sheet wants."""
    board = Board()
    fam.Sda2506Controller.add(board, hz=100_000)
    chip = new_chip(dut, wires(*SDA_WIRES[:3], "uo6"))
    chip.pull("uio2", rise_ns=1_000)
    chip.pull("uio0", level=0)
    async with chip:
        memory = bytearray(vectors.SDA_CONTENT)
        chip.spawn(sda_model(chip.wire("uio0"), chip.wire("uio1"), chip.wire("uio2", 0), memory, 10_000_000))
        await chip.load(board)
        address, value = vectors.SDA_WRITES[0]

        def work(link):
            eeprom = fam.Sda2506Controller(link)
            eeprom.write(address, value)
            return eeprom.read(address)

        assert await chip.host(work) == value


# ---------------------------------------------------------------- AC'97
AC97_HALF = 40.69                               # ns: BIT_CLK at 12.288 MHz


async def ac97_codec(bit_clk, sync, sdata_out, sdata_in, frames, got):
    """A codec: it drives the clock, moves its data at each rise and reads at each fall. A frame begins one bit after
    SYNC is first seen high."""
    time = theirs(0)
    bits = [[(tag << 240 | sum(slot << 220 - 20 * i for i, slot in enumerate(slots))) >> 255 - n & 1
             for n in range(256)] for tag, slots in frames]
    current, n, last, value = None, 0, 0, 0
    sdata_in.drive(0)
    bit_clk.drive(0)
    while True:
        await time.wait(AC97_HALF)
        bit_clk.drive(1)
        sdata_in.drive(current[n] if current else 0)
        await time.wait(AC97_HALF)
        level, bit = sync.read(), sdata_out.read()
        bit_clk.drive(0)
        if current:
            value = value << 1 | bit
            n += 1
            if n == 256:
                got.append((value >> 240, [value >> 220 - 20 * i & 0xFFFFF for i in range(11)]))
                current = None
        if level and not last:
            current, n, value = bits.pop(0) if bits else [0] * 256, 0, 0
        last = level


async def margins(clock, wire, worst):
    """worst[0]: the shortest time from a change of the wire to the next fall of the clock, worst[1]: from the last
    fall to a change, in ns."""
    fell = changed = None

    async def falls():
        nonlocal fell, changed
        while True:
            await clock.falling()
            fell = get_sim_time("ns")
            if changed is not None:
                worst[0] = min(worst[0], fell - changed)
                changed = None

    task = cocotb.start_soon(falls())
    try:
        while True:
            await wire.change()
            changed = get_sim_time("ns")
            if fell is not None:
                worst[1] = min(worst[1], changed - fell)
    finally:
        task.cancel()


@cocotb.test()
async def ac97_controller(dut):
    """The chip follows a BIT_CLK of 12.288 MHz: 4 frames out, then frames of zeros until the receive ring is
    full; what the codec sends is read back. Slots that the tag does not declare are zeros on the wire."""
    board = Board()
    fam.Ac97Controller.add(board, frames=vectors.AC97_OUT)
    noise(board, group=0)
    chip = new_chip(dut, wires("ui3", "ui4", "uio0", "uio1", "uo4", "uo5"))
    chip.pull("uio1", level=0)
    async with chip:
        bit_clk, sdata_in = chip.wire("ui3", 0), chip.wire("ui4", 0)
        sdata_out, sync = chip.wire("uio0"), chip.wire("uio1")
        bit_clk.drive(0)
        sdata_in.drive(0)
        await chip.load(board)
        got, worst = [], [1e9, 1e9]
        chip.spawn(ac97_codec(bit_clk, sync, sdata_out, sdata_in, vectors.AC97_IN, got))
        chip.spawn(margins(bit_clk, sdata_out, worst))
        chip.spawn(margins(bit_clk, sync, worst))
        rises = []

        async def frame_syncs():
            while True:
                await sync.rising()
                rises.append(get_sim_time("ns"))

        chip.spawn(frame_syncs())
        await delay(218_000)                    # in the eleventh frame; all after the fourth are empty
        await chip.stop(0)
        await delay(40_000)
        empty = (0, [0] * 11)
        full = [(tag, slots + [0] * (11 - len(slots))) for tag, slots in vectors.AC97_WIRE]
        periods = [b - a for a, b in zip(rises, rises[1:])]
        cocotb.log.info("frames of %s bits", sorted({round(t / AC97_HALF / 2) for t in periods}))
        assert all(abs(t - 512 * AC97_HALF) < 40 for t in periods), periods
        assert len(periods) >= 10 and got == full + [empty] * (len(got) - 4) and len(got) >= 11, (len(got), got[:4])
        cocotb.log.info("SDATA_OUT and SYNC: %.1f ns before a fall, %.1f ns after it", *worst)
        def work(link):
            port = fam.Ac97Controller(link)
            return port.receive(), port.counts()

        frames, counts = await chip.host(work)
        assert counts[0] >= 1 and len(frames) == 8, (len(frames), counts)        # the ring holds 8; the rest is counted
        answers = [(tag, slots + [0] * (11 - len(slots))) for tag, slots in vectors.AC97_IN]
        assert frames[:3] == answers[:3], frames[:3]


# ---------------------------------------------------------------- Maple bus
MAPLE_HALF = 250                                # ns: 2 Mbit/s


def checked(frame):
    value = 0
    for byte in frame:
        value ^= byte
    return bytes(frame) + bytes([value])


class MapleEnd:
    """The other end: open drain on two wires."""

    def __init__(self, chip):
        self.a, self.b = chip.wire("uio0", 0), chip.wire("uio1", 0)
        self.time = theirs()
        self.a.release()
        self.b.release()

    async def level(self, a, b):
        self.a.open_drain(a)
        self.b.open_drain(b)
        await self.time.wait(MAPLE_HALF)

    async def send(self, frame):
        await self.level(0, 1)
        for _ in range(4):
            await self.level(0, 0)
            await self.level(0, 1)
        await self.level(1, 1)
        bits = [byte >> i & 1 for byte in checked(frame) for i in range(7, -1, -1)]
        for number, bit in enumerate(bits):
            if number & 1:
                await self.level(bit, 1)
                await self.level(bit, 0)
            else:
                await self.level(1, bit)
                await self.level(0, bit)
        await self.level(1, 1)                      # the end: one more pulse of SDCKB, and SDCKA falls twice
        for a in (1, 0, 1, 0, 1):
            await self.level(a, 0)
        await self.level(1, 1)

    async def receive(self):
        a, b = self.a, self.b
        while True:
            await a.falling()
            if not b.read():
                continue
            falls = 0
            while True:
                before = b.read()
                await First(a.rising(), b.change())
                if a.read():
                    break
                falls += before and not b.read()
            if falls == 4:
                break
        bits, risen = [], False                         # risen: SDCKB pulsed with SDCKA high since the last bit
        while True:
            while True:
                was_a, was_b = a.read(), b.read()
                await First(a.change(), b.change())
                if was_a and not a.read():
                    break
                risen |= a.read() and was_b and not b.read()
            bits.append(b.read())
            pulse, risen = risen, False
            was_a, was_b = a.read(), b.read()
            while True:
                await First(a.change(), b.change())
                now_a, now_b = a.read(), b.read()
                if was_b and not now_b:
                    bits.append(now_a)
                    break
                if was_a and not now_a:                  # SDCKA fell twice: the end
                    count = (len(bits) - 1) // 8
                    data = bytes(sum(bit << 7 - i for i, bit in enumerate(bits[8 * n:8 * n + 8]))
                                 for n in range(count))
                    assert len(bits) == 8 * count + 1 and pulse, "no pulse of SDCKB before the end"
                    return data
                was_a, was_b = now_a, now_b


def maple_chip(dut):
    chip = new_chip(dut, wires("uio0", "uio1", "uo4", "uo5"))
    for pin in ("uio0", "uio1"):
        chip.pull(pin, rise_ns=100)
    return chip


@cocotb.test()
async def maple_peripheral(dut):
    """The chip is a controller of a Dreamcast: it answers the requests for its address."""
    board = Board()
    fam.Maple.add(board, address=0x20)
    noise(board)
    async with maple_chip(dut) as chip:
        other = MapleEnd(chip)
        await chip.load(board)
        await chip.host(lambda link: fam.Maple(link).answer(vectors.MAPLE_ANSWER))
        reply = chip.spawn(other.receive())
        await other.send(vectors.MAPLE_REQUEST)
        await delay(100)
        reply.cancel()                              # what it has seen so far is our own request
        reply = chip.spawn(other.receive())
        assert await reply == checked(vectors.MAPLE_ANSWER)
        got = await chip.host(lambda link: (fam.Maple(link).received(), fam.Maple(link).counts()))
        assert got == (vectors.MAPLE_REQUEST, (1, 0)), got


@cocotb.test()
async def maple_host(dut):
    """The chip is the host: a request, the answer of the peripheral, and the longest frame."""
    board = Board()
    fam.Maple.add(board)
    noise(board)
    async with maple_chip(dut) as chip:
        other = MapleEnd(chip)
        await chip.load(board)
        await delay(2_000)
        seen = []

        async def peripheral():
            for answer in (vectors.MAPLE_ANSWER, vectors.MAPLE_LONG):
                seen.append(await other.receive())
                await delay(5_000)
                await other.send(answer)

        task = chip.spawn(peripheral())
        for answer in (vectors.MAPLE_ANSWER, vectors.MAPLE_LONG):
            await chip.host(lambda link: fam.Maple(link).send(vectors.MAPLE_REQUEST))
            await delay(600_000 if len(answer) > 100 else 120_000)
            got = await chip.host(lambda link: fam.Maple(link).received())
            assert got == answer, got
        await task
        assert seen == [checked(vectors.MAPLE_REQUEST)] * 2, seen


# ---------------------------------------------------------------- FlexRay
async def flexray_model(wire, frame, bit, spoil=None):
    """The frame on the bus of another node: 5 bits low, the frame start, each byte after its 1 0, then 0 1."""
    time = theirs()
    bits = [0] * 5 + [1]
    for number, byte in enumerate(frame):
        if number == spoil:
            byte ^= 0x10
        bits += [1, 0] + [byte >> i & 1 for i in range(7, -1, -1)]
    for value in bits + [0, 1]:
        wire.drive(value)
        await time.wait(bit)


async def run_flexray(dut, bitrate):
    board = Board()
    fam.FlexRay.add(board, bitrate=bitrate)
    noise(board)
    async with new_chip(dut, wires("uio0", "ui3", "uo4", "uo5")) as chip:
        rx = chip.wire("ui3", 0)
        rx.drive(1)
        await chip.load(board)
        await delay(3_000)
        bit = 1e9 / bitrate
        await chip.host(lambda link: fam.FlexRay(link).send(fam.flexray_frame(*[vectors.FLEXRAY_OUT[i] for i in
                                                                               (0, 2, 1)])))
        await delay(40 * bit)
        frame_id, cycle, payload = vectors.FLEXRAY_IN
        frame = fam.flexray_frame(frame_id, payload, cycle)

        def state(link):
            port = fam.FlexRay(link)
            return port.received(), port.counts()

        await flexray_model(rx, frame, bit)
        await delay(40 * bit)
        assert await chip.host(state) == (vectors.FLEXRAY_IN, (1, 0))
        await flexray_model(rx, frame, bit, spoil=9)         # a wrong byte: the CRC does not match
        await delay(40 * bit)
        assert await chip.host(state) == (None, (1, 1))


@cocotb.test()
async def flexray_10m(dut):
    """One frame out and one in at 10 Mbit/s: 6 clocks of the chip for a bit."""
    await run_flexray(dut, 10_000_000)


def flexray_bits(frame, start=5, high=2):
    """start low bits, the frame start sequence and the first bit of the byte start sequence, the bytes, 0 1."""
    bits = [0] * start + [1] * (high - 1)
    for byte in frame:
        bits += [1, 0] + [byte >> i & 1 for i in range(7, -1, -1)]
    return bits + [0, 1]


@cocotb.test()
async def flexray_ends(dut):
    """What follows the end of a frame is no frame: the trailing sequence of a dynamic one (standard 2.1A, 3.2.1.1.5),
    and a broken one is refused (3.2.6.3). A pulse of one clock is not seen (3.2.2). The next frame can come after 11
    bits."""
    rate = 10_000_000
    bit, clock = 1e9 / rate, 1e9 / 60e6
    board = Board()
    fam.FlexRay.add(board, bitrate=rate)
    noise(board)
    frames = [fam.flexray_frame(number, bytes([number] * (4 if RTL else 16)), number) for number in range(1, 5)]
    async with new_chip(dut, wires("uio0", "ui3", "uo4", "uo5")) as chip:
        rx = chip.wire("ui3", 0)
        rx.drive(1)
        await chip.load(board)
        await delay(3_000)
        time, good, bad = theirs(), 0, 0

        async def play(bits, pulse=None):
            """pulse: (bit, clocks of the chip after its start) of a pulse that one clock sees."""
            for i, value in enumerate(bits):
                rx.drive(value)
                if pulse and pulse[0] == i:
                    after, length = pulse[1] * clock, 0.85 * clock
                    await time.wait(after)
                    rx.drive(1 - value)
                    await time.wait(length)
                    rx.drive(value)
                    await time.wait(bit - after - length)
                else:
                    await time.wait(bit)

        async def expect(frame, what):
            await play([1] * 40)
            got, counts = await chip.host(lambda link: (fam.FlexRay(link).received(), fam.FlexRay(link).counts()))
            number = frame and (frame[1], frame[4] & 63, frame[5:-3])
            assert (got, counts) == (number, (good, bad)), (what, got, counts, (good, bad))

        for trailing in (1, 2, 13) if RTL else (1, 2, 3, 5, 8, 13, 40, 90):     # a dynamic frame, and another behind
            await play(flexray_bits(frames[0]) + [0] * trailing + [1])
            good += 1
            await expect(frames[0], ("trailing", trailing))
            await play(flexray_bits(frames[0]) + [0] * trailing + [1] * 12 + flexray_bits(frames[1], start=3))
            good += 2
            await expect(frames[1], ("next", trailing))
        await play([0] * 30 + [1])                                              # a symbol
        await expect(frames[1], "symbol")
        await play([1, 1], pulse=(0, 2))                                        # a pulse on the idle bus
        await expect(frames[1], "pulse")

        whole = flexray_bits(frames[2])
        for name, at in (("first bit of a start", 26), ("second bit of a start", 27), ("length", 30), ("data", 42),
                         ("end", len(whole) - 2)):
            broken = list(whole)
            broken[at] ^= 1
            await play(broken + [1] * 20 + flexray_bits(frames[3]) + [1] * 40)      # the next one is taken
            good += 1
            before, (_, bad) = bad, await chip.host(lambda link: fam.FlexRay(link).counts())
            assert before < bad < before + 5, (name, before, bad)
            await expect(frames[3], ("after", name))
            await play(broken)
            await play([1] * 40)
            before, (_, bad) = bad, await chip.host(lambda link: fam.FlexRay(link).counts())
            assert bad > before, name
            await expect(None, name)
        if not RTL:
            for start in range(18):                                             # any length of the start sequence
                await play([0] * 2)
                await time.wait(start * clock / 3)
                await play(flexray_bits(frames[2], start=1))
                good += 1
                await expect(frames[2], ("start", start))
            for at in range(0, len(whole) - 1, 3):                              # a pulse in each place of a bit
                await play(whole, pulse=(at, 5 * (at % 7) / 6))
                good += 1
                await expect(frames[2], ("pulse", at))


class FlexRayStandard:
    """What a receiver of the standard 2.1A makes of a wire, written from its text and not from the chip: eight samples
    for a bit (3.2.1), the majority of the last five (3.2.2), the sample counter that only a fall moves and that a byte
    holds (3.2.3), and the decoding of 3.2.6. It gets the edges of the wire as [(ns, level)]."""

    def __init__(self, bit):
        self.sample = bit / 8

    def strobes(self, edges, end):
        """The strobed bits. send() says if the last one was of a byte."""
        window, count, armed, voted, at, level = [1] * 5, 1, True, 1, 0, 1
        edges, now, inside = list(edges), edges[0][0] - 160 * self.sample, False
        while now < end:
            while at < len(edges) and edges[at][0] <= now:
                level, at = edges[at][1], at + 1
            window = window[1:] + [level]
            before, voted = voted, int(sum(window) >= 3)
            if armed and before and not voted:
                count, armed = 1, False
            elif count == 5:
                inside = yield voted
                armed = armed or bool(voted and not inside)
            count = count % 8 + 1
            now += self.sample

    def events(self, edges, end):
        """("frame", its bytes) and ("error", what), in order. A transmission start of any length is taken: 30 or more
        bits of it are a symbol, which is neither."""
        source = self.strobes(edges, end)
        bit, ones, out = next(source), 0, []

        def more(inside=False):
            nonlocal bit, ones
            bit = source.send(inside)
            ones = ones + 1 if bit else 0
            return bit

        try:
            while True:
                while ones < 11:                        # the idle delimiter, and then the start
                    more()
                while bit:
                    more()
                event = self.frame(more)
                if event:
                    out.append(event)
        except StopIteration:
            return out

    def frame(self, more):
        low, high = 1, 1
        while not more():
            low += 1
        if low >= 30:
            return None
        while more():
            high += 1
            if high > 3:
                return "error", "start"
        data, wanted = [], 8
        while True:
            value = 0
            for i in range(8):
                value = value << 1 | more(inside=i > 0)
            data.append(value)
            if len(data) == 5:
                head = int.from_bytes(bytes(data), "big")
                if flexray_crc(head >> 17 & 0xFFFFF, 20, 0x385, 11, 0x01A) != head >> 6 & 0x7FF:
                    return "error", "header CRC"
                wanted = 8 + 2 * (head >> 17 & 0x7F)
            if len(data) == wanted:
                break
            if not more(inside=True) or more():
                return "error", "byte start"
        if more(inside=True) or not more():
            return "error", "end"
        body = int.from_bytes(bytes(data[:-3]), "big")
        if flexray_crc(body, 8 * len(data) - 24, 0x5D6DCB, 24, 0xFEDCBA) != int.from_bytes(bytes(data[-3:]), "big"):
            return "error", "frame CRC"
        return "frame", bytes(data)


def flexray_crc(value, bits, poly, size, start):
    """Division of start * x^bits + value * x^size by the polynomial."""
    poly |= 1 << size
    value = value << size ^ start << bits
    for i in range(bits + size - 1, size - 1, -1):
        if value >> i & 1:
            value ^= poly << i - size
    return value


def flexray_remade(frame, **changed):
    """The frame with a changed header CRC or payload length, and the CRC of the frame made again."""
    head = int.from_bytes(frame[:5], "big") ^ changed.get("crc", 0) << 6 ^ changed.get("length", 0) << 17
    body = head.to_bytes(5, "big") + frame[5:-3]
    return body + flexray_crc(int.from_bytes(body, "big"), 8 * len(body), 0x5D6DCB, 24, 0xFEDCBA).to_bytes(3, "big")


FLEXRAY_KINDS = ("good", "good", "good", "good", "dynamic", "one high", "three high", "four high", "header crc",
                 "length", "frame crc", "end", "end low", "byte start", "symbol")


def flexray_item(rng, kind):
    """The bits of one thing on the bus, which ends with a 1, without the idle time behind it."""
    size = rng.choice((0, 0, 1, 2, 5))
    frame = fam.flexray_frame(rng.randrange(1, 2048), rng.randbytes(2 * size), rng.randrange(64))
    start, high = rng.randrange(3, 16), {"one high": 1, "three high": 3, "four high": 4}.get(kind, 2)
    if kind == "header crc":
        frame = flexray_remade(frame, crc=1 << rng.randrange(11))
    elif kind == "length":
        frame = flexray_remade(frame, length=1)
    elif kind == "frame crc":
        frame = frame[:-1] + bytes([frame[-1] ^ 1 << rng.randrange(8)])
    if kind == "symbol":
        return [0] * rng.randrange(40, 60) + [1]
    bits = flexray_bits(frame, start, high=high)
    if kind == "byte start":
        bits[start + high - 1 + 10 * rng.randrange(1, len(frame)) + rng.randrange(2)] ^= 1
    elif kind == "end":
        bits[-2] = 1
    elif kind == "end low":
        bits[-1:] = [0, 1]
    elif kind == "dynamic":
        bits[-1:] = [1] + [0] * rng.randrange(1, 20) + [1]
    return bits


async def run_flexray_streams(dut, bitrate, rounds, seed):
    """Random things on the bus, as close as eleven bits, from a sender up to 1,500 ppm off whose rises come up to 30
    ns late or early. The chip has to count what the receiver of the standard counts, but for a start with four HIGH
    bits: it is no frame for the chip either, but it does not count it."""
    rng = random.Random(seed)
    cocotb.log.info("seed %d", seed)
    board = Board()
    fam.FlexRay.add(board, bitrate=bitrate)
    noise(board)
    async with new_chip(dut, wires("uio0", "ui3", "uo4", "uo5")) as chip:
        rx, good, bad, seen = chip.wire("ui3", 0), 0, 0, {}
        rx.drive(1)
        await chip.load(board)
        await delay(3_000)
        for number in range(rounds):
            bit = 1e9 / bitrate * (1 + rng.uniform(-0.0015, 0.0015))
            skew, kinds = rng.uniform(-0.3, 0.3) * 100, [rng.choice(FLEXRAY_KINDS) for _ in range(6)]
            bits = [1] * 2
            for kind in kinds:
                bits += flexray_item(rng, kind) + [1] * rng.choice((11, 11, 11, 12, 13, 30))
            edges, last = [], 1
            for i, value in enumerate(bits):
                if value != last:
                    edges.append((i * bit + (skew if value else 0) + 100, value))
                    last = value
            at = 0
            for when, value in edges:
                await delay(when - at)
                rx.drive(value)
                at = when
            await delay(60 * bit + 12_000)
            events = FlexRayStandard(1e9 / bitrate).events(edges, edges[-1][0] + 40 * bit)
            frames = [data for what, data in events if what == "frame"]
            good, bad = good + len(frames), bad + sum(what == "error" and reason != "start" for what, reason in events)
            for what, reason in events:
                seen[what if what == "frame" else reason] = seen.get(what if what == "frame" else reason, 0) + 1

            def state(link):
                port = fam.FlexRay(link)
                return port.counts(), port.received(), link.read(0, isa.sys_address("ERR"), 2)

            counts, got, errors = await chip.host(state)
            assert counts == (good, bad), (seed, number, kinds, counts, (good, bad), events)
            if events and events[-1][0] == "frame":
                frame = frames[-1]
                assert got == ((frame[0] & 7) << 8 | frame[1], frame[4] & 63, frame[5:-3]), (seed, number, got)
            assert not errors[0] and not errors[1] & (isa.ERR2_OVERRUN | isa.ERR2_GAP), (seed, number, errors)
        cocotb.log.info("the standard: %s", seen)
        assert RTL or len(seen) == 6, seen


@cocotb.test()
async def flexray_streams(dut):
    """240 random things at 10 Mbit/s, 24 on the RTL."""
    await run_flexray_streams(dut, 10_000_000, 4 if RTL else 40, int(os.getenv("SEED", "1")))


@cocotb.test(skip=RTL)
async def flexray_streams_slower(dut):
    """60 at 5 Mbit/s and 60 at 2.5 Mbit/s."""
    for bitrate in (5_000_000, 2_500_000):
        await run_flexray_streams(dut, bitrate, 10, int(os.getenv("SEED", "1")))


@cocotb.test()
async def flexray_sends(dut):
    """The receiver of the standard takes the frames that the chip sends. The chip hears itself, 150 ns later, and it
    is no frame for it; an answer eleven bits behind its own frame is one."""
    board = Board()
    fam.FlexRay.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "ui3", "uo4", "uo5")) as chip:
        tx, rx, edges = chip.wire("uio0"), chip.wire("ui3", 0), []
        rx.drive(1)
        await chip.load(board)
        await delay(3_000)

        async def echo():
            while True:
                await tx.change()
                edges.append((get_sim_time("ns"), tx.read()))
                chip.spawn(later(tx.read()))

        async def later(level):
            await delay(150)
            rx.drive(level)

        task, good, sent = chip.spawn(echo()), 0, []
        for size in (0, 2, 16) if RTL else (0, 2, 16, 40, 112):
            frame = fam.flexray_frame(size + 1, bytes(i * 91 + size & 0xFF for i in range(size)), size & 63)
            sent.append(("frame", frame))
            answer = fam.flexray_frame(1900 + size, bytes([size, 1]))
            host = chip.spawn(chip.host(lambda link: fam.FlexRay(link).send(frame)))
            await tx.falling()
            await delay(100 * (5 + 2 + 10 * len(frame) + 12) + 150)
            await flexray_model(rx, answer, 100)
            good += 1
            await host
            await delay(3_000)
            got = await chip.host(lambda link: (fam.FlexRay(link).received(), fam.FlexRay(link).counts()))
            assert got == ((1900 + size, 0, bytes([size, 1])), (good, 0)), got
        task.cancel()
        assert FlexRayStandard(100).events(edges, edges[-1][0] + 3_000) == sent


@cocotb.test(skip=RTL)
async def flexray_5m(dut):
    """The same as flexray_10m at 5 Mbit/s."""
    await run_flexray(dut, 5_000_000)


@cocotb.test(skip=RTL)
async def flexray_slower(dut):
    """And at 2.5 Mbit/s."""
    await run_flexray(dut, 2_500_000)


# ---------------------------------------------------------------- AUD
AUD_WIRES = ("uio0", "uio1", "uio2", "uio3", "uio4", "uio5", "uo4", "uo5")


async def aud_moves(clock, others, worst):
    """The shortest time in ns from a change of SYNC or of the data to the next fall of CK (worst[0]), and from a rise
    of CK to a change (worst[1]), which is less than 0 if they move with CK low."""
    rose = moved = None
    levels = [wire.read() for wire in others]
    while True:
        before = clock.read()
        await First(clock.change(), *(wire.change() for wire in others))
        now = get_sim_time("ns")
        if [wire.read() for wire in others] != levels:
            levels, moved = [wire.read() for wire in others], now
            if rose is not None:
                worst[1] = min(worst[1], now - rose if before and clock.read() else -1)
        if clock.read() and not before:
            rose = now
        elif before and not clock.read() and rose is not None and moved is not None:
            worst[0] = min(worst[0], now - moved)


@cocotb.test()
async def aud_source(dut):
    """The chip sends the trace of seven branches. The wires move after the rise of CK and are still at its fall."""
    board = Board()
    fam.AudSource.add(board, addresses=vectors.AUD_ADDRESSES)
    noise(board)
    async with new_chip(dut, wires(*AUD_WIRES)) as chip:
        await chip.load(board)
        worst = [1e9, 1e9]
        chip.spawn(aud_moves(chip.wire("uio4"), [chip.wire("uio%d" % i) for i in (0, 1, 2, 3, 5)], worst))
        await delay(60_000)
        assert worst[0] > 50 and worst[1] > 0, worst
        got = await chip.host(lambda link: link.read_word(0, 1))
        assert got == len(vectors.AUD_ADDRESSES), got


async def aud_model(data, clock, sync, addresses, half):
    """The port moves its wires 0 to 40 ns after the rise of CK (SH7055 manual, figure 26.25)."""
    time, last, late = theirs(), 0, 0

    async def cycle(command, value):
        nonlocal late
        clock.drive(1)
        late = 40 - late
        await time.wait(late + 1)
        sync.drive(command)
        for i, wire in enumerate(data):
            wire.drive(value >> i & 1)
        await time.wait(half - late - 1)
        clock.drive(0)
        await time.wait(half)

    await cycle(1, 3)
    for address in addresses:
        changed = address ^ last
        size = 8 if changed >> 16 else 4 if changed >> 8 else 2 if changed >> 4 else 1
        await cycle(1, {1: 8, 2: 9, 4: 10, 8: 11}[size])
        for i in range(size):
            await cycle(0, address >> 4 * i & 15)
        last = address
        await cycle(1, 3)
        await cycle(1, 3)


@cocotb.test()
async def aud_probe(dut):
    """The chip reads the trace of seven branches, CK at 500 kHz."""
    board = Board()
    fam.AudProbe.add(board)
    noise(board)
    async with new_chip(dut, wires(*AUD_WIRES)) as chip:
        pins = [chip.wire(name, 0) for name in AUD_WIRES[:6]]
        for wire in pins:
            wire.drive(0)
        await chip.load(board)
        await delay(5_000)
        await aud_model(pins[:4], pins[4], pins[5], vectors.AUD_ADDRESSES, 1_000)
        await delay(5_000)
        got = await chip.host(lambda link: fam.AudProbe(link).addresses())
        assert got == vectors.AUD_ADDRESSES, [hex(a) for a in got]
