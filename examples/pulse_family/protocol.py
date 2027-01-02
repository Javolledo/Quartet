"""Tests of the family on one chip, with two busy neighbours and the clock of the chip and of the other end off by what
the standards allow. The waves of the other end come from samples.py, written from the standards."""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time

import pulse_family as lib
import samples
from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

RTL = os.getenv("CHIP") == "rtl"                # only the short tests there
# never stops: every turn an instruction, most of them on the bus of the data memory. The pin moves every 27 us
NEIGHBOUR = """
loop:   hi OUT
        ldi r2, 200
up:     ld r0, SYS.TIMEL
        djnz r2, up
        lo OUT
        ldi r2, 200
down:   ld r0, SYS.TIMEL
        djnz r2, down
        jmp loop
"""


class Bench:
    """The chip with its neighbours, wires that somebody can play on, and a record of every edge."""

    def __init__(self, chip, *pins, idle=1, clusters=1):
        self.chip, self.board, self.idle = chip, Board(clusters), idle
        self.edges = {pin: [] for pin in pins}
        for pin in pins:
            chip.pull(pin, idle)
        self.wires = {pin: chip.wire(pin, 0) for pin in pins}
        for thread, pin in ((2, "uo5"), (3, "uo6")):
            self.board.thread(thread, assemble(NEIGHBOUR, pins={"OUT": pin}))

    async def load(self, make_host):
        await self.chip.load(self.board)
        for pin in self.edges:
            self.chip.spawn(self._record(pin))
        self.side = await self.chip.host(make_host)
        await delay(50_000)

    async def _record(self, pin):
        wire = self.chip.wire(pin)
        self.edges[pin].append((get_sim_time("ns"), wire.read()))
        while True:
            await wire.change()
            self.edges[pin].append((get_sim_time("ns"), wire.read()))

    async def run(self, function):
        return await self.chip.host(lambda _: function(self.side))

    async def play(self, pin, steps, ppm=0, jitter_ns=0, seed=1):
        base, wire = Timebase(ppm=ppm, jitter_ns=jitter_ns, seed=seed), self.wires[pin]
        for level, us in steps:
            wire.drive(level)
            await base.wait(us * 1000)

    def check(self, pin, messages, tolerance_us, gaps=()):
        """The wire has exactly these messages, each [(level, us)], every step within the tolerance."""
        seen = [(level, (t1 - t0) / 1000) for (t0, level), (t1, _) in zip(self.edges[pin], self.edges[pin][1:])]
        at = 1                                                          # before the first edge
        for number, steps in enumerate(messages):
            steps = samples.merged(steps)
            if steps[0][0] == seen[0][0]:
                steps = steps[1:]
            last = steps.pop() if steps[-1][0] == seen[0][0] else None  # goes over into the gap
            got = seen[at:at + len(steps)]
            assert len(got) == len(steps), (number, len(got), len(steps))
            for (level, us), (want, length) in zip(got, steps):
                assert level == want and abs(us - length) <= tolerance_us, (number, level, us, want, length)
            at += len(steps) + 1
            assert last is None or at > len(seen) or seen[at - 1][1] >= last[1] - tolerance_us, (number, last)
        assert at >= len(seen), "%d edges too many" % (len(seen) - at)
        return seen

    async def end(self):
        for cluster in range(self.board.n_cluster):
            errors = await self.chip.read(cluster, isa.sys_address("ERR"), 2)
            assert errors == [0, 0], (cluster, errors)
        self.chip.report.clean()


def chip_for(dut, **options):
    return Chip(dut, {"uio0": 0, "uio1": 1, "uo0": 2}, ppm=100, **options)


