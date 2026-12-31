"""Tests of PS/2 against the device models. The host computer's side is ps2.py, as with the real chip."""
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.task import resume
from cocotb.triggers import ValueChange

import ps2 as lib
from bench import Chip
from common import Report, delay
from devices.ps2 import device
from quartet.asm import assemble
from quartet.board import Board
from quartet.link import Link

HERE = Path(__file__).parent

MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
DATA, CLK = "uio0", "uio1"
CODES = [0x1C, 0xF0, 0x1C]                                  # press and release of A


def paced(link):
    """The model's host port takes no time: spend that of the words on an 8 MHz SPI port, as the real chip does."""
    if not MODEL:
        return link

    def transfer(data):
        resume(delay)(len(data) * 1000)
        return link.transfer(data)
    return Link(transfer)


class Bench:
    """The chip on the two wires, with a checker. The other end is added by the test."""

    def __init__(self, chip, role="host", check=True, rise_ns=0.0, **settings):
        self.chip, self.role, self.settings = chip, role, settings
        chip.pull(DATA, rise_ns=rise_ns)
        chip.pull(CLK, rise_ns=rise_ns)
        self.checker = device.Ps2Checker(chip.wire(DATA), chip.wire(CLK), chip.report if check else Report())
        chip.spawn(self.checker.run())                      # from before the load: it must not move the wires

    def keyboard(self, **behaviour):
        """The device model at the other end of a chip that is the host."""
        one = device.Ps2Device(self.chip.wire(DATA, 0), self.chip.wire(CLK, 0),
                               behaviour=device.Ps2DeviceBehaviour(**behaviour))
        one.idle()
        self.chip.spawn(one.run())
        return one

    def host_model(self, **behaviour):
        one = device.Ps2Host(self.chip.wire(DATA, 0), self.chip.wire(CLK, 0),
                             behaviour=device.Ps2HostBehaviour(**behaviour))
        one.idle()
        return one

    async def load(self, board=None, patience=30):
        board = board or Board()
        lib.add(board, pins=(DATA, CLK), role=self.role, **self.settings)
        await self.chip.load(board)
        kind = lib.Ps2Host if self.role == "host" else lib.Ps2Keyboard
        args = {"thread": self.settings["threads"][0]} if "threads" in self.settings else {}
        self.port = await self.chip.host(lambda link: kind(link, patience=patience, **args))
        await delay(100_000)

    async def host(self, method, *args, **kwargs):
        def call(link):
            self.port.link = paced(link)
            return getattr(self.port, method)(*args, **kwargs)
        return await self.chip.host(call)

    async def fails(self, method, *args):
        try:
            result = await self.host(method, *args)
        except lib.Ps2Error as caught:
            print(f"noticed: {caught}", flush=True)
            return str(caught)
        raise AssertionError(f"{method} did not notice: {result!r}")


def good(codes):
    return [lib.Code(c, True) for c in codes]


@cocotb.test()
async def host_of_a_keyboard(dut):
    """Case 1, role host: codes, the command for the lights and its answers."""
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip)
        keyboard = bench.keyboard()
        await bench.load()
        keyboard.queue += CODES
        assert await bench.host("receive", 3) == good(CODES)
        await bench.host("set_leds", caps=True)
        assert [f.data for f in keyboard.received] == [0xED, 0x04]
        assert all(f.parity_ok and f.stop_ok for f in keyboard.received)
        keyboard.queue += [0x32]
        assert await bench.host("receive", 1) == good([0x32])
        chip.report.clean()


@cocotb.test()
async def be_the_keyboard(dut):
    """Case 1, role keyboard: codes for the host, and the answers to its commands."""
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip, role="keyboard")
        host = bench.host_model()
        await bench.load()

        async def take(count):
            return [(await host.receive()).data for _ in range(count)]
        codes = chip.spawn(take(3))
        await bench.host("type", CODES)
        assert await codes == CODES
        for byte in (0xED, 0x04):
            await delay(100_000)
            assert await host.send(byte)
            assert await take(1) == [0xFA]
        await delay(200_000)
        assert await bench.host("commands") == good([0xED, 0x04])
        chip.report.clean()


