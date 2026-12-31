"""Tests of LIN against the device models. The host computer's side is lin.py, as with the real chip."""
import importlib.util
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.task import resume
from cocotb.triggers import ValueChange

import lin as lib
from bench import Chip
from common import Report, Timebase, delay
from devices.lin import device
from devices.onewire import device as onewire_device
from devices.ps2 import device as ps2_device
from devices.uart import device as uart_device
from quartet.asm import assemble
from quartet.board import Board
from quartet.link import Link

HERE = Path(__file__).parent
MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
BUS = "uio0"
DATA4, DATA8 = bytes((0x12, 0x34, 0x56, 0x78)), bytes((0, 0xFF, 0x55, 0xAA, 1, 0x80, 0x7F, 0xFE))


def load(name, path):
    """A library of a neighbouring folder, which is not on the import path."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def paced(link):
    """The model's host port takes no time: spend that of the words on an 8 MHz SPI port, as the real chip does."""
    if not MODEL:
        return link

    def transfer(data):
        resume(delay)(len(data) * 1000)
        return link.transfer(data)
    return Link(transfer)


class Bench:
    """The chip on the bus, with a checker. The other nodes are added by the test."""

    def __init__(self, chip, role="commander", baud=19_200, check=True, **settings):
        self.chip, self.role, self.baud, self.settings = chip, role, baud, settings
        self.bit_ns = 1e9 / baud
        chip.pull(BUS, rise_ns=2_000)
        for number in range(4):                             # a driver of an earlier test may still be on
            chip.wire(BUS, number).release()
        self.checker = device.LinChecker(chip.wire(BUS), chip.report if check else Report(), baud=baud)
        chip.spawn(self.checker.run())                      # from before the load: it must not move the bus

    def responder(self, ppm=0, **options):
        one = device.LinResponder(self.chip.wire(BUS, 0), self.baud, Timebase(ppm=ppm), **options)
        one.idle()
        self.chip.spawn(one.run())
        return one

    def commander(self, ppm=0, **options):
        one = device.LinCommander(self.chip.wire(BUS, 0), self.baud, Timebase(ppm=ppm), **options)
        one.idle()
        return one

    async def load(self, board=None):
        board = board or Board()
        lib.add(board, pins=(BUS,), role=self.role, baud=self.baud, **self.settings)
        await self.chip.load(board)
        kind = lib.LinCommander if self.role == "commander" else lib.LinResponder
        args = {"thread": self.settings["threads"][0]} if "threads" in self.settings else {}
        self.port = await self.chip.host(lambda link: kind(link, **args))
        await delay(3 * self.bit_ns)

    async def host(self, method, *args):
        def call(link):
            self.port.link = paced(link)
            return getattr(self.port, method)(*args)
        return await self.chip.host(call)

    async def fails(self, error, method, *args):
        try:
            result = await self.host(method, *args)
        except error as caught:
            print(f"noticed: {type(caught).__name__}: {caught}", flush=True)
            return
        raise AssertionError(f"{method} did not notice: {result!r}")

    async def silence(self):
        """Only this tells the checker that the last frame is over."""
        await delay(140 * self.bit_ns)


@cocotb.test()
async def commander_publishes(dut):
    """Case 1, commander: header and response, both its own."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        node = bench.responder(listens={0x10: (2, True)})
        await bench.load()
        await bench.host("publish", 0x10, b"\x01\x02")
        await bench.silence()
        assert [(f.frame_id, bytes(f.data), f.checksum_ok) for f in node.received] == [(0x10, b"\x01\x02", True)]
        assert [f.frame_id for f in bench.checker.frames] == [0x10]
        chip.report.clean()


@cocotb.test()
async def commander_requests(dut):
    """Case 1, commander: the response comes from a responder."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        bench.responder(publishes={0x11: (DATA4, True)})
        await bench.load()
        assert await bench.host("request", 0x11, 4) == DATA4
        await bench.silence()
        chip.report.clean()


