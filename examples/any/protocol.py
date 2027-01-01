"""Tests of the drawn protocols against the devices of the drawing engine, and one of a protocol written by hand.

ANY_SEED, ANY_COUNT: the draw. ANY_IDS: numbers of the protocols, with commas. Without it, a few of each kind.
ANY_SPOIL: "program" or "fabric", negative control. ANY_STREAM: also many frames without a pause.
"""
from functools import cache
import os
import random
import re
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import First
from cocotb.simtime import get_sim_time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "verif" / "draw")]

from bench import Chip  # noqa: E402
from common import delay  # noqa: E402
import common  # noqa: E402
from draw import draw_protocols  # noqa: E402
from engine import Checker, ErrorInjection, Receiver, Transmitter  # noqa: E402
from quartet.board import Board  # noqa: E402
import any as protocols  # noqa: E402
import answer  # noqa: E402
import clock_bench  # noqa: E402
import clockwire  # noqa: E402
import frame as wire  # noqa: E402
import maker  # noqa: E402
import linecode  # noqa: E402
import receive as rx  # noqa: E402
import send as tx  # noqa: E402

SEED, COUNT = os.environ.get("ANY_SEED", "rehearsal"), int(os.environ.get("ANY_COUNT", "300"))
SPECS = {spec["id"]: spec for spec in draw_protocols(SEED, COUNT)[0]}
IDS = [int(i) for i in os.environ.get("ANY_IDS", "8,35,54,55,16,119,140,234,295,88,217,40").split(",")]
OF = {mode: [i for i in IDS if SPECS[i]["conversation"]["mode"] == mode] for mode in ("only_listen", "only_speak", "cmd_resp")}
FRAMES = 6
SPOIL = os.environ.get("ANY_SPOIL", "")             # negative control: "program" or "fabric"
TRIES = 300                         # payloads, to find one that the checker can read
STREAM = 50                         # frames without a pause
FLOOD = 4                           # frames that the host does not read: more than the ring of a receiver holds
DATA, SECOND, SHOWN = "uio0", "uio1", "uio7"      # SHOWN: CLK as the checker may see it, see clock_bench.py


class Timebase(common.Timebase):
    """The worst one that the description allows: every edge is off by the whole jitter, to one side or to the other."""

    def wait(self, ns):
        error = self.random.choice((-self.jitter_ns, self.jitter_ns))
        length = max(ns * self.scale + error - self.error_ns, 0.01)
        self.error_ns = error
        return delay(length)


@cache
def fitted(number):
    """What the compiler accepts, or its refusal. Anything else that it raises is a mistake of the compiler, and the test fails."""
    try:
        return protocols.fit(SPECS[number])
    except protocols.NoFit as reason:
        return reason


def compiled(number):
    return fitted(number).found


def not_run(dut, number):
    """True if the compiler refuses the protocol, or if the checker of the engine cannot judge what the compiler accepts."""
    found, spec = fitted(number), SPECS[number]
    if isinstance(found, protocols.NoFit):
        dut._log.info("%d no fit: %s: %s", number, found.key, found)
    elif not readable(spec, bytes(spec["frame"]["fixed_length"] or 1)):
        dut._log.info("%d not judged: a level of the header lasts longer than the %.3g bits without an edge that the checker of the engine takes "
                      "for the end", number, wire.patience(spec))
    else:
        return False
    return True


def checker_gap(spec, frames=()):
    """Silence that the checker needs between two frames, if the description allows a shorter one. It takes CLK at rest for less than 1.8 periods
    as a part of the frame, and with 4-PPM a period has two bits. frames: without a clock wire it depends on how they end."""
    if linecode.clocked(spec):
        need = 1.8 * clockwire.cycle_bits(spec) + 0.1
    else:
        need = max((wire.seen_gap(spec, payload) for payload in frames), default=0)
    return need if need > wire.min_gap_bits(spec) else None


def free(chip):
    """The devices of an earlier test let the wires go."""
    for name in (DATA, SECOND, SHOWN):
        for device in (0, 1):
            chip.wire(name, device).release()


