"""The smallest case of each fault that the random sessions of the UART found. A test here fails while its fault is there.

    COCOTB_TEST_FILTER=stop_loses_a_frame .venv/bin/python -B verif/bench/run.py verif/random/uart/faults

The three below were faults of the program around a stop of the thread (`RUN`), and are corrected. The README now says:
a stop in the middle of traffic can lose one frame in each direction, none comes twice, and the first byte received after
it has `lost` set. Each test checks one of these sentences at every moment of the loop of the thread.
"""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "examples/uart"))
import uart as lib                                  # noqa: E402
from bench import Chip                              # noqa: E402
from common import delay                            # noqa: E402
from devices.uart import device                     # noqa: E402
from quartet import isa                             # noqa: E402
from quartet.board import Board                     # noqa: E402


async def one_frame(dut, stop_after_ns):
    """One frame comes, and the host stops the thread near its end for 30 us. Then one more frame. What the host gets,
    and lost()."""
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        chip.pull("uio0")
        chip.pull("ui3")
        peer = device.UartTransmitter(chip.wire("ui3", 0), device.UartConfig(baud=1_000_000))
        peer.idle()
        board = Board()
        lib.add(board, baud=1_000_000)
        await chip.load(board)
        port = await chip.host(lambda link: lib.Uart(link, patience=20))
        await delay(20_000)
        sender = chip.spawn(peer.send_bytes([0xA5]))
        await delay(stop_after_ns)
        await chip.write(0, isa.sys_address("RUN"), 0)
        await delay(30_000)
        await chip.write(0, isa.sys_address("RUN"), 1)
        await sender
        await delay(50_000)
        await peer.send_bytes([0x3C])
        await delay(50_000)
        return await chip.host(lambda _: (port.receive(), port.lost()))


@cocotb.test()
async def stop_loses_a_frame(dut):
    """`RUN` 0 and 1 while a frame arrives. The frame may be missing, and then the next one has `lost` set. In fact the
    first frame after the start has it in any case. A stop between the flag of the frame and its read leaves the frame
    in the line unit, where the next one pushes it out: then lost() says that the line unit lost one."""
    first, second = lib.Received(0xA5, False, False, False), lib.Received(0x3C, False, False, False)
    allowed = ([first, second._replace(lost=True)],         # the thread had stored the frame before the stop
               [first._replace(lost=True), second],         # the frame waited in the line unit for the start
               [second._replace(lost=True)])                # the stop caught the frame on its way into the ring
    in_unit = 0
    wrong, gone = [], 0
    for clocks in range(0, 480):                    # the write to RUN takes 4 us, and the frame ends after 9.5
        got, lost = await one_frame(dut, 2_000 + clocks * 1e9 / 60e6)
        gone += len(got) == 1
        in_unit += lost[1]
        if got not in allowed or lost[0] or (lost[1] and len(got) == 2):
            wrong.append((clocks, got, lost))
    assert not wrong, (f"in {len(wrong)} of 480 moments the host is not told what happened. "
                       f"(clocks after 2 us into the frame, frames that the host got, lost()): {wrong[:2]}")
    assert gone > in_unit > 0, "no stop caught the frame in both ways: this test does not reach the places that it is for"


async def many_frames(dut, stop_after_ns):
    """The host gives 40 bytes at 5 Mbaud and stops the thread for 30 us while they leave. What the wire carried."""
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        chip.pull("uio0")
        chip.pull("ui3")
        cfg = device.UartConfig(baud=5_000_000, data_bits=7)
        device.UartTransmitter(chip.wire("ui3", 0), cfg).idle()
        checker = device.UartChecker(chip.wire("uio0"), chip.report, cfg)
        chip.spawn(checker.run())
        board = Board()
        lib.add(board, baud=5_000_000, data_bits=7)
        await chip.load(board)
        port = await chip.host(lambda link: lib.Uart(link, data_bits=7, patience=20))
        await delay(20_000)
        await chip.host(lambda _: port.send(range(40)))
        await delay(stop_after_ns)
        await chip.write(0, isa.sys_address("RUN"), 0)
        await delay(30_000)
        await chip.write(0, isa.sys_address("RUN"), 1)
        await chip.host(lambda _: port.flush())
        await delay(20_000)
        return [frame.data for frame in checker.frames]


@cocotb.test()
async def stop_sends_a_frame_twice(dut):
    """`RUN` 0 and 1 while frames leave. No byte comes twice, they stay in order, and at most one is missing."""
    wrong, gone = [], 0
    for clocks in range(0, 216):                    # two frames of 108 clocks: every place of the loop of the thread
        seen = await many_frames(dut, 1_000 + clocks * 1e9 / 60e6)
        gone += len(seen) == 39
        if len(seen) < 39 or any(a >= b for a, b in zip(seen, seen[1:])) or not set(seen) <= set(range(40)):
            wrong.append((clocks, [b for a, b in zip(seen, seen[1:]) if a >= b][:1], len(seen)))
    assert not wrong, (f"in {len(wrong)} of 216 moments the wire did not carry the 40 bytes once each, less one. "
                       f"(clocks, byte seen twice, frames on the wire): {wrong[:3]}")
    assert gone, "no stop caught a byte: this test does not reach the place that it is for"


async def after_overrun(dut, restart):
    """140 frames come and nobody reads: 12 are dropped. Then, perhaps a stop and a start, and one more frame."""
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        chip.pull("uio0")
        chip.pull("ui3")
        peer = device.UartTransmitter(chip.wire("ui3", 0), device.UartConfig(baud=3_000_000))
        peer.idle()
        board = Board()
        lib.add(board, baud=3_000_000)
        await chip.load(board)
        port = await chip.host(lambda link: lib.Uart(link, patience=20))
        await delay(20_000)
        await peer.send_bytes([i & 0xFF for i in range(140)])
        await delay(10_000)
        if restart:
            await chip.stop(0)
            await chip.start(0)
        first = await chip.host(lambda _: port.receive())
        await peer.send_bytes([0xC3])
        await delay(10_000)
        return len(first), await chip.host(lambda _: (port.receive(), port.lost()))


@cocotb.test()
async def stop_forgets_the_mark(dut):
    """Frames were dropped, and the next one that is kept must say so, also after `RUN` 0 and 1 at rest."""
    assert await after_overrun(dut, False) == (128, ([lib.Received(0xC3, False, False, True)], (12, False)))
    kept, (got, lost) = await after_overrun(dut, True)
    assert got == [lib.Received(0xC3, False, False, True)], \
        f"after a stop and a start the frame that follows 12 lost ones comes as {got[0]}; lost() says {lost}"