@cocotb.test()
async def responder_answers(dut):
    """Case 1, responder: the response to its identifier."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, role="responder")
        master = bench.commander()
        await bench.load()
        await bench.host("publish", 0x22, DATA4)
        frame = await master.request(0x22, 4)
        assert frame.checksum_ok and bytes(frame.data) == DATA4, frame
        assert await bench.host("count", 0x22) == 1
        await bench.silence()
        chip.report.clean()


@cocotb.test()
async def responder_takes(dut):
    """Case 1, responder: the data of another identifier."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, role="responder")
        master = bench.commander()
        await bench.load()
        await bench.host("subscribe", 0x23, 2)
        await master.publish(0x23, b"\xC0\xDE")
        await delay(3 * bench.bit_ns)
        assert await bench.host("received", 0x23) == b"\xC0\xDE"
        await bench.silence()
        chip.report.clean()


@cocotb.test(skip=model_only)
async def both_on_one_chip(dut):
    """Thread 0 is the commander and thread 2 a responder on the same wire."""
    async with Chip(dut, {BUS: 0, "uio2": 0}) as chip:
        bench = Bench(chip)
        board = Board()
        lib.add(board, pins=(BUS,))
        lib.add(board, pins=("uio2",), role="responder", threads=(2,), group=2)
        await chip.load(board)

        def talk(link):
            link = paced(link)
            node, master = lib.LinResponder(link, thread=2), lib.LinCommander(link)
            node.publish(0x3C, DATA8)
            node.subscribe(0x05, 1)
            answer = master.request(0x3C, 8)
            master.publish(0x05, b"Z")
            return answer, node.received(0x05)
        assert await chip.host(talk) == (DATA8, b"Z")
        await bench.silence()
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("baud", "peer_ppm", "chip_ppm"), [
    (1_000, 0, 0), (2_400, 15_000, -100), (19_200, 14_000, -100), (19_200, -14_000, 100), (20_000, 14_000, 100)]))
async def commander_limits(dut, baud, peer_ppm, chip_ppm):
    """Case 2: slowest and fastest rate of LIN, a responder 1.4 % off and a slow edge (the checker allows 2 % for
    both), 8 bytes, the chip at 100 ppm."""
    async with Chip(dut, {BUS: 0}, ppm=chip_ppm) as chip:
        bench = Bench(chip, baud=baud)
        bench.responder(publishes={0x31: (DATA8, True)}, inject=device.LinResponseInjection(clock_ppm=peer_ppm))
        await bench.load()
        assert await bench.host("request", 0x31, 8) == DATA8
        await bench.host("publish", 0x32, DATA8)
        await bench.silence()
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("baud", "peer_ppm", "chip_ppm"), [
    (1_000, 0, 0), (2_400, 5_000, -100), (19_200, 5_000, -100), (19_200, -5_000, 100), (20_000, -5_000, -100)]))
async def responder_limits(dut, baud, peer_ppm, chip_ppm):
    """The commander is allowed 0.5 %. The checker judges it too, so it stays inside that."""
    async with Chip(dut, {BUS: 0}, ppm=chip_ppm) as chip:
        bench = Bench(chip, role="responder", baud=baud, check=False)
        master = bench.commander(ppm=peer_ppm * 0.9, break_bits=13.1, delimiter_bits=1.0)
        await bench.load()
        await bench.host("publish", 0x2A, DATA8)
        await bench.host("subscribe", 0x2B, 8)
        frame = await master.request(0x2A, 8)
        assert frame.checksum_ok and bytes(frame.data) == DATA8, frame
        await delay(3 * bench.bit_ns)
        await master.publish(0x2B, DATA8, space_bits=0)
        await delay(3 * bench.bit_ns)
        assert await bench.host("received", 0x2B) == DATA8