def wires(chip, spec, driver=0):
    """The wires as the engine wants them. driver: number of its device, or None if it only listens."""
    kind, idle = spec["wires"]["kind"], spec["wires"]["idle"]
    if kind == "diff":
        chip.pull(DATA, idle)
        chip.pull(SECOND, 1 - idle)
        return {"dp": chip.wire(DATA, driver), "dn": chip.wire(SECOND, driver)}
    chip.pull(DATA, 1 if kind == "open_drain" else idle, spec["wires"].get("rise_ns", 0) if kind == "open_drain" else 0)
    if kind in ("clk_dev", "clk_chip"):             # only its maker drives CLK
        chip.pull(SECOND, 0)
        return {"data": chip.wire(DATA, driver), "clk": chip.wire(SECOND, driver if kind == "clk_dev" else None)}
    return {"data": chip.wire(DATA, driver)}


def payloads(spec, rng):
    """Random lengths and contents, with the shortest and the longest one. The last one goes on with the last level of the start pattern."""
    fixed = spec["frame"]["fixed_length"]
    lengths = [fixed] * FRAMES if fixed else [1, 64] + [rng.randint(1, 64) for _ in range(FRAMES - 2)]
    return [readable(spec, bytes(rng.randrange(256) for _ in range(n))) for n in lengths[:-1]] + [readable(spec, goes_on(spec, rng, lengths[-1]))]


def goes_on(spec, rng, size):
    """A payload whose first bits would be stuffed one too soon if the start pattern counted too. Random data almost never shows that."""
    first, n = spec["frame"]["start_bits"][-1], spec["stuffing"]["n"]
    begins = len(spec["frame"]["preamble_bits"] + spec["frame"]["start_bits"])
    for _ in range(TRIES * 10 if n else 0):
        payload = bytes(rng.randrange(256) for _ in range(spec["frame"]["fixed_length"] or rng.randint(1, 64)))
        payload = bytes([payload[0] & 0xFC | (FRAMES - 1) % 4]) + payload[1:]         # as commands() wants it
        if wire.frame_bits(spec, payload)[begins:begins + n - 1] == [first] * (n - 1):
            return payload
    return bytes(rng.randrange(256) for _ in range(size))


def readable(spec, payload):
    """The same, or other random bytes if the checker of the engine takes the frame for finished too soon. Without a clock wire it does when a
    level lasts long, and when a stuffed bit ends a frame of 4-PPM after a pause. The rehearsal has such frames. None: with any payload."""
    if linecode.clocked(spec) or spec["conversation"]["mode"] == "only_speak":
        return payload
    rng = random.Random(payload)
    for _ in range(TRIES):
        times = [time for time, _ in wire.edges(spec, payload)[0]]
        hidden = spec["line_code"]["kind"] == "ppm4" and wire.ends_stuffed(spec, payload) and times[-2] - times[-3] > 1.9
        if not hidden and max(after - before for before, after in zip(times, times[1:])) < wire.patience(spec) - 0.1:
            return payload
        payload = bytes([payload[0] & 3 | rng.randrange(64) << 2]) + bytes(rng.randrange(256) for _ in payload[1:])
    return None


def spoiled(board, sends, logic=None, clocked=False):
    """One wrong bit in the program, or wrong words in the configuration. If the chip sends, it is where the checker of the engine sees it.
    logic: Verilog of the eFPGA that sends."""
    if SPOIL == "program":
        thread = board._threads[0, 0]
        words, op = list(thread["words"]), 0xB if sends else 0xC
        # receiving, a byte goes to the next address. Sending, the last word of a frame comes from the address before it
        places = [i for i, w in enumerate(words) if w >> 12 == op and w >> 6 & 7 == 1]
        words[places[-1 if sends else 0]] ^= 1
        thread["words"] = tuple(words)
    elif SPOIL == "fabric" and sends and clocked:   # CLK samples one moment of each bit, so all of it is wrong
        board._units[0, 1 if (0, 1) in board._units else 0]["cfg"] = tuple(rx.compiled(re.sub(r"(?<!input )\btx_bit\b", "(~tx_bit)", logic)))
    elif SPOIL == "fabric" and sends and "chip0" in logic:             # see maker.py: nothing of the first half of each tick
        wrong = re.sub(r"(assign line\[0\] = .*);", r"\1 & ~tx_half;", logic)
        wrong = wrong if "input tx_half" in wrong else wrong.replace("input tx_bit", "input tx_bit, input tx_half")
        board._units[0, 0]["cfg"] = tuple(rx.compiled(wrong))
    elif SPOIL == "fabric" and sends:               # the level turns in the middle of each tick. Only to invert it would be legal in NRZI
        wrong = re.sub(r"(?<!input )\btx_bit\b", "(tx_bit ^ tx_half)", logic)
        wrong = wrong if "input tx_half" in wrong else wrong.replace("input tx_bit", "input tx_bit, input tx_half")
        board._units[0, 1 if (0, 1) in board._units else 0]["cfg"] = tuple(rx.compiled(wrong))
    elif SPOIL == "fabric":
        unit = board._units[0, 0]
        cfg = list(unit["cfg"])
        at = max(range(len(cfg)), key=lambda i: bin(cfg[i]).count("1"))
        cfg[at] ^= 0xFFFF
        unit["cfg"] = tuple(cfg)


