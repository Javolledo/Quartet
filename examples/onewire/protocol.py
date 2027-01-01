"""Tests of the 1-Wire controller against the device models. The host side is onewire.py, as with the real chip."""
import os
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange

import onewire as lib
from bench import Chip
from common import Report, delay
from devices.onewire import device
from quartet.asm import assemble
from quartet.board import Board
from quartet.fabric import compile_file

HERE = Path(__file__).parent

MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
BUS = "uio0"
ROW = bytes((0x11, 0x22, 0x33, 0x44, 0x55, 0xAA, 0x00, 0xFF))


class Bench:
    """One chip with the controller, devices on its bus and a checker."""

    def __init__(self, chip, devices=(), check=True, rise_ns=0.0, **settings):
        self.chip, self.settings = chip, settings
        chip.pull(BUS, rise_ns=rise_ns)
        self.tasks = []
        for number, one in enumerate(devices):
            self.add_device(one, number)
        self.checker = device.OneWireChecker(chip.wire(BUS), chip.report if check else Report(),
                                             devices=max(len(devices), 1))
        chip.spawn(self.checker.run())             # from before the load: it must not move the bus
        self.wire = chip.wire(BUS, 3)              # for faults

    def device(self, kind, number=0, **options):
        return kind(self.chip.wire(BUS, number), **options)

    def add_device(self, one, number=0):
        return self.chip.spawn(one.run())

    async def load(self, board=None):
        board = board or Board()
        lib.add(board, pins=(BUS,), **self.settings)
        await self.chip.load(board)
        args = {}
        if "threads" in self.settings:
            args["thread"] = self.settings["threads"][0]
        self.bus = await self.chip.host(lambda link: lib.OneWire(link, patience=30, **args))

    async def host(self, method, *args, **kwargs):
        return await self.chip.host(lambda _: getattr(self.bus, method)(*args, **kwargs))

    async def fails(self, error, method, *args, **kwargs):
        try:
            result = await self.host(method, *args, **kwargs)
        except error as caught:
            print(f"noticed: {type(caught).__name__}: {caught}", flush=True)
            return
        raise AssertionError(f"{method} did not notice: {result!r}")


@cocotb.test()
async def read_rom(dut):
    """Case 1: reset, presence and ROM read at standard speed."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        thermometer = bench.device(device.Ds18b20)
        bench.add_device(thermometer)
        await bench.load()
        assert await bench.host("read_rom") == thermometer.rom
        chip.report.clean()


@cocotb.test()
async def one_temperature(dut):
    """Case 1: conversion and scratchpad of a single DS18B20. Short enough for the RTL."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        bench.add_device(bench.device(device.Ds18b20, celsius=-10.125, conversion_ns=5e5))
        await bench.load()
        assert await bench.host("temperature") == -10.125
        chip.report.clean()


@cocotb.test(skip=model_only)
async def temperature(dut):
    """Case 1: two devices on one bus, match ROM, temperature and scratchpad with their CRC."""
    async with Chip(dut, {BUS: 0}) as chip:
        chip.pull(BUS)
        thermometer = device.Ds18b20(chip.wire(BUS, 0), celsius=-10.125, conversion_ns=3e6)
        memory = device.Ds2431(chip.wire(BUS, 1))
        bench = Bench(chip)
        bench.checker.devices = 2
        bench.add_device(thermometer)
        bench.add_device(memory)
        await bench.load()
        assert await bench.host("temperature", thermometer.rom) == -10.125
        await bench.host("write_scratchpad", 0x20, ROW, memory.rom)
        assert await bench.host("read_scratchpad", memory.rom) == (0x20, ROW)
        thermometer.celsius = 85.5
        assert await bench.host("temperature", thermometer.rom) == 85.5
        chip.report.clean()
        messages = bench.checker.messages
        assert [m.command for m in messages] == [0x44, 0xBE, 0x0F, 0xAA, 0x44, 0xBE]
        assert all(m.presence and m.rom_command == 0x55 for m in messages)


