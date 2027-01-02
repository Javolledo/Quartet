"""Real devices against the chip: the wires of sigrok-dumps in its pins, sigrok as the witness of what they carry.

    python -B verif/captures/fetch.py                       # once: download and decode
    python -B verif/bench/run.py verif/captures             # the subset
    CAPTURES=all python -B verif/bench/run.py verif/captures
    CAPTURES=hello_world,msg_222 ...                        # any pieces of names

A case passes when the chip gives the bytes or frames of sigrok, in the same order, and nothing else. Every result,
with the capture time of the first difference, goes to sim_build/results.
"""
from bisect import bisect_right
from collections import Counter
import json
import os
from pathlib import Path
import sys

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Timer

from bench import Chip
from common import delay
from quartet.board import Board

import buses
import catalogue
import fetch
import listeners
from play import Playback, hold, invert, level, without_pulse
from tools import MODEL, Poll, clean, compare, errors, peek, record, times

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parents[1] / "examples"
sys.path += [str(EXAMPLES / name) for name in ("uart", "lin", "can", "ps2", "spi_target", "spi_tap", "i2c")]

import can as can_lib                                                      # noqa: E402
import i2c as i2c_lib                                                      # noqa: E402
import lin as lin_lib                                                      # noqa: E402
import ps2 as ps2_lib                                                      # noqa: E402
import spi_tap as tap_lib                                                  # noqa: E402
import spi_target as spi_lib                                               # noqa: E402
import uart as uart_lib                                                    # noqa: E402

os.environ.setdefault("SPAN", "1024")               # clocks the model runs ahead: an edge of a capture throws them away
RESULTS = HERE / "sim_build" / "results"


async def play_uart(dut, case, data, baud=None):
    baud = baud or case.settings["baud"]
    fmt = case.settings["fmt"]
    bits, parity, stop = int(fmt[0]), {"n": "none", "e": "even", "o": "odd"}[fmt[1]], int(fmt[2])
    expected = data["expected"]
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        clean(chip)
        wires = Playback(chip, data, ["ui3"], gap_ns=max(1e6, 40e9 / baud))     # longer than any DMX break
        wires.idle()
        board = Board()
        uart_lib.add(board, pins=("uio0", "ui3"), baud=baud, data_bits=bits, parity=parity, stop_bits=stop)
        await chip.load(board)
        port = await chip.host(lambda link: uart_lib.Uart(link, data_bits=bits, parity=parity, stop_bits=stop))
        await delay(20_000)
        sent, got = [], []
        chip.spawn(record(chip.wire("uio0").wire, sent))
        frame_ns = (bits + 3) * 1e9 / baud
        poll = Poll(chip, 40 * frame_ns, lambda: got.extend(port.receive()))
        await wires.run()
        await delay(3 * frame_ns)
        await poll.finish()
        differences = compare("bytes [value, framing, parity]", [[r.data, r.framing, r.parity] for r in got],
                              expected["frames"], times(data, expected["at"]))
        lost = await chip.host(lambda link: port.lost())
        if lost != (0, False) or any(r.lost for r in got):
            differences.append(f"bytes lost: {lost}")
        if sent:
            differences.append(f"the chip moved its transmit wire: {sent[:3]}")
        differences += await errors(chip)
    return differences, len(expected["frames"])


def lin_expected(expected, slots):
    """What a LIN node sees: every good header, and the data of the frames of up to `slots` identifiers. Each with the
    sample where the frame began, and the length per identifier: a node knows it from the schedule of its network."""
    frames = [f for f in expected["frames"] if f["id"] is not None and f["parity_ok"]]
    lengths = {}
    for f in frames:
        if f["checksum"] is not None and f["checksum_ok"] and f["data"]:
            lengths.setdefault(f["id"], Counter())[len(f["data"])] += 1
    lengths = {i: c.most_common(1)[0][0] for i, c in list(lengths.items())[:slots]}
    data = [f for f in frames if f["id"] in lengths and f["checksum"] is not None and f["checksum_ok"]]
    return frames, data, lengths