async def receives(dut, spec, sign):
    """Frames with the clock error at its limit and the jitter at its limit, and one of them with a wrong bit."""
    rng = random.Random(f"{SEED} {spec['id']} {sign}")
    board = Board()
    receiver = rx.add(board, spec, pins=(DATA, SECOND), found=compiled(spec["id"]))
    spoiled(board, False)
    async with Chip(dut, {DATA: 0, SECOND: 1}, hz=receiver.hz) as chip:
        free(chip)
        clock = spec["clock"]
        device = Transmitter(spec, wires(chip, spec), Timebase(sign * clock["ppm"], clock["jitter_ns"], seed=spec["id"]))
        device.idle()
        checker = None
        if clockwire.makes_clock(spec):             # the checker of the engine measures CLK
            shown = clock_bench.ShownClock(chip, chip.wire(SECOND), SHOWN)
            await delay(100)                        # the wires get their first levels
            checker = Checker(spec, {"data": chip.wire(DATA), "clk": shown.seen}, chip.report)
            chip.spawn(checker.run())
            device = clock_bench.Talker(chip, spec, device, shown)
        await chip.load(board, {0: receiver.program})
        port = await chip.host(lambda link: rx.Port(link, receiver))
        bit = 1e9 / spec["rate_bps"]
        await delay(20_000 + 20 * bit)
        sent, bad, got = payloads(spec, rng), rng.randrange(1, FRAMES - 1), []
        gap = (checker_gap(spec) if checker and checker_gap(spec) else wire.min_gap_bits(spec)) * bit
        for number, payload in enumerate(sent):
            await device.send_frame(payload, inject=ErrorInjection(bad_bit=number == bad))
            if number % 2:                          # two frames one right after the other, and then the host reads them
                await delay(max(30 * bit, 600 * 1e9 / receiver.hz))
                got += await chip.host(lambda _: port.receive())
                await delay(10 * bit)
            else:
                await delay(gap)
        lost = await chip.host(lambda _: port.lost())
        flood = await flooded(chip, spec, device, port, gap, rng)
    assert lost == (0, False), f"lost {lost}"
    assert flood == (rx.SLOTS - 1, FLOOD - rx.SLOTS + 1, 1, False), f"a full ring: {flood}"
    if checker:
        assert shown.steady(spec, receiver.hz) and not [v for v in chip.report.violations if v.rule == "RATE"], "the rate of CLK"
        seen = [frame.payload for frame in checker.frames][:FRAMES]
        assert [p for n, p in enumerate(seen) if n != bad] == [p for n, p in enumerate(sent) if n != bad], seen
    assert len(got) == FRAMES, f"{len(got)} frames of {FRAMES}"
    checked = spec["check"]["kind"] != "none"
    for number, (payload, (data, good)) in enumerate(zip(sent, got)):
        if number != bad:
            assert (data, good) == (payload, True), f"frame {number}: {payload.hex()} came as {data.hex()}, {good}"
        else:
            assert not good if checked else data != payload, f"the wrong bit of frame {number} was not seen"


async def flooded(chip, spec, device, port, gap, rng):
    """The host does not read for some frames. Gives how many good ones it finds, how many were lost, and the same after one frame more."""
    size, bit = spec["frame"]["fixed_length"] or 1, 1e9 / spec["rate_bps"]

    async def give(count):
        for _ in range(count):
            await device.send_frame(bytes(rng.randrange(256) for _ in range(size)))
            await delay(gap)
        await delay(max(30 * bit, 20_000))
        return sum(good for _, good in await chip.host(lambda _: port.receive()))
    first = await give(FLOOD)
    lost, _ = await chip.host(lambda _: port.lost())
    again = await give(1)
    return first, lost, again, (await chip.host(lambda _: port.lost()))[1]


