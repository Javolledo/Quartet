"""The eFPGA of one line unit is loaded with one function after another while the other unit and its thread work.

Between two loads every configuration latch gets a one and then a zero. After each load the function has to do its
job. On a netlist the latches are also counted: ones in the unit that is loaded, and no change in the other one.
UNIT=0 or 1 is the unit that is loaded. CHIP_HZ is the clock of the chip."""
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board
from quartet.fabric import cached_words
from uart.device import UartChecker, UartConfig, UartReceiver, UartTransmitter

FABRICS = Path(__file__).resolve().parents[2] / "sw/fabric"
HZ = float(os.getenv("CHIP_HZ", 50e6))
UNIT = int(os.getenv("UNIT", 0))
OTHER = 1 - UNIT
THREAD = 2 * OTHER                                  # the neighbour, paired with the other unit
BASE = isa.ADDR_LU[UNIT]
CFG_WORDS = 39
# The bits of the 39 words that exist, from section 10: 609 of them.
MASK = [0xFFFF] * 35 + [0x777F, 0x7777, 0x03F7, 0x7FFF]
LATCHES = sum(bin(m).count("1") for m in MASK)
ENABLE, RX, MSB, FABEN = isa.CTRL_TXEN, isa.CTRL_RXEN, isa.CTRL_MSB, isa.CTRL_FABEN
HALF = 400                                          # clocks of the neighbour's pin in each level

NEIGHBOUR = f"""
.pin P, uo4
        li      r0, {HALF}
        ldi     r1, 0               ; word to send
        ldi     r2, 0               ; words that came back wrong
        ldi     r4, 0               ; words sent
        sync    r0
loop:   waitt   r0
        hi      P, t
        st      r1, LU.TXD
        waite   LU.RXF
        ld      r3, LU.RXD
        cmp     r3, r1
        bz      same
        addi    r2, 1
same:   addi    r4, 1
        st      r4, [0]
        st      r2, [1]
        addi    r1, 29
        andi    r1, 0xFF
        waitt   r0
        lo      P, t
        jmp     loop
"""


def pins_of(name, unit):
    """Settings of a line unit and its pins for each function."""
    loop = lambda wire: 0xFFF0 | wire                # pin 0 of the fabric reads uio<wire>, the others 0
    return {
        "spi_ctrl": (dict(ctrl=FABEN | ENABLE | RX | MSB | 7 << isa.CTRL_RXNB_SHIFT, txc=7, div=8, mid=4, psel=loop(2)), (0, 1)),
        "uart": (dict(ctrl=FABEN | ENABLE | RX | 7 << isa.CTRL_RXNB_SHIFT, txc=9, div=64, mid=32, psel=loop(3)), (0,)),
        "ws2812": (dict(ctrl=FABEN | ENABLE | MSB, txc=7, div=20, mid=10, psel=0xFFFF), (0,)),
        "bmc": (dict(ctrl=FABEN | ENABLE, txc=7, div=24, mid=18, psel=0xFFFF), (0, 1)),
        "hdlc_tx": (dict(ctrl=FABEN | ENABLE, txc=15, div=32, mid=16, psel=0xFFFF), (0,)),
        "quad": (dict(ctrl=FABEN | RX, div=32, mid=16, psel=0xFF43), ()),
    }[name]


FUNCTIONS = ("spi_ctrl", "uart", "ws2812", "bmc", "hdlc_tx", "quad")


def board_with(name):
    board = Board()
    source = assemble(NEIGHBOUR)
    board.thread(THREAD, source, data={0: 0, 1: 0})   # its counters, read from the start
    board.line_unit(OTHER, fabric=FABRICS / "spi_ctrl.v", ctrl=FABEN | ENABLE | RX | MSB | 7 << isa.CTRL_RXNB_SHIFT,
                    txc=7, div=8, mid=4, psel=0xFFF6)
    board.pin("uio5", line=(OTHER, 0), enable="always")
    board.pin("uio6", line=(OTHER, 1), enable="always")
    board.pin("uo4", idle=0)
    if name:
        settings, lines = pins_of(name, UNIT)
        board.line_unit(UNIT, fabric=FABRICS / f"{name}.v", **settings)
        for line in lines:
            board.pin(("uio1", "uio2")[line], line=(UNIT, line), enable="always")
    return board, {THREAD: source}


def clocks(ps, chip):
    return ps / chip.period


async def edges(pin, record):
    while True:
        await pin.change()
        record.append((get_sim_time("ps"), pin.read()))


async def clocked_bytes(clock, data, record):
    """What an SPI device would take: the data at each rising edge of the clock, most significant bit first."""
    value, count = 0, 0
    while True:
        await clock.rising()
        value, count = value << 1 | data.read(), count + 1
        if count == 8:
            record.append(value)
            value, count = 0, 0


