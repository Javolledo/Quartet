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
