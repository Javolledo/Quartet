"""What a halted thread leaves behind, and a program that cannot have a second thread."""
import sys
from pathlib import Path

import cocotb

from bench import Chip
from common import delay
from devices.uart import device
from quartet import isa
from quartet.board import Board

from standby import Stream

sys.path.append(str(Path(__file__).parents[1] / "uart"))
import uart as uart_lib         # noqa: E402

__all__ = ["left_behind", "line_unit"]


@cocotb.test()
async def left_behind(dut):
    """One thread alone, halted inside the start bit: the line stays low. Halted after it has booked the start bit and
    before its clock: the booked edge is dropped and the line stays high."""
    for offset, level in ((520 + 260, 0), (200, 1)):
        async with Chip(dut, {}) as chip:
            stream = Stream(chip)
            await stream.load(threads=(0,))
            clock = stream.clock
            await clock.sleep(stream.at(1, 100))
            await clock.calibrate(0, 1)         # only thread 0 is loaded: it stops, starts and joins again
            slot = (clock.now() - stream.start) // stream.slot + 3
            assert await clock.run(0, stream.at(slot, offset)) == stream.at(slot, offset)
            edges = len(stream.wire.edges)
            await clock.sleep(stream.at(slot + 10))
            last = stream.wire.edges[-1][1]
            print("one thread, halted at clock %d of a slot: %d edges in the ten slots after it, the line stays %d"
                  % (offset, len(stream.wire.edges) - edges, last), flush=True)
            assert len(stream.wire.edges) == edges and last == level


@cocotb.test()
async def line_unit(dut):
    """examples/uart, whose thread keeps a line unit busy, on threads 0 and 1: the same words and the same bytes from
    the host. There is one shift register and one flag for a received byte."""
    async with Chip(dut, {}) as chip:
        chip.pull("ui3")
        peer = device.UartTransmitter(chip.wire("ui3", 0), device.UartConfig(baud=115200))
        peer.idle()
        board = Board()
        program = uart_lib.add(board, pins=("uio0", "ui3"), baud=115200)
        board.thread(1, program, data={word: 0 for word in range(5)})
        await chip.load(board)
        listener = device.UartReceiver(chip.wire("uio0"), device.UartConfig(baud=115200))
        frames = []

        async def listen():
            while True:
                frames.append(await listener.receive_frame(timeout_ns=1e9))
        chip.spawn(listen())
        await delay(20_000)
        frame = [uart_lib.TX_RING, [byte << 1 | 0xFE00 for byte in b"hello"]]
        for thread in (0, 1):
            await chip.write(0, isa.data_address(thread, frame[0]), frame[1])
        for thread in (0, 1):
            await chip.write(0, isa.data_address(thread, uart_lib.TX_HEAD), 5)
        await delay(2_000_000)
        await peer.send_bytes(bytes(range(20)))
        await delay(500_000)
        received = [await chip.read(0, isa.data_address(t, uart_lib.RX_HEAD)) for t in (0, 1)]
        sent = bytes(f.data for f in frames)
        print("line unit, two threads: 5 bytes given to both went out as %r; of 20 received, thread 0 has %d and "
              "thread 1 has %d" % (sent, *received), flush=True)
        assert sent != b"hello" and min(received) < 20