def level_at(record, time, start):
    level = start
    for t, value in record:
        if t > time:
            break
        level = value
    return level


async def send(chip, word):
    await chip.write(0, BASE + isa.LU_REGS.index("TXD"), word)


async def received(chip):
    return await chip.read(0, BASE + isa.LU_REGS.index("RXD"))


async def check_spi_ctrl(chip, wires):
    taken = []
    task = chip.spawn(clocked_bytes(wires["uio1"], wires["uio2"], taken))
    words = (0x96, 0x5A, 0xFF, 0x00, 0xC3)
    for word in words:
        await send(chip, word)
        await delay(3000)
        got = await received(chip)
        assert got == word, f"spi_ctrl: received {got:#x}, sent {word:#x}"
    assert taken == list(words), f"spi_ctrl on the wire: {taken}"
    task.cancel()


async def check_uart(chip, wires):
    config = UartConfig(baud=HZ / 64)
    listener = UartReceiver(wires["uio1"], config)
    checker = chip.spawn(UartChecker(wires["uio1"], chip.report, config).run())
    source = UartTransmitter(chip.wire("uio3", 0), config)
    for byte in (0x55, 0x00, 0xFF, 0x63):
        frame = chip.spawn(listener.receive_frame(timeout_ns=200_000))
        await send(chip, byte << 1 | 0x200)                 # start and stop bit are in the word
        frame = await frame
        assert frame and frame.data == byte and frame.framing_ok, f"uart sends {byte:#x}: {frame}"
        await source.send_frame(byte ^ 0xA7)
        await delay(2000)
        got = await received(chip)
        assert got == byte ^ 0xA7, f"uart receives {got:#x}, sent {byte ^ 0xA7:#x}"
    chip.report.clean()
    checker.cancel()


async def check_ws2812(chip, wires):
    record = []
    task = chip.spawn(edges(wires["uio1"], record))
    words = (0xA5, 0x3C, 0xF0)
    for word in words:
        record.clear()
        await send(chip, word)
        await delay(12_000)
        highs = [clocks(b[0] - a[0], chip) for a, b in zip(record, record[1:]) if a[1] == 1]
        assert len(highs) == 8, f"ws2812: {len(highs)} pulses"
        assert all(min(abs(h - 20), abs(h - 40)) < 0.5 for h in highs), f"ws2812: high times {highs} clocks"
        got = int("".join("1" if h > 30 else "0" for h in highs), 2)
        assert got == word, f"ws2812: {got:#x} on the wire, sent {word:#x}"
    task.cancel()


async def check_bmc(chip, wires):
    data, drive = [], []
    tasks = [chip.spawn(edges(wires["uio1"], data)), chip.spawn(edges(wires["uio2"], drive))]
    bit = 24 * chip.period
    for word in (0x00, 0xFF, 0x2D, 0xB1):
        data.clear()
        drive.clear()
        before = wires["uio1"].read()
        await send(chip, word)
        await delay(8_000)
        start = next(t for t, level in drive if level)
        halves = [level_at(data, start + (k + f) * bit, before) for k in range(8) for f in (0.375, 0.875)]    # MID is at 3/4
        got = sum((halves[2 * k] != halves[2 * k + 1]) << k for k in range(8))
        assert got == word, f"bmc: {got:#x} on the wire, sent {word:#x}"
        assert all(halves[2 * k - 1] != halves[2 * k] for k in range(1, 8)), f"bmc: a bit without its edge {halves}"
    for task in tasks:
        task.cancel()


async def check_hdlc_tx(chip, wires):
    record = []
    task = chip.spawn(edges(wires["uio1"], record))
    # no word ends in five ones: its zero goes out in front of the next word, where a frame has its closing flag
    for word in (0x7FFE, 0x7DFA, 0x1234):
        record.clear()
        await send(chip, word)
        await delay(14_000)
        sent, ones = [], 0
        for k in range(16):                                   # a zero goes in after five ones
            b = word >> k & 1
            sent.append(b)
            ones = ones + 1 if b else 0
            if ones == 5:
                sent.append(0)
                ones = 0
        start = next(t for t, level in record if not level)
        got = [level_at(record, start + (k + 0.5) * 32 * chip.period, 1) for k in range(len(sent))]
        assert got == sent, f"hdlc_tx {word:#x}: {got} on the wire, {sent} expected"
    task.cancel()


