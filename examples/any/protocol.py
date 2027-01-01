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
from common import Timebase, delay  # noqa: E402
from draw import draw_protocols  # noqa: E402
from engine import Checker, ErrorInjection, Transmitter  # noqa: E402
from quartet.board import Board  # noqa: E402
import any as protocols  # noqa: E402
import answer  # noqa: E402
import frame as wire  # noqa: E402
import receive as rx  # noqa: E402
import send as tx  # noqa: E402

SEED, COUNT = os.environ.get("ANY_SEED", "rehearsal"), int(os.environ.get("ANY_COUNT", "300"))
SPECS = {spec["id"]: spec for spec in draw_protocols(SEED, COUNT)[0]}
IDS = [int(i) for i in os.environ.get("ANY_IDS", "119,8,58,105,54,55").split(",")]
FRAMES = 6
# The checker of the engine takes each symbol of PDM for a whole bit, and looks for the end of a frame with many zeros up to 3 bits later
CHECKER_GAP = {"pdm": 3.5}
SPOIL = os.environ.get("ANY_SPOIL", "")             # negative control: "program" or "fabric"
STREAM = 50                         # frames without a pause
DATA, SECOND = "uio0", "uio1"


@cache
def compiled(number):
    """What the compiler accepts, or its refusal."""
    spec = SPECS[number]
    silence = CHECKER_GAP.get(spec["line_code"]["kind"])
    make = {"only_listen": tx.sender, "only_speak": rx.receiver, "cmd_resp": lambda s: answer.answerer(s, silence)}
    try:
        return make[spec["conversation"]["mode"]](spec)
    except rx.NoFit as reason:
        return reason


def free(chip):
    """The devices of an earlier test let the wires go."""
    for name in (DATA, SECOND):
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
    return {"data": chip.wire(DATA, driver)}


def payloads(spec, rng):
    """Random lengths and contents, with the shortest and the longest one."""
    fixed = spec["frame"]["fixed_length"]
    lengths = [fixed] * FRAMES if fixed else [1, 64] + [rng.randint(1, 64) for _ in range(FRAMES - 2)]
    return [bytes(rng.randrange(256) for _ in range(n)) for n in lengths]


def spoiled(board, sends, logic=None):
    """One wrong bit in the program, or wrong words in the configuration. If the chip sends, it is where the checker of the engine sees it.
    logic: Verilog of the eFPGA that sends."""
    if SPOIL == "program":
        thread = board._threads[0, 0]
        words, op = list(thread["words"]), 0xB if sends else 0xC
        # receiving, a byte goes to the next address. Sending, the last word of a frame comes from the address before it
        places = [i for i, w in enumerate(words) if w >> 12 == op and w >> 6 & 7 == 1]
        words[places[-1 if sends else 0]] ^= 1
        thread["words"] = tuple(words)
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
        await chip.load(board, {0: receiver.program})
        port = await chip.host(lambda link: rx.Port(link, receiver))
        bit = 1e9 / spec["rate_bps"]
        await delay(20_000 + 20 * bit)
        sent, bad, got = payloads(spec, rng), rng.randrange(1, FRAMES), []
        for number, payload in enumerate(sent):
            await device.send_frame(payload, inject=ErrorInjection(bad_bit=number == bad))
            if number % 2:                          # two frames one right after the other, and then the host reads them
                await delay(max(30 * bit, 600 * 1e9 / receiver.hz))
                got += await chip.host(lambda _: port.receive())
                await delay(10 * bit)
            else:
                await delay(wire.min_gap_bits(spec) * bit)
        lost = await chip.host(lambda _: port.lost())
    assert lost == (0, False), f"lost {lost}"
    assert len(got) == FRAMES, f"{len(got)} frames of {FRAMES}"
    checked = spec["check"]["kind"] != "none"
    for number, (payload, (data, good)) in enumerate(zip(sent, got)):
        if number != bad:
            assert (data, good) == (payload, True), f"frame {number}: {payload.hex()} came as {data.hex()}, {good}"
        else:
            assert not good if checked else data != payload, f"the wrong bit of frame {number} was not seen"