# -- The limits of pulse_out.s ---------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
async def sender_limits(dut):
    """The shortest steps that the driver takes, in every place of a message: each edge in its clock. One clock pair less is refused."""
    def us(steps):
        return [(level, clocks * 1e6 / lib.HZ) for level, clocks in steps]

    bits = "0110" * 9 + "1"
    table = [(1, 16), (0, 60)], [(1, 52), (0, 24)]                      # a step of 24, the first of a 0 of 16, 76 together
    around = [(1, 16), (0, 72)], [(1, 24), (0, 72)]
    again = [(1, 16), (0, 184)], [(1, 24), (0, 184)]
    cases = [(table, bits, {}), (around, bits, dict(tail=[(1, 72), (0, 72)])), (around, bits, dict(head=[(1, 72), (0, 72)])),
             (table, "", dict(head=[(1, 28), (0, 28)] * 3)), (table, bits, dict(repeat=3, gap=140)),
             (again, "1", dict(repeat=5)), (again, "01", dict(repeat=3, head=[(1, 184), (0, 184)]))]
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", idle=0)
        ports = [lib.add_sender(bench.board, "uio0", *map(us, cases[0][0]), idle=0)]
        await bench.load(lambda link: lib.Sender(link, ports[0]))
        for number, (steps, sent, extra) in enumerate(cases):
            extra = {key: us(value) if key in ("head", "tail") else value for key, value in extra.items()}
            gap = extra.pop("gap", 0)
            words = lib._steps(us(steps[0]), 1, lib.HZ) + lib._steps(us(steps[1]), 1, lib.HZ)
            port = ports[0]._replace(second=min(steps[0][1][1], steps[1][1][1]))
            sender = await chip.host(lambda link: lib.Sender(link, port))
            await chip.host(lambda link: link.write(port.cluster, isa.data_address(port.thread), words))
            before = len(bench.edges["uio0"])
            await chip.host(lambda _: (sender.prepare(sent, gap=gap * 1e6 / lib.HZ, **extra), sender.start(), sender.wait()))
            await delay(5_000)
            message = extra.get("head", []) + [step for bit in sent for step in us(steps[int(bit)])] + extra.get("tail", [])
            message[-1] = message[-1][0], message[-1][1] + gap * 1e6 / lib.HZ
            want = samples.merged(message * extra.get("repeat", 1))
            edges = bench.edges["uio0"][before:]
            seen = [(level, (after - t) / 1000) for (t, level), (after, _) in zip(edges, edges[1:])]
            assert len(seen) == len(want) - 1, (number, len(seen), len(want))
            assert all(a == c and abs(b - d) < 0.002 for (a, b), (c, d) in zip(seen, want)), (number, seen[:9], want[:9])
        await bench.end()

        def refused(function, *args, **kw):
            try:
                function(*args, **kw)
            except ValueError:
                return True
            return False

        for zero, one in (((14, 62), (52, 24)), ((16, 60), (54, 22)), ((16, 58), (52, 24)), ((58, 20), (52, 24))):
            assert refused(lib.add_sender, Board(), "uio0", us([(1, zero[0]), (0, zero[1])]), us([(1, one[0]), (0, one[1])])), (zero, one)
        assert refused(lib.add_sender, Board(), "uio0", [(1, 1), (0, 100_000)], [(1, 2), (0, 100_000)])
        for second, sent, extra in ((70, "1", dict(tail=[(1, 72)])), (72, "1", dict(tail=[(1, 70)])), (72, "1", dict(head=[(1, 70)])),
                                    (72, "", dict(head=[(1, 26)])), (182, "1", dict(repeat=0)), (184, "", dict(repeat=0)),
                                    (184, "1", dict(repeat=2, tail=[(1, 182)])), (184, "1", dict(repeat=2, gap=2))):
            extra = {key: us(value) if key in ("head", "tail") else value for key, value in extra.items()}
            sender.port = ports[0]._replace(second=second)
            assert refused(sender.prepare, sent, **extra), (second, sent, extra)