async def check_quad(chip, wires):
    a, b = chip.wire("uio3", 0), chip.wire("uio4", 0)
    steps = ((1, 0), (1, 1), (0, 1), (0, 0))                  # A leads B: forwards
    await received(chip)                                      # anything from before the load
    for forwards, sequence in ((1, steps * 2), (0, ((0, 1), (1, 1), (1, 0), (0, 0)) * 2)):
        for levels in sequence:
            a.drive(levels[0])
            b.drive(levels[1])
            await delay(1000)
            status = await chip.read(0, BASE + isa.LU_REGS.index("STAT"))
            assert status & 8, f"quad: no step seen at A,B = {levels}"
            got = await received(chip)
            assert got == forwards, f"quad: direction {got} at A,B = {levels}, {forwards} expected"


def latch_handles(dut):
    """The configuration latches of each unit of a netlist, found by the names of their instances."""
    found = [[], []]
    for child in dut.chip:
        name = child._name
        for unit in (0, 1):
            if f"g_cluster[0].u_cluster.g_lu[{unit}].u_lu.u_fabric" in name and "u_latch" in name:
                found[unit].append(child.Q)
    return found


def ones(handles):
    values = [str(h.value) for h in handles]
    assert set(values) <= {"0", "1"}, f"{sum(v not in '01' for v in values)} latches unknown"
    return values.count("1")


async def neighbour_state(chip):
    page = isa.data_address(THREAD, 0)
    return await chip.read(0, page), await chip.read(0, page + 1)


@cocotb.test()
async def reload(dut):
    routes = {name: n for n, name in enumerate(("uio1", "uio2", "uio3", "uio4", "uio5", "uio6", "uo4"))}
    netlist = os.environ.get("CHIP") == "gates"
    async with Chip(dut, routes, hz=HZ) as chip:
        wires = {name: chip.wire(name) for name in routes}
        a, b = chip.wire("uio3", 0), chip.wire("uio4", 0)
        a.drive(1)                                            # idle level of the UART line
        b.drive(0)
        latches = latch_handles(dut) if netlist else None
        if netlist:
            assert [len(x) for x in latches] == [LATCHES, LATCHES], [len(x) for x in latches]
        toggles, taken = [], []
        board, sources = board_with(None)
        await chip.load(board, sources)
        chip.spawn(edges(wires["uo4"], toggles))
        chip.spawn(clocked_bytes(wires["uio5"], wires["uio6"], taken))
        other_ones = None
        for name in FUNCTIONS:
            words = cached_words(FABRICS / f"{name}.v")
            assert all(w & ~m == 0 for w, m in zip(words, MASK)), f"{name}: a bit outside section 10"
            if name == "quad":
                a.drive(0)
            board, sources = board_with(name)
            before = (await neighbour_state(chip))[0]
            await chip.load(board, sources)
            if netlist:
                want = sum(bin(w).count("1") for w in words)
                got = ones(latches[UNIT])
                assert got == want, f"{name}: {got} latches at one, {want} bits at one in its words"
                other_ones = other_ones if other_ones is not None else ones(latches[OTHER])
                assert ones(latches[OTHER]) == other_ones, "the load changed the latches of the neighbour"
            await delay(2000)
            await globals()[f"check_{name}"](chip, wires)
            # every latch to one and to zero, with the unit off
            await chip.write(0, BASE + isa.LU_REGS.index("CTRL"), 0)
            for value, want in ((0xFFFF, LATCHES), (0x0000, 0)):
                await chip.write(0, BASE + isa.LU_CFG, [value] * CFG_WORDS)
                await delay(500)
                if netlist:
                    got = ones(latches[UNIT])
                    assert got == want, f"after words {value:#06x}: {got} latches at one, {want} expected"
                    assert ones(latches[OTHER]) == other_ones, "the write changed the latches of the neighbour"
            after, wrong = await neighbour_state(chip)
            assert after > before and wrong == 0, f"neighbour: {after - before} words, {wrong} wrong"
            print(f"loaded {name}: {sum(bin(w).count('1') for w in words)} ones, "
                  f"neighbour sent {after - before} words meanwhile", flush=True)
        # the neighbour over the whole run
        assert await chip.read(0, isa.sys_address("ERR")) == 0, "late or lost in the neighbour thread"
        assert await chip.read(0, isa.sys_address("ERR2")) == 0, "a line unit lost a word"
        steps = [clocks(y[0] - x[0], chip) for x, y in zip(toggles[1:], toggles[2:])]
        worst = max(abs(s - HALF) for s in steps)
        assert len(steps) > 20 and worst < 0.2, f"pin of the neighbour: {len(steps)} intervals, off by {worst} clocks"
        wrong = [(i, v) for i, v in enumerate(taken) if v != 29 * i & 0xFF]
        assert len(taken) > 20 and not wrong, f"wire of the neighbour: {len(taken)} words, first wrong {wrong[:3]}"
        print(f"neighbour: {len(taken)} words on its wire in order, {len(steps)} intervals of its pin "
              f"within {worst:.3f} clocks", flush=True)
