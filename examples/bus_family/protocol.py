"""The devices of bus_family, each one as the device and as the controller of its bus, with two busy neighbours."""
import binascii
import os

import cocotb

from bench import Chip
from common import Timebase, delay
from devices.i2c.device import I2cChecker, I2cController, I2cEeprom24C02, I2cRegisterSensor
from devices.spi.device import Controller, Format, Target
from quartet.asm import assemble
from quartet.board import Board

import bus_family as bus
import vectors

RTL = os.getenv("CHIP") == "rtl"
PPM = 100                               # of the chip; the other side is this much off in the other direction

NOISE = """
.pin P, uo4
        ldi   r0, 0
loop:   addi  r0, 1
        andi  r0, 0x3F                  ; words of the memory, never a register: a read can clear one
        lo    P
        ld    r1, [r0]
        hi    P
        jmp   loop
"""


def noise(board, threads=(1, 3), group=1):
    """Two neighbours that never rest. They only read the memory."""
    for thread, pin in zip(threads, ("uo4", "uo5")):
        program = assemble(NOISE, pins={"P": pin})
        board.thread(thread, program, group=group)
        board.pin(pin, group=group)


def wires(*names):
    return {name: number for number, name in enumerate(names)}


async def falling_or(wire, level=0):
    if wire.read() != level:
        await (wire.falling() if not level else wire.rising())


def new_chip(dut, routes):
    return Chip(dut, routes, ppm=PPM)


# ---------------------------------------------------------------- NES gamepad
async def console_reads(latch, clock, data, time, half):
    """What a NES does: a latch pulse, then eight clocks, and the data is read before each fall of the clock."""
    latch.drive(1)
    await time.wait(2 * half)
    latch.drive(0)
    await time.wait(half)
    value = 0
    for _ in range(8):
        value = value << 1 | data.read()
        clock.drive(0)
        await time.wait(half)
        clock.drive(1)
        await time.wait(half)
    after = data.read()
    return value, after


async def run_pad(dut, half):
    board = Board()
    bus.NesGamepad.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio3", "uo4", "uo5")) as chip:
        latch, clock = chip.wire("uio0", 0), chip.wire("uio1", 0)
        latch.drive(0)
        clock.drive(1)
        await chip.load(board)
        data, time = chip.wire("uio3"), Timebase(ppm=-PPM, jitter_ns=2)
        await delay(5_000)
        for buttons in vectors.NES:
            await chip.host(lambda link: bus.NesGamepad(link).press(*buttons))
            value, after = await console_reads(latch, clock, data, time, half)
            held = {name for i, name in enumerate(bus.NesGamepad.BUTTONS) if not value & 0x80 >> i}
            assert held == buttons and after == 0, (buttons, held, after)
            await time.wait(10 * half)


@cocotb.test()
async def nes_pad(dut):
    """The chip is the gamepad, at the 12 us of a clock of the console."""
    await run_pad(dut, 6_000)


@cocotb.test(skip=RTL)
async def nes_pad_fast(dut):
    """The same at 1 MHz."""
    await run_pad(dut, 500)


async def pad_model(latch, clock, data, buttons_of, time):
    """A 4021 in a gamepad: it loads while LATCH is high and shifts on each rise of CLK."""
    reads = 0
    while reads < len(buttons_of):
        await falling_or(latch, 1)
        bits = [0 if name in buttons_of[reads] else 1 for name in bus.NesGamepad.BUTTONS]
        await time.wait(40)
        data.drive(bits.pop(0))
        await latch.falling()
        while bits is not None:
            await clock.rising()
            await time.wait(40)
            data.drive(bits.pop(0) if bits else 0)
            if not bits:
                break
        reads += 1


@cocotb.test()
async def nes_console(dut):
    """The chip is the console, at 83 kHz."""
    board = Board()
    bus.NesConsole.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")) as chip:
        data = chip.wire("uio3", 0)
        data.drive(1)
        chip.spawn(pad_model(chip.wire("uio0"), chip.wire("uio1"), data, vectors.NES, Timebase(ppm=-PPM)))
        await chip.load(board)
        got = await chip.host(lambda link: [bus.NesConsole(link).read() for _ in vectors.NES])
        assert got == vectors.NES, got


