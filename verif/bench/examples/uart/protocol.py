from pathlib import Path
from time import perf_counter
import os
import cocotb
from common import Timebase, delay
from uart.device import UartConfig, UartChecker, UartReceiver, UartTransmitter
from quartet.asm import assemble_file
from quartet.board import Board
from bench import Chip


def setup(bad):
    here = Path(__file__).parent
    src = {0: assemble_file(here / "tx.s", defines={"BIT": 547 if bad else 521}),
           1: assemble_file(here / "rx.s")}
    board = Board()
    for t, asm in src.items():
        board.thread(t, asm)
    board.pin("uio0", idle=1)                   # the line is high before the program starts
    board.interrupts(events=1, errors=True)
    return board, src


async def exercise(chip, bad, count):
    await chip.load(*setup(bad))
    await delay(500)
    tx, rx = chip.wire("uio0"), chip.wire("ui3", 0)
    cfg = UartConfig(baud=115200)
    for pin in (tx, rx):
        chip.spawn(UartChecker(pin, chip.report, cfg).run())
    peer = UartTransmitter(rx, cfg, Timebase(ppm=-250))
    listener = UartReceiver(tx, cfg, Timebase(ppm=350))
    begin, start = chip.clock, perf_counter()
    for i in range(count):
        data = 0 if bad else (0x55, 0x00, 0xff, 0x63)[i % 4]
        await chip.write(0, 1, data)
        read = chip.spawn(listener.receive_frame(timeout_ns=150_000))
        send = chip.spawn(peer.send_frame(data ^ 0x96))
        await chip.write(0, 0x605, 1)
        await chip.wait_irq(200_000)
        await send
        frame = await read
        await delay(30000 if bad else 1000)
        if bad:
            assert any(v.rule == "UART-BIT" for v in chip.report.violations), chip.report.violations
            return
        chip.report.clean()
        assert frame and frame.data == data and frame.framing_ok, frame
        assert await chip.read(0, 0x102) == data ^ 0x96
        assert await chip.read(0, 0x606) == 5
        assert await chip.read(0, 0x607) == 0
        await chip.write(0, 0x606, 5)
    elapsed = perf_counter() - start
    print(f"UART {count} duplex frames {chip.clock-begin} clocks / {elapsed:.6f}s", flush=True)


@cocotb.test()
async def uart(dut):
    bad_only = int(os.getenv("BAD", 0))
    async with Chip(dut, {"uio0": 0, "ui3": 1}, ppm=-100) as chip:
        await exercise(chip, bad_only, int(os.getenv("REPEAT", 8)))
        chip.report.clean()


@cocotb.test(skip=bool(int(os.getenv("BAD", 0))))
async def wrong_baud(dut):
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        await exercise(chip, True, 1)
        print("detected", chip.report.violations[0], flush=True)
