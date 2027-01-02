"""Tests of the UART messages against the UART device model. The host side is uart_messages.py, as with the real chip.

All of them take about 45 s on the model. COCOTB_TEST_FILTER=<regex> runs a part; on the RTL, split them over
several processes with it."""
import os
import random
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import ValueChange

import uart_messages as lib
from bench import Chip
from common import Timebase, delay
from devices.uart import device
from quartet.asm import assemble
from quartet.board import Board
from quartet.fabric import compile_file

HERE = Path(__file__).parent

model_only = os.environ.get("CHIP", "model") != "model"
TX, RX = "uio0", "ui3"
HZ = 60_000_000
LATE = 120          # clocks: a silence of the limit plus this cuts up to 1 Mbaud, one of the limit never does
LATE_SENDING = 220  # the same while the thread also sends
MARKED = 750        # clocks: a silence of `pause` plus this marks, one of `pause` never does


# ---------------------------------------------------------------------------
# The oracle: what has to come out of a stream. It shares nothing with the library.
# ---------------------------------------------------------------------------
def modbus_crc(data):
    value = 0xFFFF
    for byte in data:
        for i in range(8):
            feedback = (value ^ byte >> i) & 1
            value >>= 1
            if feedback:
                value ^= 0xA001
    return value


def cut(stream, rules, bit_ns):
    """stream: (byte, start of its start bit in ns, wrong parity, no stop bit). rules: the settings.

    Returns (messages, bytes thrown away, whether a message is still open). A message is
    (data, reason, framing, parity, bad length, bad CRC, paused)."""
    data_bits = rules.get("data_bits", 8)
    frame_ns = (1 + data_bits + (rules.get("parity", "none") != "none") + rules.get("stop_bits", 1)) * bit_ns
    start, end = rules.get("start") or b"", rules.get("end") or b""
    length, timeout, maximum = rules.get("length"), rules.get("timeout"), rules.get("maximum", 256)
    pause, paused = rules.get("pause"), False
    field = length if isinstance(length, dict) else None

    messages, dropped, hunted = [], 0, []
    body, errors, target, bad_length, last_end = None, [], None, False, None

    def close(reason):
        nonlocal body
        crc = bool(rules.get("crc")) and (len(body) < 2 or modbus_crc(body) != 0)
        messages.append((start + bytes(body), reason, any(f for _, f in errors), any(p for p, _ in errors),
                         bad_length, crc, paused))
        body = None

    for byte, at_ns, parity, framing in stream:
        byte &= (1 << data_bits) - 1
        if timeout is not None and last_end is not None and at_ns - last_end > timeout * bit_ns:
            hunted = []                          # a silence breaks a start, too
            if body is not None:
                close("timeout")
        silent = pause is not None and last_end is not None and at_ns - last_end > pause * bit_ns
        if body is not None and silent:
            paused = True                        # only inside an open message
        last_end = at_ns + frame_ns
        if body is None:
            if start:
                hunted.append((byte, parity, framing))
                dropped += 1
                found = hunted[-len(start):]
                if bytes(b for b, _, _ in found) != start:
                    continue
                dropped -= len(start)
                errors, hunted = [(p, f) for _, p, f in found], []
                body, bad_length, paused = [], False, False
                target = length if isinstance(length, int) else None
                continue
            body, errors, bad_length, paused = [], [], False, False
            target = length if isinstance(length, int) else None
        body.append(byte)
        errors.append((parity, framing))
        count = len(start) + len(body)
        if end and bytes(body[-len(end):]) == end:
            close("end")
            continue
        if field and count == field["at"] + field.get("size", 1):
            raw = (start + bytes(body))[field["at"]:]
            total = int.from_bytes(raw, field.get("order", "big")) + field.get("add", 0)
            if count <= total <= maximum:
                target = total
            else:
                bad_length = True
        if count == target:
            close("length")
        elif count == maximum:
            close("maximum")
    if body is not None and timeout is not None:
        close("timeout")
    return messages, dropped, body is not None


def got(message):
    """A Message of the library as the oracle writes it."""
    return (message.data, message.reason, message.framing, message.parity, message.bad_length, message.bad_crc,
            message.paused)


# ---------------------------------------------------------------------------
class Bench:
    """One chip with the UART on it and a device at the other end of the wires."""

    def __init__(self, chip, peer_ppm=0, jitter_ns=0.0, where=None, hz=HZ, **settings):
        self.chip, self.settings, self.where, self.hz = chip, settings, where or {}, hz
        self.peer_ppm, self.jitter_ns = peer_ppm, jitter_ns
        chip.pull(TX)
        chip.pull(RX)
        self.wire_tx, self.wire_rx = chip.wire(TX), chip.wire(RX, 0)
        self.use(settings)

    def use(self, settings):
        """The device takes the line settings."""
        s = lib.complete(settings)
        self.cfg = device.UartConfig(baud=s["baud"], data_bits=s["data_bits"], parity=s["parity"],
                                     stop_bits=s["stop_bits"])
        self.peer = device.UartTransmitter(self.wire_rx, self.cfg, Timebase(self.peer_ppm, self.jitter_ns))
        self.peer.idle()

    async def load(self, board=None):
        board = board or Board()
        self.port = lib.add(board, pins=(TX, RX), hz=self.hz, **self.where, **self.settings)
        await self.chip.load(board)
        self.line = await self.chip.host(lambda link: lib.Messages(link, self.port, patience=60))
        await delay(20_000)

    async def host(self, method, *args, **kwargs):
        return await self.chip.host(lambda _: getattr(self.line, method)(*args, **kwargs))

    @property
    def bit_ns(self):
        return self.cfg.bit_ns

    def frame_ns(self):
        return self.cfg.frame_bits * self.cfg.bit_ns

    async def send(self, items):
        """items: (byte, silence before it in bit times[, "parity" or "framing"]). Returns the stream for cut()."""
        stream = []
        for byte, silence, *wrong in items:
            wrong = wrong[0] if wrong else None
            if silence:
                await delay(silence * self.peer.cfg.bit_ns / (1 + self.peer_ppm * 1e-6))
            inject = device.UartErrorInjection(parity_error=wrong == "parity", framing_error=wrong == "framing")
            stream.append((byte, get_sim_time("ns"), wrong == "parity", wrong == "framing"))
            await self.peer.send_frame(byte, inject)
        return stream

    def oracle(self, stream):
        """cut() with the bit time of the device."""
        return cut(stream, self.settings, self.bit_ns / (1 + self.peer_ppm * 1e-6))

    async def settle(self):
        """Time for the last message of a stream to be cut."""
        timeout = self.settings.get("timeout") or 0
        await delay((timeout + 4) * self.bit_ns * 1.03 + 30_000)

    async def compare(self, items):
        """Sends the items, and what comes out has to be what the oracle says."""
        before = await self.host("dropped")
        stream = await self.send(items)
        await self.settle()
        want, thrown, left_open = self.oracle(stream)
        assert not left_open, "the stream has to end between two messages"
        seen = await self.host("receive")
        assert [got(m) for m in seen] == want, (self.settings, items, "got", [got(m) for m in seen], "want", want)
        assert not any(m.lost for m in seen), seen
        assert (await self.host("dropped") - before) & 0xFFFF == thrown, (self.settings, items, thrown)
        return want