async def play_lin(dut, case, data):
    baud = case.settings["baud"]
    headers, responses, lengths = lin_expected(data["expected"], lin_lib.N_SLOTS)
    async with Chip(dut, {"uio0": 0}) as chip:
        clean(chip)
        chip.pull("uio0")
        wires = Playback(chip, data, ["uio0"], open_drain=True, gap_ns=200e9 / baud)    # a response may take 126 bits
        wires.idle()
        board = Board()
        lin_lib.add(board, pins=("uio0",), role="responder", baud=baud)
        await chip.load(board)
        node = await chip.host(lambda link: lin_lib.LinResponder(link))

        def listen(link):
            for identifier, length in lengths.items():
                node.subscribe(identifier, length)
        await chip.host(listen)
        await delay(3e9 / baud)
        got_headers, got_data, bad, seen = [], [], [], [0]

        def take(link):
            count, last, _ = node.status()
            got_headers.extend([(last or 0) & 0x3F] * ((count - seen[0]) & 0xFFFF))
            seen[0] = count
            for identifier in lengths:
                try:
                    response = node.received(identifier)
                except lin_lib.BadResponse as error:
                    bad.append((identifier, str(error), wires.seconds(get_sim_time("ps"))))
                    node.slots[identifier][3] = node._get(node.slots[identifier][0] + lin_lib.S_DONE)
                    continue
                if response is not None:
                    got_data.append([identifier, list(response)])

        async def watch():
            """Calls the host when a counter of the thread moves. The RTL has no window: there it polls."""
            words = [lin_lib.HEADERS] + [slot[0] + lin_lib.S_DONE for slot in node.slots.values()]
            before = None
            while True:
                await delay(5e9 / baud)
                now = [peek(chip, w) for w in words] if MODEL else None
                if now is None or now != before:
                    before = now
                    await chip.host(take)
        watcher = chip.spawn(watch())
        await wires.run()
        await delay(160e9 / baud)
        watcher.cancel()
        await delay(1000)
        await chip.host(take)
        differences = compare("headers", got_headers, [f["id"] for f in headers],
                              times(data, [f["at"] for f in headers]))
        differences += compare("responses [identifier, data]", got_data, [[f["id"], f["data"]] for f in responses],
                               times(data, [f["at"] for f in responses]))
        if bad:
            differences.append(f"{len(bad)} responses that the host rejects, first: identifier 0x{bad[0][0]:02X} "
                               f"{bad[0][1]} near {bad[0][2]:.6f} s")
        differences += await errors(chip)
    return differences, len(headers) + len(responses)


def can_frames(expected):
    good = [f for f in expected["frames"] if f["eof"] and not f["warnings"]]
    return [[f["id"], f["extended"], f["remote"], f["dlc"], f["data"]] for f in good], good


async def play_can(dut, case, data):
    rate = case.settings["rate"]
    frames, good = can_frames(data["expected"])
    bit_ps = 1e12 / rate
    async with Chip(dut, {"ui3": 0, "uio5": 1}) as chip:
        clean(chip)
        wires = Playback(chip, data, ["ui3"], gap_ns=40e9 / rate)
        wires.idle()
        board = Board()
        port = can_lib.add(board, rate=rate, pins=("ui3", "uio5"))
        await chip.load(board)
        await delay(4096 * 1000 / 60 + 40 * bit_ps / 1000)          # until the controller takes part
        bus = await chip.host(lambda link: can_lib.Can(link, port))
        sent, got = [], []
        chip.spawn(record(chip.wire("uio5").wire, sent))

        def poll():
            while (frame := bus.receive()) is not None:
                got.append([frame.identifier, frame.extended, frame.remote, frame.dlc, list(frame.data)])
        poller = Poll(chip, 300 * bit_ps / 1000, poll)
        await wires.run()
        await delay(200 * bit_ps / 1000)
        await poller.finish()
        differences = compare("frames [id, extended, remote, dlc, data]", got, frames,
                              times(data, [f["at"] for f in good]))
        # The capture already has the acknowledge of the real receiver. The chip listens on its own wire, so what it
        # sends does not come back: it has to be one dominant bit per frame, in the acknowledge slot of the capture.
        pulses = [(t, next((u for u, v in sent[i + 1:] if v == "1"), None)) for i, (t, v) in enumerate(sent) if v == "0"]
        slots = [(wires.when(f["ack"][0]), wires.when(f["ack"][1])) for f in good]
        differences += compare("acknowledges (one per frame)", len(pulses) * [1], len(slots) * [1], [])
        late = [(start - a) / bit_ps for (start, _), (a, _) in zip(pulses, slots)]
        wide = [(end - start) / bit_ps for start, end in pulses if end is not None]
        if len(pulses) == len(slots) and pulses:
            if max(map(abs, late)) > 0.5 or min(wide) < 0.8 or max(wide) > 1.2:
                differences.append(f"acknowledge: {min(late):+.2f} to {max(late):+.2f} bits from the slot of the capture, "
                                   f"{min(wide):.2f} to {max(wide):.2f} bits wide")
            print(f"acknowledge of the chip: {min(late):+.2f} to {max(late):+.2f} bits from the slot of the capture",
                  flush=True)
        status = await chip.host(lambda link: bus.status())
        if status.errors or status.dropped or status.receive_errors:
            differences.append(f"the controller counts errors: {status}")
        differences += await errors(chip)
    return differences, len(frames)