@cocotb.test(skip=model_only)
async def both_on_one_chip(dut):
    """Thread 0 is the host and thread 2 the keyboard, on the same two wires: the chip talks to itself."""
    routes = {DATA: 0, CLK: 1, "uio2": 0, "uio3": 1}
    async with Chip(dut, routes) as chip:
        bench = Bench(chip)
        board = Board()
        lib.add(board, pins=(DATA, CLK))
        lib.add(board, pins=("uio2", "uio3"), role="keyboard", threads=(2,), group=1)
        await chip.load(board)
        host = await chip.host(lambda link: lib.Ps2Host(link))
        keyboard = await chip.host(lambda link: lib.Ps2Keyboard(link, thread=2))

        def talk(link):
            host.link = keyboard.link = paced(link)
            keyboard.type(CODES)
            codes = host.receive(3)
            host.set_leds(num=True)
            return codes, keyboard.commands()
        assert await chip.host(talk) == (good(CODES), good([0xED, 0x02]))
        chip.report.clean()


# Times of the keyboard: CLK low and high 30 to 50 us, DATA 5 to 25 us before CLK falls
@cocotb.test(skip=model_only)
@cocotb.parametrize((("low", "high", "setup", "rise_ns", "ppm"), [
    (30e3, 30e3, 5e3, 0, -100), (50e3, 50e3, 25e3, 0, 100), (30e3, 50e3, 25e3, 1_500, 100),
    (48e3, 30e3, 10e3, 1_500, -100), (180e3, 180e3, 25e3, 0, 0)]))
async def host_limits(dut, low, high, setup, rise_ns, ppm):
    """Case 2: both ends of the standard, a slow pull-up, and a keyboard four times slower than allowed."""
    async with Chip(dut, {DATA: 0, CLK: 1}, ppm=ppm) as chip:
        in_spec = low <= 50e3
        bench = Bench(chip, rise_ns=rise_ns, check=in_spec)
        keyboard = bench.keyboard(low_ns=low, high_ns=high, setup_ns=setup)
        await bench.load()
        keyboard.queue += CODES
        assert await bench.host("receive", 3) == good(CODES)
        await bench.host("set_leds", scroll=True, num=True, caps=True)
        assert [f.data for f in keyboard.received] == [0xED, 0x07]
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("inhibit", "change", "rise_ns", "ppm"), [
    (61e3, 1e3, 0, -100), (300e3, 25e3, 1_500, 100)]))
async def keyboard_limits(dut, inhibit, change, rise_ns, ppm):
    async with Chip(dut, {DATA: 0, CLK: 1}, ppm=ppm) as chip:
        bench = Bench(chip, role="keyboard", rise_ns=rise_ns)
        host = bench.host_model(inhibit_ns=inhibit, change_ns=change)
        await bench.load()
        frames = chip.spawn(host.receive(timeout_ns=10e6))
        await bench.host("type", [0x5A])
        assert (await frames).data == 0x5A
        for byte, reply in ((0x00, 0xFA), (0xFF, 0xFA), (0xEE, 0xEE), (0xFE, 0xEE)):
            await delay(100_000)
            assert await host.send(byte)
            assert (await host.receive()).data == reply
        chip.report.clean()