def routes():
    return {TX: 0, RX: 1}


def plain(data, silence=0):
    """Bytes without a pause, after a silence."""
    return [(b, silence if i == 0 else 0) for i, b in enumerate(data)]


# ---------------------------------------------------------------------------
# Every way of cutting, both directions
# ---------------------------------------------------------------------------
def with_crc(data):
    crc = modbus_crc(data)
    return bytes(data) + bytes((crc & 0xFF, crc >> 8))


PRESETS = {
    "modbus": (lib.modbus_rtu(1_000_000),          # above 19,200 baud a frame ends after 750 us: 750 bit times
               plain(with_crc(b"\x01\x03\x00\x00\x00\x02")) + plain(with_crc(b"\x02\x06\x00\x01\x12\x34"), 760)),
    "lines": (dict(lib.TEXT_LINES, baud=1_000_000), plain(b"one\r\ntwo\r\n\r\n")),
    "fixed": (dict(lib.FIXED_LENGTH, baud=1_000_000), plain(bytes(range(16)))),
    "framed": (dict(lib.FRAMED, baud=1_000_000),
               plain(b"noise\xAA\xAA\x55\x03abc\r\n\xAA\x55\x00\r\n\xAA\x55\x09x\r\n")),
}


@cocotb.test()
@cocotb.parametrize(preset=list(PRESETS))
async def use(dut, preset):
    """Every preset: the messages come out one by one, one interrupt each time, and a message goes out."""
    settings, items = PRESETS[preset]
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, **settings)
        board = Board()
        board.interrupts(events=1)
        chip.spawn(device.UartChecker(chip.wire(TX), chip.report, bench.cfg).run())
        chip.spawn(device.UartChecker(chip.wire(RX), chip.report, bench.cfg).run())
        await bench.load(board)
        want = await bench.compare(items)
        assert want and all(not m[2] and not m[3] for m in want), want
        listener = chip.spawn(device.UartReceiver(chip.wire(TX), bench.cfg).receive_n(
            6 + 2 * bool(settings.get("crc")), timeout_ns=2e6))
        await bench.host("send", b"answer")
        sent = bytes(f.data for f in await listener)
        assert sent == (with_crc(b"answer") if settings.get("crc") else b"answer"), sent
        await bench.host("flush")
        chip.report.clean()