# ---------------------------------------------------------------- SSI
async def ssi_read(clock, data, time, period, bits):
    """N+1 clocks, data read at each fall: first the idle 1, then the Gray code."""
    word = 0
    for _ in range(bits + 1):
        clock.drive(0)
        word = word << 1 | data.read()
        await time.wait(period / 2)
        clock.drive(1)
        await time.wait(period / 2)
    return word


async def run_encoder(dut, period, bits, positions):
    board = Board()
    bus.SsiEncoder.add(board, bits=bits)
    noise(board)
    async with new_chip(dut, wires("uio1", "uio3", "uo4", "uo5")) as chip:
        clock = chip.wire("uio1", 0)
        clock.drive(1)
        await chip.load(board)
        data, time = chip.wire("uio3"), Timebase(ppm=-PPM, jitter_ns=2)
        await delay(30_000)
        for position in positions:
            await chip.host(lambda link: bus.SsiEncoder(link, bits=bits).set_position(position))
            await delay(5_000)
            assert data.read() == 1, "idle is high"
            word = await ssi_read(clock, data, time, period, bits)
            assert word >> bits == 1 and bus.from_gray(word & (1 << bits) - 1) == position, (hex(word), position)
            await time.wait(2_000)
            assert data.read() == 0, "low until the monoflop has passed"
            await time.wait(25_000)
            assert data.read() == 1, "high again after the monoflop"


@cocotb.test()
async def ssi_encoder(dut):
    """The chip is a 25-bit encoder, clocked at 1 MHz."""
    await run_encoder(dut, 1_000, 25, vectors.SSI)


@cocotb.test(skip=RTL)
async def ssi_encoder_13_slow(dut):
    """13 bits at 100 kHz, the slowest usual rate."""
    await run_encoder(dut, 10_000, 13, vectors.SSI_13)


async def encoder_model(clock, data, positions, bits, time):
    """An encoder: the first fall latches the position, each rise puts the next bit out, and 20 us without a clock
    end the frame."""
    data.drive(1)
    for position in positions:
        await clock.falling()
        word = bus.gray(position)
        for i in range(bits - 1, -1, -1):
            await clock.rising()
            await time.wait(100)
            data.drive(word >> i & 1)
        await clock.rising()
        await time.wait(100)
        data.drive(0)
        await time.wait(20_000)
        data.drive(1)


@cocotb.test()
async def ssi_reader(dut):
    """The chip reads a 25-bit encoder at 500 kHz."""
    board = Board()
    bus.SsiReader.add(board, bits=25)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")) as chip:
        data = chip.wire("uio3", 0)
        chip.spawn(encoder_model(chip.wire("uio1"), data, vectors.SSI, 25, Timebase(ppm=-PPM)))
        await chip.load(board)

        def reads(link):
            reader = bus.SsiReader(link, bits=25)
            return [reader.read() for _ in vectors.SSI]         # a host command takes longer than the monoflop

        got = await chip.host(reads)
        assert got == vectors.SSI, got


# ---------------------------------------------------------------- AD7920
async def run_adc(dut, period):
    board = Board()
    bus.Ad7920.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio3", "uo4", "uo5")) as chip:
        chip.pull("uio3", rise_ns=20)
        pins = [chip.wire("uio0", 0), chip.wire("uio1", 0), chip.wire("uio2", 0), chip.wire("uio3")]
        controller = Controller(pins, Timebase(ppm=-PPM, jitter_ns=1), Format(mode=2, width=16), period=period,
                                lead=period / 2, lag=max(period * 0.6, 100), idle=2_000)
        await chip.load(board)
        await delay(2_000)
        await controller.transfer([0])                          # the word armed at the start
        before = 0
        for code in vectors.ADC:
            await chip.host(lambda link: bus.Ad7920(link).set(code))
            word, = await controller.transfer([0])
            assert word == before, (hex(word), hex(before))     # the code of the end of the read before
            before = code