@cocotb.test(skip=model_only)
async def fastest(dut):
    """Above the 20 kbit/s of the standard: raises the rate until a publish and a request fail."""
    best = 0
    for baud in (100_000, 200_000, 300_000, 400_000, 500_000, 750_000, 1_000_000):
        async with Chip(dut, {BUS: 0}) as chip:
            chip.pull(BUS)
            node = device.LinResponder(chip.wire(BUS, 0), baud, publishes={0x31: (DATA8, True)},
                                       listens={0x32: (8, True)})
            node.idle()
            chip.spawn(node.run())
            lib.add(board := Board(), pins=(BUS,), baud=baud)
            await chip.load(board)
            port = await chip.host(lambda link: lib.LinCommander(link, patience=10))

            def talk(link):
                port.link = paced(link)
                port.publish(0x32, DATA8)
                return port.request(0x31, 8)
            try:
                assert await chip.host(talk) == DATA8
                await delay(200_000)
                assert bytes(node.received[0].data) == DATA8 and node.received[0].checksum_ok
            except (AssertionError, IndexError, lib.LinError) as error:
                print(f"fails at {baud} baud: {type(error).__name__}: {error}"[:90], flush=True)
                break
            best = baud
    for role in ("commander", "responder"):
        program = lib.add(Board(), role=role)
        data = 9 + 9 if role == "commander" else 5 + lib.N_SLOTS * lib.SLOT_SIZE
        rate = f", fastest tried that passes {best} baud" if role == "commander" else ""
        print(f"resources {role}: 1 thread, 0 line units, 0 LUTs, {len(program.words)} program words, "
              f"{data} data words{rate}", flush=True)
    assert best >= 20_000


@cocotb.test(skip=model_only)
async def commander_bad_neighbour(dut):
    """Case 3: nobody answers, a bad response, a second sender and a short circuit. Then the next frame works."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, check=False)
        await bench.load()
        await bench.fails(lib.NoResponse, "request", 0x11, 4)
        node = bench.responder(publishes={0x11: (DATA4, True)})
        for fault in (dict(checksum_flip=0x10), dict(framing_error_byte=2), dict(omit_checksum=True)):
            node.inject = device.LinResponseInjection(**fault)
            await bench.fails(lib.BadResponse, "request", 0x11, 4)
            await bench.silence()
            node.inject = device.LinResponseInjection()
            assert await bench.host("request", 0x11, 4) == DATA4, fault

        other = chip.wire(BUS, 2)
        other.drive(0)
        await bench.fails(lib.BusError, "publish", 0x10, b"\x01")
        other.release()
        await bench.silence()
        assert await bench.host("request", 0x11, 4) == DATA4

        async def pull_down_later():
            await delay(50 * bench.bit_ns)                   # inside the data that is published
            other.drive(0)
            await delay(3 * bench.bit_ns)
            other.release()
        chip.spawn(pull_down_later())
        await bench.fails(lib.BusError, "publish", 0x10, DATA8)
        await bench.silence()
        assert await bench.host("request", 0x11, 4) == DATA4


@cocotb.test(skip=model_only)
async def responder_bad_neighbour(dut):
    """Case 3: bad headers and bad data of a commander, a clash, and a frame that stops half way."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, role="responder", check=False)
        master = bench.commander()
        await bench.load()
        await bench.host("publish", 0x22, DATA4)
        await bench.host("subscribe", 0x23, 2)

        async def good():
            await bench.silence()
            frame = await master.request(0x22, 4)
            assert frame.checksum_ok and bytes(frame.data) == DATA4, frame

        bad = device.LinHeaderInjection
        for header in (bad(pid_flip=0x40), bad(sync=0x54), bad(break_bits=9.5), bad(pid_framing_error=True)):
            frame = await master.request(0x22, 4, header=header)
            assert frame.no_response, (header, frame)
            await good()
        assert (await bench.host("status"))[0] > 4

        await master.publish(0x23, b"\x01\x02", response=device.LinResponseInjection(checksum_flip=1))
        await delay(3 * bench.bit_ns)
        await bench.fails(lib.BadResponse, "received", 0x23)
        await master.publish(0x23, b"\x01\x02", response=device.LinResponseInjection(framing_error_byte=0))
        await delay(3 * bench.bit_ns)
        await bench.fails(lib.BadResponse, "received", 0x23)
        await good()

        # A response that stops half way, and at once the next header: its break is seen all the same.
        await master.send_header(0x23)
        await master._send_byte(0x55, bench.bit_ns)
        frame = await master.request(0x22, 4)
        assert bytes(frame.data) == DATA4, frame
        assert await bench.host("received", 0x23) is None

        other = chip.wire(BUS, 2)

        async def pull_down_later():
            await delay(50 * bench.bit_ns)                   # inside our response
            other.drive(0)
            await delay(3 * bench.bit_ns)
            other.release()
        await bench.silence()
        chip.spawn(pull_down_later())
        frame = await master.request(0x22, 4)
        assert not frame.checksum_ok
        assert (await bench.host("status"))[2] == 1
        await good()