@cocotb.test()
async def one_interrupt_per_message(dut):
    """The interrupt pin rises when a message is complete, not before."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, end=b"\n")
        board = Board()
        board.interrupts(events=1)
        await bench.load(board)
        irq = chip.host_pins[3]
        for message in (b"abc\n", b"d\n"):
            await bench.send(plain(message[:-1]))
            await delay(30_000)
            assert not irq.read()
            await bench.send(plain(message[-1:]))
            await chip.wait_irq(100_000)
            assert [m.data for m in await bench.host("receive")] == [message]
            assert not irq.read()


# ---------------------------------------------------------------------------
# Random rules and random streams against the oracle
# ---------------------------------------------------------------------------
def random_rules(rng, extra, baud):
    s = dict(baud=baud, data_bits=rng.choice((7, 8, 8, 8)), parity=rng.choice(lib.PARITIES),
             stop_bits=rng.choice((1, 1, 2)))
    top = (1 << s["data_bits"]) - 1

    def pattern():
        alphabet = rng.choice(([0x55, top & 0xAA], [0x0D, 0x0A], [rng.randint(0, top) for _ in range(3)],
                               [0x21, 0x31, 0x22]))      # the last: bytes that share a nibble
        return bytes(rng.choice(alphabet) for _ in range(rng.choice((1, 2, 2, 3, 4))))
    s["start"] = pattern() if rng.random() < 0.45 else b""
    s["end"] = pattern() if rng.random() < 0.4 else b""
    first = len(s["start"])
    s["maximum"] = rng.randint(first + 3, first + 14)
    kind = rng.choice((None, None, "fixed", "field", "field"))
    if kind == "fixed":
        s["length"] = rng.randint(first + 1, s["maximum"])
    elif kind == "field":
        size = rng.choice((1, 2))
        at = rng.randint(first, min(first + 3, s["maximum"] - size))
        s["length"] = dict(at=at, size=size, order=rng.choice(("big", "little")), add=rng.randint(-3, at + size + 3))
    if rng.random() < 0.6:
        s["timeout"] = rng.choice((4, 5, 11, 16.5, 22, 38.5))
    if s["data_bits"] == 8 and rng.random() < 0.25:
        s["crc"] = True
    if s.get("timeout"):
        bit = HZ / baud
        frame = 1 + s["data_bits"] + (s["parity"] != "none") + s["stop_bits"]
        room = s["timeout"] - frame - (512 + lib.PAUSE_SLACK) / bit - 1        # bit times left for a pause
        if room > 1 and extra.random() < 0.7:
            s["pause"] = extra.uniform(1, room)
    return s


def random_items(rng, extra, s, count):
    """Bytes with silences. Starts and ends, whole and cut short, length fields that fit and that do not, silences
    just under and just over the limit, and bytes with errors."""
    top = (1 << s.get("data_bits", 8)) - 1
    start, end, field = s["start"], s["end"], s.get("length")
    data = bytearray()
    while len(data) < count:
        what = rng.random()
        if start and what < 0.3:
            data += start if what < 0.22 else start[:rng.randint(1, len(start))]
            if isinstance(field, dict):
                size = field.get("size", 1)
                data += bytes(rng.randint(0, top) for _ in range(field["at"] - len(start)))
                value = rng.choice((rng.randint(0, 12), rng.randint(0, 12), 0, top, 0x0102))
                data += (value & (1 << 8 * size) - 1).to_bytes(size, field.get("order", "big"))
        elif end and what < 0.5:
            data += end if what < 0.45 else end[:rng.randint(1, len(end))]
        elif what < 0.65:
            data += bytes(rng.choice((0, 1, 2, 5, 9)) for _ in range(rng.randint(1, 3)))
        elif s.get("crc") and what < 0.75:
            data += with_crc(bytes(rng.randint(0, top) for _ in range(rng.randint(0, 4))))
        else:
            data.append(rng.randint(0, top))
    items, wrong = [], None
    for byte in data[:count]:
        byte &= top
        silence = 0
        if rng.random() < 0.25:
            limit = s.get("timeout")
            if limit:
                bit = HZ / s["baud"]
                near = rng.choice((8, 30, 120)) / bit       # clocks: how far from the limit
                over = limit + LATE / bit + near
                silence = rng.choice((limit - near, over, over, rng.uniform(0, limit - near), 2 * limit + 3))
                pause = s.get("pause")
                if pause:                                   # around the limit of the mark, too
                    marked = pause + MARKED / bit
                    silence = extra.choice((silence, pause - near, marked + near))
                    if pause < silence < marked:
                        silence = marked
            else:
                silence = rng.uniform(0, 30)
            if wrong == "framing" and silence >= 1:     # the device adds a low bit: the line is busy that long
                silence -= 1
        kind = rng.random()
        wrong = "framing" if kind < 0.04 else "parity" if kind < 0.09 and s["parity"] != "none" else None
        items.append((byte, silence, wrong))
    return items


def closed(bench, items):
    """items, with bytes added until no message is open, which only matters without a timeout."""
    probe, at = [], 0.0
    for byte, silence, wrong in items:
        at += silence * bench.bit_ns
        probe.append((byte, at, wrong == "parity", wrong == "framing"))
        at += bench.frame_ns() + (bench.bit_ns if wrong == "framing" else 0)
    extra = []
    while bench.oracle(probe)[2]:
        extra.append((0, 0, None))
        probe.append((0, at, False, False))
        at += bench.frame_ns()
    return items + extra


async def random_part(dut, part, streams, bauds=(250_000, 500_000, 1_000_000)):
    rng, extra = random.Random(1000 + part), random.Random(2000 + part)     # extra: what came later, the pause
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=bauds[0])
        await bench.load()
        cut_by = {}
        for _ in range(streams):
            rules = random_rules(rng, extra, rng.choice(bauds))
            # all the rules, and the line settings, change while the thread runs
            await bench.host("configure", **rules)
            bench.settings = rules
            bench.use(rules)
            await delay(3 * bench.bit_ns + 5_000)
            items = closed(bench, random_items(rng, extra, rules, rng.randint(6, 28)))
            for message in await bench.compare(items):
                cut_by[message[1]] = cut_by.get(message[1], 0) + 1
        chip.report.clean()
        print(f"random part {part}: {streams} streams, messages by reason {cut_by}", flush=True)
        return cut_by


@cocotb.test(skip=model_only)
@cocotb.parametrize(part=list(range(12)))
async def random_streams(dut, part):
    """300 streams with random rules, in 12 parts."""
    cut_by = await random_part(dut, part, 25)
    assert set(cut_by) == set(lib.REASONS.values()), cut_by


@cocotb.test()
async def random_short(dut):
    """A few random streams, also for the RTL."""
    await random_part(dut, 99, 5, bauds=(1_000_000,))


@cocotb.test(skip=model_only)
async def resync(dut):
    """A false start and the real one overlap: AA 55 in AA AA 55, and a pattern that repeats itself."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, start=b"\xAA\x55", length=4)
        await bench.load()
        want = await bench.compare(plain(b"\xAA\xAA\x55\x01\x02\x55\xAA\x55\x03\x04\xAA"))
        assert [m[0] for m in want] == [b"\xAA\x55\x01\x02", b"\xAA\x55\x03\x04"], want
        rules = dict(baud=1_000_000, start=b"\x11\x11\x22\x11", length=6)
        await bench.host("configure", **rules)
        bench.settings = rules
        want = await bench.compare(plain(b"\x11\x11\x11\x22\x11\x22\x11" + b"\x11\x11\x22\x11\x07\x08"))
        assert len(want) == 2, want


@cocotb.test()
async def errors(dut):
    """Framing and parity errors, a length that cannot be and a wrong CRC: delivered and marked."""
    async with Chip(dut, routes()) as chip:
        rules = dict(baud=1_000_000, parity="even", start=b"\x7E", length=dict(at=1, add=2), maximum=8, end=b"\x0A",
                     crc=True)
        bench = Bench(chip, **rules)
        await bench.load()
        good = b"\x7E\x05" + with_crc(b"\x05")[1:]
        items = (plain(b"\x7E\x03\x01\x02\x03") + [(0x7E, 0, "parity"), (3, 0), (1, 0), (2, 0), (3, 0)]
                 + [(0x7E, 0), (3, 0, "framing"), (1, 0), (2, 0), (3, 0)]
                 + plain(b"\x7E\x40\x0A") + plain(b"\x7E\x00" + with_crc(b"\x01\x0A")) + plain(good + b"\x0A"))
        want = await bench.compare(items)
        assert [m for m in want if m[3]] and [m for m in want if m[2]] and [m for m in want if m[4]], want


# ---------------------------------------------------------------------------
# The silence
# ---------------------------------------------------------------------------
async def joins(bench, gap):
    """Whether two bytes with this silence between them, in bit times, make one message."""
    await bench.send([(0x55, 0), (0x0F, gap)])
    await bench.settle()
    seen = await bench.host("receive")
    assert [m.reason for m in seen] == ["timeout"] * len(seen) and len(seen) in (1, 2), seen
    return len(seen) == 1


SILENCES = [(7_330, 38.5, "none", 1), (9_600, 38.5, "even", 1), (115_200, 16.5, "none", 2),
            (115_200, 38.5, "even", 1), (1_000_000, 11, "none", 1), (3_000_000, 38.5, "none", 1)]


@cocotb.test(skip=model_only)
@cocotb.parametrize((("baud", "timeout", "parity", "stop_bits"), SILENCES))
async def silence(dut, baud, timeout, parity, stop_bits):
    """At the limit the bytes are joined, and LATE clocks over it they are not, whatever the thread is doing when
    they come: 40 phases of each."""
    rng = random.Random(baud)
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, timeout=timeout, parity=parity, stop_bits=stop_bits)
        await bench.load()
        bit = HZ / baud                                     # clocks
        for gap, joined in ((timeout, True), (timeout + LATE / bit, False)):
            for i in range(40):
                await delay(rng.uniform(0, 20_000))
                assert await joins(bench, gap) == joined, (gap, joined, i)
        print(f"silence {baud} baud, limit {timeout} bits: joined at the limit, cut {LATE} clocks "
              f"({LATE / bit:.3f} bits) over it", flush=True)


