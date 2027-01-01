"""The captures of the protocols of examples/pulse_family, coded_family and others, in the pins of the chip. Each player
puts the receiver of the example on the board as its README says, plays the wires, and compares what the host is given.

PLAY: a player for each protocol, async (dut, case, data) -> (differences, items)."""
from bisect import bisect_left, bisect_right
from datetime import datetime
from pathlib import Path
import sys

from cocotb.simtime import get_sim_time
from cocotb.triggers import First, Timer, ValueChange

from bench import Chip
from common import delay
from quartet import isa
from quartet.board import Board

from play import Playback, release, rises
from tools import Line, Poll, clean, compare, errors, record, times

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
sys.path += [str(EXAMPLES / name) for name in ("pulse_family", "coded_family", "ir_rc5", "mdio", "avr_pdi", "dcf77",
                                               "xy2_100", "sdcard_sd", "external_clock")]

import avr_pdi                                                              # noqa: E402
import coded_family as coded                                               # noqa: E402
import dcf77                                                                # noqa: E402
import external_clock as external                                          # noqa: E402
import ir_rc5                                                               # noqa: E402
import mdio                                                                 # noqa: E402
import pulse_family as pulse                                                # noqa: E402
import xy2_100                                                              # noqa: E402
import sdcard_sd                                                            # noqa: E402


def pictures(what, got, expected, when):
    """Like compare(), but it names the lamp."""
    if got != expected and len(got) == len(expected):
        i, lamp = next((i, k) for i, (a, b) in enumerate(zip(got, expected)) for k in range(len(b)) if a[k:k+1] != b[k:k+1])
        wrong = sum(x != y for a, b in zip(got, expected) for x, y in zip(a, b))
        return [f"{what}: {wrong} lamps of {sum(map(len, expected))} differ. First is lamp {lamp} of picture {i} at "
                f"{when[i]:.6f} s of the capture: chip {got[i][lamp:lamp+1]}, sigrok {expected[i][lamp]}"]
    lengths = compare(what, [len(one) for one in got], [len(one) for one in expected], when)
    return lengths or compare(what, got, expected, when)


def plain(item):
    """Tuples, bytes and named tuples as lists, like the expected items, which come from JSON."""
    return [plain(part) for part in item] if isinstance(item, (tuple, list, bytes, bytearray)) else item


def matched(got, expected):
    """got, with None where sigrok does not say a field: the capture ends inside that item. The chip may have it or not."""
    if len(got) == len(expected) - 1 and isinstance(expected[-1], list) and None in expected[-1]:
        expected.pop()
    for mine, his in zip(got, expected):
        if isinstance(his, list) and len(mine) == len(his):
            mine[:] = [None if b is None else a for a, b in zip(mine, his)]
    return got


async def listen(dut, data, pins, set_up, read, *, gap_ms, poll_ms, rest=None, hz=60_000_000, open_drain=False,
                 watch=None, expected=None, what="messages", compared=compare, ignore=None):
    """The chip as a receiver that only listens. set_up(board) returns a function of the link that makes the host's side,
    and read(side) what has arrived since the last call. rest: levels before the capture starts, if it starts inside a
    message. watch(chip, wires) runs after the load and returns a function that gives more differences at the end."""
    expected = data["expected"]["items"] if expected is None else expected
    async with Chip(dut, {pin: i for i, pin in enumerate(pins)}, hz=hz) as chip:
        clean(chip)
        wires = Playback(chip, data, pins, open_drain=open_drain, gap_ns=gap_ms * 1e6)
        wires.idle(rest)
        board = Board()
        make = set_up(board)
        await chip.load(board)
        side = await chip.host(make)
        await delay(50_000)
        more = watch and watch(chip, wires)
        got = []
        poll = Poll(chip, poll_ms * 1e6, lambda: got.extend(plain(read(side))))
        await wires.run()
        await delay(gap_ms * 1e6)
        await poll.finish()
        differences = compared(what, matched(got, expected), expected, times(data, data["expected"]["at"]))
        lost = getattr(side, "lost", 0)
        lost = await chip.host(lambda link: lost()) if callable(lost) else lost
        if lost[0] if isinstance(lost, tuple) else lost:
            differences.append(f"the driver says that it lost messages: {lost}")
        if more:
            differences += more()
        differences += await errors(chip, ignore)
    return differences, len(expected)