async def play_ps2(dut, case, data):
    expected = data["expected"]
    async with Chip(dut, {"uio0": 0, "uio1": 1}) as chip:
        clean(chip)
        wires = Playback(chip, data, ["uio0", "uio1"], open_drain=True, gap_ns=5e6)
        wires.idle()
        board = Board()
        ps2_lib.add(board, pins=("uio0", "uio1"), role="host")
        await chip.load(board)
        host = await chip.host(lambda link: ps2_lib.Ps2Host(link))
        await delay(20_000)
        got = []
        poller = Poll(chip, 5e6, lambda: got.extend(host.receive()))
        await wires.run()
        await delay(2e6)
        await poller.finish()
        differences = compare("codes [byte, ok]", [[c.data, c.ok] for c in got], expected["codes"],
                              times(data, expected["at"]))
        differences += await errors(chip)
    return differences, len(expected["codes"])


def lis3dh(registers, transfer):
    """What a write of this transfer does to the registers of a LIS3DH (data sheet, chapter 6.2): bit 7 of the first
    byte is read, bit 6 increments the address, bits 5 to 0 are the address. WHO_AM_I cannot be written."""
    command, payload = transfer[0], transfer[1:]
    if command & 0x80:
        return
    address = command & 0x3F
    for byte in payload:
        if address != 0x0F:
            registers[address] = byte
        if command & 0x40:
            address = (address + 1) & 0x3F


async def play_spi(dut, case, data):
    expected = data["expected"]
    mode = case.settings["mode"]
    order = list(case.channels)
    pins = [spi_lib.DEFAULT_PINS[name] for name in order]
    cs = order.index("cs")
    async with Chip(dut, {"ui5": 0, "ui3": 1, "ui4": 2, "uio0": 3}) as chip:
        clean(chip)
        wires = Playback(chip, data, pins, gap_ns=50_000)
        wires.idle(data["first"] | 1 << cs)     # a recording can begin inside a select, and the chip needs to see it fall
        board = Board()
        sources = spi_lib.add(board, mode=mode)
        await chip.load(board, sources)
        sensor = await chip.host(lambda link: spi_lib.SpiSensor(link))
        await delay(20_000)

        def registers():
            """Looks into the data memory of the model: no time of the host, so no gap of the capture is changed."""
            if not MODEL:
                return None
            return [peek(chip, 256 * (r & 1) + (r >> 1)) & 0xFF for r in range(64)]

        # The end of each transfer of sigrok is the next rise of the select
        rises = [s for (s, v), (_, u) in zip(data["edges"][1:], data["edges"]) if v >> cs & 1 and not u >> cs & 1]
        if data["edges"] and data["edges"][0][1] >> cs & 1 and not data["first"] >> cs & 1:
            rises.insert(0, data["edges"][0][0])
        model = [0] * 64
        model[0x0F], model[0x20] = 0x33, 0x07                       # reset values of the data sheet
        states, done = [], 0
        ends = []
        for transfer, at in zip(expected["transfers"], expected["at"]):
            lis3dh(model, transfer)
            states.append(list(model))
            ends.append(next((s for s in rises if s > at), data["samples"]))
        falls = [s for (s, v), (_, u) in zip(data["edges"][1:], data["edges"]) if u >> cs & 1 and not v >> cs & 1]
        first_wrong = []

        async def check():
            """After each transfer, just before the next select: the registers as sigrok's bytes leave them."""
            for i, end in enumerate(ends):
                following = next((s for s in falls if s >= end), data["samples"])
                target = wires.when(end) + min(5_000_000, max(wires.when(following) - wires.when(end) - 20_000, 0))
                await Timer(max(round(target - get_sim_time("ps")), 1), "ps")
                got = registers()
                if got is not None and got != states[i] and not first_wrong:
                    wrong = {hex(r): (got[r], states[i][r]) for r in range(64) if got[r] != states[i][r]}
                    first_wrong.append(f"registers after transfer {i} {expected['transfers'][i][:6]} at "
                                       f"{end / data['rate']:.6f} s: {{register: (chip, sigrok)}} {dict(list(wrong.items())[:4])}")
        player = chip.spawn(wires.run())
        await delay(1)
        checker = chip.spawn(check())
        await player
        await delay(100_000)
        await checker
        differences = list(first_wrong)
        final = await chip.host(lambda link: [sensor.read_reg(r) for r in range(64)])
        differences += compare("registers at the end", final, states[-1] if states else model, [])
        differences += compare("transfers counted", [await chip.host(lambda link: sensor.transactions())],
                               [len(expected["transfers"]) & 0xFFFF], [])
        differences += await errors(chip)
    return differences, len(expected["transfers"])