@cocotb.test(skip=model_only)
async def fastest(dut):
    """Raises the keyboard's clock until the host fails, to say what stops it."""
    best = 0
    for phase in (10e3, 6e3, 5e3):
        async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
            bench = Bench(chip, check=False)
            keyboard = bench.keyboard(low_ns=phase, high_ns=phase, setup_ns=phase / 2, sample_ns=phase / 2,
                                      gap_ns=200e3)
            await bench.load(patience=5)
            keyboard.queue += CODES
            try:
                assert await bench.host("receive", 3) == good(CODES)
                await bench.host("set_leds", caps=True)
                assert [f.data for f in keyboard.received] == [0xED, 0x04]
            except (AssertionError, lib.Ps2Error) as error:
                print(f"fails with {phase / 1000} us phases: {str(error)[:60]}", flush=True)
                break
            best = 1e6 / (2 * phase)
    for role in ("host", "keyboard"):
        program = lib.add(Board(), role=role)
        words = len(program.words)
        data = 11 + lib.SIZE if role == "host" else 20 + 2 * lib.SIZE
        rate = f"fastest {best:.0f} kHz clock" if role == "host" else "the clock is its own, 12.5 kHz"
        print(f"resources {role}: 1 thread, 0 line units, 0 LUTs, {words} program words, {data} data words, {rate}",
              flush=True)
    assert best >= 16.7


async def glitches(wire, count, every_ns):
    for _ in range(count):
        await delay(every_ns)
        wire.drive(0)
        await delay(500)
        wire.release()


@cocotb.test(skip=model_only)
async def host_bad_neighbour(dut):
    """Case 3: bad frames, glitches, a second party that holds CLK, no keyboard and a keyboard that does not ACK."""
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip, check=False)
        await bench.load()
        assert "no clock" in await bench.fails("send", 0xFF)
        keyboard = bench.keyboard()
        other = chip.wire(CLK, 2)
        for fault in ("parity_flip", "stop_bit", "start_bit"):
            setattr(keyboard.behaviour, fault, 0 if fault == "stop_bit" else 1)
            keyboard.queue += [0x21]
            code, = await bench.host("receive", 1)
            assert not code.ok, (fault, code)
            setattr(keyboard.behaviour, fault, 1 if fault == "stop_bit" else 0)
            await delay(1_000_000)
            keyboard.queue += [0x22]
            assert await bench.host("receive", 1) == good([0x22]), fault

        await chip.spawn(glitches(other, 5, 100_000))        # on an idle bus
        noise = chip.spawn(glitches(other, 8, 97_000))
        keyboard.queue += [0x23]
        await noise                                          # inside the frame: it may come back more than once
        await delay(3_000_000)
        codes = await bench.host("receive")
        assert lib.Code(0x23, True) in codes and all(c == lib.Code(0x23, True) or not c.ok for c in codes), codes
        print("after pulses inside a frame:", codes, flush=True)

        async def hold():
            await delay(400_000)                            # in the middle of the frame
            other.drive(0)
            await delay(600_000)
            other.release()
        chip.spawn(hold())
        keyboard.queue += [0x24]
        assert await bench.host("receive", 2) == [lib.Code(None, False), lib.Code(0x24, True)]

        keyboard.behaviour.acknowledge = False
        assert "acknowledge" in await bench.fails("send", 0xF4)
        keyboard.behaviour.acknowledge = True
        await delay(2_000_000)
        await bench.host("receive")
        await bench.host("set_leds")
        assert [f.data for f in keyboard.received[-2:]] == [0xED, 0x00]


@cocotb.test(skip=model_only)
async def host_full_ring(dut):
    """Case 3: nobody reads. The host holds CLK and the keyboard keeps the rest; nothing is lost."""
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip)
        keyboard = bench.keyboard()
        await bench.load()
        codes = list(range(1, 71))
        keyboard.queue += codes
        await delay(80_000_000)
        assert len(keyboard.queue) == 70 - lib.SIZE and not chip.wire(CLK).read()
        assert await bench.host("receive", 70) == good(codes)
        chip.report.clean()