# ---- examples/pulse_family
async def play_sirc(dut, case, data):
    def set_up(board):
        port = pulse.add_sony_receiver(board)
        return lambda link: pulse.SonyReceiver(link, port)
    return await listen(dut, data, ["uio1"], set_up, lambda side: side.read(), gap_ms=5, poll_ms=20, rest=1,
                        what="keys [command, address, extended, bits]")


async def play_rc6(dut, case, data):
    def set_up(board):
        port = pulse.add_rc6_receiver(board)
        return lambda link: pulse.Rc6Receiver(link, port)
    return await listen(dut, data, ["uio1"], set_up, lambda side: side.read(), gap_ms=5, poll_ms=20,
                        what="keys [address, command, toggle, mode]")


async def play_rc5(dut, case, data):
    """With a second wire, the first one is the light with its carrier, and the second, which sigrok reads, stays out."""
    def set_up(board):
        ir_rc5.add(board, pins=(None, None, "ui3"))
        return lambda link: ir_rc5.Rc5(link)
    pins = ["ui3", "ui4"][:len(case.channels)]
    return await listen(dut, data, pins, set_up, lambda side: side.receive(), gap_ms=10, poll_ms=50,
                        what="keys [address, command, toggle]")


async def play_caliper(dut, case, data):
    def set_up(board):
        port = pulse.add_caliper_reader(board)
        return lambda link: pulse.CaliperReader(link, port)
    return await listen(dut, data, ["uio0", "uio1"], set_up, lambda side: side.read(), gap_ms=12, poll_ms=20,
                        what="readings [value, unit]")


async def play_wiegand(dut, case, data):
    """The driver's read() takes cards of 26 bits. messages() gives the bits of any card."""
    def set_up(board):
        port = pulse.add_door_panel(board)
        return lambda link: pulse.DoorPanel(link, port)
    return await listen(dut, data, ["uio0", "uio1"], set_up, lambda side: side.messages(), gap_ms=40, poll_ms=40,
                        what="cards, bits")


async def play_em4100(dut, case, data):
    """A number that had begun when the capture starts does not count: the chip times from the first edge on."""
    whole = [at >= data["edges"][0][0] for at in data["expected"]["at"]]
    data["expected"] = {name: [one for one, keep in zip(data["expected"][name], whole) if keep] for name in ("items", "at")}

    def set_up(board):
        port = pulse.add_rfid_reader(board)
        return lambda link: pulse.RfidReader(link, port)
    return await listen(dut, data, ["uio1"], set_up, lambda side: ["%010X" % n for n in side.read()], gap_ms=5,
                        poll_ms=5, what="numbers")


