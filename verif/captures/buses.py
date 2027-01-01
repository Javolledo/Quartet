"""The captures of the protocols of examples/uart_family, bus_family, clocked_family and em4305, in the pins of the
chip. As listeners.py, whose listen() plays them."""
from binascii import crc_hqx
from bisect import bisect_left, bisect_right
from pathlib import Path
import sys

from bench import Chip
from common import delay
from quartet.board import Board

from listeners import listen, plain
from play import Playback, invert, join, level, release, rises
from tools import Line, clean, compare, errors, record, times

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
sys.path += [str(EXAMPLES / name) for name in ("uart_family", "bus_family", "clocked_family", "em4305")]

import bus_family as bus                                                    # noqa: E402
import clocked_family as clocked                                            # noqa: E402
import em4305                                                               # noqa: E402
import uart_family as serial                                                # noqa: E402


# ---- examples/uart_family
async def play_midi(dut, case, data):
    def set_up(board):
        serial.add_midi(board)
        return lambda link: serial.Midi(link)
    return await listen(dut, data, ["ui3"], set_up, lambda side: side.read(), gap_ms=2, poll_ms=10)


async def play_dmx_lamp(dut, case, data):
    """A lamp that takes every channel of the recorded packets, from address 1."""
    packets = data["expected"]["items"]
    channels = min(map(len, packets[:-1] or packets))
    expected = [packet[:channels] for packet in packets if len(packet) >= channels]

    def set_up(board):
        serial.add_dmx_lamp(board)
        return lambda link: serial.DmxLamp(link, address=1, channels=channels)
    return await listen(dut, data, ["ui3"], set_up, lambda side: side.read(), gap_ms=2, poll_ms=2, expected=expected,
                        what="packets")


async def play_nmea(dut, case, data):
    def set_up(board):
        port = serial.add_nmea(board, baud=case.settings["baud"])
        return lambda link: serial.Nmea(link, port)
    return await listen(dut, data, ["ui3"], set_up, lambda side: side.read(), gap_ms=10, poll_ms=40, what="sentences")