# Commands of a serial NOR flash that carry an address, and the dummy bytes after it (W25Q64JV, instruction set table)
ADDRESSED = {0x02: 0, 0x03: 0, 0x0B: 1, 0x20: 0, 0x52: 0, 0xD8: 0}


def flash_command(transfer):
    """[opcode, address, bytes after them] of one select, as the log of the tap says it."""
    opcode = transfer[0]
    if opcode in ADDRESSED and len(transfer) >= 4:
        return [opcode, int.from_bytes(bytes(transfer[1:4]), "big"), len(transfer) - 4 - ADDRESSED[opcode]]
    return [opcode, None, len(transfer) - 1]


async def play_tap(dut, case, data):
    """The tap with an empty table in the MISO wire: the controller has to get the bytes of the flash, and the log has to
    list the commands of the controller."""
    expected = data["expected"]
    names = tap_lib.DEFAULT_PINS
    pins = [names["cs"], names["sck"], names["mosi"], names["miso_in"]]
    async with Chip(dut, {"ui5": 0, "ui3": 1, "ui4": 2, "ui6": 3, "uio0": 4, "uo4": 5}) as chip:
        clean(chip)
        wires = Playback(chip, data, pins, gap_ns=1e6)           # the computer reads the log in the gaps
        wires.idle()
        board = Board()
        tap_lib.add(board)
        await chip.load(board)
        host = await chip.host(lambda link: tap_lib.Tap(link))
        await delay(20_000)
        got, lost, changes = [], [0], []
        chip.spawn(record(chip.wire(names["miso_out"]).wire, changes))

        def take():
            commands, missed = host.log()
            lost[0] += missed
            got.extend([c.opcode, c.address, c.length] for c in commands if c.opcode is not None)
        poller = Poll(chip, 100_000, take)
        await wires.run()
        await delay(100_000)
        await poller.finish()

        # MISO as the controller takes it: at each rising edge of the clock inside a select
        stamps = [t for t, _ in changes]
        replies, bits, previous = [], [], data["first"]
        for sample, levels in data["edges"]:
            if previous & 1 and not levels & 1:
                bits = []
            if levels & 2 and not previous & 2 and not levels & 1:
                i = bisect_right(stamps, wires.when(sample)) - 1
                bits.append(changes[i][1] if i >= 0 else "z")
            if levels & 1 and not previous & 1 and len(bits) >= 8:
                chunks = ["".join(bits[k:k + 8]) for k in range(0, len(bits) - 7, 8)]
                replies.append([int(c, 2) if set(c) <= {"0", "1"} else None for c in chunks])
            previous = levels
        differences = compare("MISO bytes of each select", replies, expected["replies"], times(data, expected["at"]))
        log = compare("log [opcode, address, length]", got, [flash_command(t) for t in expected["transfers"]],
                      times(data, expected["at"]))
        if log and lost[0]:                 # it keeps six: pulses of the select without a whole byte also take places
            log.append(f"the log lost {lost[0]} entries")
        differences += log
        differences += await errors(chip)
    return differences, len(expected["transfers"])