@cocotb.test()
async def adc(dut):
    """The chip is the converter, SCLK at 2 MHz."""
    await run_adc(dut, 500)


@cocotb.test(skip=RTL)
async def adc_fast(dut):
    """SCLK at 4 MHz."""
    await run_adc(dut, 250)


async def adc_model(cs, clock, data, codes, time):
    """An AD7920: the first zero with /CS, the next bit at each fall of SCLK, free after the sixteenth."""
    data.release()
    for code in codes:
        await falling_or(cs)
        data.drive(0)
        for i in range(14, -2, -1):
            await clock.falling()
            await time.wait(40)
            if i >= 0:
                data.drive(code >> i & 1)
            else:
                data.release()
        await cs.rising()
        data.release()


@cocotb.test()
async def adc_reader(dut):
    """The chip reads a converter at 2 MHz."""
    board = Board()
    bus.Ad7920Reader.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")) as chip:
        chip.pull("uio3", rise_ns=20)
        data = chip.wire("uio3", 0)
        chip.spawn(adc_model(chip.wire("uio0"), chip.wire("uio1"), data, vectors.ADC, Timebase(ppm=-PPM)))
        await chip.load(board)
        got = await chip.host(lambda link: [bus.Ad7920Reader(link).read() for _ in vectors.ADC])
        assert got == vectors.ADC, got


# ---------------------------------------------------------------- MAX7219
async def run_display(dut, period):
    board = Board()
    bus.Max7219.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio2", "uo4", "uo5")) as chip:
        pins = [chip.wire("uio0", 0), chip.wire("uio1", 0), chip.wire("uio2", 0), chip.wire("uio3")]
        controller = Controller(pins, Timebase(ppm=-PPM, jitter_ns=1), Format(mode=0, width=16), period=period,
                                lead=period / 2, lag=period / 2, idle=1_500)
        await chip.load(board)
        await delay(2_000)
        for register, value in vectors.MAX7219:
            await controller.transfer([register << 8 | value])
        await delay(2_000)
        registers, frames = await chip.host(lambda link: (bus.Max7219(link).registers(), bus.Max7219(link).frames()))
        expected = [0] * 16
        for register, value in vectors.MAX7219:
            expected[register] = value
        assert registers == expected and frames == len(vectors.MAX7219), (registers, frames)


@cocotb.test()
async def display(dut):
    """The chip is the display driver, CLK at 1 MHz."""
    await run_display(dut, 1_000)


@cocotb.test(skip=RTL)
async def display_fast(dut):
    """CLK at 4 MHz."""
    await run_display(dut, 250)


@cocotb.test()
async def display_driver(dut):
    """The chip drives a display at 1 MHz."""
    board = Board()
    bus.Max7219Driver.add(board)
    noise(board)
    async with new_chip(dut, wires("uio0", "uio1", "uio2", "ui3", "uo4", "uo5")) as chip:
        pins = [chip.wire(name) for name in ("uio0", "uio1", "uio2", "ui3")]
        model = Target(pins, Timebase(), Format(mode=0, width=16))
        model.so = chip.wire("ui3", 0)
        chip.spawn(model.run())
        await chip.load(board)

        def writes(link):
            driver = bus.Max7219Driver(link)
            for register, value in vectors.MAX7219:
                driver.write(register, value)

        await chip.host(writes)
        await delay(2_000)
        words = [word for transaction in model.transactions for word in transaction]
        assert words == [register << 8 | value for register, value in vectors.MAX7219], words


# ---------------------------------------------------------------- SD card
def frame(index, argument):
    data = bytes([0x40 | index]) + argument.to_bytes(4, "big")
    return [*data, bus.crc7(data) << 1 | 1]