@cocotb.test()
async def overdrive(dut):
    """Case 1: the memory of a DS2431 at overdrive speed, and back to standard."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        memory = bench.device(device.Ds2431)
        bench.add_device(memory)
        await bench.load()
        await bench.host("overdrive")
        await bench.host("write_scratchpad", 0x08, ROW)
        assert await bench.host("read_scratchpad") == (0x08, ROW)
        chip.report.clean()
        assert [m.overdrive for m in bench.checker.messages] == [False, True, True]
        assert memory.overdrive
        if MODEL:
            assert await bench.host("standard") and not memory.overdrive
            assert await bench.host("read_rom") == memory.rom
            chip.report.clean()


# presence_high, presence_low, sample, hold_zero: the fastest and the slowest device of the data sheets
EARLY = device.DeviceTiming(15e3, 60e3, 15e3, 15.1e3)
LATE = device.DeviceTiming(60e3, 240e3, 60e3, 60e3)
FAST_EARLY = device.DeviceTiming(2e3, 8e3, 2e3, 2.05e3)
FAST_LATE = device.DeviceTiming(6e3, 24e3, 6e3, 6e3)


@cocotb.test(skip=model_only)
@cocotb.parametrize((("corner", "rise_ns", "ppm"), [
    ("early", 0, -100), ("early", 0, 100), ("late", 0, -100), ("late", 0, 100), ("early", 5_000, 100)]))
async def standard_limits(dut, corner, rise_ns, ppm):
    """Case 2: the extremes of the devices, a slow pull-up, the chip at 100 ppm."""
    async with Chip(dut, {BUS: 0}, ppm=ppm) as chip:
        bench = Bench(chip, rise_ns=rise_ns)
        thermometer = bench.device(device.Ds18b20, standard=EARLY if corner == "early" else LATE,
                                   conversion_ns=1e6, celsius=23.5)
        bench.add_device(thermometer)
        await bench.load()
        assert await bench.host("temperature") == 23.5
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("corner", "rise_ns", "ppm"), [
    ("early", 0, -100), ("early", 0, 100), ("late", 0, -100), ("late", 0, 100), ("early", 500, 100)]))
async def overdrive_limits(dut, corner, rise_ns, ppm):
    async with Chip(dut, {BUS: 0}, ppm=ppm) as chip:
        bench = Bench(chip, rise_ns=rise_ns)
        memory = bench.device(device.Ds2431, overdrive=FAST_EARLY if corner == "early" else FAST_LATE)
        bench.add_device(memory)
        await bench.load()
        await bench.host("overdrive")
        await bench.host("write_scratchpad", 0, ROW)
        assert await bench.host("read_scratchpad") == (0, ROW)
        chip.report.clean()


@cocotb.test(skip=model_only)
async def fastest(dut):
    """Overdrive is the fastest speed of the standard. Measured here: bytes per second of one long transaction."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        memory = bench.device(device.Ds2431)
        bench.add_device(memory)
        await bench.load()
        await bench.host("overdrive")
        falls = []

        async def record():
            while True:
                await chip.wire(BUS).falling()
                falls.append(get_sim_time("ns"))
        task = chip.spawn(record())
        await bench.host("exchange", bytes((0xCC,)), 100, reset=True)
        task.cancel()
        slots = falls[2:]                               # without the reset and the presence pulses
        rate = (len(slots) - 1) / (slots[-1] - slots[0]) * 1e6 / 8
        print("resources: 1 thread, 1 line unit, %d LUTs, %d program words, %d data words" % sizes()
              + f" ({lib.MAX_BYTES} of them the buffer), fastest {rate:.2f} kbyte/s (overdrive)", flush=True)
        chip.report.clean()
        for claim in ("%d kbit/s" % round(8 * rate), "%d kbyte/s" % round(rate)):
            assert claim in readme_text(), claim


def sizes():
    """(LUTs, program words, data words)"""
    luts = int(compile_file(HERE / "onewire.v").report.split("/")[0])
    return luts, len(lib.add(Board()).words), 15 + lib.MAX_BYTES


def readme_text():
    return " ".join((HERE / "README.md").read_text().split())


@cocotb.test(skip=model_only)
async def readme_numbers(dut):
    """The sizes that README.md states. Rise times and device timing are the two limits tests, the rate is fastest."""
    text = readme_text()
    claim = "%d LUTs, %d program words, %d data words." % sizes()
    assert claim in text, claim


