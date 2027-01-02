"""Tests of the UART against the device models. The host side is uart.py, as with the real chip."""
import os
from pathlib import Path

import cocotb
from cocotb.triggers import ValueChange
from cocotb.simtime import get_sim_time

import uart as lib
from bench import Chip
from common import Timebase, delay
from devices.uart import device
from quartet.asm import assemble
from quartet.board import Board
from quartet.fabric import compile_file

HERE = Path(__file__).parent

MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
TX, RX = "uio0", "ui3"
HZ = 60_000_000
FORMATS = {"8N1": (8, "none", 1), "7E1": (7, "even", 1), "8O1": (8, "odd", 1), "8N2": (8, "none", 2),
           "7N1": (7, "none", 1)}


class Bench:
    """One chip with the UART on it, a peer that talks to it and checkers on both wires."""

    def __init__(self, chip, baud=115200, fmt="8N1", peer_ppm=0, check_rx=True, jitter_ns=0.0, **where):
        self.chip = chip
        data_bits, parity, stop_bits = FORMATS[fmt]
        self.cfg = device.UartConfig(baud=baud, data_bits=data_bits, parity=parity, stop_bits=stop_bits)
        self.mask = (1 << data_bits) - 1
        self.where = where
        self.settings = dict(baud=baud, data_bits=data_bits, parity=parity, stop_bits=stop_bits, **where)
        chip.pull(TX)                                   # the line is high before the chip drives it
        chip.pull(RX)
        self.wire_tx, self.wire_rx = chip.wire(TX), chip.wire(RX, 0)
        self.peer = device.UartTransmitter(self.wire_rx, self.cfg, Timebase(ppm=peer_ppm, jitter_ns=jitter_ns))
        self.peer.idle()
        self.listener = device.UartReceiver(chip.wire(TX), self.cfg, Timebase(ppm=peer_ppm))
        self.checker = device.UartChecker(chip.wire(TX), chip.report, self.cfg)
        chip.spawn(self.checker.run())
        if check_rx:
            chip.spawn(device.UartChecker(chip.wire(RX), chip.report, self.cfg).run())

    async def load(self, board=None):
        board = board or Board()
        lib.add(board, pins=(TX, RX), **self.settings)
        await self.chip.load(board)
        args = {k: v for k, v in self.settings.items() if k in ("unit", "cluster", "data_bits", "parity", "stop_bits")}
        if "threads" in self.where:
            args["thread"] = self.where["threads"][0]
        self.port = await self.chip.host(lambda link: lib.Uart(link, patience=20, **args))
        await delay(20_000)                             # a peer does not talk in the first microseconds

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.port, method)(*args))

    def frame_ns(self):
        return self.cfg.frame_bits * self.cfg.bit_ns

    async def exchange(self, to_peer, to_chip, lost=False):
        """Both directions at once, without gaps. lost: the first byte for the host has the mark."""
        listener = self.chip.spawn(self.listener.receive_n(len(to_peer), timeout_ns=20 * self.frame_ns() + 2e6))
        await self.host("send", to_peer)
        sender = self.chip.spawn(self.peer.send_bytes(to_chip))     # the chip is still sending
        await sender                        # no polling while the wires work: each read costs real time here
        frames = await listener
        got = await self.host("receive", len(to_chip))
        await self.host("flush")
        await delay(2 * self.frame_ns())
        assert [f.data for f in frames] == [b & self.mask for b in to_peer], [hex(f.data) for f in frames]
        assert all(f.framing_ok and f.parity_ok for f in frames), frames
        assert [r.data for r in got] == [b & self.mask for b in to_chip], got
        assert not any(r.framing or r.parity for r in got) and [r.lost for r in got] == [lost] + [False] * (len(got) - 1), got
        assert await self.host("lost") == (0, False)


def pattern(n, seed=1):
    return [(seed * 37 + i * 91 + (i >> 3)) & 0xFF for i in range(n - 4)] + [0x00, 0xFF, 0x55, 0xAA]