@cocotb.test(skip=model_only)
async def keyboard_bad_neighbour(dut):
    """Case 3, role keyboard: bad bytes of the host, and a host that stops a frame half way."""
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip, role="keyboard", check=False)
        host = bench.host_model()
        await bench.load()
        for fault in ("parity_flip", "stop_bit"):
            setattr(host.behaviour, fault, 0 if fault == "stop_bit" else 1)
            assert await host.send(0xF4)
            assert (await host.receive()).data == 0xFE, fault
            setattr(host.behaviour, fault, 1 if fault == "stop_bit" else 0)
            await delay(200_000)
        assert await host.send(0xF4)
        assert (await host.receive()).data == 0xFA
        assert [c.ok for c in await bench.host("commands")] == [False, False, True]

        await delay(200_000)
        await bench.host("type", [0x42])
        await delay(300_000)                                 # some clocks of the frame have passed
        await host.inhibit(500_000)
        assert (await host.receive()).data == 0x42           # sent again, whole
        await delay(200_000)
        await bench.host("flush")


def add_noise(board):
    """Threads 1 to 3 use the bus in each instruction, in another group."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


async def edges_of_run(dut, noise, role):
    edges = []
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip, role=role)
        board = Board()
        program = lib.add(board, pins=(DATA, CLK), role=role)
        data = dict(board._threads[0, 0]["data"])
        if role == "host":
            data.update({lib.SEND: 1, lib.COMMAND: lib.command_word(0xED)})
        else:
            data.update({lib.TX_HEAD: 2, lib.TX_RING: lib.key_frame(0x1C), lib.TX_RING + 1: lib.key_frame(0xF0)})
        board.drop_thread(0)
        board.thread(0, program, data=data, start=False)     # started by one write to RUN, which needs no bus
        if noise:
            add_noise(board)
        keyboard = bench.keyboard() if role == "host" else None
        host = bench.host_model() if role == "keyboard" else None
        await chip.load(board)

        async def record(name):
            wire = chip.wire(name)
            while True:
                await ValueChange(wire.wire)
                edges.append((name, round(get_sim_time("ns") * 1000 - chip.start_ps)))

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)
        await delay((3_000_000_000 - (get_sim_time("ns") * 1000 - chip.start_ps)) / 1000)
        chip.spawn(record(DATA))
        chip.spawn(record(CLK))

        async def listen():
            return [(await host.receive()).data for _ in range(2)]
        if keyboard:
            keyboard.queue += CODES
        else:
            heard = chip.spawn(listen())
        await chip.start(0)
        reader = chip.spawn(read_all_the_time()) if noise else None
        await delay(8_000_000)
        if reader:
            reader.cancel()
            await delay(10_000)
        if keyboard:
            assert [f.data for f in keyboard.received] == [0xED]
        else:
            assert await heard == [0x1C, 0xF0]
        chip.report.clean()
    return edges


@cocotb.test(skip=model_only)
@cocotb.parametrize(role=["host", "keyboard"])
async def neighbours(dut, role):
    """Case 4: the wires move in the same picosecond with and without busy neighbours and a busy host."""
    alone = await edges_of_run(dut, False, role)
    crowded = await edges_of_run(dut, True, role)
    assert len(alone) > 40 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test()
async def wrong_constant(dut):
    """Case 5: a request of 40 us instead of 120 is too short."""
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip, times={lib.INHIBIT: 40})
        bench.keyboard()
        await bench.load()
        try:
            await bench.host("send", 0xF4)
        except lib.Ps2Error as error:
            print(f"noticed: {error}", flush=True)
        await delay(1_000_000)
        assert any(v.rule == "PS2-INHIBIT" for v in chip.report.violations), chip.report.violations
        print("caught:", chip.report.violations[0].rule, chip.report.violations[0].text, flush=True)


@cocotb.test(skip=model_only)
async def readme(dut):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, {DATA: 0, CLK: 1}) as chip:
        bench = Bench(chip)
        keyboard = bench.keyboard()

        async def press_after_the_lights():
            while len(keyboard.received) < 2:
                await delay(100_000)
            keyboard.queue += CODES
        chip.spawn(press_after_the_lights())
        printed = []
        await chip.host(lambda link: exec(code, {"link": paced(link), "print": lambda *a: printed.append(a)}))
        assert printed == [(c, True) for c in CODES], printed
        chip.report.clean()
