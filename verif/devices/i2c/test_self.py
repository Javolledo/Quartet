"""The models against each other, and one mistake on purpose for each rule of the checker."""
import cocotb

from common import Report, Timebase, delay, pin, set_wire, settle
from device import (
    MODES,
    I2cChecker,
    I2cController,
    I2cEeprom24C02,
    I2cErrorInjection,
    I2cRegisterSensor,
    smbus_pec,
)


async def start(dut, mode="fast", rise_ns=0, timebase=None, slack=0.02, **checker):
    await settle()
    for wire in (0, 1):
        set_wire(dut, wire, rise_ns=rise_ns)
        for device in range(4):
            pin(dut, wire, device).release()
    await delay(20_000)
    report = Report()
    listener = I2cChecker(pin(dut, 0), pin(dut, 1), report, mode, **checker)
    controller = I2cController(*pins(dut, 0), mode, timebase, slack)
    return controller, listener, report, cocotb.start_soon(listener.run())


def pins(dut, device):
    return pin(dut, 0, device), pin(dut, 1, device)


async def stop(*tasks):
    await delay(60_000)
    for task in tasks:
        task.cancel()
    await delay(1)


@cocotb.test()
async def every_mode_at_the_limits(dut):
    """Minimum times, longest rise, and a target that moves SDA at once or as late as it is allowed."""
    for mode, limits in MODES.items():
        for rise_ns in (0, limits.rise):
            for hold_ns in (0, limits.vd_dat - limits.rise - 1):
                controller, checker, report, task = await start(dut, mode, rise_ns, slack=0)
                sensor = I2cRegisterSensor(*pins(dut, 1), mode=mode, hold_ns=hold_ns)
                model = cocotb.start_soon(sensor.run())
                assert all((await controller.transfer(0x48, [0x10, 0xDE, 0x00, 0xFF, 0x55])).acks)
                result = await controller.transfer(0x48, [0x10], read=4)
                assert result.data == [0xDE, 0x00, 0xFF, 0x55]
                await stop(task, model)
                report.clean()
                assert [[s.head for s in segments] for segments in checker.transactions] == [[0x90], [0x90, 0x91]]


@cocotb.test()
async def clock_error_and_jitter(dut):
    for ppm in (10_000, -10_000):
        controller, _, report, task = await start(dut, "fast", 300, Timebase(ppm, 5.0), slack=0.03)
        sensor = I2cRegisterSensor(*pins(dut, 1), mode="fast", timebase=Timebase(-ppm, 5.0, seed=2))
        model = cocotb.start_soon(sensor.run())
        assert all((await controller.transfer(0x48, [0x00, 0xA5, 0x5A])).acks)
        assert (await controller.transfer(0x48, [0x00], read=2)).data == [0xA5, 0x5A]
        await stop(task, model)
        report.clean()


@cocotb.test()
async def ten_bit_address_and_general_call(dut):
    controller, _, report, task = await start(dut)
    sensor = I2cRegisterSensor(*pins(dut, 1), address=0x2A5, ten_bit=True, general_call=True, mode="fast")
    other = I2cRegisterSensor(*pins(dut, 2), address=0x2A6, ten_bit=True, mode="fast")
    models = [cocotb.start_soon(model.run()) for model in (sensor, other)]
    assert (await controller.transfer(0x2A5, [0x20, 0x11, 0x22], ten_bit=True)).acks == [True] * 5
    result = await controller.transfer(0x2A5, [0x20], read=2, ten_bit=True)
    assert result.data == [0x11, 0x22] and all(result.acks)
    assert (await controller.transfer(0x2A5, read=1, ten_bit=True)).data == [0x00]
    assert (await controller.transfer(0x1A5, [], ten_bit=True)).acks == [False]
    assert (await controller.transfer(0x2A7, [], ten_bit=True)).acks == [True, False]
    assert (await controller.transfer(0x00, [0x06])).acks == [True, True]
    assert sensor.general_calls == [0x06]
    await stop(task, *models)
    report.clean()


@cocotb.test()
async def refused_bytes(dut):
    controller, _, report, task = await start(dut)
    sensor = I2cRegisterSensor(*pins(dut, 1), registers={0: 0x99}, read_only={0}, mode="fast")
    model = cocotb.start_soon(sensor.run())
    assert (await controller.transfer(0x31, [0x00])).acks == [False]
    assert (await controller.transfer(0x48, [0x00, 0x77, 0x78])).acks == [True, True, False]
    assert (await controller.transfer(0x48, [0x00], read=1)).data == [0x99]
    await stop(task, model)
    report.clean()


@cocotb.test()
async def clock_stretched_in_every_clock(dut):
    controller, _, report, task = await start(dut, rise_ns=300)
    sensor = I2cRegisterSensor(*pins(dut, 1), mode="fast", stretch={i: 3000 for i in range(9)})
    model = cocotb.start_soon(sensor.run())
    assert all((await controller.transfer(0x48, [0x05, 0xA5, 0x5A])).acks)
    assert (await controller.transfer(0x48, [0x05], read=2)).data == [0xA5, 0x5A]
    await stop(task, model)
    report.clean()