def routes():
    return {TX: 0, RX: 1}


@cocotb.test()
@cocotb.parametrize(fmt=list(FORMATS))
async def use(dut, fmt):
    """Case 1: full duplex in every format, at 115200 baud."""
    n = 8 if MODEL else 5
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, fmt=fmt)
        await bench.load()
        await bench.exchange(pattern(n, 1), pattern(n, 7))
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(baud=[1_843_200, 3_686_400])
async def usb_adapter_rates(dut, baud):
    """Rates of USB serial adapters. The divider misses them by -1.4 % and +1.7 %, and the peer has them exactly."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, fmt="8O1")
        await bench.load()
        await bench.exchange(pattern(40, 2), pattern(40, 9))
        chip.report.clean()


@cocotb.test()
async def shortest_frames(dut):
    """5 Mbaud with frames of 9 bits, both ways without a gap: the thread has 108 clocks for a byte each way."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=5_000_000, fmt="7N1")
        await bench.load()
        await bench.exchange(pattern(32, 1), pattern(32, 7))
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(fmt=["7N1", "8N1"])
async def full_ring_at_5mbaud(dut, fmt):
    """More bytes than the receive ring holds, read while they come: the thread also has to look for room."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=5_000_000, fmt=fmt)
        await bench.load()
        to_chip = pattern(240, 5)
        await bench.host("send", pattern(60, 3))
        sender = chip.spawn(bench.peer.send_bytes(to_chip))
        got = await bench.host("receive", len(to_chip))
        await sender
        assert await bench.host("lost") == (0, False)
        assert [r.data for r in got] == [b & bench.mask for b in to_chip]
        chip.report.clean()


@cocotb.test()
async def restart(dut):
    """RUN 0 and 1 in the middle of a session: nothing is sent or given twice, and what follows works."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000)
        await bench.load()
        await bench.exchange(pattern(6, 1), pattern(6, 3))
        await chip.stop(0)
        await delay(1_000)
        talks = chip.spawn(bench.wire_tx.falling())
        await chip.start(0)
        await delay(8 * bench.frame_ns())
        assert not talks.done(), "the thread sends old bytes again"
        talks.cancel()
        assert await bench.host("waiting") == 0
        await bench.exchange(pattern(6, 5), pattern(6, 7), lost=True)
        chip.report.clean()


async def cut(bench, clocks):
    """RUN 0 after so many clocks, and 1 at once. It takes less than a frame of 1 Mbaud."""
    await delay(clocks * 1e9 / HZ)
    await bench.chip.stop(0)
    await bench.chip.start(0)


@cocotb.test()
async def restart_while_sending(dut):
    """RUN 0 and 1 at every clock of two frames: one of them can be missing, and none comes twice."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=5_000_000)
        await bench.load()
        missing = 0
        for clocks in range(0, 240, 1 if MODEL else 37):
            before = len(bench.checker.frames)
            await bench.host("send", range(20))
            await cut(bench, clocks)
            await bench.host("flush")
            await delay(1.5 * bench.frame_ns())
            sent = [f.data for f in bench.checker.frames[before:]]
            assert sent == sorted(set(sent)) and len(sent) >= 19, (clocks, sent)
            missing += 20 - len(sent)
        assert missing <= 2 * 5, missing                # a place of one instruction in each of the two frames
        chip.report.clean()


@cocotb.test()
async def restart_while_receiving(dut):
    """RUN 0 and 1 at every clock around the end of a frame: it can be missing, and the next one always says so."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000)
        await bench.load()
        missing = 0
        for clocks in range(480, 640, 1 if MODEL else 23):
            sender = chip.spawn(bench.peer.send_bytes([1, 2, 3]))
            await cut(bench, clocks)
            await sender
            await delay(3_000)
            got = {r.data: r.lost for r in await bench.host("receive")}
            assert sum(got.values()) == 1 and 3 in got, (clocks, got)
            assert all(got.get(i + 1) for i in (1, 2) if i not in got), (clocks, got)
            missing += 3 - len(got)
        assert 0 < missing or not MODEL, missing
        assert (await bench.host("lost"))[0] == 0
        chip.report.clean()