async def play_led(dut, case, data):
    """The chip in the place of the first lamps of the strip."""
    lamps, order = case.settings["lamps"], case.settings["order"]
    kind = pulse.WS2812._replace(order=order)       # the recorded strip with white has the times of a WS2812 too
    words = 2 * (lamps * len(order) // 2 + 3)
    buffer = dict(buffer=(isa.data_address(1), words)) if words > 128 else {}

    def set_up(board):
        port = pulse.add_led_lamps(board, lamps, kind=kind, **buffer)
        return lambda link: pulse.LedLamps(link, port)

    def read(side):
        return [["".join("%02x" % lamp["RGBW".index(c)] for c in order) for lamp in picture] for picture in side.read()]
    expected = [picture[:lamps] for picture in data["expected"]["items"]]
    return await listen(dut, data, ["uio1"], set_up, read, gap_ms=0.5, poll_ms=0.3, expected=expected, what="pictures",
                        compared=pictures)


async def play_cec(dut, case, data):
    """The chip has the address of one end of the recorded line. It has to read what is for it, and to acknowledge what
    that end acknowledged."""
    address = case.settings["address"]
    items = data["expected"]["items"]
    mine = [one for one in items if one[0][0] & 15 in (address, 15) and one[0][0] >> 4 != address]
    expected = [[one[0][0] >> 4, one[0][0] & 15, one[0][1:]] for one in mine]
    taken = sum(len(one[0]) for one in mine if one[0][0] & 15 == address)

    def set_up(board):
        port = pulse.add_cec(board, address=address)
        return lambda link: pulse.Cec(link, port)

    def watch(chip, wires):
        pulls = []
        chip.spawn(record(chip.bus.pin[chip.routes["uio0"]].dev[4].en, pulls))

        def check():
            own = [one for one in items if one[0][0] >> 4 == address and one[0][0] & 15 == address]
            count = sum(level == "1" for _, level in pulls)
            return compare("acknowledged bytes", [count], [taken + len(own)], [])
        return check
    return await listen(dut, data, ["uio0"], set_up, lambda side: side.read(), gap_ms=25, poll_ms=60, open_drain=True,
                        expected=expected, watch=watch, what="messages [from, to, data]")


async def play_am230x(dut, case, data):
    """The chip asks, and the recorded sensor answers: each answer starts when the chip lets go of the wire, as it did in
    the capture when the recorded controller let go."""
    expected, found = data["expected"], []
    async with Chip(dut, {"uio0": 0}) as chip:
        clean(chip)
        chip.pull("uio0", 1, rise_ns=1_000)
        board = Board()
        ports = pulse.add_climate_controller(board)
        await chip.load(board)
        side = await chip.host(lambda link: pulse.ClimateController(link, ports))
        wire = chip.wire("uio0")
        for start, end in zip(expected["at"], expected["ends"]):
            asked = max(s for s, _ in data["edges"] if s < start)
            edges = []                                          # until the wire rests for 1 ms
            for s, v in data["edges"]:
                if s > asked:
                    if s > end and s - asked - edges[-1][0] > data["rate"] // 1000:
                        break
                    edges.append([s - asked, v])
            answer = Playback(chip, dict(data, first=1, edges=edges, samples=edges[-1][0]), ["uio0"], open_drain=True)
            answer.idle()

            async def sensor():
                await wire.falling()
                await wire.rising()
                await answer.run()
            task = chip.spawn(sensor())
            climate = await chip.host(lambda link: side.read())
            await task
            await delay(1_000_000)
            if climate is None:
                found.append(None)
                continue
            raw = [round(climate.humidity * 10), round(abs(climate.temperature) * 10) | (climate.temperature < 0) << 15]
            found.append([raw[0] >> 8, raw[0] & 255, raw[1] >> 8, raw[1] & 255])
        differences = compare("answers, bytes without the sum", found, [one[:4] for one in expected["items"]],
                              times(data, expected["at"]))
        differences += await errors(chip)
    return differences, len(expected["items"])


# ---- examples/coded_family
def simple(add, side, *, gap_ms, poll_ms=20, pin="uio1", what="messages", read=lambda side: side.read(), **settings):
    """A player of a receiver with one wire."""
    async def play(dut, case, data):
        def set_up(board):
            port = add(board, pin, **settings)
            return lambda link: side(link, port)
        return await listen(dut, data, [pin], set_up, read, gap_ms=gap_ms, poll_ms=poll_ms, what=what)
    return play


play_t55xx = simple(coded.add_t55xx_tag, coded.T55xxTag, gap_ms=5, what="commands [page, block, data, lock, password]",
                    read=lambda side: [["reset"] if one.block is None else one for one in side.read()])
play_dsi = simple(coded.add_dsi_lamp, coded.DsiLamp, gap_ms=10, rate=600, what="levels")
play_qi = simple(coded.add_qi_charger, coded.QiCharger, gap_ms=5, what="packets [header, message]")
play_j1850 = simple(coded.add_j1850, coded.J1850, gap_ms=1, poll_ms=2, pin="uio0", what="frames")
play_pt2262 = simple(coded.add_garage_receiver, coded.GarageReceiver, gap_ms=20, what="codes",
                     read=lambda side: [code.trits for code in side.read()])


async def play_dcf77(dut, case, data):
    """A thousand times faster, and the program is told so: a second has 60,000 clocks. The minutes that sigrok reads whole
    have to be the same. The others that the chip calls good have to be on time with them."""
    state = {}

    def set_up(board):
        dcf77.add(board, role="receive", hz=60_000)
        return lambda link: dcf77.Dcf77Receiver(link, hz=60_000)

    def read(side):
        return [[state["wires"].seconds(get_sim_time("ps")) * 1000 + one.begins_in - 60, "".join(map(str, one.bits)),
                 one.minute and datetime(2000 + one.minute.year, one.minute.month, one.minute.day, one.minute.hour,
                                         one.minute.minute).timestamp(), not one.errors] for one in side.receive()]

    def compared(what, got, expected, when):
        when = [at * 1000 for at in when]
        found = [next((bits for start, bits, *_ in got if abs(start - at) < 2), None) for at in when]
        good = [(start, clock) for start, _, clock, whole in got if whole]
        late = [round(start) for start, clock in good if abs(clock - good[0][1] - (start - good[0][0])) > 2]
        return compare(what, found, expected, when) + ([f"good minutes with a wrong time, at s: {late}"] if late else [])

    def watch(chip, wires):
        state["wires"] = wires
    return await listen(dut, dict(data, rate=data["rate"] * 1000), ["ui3"], set_up, read, gap_ms=100, poll_ms=3,
                        watch=watch, what="minutes, bits", compared=compared)


async def play_xy2_100(dut, case, data):
    """Only X: the capture has one line of data."""
    def set_up(board):
        xy2_100.add_head(board)
        return lambda link: xy2_100.Head(link)
    return await listen(dut, data, ["ui5", "ui6", "ui7"], set_up,
                        lambda side: [x[1] if x[0] == "position" else x for x, _ in side.receive()], gap_ms=1, poll_ms=0.1,
                        what="positions")


# ---- The chip in the place of the recorded device: the wire is free where that one answered, and what the chip puts there
# is read at the edges of the recorded clock
async def play_mdio(dut, case, data):
    """The chip has the address of the recorded PHY and, from the start, the values that it gave. What the recorded one
    changed by itself is changed by the host in time. A register of clause 45 outside the window reads 0."""
    items, at, spans = (data["expected"][name] for name in ("items", "at", "spans"))
    reads = [one for one in items if "read" in one[0] and one[3] is not None]
    phy = reads[0][1] if reads else items[0][1]
    device = next((one[2] for one in reads if "45" in one[0]), 1)
    base = case.settings["base"]
    first, now, changes, writes, answers, mine, used, pointer = {}, {}, [], [], [], [], {}, 0
    for (what, to, register, value), start, span in zip(items, at, spans):
        if to != phy or "45" in what and register != device:
            continue
        if what == "addr 45":
            pointer = value
            continue
        place = ("45", pointer) if "45" in what else ("22", register)
        exists = "45" not in what or base <= pointer < base + mdio.WINDOW_WORDS
        if "read" in what:
            if exists and value != now.get(place):
                if place in used:
                    changes.append((used[place], place, value))
                else:
                    first[place] = value
                now[place] = value
            answers.append(value if exists else 0)
            mine.append((start, span))
            pointer += what == "readinc 45"
        else:
            writes.append([device if "45" in what else None, place[1], value])
            if exists:
                now[place] = value
        used[place] = span[1]
    played = release(data, 1, [span for _, span in mine])
    state = {}

    def set_up(board):
        mdio.add_phy(board, phy=phy, device=device, base=base, registers={n: v for (k, n), v in first.items() if k == "22"},
                     registers45={n: v for (k, n), v in first.items() if k == "45"})
        return lambda link: mdio.Phy(link)

    def read(side):
        while changes and state["wires"].start is not None and get_sim_time("ps") > state["wires"].when(changes[0][0]):
            _, (kind, register), value = changes.pop(0)
            (side.set if kind == "22" else side.set_mmd)(register, value)
        return [(one.device, one.register, one.value) for one in side.received()]

    def watch(chip, wires):
        state["wires"] = wires
        line, clocks = Line(chip, "uio2", wires), rises(data, 0)

        def check():
            found = []
            for _, (begin, end) in mine:
                bits = [line.before(s) for s in clocks[bisect_left(clocks, begin):bisect_left(clocks, end)]]
                found.append(None if bits[1] else int("".join(map(str, bits[2:18])), 2))
            return compare("answers", found, answers, [start / data["rate"] for start, _ in mine]) + line.outside(
                [span for _, span in mine])
        return check
    differences, _ = await listen(dut, played, ["ui3", "uio2"], set_up, read, gap_ms=1, poll_ms=0.5, open_drain=True,
                                  expected=writes, watch=watch, what="writes [device, register, value]")
    return differences, len(items)


def pdi_answers(items, settings):
    """(what a device answers whose memory is our window, the window at the start): what was written there, before that what
    the recorded device gave, and 0 outside."""
    base, memory, first, pointer, count, i, found = settings["base"], {}, {}, 0, 0, 0, []
    while i < len(items):
        code = items[i][0]
        i += 1

        def take(size):
            nonlocal i
            value = int.from_bytes(bytes(byte for byte, _ in items[i:i + size]), "little")
            i += size
            return value
        kind, wide, size = code >> 5, (code >> 2 & 3) + 1, (code & 3) + 1
        if kind in (0, 2):                                          # LDS, STS
            address = take(wide)
        elif kind in (1, 3):                                        # LD, ST
            address = pointer
        elif kind == 4:                                             # LDCS: STATUS, RESET and CTRL are of the program
            found.append(take(1))
            continue
        else:                                                       # STCS, REPEAT, KEY
            value = take({5: size, 6: 1, 7: 8}[kind])
            count = value if kind == 5 else 0
            continue
        if kind == 3 and wide == 3:
            pointer, count = take(size), 0
            continue
        for _ in range((count + 1) * size):
            if kind in (0, 1):
                value = take(1)
                if base <= address < base + 256:
                    if address not in memory:
                        memory[address] = first[address - base] = value
                    found.append(memory[address])
                else:
                    found.append(0)
            else:
                memory[address] = take(1)
            address += 1
        if wide == 2 and kind in (1, 3):
            pointer = address
        count = 0
    return found, bytes(first.get(i, 0) for i in range(256))


async def play_swim(dut, case, data):
    """The chip is the device. Each part of the programmer starts as long after the last bit of the chip as it did after
    the last bit of the recorded device. Before a read the host puts there what the recorded memory had."""
    expected, us = data["expected"], data["rate"] / 1e6
    first = expected["at"][0]                                       # the entry ends here
    data["edges"] = [[first - (first - at) * case.settings["entry"] if at < first else at, value]
                     for at, value in data["edges"]]
    falls = [at for at, value in data["edges"] if not value]
    lows = [(fall, next(at for at, value in data["edges"][2 * i:] if value and at > fall)) for i, fall in enumerate(falls)
            if fall < data["edges"][-1][0]]
    parts = []                                                      # [by the device, lows]
    for low in lows:
        i = bisect_right(expected["at"], low[0] + 1) - 1
        device = i >= 0 and low[0] < expected["ends"][i]
        if not parts or parts[-1][0] != device:
            parts.append([device, []])
        parts[-1][1].append(low)
    answers, when, problems = [], [], []
    async with Chip(dut, {"uio0": 0}) as chip:
        clean(chip)
        board = Board()
        port = coded.add_swim_device(board)
        await chip.load(board)
        side = await chip.host(lambda link: coded.SwimDevice(link, port))
        wire, enable = chip.wire("uio0", 0), chip.bus.pin[chip.routes["uio0"]].dev[4].en
        drives, reads = [], list(expected["reads"])
        chip.spawn(record(enable, drives))
        released, recorded = round(get_sim_time("ps")), lows[0][0] - 10 * us
        for device, bits in parts:
            if device:
                count = len(drives) + 2 * len(bits)
                while len(drives) < count:
                    before = len(drives)
                    await First(ValueChange(enable), Timer(500, "us"))
                    await Timer(1, "ps")
                    if len(drives) == before:
                        problems.append(f"no answer at {bits[0][0] / data['rate']:.6f} s of the capture")
                        break
                if problems:
                    break
                mine = drives[count - 2 * len(bits):]
                widths = [int(up[0] - down[0]) / 1e6 for down, up in zip(mine[::2], mine[1::2])]
                answers += ["sync" if width > 10 else "%d" % (width < 1) for width in widths]
                when += [fall for fall, _ in bits]
                released, recorded = drives[count - 1][0], bits[-1][1]
                continue
            if reads and bits[0][0] >= reads[0][0] - 2:
                _, address, values = reads.pop(0)
                places = {(address + i) % 128: value for i, value in enumerate(values)}
                await chip.host(lambda link: [side.load([value], place) for place, value in places.items()])
                released = round(get_sim_time("ps")) - round((bits[0][0] - recorded) / us * 1e6) + 20_000_000
            for fall, rise in bits:
                for at, value in ((fall, 0), (rise, 1)):
                    left = released + round((at - recorded) / us * 1e6) - round(get_sim_time("ps"))
                    if left > 0:
                        await Timer(left, "ps")
                    wire.open_drain(value)
        wanted = [bit for one in expected["items"] for bit in ([one] if one == "sync" else one)]
        wanted = wanted[:len(answers)] if problems else wanted
        problems += compare("bits of the device", answers, wanted, times(data, when))
        problems += await errors(chip)
    return problems, len(expected["items"])


async def play_pdi(dut, case, data):
    items, at, ends = (data["expected"][name] for name in ("items", "at", "ends"))
    answers, memory = pdi_answers(items, case.settings)
    sent = [start for (_, device), start in zip(items, at) if not device]
    spans = []                                                      # from the last byte of the programmer to its next one
    for i, (_, device) in enumerate(items):
        if device and not items[i - 1][1]:
            spans.append([ends[i - 1], sent[bisect_left(sent, at[i])] if at[i] < sent[-1] else data["samples"]])

    def set_up(board):
        avr_pdi.add(board, role="device", memory=memory, base=case.settings["base"])
        return lambda link: avr_pdi.PdiDevice(link)

    def watch(chip, wires):
        line, clocks = Line(chip, "uio1", wires), rises(data, 0)

        def check():
            found = []
            for begin, end in spans:
                bits = "".join(str(line.before(s)) for s in clocks[bisect_left(clocks, begin):bisect_left(clocks, end)])
                while "0" in bits:
                    bits = bits[bits.index("0"):]
                    found.append(int(bits[8:0:-1], 2) if bits[:12].count("1") % 2 == 0 and bits[10:12] == "11" else None)
                    bits = bits[12:]
            when = [start / data["rate"] for (_, device), start in zip(items, at) if device]
            return compare("answers", found, answers, when) + line.outside(spans)
        return check
    data["expected"]["at"] = sent
    differences, _ = await listen(dut, release(data, 1, spans), ["uio0", "uio1"], set_up, lambda side: side.received(),
                                  gap_ms=1, poll_ms=0.3, open_drain=True, watch=watch, what="bytes of the programmer",
                                  expected=[byte for byte, device in items if not device])
    return differences, len(items)


async def play_sd(dut, case, data):
    """The chip is the card, with the identity of the recorded one. Its answers are compared from CMD0 on. Ours is ready at
    the first ACMD41, so it does not answer when the host asks that again."""
    items, at, ends = (data["expected"][name] for name in ("items", "at", "ends"))
    hosts = [i for i, (host, _) in enumerate(items) if host]
    asked = [[int(items[i][1][2:8], 2), int(items[i][1][8:40], 2)] for i in hosts]
    answers = [items[i + 1][1] if i + 1 < len(items) and not items[i + 1][0] else None for i in hosts]
    spans = [[ends[i], at[j] if j is not None else data["samples"]] for i, j in zip(hosts, [*hosts[1:], None])]
    data["expected"]["at"] = [at[i] for i in hosts]
    identity = {}
    for (index, _), bits in zip(asked, answers):
        if bits and index in (2, 9):
            identity["cid" if index == 2 else "csd"] = int(bits[8:128], 2)
        elif bits and index == 3:
            identity["rca"] = int(bits[8:24], 2)
        elif bits and index == 41:
            identity["ocr"] = int(bits[8:40], 2) | 1 << 31

    def set_up(board):
        sdcard_sd.add_card(board, **identity)
        return lambda link: sdcard_sd.SdCard(link)

    def watch(chip, wires):
        line, clocks = Line(chip, "uio4", wires), rises(data, 1)

        def check():
            state, found, recorded, when = None, [], [], []
            for (index, _), his, (begin, end) in zip(asked, answers, spans):
                mine = "".join(str(line.before(s)) for s in clocks[bisect_left(clocks, begin):bisect_left(clocks, end)])
                mine = mine[mine.index("0"):][:len(his or "") or 48] if "0" in mine else ""
                if index == 0:
                    state = "idle"
                if state is None or state == "ready" and index in (41, 55):
                    continue
                if index == 41:                                     # without the bits that say ready, and large
                    state, mine, his = "ready", mine[:8] + mine[10:], his[:8] + his[10:]
                elif index == 2:
                    state = "identified"
                elif index == 3:                                    # the address and the state. Our errors are others
                    mine, his = mine[8:24] + mine[27:32], his[8:24] + his[27:32]
                found.append([index, "%x" % int(mine or "0", 2)])
                recorded.append([index, "%x" % int(his or "0", 2)])
                when.append(begin / data["rate"])
            return compare("answers [command, bits]", found, recorded, when) + line.outside(spans)
        return check
    differences, _ = await listen(dut, release(data, 0, spans), ["uio4", "uio5"], set_up, lambda side: side.commands(),
                                  gap_ms=1, poll_ms=0.5, open_drain=True, watch=watch, what="commands [index, argument]",
                                  expected=asked)
    return differences, len(items)


def pieces(data, words, selects):
    """The capture in parts that fit in one capture of the listener, cut where a select begins: [data]. The select is bit 0 and
    the clock bit 1."""
    parts, part, previous = [], [], data["first"]           # a part: the edges from the fall of a select to the next one
    for at, levels in data["edges"]:
        if previous & 1 and not levels & 1:
            parts.append(part)
            part = []
        part.append((at, levels))
        previous = levels
    parts.append(part)
    result, edges, first, begin, full, count, last = [], [], data["first"], 0, 0, 0, data["first"]
    for part in parts:
        bits = sum(levels & 2 and not before & 2 and not levels & 1 for (_, levels), (_, before) in zip(part[1:], part))
        if edges and part and (full + bits // 8 + 4 > words or count == selects):
            result.append(dict(data, first=first, edges=edges, samples=part[0][0] - 1 - begin))
            edges, first, begin, full, count = [], last, part[0][0] - 1, 0, 0
        edges += [[at - begin, levels] for at, levels in part]
        full, count, last = full + bits // 8, count + 1, part[-1][1] if part else last
    return [*result, dict(data, first=first, edges=edges, samples=data["samples"] - begin)]


async def play_listen(dut, case, data):
    """SPI listen: both lines, in as many captures of the chip as the recording needs. Of a transfer that is longer than the
    memory, its first bytes. Selects without a whole byte do not count, as in sigrok."""
    words, wanted = 512, data["expected"]
    pins = [external.LISTEN_PINS[name] for name in case.channels]
    got = []
    async with Chip(dut, {pin: i for i, pin in enumerate(pins)}) as chip:
        clean(chip)
        board = Board()
        external.add_listener(board, words=words)
        Playback(chip, data, pins).idle(data["first"] | 1)
        await chip.load(board)
        for piece in pieces(data, words, external.LIST_ROOM):
            wires = Playback(chip, piece, pins, gap_ns=20_000)
            wires.idle(piece["first"] | 1)
            await chip.host(lambda link: external.Listener(link).start())
            await delay(2000)
            await wires.run()
            chip.wire(pins[0], 0).drive(1)                  # a recording can end inside a transfer
            await delay(1500)
            got += await chip.host(lambda link: external.Listener(link).transfers(rest=True))
        differences = await errors(chip)
    got = [one for one in got if one.mosi]
    for name, lines in (("MOSI", wanted["transfers"]), ("MISO", wanted.get("replies"))):
        if lines is not None:
            differences += compare(name, [list(getattr(one, name.lower())) for one in got], [line[:words] for line in lines],
                                   times(data, wanted["at"]))
    return differences, len(got)


async def play_i2s(dut, case, data):
    """I2S receive: one capture, as long as the memory allows. The first frames of the recording show the chip its place."""
    pins = [external.I2S_PINS[name] for name in case.channels]
    async with Chip(dut, {pin: i for i, pin in enumerate(pins)}) as chip:
        clean(chip)
        wires = Playback(chip, data, pins)
        wires.idle()
        board = Board()
        external.add_i2s(board, words=896, where=0x080)
        await chip.load(board)
        await chip.host(lambda link: external.Capture(link).start())
        await delay(2000)
        await wires.run()
        done = await chip.host(lambda link: external.Capture(link).done())
        words = await chip.host(lambda link: external.Capture(link).words()) if done else []
        got = [[side, high << 16 | low] for side, high, low in zip(("Left", "Right") * len(words), words[::2], words[1::2])]
        items = data["expected"]["items"]
        skip = next((k for k in range(1, 6) if items[k:k + 8] == got[:8]), 1)
        differences = compare("words", got, items[skip:skip + 448], times(data, data["expected"]["at"][skip:]))
        differences += await errors(chip)
    return differences, len(got)


PLAY = {name[5:]: function for name, function in list(globals().items()) if name.startswith("play_")}