# -- Sony SIRC -------------------------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
async def sony_remote(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0")
        port = lib.add_sony_remote(bench.board)
        await bench.load(lambda link: lib.SonyRemote(link, port))
        for (command, address, extended, bits), times in zip(samples.SIRC_KEYS, (2, 1, 1)):
            await bench.run(lambda remote: (remote.press(command, address, extended, bits, times), remote.wait()))
        keys = samples.SIRC_KEYS[:1] + samples.SIRC_KEYS
        seen = bench.check("uio0", [samples.sirc(*key) for key in keys], 1)
        starts = [t for (t, level), (after, _) in zip(bench.edges["uio0"], bench.edges["uio0"][1:])
                  if level == 0 and after - t > 2e6]
        assert len(starts) == 4 and abs(starts[1] - starts[0] - 45e6) < 10_000, (starts, len(seen))
        await bench.end()


@cocotb.test(skip=RTL)
async def sony_receiver(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1")
        port = lib.add_sony_receiver(bench.board)
        await bench.load(lambda link: lib.SonyReceiver(link, port))
        for number, key in enumerate(samples.SIRC_KEYS):
            wave = samples.sirc(*key) + [(1, 5_000)]
            await bench.play("uio1", wave, ppm=(-1) ** number * 50_000, jitter_ns=50_000)
        # the ends: a remote off by 5 %, and a receiver that makes light 5 periods of 40 kHz longer or shorter
        for number, key in enumerate(2 * samples.SIRC_KEYS[1:]):
            wave = samples.through_receiver(samples.sirc(*key), (125, -125)[number // 2])
            await bench.play("uio1", wave + [(1, 5_000)], ppm=(-1) ** number * 50_000)
        early = await bench.run(lambda receiver: receiver.read())                   # the ring has room for 7
        await bench.play("uio1", [(0, 300), (1, 9_000)])                            # a flash of light
        wave = samples.sirc(*samples.SIRC_KEYS[0])
        await bench.play("uio1", wave[:9] + [(1, 9_000)])                           # cut off
        await bench.play("uio1", wave[:6] + [(0, 900)] + wave[7:] + [(1, 9_000)])   # neither a 0 nor a 1
        await bench.play("uio1", wave + [(1, 5_000)])
        keys, bad = await bench.run(lambda receiver: (receiver.read(), receiver.bad))
        want = [*samples.SIRC_KEYS, *2 * samples.SIRC_KEYS[1:], samples.SIRC_KEYS[0]]
        assert early + keys == want and bad == 3, (early, keys, bad)
        await bench.end()


@cocotb.test(skip=RTL)
async def sony_carrier(dut):
    """The LED: 40 kHz while the mark lasts, 96 pulses in the start of 2.4 ms."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", "uo0", idle=0)
        port = lib.add_sony_remote(bench.board, mark=1)
        lib.add_carrier(bench.board, "uio0", "uo0", 40)
        await bench.load(lambda link: lib.SonyRemote(link, port))
        await bench.run(lambda remote: remote.press(*samples.SIRC_KEYS[0], times=1))
        await delay(5_000_000)
        rises = [t for t, level in bench.edges["uo0"] if level]
        start = [t for t in rises if t < rises[0] + 2.5e6]
        assert len(start) in (96, 97) and abs((start[-1] - start[0]) / (len(start) - 1) - 25_000) < 10, len(start)
        highs = [t1 - t0 for (t0, level), (t1, _) in zip(bench.edges["uo0"], bench.edges["uo0"][1:]) if level]
        assert max(highs) < 8_500, max(highs)
        await bench.end()


# -- RC-6 ------------------------------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
async def rc6_remote(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0")
        port = lib.add_rc6_remote(bench.board)
        await bench.load(lambda link: lib.Rc6Remote(link, port))
        keys = [*samples.RC6_KEYS, samples.RC6_KEYS[0]]
        for key in keys:
            await bench.run(lambda remote: (remote.press(*key), remote.wait()))
        bench.check("uio0", [samples.rc6(*key) for key in keys], 1)
        await bench.end()


@cocotb.test(skip=RTL)
async def rc6_receiver(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1")
        port = lib.add_rc6_receiver(bench.board)
        await bench.load(lambda link: lib.Rc6Receiver(link, port))
        for number, key in enumerate(samples.RC6_KEYS):
            await bench.play("uio1", samples.rc6(*key) + [(1, 2_700)], ppm=(-1) ** number * 30_000, jitter_ns=30_000)
        for number, key in enumerate(2 * samples.RC6_KEYS[1:]):                     # as in sony_receiver, at 36 kHz
            wave = samples.through_receiver(samples.rc6(*key), (139, -139)[number // 2])
            await bench.play("uio1", wave + [(1, 2_700)], ppm=(-1) ** number * 30_000)
        early = await bench.run(lambda receiver: receiver.read())
        wave = samples.rc6(*samples.RC6_KEYS[0])
        await bench.play("uio1", wave[:-4] + [(1, 5_000)])                          # cut off
        await bench.play("uio1", wave[:3] + [(1, 660)] + wave[4:] + [(1, 5_000)])   # an edge that no code has
        await bench.play("uio1", wave + [(1, 2_700)])
        keys, bad = await bench.run(lambda receiver: (receiver.read(), receiver.bad))
        want = [key[:4] for key in (*samples.RC6_KEYS, *2 * samples.RC6_KEYS[1:], samples.RC6_KEYS[0])]
        assert early + keys == want and bad == 2, (early, keys, bad)
        await bench.end()


@cocotb.test()
async def rc6_to_itself(dut):
    """Both programs on one wire, and the chip at 6 MHz: short enough for the RTL."""
    async with Chip(dut, {"uio0": 0, "uio1": 0}, hz=6_000_000, host_hz=900_000) as chip:
        bench = Bench(chip, "uio0")
        ports = (lib.add_rc6_remote(bench.board, "uio0", hz=6_000_000),
                 lib.add_rc6_receiver(bench.board, "uio1", thread=1, hz=6_000_000))
        await bench.load(lambda link: (lib.Rc6Remote(link, ports[0]), lib.Rc6Receiver(link, ports[1])))
        await bench.run(lambda both: (both[0].press(*samples.RC6_KEYS[1]), both[0].wait()))
        keys, bad = await bench.run(lambda both: (both[1].read(), both[1].bad))
        assert keys == [samples.RC6_KEYS[1][:4]] and bad == 0, (keys, bad)
        bench.check("uio0", [samples.rc6(*samples.RC6_KEYS[1])], 2)    # a step of pulse_out.s has 2 clocks
        await bench.end()


# -- LED strips ------------------------------------------------------------------------------------------------------
LED_KINDS = {name: getattr(lib, name.upper()) for name in samples.LED_PARTS}


def led_pictures(name):
    return samples.LEDS_W if name == "sk6812" else samples.LEDS


@cocotb.test()
@cocotb.parametrize(kind=[*LED_KINDS])
async def led_strip(dut, kind):
    """Every level inside of what the data sheet of the part allows, and the pause longer than its reset."""
    (high0, low0, high1, low1, reset), colours, kind = samples.LED_PARTS[kind], led_pictures(kind), LED_KINDS[kind]
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", idle=0)
        port = lib.add_led_strip(bench.board, kind=kind)
        await bench.load(lambda link: lib.LedStrip(link, port))
        pictures = [colours, colours[:1]]
        for picture in pictures:
            await bench.run(lambda strip: strip.show(picture))
        await bench.run(lambda strip: strip.wait())
        seen = bench.check("uio0", [samples.ws281x(picture, kind.order, *kind.zero, *kind.one) for picture in pictures],
                           0.02)
        for (level, high), (_, low) in zip(seen[1:-1:2], seen[2:-1:2]):
            assert level == 1 and any(a <= high <= b and (c <= low <= d or low > reset)
                                      for (a, b), (c, d) in ((high0, low0), (high1, low1))), (high, low)
        assert sum(low > reset for level, low in seen[1:-1] if level == 0) == 1
        await bench.end()


@cocotb.test()
@cocotb.parametrize(kind=[*LED_KINDS], end=[0, 1])
async def led_lamps(dut, kind, end):
    """Each part at the two ends of its table, and its shortest reset. A 0 of the SK6812 may last as long as a 1: there
    the chip takes 0.433 us."""
    (high0, low0, high1, low1, reset), colours, name = samples.LED_PARTS[kind], led_pictures(kind), kind
    inside = (0.003, -0.003)[end]
    zero, one = high0[end] + inside, high1[end] + inside
    if name == "sk6812" and end:
        zero = 0.43
    kind = LED_KINDS[name]
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1", idle=0)
        port = lib.add_led_lamps(bench.board, len(colours) - 1, kind=kind)
        await bench.load(lambda link: lib.LedLamps(link, port))
        pictures = [colours[:-1], colours, colours[:2], colours[:1]]        # the second one is for a longer strip
        for picture in pictures:
            wave = samples.ws281x(picture, kind.order, zero, low0[end], one, low1[end])
            await bench.play("uio1", wave[:-1] + [(0, reset + 1)])
        # and a rest that is no reset of this part does not cut a picture in two: 0.8 of it
        wave = samples.ws281x(colours[:2], kind.order, zero, low0[end], one, low1[end])
        half = len(wave) // 2
        await bench.play("uio1", wave[:half - 1] + [(0, 0.8 * reset)] + wave[half:] + [(0, reset)])
        found = await bench.run(lambda lamps: lamps.read())
        assert found == [picture[:len(colours) - 1] for picture in [*pictures, colours[:2]]], found
        await bench.end()


@cocotb.test()
async def led_lamps_restart(dut):
    """Stop thread 0, send a short burst (1 word + reset: LU.RXF and LU.EV0 set, no ERR2), restart, then send a picture."""
    kind = lib.WS2812B_V5
    (high0, low0, high1, low1, reset) = samples.LED_PARTS["ws2812b_v5"]
    colours = [(0x12, 0x34, 0x56), (0x78, 0x9A, 0xBC)]
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1", idle=0)
        port = lib.add_led_lamps(bench.board, 2, kind=kind)
        await bench.load(lambda link: lib.LedLamps(link, port))
        await chip.stop(0)
        # 12 bits + reset -> raises LU.RXF and LU.EV0 without setting ERR2 while stopped
        short = samples.ws281x([(0xAA, 0xBB, 0xCC)], kind.order, high0[0], low0[0], high1[0], low1[0])[:24]
        await bench.play("uio1", short + [(0, reset + 10)])
        assert await chip.read(0, isa.sys_address("ERR"), 2) == [0, 0]
        await chip.start(0)
        await delay(5_000)
        wave = samples.ws281x(colours, kind.order, high0[0], low0[0], high1[0], low1[0])
        await bench.play("uio1", wave[:-1] + [(0, reset + 10)])
        found = await bench.run(lambda lamps: lamps.read())
        assert found == [colours], found
        await bench.end()


@cocotb.test(skip=RTL)
async def led_strip_longest(dut):
    """128 lamps without a pause: each edge in its place while the words change."""
    rng, kind = random.Random(4), lib.WS2812B_V5
    colours = [tuple(rng.randrange(256) for _ in "RGB") for _ in range(128)]
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", idle=0)
        port = lib.add_led_strip(bench.board)
        await bench.load(lambda link: lib.LedStrip(link, port))
        await bench.run(lambda strip: (strip.show(colours), strip.wait()))
        bench.check("uio0", [samples.ws281x(colours, "GRB", *kind.zero, *kind.one)], 0.5)
        highs = [t1 - t0 for (t0, level), (t1, _) in zip(bench.edges["uio0"], bench.edges["uio0"][1:]) if level]
        assert all(min(abs(ns - 300), abs(ns - 800)) < 20 for ns in highs)
        await bench.end()


# -- Wiegand ---------------------------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
@cocotb.parametrize(elsewhere=[False, True])
async def card_reader(dut, elsewhere):
    """elsewhere: in the other cluster, on its last two threads."""
    async with chip_for(dut, clusters=2) as chip:
        bench = Bench(chip, "uio0", "uio1", clusters=2)
        ports = lib.add_card_reader(bench.board, **{"threads": (2, 3), "cluster": 1} if elsewhere else {})
        await bench.load(lambda link: lib.CardReader(link, ports))
        for card in samples.CARDS:
            await bench.run(lambda reader: (reader.present(*card), reader.wait()))
        seen = sorted((t, pin) for pin in bench.edges for t, level in bench.edges[pin][1:] if level == 0)
        bits = [int(pin == "uio1") for _, pin in seen]
        assert bits == sum((samples.card_bits(*card) for card in samples.CARDS), []), bits
        spaces = [b - a for (a, _), (b, _) in zip(seen, seen[1:])]
        assert all(abs(space - 1e6) < 1_000 for n, space in enumerate(spaces, 1) if n % 26), spaces
        for edges in bench.edges.values():
            lows = [t1 - t0 for (t0, level), (t1, _) in zip(edges, edges[1:]) if level == 0]
            assert all(abs(low - 50_000) < 300 for low in lows), lows
        await bench.end()


@cocotb.test(skip=RTL)
async def door_panel(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", "uio1")
        port = lib.add_door_panel(bench.board)
        await bench.load(lambda link: lib.DoorPanel(link, port))

        async def pulses(bits, low_us, period_us):
            for bit in bits:
                await bench.play("uio1" if bit else "uio0", [(0, low_us), (1, period_us - low_us)])
            await delay(30_000_000)
        for card, low_us, period_us in zip(samples.CARDS, (50, 20, 100), (2_000, 200, 20_100)):
            await pulses(samples.card_bits(*card), low_us, period_us)
        bits = samples.card_bits(*samples.CARDS[0])
        await pulses(bits[:-1], 50, 1_000)                                  # a bit is missing
        await pulses(bits[:7] + [1 - bits[7]] + bits[8:], 50, 1_000)        # a bit is wrong
        await pulses(bits, 50, 1_000)
        cards, bad = await bench.run(lambda panel: (panel.read(), panel.bad))
        assert cards == [*samples.CARDS, samples.CARDS[0]] and bad == 2, (cards, bad)
        await bench.end()


# -- EM4100 ----------------------------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
@cocotb.parametrize(coding=["manchester", "biphase"], tag=[0, 1])
async def rfid_tag(dut, coding, tag):
    async with chip_for(dut) as chip:
        bench, number = Bench(chip, "uio0", idle=0), samples.TAGS[tag]
        port = lib.add_rfid_tag(bench.board, coding=coding)
        await bench.load(lambda link: lib.RfidTag(link, port))
        await bench.run(lambda tag: (tag.show(number, times=3), tag.wait()))
        code = getattr(samples, coding)
        twice = 2 if coding == "biphase" else 1                             # its message is two numbers
        bench.check("uio0", [code(samples.tag_bits(number) * 3 * twice, 256) + [(0, 256)]], 1)
        await bench.end()


@cocotb.test(skip=RTL)
async def rfid_tag_for_ever(dut):
    """No seam between one number and the next, and stop() ends with a whole number and the coil alone."""
    async with chip_for(dut) as chip:
        bench, number = Bench(chip, "uio0", idle=0), samples.TAGS[0]
        port = lib.add_rfid_tag(bench.board, cycles=32)
        await bench.load(lambda link: lib.RfidTag(link, port))
        await bench.run(lambda tag: tag.show(number))
        await delay(40_000_000)
        await bench.run(lambda tag: tag.stop())
        bench.edges["uio0"].pop()                                           # the one of stop()
        bench.check("uio0", [samples.manchester(samples.tag_bits(number) * 3, 128)[:-1]], 1)
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(coding=["manchester", "biphase"], cycles=[64, 32, 16])
async def rfid_reader(dut, coding, cycles):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1", idle=0)
        port = lib.add_rfid_reader(bench.board, coding=coding, cycles=cycles)
        await bench.load(lambda link: lib.RfidReader(link, port))
        code, half = getattr(samples, coding), cycles * 4
        bits = samples.tag_bits(samples.TAGS[0])
        wrong = bits[:20] + [1 - bits[20]] + bits[21:]
        wave = code(bits[40:] + bits * 2 + wrong, half)                     # it comes near in the middle of a number
        other = samples.tag_bits(samples.TAGS[1])
        await bench.play("uio1", wave + [(0, 5_000)], ppm=40_000, jitter_ns=40 * half)
        await bench.play("uio1", code([1] + other * 2 + [1], half) + [(0, 5_000)], ppm=-40_000, jitter_ns=40 * half)
        numbers = await bench.run(lambda reader: reader.read())
        assert numbers == [samples.TAGS[0]] * 2 + [samples.TAGS[1]] * 2, [hex(n) for n in numbers]
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(coding=["manchester", "biphase"], rest=[0, 1])
async def rfid_reader_silence(dut, coding, rest):
    """One number, and then the field goes off: the last half of its last bit may have the level of the silence."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1", idle=rest)
        port = lib.add_rfid_reader(bench.board, coding=coding, idle=rest)
        await bench.load(lambda link: lib.RfidReader(link, port))
        for number in samples.TAGS:
            for first in ([1], [0]):                                        # the level where it ends, one and the other
                wave = getattr(samples, coding)(first + samples.tag_bits(number), 256)
                await bench.play("uio1", wave + [(rest, 5_000)])
                numbers = await bench.run(lambda reader: reader.read())
                assert numbers == [number], (first, [hex(n) for n in numbers])
        await bench.end()


@cocotb.test(skip=RTL)
async def rfid_reader_edges(dut):
    """A reader module that moves every edge that rises, as an RDM630 does: 85 us late and then early. One that comes
    more than a quarter of a bit too late spoils the slot of 240 halves, here the first two numbers."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio1", idle=0)
        port = lib.add_rfid_reader(bench.board)
        await bench.load(lambda link: lib.RfidReader(link, port))

        def moved(late, places=None, times=2):
            wave = samples.manchester([1] + samples.tag_bits(samples.TAGS[0]) * times, 256)
            return [(level, us - late if level else us + late) if places is None or place in places else (level, us)
                    for place, (level, us) in enumerate(wave)] + [(0, 5_000)]
        for wave, count in ((moved(85), 2), (moved(-85), 2), (moved(140), 0), (moved(140, (50, 51), 4), 2)):
            await bench.play("uio1", wave)
            numbers = await bench.run(lambda reader: reader.read())
            assert numbers == [samples.TAGS[0]] * count, (count, [hex(n) for n in numbers])
        await bench.end()


# -- calipers --------------------------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
async def caliper(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", "uio1")
        ports = lib.add_caliper(bench.board)
        await bench.load(lambda link: lib.Caliper(link, ports))
        for reading in samples.READINGS[:3]:
            await bench.run(lambda caliper: (caliper.measure(*reading), caliper.wait()))
        for edge in (0, 1):                                 # the data is the same at both edges of the clock
            bits = []
            for t, level in bench.edges["uio0"][1:]:
                if level == edge:
                    bits.append([value for when, value in bench.edges["uio1"] if when <= t][-1])
            assert bits == sum((samples.caliper_bits(*reading) for reading in samples.READINGS[:3]), []), bits
        await bench.end()


@cocotb.test(skip=RTL)
async def caliper_reader(dut):
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", "uio1")
        port = lib.add_caliper_reader(bench.board)
        await bench.load(lambda link: lib.CaliperReader(link, port))

        async def packet(bits, period_us):
            for bit in bits:
                await bench.play("uio1", [(bit, period_us / 4)])
                await bench.play("uio0", [(0, period_us / 2), (1, period_us / 4)])
            await delay(12_000_000)
        for reading, period_us in zip(samples.READINGS, (360, 150, 700, 360)):
            await packet(samples.caliper_bits(*reading), period_us)
        await packet(samples.caliper_bits(*samples.READINGS[0])[:20], 360)          # cut off
        await packet(samples.caliper_bits(*samples.READINGS[0]), 360)
        readings, bad = await bench.run(lambda reader: (reader.read(), reader.bad))
        assert readings == [*samples.READINGS, samples.READINGS[0]] and bad == 1, (readings, bad)
        await bench.end()


@cocotb.test(skip=RTL)
async def full_ring_and_restart(dut):
    """Nine readings that nobody fetches: the first seven stay, whole. Then the thread stops in the middle of one."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", "uio1")
        port = lib.add_caliper_reader(bench.board)
        await bench.load(lambda link: lib.CaliperReader(link, port))

        async def packet(value, bits=24):
            for bit in samples.caliper_bits(value, "mm")[:bits]:
                await bench.play("uio1", [(bit, 10)])
                await bench.play("uio0", [(0, 40), (1, 30)])
        for value in range(1, 10):
            await packet(value)
            await delay(5_200_000)
        got, lost = await bench.run(lambda reader: (reader.read(), reader.lost()))
        assert got == [(value, "mm") for value in range(1, 8)] and lost == 2, (got, lost)
        await packet(20, bits=18)
        await chip.stop(0)
        await delay(100_000)
        await chip.start(0)
        await delay(5_200_000)
        await packet(21)
        await delay(5_200_000)
        got, bad = await bench.run(lambda reader: (reader.read(), reader.bad))
        assert got == [(21, "mm")] and bad == 0, (got, bad)
        await bench.end()


# -- AM2302 ----------------------------------------------------------------------------------------------------------
@cocotb.test(skip=RTL)
@cocotb.parametrize(silent=[False, True])
async def climate_sensor(dut, silent):
    """silent: the questions that the sensor does not answer."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0")
        chip.pull("uio0", 1, rise_ns=1_000)
        port = lib.add_climate_sensor(bench.board)
        wire = bench.wires["uio0"]

        async def ask(us=1_000):
            wire.drive(0)
            await delay(us * 1000)
            wire.release()
            before = len(bench.edges["uio0"])
            await delay(7_000_000)
            return bench.edges["uio0"][before:]
        await bench.load(lambda link: lib.ClimateSensor(link, port))
        if silent:
            assert len(await ask()) == 1                                # nothing to say yet: only the release
        for humidity, temperature in samples.CLIMATES:
            await bench.run(lambda sensor: sensor.set(humidity, temperature))
            edges = await ask()
            lengths = [(t1 - t0) / 1000 for (t0, _), (t1, _) in zip(edges, edges[1:])]
            assert len(lengths) == 84 and 20 <= lengths[0] <= 40, lengths
            assert all(75 <= us <= 85 for us in lengths[1:3]), lengths[1:3]
            assert all(48 <= us <= 55 for us in lengths[3::2]), lengths[3::2]
            highs = lengths[4::2]
            assert all(22 <= us <= 30 or 68 <= us <= 75 for us in highs), highs
            bits = [int(us > 50) for us in highs]
            want = [bit for byte in samples.climate_bytes(humidity, temperature) for bit in samples.bits_of(byte, 8)]
            assert bits == want, bits
        for us in (799, 20_000):                # the ends of Tbe, 0.8 to 20 ms, with a controller that is 0.1 % fast
            assert len(await ask(us)) == 85, us
        if silent:
            assert len(await ask(700)) == 1                             # too short for an order
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(spoilt=[False, True])
async def climate_controller(dut, spoilt):
    """spoilt: also answers that are wrong. An AM2301 sends 24 zeros after its 40 bits."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0")
        chip.pull("uio0", 1, rise_ns=1_000)
        ports = lib.add_climate_controller(bench.board)
        await bench.load(lambda link: lib.ClimateController(link, ports))
        wire = bench.wires["uio0"]

        async def sensor(data, low, zero, one, wait):
            await wire.falling()
            start = get_sim_time("ns")
            await wire.rising()
            assert 0.8e6 <= get_sim_time("ns") - start <= 20e6
            await delay(wait * 1000)
            steps = [(0, 80), (1, 80)]
            for byte in data:
                for bit in samples.bits_of(byte, 8):
                    steps += [(0, low), (1, one if bit else zero)]
            await bench.play("uio0", steps + [(0, low)], jitter_ns=1_000)
            wire.release()
        # a bit: low, high of a 0 and of a 1. Then Tgo, which is 10 to 200 us (AM2302, table 7; AM2301: from 20)
        limits = [(50, 26, 70, 20), (48, 22, 68, 40), (55, 30, 75, 160)]
        waits = [(*limits[n % 3][:3], go) for n, go in enumerate((10, 39, 41, 61, 63, 70, 89, 91, 200))]
        for climate, limit in zip(4 * samples.CLIMATES, limits + waits):
            chip.spawn(sensor(samples.climate_bytes(*climate), *limit))
            got = await bench.run(lambda controller: controller.read())
            assert got == climate, (got, climate)
        if spoilt:
            for data in (samples.climate_bytes(52.8, 25.6), [255, 255, 255, 255, 252]):     # the second is the longest
                chip.spawn(sensor(data + [0] * 3, *limits[2]))
                got = await bench.run(lambda controller: controller.read())
                assert got == ((52.8, 25.6) if data[0] == 2 else (6553.5, -3276.7)), got
            wrong = samples.climate_bytes(*samples.CLIMATES[0])
            wrong[2] ^= 1
            good = samples.climate_bytes(*samples.CLIMATES[0])
            for data in (wrong, good[:4], good + [0], good + [0, 0, 1], good + [0] * 4, wrong + [0] * 3):
                chip.spawn(sensor(data, *limits[0]))
                assert await bench.run(lambda controller: controller.read()) is None
            assert await bench.run(lambda controller: controller.read()) is None    # nobody answers
        await bench.end()


# -- HDMI CEC --------------------------------------------------------------------------------------------------------
async def cec_bench(chip, address=4, rise_ns=100_000):
    bench = Bench(chip, "uio0")
    chip.pull("uio0", 1, rise_ns=rise_ns)
    port = lib.add_cec(bench.board, address=address)
    await bench.load(lambda link: lib.Cec(link, port))
    return bench


class CecDevice:
    """Another device of the line. Every time is the one of the standard plus `off` ms, within its tolerance. Or
    `times`, in ms: low and whole time of the start, low of a 0 and of a 1, whole time of a bit.
    HDMI 1.4, CEC figures 3 and 4."""
    SHORTEST = 3.5, 4.3, 1.3, 0.4, 2.05
    LONGEST = 3.9, 4.7, 1.7, 0.8, 2.75

    def __init__(self, bench, ppm=0, off=0.0, times=None):
        self.bench, self.wire, self.base, self.off = bench, bench.wires["uio0"], Timebase(ppm=ppm), off
        self.times = times or (3.7 + off, 4.5 + off, 1.5 + off, 0.6 + off, 2.4 + 1.5 * off)

    async def _pulse(self, low_ms, total_ms, sample_ms):
        """Returns the level at sample_ms. Just before the end the line has to be free: nobody else may hold it."""
        self.wire.drive(0)
        await self.base.wait(low_ms * 1e6)
        self.wire.release()
        sample_ms = max(sample_ms, low_ms + 0.001)
        await self.base.wait((sample_ms - low_ms) * 1e6)
        level = self.wire.read()
        await self.base.wait((total_ms - 0.02 - sample_ms) * 1e6)
        assert self.wire.read() == 1, "somebody else holds the line at the end of a bit"
        await self.base.wait(0.02 * 1e6)
        return level

    async def _bit(self, bit):
        return await self._pulse(self.times[3 if bit else 2], self.times[4], 1.05)

    async def _start(self):
        await self._pulse(*self.times[:2], self.times[0] + 0.3)

    async def send(self, data):
        """Returns the levels of the acknowledge bits."""
        await self._start()
        levels = []
        for number, byte in enumerate(data, 1):
            for bit in samples.bits_of(byte, 8) + [int(number == len(data))]:
                await self._bit(bit)
            levels.append(await self._bit(1))
            if levels[-1] and data[0] & 15 != 15:
                break                                                   # nobody takes it
        return levels

    async def listen(self, acknowledge=True, count=99):
        """One message, whose start and bits have to last what the standard says. Acknowledges `count` bytes of it."""
        await self.wire.falling()
        began, data, last, shortest, longest = get_sim_time("ns"), [], 0, 4.3e6, 4.7e6
        await self.wire.rising()
        assert 3.5e6 <= get_sim_time("ns") - began <= 3.9e6
        while not last:
            bits = []
            for _ in range(9):
                await self.wire.falling()
                began, before = get_sim_time("ns"), began
                assert shortest <= began - before <= longest, began - before
                shortest, longest = 2.05e6, 2.75e6
                await self.base.wait((1.05 + self.off) * 1e6)
                bits.append(self.wire.read())
            data.append(int("".join(map(str, bits[:8])), 2))
            last = bits[8]
            await self.wire.falling()
            began = get_sim_time("ns")
            if acknowledge and len(data) <= count:
                await self.base.wait(0.3e6)
                self.wire.drive(0)
                await self.base.wait(1.2e6)
                self.wire.release()
            elif acknowledge:
                break
        return data


@cocotb.test(skip=RTL)
async def cec_initiator(dut):
    async with chip_for(dut) as chip:
        bench = await cec_bench(chip, rise_ns=150_000)          # 250 us from 10 to 90 % pass the threshold before
        device = CecDevice(bench, off=-0.1)
        for data in samples.CEC_SENT:
            hears = chip.spawn(device.listen(acknowledge=data[0] & 15 != 15))
            assert await bench.run(lambda cec: cec.send(data[0] & 15, data[1:], retries=0)) is True
            assert bytes(await hears) == data
        lows = [(t1 - t0) / 1e6 for (t0, level), (t1, _) in zip(bench.edges["uio0"][1:], bench.edges["uio0"][2:])
                if level == 0]
        assert all(3.5 <= ms <= 3.9 or 1.3 <= ms <= 1.7 or 0.4 <= ms <= 0.8 for ms in lows), lows
        hears = chip.spawn(device.listen(count=1))                      # the second byte is not acknowledged
        assert await bench.run(lambda cec: cec.send(0, b"\x83", retries=0)) is False
        await hears
        assert await bench.run(lambda cec: cec.send(5, b"", retries=1)) is False    # nobody has that address
        assert await bench.run(lambda cec: cec.read()) == []            # it does not read itself
        await bench.end()


@cocotb.test(skip=RTL)
async def cec_line_error(dut):
    """A follower reports an error, 3.6 ms low from 1.9 ms after the third bit began (CEC 7.4): the chip stops at once."""
    async with chip_for(dut) as chip:
        bench = await cec_bench(chip)
        device = CecDevice(bench)
        sent = chip.spawn(bench.run(lambda cec: cec.send(0, b"\x83", retries=0)))
        for _ in range(4):
            await device.wire.falling()
        await delay(1_900_000)
        before = len(bench.edges["uio0"])
        device.wire.drive(0)
        await delay(3_600_000)
        device.wire.release()
        assert await sent is False and len(bench.edges["uio0"]) <= before + 2, bench.edges["uio0"][before:]
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(end=["SHORTEST", "LONGEST"])
async def cec_follower_ends(dut, end):
    """Every time of the other device at one end of the standard: taken. Only the start beyond it: refused."""
    async with chip_for(dut) as chip:
        bench = await cec_bench(chip, rise_ns=10_000)
        times, data = getattr(CecDevice, end), samples.CEC_HEARD[0]
        low, total = {"SHORTEST": (3.3, 4.1), "LONGEST": (4.2, 4.9)}[end]
        for start, levels in ((times[:2], [0, 0]), ((3.7, total), [1]), ((low, 4.5), [1]), (times[:2], [0, 0])):
            assert await CecDevice(bench, times=(*start, *times[2:])).send(data) == levels, start
            await delay(8_000_000)
        got = await bench.run(lambda cec: cec.read())
        assert got == [(0, 4, data[1:])] * 2, got
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(off=[-0.15, 0.15])
async def cec_follower(dut, off):
    async with chip_for(dut) as chip:
        bench = await cec_bench(chip)
        device = CecDevice(bench, off=off, ppm=1_000)
        for data in samples.CEC_HEARD:
            levels = await device.send(data)
            assert levels == {4: [0] * len(data), 15: [1] * len(data)}.get(data[0] & 15, [1]), levels
            await delay(17_000_000)
        await device.send(samples.CEC_HEARD[0])
        got = await bench.run(lambda cec: cec.read())
        want = [(data[0] >> 4, data[0] & 15, data[1:]) for data in samples.CEC_HEARD if data[0] & 15 in (4, 15)]
        assert got == want + want[:1], got
        await bench.end()


@cocotb.test(skip=RTL)
async def cec_follower_spoilt(dut):
    """Starts of a wrong length and a message that breaks off: nothing is acknowledged, and the next message arrives."""
    async with chip_for(dut) as chip:
        bench = await cec_bench(chip)
        device, wire = CecDevice(bench), bench.wires["uio0"]
        for low_ms in (0.01, 0.6, 3.2, 4.5):
            wire.drive(0)
            await delay(low_ms * 1e6)
            wire.release()
            await delay(800_000)
            for bit in [0] * 5 + [1] + [0] * 2 + [1]:                   # 0x04, the last one
                await device._bit(bit)
            assert await device._bit(1) == 1, low_ms
            await delay(5_000_000)
        wire.drive(0)
        await delay(3_700_000)
        wire.release()
        await delay(800_000)
        for _ in range(4):
            await device._bit(0)
        await delay(5_000_000)
        assert await device.send(samples.CEC_HEARD[0]) == [0, 0]
        got = await bench.run(lambda cec: cec.read())
        assert got == [(0, 4, samples.CEC_HEARD[0][1:])], got
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(other=["even", "fast", "fastest"])
async def cec_arbitration(dut, other):
    """Two start in the same moment, and the other one has the lower address: the chip lets go before the next edge of
    the other one (the device looks), reads the message and acknowledges it, and then sends its own."""
    times = {"even": None, "fast": (3.7, 4.35, 1.35, 0.6, 2.09), "fastest": CecDevice.SHORTEST}[other]
    async with chip_for(dut) as chip:
        bench = await cec_bench(chip)
        device, start = CecDevice(bench, times=times), len(bench.edges["uio0"])

        async def rival():
            await bench.wires["uio0"].falling()
            levels = await device.send(samples.CEC_HEARD[0])
            return levels, await device.listen()
        both = chip.spawn(rival())
        assert await bench.run(lambda cec: cec.send(0, b"\x8f")) is True
        levels, heard = await both
        assert set(levels) == {0} and bytes(heard) == b"\x40\x8f", (levels, heard, start)
        first = samples.CEC_HEARD[0]
        assert await bench.run(lambda cec: cec.read()) == [(0, 4, first[1:])]
        await bench.end()


@cocotb.test()
async def pulse_out_restart_old_mail1(dut):
    """An old MAIL1 from stop() left across RUN restart must not cut the next repeating message short after one repeat."""
    from quartet import isa
    async with chip_for(dut) as chip:
        bench = Bench(chip, "uio0", idle=0)
        port = lib.add_sender(bench.board, "uio0", [(1, 10), (0, 10)], [(1, 20), (0, 10)], idle=0)
        await bench.load(lambda link: lib.Sender(link, port))
        await chip.stop(0)
        await chip.write(0, isa.sys_address("MAIL"), 2)             # MAIL1 as Sender.stop() writes it
        assert await chip.read(0, isa.sys_address("FLAGS")) & 2
        await chip.start(0)
        bench.edges["uio0"].clear()
        await bench.run(lambda sender: (sender.prepare("10", repeat=3, gap=20), sender.start(), sender.wait()))
        rises = [t for t, level in bench.edges["uio0"] if level]
        assert len(rises) == 6, f"expected 3 repeats (6 pulses), got {len(rises)} pulses"
        await bench.end()