@cocotb.test(skip=model_only)
@cocotb.parametrize(speed=["standard", "overdrive"])
async def write_memory(dut, speed):
    """A row through the scratchpad into the memory of a DS2431, and back with Read Memory."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        memory = bench.device(device.Ds2431)
        bench.add_device(memory)
        await bench.load()
        if speed == "overdrive":
            await bench.host("overdrive")
        falls = []

        async def record():
            while True:
                await chip.wire(BUS).falling()
                falls.append(get_sim_time("ns"))
        task = chip.spawn(record())
        await bench.host("write_row", 0x20, ROW)
        task.cancel()
        assert max(b - a for a, b in zip(falls, falls[1:])) >= 1e6 * lib.PROGRAM_MS     # the bus rests
        assert memory.memory[0x20:0x28] == ROW
        assert await bench.host("read_memory", 0x20, 8) == ROW
        # the whole memory only at overdrive: 128 bytes take 80 ms at standard speed
        start, count = (0, 128) if speed == "overdrive" else (0x18, 16)
        assert await bench.host("read_memory", start, count) == bytes(memory.memory[start:start + count])
        chip.report.clean()


@cocotb.test()
async def one_row(dut):
    """Case 1: a row copied into the memory of a DS2431 and read back. Short enough for the RTL: overdrive, and there
    a device and a host that take 1 ms to write instead of 10, which would be minutes of simulation."""
    usual = lib.PROGRAM_MS
    lib.PROGRAM_MS = usual if MODEL else 1
    try:
        async with Chip(dut, {BUS: 0}) as chip:
            bench = Bench(chip)
            memory = bench.device(device.Ds2431, program_ns=1e6 * lib.PROGRAM_MS)
            bench.add_device(memory)
            await bench.load()
            await bench.host("overdrive")
            await bench.host("write_row", 0x20, ROW)
            assert await bench.host("read_memory", 0x20, 8) == ROW == memory.memory[0x20:0x28]
            chip.report.clean()
    finally:
        lib.PROGRAM_MS = usual


@cocotb.test(skip=model_only)
async def copy_refused(dut):
    """Case 3: a wrong authorisation byte is told to the host, nothing is written, and the next row works."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        memory = bench.device(device.Ds2431)
        bench.add_device(memory)
        await bench.load()
        await bench.host("overdrive")
        await bench.host("write_scratchpad", 0x10, ROW)
        for wrong in (dict(address=0x18), dict(address=0x10, es=6), dict(address=0x0110)):
            await bench.fails(lib.OneWireError, "copy_scratchpad", **wrong)
        assert memory.memory == b"\xff" * 128
        await bench.host("write_row", 0x10, ROW)
        assert await bench.host("read_memory", 0x10, 8) == ROW
        chip.report.clean()


@cocotb.test(skip=model_only)
async def bad_neighbour(dut):
    """Case 3: nobody there, wrong CRC, a shorted bus and a second master. Then the next transfer works."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, check=False)
        await bench.load()
        await bench.fails(lib.NoPresence, "read_rom")
        assert await bench.host("reset") is False
        thermometer = bench.device(device.Ds18b20, crc_flip=1, conversion_ns=1e6)
        bench.add_device(thermometer)
        await delay(100_000)
        await bench.fails(lib.CrcError, "temperature")
        thermometer.crc_flip = 0
        assert await bench.host("temperature") == 25.0625

        bench.wire.drive(0)                             # shorted to ground
        await bench.fails(lib.BusError, "read_rom")
        bench.wire.release()
        await delay(1_000_000)
        assert await bench.host("read_rom") == thermometer.rom

        async def pull_down_later():
            await delay(1_500_000)                      # after the reset, inside the bytes that are sent
            bench.wire.drive(0)
            await delay(150_000)
            bench.wire.release()
        chip.spawn(pull_down_later())
        await bench.fails(lib.BusError, "command", bytes(12), rom=thermometer.rom)
        await delay(1_000_000)
        assert await bench.host("temperature", thermometer.rom) == 25.0625


@cocotb.test(skip=model_only)
async def bad_memory(dut):
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, check=False)
        memory = bench.device(device.Ds2431, crc_flip=4)
        bench.add_device(memory)
        await bench.load()
        await bench.host("overdrive")
        await bench.fails(lib.CrcError, "write_scratchpad", 0, ROW)
        await bench.fails(lib.CrcError, "read_scratchpad")
        memory.crc_flip = 0
        await bench.host("write_scratchpad", 0, ROW)
        assert await bench.host("read_scratchpad") == (0, ROW)


def add_noise(board):
    """Threads 1 to 3 use the bus in each instruction, in another group."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


async def edges_of_run(dut, noise):
    edges = []
    # A standard reset, the command for overdrive at standard speed, then a row written and its CRC at overdrive.
    message = bytes((lib.OVERDRIVE_SKIP, lib.WRITE_SCRATCHPAD, 0, 0)) + ROW + b"\xff\xff"
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        memory = bench.device(device.Ds2431)
        bench.add_device(memory)
        board = Board()
        program = lib.add(board, pins=(BUS,))
        data = {lib.GO: 1, lib.DONE: 0, lib.FLAGS: lib.RESET, lib.COUNT: len(message), lib.FAST_FROM: 1}
        data.update({lib.BUFFER + i: byte for i, byte in enumerate(message)})
        board.drop_thread(0)
        board.thread(0, program, data={**dict(program.data), **_clocks(), **data}, start=False)
        if noise:
            add_noise(board)
        await chip.load(board)

        async def record():
            while True:
                await ValueChange(bench.wire.wire)
                edges.append(round(get_sim_time("ns") * 1000 - chip.start_ps))

        async def read_all_the_time():
            while True:
                await chip.read(0, 0x300, 16)
        await delay((3_000_000_000 - (get_sim_time("ns") * 1000 - chip.start_ps)) / 1000)
        chip.spawn(record())
        await chip.start(0)
        reader = chip.spawn(read_all_the_time()) if noise else None
        await delay(4_000_000)
        if reader:
            reader.cancel()
            await delay(10_000)
        assert await chip.read(0, lib.DONE) == 1
        assert bytes(await chip.read(0, lib.BUFFER + 12, 2)) == lib.crc16(message[1:12])
        chip.report.clean()
    return edges