@cocotb.test(skip=model_only)
async def silence_while_sending(dut):
    """The same while a long message leaves."""
    rng = random.Random(5)
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, timeout=16.5)
        await bench.load()
        for gap, joined in ((16.5, True), (16.5 + LATE_SENDING / 60, False)):
            for i in range(30):
                await bench.host("send", bytes(200))
                await delay(rng.uniform(0, 100_000))
                assert await joins(bench, gap) == joined, (gap, joined, i)
                await bench.host("flush")


@cocotb.test()
async def silence_short(dut):
    """Just under and just over the limit, also for the RTL."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, timeout=16.5)
        await bench.load()
        want = await bench.compare([(1, 0), (2, 16.25), (3, 16.75), (4, 0), (5, 16.25), (6, 16.75)])
        assert [m[0] for m in want] == [b"\x01\x02", b"\x03\x04\x05", b"\x06"], want


@cocotb.test(skip=model_only)
async def long_silence(dut):
    """A limit far beyond one deadline of the chip: 20,000 bit times at 115,200 baud, 174 ms."""
    async with Chip(dut, routes(), host_hz=None) as chip:
        bench = Bench(chip, baud=115_200, timeout=2000)
        await bench.load()
        want = await bench.compare([(1, 0), (2, 1999.5), (3, 2000.5)])
        assert [m[0] for m in want] == [b"\x01\x02", b"\x03"], want


async def one_silence(bench, data, over, trials, sending=False):
    """Messages with one silence at a random place, just under the limit or `over` clocks above it."""
    rng = random.Random(trials + int(over))
    timeout, bit = bench.settings["timeout"], HZ / bench.settings["baud"]      # bit in clocks
    for _ in range(trials):
        at = rng.randrange(1, len(data))
        silence = timeout + over / bit if rng.random() < 0.6 else timeout - 6 / bit
        if sending:
            await bench.host("send", bytes(150))
        await delay(rng.uniform(0, 20_000))
        await bench.compare(plain(data[:at]) + plain(data[at:], silence) + plain(data, 2 * timeout + 12))
        if sending:
            await bench.host("flush")


# all the rules: the longest way through the program
LONG_RULES = dict(parity="even", start=b"\x01\x02\x03\x04", end=b"\r\r\r\n", length=dict(at=4, size=2, add=9),
                  maximum=40)
LONG_MESSAGE = b"\x01\x02\x03\x04\x00\x05ab\r\r\r\n"


@cocotb.test()
@cocotb.parametrize(sending=[False, True])
async def smallest_timeout(dut, sending):
    """A timeout that the thread cannot keep is refused. At the smallest one of 1 Mbaud the limit holds."""
    for baud, timeout in ((1_000_000, 3.5), (2_000_000, 2), (3_000_000, 11)):
        try:
            lib.bank(lib.complete(dict(baud=baud, timeout=timeout)), HZ)
        except ValueError as error:
            assert "bit times or more" in str(error), error
        else:
            raise AssertionError("not refused: %d baud, timeout %s" % (baud, timeout))
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, timeout=3.9, **LONG_RULES)
        await bench.load()
        await one_silence(bench, LONG_MESSAGE, (LATE_SENDING if sending else LATE) + 6, 12, sending)


@cocotb.test(skip=model_only)
async def silence_behind(dut):
    """Above 1 Mbaud the thread can be behind: then a byte time more than LATE cuts."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=2_000_000, timeout=11, **LONG_RULES)
        await bench.load()
        await one_silence(bench, LONG_MESSAGE * 3, LATE + 11 * 30 + 6, 60)


@cocotb.test()
async def silence_breaks_start(dut):
    """Start bytes with a silence over the limit between them are no start."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, start=b"\xAA\x55", length=3, timeout=10)
        await bench.load()
        want = await bench.compare([(0xAA, 0), (0x55, 50), (1, 0), (0xAA, 30), (0x55, 0), (2, 0)])
        assert [m[0] for m in want] == [b"\xAA\x55\x02"], want
        want = await bench.compare([(0xAA, 20), (0x55, 9), (3, 0)])          # under the limit it still is one
        assert [m[0] for m in want] == [b"\xAA\x55\x03"], want


def good(messages):
    """What a Modbus station may act on."""
    return [m.data for m in messages if not (m.bad_crc or m.framing or m.parity or m.lost or m.paused)]


@cocotb.test()
async def modbus_times(dut):
    """V1.02: 1.5 and 3.5 characters of 11 bits; above 19,200 baud 750 us and 1.75 ms. A silence over the first
    inside a frame makes it bad, and the second ends it."""
    for baud in (1_200, 9_600, 19_200, 38_400, 115_200, 1_000_000):
        preset = lib.modbus_rtu(baud)
        t15, t35 = (750e-6, 1.75e-3) if baud > 19_200 else (1.5 * 11 / baud, 3.5 * 11 / baud)
        assert abs(preset["pause"] / baud - t15) < 1e-9 and abs(preset["gap"] / baud - t35) < 1e-9, preset
        assert 0 < t35 - preset["timeout"] / baud <= max(1 / baud, 4e-6) + 1e-9, preset
    assert lib.modbus_rtu(9_600, "none")["stop_bits"] == 2
    frame = with_crc(b"\x01\x03\x00\x00\x00\x02")
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, **lib.modbus_rtu(19_200))
        await bench.load()
        for silence, paused in ((16.4, False), (17, True), (30, True)):
            want = await bench.compare(plain(frame[:4]) + plain(frame[4:], silence))
            assert [(m[0], m[6]) for m in want] == [(frame, paused)], (silence, want)
        want = await bench.compare(plain(frame[:4]) + plain(frame[4:], 38.5))       # a sender that leaves just 3.5
        assert [m[0] for m in want] == [frame[:4], frame[4:]], want


@cocotb.test()
async def modbus_frame_end(dut):
    """A frame is not given before 3.5 characters of silence: a host that answers must find the line free."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, **lib.modbus_rtu(19_200))
        await bench.load()
        frame = with_crc(b"\x01\x03\x00\x00\x00\x01")
        await bench.send(plain(frame))
        await delay(30 * bench.bit_ns)
        early = await bench.host("receive")
        assert not early, early
        await delay(15 * bench.bit_ns)
        assert good(await bench.host("receive")) == [frame]