@cocotb.test(skip=model_only)
async def refused(dut):
    """What add() does not take, and what its ValueError says."""
    for wrong, says in ((dict(baud=0), "7327 to 5000000"), (dict(baud=-9600), "7327 to 5000000"),
                        (dict(baud=7_000), "7327 to 5000000"), (dict(baud=6_000_000), "7327 to 5000000"),
                        (dict(baud=4_800_000), "4615385 and 5000000"),
                        (dict(data_bits=6), "7 or 8"), (dict(parity="mark"), "none, even or odd"),
                        (dict(stop_bits=1.5), "1 or 2"), (dict(threads=(0, 1)), "0 to 3"), (dict(threads=(4,)), "0 to 3"),
                        (dict(unit=2), "0 or 1"), (dict(pins=("uio0",)), "(tx, rx)"),
                        (dict(pins=("uio0", "uo1")), "(tx, rx)")):
        try:
            lib.add(Board(), **wrong)
        except ValueError as error:
            assert says in str(error), (wrong, str(error))
        else:
            raise AssertionError(f"accepted: {wrong}")


@cocotb.test(skip=model_only)
async def long_stream(dut):
    """More bytes than the rings hold, at 1 Mbaud: both rings wrap."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000)
        await bench.load()
        to_peer, to_chip = pattern(300, 3), pattern(300, 5)
        listener = chip.spawn(bench.listener.receive_n(300, timeout_ns=1e7))
        sender = chip.spawn(bench.peer.send_bytes(to_chip))
        got = []
        for start in range(0, 300, 50):
            await bench.host("send", to_peer[start:start + 50])
            await delay(50 * bench.frame_ns())
            got += await bench.host("receive")
        await sender
        await delay(2 * bench.frame_ns())
        got += await bench.host("receive")
        assert [f.data for f in await listener] == to_peer
        assert [r.data for r in got] == to_chip
        assert await bench.host("lost") == (0, False)
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(
    (("baud", "fmt", "peer_ppm", "chip_ppm"), [
        (7_400, "8N1", 0, 0), (9_600, "8N1", 23_000, -100), (9_600, "8O1", -25_000, 100),
        (115_200, "8N1", 23_000, -100), (115_200, "8N1", -25_000, 100),
        (1_000_000, "7E1", 23_000, -100), (1_000_000, "8N2", -25_000, 100),
        (3_000_000, "8N1", 23_000, -100), (3_000_000, "8N1", -25_000, 100),
        (3_000_000, "8O1", 23_000, 100), (3_000_000, "7E1", -25_000, -100),
        # the divider misses these two by 0.9 % and -1.0 %, which comes on top of the error of the peer
        (4_955_000, "8O1", 23_000, 100), (4_955_000, "8O1", -25_000, -100),
        (4_660_000, "8O1", 23_000, -100), (4_660_000, "8O1", -25_000, 100),
    ]))
async def limits(dut, baud, fmt, peer_ppm, chip_ppm):
    """Case 2: slowest and fastest rate, the clock error of the peer that V.14 allows, the chip at 100 ppm."""
    n = 6 if baud < 20_000 else 24
    async with Chip(dut, routes(), ppm=chip_ppm) as chip:
        bench = Bench(chip, baud=baud, fmt=fmt, peer_ppm=peer_ppm)
        await bench.load()
        await bench.exchange(pattern(n, 2), pattern(n, 9))
        chip.report.clean()


async def works_at(dut, baud, fmt):
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, fmt=fmt)
        await bench.load()
        try:
            await bench.exchange(pattern(60, 4), pattern(60, 6))
            chip.report.clean()
        except (AssertionError, TimeoutError) as error:
            return str(error).split("\n")[0][:90]


@cocotb.test(skip=model_only)
async def fastest(dut):
    """Raises the rate until full duplex without gaps fails, to say what stops it."""
    best, why = 0, "the divider"
    limit, lib.FASTEST_BIT = lib.FASTEST_BIT, 4                 # past what add() takes
    try:
        for div in (20, 16, 14, 13, 12, 11, 10, 9, 8, 7, 6):
            why = await works_at(dut, HZ / div, "7N1")          # the shortest frame
            if why:
                break
            best = HZ / div
    finally:
        lib.FASTEST_BIT = limit
    resources(best)
    print(f"fails at {HZ / div:.0f} baud: {why}", flush=True)
    promised = HZ // lib.FASTEST_BIT
    assert best >= promised and "to %d Mbaud" % (promised // 1_000_000) in readme_text(), best


def sizes():
    """(LUTs, program words, data words)"""
    luts = int(compile_file(HERE / "uart.v").report.split("/")[0])
    return luts, len(lib.add(Board()).words), 6 + lib.TX_SIZE + lib.RX_SIZE


def readme_text():
    return " ".join((HERE / "README.md").read_text().split())


def resources(best):
    print("resources: 1 thread, 1 line unit, %d LUTs, %d program words, %d data words" % sizes()
          + f", fastest {best / 1e6:.2f} Mbaud", flush=True)


@cocotb.test(skip=model_only)
async def readme_numbers(dut):
    """The sizes that README.md states. The rates and clock errors are limits, fastest and sustained."""
    text = readme_text()
    for claim in ("%d LUTs, %d program words, %d data words." % sizes(),
                  "%d to send, %d received" % (lib.TX_SIZE, lib.RX_SIZE)):
        assert claim in text, claim


@cocotb.test(skip=model_only)
async def buffers(dut):
    """64 bytes to send are taken at once, the 65th waits for the wire. The 128 received are in overrun()."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=9_600)
        await bench.load()

        async def time_of_send(count):
            start = get_sim_time("ns")
            await bench.host("send", pattern(count))
            taken = get_sim_time("ns") - start
            await bench.host("flush")
            return taken
        # the thread has already passed one byte to the line unit, which holds it, when the ring is full
        assert await time_of_send(lib.TX_SIZE) < bench.frame_ns()
        assert await time_of_send(lib.TX_SIZE + 4) > bench.frame_ns()