def i2c_addresses(transfers):
    """The addresses that a device of the capture answers, the ones with most written bytes first. Three at most."""
    seen = {}
    for one in transfers:
        if one["ack"]:
            written, count = seen.get(one["address"], (0, 0))
            seen[one["address"]] = written + (0 if one["read"] else len(one["bytes"])), count + 1
    return sorted(seen, key=lambda address: seen[address], reverse=True)[:3]


def scl_rises(data):
    """(sample of each rise of SCL, sample of the fall that ends that high time). Bit 1 of a sample is SCL."""
    result, previous, rise = [], data["first"], None
    for sample, levels in data["edges"]:
        if levels & 2 and not previous & 2:
            rise = sample
        elif previous & 2 and not levels & 2 and rise is not None:
            result.append((rise, sample))
            rise = None
        previous = levels
    if rise is not None:
        result.append((rise, rise))
    return result


def i2c_slots(data, transfers, address):
    """(sample of the rise, sample of the fall, transfer, whether the device at `address` pulls SDA low there). None:
    a bit that the device reads out, which the chip cannot be compared on."""
    rises = scl_rises(data)
    starts = [rise for rise, _ in rises]
    for number, one in enumerate(transfers):
        end = one["end"] if one["end"] is not None else data["samples"]
        mine = one["address"] == address
        for k, (rise, fall) in enumerate(rises[bisect_right(starts, one["at"]):bisect_right(starts, end)]):
            byte, bit = divmod(k, 9)
            low = False
            if mine and bit == 8 and byte == 0:
                low = bool(one["ack"])
            elif mine and not one["read"] and bit == 8 and byte <= len(one["bytes"]):
                low = bool(one["bytes"][byte - 1][1])
            elif mine and one["read"] and byte > 0 and bit < 8:
                low = None
            yield rise, fall, number, low


async def i2c_as(dut, data, address):
    """The chip as the device at `address`, with the other wires of the bus as the capture has them."""
    transfers = data["expected"]["transfers"]
    speed = 400_000 if data["scl_hz"] <= 410_000 else 1_000_000     # above 400,000 the target takes the line unit
    async with Chip(dut, {"uio0": 0, "uio1": 1}) as chip:
        clean(chip)
        wires = Playback(chip, data, ["uio0", "uio1"], open_drain=True, gap_ns=100_000)
        wires.idle()
        board = Board()
        # Registers of ones: the chip releases SDA when the recorded device is read, and does not disturb the bus
        i2c_lib.add(board, role="target", pins=("uio0", "uio1"), address=address, speed=speed, registers=b"\xff" * 256)
        await chip.load(board)
        sensor = await chip.host(lambda link: i2c_lib.I2cSensor(link))
        await delay(20_000)
        # What the chip itself pulls, apart from the wire: driver 4 + n of a wire is pin uio n of the chip
        drives = {name: [] for name in ("uio0", "uio1")}
        for n, name in enumerate(drives):
            chip.spawn(record(chip.bus.pin[chip.routes[name]].dev[4 + n].en, drives[name]))

        def registers():
            words = [peek(chip, i2c_lib.REGISTERS + i) for i in range(128)] if MODEL else None
            return words and [byte for word in words for byte in (word >> 8 & 0xFF, word & 0xFF)]

        # The registers after each write to this address, as the bytes of sigrok leave them
        model, count, states = [0xFF] * 256, 0, []
        for one in transfers:
            if one["address"] == address and not one["read"] and one["bytes"]:
                pointer = one["bytes"][0][0]
                for value, _ in one["bytes"][1:]:
                    model[pointer], pointer, count = value, (pointer + 1) % 256, count + 1
                if one["end"] is not None:
                    states.append((one["end"], list(model)))
        first_wrong = []

        async def check():
            for end, state in states:
                target = wires.when(end) + 3_000_000
                await Timer(max(round(target - get_sim_time("ps")), 1), "ps")
                got = registers()
                if got is not None and got != state and not first_wrong:
                    wrong = {hex(r): (got[r], state[r]) for r in range(256) if got[r] != state[r]}
                    first_wrong.append(f"0x{address:02X}: registers after the write that ends at {end / data['rate']:.6f} s:"
                                       f" {{register: (chip, sigrok)}} {dict(list(wrong.items())[:4])}")
        player = chip.spawn(wires.run())
        await delay(1)
        checker = chip.spawn(check())
        await player
        await delay(100_000)
        await checker
        differences = list(first_wrong)

        def pulled(changes, stamps, sample):
            i = bisect_right(stamps, wires.when(sample)) - 1
            return i >= 0 and changes[i][1] == "1"

        stamps = {name: [t for t, _ in changes] for name, changes in drives.items()}
        wrong = {}
        for rise, fall, number, low in i2c_slots(data, transfers, address):
            if low is None:
                continue
            got = [pulled(drives["uio0"], stamps["uio0"], sample) for sample in (rise, fall)]
            if got != [low, low]:
                one = transfers[number]
                kind = ("the chip does not acknowledge" if low else
                        "the chip pulls SDA where the recorded device did not acknowledge" if one["address"] == address
                        else "the chip pulls SDA in a transfer to another address")
                wrong.setdefault(kind, []).append((rise / data["rate"], one["address"]))
        for kind, places in wrong.items():
            differences.append(f"0x{address:02X}: {kind}: {len(places)} clocks, first at {places[0][0]:.6f} s "
                               f"(address 0x{places[0][1]:02X})")
        if any(value == "1" for _, value in drives["uio1"]):
            differences.append(f"0x{address:02X}: the chip pulls SCL")
        if not transfers or transfers[-1]["end"] is not None:
            final = await chip.host(lambda link: list(sensor.read(0, 256)))
            differences += compare(f"0x{address:02X}: registers at the end", final, model, [])
            differences += compare(f"0x{address:02X}: bytes counted", [await chip.host(lambda link: sensor.written())],
                                   [count & 0xFFFF], [])
        differences += await errors(chip)
    return differences