class SdBench:
    """A controller that drives the card: one selection for each command, and a fixed number of bytes, so that every
    byte of the card has its place."""

    def __init__(self, chip, period):
        self.pins = [chip.wire(name, 0) for name in ("uio0", "uio1", "uio2")] + [chip.wire("uio3")]
        self.time = Timebase(ppm=-PPM, jitter_ns=1)
        self.spi = Controller(self.pins, self.time, Format(mode=0, width=8), period=period, lead=period,
                              lag=period, idle=3 * period)
        self.period = period

    async def power_up(self):
        cs, clock, data, _ = self.pins
        data.drive(1)
        for _ in range(80):
            await self.time.wait(self.period / 2)
            clock.drive(1)
            await self.time.wait(self.period / 2)
            clock.drive(0)

    async def command(self, index, argument=0, rest=0):
        """R1 and `rest` bytes after it. The card answers after one byte of 0xFF."""
        got = await self.spi.transfer([0xFF, *frame(index, argument), *[0xFF] * (2 + rest + 1)])
        assert got[:8] == [0xFF] * 8 and got[-1] == 0xFF, got
        return got[8], got[9:9 + rest]

    async def init(self):
        await self.power_up()
        assert await self.command(0) == (1, [])
        assert await self.command(8, 0x1AA, 4) == (1, [0, 0, 1, 0xAA])
        answers = []
        for _ in range(3):
            assert (await self.command(55))[0] == 1
            answers.append((await self.command(41, 1 << 30))[0])
        assert answers == [1, 1, 0], answers
        assert await self.command(58, rest=4) == (0, [0xC0, 0xFF, 0x80, 0])

    async def read(self, block):
        got = await self.spi.transfer([0xFF, *frame(17, block), *[0xFF] * (2 + 2 + 514 + 1)])
        assert got[8] == 0 and got[9:11] == [0xFF, 0xFE], got[:12]
        packet = bytes(got[11:11 + 514])
        assert binascii.crc_hqx(packet, 0) == 0, "CRC of the card"
        return packet[:512]

    async def write(self, block, data, crc=None):
        crc = binascii.crc_hqx(data, 0) if crc is None else crc
        got = await self.spi.transfer([0xFF, *frame(24, block), 0xFF, 0xFF, 0xFF, 0xFE, *data,
                                       *crc.to_bytes(2, "big"), 0xFF, 0xFF, 0xFF, 0xFF])
        assert got[8] == 0, got[:10]
        return got[-4:]


def card_board():
    board = Board()
    bus.SdCard.add(board, blocks=(vectors.BLOCK0, bytes(512)))
    noise(board, group=0)               # the blocks of the card take the pages of all other threads
    return board


SD_WIRES = ("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")
HOST_PINS = {"cs": "uio4", "sck": "uio5", "mosi": "uio6", "miso": "uio7"}


async def run_card(dut, period, *steps):
    """The start, and then what each of `steps` does."""
    async with new_chip(dut, wires(*SD_WIRES)) as chip:
        chip.pull("uio3", rise_ns=20)
        card = SdBench(chip, period)
        card.pins[0].drive(1)
        await chip.load(card_board())
        await delay(2_000)
        await card.init()
        for step in steps:
            await step(chip, card)


async def read_one(chip, card):
    assert await card.read(0) == vectors.BLOCK0


async def write_one(chip, card):
    assert await card.write(1, vectors.BLOCK1) == [0xE5, 0, 0, 0xFF]


async def more_of_card(chip, card):
    await delay(5_000)
    assert await card.read(1) == vectors.BLOCK1
    wrong = binascii.crc_hqx(vectors.BLOCK0, 0) ^ 0x0100          # the planted error
    assert await card.command(59, 1) == (0, [])
    assert await card.write(1, vectors.BLOCK0, crc=wrong) == [0xEB, 0xFF, 0xFF, 0xFF]
    await delay(5_000)
    assert await card.read(1) == vectors.BLOCK1, "a block with a wrong CRC must not be stored"
    assert (await card.command(17, 2))[0] == 0x40                 # no such block
    assert (await card.command(9))[0] == 0x04                     # not a command of this card
    got = await chip.host(lambda link: (bus.SdCard(link).counts(), bus.SdCard(link).read(1)))
    assert got == ((3, 1, 1), vectors.BLOCK1), got[0]


