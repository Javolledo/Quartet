"""The models against each other, and one mistake on purpose for each rule of the checker."""
from dataclasses import replace

import cocotb

from common import Report, Timebase, delay, pin, set_wire, settle
from device import (
    CONVERT,
    COPY_SCRATCHPAD,
    MEMORY_COPY,
    MEMORY_READ,
    MEMORY_WRITE,
    OVERDRIVE_TIMING,
    READ_MEMORY,
    READ_POWER,
    READ_SCRATCHPAD,
    RECALL,
    WRITE_SCRATCHPAD,
    ControllerTiming,
    DeviceTiming,
    Ds18b20,
    Ds2431,
    OneWireChecker,
    OneWireController,
    crc8,
    crc16,
    make_rom,
)


async def start(dut, *devices, rise_ns=0, controller=None, **checker):
    await settle()
    set_wire(dut, 0, rise_ns=rise_ns)
    for device in range(4):
        pin(dut, 0, device).release()
    await delay(500e3)
    report = Report()
    listener = OneWireChecker(pin(dut, 0), report, devices=len(devices), **checker)
    tasks = [cocotb.start_soon(job.run()) for job in (listener, *devices)]
    await delay(1)
    return OneWireController(pin(dut, 0, 0), **(controller or {})), listener, report, tasks


async def stop(tasks):
    await delay(500e3)
    for task in tasks:
        task.cancel()
    await delay(1)


@cocotb.test()
async def numbers_of_the_data_sheets(dut):
    """Check values of the two polynomials in the CRC catalogue for the text 123456789."""
    assert crc8(b"123456789") == 0xA1
    assert crc16(b"123456789") == (0xBB3D ^ 0xFFFF).to_bytes(2, "little")
    assert crc8(make_rom(0x28, 0x123456)) == 0


@cocotb.test()
async def thermometer_at_the_limits_of_its_timing(dut):
    fast, slow = DeviceTiming(15.2e3, 60.5e3, 15.2e3, 15.2e3), DeviceTiming(59.5e3, 238e3, 59.5e3, 59.5e3)
    for timing, ppm, celsius, configuration in ((fast, 5000, 25.0625, 0x7F), (slow, -5000, -10.125, 0x5F)):
        sensor = Ds18b20(pin(dut, 0, 1), celsius=celsius, standard=timing, timebase=Timebase(-ppm / 5, 50, seed=2),
                         conversion_ns=6e6)
        controller, checker, report, tasks = await start(dut, sensor, rise_ns=100,
                                                         controller=dict(timebase=Timebase(ppm, 50)))
        rom = await controller.read_rom()
        assert rom == sensor.rom
        await controller.select(rom)
        await controller.write([WRITE_SCRATCHPAD, 40, 0xF6, configuration])
        await controller.select()
        await controller.write([CONVERT])
        assert await controller.read_bit() == 0
        await controller.select()
        await controller.write([READ_SCRATCHPAD])
        assert (await controller.read(2)) == b"\x50\x05", "85 degrees until the conversion ends"
        await delay(6e6)
        await controller.select(rom)
        await controller.write([READ_SCRATCHPAD])
        data = await controller.read(9)
        assert crc8(data) == 0 and data[2:5] == bytes([40, 0xF6, configuration])
        assert int.from_bytes(data[:2], "little", signed=True) / 16 == celsius
        await stop(tasks)
        report.clean()
        assert checker.messages[-1].data == data


@cocotb.test()
async def status_after_a_command(dut):
    """Any number of read slots after Convert, Copy, Recall and Read Power, and more bytes than there are."""
    sensor = Ds18b20(pin(dut, 0, 1))
    controller, _, report, tasks = await start(dut, sensor)
    await controller.select()
    await controller.write([WRITE_SCRATCHPAD, 1, 2, 0x00])
    assert sensor.settings == bytes([1, 2, 0x1F]), "the other bits of the configuration cannot be written"
    for command, busy_ns in ((COPY_SCRATCHPAD, 10e6), (RECALL, 0), (CONVERT, 93.75e6), (READ_POWER, 0)):
        await controller.select()
        await controller.write([command])
        assert await controller.read_bit() == (0 if busy_ns else 1)
        await delay(busy_ns)
        assert await controller.read(2) == b"\xff\xff"
    await controller.select()
    await controller.write([READ_SCRATCHPAD])
    assert (await controller.read(11))[9:] == b"\xff\xff"
    await stop(tasks)
    report.clean()