async def sends(dut, spec, sign):
    """Every frame passes the checker of the engine: line code, rate, stuffing, check, silence and payload."""
    rng = random.Random(f"{SEED} {spec['id']}")
    board = Board()
    sender = tx.add(board, spec, pins=(DATA, SECOND), found=compiled(spec["id"]))
    spoiled(board, True, sender.units[-1], linecode.clocked(spec))
    async with Chip(dut, {DATA: 0, SECOND: 1, SHOWN: 2}, hz=sender.hz) as chip:
        free(chip)
        listener = wires(chip, spec, None)
        sent = payloads(spec, rng)
        short = spec["frame"]["fixed_length"] or 1                     # the ring of the chip is full, and it begins again
        sent += [readable(spec, bytes(rng.randrange(256) for _ in range(short))) for _ in range(len(sent), sender.slots + 2)]
        ready = clock_bench.events(len(sent))
        device = taker(chip, spec, sign, listener, ready, sent) if clockwire.follows_clock(spec) else None
        faults = watched(chip, spec)
        await chip.load(board, {0: sender.program})
        checker = Checker(spec, listener, chip.report)
        chip.spawn(checker.run())
        port = await chip.host(lambda link: tx.Port(link, sender, checker_gap(spec, sent)))
        for payload, event in zip(sent, ready):
            await chip.host(lambda _: port.send(payload))
            event.set()
        if device:
            taken = await device
            assert all(got in (None, payload) for got, payload in zip(taken, sent)), taken
        await chip.host(lambda _: port.flush())
        await delay(80 * 1e9 / spec["rate_bps"])
        late = await chip.host(lambda _: port.late())
        if device:
            of_the_chip(chip.report)
        chip.report.clean()
        assert not faults, faults[:5]
    assert [frame.payload for frame in checker.frames] == sent, [frame.payload for frame in checker.frames]
    assert not late, "a word came late"


def of_the_chip(report):
    """Without the rate of what the device gives. The engine takes the first edge as exact, and here it is off by the whole jitter."""
    report.violations = [v for v in report.violations if v.rule != "RATE"]


def watched(chip, spec):
    """List that gets the moments when data was not at rest for the device. The pulses of some codes change on purpose inside a cycle."""
    faults = []
    if clockwire.follows_clock(spec) and not clockwire.has_shape(spec):
        chip.spawn(clock_bench.settled(spec, chip.wire(DATA), chip.wire(SECOND), faults))
    return faults


def taker(chip, spec, sign, listener, ready, sent):
    """The task of a device that gives the clock and takes the frames. Gives what it read."""
    pins, clock = wires(chip, spec, None) | {"clk": chip.wire(SECOND, 1)}, spec["clock"]
    pins["clk"].drive(0)
    shown = None
    if wire.quiet_cycles(spec):
        shown = clock_bench.ShownClock(chip, chip.wire(SECOND), SHOWN)
        listener["clk"] = shown.seen
    device = Receiver(spec, pins, Timebase(sign * clock["ppm"], clock["jitter_ns"], seed=spec["id"]))
    gap = max(checker_gap(spec) or 0, wire.gap_bits(spec))
    return chip.spawn(clock_bench.takes_frames(spec, device, ready, sent, chip.report, gap, shown))


