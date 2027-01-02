"""examples/linux_board at the clock of the Acorn, 30 MHz: what T6, T7 and T8a need. Seed 11.

    .venv/bin/python -B verif/bench/run.py fpga/acorn/sim/at30            # the C++ model
    HZ=60000000 in front: the same at 60 MHz. BUILT_HZ, another clock than HZ: the negative control. BUILT_HZ=60000000
    alone is programs built for 60 MHz on a chip at 30, which is what pi/check.py of the example does by itself, and
    HZ=60000000 BUILT_HZ=30000000 the opposite. Both have to fail.

The other end of the wires are the models of the Linux drivers of examples/linux_board, with the delays of the
overlays of PLAN.md (i2c_gpio_delay_us=10) and a slow rise, as with weak pull-ups only."""
import os
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "examples/linux_board"))

import board as lb  # noqa: E402 - the path above
from bench import Chip  # noqa: E402
from common import delay  # noqa: E402
from linux_ends import Dht11KernelDriver, I2cGpioMaster, NecIrKernelDecoder, US, W1GpioMaster  # noqa: E402
from quartet import isa  # noqa: E402

HZ = int(os.getenv("HZ", "30000000"))
BUILT_HZ = int(os.getenv("BUILT_HZ", str(HZ)))
WIRES = ("uio0", "uio1", "uio2", "uio3")


@cocotb.test()
async def board_at_the_clock_of_the_card(dut):
    async with Chip(dut, {pin: i for i, pin in enumerate(WIRES)}, hz=HZ, clusters=2) as chip:
        for pin, rise_ns in zip(WIRES, (1000, 1000, 200, 1000)):        # GPIO3 has 1.8 kohm on the Pi
            chip.pull(pin, 1, rise_ns)
        setup = lb.build(("i2c", "ds18b20", "dht11"), hz=BUILT_HZ, slot_kw=dict(min_start_us=15_000))
        await chip.host(setup.board.plan().apply)
        await delay(50 * US)
        i2c = I2cGpioMaster(chip.wire("uio0", 0), chip.wire("uio1", 0), delay_us=10.0, jitter_us=5.0, seed=11,
                            report=chip.report)
        w1 = W1GpioMaster(chip.wire("uio2", 0), jitter_us=10.0, seed=12, report=chip.report)
        dht = Dht11KernelDriver(chip.wire("uio3", 0), irq_jitter_ns=2_000.0, seed=13, report=chip.report)

        assert lb.lm75_decode(int.from_bytes(await i2c.read_reg(lb.ADDR_LM75, 0, 2), "big")) == 24.5
        await i2c.write_reg(lb.ADDR_AT24, 0x10, b"\x5A\xA5\x3C\xC3")
        assert await i2c.read_reg(lb.ADDR_AT24, 0x10, 4) == b"\x5A\xA5\x3C\xC3"
        first = (await i2c.read_reg(lb.ADDR_DS1307, 0, 1))[0]
        await delay(1_100_000 * US)                                     # the clock of the DS1307 moves by itself
        second = (await i2c.read_reg(lb.ADDR_DS1307, 0, 1))[0]
        assert lb.from_bcd(second) - lb.from_bcd(first) == 1, (first, second)
        assert await w1.search_rom(0xF0) == lb.ds18b20_rom()
        assert await w1.reset_bus()
        await w1.write_byte(0xCC)
        await w1.write_byte(0xBE)
        pad = bytes([await w1.read_byte() for _ in range(9)])
        assert lb.crc8_maxim(pad) == 0 and lb.ds18b20_decode(pad[0] | pad[1] << 8) == 23.25
        assert await dht.read() == (55, 23)

        other = lb.replace(setup, "ir")
        await chip.host(other.board.plan(previous=setup.board).apply, 16)
        decoder = NecIrKernelDecoder(chip.wire("uio3"), irq_jitter_us=20.0, seed=14, report=chip.report)
        frame = chip.spawn(decoder.receive_frame(timeout_ms=100.0))
        await chip.host(lambda link: other.ir(link).send(0x07, 0x1A))
        assert await frame == ("nec", 0x071A)
        back = lb.replace(other, "dht11", humidity=48, temp=27)
        await chip.host(back.board.plan(previous=other.board).apply, 16)
        await delay(100 * US)
        assert await dht.read() == (48, 27)
        for cluster in (0, 1):
            assert await chip.read(cluster, isa.sys_address("ERR"), 2) == [0, 0]
        chip.report.clean()