async def play_modbus(dut, case, data):
    """The chip has the address of the recorded server, and its registers before each request. The requests that the
    driver takes and the answers that it gives are compared."""
    items, spans = data["expected"]["items"], data["expected"]["spans"]
    parity = {"n": "none", "e": "even", "o": "odd"}[case.settings["fmt"][1]]
    if len(case.channels) == 1:                                     # the answers are on the same wire
        data = release(data, 0, [[end, begin or data["samples"]] for end, begin in spans])

    def set_up(board):
        port = serial.add_modbus(board, baud=case.settings["baud"], parity=parity)
        address, registers = items[0][0][0], [0] * 65536
        return lambda link: watched(serial.ModbusServer(link, port, address, holding=registers, inputs=registers))

    def watched(server):
        server.seen, answer = [], server._answer

        def seen(pdu):
            number = len(server.seen)
            his = items[number][1] if number < len(items) else None
            if his and his[1] in (3, 4) and pdu[0] == his[1]:
                table, first = {3: server.holding, 4: server.inputs}[pdu[0]], pdu[1] << 8 | pdu[2]
                table[first:first + his[2] // 2] = [a << 8 | b for a, b in zip(his[3::2], his[4::2])]
            mine = answer(pdu)
            server.seen.append([[server.address, *pdu], his and [server.address, *mine]])
            return mine
        server._answer = seen
        return server

    def read(server):
        before = len(server.seen)
        server.poll()
        return server.seen[before:]
    return await listen(dut, data, ["ui3", "ui4"][:len(case.channels)], set_up, read, gap_ms=8, poll_ms=4,
                        what="[request, answer]")


# ---- examples/bus_family and em4305
async def play_max72xx(dut, case, data):
    """The registers after each write that changes one. In a chain the words for the other displays go through ours, and
    the line unit says that it lost them: that flag is not an error here."""
    now = dict.fromkeys(range(16), 0)
    states, at = [list(now.values())], [0]
    for (register, value), when in zip(data["expected"]["items"], data["expected"]["at"]):
        now[register] = value
        if states[-1] != list(now.values()):
            states.append(list(now.values()))
            at.append(when)
    data["expected"]["at"], last = at, []

    def set_up(board):
        bus.Max7219.add(board)
        return lambda link: bus.Max7219(link)

    def read(side):
        state = side.registers()
        if last[-1:] == [state]:
            return []
        last.append(state)
        return [state]
    return await listen(dut, data, ["uio0", "uio1", "uio2"], set_up, read, gap_ms=1, poll_ms=0.15, expected=states,
                        what="states of the registers", ignore=(0, 1) if case.settings["chips"] > 1 else None)


async def play_em4305(dut, case, data):
    """Only the commands that the tag accepts: this writer sends those of another tag first."""
    def set_up(board):
        em4305.add(board, role="tag")
        return lambda link: em4305.Tag(link)
    return await listen(dut, data, ["uio2"], set_up, lambda side: [one[:3] for one in side.received() if one.accepted],
                        gap_ms=10, poll_ms=10, what="commands [name, address, data]")


def sd_start(data):
    """The capture after CMD0, CMD55 and ACMD41, which make the card ready. The recording begins after them."""
    half, edges, at = data["rate"] // 1_000_000, [], 0
    cs, sck, mosi = 1, 2, 4
    for command in ("ff" * 10, "400000000095ffff", "770000000065ffff", "694000000077ffff"):
        select = 0 if command[:2] != "ff" else cs
        for bit in "".join(f"{byte:08b}" for byte in bytes.fromhex(command)):
            edges += [[at, select | int(bit) * mosi], [at + half, select | int(bit) * mosi | sck]]
            at += 2 * half
        edges += [[at, select | mosi], [at + half, cs | mosi]]
        at += 4 * half
    keep = [[sample, level & 7] for sample, level in data["edges"]]
    before = dict(data, first=cs | mosi, edges=edges, samples=at)
    return join(before, dict(data, first=data["first"] & 7, edges=keep)), at


def right_crc(data, block):
    """The recorded controller sends FFFF where the CRC16 of the block should be. Here it sends the CRC16."""
    clocks, bits = rises(data, 1)[48:], f"{crc_hqx(bytes(block), 0):016b}"
    wire = [level(data, 2, at) for at in clocks]
    first = "".join(map(str, wire)).index("11111110") + 8 + 8 * len(block)      # after the token FE and the block
    for at, bit in zip(clocks[first:], bits):
        if bit == "0":
            data = invert(data, 2, at - 4, at + 4)              # a period of SCK has 10 samples
    return data


async def play_sd_spi(dut, case, data):
    """A write of a block, with the start of a card before it, at 5/6 of its speed: SCK has 2.4 MHz."""
    status, taken, block = data["expected"]["items"]
    if case.settings["crc"]:
        data = right_crc(data, block)
    first = data["edges"][0][0]
    played, offset = sd_start(dict(data, rate=data["rate"] * 5 // 6))
    async with Chip(dut, {"uio0": 0, "uio1": 1, "uio2": 2, "uio3": 3}) as chip:
        clean(chip)
        chip.pull("uio3")
        wires = Playback(chip, played, ["uio0", "uio1", "uio2"])
        wires.idle()
        board = Board()
        bus.SdCard.add(board, busy_answers=0)
        await chip.load(board)
        card = await chip.host(lambda link: bus.SdCard(link))
        await delay(50_000)
        line = Line(chip, "uio3", wires)
        await wires.run()
        await delay(100_000)
        bits = "".join(str(line.before(at)) for at in rises(played, 1) if at >= offset + first)
        answer = bits[48:]                                          # after the command
        found = int(answer[answer.index("0"):][:8], 2) if "0" in answer else None
        response = bits[48 + answer.index("0") + 8:] if "0" in answer else ""
        found = [found, "0" in response and response[response.index("0") - 3:][:8] == "11100101"]
        differences = compare("[answer, data accepted]", found, [status, taken], [])
        differences += compare("block 1", plain(await chip.host(lambda link: card.read(1))), block, [])
        differences += compare("[read, written, refused]", list(await chip.host(lambda link: card.counts())), [0, 1, 0], [])
        differences += await errors(chip)
    return differences, 1


# ---- examples/clocked_family
def numbered(side):
    """A driver that keeps only the last frame: [[its number, the frame]], if it did not change while it was read."""
    before, frame, after = side.counts(), side.received(), side.counts()
    if before != after or frame is None or before[0] == getattr(side, "last", 0):
        return []
    side.last = before[0]
    return [[before[0] - 1, frame]]


def last_frames(what, expected, when, counted):
    """Compares what numbered() gave, and the count of the frames. A frame that the host was late for is only counted."""
    def compared(_, got, __, ___):
        right = [[number, expected[number]] for number, _ in got if number < len(expected)]
        print(f"    {len(got)} of {len(expected)} frames read by the host in time", flush=True)
        return (compare("good and bad frames", list(counted["counts"]), [len(expected), 0], [])
                + compare(what, got, right, [when[number] for number, _ in got if number < len(expected)]))
    return compared


async def play_numbered(dut, case, data, add, make, pins, what, poll_ms, **more):
    counted = {}

    def set_up(board):
        add(board)
        return lambda link: make(link)

    def read(side):
        frames = numbered(side)
        counted["counts"] = side.counts()
        return frames
    expected = data["expected"]["items"]
    return await listen(dut, data, pins, set_up, read, gap_ms=0.5, poll_ms=poll_ms,
                        compared=last_frames(what, expected, times(data, data["expected"]["at"]), counted), **more)


async def play_flexray(dut, case, data):
    channel = case.settings["channel"]
    return await play_numbered(dut, case, data, lambda board: clocked.FlexRay.add(board, channel=channel), clocked.FlexRay,
                               ["ui3"], "frames [number, [ID, cycle, payload]]", 0.005)


async def play_maple(dut, case, data):
    return await play_numbered(dut, case, data, clocked.Maple.add, clocked.Maple, ["uio0", "uio1"],
                               "frames [number, bytes]", 0.05, open_drain=True)


async def play_tdm(dut, case, data):
    """The frames come at 96 kHz. Our README promises 48 kHz, and that is the speed of the capture with 8 channels here."""
    channels = case.settings["channels"]
    if channels == 8:
        data = dict(data, rate=data["rate"] // 2)

    def set_up(board):
        clocked.TdmTarget.add(board, channels=channels)
        return lambda link: clocked.TdmTarget(link, channels=channels)
    return await listen(dut, data, ["ui3", "ui4", "ui5"], set_up, lambda side: side.receive(), gap_ms=0.1, poll_ms=0.02,
                        what="frames")


async def play_ac97(dut, case, data):
    """The chip makes SYNC, and a recording cannot follow it. So a part is played first to see at which clock a codec would
    see the SYNC of the chip, which is at a fall, and then all from the clock where the recorded codec saw it there too."""
    pins, clocks, found = ["ui3", "ui4", "ui5"], rises(data, 0), []

    def since(clock, end=None):
        """The capture from just before the rise of this clock on."""
        first, last = clocks[clock] - 1, end or data["samples"]
        before = [level for at, level in data["edges"] if at <= first]
        return dict(data, first=before[-1] if before else data["first"], samples=last - first,
                    edges=[[at - first, level] for at, level in data["edges"] if first < at < last])

    def set_up(board):
        clocked.Ac97Controller.add(board)
        return lambda link: clocked.Ac97Controller(link)

    def watch(chip, wires):
        line, falls = [], rises(inverse(short), 0)
        chip.spawn(record(chip.wire("uio1").wire, line))

        def check():
            sync = next(when for when, level in line if level == "1")
            found.append(next(i for i, fall in enumerate(falls) if wires.when(fall) > sync))
            return []
        return check
    short = since(0, clocks[600])
    await listen(dut, short, pins, set_up, lambda side: [], gap_ms=0.1, poll_ms=0.05, watch=watch, expected=[])
    whole = since(0)
    seen = bisect_right(rises(inverse(whole), 0), rises(whole, 2)[0])
    skip = (seen - found[0]) % 256
    data, dropped, expected = since(skip), clocks[skip] - 1, data["expected"]
    kept = [i for i, at in enumerate(expected["at"]) if at >= dropped]
    data["expected"] = {name: [expected[name][i] for i in kept] for name in ("items", "at")}
    return await listen(dut, data, pins, set_up, lambda side: [[tag, slots] for tag, slots in side.receive()], gap_ms=0.1,
                        poll_ms=0.05, what="frames [tag, slots]")


def bits_in(line, clocks, span):
    """What the chip had on the wire at the clocks inside a span of samples."""
    return "".join(str(line.before(at)) for at in clocks[bisect_left(clocks, span[0]):bisect_left(clocks, span[1])])


def inverse(data):
    """Its rises are the falls of the capture."""
    return dict(data, first=~data["first"], edges=[[at, ~level] for at, level in data["edges"]])


def low_first(bits):
    return [int(bits[i:i + 8][::-1], 2) for i in range(0, len(bits) - 7, 8)]


BUSY = 200              # clocks. The recorded card needs 302, and the reader gives no more than that


async def play_sle4442(dut, case, data):
    """The chip is the card, with the memory and the code of the recorded one. It may be ready sooner."""
    items, at, spans = (data["expected"][name] for name in ("items", "at", "spans"))
    memory, written = bytearray(b"\xff" * 256), {}
    for what, text in [(one, None) for one in zip(at, items)] + [(None, one) for one in data["expected"]["commands"]]:
        if what and what[1][0] == "atr":
            memory[:4] = bytes(what[1][1])
    for when, text in data["expected"]["commands"]:
        if text.startswith("update main memory"):
            written[int(text.split()[4].strip(","), 16)] = int(text.split()[-1], 16)
        elif text.startswith("read main memory"):
            first = int(text.split()[-1], 16)
            content = next(one[1] for start, one in zip(at, items) if start > when)
            for address, byte in enumerate(content, first):
                if address not in written:
                    memory[address] = byte
    falls = sorted(at for wire in (0, 1) for at in rises(inverse(data), wire))
    spans = [[falls[bisect_left(falls, begin) - 1], end] for begin, end in spans]      # the card moves I/O at a fall

    def set_up(board):
        clocked.Sle4442.add(board, memory=bytes(memory), busy=BUSY)
        return lambda link: clocked.Sle4442(link)

    def watch(chip, wires):
        line, clocks = Line(chip, "uio2", wires), rises(data, 1)

        def check():
            found = []
            for (what, _), span in zip(items, spans):
                bits = bits_in(line, clocks, span)
                found.append([what, bits.count("0") if what == "busy" else low_first(bits)])
            wanted = [[what, BUSY] if what == "busy" else [what, sent] for what, sent in items]
            return compare("answers", found, wanted, times(data, at)) + line.outside(spans)
        return check
    differences, _ = await listen(dut, release(data, 2, spans), ["uio0", "uio1", "uio2"], set_up, lambda side: [], gap_ms=1,
                                  poll_ms=5, open_drain=True, watch=watch, expected=[])
    return differences, len(items)


async def play_sda2506(dut, case, data):
    """The chip is the memory, with what the recorded one gave."""
    items, spans = data["expected"]["items"], data["expected"]["spans"]
    content, after = bytearray(b"\xff" * 128), {}
    for what, address, *value in items:
        if what == "read" and address not in after:
            content[address] = value[0]
        elif what != "read":
            after[address] = value[0] if value else 0xFF
    state = {}

    def set_up(board):
        clocked.Sda2506.add(board, content=bytes(content))
        return lambda link: state.setdefault("side", clocked.Sda2506(link))

    def watch(chip, wires):
        line, falls = Line(chip, "uio2", wires), rises(inverse(data), 1)

        def check():
            ends = sorted([*rises(data, 1), *rises(data, 0)])
            found = []
            for begin, end in spans:
                places = [ends[bisect_left(ends, fall)] for fall in falls if begin <= fall < end]
                found += low_first("".join(str(line.before(place)) for place in places))
            reads = [one[2] for one in items if one[0] == "read"]
            return compare("bytes read", found, reads, [begin / data["rate"] for begin, _ in spans]) + line.outside(spans)
        return check

    def read(side):
        state["changes"] = side.changes()
        state["content"] = side.read()
        return []
    differences, _ = await listen(dut, release(data, 2, spans), ["uio0", "uio1", "uio2"], set_up, read, gap_ms=1,
                                  poll_ms=20, open_drain=True, watch=watch, expected=[])
    for address, value in after.items():
        content[address] = value
    differences += compare("memory at the end", list(state["content"]), list(content), [])
    differences += compare("writes and erases", [state["changes"]], [sum(one[0] != "read" for one in items)], [])
    return differences, len(items)


async def play_microwire(dut, case, data):
    """The chip is the memory. Its DO is another wire than the recorded one. The line unit says that it lost what came on DI
    while a word went out, which nobody wants: that flag is not an error here."""
    items, spans = data["expected"]["items"], data["expected"]["spans"]
    words = {}
    for address, word in items:
        if words.setdefault(address, word) != word:
            raise ValueError("the recorded memory changed")
    wires_only = dict(data, first=data["first"] & 7, edges=[[at, level & 7] for at, level in data["edges"]])

    def set_up(board):
        clocked.Eeprom93C46.add(board, words=[words.get(i, 0xFFFF) for i in range(64)])
        return lambda link: clocked.Eeprom93C46(link)

    def watch(chip, wires):
        chip.pull("uio3")
        line, clocks, falls = Line(chip, "uio3", wires), rises(data, 1), rises(inverse(data), 1)

        def check():                                                # DO moves at a rise, and is read at the next fall
            found = []
            for (address, _), (begin, end) in zip(items, spans):
                inside = clocks[bisect_left(clocks, begin):bisect_left(clocks, end)]
                places = [falls[bisect_left(falls, at)] for at in inside]
                found.append([address, int("".join(str(line.before(at)) for at in places) or "0", 2)])
            return compare("words [address, word]", found, items, times(data, data["expected"]["at"]))
        return check
    differences, _ = await listen(dut, wires_only, ["uio0", "uio1", "uio2"], set_up, lambda side: [], gap_ms=1, poll_ms=20,
                                  watch=watch, expected=[], ignore=(0, 1))
    return differences, len(items)


PLAY = {name[5:]: function for name, function in list(globals().items())
        if name.startswith("play_") and name != "play_numbered"}