async def sends(dut, spec):
    """Every frame passes the checker of the engine: line code, rate, stuffing, check and payload."""
    rng = random.Random(f"{SEED} {spec['id']}")
    board = Board()
    sender = tx.add(board, spec, pins=(DATA, SECOND), found=compiled(spec["id"]))
    spoiled(board, True, sender.units[-1])
    async with Chip(dut, {DATA: 0, SECOND: 1}, hz=sender.hz) as chip:
        free(chip)
        listener = wires(chip, spec, None)
        await chip.load(board, {0: sender.program})
        checker = Checker(spec, listener, chip.report)
        chip.spawn(checker.run())
        port = await chip.host(lambda link: tx.Port(link, sender, CHECKER_GAP.get(spec["line_code"]["kind"])))
        sent = payloads(spec, rng)
        for payload in sent:
            await chip.host(lambda _: port.send(payload))
        await chip.host(lambda _: port.flush())
        await delay(80 * 1e9 / spec["rate_bps"])
        late = await chip.host(lambda _: port.late())
        chip.report.clean()
    assert [frame.payload for frame in checker.frames] == sent, [frame.payload for frame in checker.frames]
    assert not late, "a word came late"


async def streams(dut, spec, bytes_each):
    """The same frame length many times without a pause, while the host takes or gives the payloads as fast as it can.
    Returns (bit/s of payload, part of the time that the wire was busy)."""
    rng = random.Random(f"{SEED} {spec['id']} stream")
    size = spec["frame"]["fixed_length"] or bytes_each
    frames = [bytes(rng.randrange(256) for _ in range(size)) for _ in range(STREAM)]
    bit, gap = 1e9 / spec["rate_bps"], max(CHECKER_GAP.get(spec["line_code"]["kind"], 0), wire.min_gap_bits(spec))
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
    return [bytes(rng.randrange(256) for _ in range(n)) for n in ([fixed] * 4 if fixed else [1, most, rng.randint(1, most), rng.randint(1, most)])]


def commands(spec, rng):
    """All four answers are asked for."""
    return [bytes([p[0] & 0xFC | n % 4]) + p[1:] for n, p in enumerate(payloads(spec, rng))]


async def edge(pins, bit, most_ns):
    """True when the data wire moves, False if it stays quiet so long. It begins after the last edge of the device itself."""
    await delay(bit / 2)
    pin, start = pins.get("data") or pins["dp"], get_sim_time("ns")
    await First(pin.rising(), pin.falling(), delay(most_ns))
    return get_sim_time("ns") - start < most_ns - 0.01


async def answers(dut, spec, sign):
    """Commands one after another, each one after the shortest silence. The checker of the engine sees both directions."""
    rng = random.Random(f"{SEED} {spec['id']} {sign}")
    board, bit = Board(), 1e9 / spec["rate_bps"]
    table = four_answers(spec, rng)
    a = answer.add(board, spec, table, pins=(DATA, SECOND), found=compiled(spec["id"]))
    spoiled(board, True, a.units[-1])
    async with Chip(dut, {DATA: 0, SECOND: 1}, hz=a.hz) as chip:
        free(chip)
        clock, listener, pins = spec["clock"], wires(chip, spec, None), wires(chip, spec)
        device = Transmitter(spec, pins, Timebase(sign * clock["ppm"], clock["jitter_ns"], seed=spec["id"]))
        await chip.load(board, {0: a.receiver.program})
        port = await chip.host(lambda link: answer.Port(link, a))
        gap = max(CHECKER_GAP.get(spec["line_code"]["kind"], 0), wire.min_gap_bits(spec)) * bit
        limit = spec["conversation"]["response_max_ns"]
        await delay(20_000 + 20 * bit)

        async def command(payload):
            await device.send_frame(payload)
            device.release()
            assert await edge(listener, bit, limit + 20 * bit), "no answer"
            chosen = table[payload[0] & 3]
            await delay(wire.edges(spec, chosen)[1] * a.div * a.ticks * 1e9 / a.hz + gap)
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
            chip.report.clean()
            assert [frame.payload for frame in checker.frames] == wanted, [frame.payload for frame in checker.frames]
            assert got == [(payload, True) for payload in commands], got
            task.cancel()

        await exchange(commands(spec, rng))
        if spec["check"]["kind"] != "none":
            await device.send_frame(payloads(spec, rng)[-1], inject=ErrorInjection(bad_bit=True))
            device.release()
            assert not await edge(listener, bit, limit + 20 * bit), "an answer to a command with a wrong bit"
            assert [good for _, good in await chip.host(lambda _: port.receive())] == [False], "the wrong bit was not seen"
        await exchange(payloads(spec, rng)[-2:])
        assert await chip.host(lambda _: port.lost()) == (0, False)