@cocotb.test()
async def modbus_short_separator(dut):
    """Two frames 1 ms apart at 115,200 baud: more than 750 us and less than 1.75 ms. Neither is good."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, **lib.modbus_rtu(115_200))
        await bench.load()
        frame = with_crc(b"\x01\x03\x00\x00\x00\x01")
        await bench.send(plain(frame))
        await delay(1e6)
        await bench.send(plain(frame))
        await delay(3e6)
        got_now = await bench.host("receive")
        assert got_now and not good(got_now), got_now


@cocotb.test()
@cocotb.parametrize((("baud", "timeout", "pause"), [(1_000_000, 38.5, 11), (115_200, 38.5, 16.5), (3_000_000, 77, 20)]))
async def pause_limit(dut, baud, timeout, pause):
    """A silence of `pause` never marks, one MARKED clocks longer does, whatever the thread is doing: also while it
    counts the ticks of the silence."""
    rng = random.Random(baud)
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, timeout=timeout, pause=pause)
        await bench.load()
        over = pause + MARKED / (HZ / baud)
        for i in range(12):
            await delay(rng.uniform(0, 20_000))
            silence, paused = (pause - 8 / (HZ / baud), False) if i % 2 else (over, True)
            want = await bench.compare([(1, 0), (2, 0), (3, silence), (4, 0)])
            assert [(m[0], m[6]) for m in want] == [(b"\x01\x02\x03\x04", paused)], (i, want)


@cocotb.test()
async def pause_stays_in_its_message(dut):
    """The mark goes with its message only: not into the next one, however the first one ended, and nothing of it
    shows as a parity error. Silences before a message and between start bytes do not mark."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, parity="odd", start=b"\xAA\x55", end=b"\n", timeout=38.5, pause=11)
        await bench.load()
        head = plain(b"\xAA\x55", 60)
        for items, paused in ((head + [(1, 0), (2, 25), (10, 0)], [True]),          # ends by a byte
                              (head + [(3, 0), (10, 0)], [False]),
                              (head + [(1, 0), (2, 25)] + head + [(3, 0)], [True, False]),   # ends by the silence
                              (head + [(4, 0)] + plain(b"\xAA\x55", 50) + [(5, 0), (10, 0)], [False, False]),
                              ([(0xAA, 60), (0x55, 25), (6, 0), (7, 0), (10, 0)], [False]),
                              ([(0xAA, 60), (0x55, 25), (6, 25), (10, 0)], [True])):
            want = await bench.compare(items)
            assert [m[6] for m in want] == paused, (items, want)
        rules = dict(baud=1_000_000, parity="odd", length=3, timeout=38.5, pause=11)   # no start bytes
        await bench.host("configure", **rules)
        bench.settings = rules
        for items, paused in (([(1, 60), (2, 25), (3, 0), (4, 0), (5, 0), (6, 0)], [True, False]),
                              ([(1, 60), (2, 0), (3, 0), (4, 25), (5, 0), (6, 0)], [False, False])):
            want = await bench.compare(items)
            assert [m[6] for m in want] == paused, (items, want)


@cocotb.test(skip=model_only)
async def pause_while_sending(dut):
    """The limit of the mark while a long message leaves."""
    rng = random.Random(9)
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, timeout=38.5, pause=11)
        await bench.load()
        for i in range(40):
            await bench.host("send", bytes(200))
            await delay(rng.uniform(0, 100_000))
            silence, paused = (11 - 8 / 60, False) if i % 2 else (11 + (MARKED + LATE_SENDING - LATE) / 60, True)
            want = await bench.compare([(1, 0), (2, 0), (3, silence), (4, 0)])
            assert [(m[0], m[6]) for m in want] == [(b"\x01\x02\x03\x04", paused)], (i, want)
            await bench.host("flush")


# ---------------------------------------------------------------------------
# Rates, clock errors and neighbours
# ---------------------------------------------------------------------------
def add_noise(board):
    """Threads 1 to 3 use the bus in each instruction, in another group."""
    code = assemble("top:\n" + "ld r0, [0]\n" * 255 + "jmp top\n")
    for thread in (1, 2, 3):
        board.thread(thread, code, group=1)


# With a program in every thread: the second half of the pages of two of them
NOISY_MEMORY = dict(rx=(0x180, 128), tx=(0x280, 128))


@cocotb.test(skip=model_only)
@cocotb.parametrize(
    (("baud", "peer_ppm", "chip_ppm"), [
        (7_330, 23_000, -100), (7_330, -25_000, 100), (115_200, 23_000, -100), (115_200, -25_000, 100),
        (1_000_000, 23_000, -100), (1_000_000, -25_000, 100),
    ]))
async def limits(dut, baud, peer_ppm, chip_ppm):
    """Slowest and fast rate, the clock error of the other end that V.14 allows, the chip at 100 ppm, and every other
    thread on the bus all the time."""
    async with Chip(dut, routes(), ppm=chip_ppm) as chip:
        rules = dict(baud=baud, parity="odd", start=b"\xA5", end=b"\r\n", timeout=16.5, maximum=12, crc=True)
        bench = Bench(chip, peer_ppm=peer_ppm, where=NOISY_MEMORY, **rules)
        checker = device.UartChecker(chip.wire(TX), chip.report, bench.cfg)
        chip.spawn(checker.run())
        board = Board()
        add_noise(board)
        await bench.load(board)
        body = with_crc(b"\x00\xFF\x55")
        items = (plain(b"\x07\xA5" + body) + plain(b"\xA5" + body, 20) + plain(b"\xA5ab\r\n", 20)
                 + plain(b"\xA5" + bytes(range(11))) + plain(b"\xA5z", 20))
        await bench.compare(items)
        listener = chip.spawn(device.UartReceiver(chip.wire(TX), bench.cfg, Timebase(peer_ppm)).receive_n(
            5, timeout_ns=30 * bench.frame_ns() + 2e6))
        await bench.host("send", b"\x80\x7F\x01")
        assert bytes(f.data for f in await listener) == with_crc(b"\x80\x7F\x01")
        await bench.host("flush")
        chip.report.clean()


async def edges_of_send(dut, noise, baud):
    """Times of the edges that a message makes on the wire."""
    edges = []
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, where=NOISY_MEMORY, gap=25, maximum=100)
        board = Board()
        if noise:
            add_noise(board)
        await bench.load(board)

        async def record():
            while True:
                await ValueChange(bench.wire_tx.wire)
                edges.append(get_sim_time("ns"))
        chip.spawn(record())
        await bench.host("send", bytes(range(40, 80)))
        await bench.host("flush")
        await delay(2 * bench.frame_ns())
        chip.report.clean()
    return [round(e - edges[0], 1) for e in edges]