async def streams_at(dut, baud, count=1500):
    """Bytes without a gap both ways while the host moves them. None if nothing is lost and TX keeps up."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud)
        await bench.load()
        to_peer, to_chip = [i * 7 & 0xFF for i in range(count)], [i * 11 & 0xFF for i in range(count)]
        listener = chip.spawn(bench.listener.receive_n(count, timeout_ns=4 * count * bench.frame_ns()))
        sender = chip.spawn(bench.peer.send_bytes(to_chip))

        def talk(link):
            got, sent = [], 0
            while sent < count or bench.port.waiting() or len(got) < count and not bench.port.lost()[0]:
                room = lib.TX_SIZE - ((bench.port.head - bench.port._get(lib.TX_TAIL)) & 0xFFFF)
                if sent < count and room:
                    bench.port.send(to_peer[sent:sent + room])
                    sent += min(room, count - sent)
                got += bench.port.receive()
            return got
        got = await chip.host(talk)
        await sender
        frames = await listener
        lost = await bench.host("lost")
        if [r.data for r in got] != to_chip or lost != (0, False):
            return f"{count - len(got)} bytes missing, lost() says {lost}"
        assert [f.data for f in frames] == to_peer
        if frames[-1].start_ns - frames[0].start_ns > 1.1 * (count - 1) * bench.frame_ns():
            return "gaps in TX: %.0f %% of the rate" % (100 * (count - 1) * bench.frame_ns()
                                                        / (frames[-1].start_ns - frames[0].start_ns))


@cocotb.test(skip=model_only)
async def sustained(dut):
    """The rate that the two directions hold for as long as you like, with the host on an 8 MHz SPI port."""
    best = 0
    for baud in (500_000, 1_000_000, 1_500_000, 2_000_000, 2_500_000, 3_000_000):
        why = await streams_at(dut, baud)
        if why:
            print(f"{baud} baud: {why}", flush=True)
            break
        best = baud
    print(f"sustained full duplex: {best} baud", flush=True)
    assert best == 2_000_000 and "up to %d Mbaud" % (best // 1_000_000) in readme_text(), best


@cocotb.test(skip=model_only)
async def bad_neighbour(dut):
    """Case 3: every error of the peer model. The host learns which byte, and the next one is good."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, fmt="7E1", check_rx=False)
        await bench.load()
        bad = device.UartErrorInjection
        sent = [0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77]
        await bench.peer.send_bytes(sent, inject_at={1: bad(parity_error=True), 2: bad(framing_error=True),
                                                     3: bad(stop_bits=0.75), 5: bad(glitch_ns=0.3 * bench.cfg.bit_ns)})
        got = await bench.host("receive", 7)
        assert [r.data for r in got] == sent, got
        assert [(r.framing, r.parity) for r in got] == [(False, False), (False, True), (True, False),
                                                        (False, False)] + 3 * [(False, False)], got
        await bench.peer.send_break(bits=40)
        await bench.peer.send_bytes([0x5A])
        got = await bench.host("receive", 2)
        assert got[0].data == 0 and got[0].framing and got[1] == lib.Received(0x5A, False, False, False), got
        await delay(3 * bench.frame_ns())
        assert await bench.host("waiting") == 0
        await bench.exchange([1, 2, 3], [4, 5, 6])
        chip.report.clean()


