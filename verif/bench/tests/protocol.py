"""Public API regressions. Port fixtures deliberately have no Quartet core."""
import os
import cocotb
from cocotb.triggers import Timer, with_timeout
from common import delay
from quartet.asm import assemble
from quartet.board import Board
from bench import Chip
from model import ps


async def observe(dut):
    # Decode the physical tile inputs independently of the link library.
    ui = dut.chip.ui_in
    words = []
    end = 0
    for length in (48, 64):
        while int(ui.value) & 1:
            await ui.value_change
        last = ps()
        assert last - end >= 62500 and not int(ui.value) & 2
        bits = 0
        for bit in range(length):
            while not int(ui.value) & 2:
                await ui.value_change
            assert not int(ui.value) & 1 and ps()-last == 62500
            last = ps()
            bits = bits*2 + (int(ui.value) >> 2 & 1)
            while int(ui.value) & 2:
                await ui.value_change
            assert not int(ui.value) & 1 and ps()-last == 62500
            last = ps()
            if bit % 16 == 15:
                words.append(bits)
                bits = 0
        while not int(ui.value) & 1:
            await ui.value_change
        assert ps()-last == 62500
        end = ps()
    return words


@cocotb.test(skip=os.getenv("CHIP", "model") == "model")
async def host_spi(dut):
    async with Chip(dut, {}, ppm=350) as chip:
        monitor = chip.spawn(observe(dut))
        await chip.write(1, 0xabc, [0x807e, 0x11af])
        values = await chip.read(7, 0x123, 2)
        assert await with_timeout(monitor, 10, "us") == [0x9abc, 0x807e, 0x11af, 0x7123, 0, 0, 0]
        assert values == [0xb60d, 0x7a93], values


@cocotb.test(skip=os.getenv("CHIP", "model") != "model")
async def replace(dut):
    async with Chip(dut, {"uio0": 2, "ui4": 2}, host_hz=None) as chip:
        a = assemble("hi uio0\nx: jmp x")
        b = assemble("ld r0, [0]\nloop: addi r0,1\nst r0,[0]\njmp loop")
        board = Board()
        board.thread(0, a)
        board.thread(1, b, data={0: 0}, group=1)
        await chip.load(board, {0:a, 1:b})
        await chip.until("c0.data256", 5)
        assert await chip.read(0, 0x100) == 5
        await chip.stop(0)
        assert await chip.read(0, 0x600) == 2
        await chip.start(0)
        assert await chip.read(0, 0x600) == 3
        updated = board.copy()
        updated.drop_thread(0)
        c = assemble("lo uio0\nx: jmp x")
        updated.thread(0, c)
        plan = await chip.load(updated, {0:c})
        assert plan.replaced == [(0, 0)]
        await delay(500)
        assert await chip.read(0, 0x100) > 5
        assert not (await chip.read(0, 0x60b)) & 0x201
        trace = chip.describe()
        assert "c0.t0 pc=001" in trace and "x: jmp x" in trace and "w2=0" in trace, trace


@cocotb.test(skip=os.getenv("CHIP", "model") != "model")
async def host_time(dut):
    """A transfer takes on the model what its SPI frame takes on the pins (observe() measures the same on the RTL)."""
    async with Chip(dut, {}, host_hz=8_000_000) as chip:
        for words, action in ((3, chip.write(0, 0x100, [1, 2])), (5, chip.read(0, 0x100, 3))):
            start = ps()
            await action
            assert ps() - start == (words * 32 + 3) * 62500, (words, ps() - start)


@cocotb.test(skip=os.getenv("CHIP", "model") != "model")
async def sampling(dut):
    # A host read granted at edge n+2 consumes the sample at edge n.
    # Seed 0 picks bit zero for its first aperture decision, seed 1 does not.
    for offset, window, seed, expected in [
        (-50, 0, 0, 0), (50, 0, 0, 1),
        (-50, 100, 0, 1), (50, 100, 0, 0),
        (-50, 100, 1, 0), (50, 100, 1, 1),
    ]:
        chip = Chip(dut, {"uio0": 0}, aperture_ps=window, seed=seed, ppm=120, host_hz=None)
        pad = chip.wire("uio0", 0)
        pad.drive(1)
        async with chip:
            await Timer(chip.time_of(8) + offset - ps(), "ps")
            pad.drive(0)
            await Timer(chip.time_of(9) + 1 - ps(), "ps")
            assert (await chip.read(0, 0x60b)) & 1 == expected, (offset, window, seed)
            assert (await chip.read(0, 0x60b)) & 1 == 0
            pad.release()