def add_noise(board):
    """Threads 1 to 3 use the bus in each instruction, in another group."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


async def edges_of_run(dut, noise, role):
    edges = []
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, role=role)
        board = Board()
        program = lib.add(board, pins=(BUS,), role=role)
        data = dict(board._threads[0, 0]["data"])
        if role == "commander":
            data.update({lib.GO: 1, lib.PID: lib.word(lib.protected_id(0x11)), lib.NRECV: 5, lib.WINDOW: 140})
        else:
            words = [lib.word(b) for b in DATA4 + bytes((lib.checksum(0x22, DATA4),))]
            slot = {lib.S_PID: lib.protected_id(0x22) << 7 | 0x8000, lib.S_CONTROL: 5 | lib.PUBLISH}
            slot.update({lib.S_WORDS + i: w for i, w in enumerate(words)})
            data.update({lib.SLOTS + k: v for k, v in slot.items()})
        board.drop_thread(0)
        board.thread(0, program, data=data, start=False)     # started by one write to RUN, which needs no bus
        if noise:
            add_noise(board)
        node = bench.responder(publishes={0x11: (DATA4, True)}) if role == "commander" else None
        master = bench.commander() if role == "responder" else None
        await chip.load(board)

        async def record():
            while True:
                await ValueChange(chip.wire(BUS).wire)
                edges.append(round(get_sim_time("ns") * 1000 - chip.start_ps))

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)
        await delay((3_000_000_000 - (get_sim_time("ns") * 1000 - chip.start_ps)) / 1000)
        chip.spawn(record())
        await chip.start(0)
        reader = chip.spawn(read_all_the_time()) if noise else None
        if master:
            await delay(5 * bench.bit_ns)
            frame = await master.request(0x22, 4)
            assert bytes(frame.data) == DATA4
        await delay(120 * bench.bit_ns)
        if reader:
            reader.cancel()
            await delay(10_000)
        if node:
            assert await chip.read(0, lib.GOT) == 5
        await bench.silence()
        chip.report.clean()
    return edges


@cocotb.test(skip=model_only)
@cocotb.parametrize(role=["commander", "responder"])
async def neighbours(dut, role):
    """Case 4: the bus moves in the same picosecond with and without busy neighbours and a busy host."""
    alone = await edges_of_run(dut, False, role)
    crowded = await edges_of_run(dut, True, role)
    assert len(alone) > 40 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test()
async def wrong_constant(dut):
    """Case 5: half a bit 1 % too long."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        board = Board()
        program = lib.add(board, pins=(BUS,))
        data = dict(board._threads[0, 0]["data"])
        data[lib.HALF] = round(data[lib.HALF] * 1.01)
        board.drop_thread(0)
        board.thread(0, program, data=data)
        await chip.load(board)
        port = await chip.host(lambda link: lib.LinCommander(link))
        await delay(3 * bench.bit_ns)

        def call(link):
            port.link = paced(link)
            port.publish(0x10, b"\x01")
        await chip.host(call)
        await bench.silence()
        assert any(v.rule == "LIN-MASTER-CLK" for v in chip.report.violations), chip.report.violations
        print("caught:", chip.report.violations[0].rule, chip.report.violations[0].text, flush=True)