async def play_i2c(dut, case, data):
    differences = []
    for address in i2c_addresses(data["expected"]["transfers"]):
        differences += await i2c_as(dut, data, address)
    return differences, len(data["expected"]["transfers"])


PLAY = dict(uart=play_uart, lin=play_lin, can=play_can, ps2=play_ps2, spi=play_spi, tap=play_tap, i2c=play_i2c,
            **listeners.PLAY, **buses.PLAY)


def chosen():
    """Cases of CAPTURES that fetch.py has prepared and whose wires move."""
    result, missing = [], []
    for case in fetch.select(os.getenv("CAPTURES", "").replace(",", " ").split()):
        data = fetch.prepared(case)
        if data is None:
            missing.append(case.name)
        elif data["edges"] and (case.protocol != "i2c" or i2c_addresses(data["expected"]["transfers"])):
            result.append(case)
    if missing:
        raise SystemExit(f"{len(missing)} cases are not prepared, first {missing[0]}: run verif/captures/fetch.py")
    return result


def report(case, differences, items, data, suffix=""):
    RESULTS.mkdir(parents=True, exist_ok=True)
    protocol = catalogue.AGAIN.get(case.protocol) or catalogue.classify(case.path)[0]
    result = dict(name=case.name, protocol=protocol, path=case.path, items=items,
                  cut=data["cut"], note=case.settings.get("note", ""), differences=differences)
    (RESULTS / (fetch.stem(case) + suffix + ".json")).write_text(json.dumps(result))
    print(f"{case.name}{suffix}: {items} items, " + ("EQUAL" if not differences else "DIFFERENT") +
          "".join(f"\n    {d}" for d in differences), flush=True)


def add_test(case):
    async def test(dut):
        data = fetch.prepared(case)
        differences, items = await PLAY[case.protocol](dut, case, data)
        report(case, differences, items, data)
        assert not differences, differences[0]
    test.__name__ = test.__qualname__ = "capture_" + fetch.stem(case).replace("/", "_").replace(".", "_")
    globals()[test.__name__] = cocotb.test()(test)


for one in chosen():
    add_test(one)


# Negative controls. The expected result stays that of the whole capture: the chip has to differ from it.

def middle(items):
    return len(items) // 2