@cocotb.test()
async def search_with_three_devices(dut):
    """The first presence pulse as early and the last one as late as they may be."""
    sensors = [Ds18b20(pin(dut, 0, i + 1), serial=serial, celsius=celsius, conversion_ns=1e6, standard=timing)
               for i, (serial, celsius, timing) in enumerate((
                   (1, 72, DeviceTiming(15.5e3, 60.5e3)), (5, 80, DeviceTiming(59.5e3, 239e3)), (3, 5, DeviceTiming())))]
    controller, _, report, tasks = await start(dut, *sensors, rise_ns=100)
    assert sorted(await controller.search()) == sorted(sensor.rom for sensor in sensors)
    assert await controller.search(alarm=True) == []
    await controller.select()
    await controller.write([CONVERT])
    await delay(1e6)
    assert sorted(await controller.search(alarm=True)) == sorted(sensor.rom for sensor in sensors[1:])
    await stop(tasks)
    report.clean()


@cocotb.test()
async def overdrive(dut):
    row = bytes(range(0x11, 0x19))
    for timing, ppm in ((DeviceTiming(2.1e3, 8.1e3, 2.1e3, 2.05e3), 5000), (DeviceTiming(5.9e3, 23.8e3, 5.9e3, 5.9e3), -5000)):
        memory = Ds2431(pin(dut, 0, 1), overdrive=timing)
        other = Ds2431(pin(dut, 0, 2), serial=7, overdrive=timing)
        controller, _, report, tasks = await start(dut, memory, other, controller=dict(timebase=Timebase(ppm, 5)))
        await controller.select(memory.rom, overdrive=True)
        await controller.write([MEMORY_WRITE, 0x08, 0x00, *row])
        assert await controller.read(2) == crc16([MEMORY_WRITE, 0x08, 0x00, *row])
        assert memory.overdrive and not other.overdrive
        await controller.select()
        await controller.write([MEMORY_READ])
        data = await controller.read(13)
        assert data[:3] == b"\x08\x00\x07" and data[3:11] == row and data[11:] == crc16(bytes([MEMORY_READ]) + data[:11])
        await controller.select(memory.rom)
        await controller.write([MEMORY_WRITE, 0x0E, 0x00, 0xAB, 0xCD])
        assert await controller.read(2) == crc16([MEMORY_WRITE, 0x0E, 0x00, 0xAB, 0xCD])
        assert await controller.reset(overdrive=False) and not memory.overdrive
        await stop(tasks)
        report.clean()


@cocotb.test()
async def ds2431_copy_and_read_memory(dut):
    """Copy Scratchpad checks authorization, stays busy for program_ns, then answers 0xAA; Read Memory reads EEPROM."""
    row = bytes(range(0x21, 0x29))
    memory = Ds2431(pin(dut, 0, 1), program_ns=2e6)
    controller, _, report, tasks = await start(dut, memory)
    await controller.select()
    await controller.write([MEMORY_WRITE, 0x10, 0x00, *row])
    assert await controller.read(2) == crc16([MEMORY_WRITE, 0x10, 0x00, *row])
    await controller.select()
    await controller.write([MEMORY_READ])
    pad = await controller.read(13)
    auth = pad[:3]
    assert auth == b"\x10\x00\x07" and pad[3:11] == row
    # Wrong authorization byte: rejected, memory stays erased (0xFF), no 0xAA
    await controller.select()
    await controller.write([MEMORY_COPY, 0x10, 0x00, 0x06])
    assert await controller.read(2) == b"\xff\xff"
    await controller.select()
    await controller.write([READ_MEMORY, 0x10, 0x00])
    assert await controller.read(8) == b"\xff" * 8
    # Right authorization bytes: busy returns 1s, then alternating 0/1 (0xAA) after program_ns
    await controller.select()
    await controller.write([MEMORY_COPY, *auth])
    assert await controller.read_bit() == 1
    await delay(2e6)
    assert await controller.read(2) == b"\xaa\xaa"
    # Read Scratchpad now shows AA=1 in E/S (0x87), and Read Memory returns the written row
    await controller.select()
    await controller.write([MEMORY_READ])
    assert (await controller.read(3))[2] == 0x87
    await controller.select()
    await controller.write([READ_MEMORY, 0x10, 0x00])
    assert await controller.read(10) == row + b"\xff\xff"
    # Past end of 128-byte memory returns 0xFF
    await controller.select()
    await controller.write([READ_MEMORY, 0x7E, 0x00])
    assert await controller.read(4) == b"\xff\xff\xff\xff"
    await stop(tasks)
    report.clean()