@cocotb.test()
@cocotb.parametrize(number=IDS, sign=(-1, 1))
async def cmd_resp(dut, number, sign):
    if SPECS[number]["conversation"]["mode"] != "cmd_resp":
        return
    refusal = compiled(number)
    if isinstance(refusal, rx.NoFit):
        dut._log.info("%d no fit: %s: %s", number, refusal.key, refusal)
        return
    await answers(dut, SPECS[number], sign)
    dut._log.info(" %d speaks", number)


@cocotb.test()
@cocotb.parametrize(number=IDS, sign=(-1, 1))
async def only_speak(dut, number, sign):
    if SPECS[number]["conversation"]["mode"] != "only_speak":
        return
    refusal = compiled(number)
    if isinstance(refusal, rx.NoFit):
        dut._log.info("%d no fit: %s: %s", number, refusal.key, refusal)
        return
    start = get_sim_time("us")
    await receives(dut, SPECS[number], sign)
    dut._log.info(" %d speaks, %.0f us", number, get_sim_time("us") - start)


@cocotb.test()
@cocotb.parametrize(number=IDS)
async def only_listen(dut, number):
    if SPECS[number]["conversation"]["mode"] != "only_listen":
        return
    refusal = compiled(number)
    if isinstance(refusal, rx.NoFit):
        dut._log.info("%d no fit: %s: %s", number, refusal.key, refusal)
        return
    await sends(dut, SPECS[number])
    dut._log.info(" %d speaks", number)


@cocotb.test(skip="ANY_CONTROL" not in os.environ)
@cocotb.parametrize(number=IDS, sign=(-1, 1))
async def control(dut, number, sign):
    """Without the program: a second device of the engine, with an exact clock, plays the chip with the same payloads and silences. If the
    checker refuses this too, the fault is not in the chip."""
    spec, talks = SPECS[number], SPECS[number]["conversation"]["mode"] == "cmd_resp"
    bit, silence = 1e9 / spec["rate_bps"], max(CHECKER_GAP.get(spec["line_code"]["kind"], 0), wire.min_gap_bits(spec))
    rng = random.Random(f"{SEED} {number} {sign}" if talks else f"{SEED} {number}")
    if talks:
        table = four_answers(spec, rng)
        frames = [frame for payload in commands(spec, rng) for frame in (payload, table[payload[0] & 3])]
    else:
        frames = payloads(spec, rng)
    async with Chip(dut, {DATA: 0, SECOND: 1}) as chip:
        free(chip)
        checker, clock = Checker(spec, wires(chip, spec, None), chip.report), spec["clock"]
        chip.spawn(checker.run())
        exact = Transmitter(spec, wires(chip, spec, 1), Timebase(0, 0, seed=1))
        device = Transmitter(spec, wires(chip, spec, 0), Timebase(sign * clock["ppm"], clock["jitter_ns"], seed=number)) if talks else exact
        await delay(20 * bit)
        for place, payload in enumerate(frames):
            sends = exact if place % 2 or not talks else device
            start = get_sim_time("ns")
            await sends.send_frame(payload)
            sends.release()
            left = wire.edges(spec, payload)[1] * bit - (get_sim_time("ns") - start)       # the last bits may rest at the idle level
            await delay(max(left, 0) + (silence + answer.MARGIN) * bit)
        await delay(80 * bit)
        chip.report.clean()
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
    found = compiled(number)
    if SPECS[number]["conversation"]["mode"] == "cmd_resp" or isinstance(found, rx.NoFit):
        return
    rate, part, _ = await streams(dut, SPECS[number], size)
    dut._log.info("STREAM %d %s %d bit/s, %d bytes: %.0f bit/s of payload, %.0f %%", number, SPECS[number]["conversation"]["mode"],
                  SPECS[number]["rate_bps"], SPECS[number]["frame"]["fixed_length"] or size, rate, 100 * part)
