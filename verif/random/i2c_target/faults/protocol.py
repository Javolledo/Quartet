"""The smallest case of each fault that the random sessions of the I2C target found. A test here fails while its
fault is there.

    COCOTB_TEST_FILTER=acknowledge_with_the_fall .venv/bin/python -B verif/bench/run.py verif/random/i2c_target/faults
"""
import importlib.util
import random
from pathlib import Path
from types import SimpleNamespace

import cocotb

# The controller of the sessions: it makes every time as it is told
spec = importlib.util.spec_from_file_location("target_sessions", Path(__file__).resolve().parents[1] / "protocol.py")
target = importlib.util.module_from_spec(spec)
spec.loader.exec_module(target)

from bench import Chip                              # noqa: E402
from common import delay                            # noqa: E402

ADDRESS = 0x31
# What a controller of Fast mode may do at its limits, in ns. low and high are set by each case
FAST = dict(hold=0, hd_sta=601, su_sta=601, su_sto=601, buf=1301)


async def bench(dut, chip, version, mode, content, thread=0):
    """Loads the target and returns the controller."""
    place = dict(sda="uio2", scl="uio4", rise_ns=0, controller_ppm=0, version=version, mode=mode, cluster=0,
                 thread=thread, group=0, address=ADDRESS, neighbours=False)
    for name in ("sda", "scl"):
        chip.pull(place[name], rise_ns=0)
    bus = target.Bus(chip, SimpleNamespace(rng=random.Random(1), choice=lambda values: values[0]), place)
    await target.load(chip, place, content)
    await delay(5_000)
    return bus


async def write(bus, data):
    """START, our address and the bytes. Returns True if all were acknowledged. SCL stays low."""
    await bus.start()
    good = True
    for value in (ADDRESS << 1, *data):
        for k in range(8):
            await bus.bit(value >> (7 - k) & 1)
        good &= not (await bus.bit(1))[0]
    return good


async def read(bus, count):
    """A repeated START, our address and `count` bytes, all acknowledged but the last. SCL stays low."""
    await bus.condition("start")
    for k in range(8):
        await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
    assert not (await bus.bit(1))[0], "the address of the read was not acknowledged"
    got = bytearray()
    for number in range(count):
        value = 0
        for k in range(8):
            value = value << 1 | (await bus.bit(1))[0]
        got.append(value)
        await bus.bit(0 if number + 1 < count else 1)
    return bytes(got)


@cocotb.test()
async def acknowledge_with_the_fall(dut):
    """The controller reads four registers at the highest rate of the README, 492 kbit/s, with SCL high for 601 ns as
    Fast mode allows, and it changes SDA when SCL falls (tHD;DAT is 0 in UM10204). After the second byte, an odd
    register that ends in 1, the target takes the acknowledge for a refusal and sends nothing more: the controller
    reads 0xFF, and nobody is told. With SDA held for 150 ns, with SCL high for 728 ns, or at 400 kbit/s, all four
    bytes come.

    Cause (program): from the fall of the eighth clock to the second look at the answer target.s needs up to 2070 ns
    when the next register is an even one (21 instructions and the loop that waits for the fall), and the answer is
    only there for the period and the hold time. That gives about 483 kbit/s for a controller with no hold time."""
    content = bytes([0xA5, 0x01, 0x3C, 0x96])
    cases = [(492, 601, 0, True),
             (400, 601, 0, False), (492, 601, 150, False), (492, 728, 0, False)]        # these three work
    wrong = []
    for rate, high, hold, faulty in cases:
        async with Chip(dut, {"uio2": 0, "uio4": 1}, ppm=-100) as chip:
            bus = await bench(dut, chip, "thread", "fast", content)
            bus.t = dict(FAST, high=high, low=1e6 / rate - high, hold=hold)
            assert await write(bus, [0]), "the write of the register number was not acknowledged"
            got = await read(bus, 4)
            await bus.condition("stop")
            await delay(5_000)
            if got != content:
                wrong.append(f"{rate} kbit/s, SCL high {high} ns, SDA {hold} ns after the fall: read {got.hex()}")
            assert got == content or faulty, f"a case that worked no longer does: {wrong[-1]}"
    assert not wrong, "the registers hold a5013c96. " + "; ".join(wrong)