def _clocks():
    """The times that add() writes, which the board keeps only in the thread that this test replaces."""
    values = [round(t * 60) for t in lib.MICROSECONDS]
    return {**{lib.TIMES + i: v for i, v in enumerate(values)}, lib.SETTLE: round(lib.SETTLE_US * 60)}


@cocotb.test(skip=model_only)
async def neighbours(dut):
    """Case 4: the bus moves in the same picosecond with and without busy neighbours and a busy host."""
    alone = await edges_of_run(dut, False)
    crowded = await edges_of_run(dut, True)
    assert len(alone) > 100 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test()
async def wrong_constant(dut):
    """Case 5: a unit of 5 us instead of 7 makes the low time of a 0 too short."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip, microseconds=(5.0, 4.0) + lib.MICROSECONDS[2:])
        bench.add_device(bench.device(device.Ds18b20))
        await bench.load()
        await bench.host("exchange", b"\x33", reset=True)
        assert any(v.rule == "OW-WRITE-LOW" for v in chip.report.violations), chip.report.violations
        print("caught:", chip.report.violations[0].rule, chip.report.violations[0].text, flush=True)


@cocotb.test(skip=model_only)
async def elsewhere(dut):
    """No fixed place: thread 1 with the other line unit, another group, another pin."""
    async with Chip(dut, {"uio6": 0}) as chip:
        chip.pull("uio6")
        thermometer = device.Ds18b20(chip.wire("uio6", 0))
        chip.spawn(thermometer.run())
        chip.spawn(device.OneWireChecker(chip.wire("uio6"), chip.report).run())
        board = Board()
        lib.add(board, threads=(1,), unit=1, group=2, pins=("uio6",))
        await chip.load(board)
        rom = await chip.host(lambda link: lib.OneWire(link, thread=1).read_rom())
        assert rom == thermometer.rom
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(kind=["Ds18b20", "Ds2431"])
async def readme(dut, kind):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, {BUS: 0}) as chip:
        chip.pull(BUS)
        options = {"conversion_ns": 1e6} if kind == "Ds18b20" else {}
        part = getattr(device, kind)(chip.wire(BUS, 0), **options)
        chip.spawn(part.run())
        chip.spawn(device.OneWireChecker(chip.wire(BUS), chip.report).run())
        printed = []
        await chip.host(lambda link: exec(code, {"link": link, "print": printed.append}))
        assert printed == [25.0625 if kind == "Ds18b20" else b"8 bytes!"], printed
        chip.report.clean()


class UndefinedBits(device.Ds18b20):
    """Sends ones in the bits of the temperature that the data sheet leaves undefined below the resolution."""

    async def send(self, data):
        if len(data) == 9:
            undefined = (1 << 3 - (data[4] >> 5 & 3)) - 1
            data = bytes((data[0] | undefined,)) + data[1:8]
            data += bytes((device.crc8(data),))
        await super().send(data)


@cocotb.test(skip=model_only)
@cocotb.parametrize(bits=[9, 10, 11, 12])
async def resolution(dut, bits):
    """DS18B20, Fig. 2: with less than 12 bits the low bits of the register are undefined."""
    async with Chip(dut, {BUS: 0}) as chip:
        bench = Bench(chip)
        thermometer = bench.device(UndefinedBits, celsius=-10.5, conversion_ns=5e5)
        thermometer.settings = bytes((75, 70, (bits - 9) << 5 | 0x1F))
        bench.add_device(thermometer)
        await bench.load()
        assert await bench.host("temperature") == -10.5
        chip.report.clean()


@cocotb.test(skip=model_only)
async def overdrive_recovery(dut):
    """DS2431, tREC: the bus is high for 2 us between two slots, with a fast chip clock and a slow pull-up."""
    async with Chip(dut, {BUS: 0}, ppm=100) as chip:
        bench = Bench(chip, rise_ns=500)
        memory = bench.device(device.Ds2431)
        bench.add_device(memory)
        await bench.load()
        await bench.host("overdrive")
        highs = []

        async def measure():
            line = chip.wire(BUS)
            await line.falling()                             # the reset pulse of the command
            for _ in range(3):
                await line.rising()                          # its end, and the presence pulse
                await line.falling()
            while True:
                await line.wait_level(1)
                since = get_sim_time("ps")
                await line.falling()
                highs.append(get_sim_time("ps") - since)
        task = chip.spawn(measure())
        await bench.host("read_memory", 0, 2)
        task.cancel()
        assert len(highs) > 40 and min(highs) >= 2_000_000, (len(highs), min(highs))