async def streams(dut, spec, bytes_each):
    """The same frame length many times without a pause, while the host takes or gives the payloads as fast as it can.
    Returns (bit/s of payload, part of the time that the wire was busy)."""
    rng = random.Random(f"{SEED} {spec['id']} stream")
    size = spec["frame"]["fixed_length"] or bytes_each
    frames = [bytes(rng.randrange(256) for _ in range(size)) for _ in range(STREAM)]
    bit, gap = 1e9 / spec["rate_bps"], checker_gap(spec) or wire.min_gap_bits(spec)
    speaks, board = spec["conversation"]["mode"] == "only_speak", Board()
    made = (rx if speaks else tx).add(board, spec, pins=(DATA, SECOND), found=compiled(spec["id"]))
    async with Chip(dut, {DATA: 0, SECOND: 1}, hz=made.hz) as chip:
        free(chip)
        pins = wires(chip, spec, 0 if speaks else None)
        device = Transmitter(spec, pins, Timebase(spec["clock"]["ppm"], spec["clock"]["jitter_ns"], seed=spec["id"]))
        if speaks:
            device.idle()
        await chip.load(board, {0: made.program})
        port = await chip.host(lambda link: (rx if speaks else tx).Port(link, made))
        await delay(20_000 + 20 * bit)
        start = get_sim_time("ns")
        if speaks:
            async def talk():
                for payload in frames:
                    await device.send_frame(payload)
                    await delay(gap * bit)
            task, got = chip.spawn(talk()), []
            while not task.done():
                got += await chip.host(lambda _: port.receive())
            await delay(100_000 + 20 * bit)
            got += await chip.host(lambda _: port.receive())
            lost = (await chip.host(lambda _: port.lost()))[0]
            assert len(got) + lost == STREAM and all(good for _, good in got), (len(got), lost)
            taken = get_sim_time("ns") - start
            return size * 8 * len(got) / STREAM / (sum(wire.edges(spec, p)[1] + gap for p in frames) / STREAM * bit) * 1e9, len(got) / STREAM, taken
        checker = Checker(spec, pins, chip.report)
        chip.spawn(checker.run())
        for payload in frames:
            await chip.host(lambda _: port.send(payload))
        await chip.host(lambda _: port.flush())
        taken = get_sim_time("ns") - start
        await delay(80 * bit)
        chip.report.clean()
        assert [frame.payload for frame in checker.frames] == frames
        busy = sum(wire.edges(spec, p)[1] + gap for p in frames) * bit
        return size * 8 * STREAM / taken * 1e9, busy / taken, taken


def four_answers(spec, rng):
    most, fixed = answer.longest(spec), spec["frame"]["fixed_length"]
    sizes = [fixed] * 4 if fixed else [1, most, rng.randint(1, most), rng.randint(1, most)]
    return [readable(spec, bytes(rng.randrange(256) for _ in range(n))) for n in sizes]


def commands(spec, rng):
    """All four answers are asked for."""
    return [readable(spec, bytes([p[0] & 0xFC | n % 4]) + p[1:]) for n, p in enumerate(payloads(spec, rng))]


async def edge(pins, bit, most_ns):
    """True when the data wire moves, False if it stays quiet so long. It begins after the last edge of the device itself."""
    await delay(bit / 2)
    pin, start = pins.get("data") or pins["dp"], get_sim_time("ns")
    await First(pin.rising(), pin.falling(), delay(most_ns))
    return get_sim_time("ns") - start < most_ns - 0.01


async def ended(pins, idle, ns):
    """Returns at the end of a frame, that should come so soon. The length of a pulse is a number of clocks, so the last edge may be a bit late."""
    pin = pins.get("data") or pins["dp"]
    if pin.read() != idle:
        await First(pin.change(), delay(2 * ns))
    else:
        await delay(ns)