@cocotb.test(skip=model_only)
async def elsewhere(dut):
    """No fixed place: thread 3, another group, another pin."""
    async with Chip(dut, {"uio7": 0}) as chip:
        chip.pull("uio7")
        node = device.LinResponder(chip.wire("uio7", 0), publishes={0x11: (DATA4, True)})
        node.idle()
        chip.spawn(node.run())
        chip.spawn(device.LinChecker(chip.wire("uio7"), chip.report).run())
        board = Board()
        lib.add(board, threads=(3,), group=3, pins=("uio7",))
        await chip.load(board)

        def talk(link):
            return lib.LinCommander(paced(link), thread=3).request(0x11, 4)
        assert await chip.host(talk) == DATA4
        await delay(140 * 1e9 / 19_200)
        chip.report.clean()


@cocotb.test(skip=model_only)
async def readme(dut):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        bench.responder(publishes={0x11: (DATA4, True)}, listens={0x10: (2, True)})
        printed = []
        await chip.host(lambda link: exec(code, {"link": paced(link), "print": printed.append}))
        assert printed == [DATA4], printed
        await bench.silence()
        chip.report.clean()


@cocotb.test(skip=model_only)
async def together(dut):
    """The other protocols of this library on the same chip, one thread each, in four groups, all at once."""
    uart = load("uart_library", HERE.parent / "uart/uart.py")
    onewire = load("onewire_library", HERE.parent / "onewire/onewire.py")
    ps2 = load("ps2_library", HERE.parent / "ps2/ps2.py")
    routes = {BUS: 0, "uio1": 1, "uio2": 2, "uio3": 3, "uo4": 4, "ui3": 5}
    async with Chip(dut, routes) as chip:
        for name in (BUS, "uio1", "uio2", "uio3", "ui3", "uo4"):
            chip.pull(name)
            for number in range(4):
                chip.wire(name, number).release()
        bench = Bench(chip)
        node = bench.responder(publishes={0x11: (DATA4, True)})
        thermometer = onewire_device.Ds18b20(chip.wire("uio1", 0), conversion_ns=2e6)
        keyboard = ps2_device.Ps2Device(chip.wire("uio2", 0), chip.wire("uio3", 0))
        keyboard.idle()
        config = uart_device.UartConfig(baud=1_000_000)
        peer = uart_device.UartTransmitter(chip.wire("ui3", 0), config)
        peer.idle()
        listener = uart_device.UartReceiver(chip.wire("uo4"), config)
        for checker in (onewire_device.OneWireChecker(chip.wire("uio1"), chip.report),
                        ps2_device.Ps2Checker(chip.wire("uio2"), chip.wire("uio3"), chip.report),
                        uart_device.UartChecker(chip.wire("uo4"), chip.report, config)):
            chip.spawn(checker.run())
        chip.spawn(thermometer.run())
        chip.spawn(keyboard.run())

        board = Board()
        uart.add(board, threads=(0,), group=0, pins=("uo4", "ui3"), baud=1_000_000)
        lib.add(board, threads=(1,), group=1, pins=(BUS,))
        onewire.add(board, threads=(2,), group=2, pins=("uio1",))
        ps2.add(board, threads=(3,), group=3, pins=("uio2", "uio3"))
        await chip.load(board)
        await delay(100_000)

        heard = chip.spawn(listener.receive_n(5, timeout_ns=2e8))
        keyboard.queue += [0x1C]
        sender = chip.spawn(peer.send_bytes(b"world"))

        def talk(link):
            link = paced(link)
            port = uart.Uart(link, thread=0)
            port.send(b"hello")
            return (lib.LinCommander(link, thread=1).request(0x11, 4),
                    onewire.OneWire(link, thread=2).temperature(),
                    ps2.Ps2Host(link, thread=3).receive(1),
                    bytes(r.data for r in port.receive(5)))
        answer, degrees, codes, text = await chip.host(talk)
        await sender
        assert (answer, degrees, text) == (DATA4, 25.0625, b"world"), (answer, degrees, text)
        assert [(c.data, c.ok) for c in codes] == [(0x1C, True)], codes
        assert bytes(f.data for f in await heard) == b"hello"
        await bench.silence()
        assert await chip.read(0, 0x607) == 0 and await chip.read(0, 0x608) == 0, "errors of threads or line units"
        chip.report.clean()