async def start_after_write(dut, data, low, su_sta):
    """Writes `data`, makes a repeated START `su_sta` ns after SCL rose and reads one byte, with the shortest times
    of Fast mode but SCL low for `low` ns. Returns True if the address of the read was acknowledged."""
    async with Chip(dut, {"uio2": 0, "uio4": 1}) as chip:
        bus = await bench(dut, chip, "thread", "fast", bytes(8))
        bus.t = dict(FAST, high=1199, low=low, su_sta=su_sta)
        assert await write(bus, data), "the write was not acknowledged"
        await bus.condition("start")
        for k in range(8):
            await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
        answered = not (await bus.bit(1))[0]
        for k in range(9):
            await bus.bit(1)                # one byte, refused
        await bus.condition("stop")
        await delay(5_000)
        return answered


@cocotb.test()
async def start_after_a_high_byte(dut):
    """The controller writes one byte to register 0 and makes a repeated START, with the START hold of 601 ns and SCL
    low for 1301 ns that Fast mode allows. The byte waits for its low byte, so the target first stores it, and in some
    places of the START it is not back in time for the first clock of the address: the address of the read is not
    acknowledged. After two bytes (nothing waits) every place works, and so does SCL low for 1500 ns.

    Cause (program): from the fall of SDA to the first look at SCL in `from_low` target.s needs up to 30 instructions,
    2000 ns, when HELD is set, and a controller of Fast mode gives 600 + 1300 ns."""
    places = range(601, 880, 22)            # the START moves over one turn of the loop that waits for it
    refused = [su_sta for su_sta in places if not await start_after_write(dut, [0, 0xFF], 1301, su_sta)]
    for su_sta in places:
        assert await start_after_write(dut, [0, 0xFF, 0x55], 1301, su_sta), "a case that worked no longer does: two bytes"
        assert await start_after_write(dut, [0, 0xFF], 1500, su_sta), "a case that worked no longer does: low 1500 ns"
    assert not refused, f"the address of the read was not acknowledged with the START {refused} ns after SCL rose"


async def eighth_clock(dut, version, which, then, times):
    """The controller sends the seven bits of our address and makes a START or a STOP in the eighth clock. Then it
    sends the byte `then` as the address of the next transfer, and after that writes 0x12 to our register 4 and reads
    it back. Returns what went wrong, as text."""
    mode = "fast" if version == "thread" else "fast_plus"
    async with Chip(dut, {"uio2": 0, "uio4": 1}) as chip:
        bus = await bench(dut, chip, version, mode, bytes(8))
        limits = target.device.MODES[mode]
        bus.t = dict(low=limits.low + 300, high=limits.high + 300, hold=100, hd_sta=limits.hd_sta + 300,
                     su_sta=limits.su_sta + 300, su_sto=limits.su_sto + 300, buf=limits.buf + 300)
        bus.t.update(times)
        wrong = []
        await bus.start()
        for k in range(7):
            await bus.bit(ADDRESS >> (6 - k) & 1)
        await bus.condition(which, after=1 if which == "start" else 0)
        if which == "stop":
            await bus.start()
        bits = [(await bus.bit(then >> (7 - k) & 1))[0] for k in range(8)]
        seen = int("".join(map(str, bits)), 2)
        if seen != then:
            wrong.append(f"the next address 0x{then:02X} is 0x{seen:02X} on the wire")
        answered = not (await bus.bit(1))[0]
        if answered != (then >> 1 == ADDRESS):
            wrong.append(f"the address 0x{then:02X} was {'acknowledged' if answered else 'not acknowledged'}")
        if then & 1:
            for k in range(9):
                await bus.bit(1)            # a target that was asked to read sends a byte: it is refused
        await bus.condition("stop")
        if not await write(bus, [4, 0x12]):
            wrong.append("the write that follows was not acknowledged")
        await bus.condition("stop")
        if not await write(bus, [4]):
            wrong.append("the register number that follows was not acknowledged")
        got = await read(bus, 1)
        if got != b"\x12":
            wrong.append(f"register 4 reads 0x{got[0]:02X} after 0x12 was written")
        await bus.condition("stop")
        await delay(5_000)
        return "; ".join(wrong)