@cocotb.test()
async def arbitration(dut):
    """Two controllers start at the same time. The one that sends the first 0 goes on without noticing."""
    winner, checker, report, task = await start(dut, rise_ns=50)
    loser = I2cController(*pins(dut, 1), "fast", Timebase(-1000))
    sensor = I2cRegisterSensor(*pins(dut, 2), address=0x20, mode="fast")
    model = cocotb.start_soon(sensor.run())
    other = cocotb.start_soon(loser.transfer(0x24, [0x01, 0x88]))
    result = await winner.transfer(0x20, [0x01, 0x77])
    assert all(result.acks) and not result.arbitration_lost and sensor.registers[1] == 0x77
    assert (await other).arbitration_lost
    await stop(task, model)
    report.clean()
    assert len(checker.transactions) == 1


@cocotb.test()
async def spikes_of_50_ns_are_ignored(dut):
    controller, _, report, task = await start(dut, "fast_plus")
    sensor = I2cRegisterSensor(*pins(dut, 1), mode="fast_plus")
    model = cocotb.start_soon(sensor.run())

    async def spikes():
        for number in range(30):
            await pin(dut, 1).rising()
            await delay(100)
            wire = pin(dut, number % 2, 2)
            wire.open_drain(0)
            await delay(50)
            wire.release()

    noise = cocotb.start_soon(spikes())
    assert all((await controller.transfer(0x48, [0x02, 0xFF, 0xFE])).acks)
    assert sensor.registers[2:4] == b"\xff\xfe"
    await stop(task, model, noise)
    report.clean()


@cocotb.test()
async def eeprom(dut):
    controller, _, report, task = await start(dut)
    memory = I2cEeprom24C02(*pins(dut, 1), mode="fast")
    model = cocotb.start_soon(memory.run())
    assert all((await controller.transfer(0x50, [0x06, 0x11, 0x22, 0x33])).acks)
    assert (await controller.transfer(0x50, [])).acks == [False]
    await delay(4.8e6)
    assert (await controller.transfer(0x50, [])).acks == [False]
    await delay(0.2e6)
    assert (await controller.transfer(0x50, read=1)).data == [0xFF], "address 1, after the last one written"
    assert (await controller.transfer(0x50, [0xFF], read=2)).data == [0xFF, 0x33], "from the last address to the first"
    await controller.transfer(0x50, [0x20, 0x55], read=1)
    assert memory.memory[0x20] == 0xFF, "without STOP nothing is written"
    assert memory.memory[:8] == b"\x33" + b"\xff" * 5 + b"\x11\x22"
    await stop(task, model)
    report.clean()


@cocotb.test()
async def smbus(dut):
    assert smbus_pec(b"123456789") == 0xF4
    controller, _, report, task = await start(dut, "standard", 1000, smbus=True, pec=True)
    sensor = I2cRegisterSensor(*pins(dut, 1), smbus=True, pec=True, pec_read_len=2)
    model = cocotb.start_soon(sensor.run())
    assert all((await controller.transfer(0x48, [0x10, 0xAB, 0xCD], pec=True)).acks)
    result = await controller.transfer(0x48, [0x10], read=2, pec=True)
    assert result.data == [0xAB, 0xCD] and result.pec_ok
    await stop(task, model)
    report.clean()


@cocotb.test()
async def stuck_wires_raise_an_error(dut):
    controller, _, _, task = await start(dut)
    for wire in (0, 1):
        pin(dut, wire, 1).open_drain(0)
        try:
            await controller.transfer(0x48, [0x00])
            raise AssertionError("no error")
        except TimeoutError:
            pass
        pin(dut, wire, 1).release()
    assert (await controller.transfer(0x48, [])).acks == [False]
    await stop(task)


async def broken(dut, rule, mode="fast", read=0, pec=False, **inject):
    controller, _, report, task = await start(dut, mode, smbus=mode == "standard", pec=pec)
    sensor = I2cRegisterSensor(*pins(dut, 1), mode=mode, smbus=mode == "standard", pec=pec)
    model = cocotb.start_soon(sensor.run())
    await controller.transfer(0x48, [0x01, 0x55], pec=pec, read=read, inject=I2cErrorInjection(**inject))
    await controller.transfer(0x48, [0x01, 0x55], pec=pec, inject=I2cErrorInjection(buf=inject.get("buf")))
    await stop(task, model)
    report.expect(rule)
    return sensor


@cocotb.test()
async def every_rule_has_a_negative_control(dut):
    """Those of I2C-FORMAT are in test_mistakes.py."""
    await broken(dut, "I2C-FREQ", low=1350, high=1100)
    await broken(dut, "I2C-TLOW", low=1250, high=1500)
    await broken(dut, "I2C-THIGH", low=2300, high=550)
    await broken(dut, "I2C-HD-STA", hd_sta=580)
    await broken(dut, "I2C-SU-STA", read=1, su_sta=580)
    await broken(dut, "I2C-SU-DAT", low=2000, hold=1920)
    await broken(dut, "I2C-VD-DAT", low=1400, hold=950)
    await broken(dut, "I2C-DATA-VALID", stop_in_byte=True)
    await broken(dut, "I2C-SU-STO", su_sto=580)
    await broken(dut, "I2C-BUF", buf=1250)
    await broken(dut, "SMBUS-THIGH", "standard", high=51_000)
    assert (await broken(dut, "SMBUS-TIMEOUT", "standard", hang_ns=25e6)).timeouts == 1
    assert (await broken(dut, "SMBUS-PEC", "standard", pec=True, pec_flip=0x01)).pec_errors == 1