# The wire that carries the data, where it is not the last one of the case
DATA_WIRE = dict(sd="cmd", ac97="sdata", microwire="di", sd_spi="mosi", modbus="rx", listen="mosi")
# What begins where sigrok reads an item, where the chip sends some of them itself: only what it has to understand
STARTS = dict(sle4442=lambda expected: [at for at, _ in expected["commands"]],
              pdi=lambda expected: [at for at, (_, device) in zip(expected["at"], expected["items"]) if not device])


def broken(case, data):
    """The capture with one bit inverted in the middle of a frame, or, in the newer protocols, without one pulse of the
    item in the middle. A tag counts the periods of the field: there the field stops for 500 us."""
    expected, rate = data["expected"], data["rate"]
    if case.protocol in listeners.PLAY or case.protocol in buses.PLAY:
        starts = STARTS.get(case.protocol, lambda expected: expected["at"])(expected)
        at, line = starts[middle(starts)], list(case.channels).index(DATA_WIRE.get(case.protocol, [*case.channels][-1]))
        if "coil" in case.channels:
            return hold(data, line, at + 2e-3 * rate, at + 2.5e-3 * rate)
        return without_pulse(data, line, at)
    if case.protocol == "uart":
        bit = rate / case.settings["baud"]
        at = expected["at"][middle(expected["at"])]                     # where data bit 0 begins
        return invert(data, 0, at + 2 * bit, at + 3 * bit)
    if case.protocol == "lin":
        bit = rate / case.settings["baud"]
        frames = [f for f in expected["frames"] if f["data"] and f["checksum_ok"]]
        falls = [s for s, v in data["edges"] if not v & 1 and s > frames[middle(frames)]["at"]]
        for start in falls[3:]:                                         # break, sync, identifier, then data
            sample = start + 2.5 * bit
            if not level(data, 0, sample):
                return invert(data, 0, start + 2 * bit, start + 3 * bit)
        raise AssertionError("no bit to invert")
    if case.protocol == "can":
        bit = rate / case.settings["rate"]
        frame = can_frames(expected)[1][middle(can_frames(expected)[1])]
        return invert(data, 0, frame["at"] + 30 * bit, frame["at"] + 31 * bit)
    if case.protocol == "ps2":
        at = expected["at"][middle(expected["at"])]
        falls = [s for (s, v), (_, u) in zip(data["edges"][1:], data["edges"]) if u & 2 and not v & 2 and s > at]
        return invert(data, 0, falls[3] - (falls[3] - falls[2]) / 2, falls[3] + (falls[4] - falls[3]) / 2)
    if case.protocol == "i2c":                                          # a bit of the first register that is written
        transfers = expected["transfers"]
        address = i2c_addresses(transfers)[0]
        one = next(t for t in transfers if t["address"] == address and not t["read"] and len(t["bytes"]) > 1)
        rises = [pair for pair in scl_rises(data) if pair[0] > one["at"]]
        k = 9 * 2 + 3                                                   # address, register number, then the value
        return invert(data, 0, rises[k - 1][1] + 1, rises[k][1] + 1)   # SDA changes only while SCL is low
    order = list(case.channels)
    sck = order.index("sck")
    if case.protocol == "tap":                                          # a bit of the flash, in the longest select
        line = order.index("miso")
        transfer, at = max(zip(expected["replies"], expected["at"]), key=lambda one: len(one[0]))
    else:
        line = order.index("mosi")
        writes = [(t, at) for t, at in zip(expected["transfers"], expected["at"]) if len(t) > 1 and not t[0] & 0x80]
        transfer, at = writes[-1]                                       # the last write: nothing writes over it
    rises = [s for (s, v), (_, u) in zip(data["edges"][1:], data["edges"])
             if v >> sck & 1 and not u >> sck & 1 and s >= at - 1]
    k = 8 * len(transfer) - 4                                           # a bit of the last byte
    half = (rises[k] - rises[k - 1]) / 2
    return invert(data, line, rises[k] - half / 2 - 1, rises[k] + half)


def add_negative(name, case, suffix, **change):
    async def test(dut):
        data = fetch.prepared(case)
        played = dict(data) if change else broken(case, data)
        differences, items = await PLAY[case.protocol](dut, case, played, **change)
        report(case, differences, items, data, suffix)
        if case.protocol in DIFFERENT:                                  # not the difference that is there without it
            whole, _ = await PLAY[case.protocol](dut, case, fetch.prepared(case))
            assert differences != whole, "the error was not noticed"
        assert differences, "the error was not noticed"
    test.__name__ = test.__qualname__ = name
    globals()[name] = cocotb.test()(test)