@cocotb.test()
async def start_in_the_eighth_clock(dut):
    """The controller sends the seven bits of our address and, where the direction bit would be, makes a START: SDA is
    high when SCL rises and falls 262 ns later, and SCL falls 262 ns after that, as Fast-mode Plus allows. UM10204
    3.1.10 asks a device to begin again at every START, wherever it comes. With the line unit our address in the
    transfer that follows is not acknowledged. The transfer after that one works. With 560 ns in both places it
    works, and so does the thread alone with the times of Fast mode, and a STOP in the same place.

    Cause (program, a guess): the eighth bit is a 1, so target_unit.s takes the byte as our address with a read, and
    the START comes while it sets the read up."""
    wrong = []
    short, long = dict(su_sta=262, hd_sta=262, su_sto=262), dict(su_sta=560, hd_sta=560)
    cases = [("line unit", "start", short, True), ("line unit", "start", long, False), ("line unit", "stop", short, False),
             ("thread", "start", dict(su_sta=601, hd_sta=601), False)]
    for version, which, times, faulty in cases:
        for then in (ADDRESS << 1, 0xA6):               # our address, and another one: it must not be disturbed
            problem = await eighth_clock(dut, version, which, then, times)
            if problem:
                wrong.append(f"{version}, {which.upper()} {times['su_sta']} ns after SCL rose, then 0x{then:02X}: {problem}")
            assert not problem or faulty, f"a case that worked no longer does: {wrong[-1]}"
    assert not wrong, "\n".join(wrong)


async def next_after_acknowledge(dut, version):
    """Reads register 4 and ends the read with an acknowledge and a STOP in the same clock. Returns the register at
    which a second read, with no register number, begins."""
    mode = "fast" if version == "thread" else "fast_plus"
    async with Chip(dut, {"uio2": 0, "uio4": 1}) as chip:
        bus = await bench(dut, chip, version, mode, bytes(range(0x10, 0x20)))
        limits = target.device.MODES[mode]
        t = bus.t = dict(low=limits.low + 300, high=limits.high + 300, hold=100, hd_sta=limits.hd_sta + 300,
                         su_sta=limits.su_sta + 300, su_sto=limits.su_sto + 300, buf=limits.buf + 300)
        assert await write(bus, [4]), "the register number was not acknowledged"
        await bus.condition("start")
        for k in range(8):
            await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
        await bus.bit(1)
        first = 0
        for k in range(8):
            first = first << 1 | (await bus.bit(1))[0]
        assert first == 0x14, f"register 4 reads 0x{first:02X}"
        await bus.wait(t["hold"])
        bus.sda.drive(0)                    # the acknowledge
        await bus.wait(t["low"] - t["hold"])
        await bus.up()
        await bus.wait(t["su_sto"])
        bus.sda.release()                   # and the STOP
        await delay(100)
        bus.free_at = target.get_sim_time("ns")
        got = await read_alone(bus)
        await bus.condition("stop")
        await delay(3_000)
        return got - 0x10


async def read_alone(bus):
    """START, our address and one byte, refused. SCL stays low."""
    await bus.start()
    for k in range(8):
        await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
    assert not (await bus.bit(1))[0], "the address of the read was not acknowledged"
    value = 0
    for k in range(8):
        value = value << 1 | (await bus.bit(1))[0]
    await bus.bit(1)
    return value


