"""The smallest case of each fault that the random sessions of the UART found. A test here fails until the fault is gone.

    COCOTB_TEST_FILTER=stop_loses_a_frame .venv/bin/python -B verif/bench/run.py verif/random/uart/faults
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
    """One frame comes, and the host stops the thread near its end for 30 us. What the host gets, and lost()."""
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
        return await chip.host(lambda _: (port.receive(), port.lost()))


@cocotb.test()
async def stop_loses_a_frame(dut):
    """`RUN` 0 and 1 while a frame arrives. The README says that a restart resumes: the frame comes, or lost() tells."""
    silent = []
    for clocks in range(0, 480):                    # the write to RUN takes 4 us, and the frame ends after 9.5
        got, lost = await one_frame(dut, 2_000 + clocks * 1e9 / 60e6)
        if not got and lost == (0, False):
            silent.append(clocks)
    assert not silent, (f"in {len(silent)} of 480 moments the frame is gone and lost() says (0, False): "
                        f"stop {silent[0]} to {silent[-1]} clocks after 2 us into the frame")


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
    """`RUN` 0 and 1 while frames leave. The README says that a restart resumes: each byte once."""
    twice = []
    for clocks in range(0, 216):                    # two frames of 108 clocks: every place of the loop of the thread
        seen = await many_frames(dut, 1_000 + clocks * 1e9 / 60e6)
        if seen != list(range(40)):
            twice.append((clocks, [b for a, b in zip(seen, seen[1:]) if a == b][:1], len(seen)))
    assert not twice, (f"in {len(twice)} of 216 moments the wire did not carry the 40 bytes once each. "
                       f"(clocks, byte seen twice, frames on the wire): {twice[:3]}")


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