@cocotb.test()
async def nobody_and_a_stuck_wire_raise_an_error(dut):
    controller, _, _, tasks = await start(dut)
    for stuck in (False, True):
        if stuck:
            pin(dut, 0, 1).open_drain(0)
        try:
            await controller.read_rom()
        except TimeoutError:
            continue
        raise AssertionError("no error")
    pin(dut, 0, 1).release()
    await stop(tasks)


@cocotb.test()
async def sampling_late_gives_wrong_data(dut):
    """The wires do not show when the controller samples. The devices show it, because they release a 0 soon."""
    for fast, late in ((False, dict(read_sample=16e3)), (True, dict(read_sample=2.3e3))):
        times = dict(standard=replace(ControllerTiming(), **({} if fast else late)),
                     overdrive=replace(OVERDRIVE_TIMING, **(late if fast else {})))
        controller, _, _, tasks = await start(dut, Ds2431(pin(dut, 0, 1)), controller=times)
        await controller.select(overdrive=fast)
        await controller.write([MEMORY_READ])
        assert await controller.read(13) == b"\xff" * 13
        await stop(tasks)


async def broken(dut, rule, data=(READ_SCRATCHPAD,), reading=9, model=Ds18b20, fast=None, sensor=None, checker=None,
                 **timing):
    device = model(pin(dut, 0, 1), **(sensor or {}))
    times = dict(standard=replace(ControllerTiming(), **timing), overdrive=replace(OVERDRIVE_TIMING, **(fast or {})))
    controller, _, report, tasks = await start(dut, device, controller=times, **(checker or {}))
    try:
        await controller.select(overdrive=fast is not None)
        await controller.write(data)
        await controller.read(reading)
        await controller.reset()
    except TimeoutError:
        pass
    await stop(tasks)
    report.expect(rule)


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    """Those of OW-PRESENCE and OW-SEARCH are in test_mistakes.py."""
    await broken(dut, "OW-RSTL", reset_low=475e3)
    await broken(dut, "OW-RSTL", reset_low=700e3, checker=dict(reset_low_max_ns=640e3))
    await broken(dut, "OW-RSTH", reset_high=470e3)
    await broken(dut, "OW-PDH", sensor=dict(standard=DeviceTiming(presence_high=14e3)))
    await broken(dut, "OW-PDH", sensor=dict(standard=DeviceTiming(presence_high=61e3)))
    await broken(dut, "OW-PDL", sensor=dict(standard=DeviceTiming(presence_low=58e3)))
    await broken(dut, "OW-PDL", sensor=dict(standard=DeviceTiming(presence_low=242e3)))
    await broken(dut, "OW-REC", write0_low=71.5e3)
    await broken(dut, "OW-WRITE-LOW", write0_low=58e3)
    await broken(dut, "OW-WRITE-LOW", write1_low=16e3)
    await broken(dut, "OW-READ-LOW", read_low=0.8e3)
    await broken(dut, "OW-READ-LOW", sensor=dict(standard=DeviceTiming(hold_zero=62e3)))
    await broken(dut, "OW-BYTE", (WRITE_SCRATCHPAD, 1, 2), 0)
    await broken(dut, "OW-CRC8", sensor=dict(crc_flip=0x01))
    memory = dict(model=Ds2431, data=(MEMORY_WRITE, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8), reading=2)
    await broken(dut, "OW-CRC16", **memory, sensor=dict(crc_flip=0x01))
    await broken(dut, "OW-RSTL", **memory, fast=dict(reset_low=82e3))
    await broken(dut, "OW-REC", **memory, fast=dict(slot=8.8e3))

    controller, _, report, tasks = await start(dut, Ds18b20(pin(dut, 0, 1)))
    await controller.select()
    await controller.write([READ_SCRATCHPAD])
    controller.timings = (replace(ControllerTiming(), slot=60.5e3), OVERDRIVE_TIMING)
    await controller.read(9)
    await stop(tasks)
    report.expect("OW-SLOT")