CONTROLS = dict(
    uart="uart/hello_world/8n1/hello_world_8n1_115200", lin="uart/lin/lin_generated/single_frame",
    can="can/microchip_mcp2515dm-bm/mcp2515dm-bm-125kbits_msg_222_5bytes", ps2="ps2/keyboard/ps2_keyboard_asdfgh_no_inhibit",
    spi="spi/adf4351/set-4000mhz", i2s="i2s/2ch-32bit-8khz/2ch-32bit-8khz",
    listen="spi/spiflash/fidelix_fm25q32/cmd/0x02_32bytes:listen", tap="spi/spiflash/adesto_at45db161e/adesto_at45db161e_basic:tap",
    i2c="i2c/potentiometer/analog_devices_ad5258/ad5258_read_32_write_63_read_63",
    ac97="ac97/analog_devices_ad1981a/ac97_ad1981a_powerup2", am230x="am230x/am2302/tests/am2302_1mhz_3samples",
    pdi="avr_pdi/atxmega128a1/atxmega128a1-pdi-flash-verify-blinky", caliper="caliper/caliper55.55mm",
    cec="cec/tv_sony_amp_yamaha_switch_off_seq:amplifier", dcf77="dcf77/pollin_dcf1_module/dcf77_480s",
    dmx_lamp="dmx512/sgm/regia_0:dmx_lamp", dsi="dsi/rako_wda-600/rako_wda-600_dsi",
    flexray="flexray/arbitrary_traffic/flexray_2s16_0d_one_cycle",
    rc5="ir/rc-5/hama_8in1/vcr_philips_0082_button1_hold_one_bogus_packet",
    rc6="ir/rc-6/philips/philips_rc2143604_numbers", sirc="ir/sirc/sirc-2",
    led="led/ws281x_rgbw/ws281x_RGBW_4MHz_snippet", maple="maple_bus/bus_enumeration",
    mdio="mdio/lan8720a/lan8720a_read_write_read", microwire="microwire/microchip_93lc46b/microchip_93lc46b",
    sda2506="nonstandard_eeproms/siemens_sda2506/blaupunkt-enter-wrong-code", qi="qi/noname-samsung5/noname-samsung5",
    pt2262="rc/pt2262/maplin_l95ar/maplin_l95ar_three_a", em4100="rfid/em4100/rdm630/em4100_01092ade55_keyfob",
    t55xx="rfid/t55xx/em4305_write", em4305="rfid/t55xx/em4305_write:em4305",
    j1850="sae-j1850/vpw/P01_bench_by_itself/P01_bench_by_itself",
    sd="sdcard/sd_mode/card_reader/unknown_card/cmd55_r1_acmd51_r1",
    sd_spi="sdcard/spi_mode/write_single_block/data_transfer_complete_simulated:crc",
    sle4442="sle44xx/sle4442/sle4442_psc_correct", max72xx="spi/max7219/max7219:max72xx",
    swim="swim/flash_prog/sample1:entry", tdm="tdm_audio/tdm-8ch-16bit-cap1",
    nmea="uart/gps/mtk3339/mtk3339_8n1_9600:nmea", midi="uart/midi/rockband_wireless_keyboard_wii/midi_idle:midi",
    modbus="uart/modbus_rtu/flowmeter/flowmeter_graph_tool:modbus", wiegand="wiegand/36bit/wiegand-8a640910",
    xy2_100="xy2-100/xy2-100_16Mhz_Testfile")
DIFFERENT = ()                                                          # protocols without one equal capture

if os.getenv("NEGATIVE", "1") != "0":
    every = {c.name: c for c in catalogue.cases()}
    picked = {c.name for c in chosen()}
    for protocol, name in CONTROLS.items():
        if name in picked:
            add_negative(f"negative_bit_{protocol}", every[name], ":bit")
    if CONTROLS["uart"] in picked:
        add_negative("negative_rate_uart", every[CONTROLS["uart"]], ":rate", baud=57_600)
