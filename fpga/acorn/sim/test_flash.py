"""The chip as controller of the flash of the card, in the simulation of top.sv: fpga/acorn/pi/card_flash.py against the
flash model of examples/spi with the identity of the S25FL256S, behind STARTUPE2, which swallows its first clocks."""
import random
from dataclasses import replace

import cocotb
from cocotb.task import bridge

import acorn
import card_flash
from common import Report, Timebase, delay, pin, set_wire
from devices.spi.device import Checker, Flash, Format, Timing
from quartet.board import Board
from test_top import HZ, setup

# S25FL128S/S25FL256S, data sheet 002-19099, AC characteristics at 2.7 to 3.6 V, in ns: order 03 up to 50 MHz, output
# valid 8 after the clock falls with 30 pF. idle is the time of CS high between reads.
S25FL256S = Timing(cycle=20, lead=3, lag=3, idle=10, setup=1.5, hold=2, output=8.01, earliest=0, disable=8.01)
IDENTITY = b"\x01\x02\x19"
RATES = card_flash.rates(HZ)                # (div, late), the slowest first: what pi/card_flash.py chooses at this clock
FASTEST, LATE = RATES[-1]
# What the model of STARTUPE2 and the 8 ns do not have: the two routes of PLAN.md, "Speeds", the input and its flip-flop, and
# the traces of timing.xdc.
ROUTES_NS = 2.1 + 6.8 + 2 + 2.4


class CardModel(Flash):
    """It notes every order that it gets whole, also an unknown one."""

    def __init__(self, pins, delay=8, **kw):
        super().__init__(pins, Timebase(), fmt=Format(mode=0), delay=delay, disable=8, **kw)
        self.mem[:] = random.Random(9000).randbytes(len(self.mem))

    def next_word(self, words):
        if words and words[0] == 0x9F and len(words) <= 3:
            return IDENTITY[len(words) - 1]
        return super().next_word(words)

    @property
    def orders(self):
        return [words[0] for words in self.transactions if words]


async def flash_setup(dut, seed, lost=3, more_ns=0):
    dut.dut.u_startup.lost.value = lost
    for n in range(6):
        set_wire(dut.flash, n, pull=1)
    jtag, card = await setup(dut, tck_ns=667, seed=seed)
    pins = [pin(dut.flash, 0), pin(dut.flash, 1), pin(dut.flash, 2), pin(dut.flash, 3, 0)]
    model, report = CardModel(pins, 8 + more_ns), Report()
    cocotb.start_soon(model.run())
    cocotb.start_soon(Checker(pins, report, Format(mode=0), replace(S25FL256S, output=8.01 + more_ns)).run())
    await delay(10)

    def start():
        card.clear()
        board = Board()
        card_flash.add(board, hz=card.hz)
        board.plan().apply(card.link)
        card.flash(True)
        return card_flash.CardFlash(card.link, hz=card.hz)

    return card, model, report, start


async def reads(dut, seed, cases, more_ns=0):
    card, model, report, start = await flash_setup(dut, seed, more_ns=more_ns)
    flash = await bridge(start)()
    rng = random.Random(seed)
    for div, late, count in cases:
        address = rng.randrange(1 << 23)

        def use():
            flash.rate(div, late)
            return flash.identity(), flash.status(), flash.read(address, count)

        identity, status, data = await bridge(use)()
        assert identity == IDENTITY and status == 0, (div, late, identity, status)
        assert data == bytes(model.mem[address:address + count]), (div, late)
        dut._log.info("SCK %s: identity, status and %d bytes", flash.rate_text(), count)
    await delay(200)
    assert set(model.orders) == {0x9F, 0x05, 0x03}, model.orders
    report.clean()
    status = await bridge(card.status)()
    assert not status["flash_closed"] and status["flash_ready"]
    assert int(dut.flash.pin[4].w.value) == 0 and int(dut.flash.pin[5].w.value) == 1     # WP low, HOLD high
    return flash


@cocotb.test()
async def test_flash_slow_reads(dut):
    """Identity, status and a block at every rate but the fastest: at 30 MHz 1, 3.75, 7.5 and 10 MHz. Seed 9100."""
    counts = (16, 30, 31, 64, 30, 31)
    await reads(dut, 9100, [(div, late, count) for (div, late), count in zip(RATES[:-1], counts, strict=False)])