@cocotb.test()
async def versions_after_an_acknowledged_read(dut):
    """Not a fault any more: a difference that the README tells. A controller reads register 4, acknowledges it and makes
    the STOP in the same clock, where the standard has a refusal. The next read has no register number. The thread alone
    goes on at register 5, as a 24C02 does. The line unit goes on at register 6: the byte of register 5 was in it already,
    and target_unit.s takes the count back by one only after a refusal (`refused:`)."""
    thread, unit = await next_after_acknowledge(dut, "thread"), await next_after_acknowledge(dut, "line unit")
    assert (thread, unit) == (5, 6), f"the thread alone goes on at register {thread}, the line unit at {unit}"


async def held_over_a_stop(dut, version):
    """A controller writes 0xAB to register 8, an even one, and holds SCL low. The host stops the thread and starts
    it again. The controller ends with a STOP, then reads register 4 and ends that read with an acknowledge and a
    STOP. Returns the registers 0 to 11 as the host then reads them."""
    mode = "fast" if version == "thread" else "fast_plus"
    async with Chip(dut, {"uio2": 0, "uio4": 1}) as chip:
        bus = await bench(dut, chip, version, mode, bytes(range(0x10, 0x20)))
        sensor = await chip.host(lambda link: target.lib.I2cSensor(link, thread=0))
        limits = target.device.MODES[mode]
        t = bus.t = dict(low=limits.low + 300, high=limits.high + 300, hold=100, hd_sta=limits.hd_sta + 300,
                         su_sta=limits.su_sta + 300, su_sto=limits.su_sto + 300, buf=limits.buf + 300)
        assert await write(bus, [8, 0xAB]), "the write was not acknowledged"
        await delay(5_000)
        await chip.stop(0, 0)
        await delay(20_000)
        await chip.start(0, 0)
        await delay(5_000)
        await bus.condition("stop")
        await bus.start()                   # a read with no register number: the thread began again at register 0
        for k in range(8):
            await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
        assert not (await bus.bit(1))[0], "the address of the read was not acknowledged after the start"
        for k in range(8):
            await bus.bit(1)
        await bus.wait(t["hold"])
        bus.sda.drive(0)                    # the acknowledge
        await bus.wait(t["low"] - t["hold"])
        await bus.up()
        await bus.wait(t["su_sto"])
        bus.sda.release()                   # and the STOP
        await delay(10_000)
        return await chip.host(lambda link: sensor.read(0, 12))


async def held_then_a_start(dut, version):
    """As held_over_a_stop, but the controller ends its write with a STOP while the thread stands still, and after
    the start it only sends our address, with no byte. Returns the registers 0 to 11 as the host then reads them."""
    mode = "fast" if version == "thread" else "fast_plus"
    async with Chip(dut, {"uio2": 0, "uio4": 1}) as chip:
        bus = await bench(dut, chip, version, mode, bytes(range(0x10, 0x20)))
        sensor = await chip.host(lambda link: target.lib.I2cSensor(link, thread=0))
        limits = target.device.MODES[mode]
        bus.t = dict(low=limits.low + 300, high=limits.high + 300, hold=100, hd_sta=limits.hd_sta + 300,
                     su_sta=limits.su_sta + 300, su_sto=limits.su_sto + 300, buf=limits.buf + 300)
        assert await write(bus, [8, 0xAB]), "the write was not acknowledged"
        await delay(5_000)
        await chip.stop(0, 0)
        await bus.condition("start")        # the controller goes on: it wants to read, and nobody answers
        for k in range(8):
            await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
        await bus.bit(1)
        await bus.condition("stop")
        await delay(20_000)
        await chip.start(0, 0)
        await delay(5_000)
        await write(bus, [])
        await bus.condition("stop")
        await delay(10_000)
        return await chip.host(lambda link: sensor.read(0, 12))