async def answers(dut, spec, sign):
    """Commands one after another, each one after the shortest silence. The checker of the engine sees both directions."""
    rng = random.Random(f"{SEED} {spec['id']} {sign}")
    board, bit = Board(), 1e9 / spec["rate_bps"]
    table = four_answers(spec, rng)
    a = answer.add(board, spec, table, pins=(DATA, SECOND), found=compiled(spec["id"]))
    spoiled(board, True, a.units[-1], linecode.clocked(spec))
    async with Chip(dut, {DATA: 0, SECOND: 1}, hz=a.hz) as chip:
        free(chip)
        clock, listener, pins = spec["clock"], wires(chip, spec, None), wires(chip, spec)
        time = Timebase(sign * clock["ppm"], clock["jitter_ns"], seed=spec["id"])
        device, talk = Transmitter(spec, pins, time), None
        if "clk" in pins:
            shown = clock_bench.ShownClock(chip, chip.wire(SECOND), SHOWN)
            listener["clk"] = shown.seen
            talk = clock_bench.Conversation(chip, spec, pins, time, shown, max(checker_gap(spec) or 0, wire.gap_bits(spec)))
        faults = watched(chip, spec)
        await chip.load(board, {0: a.receiver.program})
        port = await chip.host(lambda link: answer.Port(link, a))
        limit = spec["conversation"]["response_max_ns"]
        await delay(20_000 + 20 * bit)

        async def command(payload):
            if talk:
                assert await talk.ask(payload, table[payload[0] & 3]), "no answer"
                return table[payload[0] & 3]
            await device.send_frame(payload)
            device.release()
            assert await edge(listener, bit, limit + 20 * bit), "no answer"
            chosen = table[payload[0] & 3]
            await delay(wire.edges(spec, chosen)[1] * a.period * a.ticks * 1e9 / a.hz - 0.2 * bit)
            await ended(listener, spec["wires"]["idle"], 0.2 * bit)
            await delay((checker_gap(spec, [chosen]) or wire.min_gap_bits(spec)) * bit)
            return chosen

        async def exchange(commands):
            """The engine sees every command and its answer, and nothing else."""
            checker, wanted, got = Checker(spec, listener, chip.report), [], []
            task = chip.spawn(checker.run())
            for number, payload in enumerate(commands):
                wanted += [payload, await command(payload)]
                if number % 2:                      # two commands one right after the other, and then the host reads them
                    got += await chip.host(lambda _: port.receive())
            await delay(80 * bit)
            assert not clockwire.makes_clock(spec) or talk.shown.steady(spec, a.hz), "the rate of CLK"
            by_device = clockwire.follows_clock(spec)           # then the rate of an answer is the one of its CLK
            assert by_device or all(answered.rate_ok for answered in checker.frames[1::2]), "the rate of an answer"
            of_the_chip(chip.report)
            chip.report.clean()
            assert not faults, faults[:5]
            assert [frame.payload for frame in checker.frames] == wanted, [frame.payload for frame in checker.frames]
            assert got == [(payload, True) for payload in commands], got
            task.cancel()

        await exchange(commands(spec, rng))
        if spec["check"]["kind"] != "none":
            wrong, inject = payloads(spec, rng)[-1], ErrorInjection(bad_bit=True)
            if talk:
                answered = await talk.ask(wrong, None, inject)
            else:
                await device.send_frame(wrong, inject=inject)
                device.release()
                answered = await edge(listener, bit, limit + 20 * bit)
            assert not answered, "an answer to a command with a wrong bit"
            assert [good for _, good in await chip.host(lambda _: port.receive())] == [False], "the wrong bit was not seen"
        await exchange(payloads(spec, rng)[-2:])
        assert await chip.host(lambda _: port.lost()) == (0, False)
        for _ in range(FLOOD):                      # the host does not read, and the chip answers all the same
            await command(readable(spec, bytes(rng.randrange(256) for _ in range(spec["frame"]["fixed_length"] or 1))))
        await delay(20_000)
        kept = [good for _, good in await chip.host(lambda _: port.receive())]
        flood = kept, await chip.host(lambda _: port.lost())
        assert flood == ([True] * (rx.SLOTS - 1), (FLOOD - rx.SLOTS + 1, False)), f"a full ring: {flood}"


@cocotb.test()
@cocotb.parametrize(number=OF["cmd_resp"], sign=(-1, 1))
async def cmd_resp(dut, number, sign):
    if not_run(dut, number):
        return
    await answers(dut, SPECS[number], sign)
    dut._log.info(" %d speaks, chip at %d Hz", number, fitted(number).hz)


@cocotb.test()
@cocotb.parametrize(number=OF["only_speak"], sign=(-1, 1))
async def only_speak(dut, number, sign):
    if not_run(dut, number):
        return
    await receives(dut, SPECS[number], sign)
    dut._log.info(" %d speaks, chip at %d Hz", number, fitted(number).hz)


@cocotb.test()
@cocotb.parametrize(number=OF["only_listen"], sign=(-1, 1))
async def only_listen(dut, number, sign):
    """sign: of the error of a device that gives the clock. In the other protocols the clock is the one of the chip, and once is enough."""
    if sign == 1 and not clockwire.follows_clock(SPECS[number]):
        return
    if not_run(dut, number):
        return
    await sends(dut, SPECS[number], sign)
    how = fitted(number)
    dut._log.info(" %d speaks, chip at %d Hz, wave made by the %s", number, how.hz, "chip" if isinstance(how.found, maker.Maker) else "host")