async def without_crc(chip, card):
    """A card does not look at the CRC16 of a block until CMD59 asks for it, and CMD59 and CMD0 stop it again."""
    accepted, refused = [0xE5, 0, 0, 0xFF], [0xEB, 0xFF, 0xFF, 0xFF]
    steps = [(None, accepted), (1, refused), (0, accepted), (1, refused), ("CMD0", accepted)]
    for number, (crc, answer) in enumerate(steps):
        if crc == "CMD0":
            await card.init()
        elif crc is not None:
            assert await card.command(59, crc) == (0, [])
        data = bytes([number]) + vectors.BLOCK1[1:]
        assert await card.write(1, data, crc=0xFFFF) == answer, number
        await delay(5_000)
        got = await card.read(1)                                  # with the right CRC, also if nobody sent it
        assert got == (data if answer == accepted else kept), number
        kept = got
    assert await chip.host(lambda link: bus.SdCard(link).counts()) == (5, 3, 2)


# The decoder sdcard_spi of sigrok can follow one block in one capture, so reading and writing are two tests.
@cocotb.test(skip=RTL)
async def sd_card_read(dut):
    """The chip is the card, SCK at 400 kHz: start and read one block."""
    await run_card(dut, 2_500, read_one)


@cocotb.test()
async def sd_card_write(dut):
    """Start and write one block."""
    await run_card(dut, 2_500, write_one)


@cocotb.test(skip=RTL)
async def sd_card_errors(dut):
    """At 2 MHz: write, read back, a block with a wrong CRC, a block and a command that do not exist."""
    await run_card(dut, 500, read_one, write_one, more_of_card)


@cocotb.test(skip=RTL)
async def sd_card_crc_off(dut):
    """At 2 MHz: blocks with FFFF in the place of the CRC, as many hosts send them."""
    await run_card(dut, 500, without_crc)


async def clocks_while_high(cs, clock, seen):
    while True:
        await clock.rising()
        seen.append(cs.read())


async def run_host(dut, block_work):
    """The chip is the host, and its card is this chip too: four wires between cluster 1 and cluster 0."""
    board = Board(n_cluster=2)
    bus.SdCard.add(board, blocks=(vectors.BLOCK0, bytes(512)))
    bus.SdHost.add(board, cluster=1, pins=HOST_PINS, hz=2e6)
    noise(board, group=0)
    routes = wires("uio0", "uio1", "uio2", "uio3", "uo4", "uo5")
    routes.update(uio4=0, uio5=1, uio6=2, uio7=3)
    async with Chip(dut, routes, ppm=PPM, clusters=2) as chip:
        chip.pull("uio3", rise_ns=20)
        seen = []
        await chip.load(board)
        chip.spawn(clocks_while_high(chip.wire("uio0"), chip.wire("uio1"), seen))

        def work(link):
            host = bus.SdHost(link, cluster=1, pins=HOST_PINS)
            assert host.init() == b"\xc0\xff\x80\x00"
            block_work(host, bus.SdCard(link))

        await chip.host(work)
        assert seen[:74] == [1] * 74, "74 clocks with CS high before the first command"


def host_reads(host, card):
    assert host.read_block(0) == vectors.BLOCK0


def host_writes(host, card):
    host.write_block(1, vectors.BLOCK1)
    assert card.read(1) == vectors.BLOCK1


@cocotb.test(skip=RTL)
async def sd_host_read(dut):
    """The chip is the host: start and read one block, SCK at 2 MHz."""
    await run_host(dut, host_reads)


@cocotb.test(skip=RTL and os.getenv("CLUSTERS") != "2")
async def sd_host_write(dut):
    """Start and write one block."""
    await run_host(dut, host_writes)