@cocotb.test()
async def high_byte_kept_over_a_stop(dut):
    """A controller writes one byte to register 8 and waits. The host stops the thread and starts it again (`RUN`).
    The byte that waited for its low byte is gone, and that is the stop. But the mark that a byte waits is in the data
    page, which a start keeps, and the program writes a high byte that it no longer has:
    - thread alone, when a START or a STOP comes in place of the answer of a read (here an acknowledge and a STOP in
      one clock): the registers 0 and 1, which were being read, become 0x00 and 0xFF
    - line unit, the same read: register 2, the next one to be read, becomes 0xAB, the byte of the old write
    - line unit, if the controller went on with a repeated START while the thread stood still: the first START after
      the start is enough, and register 0 becomes 0xAB.
    Nobody is told, and the host reads the wrong value from then on.

    Cause (program): target.s and target_unit.s set HELD to 0 only after a write to our address, not when they
    begin."""
    wrong = []
    before = bytes(range(0x10, 0x1C))
    for version, case, text in (("thread", held_over_a_stop, "a read that ends with a STOP"),
                                ("line unit", held_over_a_stop, "a read that ends with a STOP"),
                                ("line unit", held_then_a_start, "a START")):
        after = await case(dut, version)
        changed = {k: f"0x{after[k]:02X}" for k in range(12) if after[k] != before[k] and k != 8}
        if changed:
            wrong.append(f"{version}, after {text}: registers that nobody wrote changed, {changed}")
    assert not wrong, f"the registers 0 to 11 held {before.hex()}. " + "; ".join(wrong)


@cocotb.test()
async def stale_start_over_a_stop(dut):
    """The host stops the line-unit thread and starts it again while a transfer runs:
    - A START came while the thread stood still, leaving EV0 raised: on restart `sleep:` wakes mid-transfer, takes the
      next eight clocks for our address and holds SDA low when the controller makes its STOP.
    - The thread restarts during a read while a queued byte sits in the transmitter: LISTEN kept TXEN=1 with RXEN=0, so
      rx_last never fired on the controller's NACK and the queued byte held SDA low at the STOP.

    Cause (program): target_unit.s kept TXEN=1 in LISTEN and entered `sleep:` without throwing away old EV0, EV1, RXF."""
    async with Chip(dut, {"uio2": 0, "uio4": 1}) as chip:
        bus = await bench(dut, chip, "line unit", "fast_plus", bytes([0x00, 0x00, 0x00, 0x00] + list(range(4, 16))))
        limits = target.device.MODES["fast_plus"]
        bus.t = dict(low=limits.low + 300, high=limits.high + 300, hold=100, hd_sta=limits.hd_sta + 300,
                     su_sta=limits.su_sta + 300, su_sto=limits.su_sto + 300, buf=limits.buf + 300)
        # Case 1: stale EV0 from a START while stopped
        await chip.stop(0, 0)
        await bus.start()
        await bus.bit(0)
        await chip.start(0, 0)
        await delay(2_000)
        for k in range(8):
            await bus.bit((ADDRESS << 1) >> (7 - k) & 1)
        await bus.condition("stop")
        assert await write(bus, [4, 0x5A]), "the transfer after a stale START was not acknowledged"
        await bus.condition("stop")
        # Case 2: restart during a read while the next byte (0x00) is queued in TXD
        await bus.start()
        for k in range(8):
            await bus.bit((ADDRESS << 1 | 1) >> (7 - k) & 1)
        assert not (await bus.bit(1))[0], "the read address was not acknowledged"
        for k in range(8):
            await bus.bit(1)
        await chip.stop(0, 0)
        await delay(2_000)
        await chip.start(0, 0)
        await delay(2_000)
        await bus.bit(1)                    # NACK of the byte in flight
        await bus.condition("stop")
        assert await write(bus, [5, 0xA5]), "the transfer after a restart in a read was not acknowledged"
        await bus.condition("stop")
        await delay(3_000)