@cocotb.test(skip="ANY_CONTROL" not in os.environ)
@cocotb.parametrize(number=IDS, sign=(-1, 1))
async def control(dut, number, sign):
    """Without the program: a second device of the engine, with an exact clock, plays the chip with the same payloads and silences. If the
    checker refuses this too, the fault is not in the chip."""
    spec, talks = SPECS[number], SPECS[number]["conversation"]["mode"] == "cmd_resp"
    bit = 1e9 / spec["rate_bps"]
    rng = random.Random(f"{SEED} {number} {sign}" if talks else f"{SEED} {number}")
    if talks:
        table = four_answers(spec, rng)
        frames = [frame for payload in commands(spec, rng) for frame in (payload, table[payload[0] & 3])]
    else:
        frames = payloads(spec, rng)
    if clockwire.follows_clock(spec) and not talks:
        return await control_clock(dut, spec, sign, frames)
    async with Chip(dut, {DATA: 0, SECOND: 1}) as chip:
        free(chip)
        checker, clock = Checker(spec, wires(chip, spec, None), chip.report), spec["clock"]
        chip.spawn(checker.run())
        exact = Transmitter(spec, wires(chip, spec, 1), Timebase(0, 0, seed=1))
        time = Timebase(sign * clock["ppm"], clock["jitter_ns"], seed=number)
        device = Transmitter(spec, wires(chip, spec, 0), time) if talks else exact
        await delay(20 * bit)
        for place, payload in enumerate(frames):
            sends = exact if place % 2 or not talks else device
            start = get_sim_time("ns")
            await sends.send_frame(payload)
            sends.release()
            own_bit = bit * time.scale if sends is not exact else bit
            left = wire.edges(spec, payload)[1] * own_bit - (get_sim_time("ns") - start)   # the last bits may rest at the idle level
            silence = checker_gap(spec, [payload]) or wire.min_gap_bits(spec)
            await delay(max(left, 0) + (silence + answer.MARGIN) * bit)
        await delay(80 * bit)
        chip.report.clean()
    assert [frame.payload for frame in checker.frames] == frames


async def control_clock(dut, spec, sign, frames):
    """control() for a device that gives the clock and listens."""
    async with Chip(dut, {DATA: 0, SECOND: 1, SHOWN: 2}) as chip:
        free(chip)
        listener, ready = wires(chip, spec, None), clock_bench.events(len(frames))
        device = taker(chip, spec, sign, listener, ready, frames)
        checker = Checker(spec, listener, chip.report)
        chip.spawn(checker.run())
        for event in ready:
            event.set()
        exact = Transmitter(spec, wires(chip, spec, None) | {"data": chip.wire(DATA, 1)}, Timebase(0, 0, seed=1), role="host")
        exact.idle()
        for payload in frames:
            await delay((wire.min_gap_bits(spec) / 2 + wire.quiet_cycles(spec) * clockwire.cycle_bits(spec) / 2) * 1e9 / spec["rate_bps"])
            await exact.send_frame(payload)
        taken = await device
        await delay(80 * 1e9 / spec["rate_bps"])
        chip.report.clean()
    assert all(got in (None, payload) for got, payload in zip(taken, frames)), taken
    assert [frame.payload for frame in checker.frames] == frames


@cocotb.test(skip="ANY_IDS" in os.environ)
async def by_hand(dut):
    """The example of the README: one chip sends, and receives its own frames."""
    common = dict(rate_bps=1_000_000, line_code="manchester_10", start="11010101", check=("crc", 8, 0x07, 0))
    board = Board()
    sender = protocols.add(board, protocols.describe(**common, mode="only_listen"), thread=0)
    receiver = protocols.add(board, protocols.describe(**common, mode="only_speak"), thread=2)
    assert sender.hz == receiver.hz
    async with Chip(dut, {DATA: 0, SECOND: 1}, hz=sender.hz) as chip:
        free(chip)
        await chip.load(board, {on_chip.thread: protocols.program_of(on_chip) for on_chip in (sender, receiver)})
        out = await chip.host(lambda link: protocols.open_port(link, sender))
        back = await chip.host(lambda link: protocols.open_port(link, receiver))
        await chip.host(lambda _: out.send(b"hello"))
        await chip.host(lambda _: out.flush())
        await delay(20_000)
        assert await chip.host(lambda _: back.receive()) == [(b"hello", True)]


@cocotb.test(skip="ANY_STREAM" not in os.environ)
@cocotb.parametrize(number=IDS, size=(1, 64))
async def stream(dut, number, size):
    if SPECS[number]["conversation"]["mode"] == "cmd_resp" or isinstance(fitted(number), protocols.NoFit):
        return
    rate, part, _ = await streams(dut, SPECS[number], size)
    dut._log.info("STREAM %d %s %d bit/s, %d bytes: %.0f bit/s of payload, %.0f %%", number, SPECS[number]["conversation"]["mode"],
                  SPECS[number]["rate_bps"], SPECS[number]["frame"]["fixed_length"] or size, rate, 100 * part)