# ---------------------------------------------------------------- I2C
def i2c_chip(dut, sda, scl, *others, mode="standard"):
    chip = new_chip(dut, wires(sda, scl, *others, "uo4", "uo5"))
    chip.pull(sda, rise_ns=1000 if mode == "standard" else 300)
    chip.pull(scl, rise_ns=1000 if mode == "standard" else 300)
    return chip


def master(chip, sda, scl, mode="standard"):
    return I2cController(chip.wire(sda, 0), chip.wire(scl, 0), mode=mode, timebase=Timebase(ppm=-PPM, jitter_ns=2))


def listen(chip, sda, scl, **kw):
    checker = I2cChecker(chip.wire(sda), chip.wire(scl), chip.report, **kw)
    chip.spawn(checker.run())
    return checker


async def run_monitor(dut, mode):
    board = Board()
    bus.EdidMonitor.add(board)
    noise(board)
    async with i2c_chip(dut, "uio0", "uio1", mode=mode) as chip:
        controller = master(chip, "uio0", "uio1", mode=mode)
        await chip.load(board)
        await delay(10_000)
        listen(chip, "uio0", "uio1", mode=mode)
        result = await controller.transfer(0x50, write=[0], read=128)
        assert bytes(result.data) == bus.edid_block() and sum(result.data) % 256 == 0
        chip.report.clean()


@cocotb.test(skip=RTL)
async def edid_monitor(dut):
    """The chip is the EDID memory of a monitor, at 100 kbit/s."""
    await run_monitor(dut, "standard")


@cocotb.test()
async def edid_monitor_fast(dut):
    """The same at 400 kbit/s."""
    await run_monitor(dut, "fast")


@cocotb.test(skip=RTL)
async def edid_reader(dut):
    """The chip reads the EDID of a monitor, at 100 kbit/s."""
    board = Board()
    bus.EdidReader.add(board)
    noise(board)
    async with i2c_chip(dut, "uio0", "uio1") as chip:
        model = I2cEeprom24C02(chip.wire("uio0", 0), chip.wire("uio1", 0), 0x50, contents=bus.edid_block())
        chip.spawn(model.run())
        await chip.load(board)
        await delay(10_000)
        listen(chip, "uio0", "uio1")
        assert await chip.host(lambda link: bus.EdidReader(link).read()) == bus.edid_block()
        chip.report.clean()


def levels(gp):
    return sum(wire.read() << i for i, wire in enumerate(gp))


async def run_port(dut, mode):
    board = Board()
    bus.Mcp23008.add(board)
    noise(board)
    names = ["uio%d" % i for i in range(6)]
    async with i2c_chip(dut, "uio6", "uio7", *names, mode=mode) as chip:
        controller = master(chip, "uio6", "uio7", mode=mode)
        gp = [chip.wire(name) for name in names]
        for i in range(4):
            chip.wire(names[i], 1).drive(vectors.INPUTS >> i & 1)
        await chip.load(board)
        await delay(10_000)
        listen(chip, "uio6", "uio7", mode=mode)

        async def write(*data):
            assert all((await controller.transfer(0x20, write=list(data))).acks)
            await delay(5_000)

        async def read(register):
            return (await controller.transfer(0x20, write=[register], read=1)).data[0]

        await write(bus.IODIR, vectors.IODIR_VALUE)
        await write(bus.OLAT, 0x20)
        assert levels(gp) == 0x20 | vectors.INPUTS, hex(levels(gp))
        await write(bus.GPIO, 0x10)
        assert levels(gp) == 0x10 | vectors.INPUTS, hex(levels(gp))
        assert await read(bus.GPIO) == 0x10 | vectors.INPUTS
        assert await read(bus.OLAT) == 0x10
        chip.report.clean()


@cocotb.test()
async def port_expander(dut):
    """The chip is an MCP23008: four pins in, two pins out."""
    await run_port(dut, "standard")