@cocotb.test(skip=model_only)
@cocotb.parametrize(baud=[115_200, 3_000_000])
async def neighbours(dut, baud):
    """The bytes of a message leave at the same times with and without busy neighbours, and without a gap."""
    alone = await edges_of_send(dut, False, baud)
    crowded = await edges_of_send(dut, True, baud)
    assert len(alone) > 100 and alone == crowded, [p for p in zip(alone, crowded) if p[0] != p[1]][:5]


@cocotb.test()
async def elsewhere(dut):
    """No fixed place: thread 3 with line unit 0, another group, other pins and another clock."""
    async with Chip(dut, {"uio5": 0, "ui6": 1}, hz=50_000_000) as chip:
        chip.pull("uio5")
        chip.pull("ui6")
        cfg = device.UartConfig(baud=500_000)
        peer = device.UartTransmitter(chip.wire("ui6", 0), cfg)
        peer.idle()
        chip.spawn(device.UartChecker(chip.wire("uio5"), chip.report, cfg).run())
        listener = chip.spawn(device.UartReceiver(chip.wire("uio5"), cfg).receive_n(3, timeout_ns=5e6))
        board = Board()
        port = lib.add(board, threads=(3,), unit=0, group=2, pins=("uio5", "ui6"), hz=50_000_000, baud=500_000,
                       start=b"#", timeout=22)
        await chip.load(board)
        await delay(20_000)

        def talk(link):
            line = lib.Messages(link, port)
            line.send(b"abc")
            return line
        line = await chip.host(talk)
        await peer.send_bytes(b"?#xyz")
        assert bytes(f.data for f in await listener) == b"abc"
        await delay(100_000)
        seen = await chip.host(lambda _: line.receive())
        assert [(m.data, m.reason) for m in seen] == [(b"#xyz", "timeout")], seen
        assert await chip.host(lambda _: line.dropped()) == 1
        chip.report.clean()


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------
@cocotb.test()
@cocotb.parametrize(baud=[1_000_000, 3_000_000])
async def send(dut, baud):
    """No gap inside a message, and at least `gap` of silence between two, also if the next one is ready."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=baud, parity="even", gap=38.5)
        checker = device.UartChecker(chip.wire(TX), chip.report, bench.cfg)
        chip.spawn(checker.run())
        await bench.load()
        messages = [bytes(range(30)), b"\x00", b"\x55" * 12]
        for message in messages:
            await bench.host("send", message)
        await bench.host("flush")
        await delay(3 * bench.frame_ns())
        frames = checker.frames
        assert bytes(f.data for f in frames) == b"".join(messages), frames
        ends, starts = [], [f.start_ns for f in frames]
        first = 0
        for message in messages:
            inside = [b - a for a, b in zip(starts[first:], starts[first + 1:first + len(message)])]
            assert all(abs(d - bench.frame_ns()) < 0.1 * bench.bit_ns for d in inside), inside
            first += len(message)
            ends.append(starts[first - 1] + bench.frame_ns())
        gaps = [starts[sum(map(len, messages[:i]))] - ends[i - 1] for i in (1, 2)]
        print(f"silence after a message at {baud} baud: {[round(g / bench.bit_ns, 2) for g in gaps]} bits", flush=True)
        assert all(g >= 38.5 * bench.bit_ns for g in gaps), gaps
        chip.report.clean()


@cocotb.test(skip=model_only)
async def long_message(dut):
    """The longest messages: 512 bytes received, the whole ring; 256 sent."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, maximum=512)
        await bench.load()
        data = bytes((7 * i) & 0xFF for i in range(512))
        want = await bench.compare(plain(data))
        assert [(len(m[0]), m[1]) for m in want] == [(512, "maximum")], want
        await bench.host("configure", gap=38.5, timeout=11)     # 256 bytes fill the buffer: the silence goes apart
        receiver = device.UartReceiver(chip.wire(TX), bench.cfg)
        listener = chip.spawn(receiver.receive_n(258, timeout_ns=1e7))
        await bench.host("send", data[:256])
        await bench.host("send", b"ok")
        frames = await listener
        assert bytes(f.data for f in frames) == data[:256] + b"ok"
        assert frames[256].start_ns - frames[255].start_ns - bench.frame_ns() >= 38.5 * bench.bit_ns


@cocotb.test()
async def silence_in_pieces(dut):
    """A silence that does not fit in the buffer of the message goes in pieces: nothing behind it is written."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, where=dict(rx=(0x200, 64), tx=(0x100, 32)), baud=1_000_000, maximum=32, gap=1750)
        checker = device.UartChecker(chip.wire(TX), chip.report, bench.cfg)
        chip.spawn(checker.run())
        await bench.load()
        await chip.host(lambda link: link.write(0, 0x120, [0xBEEF]))
        for message in (b"hello", b"again"):
            await bench.host("send", message)
        await bench.host("flush")
        await delay(3 * bench.frame_ns())
        assert await chip.read(0, 0x120) == 0xBEEF
        frames = checker.frames
        assert bytes(f.data for f in frames) == b"helloagain", frames
        assert frames[5].start_ns - frames[4].start_ns - bench.frame_ns() >= 1750 * bench.bit_ns
        chip.report.clean()


# ---------------------------------------------------------------------------
# New rules while messages come
# ---------------------------------------------------------------------------
@cocotb.test(skip=model_only)          # only the model has a host without an SPI port
async def configure_fast_host(dut):
    """A host much faster than the thread: when it sees the new bank, what goes with it is there."""
    rng = random.Random(3)
    async with Chip(dut, routes(), host_hz=None) as chip:
        bench = Bench(chip, baud=1_000_000, length=2)
        await bench.load()
        for i in range(12):
            length = bench.settings["length"]
            await bench.compare(plain(bytes(range(length))))
            await delay(rng.uniform(0, 2_000))
            await bench.host("configure", length=5 - length)
            bench.settings = dict(bench.settings, length=5 - length)
            assert await bench.host("receive") == [], i


@cocotb.test()
async def configure_too_early(dut):
    """An open message that does not end in `patience`: TimeoutError, and the new rules come after it all the same,
    for the thread and for the host."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, length=4)
        await bench.load()
        bench.line.patience = 2
        await bench.send(plain(b"ab"))
        for _ in range(2):                       # asked, and asked again
            try:
                await bench.host("configure", start=b"#", length=3)
            except TimeoutError:
                pass
            else:
                raise AssertionError("no TimeoutError with a message open")
        await bench.send(plain(b"cd"))
        await delay(30_000)
        assert [m.data for m in await bench.host("receive")] == [b"abcd"]
        bench.settings = dict(bench.settings, start=b"#", length=3)
        await bench.compare(plain(b"#ef#gh"))