@cocotb.test()
async def test_flash_fast_reads(dut):
    """The same at the fastest rate, 15 MHz with a chip at 30, with our sample and with the latest. The planted error:
    the sample of examples/spi reads wrong data. Seed 9101."""
    flash = await reads(dut, 9101, ((FASTEST, LATE, 64), (FASTEST, 2, 16)))
    flash.rate(FASTEST, 0)
    assert await bridge(flash.identity)() != IDENTITY


@cocotb.test()
async def test_flash_longest_way(dut):
    """The same at the two fastest rates with a flash that answers as late as the whole way there and back can take, routes
    and traces too. The planted error: the sample one clock before the one that card_flash.py chooses. Seed 9104."""
    flash = await reads(dut, 9104, [(div, late, 32) for div, late in RATES[-2:]], more_ns=ROUTES_NS)
    flash.rate(FASTEST, LATE - 1)
    assert await bridge(flash.identity)() != IDENTITY


@cocotb.test()
async def test_flash_long_read(dut):
    """More than the page of the thread holds, in one selection: the clock stops in between. Seed 9103."""
    await reads(dut, 9103, ((FASTEST, LATE, 600),))


@cocotb.test()
async def test_flash_released(dut):
    """Nobody drives the five pins before flash(True) and after flash(False), whatever the chip does with its own."""
    card, model, report, start = await flash_setup(dut, seed=7)

    def driven():
        top = dut.dut
        return [str(s.value) for s in (top.flash_cs_n_o, top.u_startup.cclk, top.flash_mosi_o, top.flash_wp_n_o, top.flash_hold_n_o)]

    async def levels(pull):
        for n in range(6):
            set_wire(dut.flash, n, pull=pull)
        await delay(100)
        return [int(dut.dut.flash_released.value), str(dut.dut.u_startup.USRCCLKTS.value)]

    assert await levels(1) == [1, "1"]
    flash = await bridge(start)()
    assert await levels(1) == [0, "0"], driven()
    assert await bridge(flash.identity)() == IDENTITY
    await bridge(card.flash)(False)
    await delay(500)
    assert await levels(1) == [1, "1"]
    before = len(model.transactions)
    assert await bridge(flash.identity)() != IDENTITY           # the planted error: the program runs, the pads are off
    assert len(model.transactions) == before
    await bridge(card.flash)(True)
    assert await bridge(flash.identity)() == IDENTITY
    report.clean()


@cocotb.test()
async def test_flash_wrong_order(dut):
    """Order 35 (read the configuration) closes the guard before its eighth clock, and nothing opens it again but a
    load: no reset of the chip, no flash(False). Then 06, 02, D8 and a good one. Seed 9102."""
    card, model, report, start = await flash_setup(dut, seed=8)
    flash = await bridge(start)()
    assert await bridge(flash.identity)() == IDENTITY
    await bridge(flash.transfer)(b"\x35\x00")
    assert (await bridge(card.status)())["flash_closed"] == 1
    await bridge(flash.transfer)(b"\x06\x00")
    assert await bridge(flash.identity)() != IDENTITY

    def again():
        card.flash(False)
        return start()

    flash = await bridge(again)()
    for data in (b"\x06\x00", b"\x02\x00\x00\x00\x12\x34", b"\xD8\x00\x00\x00", b"\x01\x00"):
        await bridge(flash.transfer)(data)
    assert await bridge(flash.identity)() != IDENTITY
    await delay(200)
    assert model.orders == [0x9F], [hex(x) for x in model.orders]
    assert (await bridge(card.status)())["flash_closed"] == 1


@cocotb.test()
async def test_flash_more_clocks_lost(dut):
    """If STARTUPE2 swallowed 15 clocks and not 3, the first order would still arrive whole. Planted error: with 30,
    more than the 20 spare ones, it does not."""
    card, model, report, start = await flash_setup(dut, seed=9, lost=15)
    flash = await bridge(start)()
    assert await bridge(flash.identity)() == IDENTITY
    dut.dut.u_startup.lost.value = 45
    await delay(10)
    dut.dut.u_startup.passes.value = 0
    assert await bridge(flash.identity)() != IDENTITY