@cocotb.test(skip=RTL)
async def port_expander_fast(dut):
    """The same at 400 kbit/s."""
    await run_port(dut, "fast")


@cocotb.test()
async def port_driver(dut):
    """The chip drives a port expander; the model is a plain register file."""
    board = Board()
    bus.Mcp23008Driver.add(board)
    noise(board)
    async with i2c_chip(dut, "uio6", "uio7") as chip:
        model = I2cRegisterSensor(chip.wire("uio6", 0), chip.wire("uio7", 0), 0x20, registers={9: 0x15})
        chip.spawn(model.run())
        await chip.load(board)
        await delay(10_000)
        listen(chip, "uio6", "uio7")

        def work(link):
            port = bus.Mcp23008Driver(link)
            port.direction(vectors.IODIR_VALUE)
            port.write(0x20)
            return port.read()

        assert await chip.host(work) == 0x15
        assert (model.registers[0], model.registers[10]) == (vectors.IODIR_VALUE, 0x20)
        chip.report.clean()


@cocotb.test()
async def smbus_device(dut):
    """The chip is an SMBus device with PEC at 100 kHz, and one PEC is planted wrong."""
    board = Board()
    bus.SmbusDevice.add(board, words={0x08: 0x0BB8})
    noise(board)
    async with i2c_chip(dut, "uio0", "uio1") as chip:
        controller = master(chip, "uio0", "uio1")
        await chip.load(board)
        await delay(10_000)
        listen(chip, "uio0", "uio1", smbus=True)
        for command, value in vectors.SMBUS_WORDS[:2]:
            await chip.host(lambda link: bus.SmbusDevice(link).set(command, value))
            got = await controller.transfer(vectors.SMBUS_ADDRESS, write=[command], read=2, pec=True)
            assert got.pec_ok and got.data == [value & 255, value >> 8], got
            await delay(10_000)
        command, value = vectors.SMBUS_WORDS[2]
        got = await controller.transfer(vectors.SMBUS_ADDRESS, write=[command, 0x34, 0x12], pec=True)
        assert got.acks == [True] * 5, got.acks
        await delay(10_000)
        got = await controller.transfer(vectors.SMBUS_ADDRESS, write=[command], read=2, pec=True)
        assert got.pec_ok and got.data == [0x34, 0x12], got
        await delay(10_000)
        controller.inject.pec_flip = 0x10
        message = [vectors.SMBUS_ADDRESS << 1, command, 0xFF, 0xFF]
        code = bus.pec(bytes(message)) ^ 0x10
        got = await controller.transfer(vectors.SMBUS_ADDRESS, write=[command, 0xFF, 0xFF, code])
        assert got.acks == [True] * 4 + [False], got.acks
        await delay(10_000)
        device = bus.SmbusDevice
        counts, word = await chip.host(lambda link: (device(link).counts(), device(link).get(command)))
        assert counts == (1, 1) and word == 0x1234, (counts, word)
        chip.report.clean()


@cocotb.test()
async def smbus_controller(dut):
    """The chip talks to an SMBus device with PEC."""
    board = Board()
    bus.SmbusController.add(board)
    noise(board)
    async with i2c_chip(dut, "uio0", "uio1") as chip:
        model = I2cRegisterSensor(chip.wire("uio0", 0), chip.wire("uio1", 0), vectors.SMBUS_ADDRESS,
                                  registers={0x09: 0xE0, 0x0A: 0x2E}, pec=True, pec_read_len=2, smbus=True)
        chip.spawn(model.run())
        await chip.load(board)
        await delay(10_000)
        listen(chip, "uio0", "uio1", smbus=True)

        def work(link):
            host = bus.SmbusController(link)
            value = host.read_word(vectors.SMBUS_ADDRESS, 0x09)
            host.write_word(vectors.SMBUS_ADDRESS, 0x20, 0x1234)
            return value

        assert await chip.host(work) == 0x2EE0
        assert bytes(model.registers[0x20:0x22]) == b"\x34\x12" and model.pec_errors == 0
        chip.report.clean()