# ---------------------------------------------------------------------------
# Several waiting, full queue, full ring, lost bytes
# ---------------------------------------------------------------------------
@cocotb.test(skip=model_only)
async def queue_full(dut):
    """32 messages wait. More are counted, and the next one that fits comes whole."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, length=2)
        await bench.load()
        await bench.send(plain(bytes(range(80))))
        await bench.settle()
        seen = await bench.host("receive")
        assert [m.data for m in seen] == [bytes((i, i + 1)) for i in range(0, 64, 2)], seen
        assert await bench.host("missed") == 8
        await bench.compare(plain(b"ab"))


@cocotb.test(skip=model_only)
async def ring_full(dut):
    """A ring of 64 words: the message that does not fit is cut and says lost, the queue goes on."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, end=b"\n", maximum=60, where=dict(rx=(0x200, 64)))
        await bench.load()
        messages = [bytes(range(11, 51)) + b"\n", bytes(range(60, 100)) + b"\n", b"x\n"]
        await bench.send(plain(b"".join(messages)))
        await bench.settle()
        seen = await bench.host("receive")
        assert [(m.data, m.reason, m.lost) for m in seen] == [
            (messages[0], "end", False), (messages[1][:23], "end", True), (b"", "end", True)], seen
        for _ in range(4):                       # the ring wraps
            await bench.compare(plain(bytes(range(60, 100)) + b"\n"))


@cocotb.test(skip=model_only)
async def overrun(dut):
    """Bytes faster than the thread: the message says lost, and the one after a good stretch does not."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=3_750_000, start=b"\x01", end=b"\r\n", timeout=38.5, crc=True, maximum=40)
        await bench.load()
        await bench.send(plain(b"\x01" + bytes(range(30)) + b"\r\n"))
        await bench.settle()
        seen = await bench.host("receive")
        assert seen and seen[0].lost, seen
        rules = dict(baud=500_000, end=b"\n")
        await bench.host("configure", **rules)
        bench.settings = rules
        bench.use(rules)
        await delay(20_000)
        await bench.compare(plain(b"ok\n"))


@cocotb.test(skip=model_only)
async def reconfigure(dut):
    """The host changes rules and rate while another protocol runs. An open message ends by the old rules, and
    messages that wait keep their start bytes."""
    async with Chip(dut, routes()) as chip:
        old = dict(baud=115_200, start=b"\x02", end=b"\x03")
        bench = Bench(chip, where=dict(rx=(0x300, 256)), **old)     # thread 2 has a program
        board = Board()
        board.thread(2, assemble("top:\nadd r0, r0\nld r1, [1]\nst r1, [1]\njmp top\n"), data={1: 7}, group=2)
        await bench.load(board)
        await bench.send(plain(b"\x02one\x03\x02tw"))

        async def rest():
            await delay(3 * bench.frame_ns())
            await bench.send(plain(b"o\x03"))
        sender = chip.spawn(rest())
        new = dict(baud=115_200, start=b"\x10\x02", end=b"\x03")
        await bench.host("configure", **new)
        await sender
        bench.settings = new
        await bench.send(plain(b"\x02no\x10\x02yes\x03"))
        await bench.settle()
        seen = await bench.host("receive")
        assert [m.data for m in seen] == [b"\x02one\x03", b"\x02two\x03", b"\x10\x02yes\x03"], seen
        new = lib.modbus_rtu(7_330)
        await bench.host("configure", **new)
        bench.settings = new
        bench.use(new)
        await delay(2 * bench.bit_ns)
        await bench.compare(plain(with_crc(b"\x01\x02\x03")))
        assert await chip.read(0, 0x201) == 7                # the other thread was never stopped


# ---------------------------------------------------------------------------
# Highest rates
# ---------------------------------------------------------------------------
# way of cutting -> (rules, one short message, silence before each one)
WAYS = {
    "end": (dict(end=b"\n"), b"a\n", 0),
    "start": (dict(start=b"\xAA\x55", length=3), b"\xAA\x55\x01", 0),
    "fixed": (dict(length=1), b"a", 0),
    "field": (dict(length=dict(at=0, add=1)), b"\x01a", 0),
    "maximum": (dict(maximum=1), b"a", 0),
    "timeout": (dict(timeout=22), b"a", 22),      # and LATE clocks more
    "all": (dict(start=b"\x01\x02\x03\x04", end=b"\r\n", length=dict(at=4, add=7), timeout=22, maximum=40, crc=True,
                 parity="even"), b"\x01\x02\x03\x04\x00\r\n", 0),
}
# div of the fastest rate of each way
FASTEST = dict(end=40, start=36, fixed=44, field=40, maximum=48, timeout=16, all=30)
FASTEST_DUPLEX = 36
DIVS = (120, 80, 60, 52, 48, 44, 40, 36, 32, 30, 28, 26, 24, 22, 20, 18, 16)


async def works(dut, way, div, sending=False):
    """30 short messages without a pause, from an end 2.3 % fast. None if all is right."""
    rules, message, gap = WAYS[way]
    async with Chip(dut, routes(), host_hz=None) as chip:
        bench = Bench(chip, peer_ppm=23_000, baud=HZ / div, **rules)
        await bench.load()
        pause = gap and 1.03 * (gap + LATE / div)      # the limit is in bit times of the chip
        items = [item for _ in range(30) for item in plain(message, pause)]
        if sending:
            wire = device.UartReceiver(chip.wire(TX), bench.cfg)
            count = 100 + 2 * bool(rules.get("crc"))
            listener = chip.spawn(wire.receive_n(count, timeout_ns=1e7))
            await bench.host("send", bytes(100))
        try:
            await bench.compare(items)
        except AssertionError as error:
            return "received: " + str(error)[:60]
        if sending:
            starts = [f.start_ns for f in await listener]
            worst = max(b - a for a, b in zip(starts, starts[1:]))
            if worst > bench.frame_ns() + 0.5 * bench.bit_ns:
                return "gap of %.1f bits while sending" % ((worst - bench.frame_ns()) / bench.bit_ns)


async def search(dut, way, sending=False):
    best = None
    for div in DIVS:
        why = await works(dut, way, div, sending)
        if why:
            break
        best = div
    print(f"fastest, {way}{', while sending' if sending else ''}: {HZ / best / 1e6:.3f} Mbaud (div {best}), fails at "
          f"div {div if why else 'none'}: {why}", flush=True)
    return best


@cocotb.test(skip=model_only)
@cocotb.parametrize(way=list(WAYS))
async def fastest(dut, way):
    """Raises the rate until short messages without a pause fail."""
    best = await search(dut, way)
    assert best == FASTEST[way], best


@cocotb.test(skip=model_only)
async def fastest_duplex(dut):
    """The same with all the rules, while a message leaves: received right and sent without a gap."""
    best = await search(dut, "all", sending=True)
    assert best == FASTEST_DUPLEX, best


def sizes():
    """(LUTs, program words)"""
    luts = int(compile_file(lib.FABRIC).report.split("/")[0])
    return luts, len(assemble((HERE / "uart_messages.s").read_text()).words)


@cocotb.test(skip=model_only)
async def host_rate(dut):
    """What the host needs to take one short message, with its SPI port at 8 MHz."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, length=2)
        await bench.load()
        await bench.send(plain(bytes(60)))
        await bench.settle()
        start = get_sim_time("ns")
        assert len(await bench.host("receive")) == 30
        print(f"host: {(get_sim_time('ns') - start) / 30_000:.1f} us for each message of 2 bytes", flush=True)