@cocotb.test(skip=model_only)
async def overrun(dut):
    """Case 3: nobody reads. 128 bytes are kept, the rest are counted and the next one says so."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=3_000_000)
        await bench.load()
        sent = [i & 0xFF for i in range(140)]
        await bench.peer.send_bytes(sent)
        await delay(5_000)
        got = await bench.host("receive")
        assert [r.data for r in got] == sent[:128] and not any(r.lost for r in got)
        assert await bench.host("lost") == (12, False)
        await bench.peer.send_bytes([0xC3, 0x3C])
        got = await bench.host("receive", 2)
        assert got == [lib.Received(0xC3, False, False, True), lib.Received(0x3C, False, False, False)], got
        chip.report.clean()


def add_noise(board):
    """Threads 1 to 3 use the bus in each instruction, in another group."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


async def edges_of_run(dut, noise, baud):
    edges = []
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, fmt="8O1")
        board = Board()
        program = lib.add(board, pins=(TX, RX), **bench.settings)
        # The frames are in the ring before the thread starts. The start is one write to RUN, which needs no bus, so
        # it lands in the same clock however busy the chip is.
        frames = [bench_frame(bench).encode(b) for b in pattern(24, 3)]
        data = {lib.TX_HEAD: len(frames), lib.TX_TAIL: 0, lib.RX_HEAD: 0, lib.RX_TAIL: 0, lib.LOST: 0, lib.MARK: 0}
        data.update({lib.TX_RING + i: word for i, word in enumerate(frames)})
        board.drop_thread(0)
        board.thread(0, program, data=data, start=False)
        if noise:
            add_noise(board)
        await chip.load(board)

        async def record():
            while True:
                await ValueChange(bench.wire_tx.wire)
                edges.append(round(get_sim_time("ns") * 1000 - chip.start_ps))

        async def at(time_ps):
            await delay((time_ps - (get_sim_time("ns") * 1000 - chip.start_ps)) / 1000)

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)
        await at(3_000_000_000)                             # 3 ms: after either load
        chip.spawn(record())
        await chip.start(0)
        sender = chip.spawn(bench.peer.send_bytes(pattern(24, 8)))
        listener = chip.spawn(bench.listener.receive_n(24, timeout_ns=1e7))
        reader = chip.spawn(read_all_the_time()) if noise else None
        await delay(30 * bench.frame_ns())
        if reader:
            reader.cancel()
            await delay(10_000)
        args = {k: v for k, v in bench.settings.items() if k in ("data_bits", "parity", "stop_bits")}
        got = await chip.host(lambda link: lib.Uart(link, **args).receive())
        assert [f.data for f in await listener] == pattern(24, 3) and [r.data for r in got] == pattern(24, 8)
        await sender
        chip.report.clean()
    return edges