@cocotb.test(skip=model_only)
async def readme_numbers(dut):
    text = " ".join((HERE / "README.md").read_text().split())
    claim = "%d LUTs, %d program words" % sizes()
    assert claim in text, claim


# ---------------------------------------------------------------------------
# Negative controls: a fault has to be caught
# ---------------------------------------------------------------------------
@cocotb.test()
async def wrong_constant(dut):
    """One constant of the program is wrong: the table of the high nibbles of start and end bytes, one word off."""
    right = lib.assemble
    lib.assemble = lambda text, name: right(text.replace(".equ B_HIGH, 40", ".equ B_HIGH, 41"), name)
    try:
        async with Chip(dut, routes()) as chip:
            bench = Bench(chip, baud=1_000_000, end=b"\r\n", timeout=16.5)
            await bench.load()
            try:
                await bench.compare(plain(b"ab\r\ncd\r\n"))
            except AssertionError as error:
                print("caught:", str(error)[-160:], flush=True)
            else:
                raise AssertionError("the wrong constant was not seen")
    finally:
        lib.assemble = right


@cocotb.test()
async def wrong_rule(dut):
    """The chip is given a length field one off what the oracle has."""
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, length=dict(at=0, add=2), timeout=16.5)
        await bench.load()
        bench.settings = dict(bench.settings, length=dict(at=0, add=1))
        try:
            await bench.compare(plain(b"\x02abc"))
        except AssertionError as error:
            print("caught:", str(error)[-160:], flush=True)
        else:
            raise AssertionError("the wrong rule was not seen")


@cocotb.test(skip=model_only)
async def readme(dut):
    """The use in README.md, as written."""
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, routes()) as chip:
        chip.pull(TX)
        chip.pull(RX)
        cfg = device.UartConfig(baud=19_200, parity="even")
        peer = device.UartTransmitter(chip.wire(RX, 0), cfg)
        peer.idle()
        chip.spawn(device.UartChecker(chip.wire(TX), chip.report, cfg).run())
        listener = chip.spawn(device.UartReceiver(chip.wire(TX), cfg).receive_n(8, timeout_ns=5e7))
        reply = with_crc(b"\x01\x03\x02\x00\x2A")

        async def answer():
            await listener
            await delay(3e6)
            await peer.send_bytes(reply)
        chip.spawn(answer())
        printed = []
        await chip.host(lambda link: exec(code, {"link": link, "print": lambda *a: printed.extend(a)}))
        assert bytes(f.data for f in await listener) == with_crc(b"\x01\x03\x00\x00\x00\x01")
        assert reply in printed, printed
        chip.report.clean()


@cocotb.test(skip=model_only)
async def rates(dut):
    """add() and configure() refuse what the line unit cannot do, and a change of rate that they take works."""
    for wrong, says in ((dict(baud=0), "7327 to 5000000"), (dict(baud=-9600), "7327 to 5000000"),
                        (dict(baud=7_000), "7327 to 5000000"), (dict(baud=6_000_000), "7327 to 5000000"),
                        (dict(baud=4_800_000), "4615385 and 5000000"), (dict(data_bits=6), "7 or 8"),
                        (dict(parity="mark"), "none, even or odd"), (dict(stop_bits=1.5), "1 or 2"),
                        (dict(threads=(0, 1)), "0 to 3"), (dict(threads=(4,)), "0 to 3"), (dict(unit=2), "0 or 1"),
                        (dict(pins=("uio0",)), "(tx, rx)"), (dict(pins=("uio0", "uo1")), "(tx, rx)")):
        try:
            lib.add(Board(), **wrong)
        except ValueError as error:
            assert says in str(error), (wrong, str(error))
        else:
            raise AssertionError(f"accepted: {wrong}")
    async with Chip(dut, routes()) as chip:
        rules = dict(end=b"\n")
        bench = Bench(chip, baud=115_200, **rules)
        await bench.load()
        for baud in (0, 4_800_000, 6_000_000):
            try:
                await bench.host("configure", baud=baud, **rules)
            except ValueError as error:
                print(f"noticed: {error}", flush=True)
            else:
                raise AssertionError(f"configure accepted {baud}")
        # the first one: nothing has been harmed. 9,600 has DIV in half bits. The others are within what the rule allows
        for baud in (115_200, 9_600, 1_000_000, 460_800):
            bench.settings = dict(rules, baud=baud)
            await bench.host("configure", **bench.settings)
            bench.use(bench.settings)
            await delay(20 * bench.bit_ns)
            await bench.compare(plain(b"hello\n"))
            wire = chip.spawn(device.UartReceiver(chip.wire(TX), bench.cfg).receive_n(3, timeout_ns=1e7))
            await bench.host("send", b"ok\n")
            assert bytes(f.data for f in await wire) == b"ok\n"
            await bench.host("flush")
        chip.report.clean()


@cocotb.test()
async def restart_old_rxf(dut):
    """A byte received while stopped leaves LU.RXF set; restart must drop it rather than corrupting the next message."""
    from quartet import isa
    async with Chip(dut, routes()) as chip:
        bench = Bench(chip, baud=1_000_000, length=4)
        await bench.load()
        await chip.stop(0)
        await bench.peer.send_bytes(b"\x99")
        await delay(5 * bench.bit_ns)
        flags = await chip.read(0, isa.sys_address("FLAGS"))
        assert flags & 0x0200, f"expected LU.RXF set, FLAGS={flags:04x}"
        await chip.start(0)
        await delay(5 * bench.bit_ns)
        await bench.peer.send_bytes(b"ABCD")
        msg, = await bench.host("receive", 1)
        assert msg.data == b"ABCD", msg
        assert await chip.read(0, isa.sys_address("ERR2")) == 0
        chip.report.clean()