def bench_frame(bench):
    return lib.Frame(bench.cfg.data_bits, bench.cfg.parity, int(bench.cfg.stop_bits))


@cocotb.test(skip=model_only)
@cocotb.parametrize(baud=[115_200, 3_000_000])
async def neighbours(dut, baud):
    """Case 4: the pins move in the same picosecond with and without busy neighbours and a busy host."""
    alone = await edges_of_run(dut, False, baud)
    crowded = await edges_of_run(dut, True, baud)
    assert len(alone) > 100 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test()
async def wrong_constant(dut):
    """Case 5: the program sets a divider for a 63 MHz chip on a 60 MHz one."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, check_rx=False, hz=63_000_000)
        await bench.load()
        await bench.host("send", [0x00, 0x55])
        await delay(3 * bench.frame_ns())
        assert any(v.rule == "UART-BIT" for v in chip.report.violations), chip.report.violations
        print("caught:", chip.report.violations[0].rule, chip.report.violations[0].text, flush=True)


@cocotb.test(skip=model_only)
async def readme(dut):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, routes()) as chip:
        chip.pull(TX)
        chip.pull(RX)
        cfg = device.UartConfig(parity="even")
        peer = device.UartTransmitter(chip.wire(RX, 0), cfg)
        peer.idle()
        chip.spawn(device.UartChecker(chip.wire(TX), chip.report, cfg).run())
        listener = chip.spawn(device.UartReceiver(chip.wire(TX), cfg).receive_n(6, timeout_ns=5e6))

        async def reply():
            await chip.wire(TX).falling()                   # after the load: the chip starts to talk
            await peer.send_bytes(b"world\n")
        chip.spawn(reply())
        printed = []
        await chip.host(lambda link: exec(code, {"link": link, "print": printed.append}))
        assert bytes(f.data for f in await listener) == b"hello\n"
        assert bytes(r.data for r in printed) == b"world\n", printed
        chip.report.clean()


@cocotb.test(skip=model_only)
async def elsewhere(dut):
    """No fixed place: another thread with the other line unit, another group, other pins."""
    async with Chip(dut, {"uio5": 0, "ui6": 1}) as chip:
        chip.pull("uio5")
        chip.pull("ui6")
        cfg = device.UartConfig()
        peer = device.UartTransmitter(chip.wire("ui6", 0), cfg)
        peer.idle()
        chip.spawn(device.UartChecker(chip.wire("uio5"), chip.report, cfg).run())
        listener = chip.spawn(device.UartReceiver(chip.wire("uio5"), cfg).receive_n(3, timeout_ns=5e6))
        board = Board()
        lib.add(board, threads=(3,), unit=0, group=2, pins=("uio5", "ui6"))
        await chip.load(board)
        await delay(20_000)

        def talk(link):
            port = lib.Uart(link, thread=3, unit=0)
            port.send(b"abc")
            return port
        port = await chip.host(talk)
        await peer.send_bytes(b"xyz")
        assert bytes(f.data for f in await listener) == b"abc"

        def hear(link):
            return port.receive(3)
        assert bytes(r.data for r in await chip.host(hear)) == b"xyz"
        chip.report.clean()
