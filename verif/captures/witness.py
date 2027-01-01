"""What sigrok reads in the captures of the protocols of examples/pulse_family and the others, as the lists that
listeners.py and buses.py compare with the chip: "items", and in "at" the sample where each one begins. None in an
item: sigrok does not say it, because the capture ends there.

Each function gets run(decoders, annotations) of fetch.py and the sample rate."""
from bisect import bisect_right
import json
import re


def expect_sirc(case, run, rate):
    """[command, address, extended address, bits]"""
    items, at = [], []
    for start, _, text in run("ir_sirc:ir=0", "ir_sirc=bit:start:command:address:extended"):
        if text == "Start":
            items.append([None, None, 0, 0])
            at.append(start)
        elif text in ("0", "1"):
            items[-1][3] += 1
        else:
            name, value = text.split(": ")
            items[-1][("Command", "Address", "Extended").index(name)] = int(value, 16)
    return dict(items=items, at=at)


def expect_rc5(case, run, rate):
    """[address, command, toggle]"""
    line = list(case.channels).index("ir")
    items, at = [], []
    for start, _, text in run(f"ir_rc5:ir={line}", "ir_rc5=startbit1:startbit2:togglebit-0:togglebit-1:address:command"):
        name, value = text.split(": ")
        if name == "Startbit1":
            items.append([None, 0, None])
            at.append(start)
        elif name == "Startbit2":
            items[-1][1] = 64 * (value == "0")
        elif name == "Togglebit":
            items[-1][2] = int(value)
        elif name == "Address":
            items[-1][0] = int(value.split()[0])
        else:
            items[-1][1] += int(value.split()[0])
    return dict(items=items, at=at)


def expect_rc6(case, run, rate):
    """[address, command, toggle, mode]. sigrok writes the beginning of some keys twice, at the same sample."""
    items, at = [], []
    for start, _, text in run("ir_rc6:ir=0", "ir_rc6=sync:field:togglebit:address:command"):
        if text == "Synchronisation":
            if not at or at[-1] != start:
                items.append([None] * 4)
                at.append(start)
            continue
        name, value = text.split(": ")
        place = ("Address", "Data", "Toggle", "Field").index(name)
        items[-1][place] = int(value, 16 if place < 2 else 10)
    return dict(items=items, at=at)


def expect_caliper(case, run, rate):
    """[value, unit]"""
    rows = run("caliper:clk=0:data=1", "caliper=measurement")
    return dict(items=[[float(text[:-2]), text[-2:]] for _, _, text in rows], at=[start for start, _, _ in rows])


def expect_am230x(case, run, rate):
    """The five bytes of each answer. ends: the sample where it ends."""
    rows = run(f"am230x:sda=0:device={case.settings['device']}", "am230x=start:response:byte:checksum")
    items, at, ends = [], [], []
    for start, end, text in rows:
        if text == "Response":
            items.append([])
            at.append(start)
        elif text.startswith("Byte: ") and items:
            items[-1].append(int(text[6:], 16))
            ends[len(items) - 1:] = [end]
    return dict(items=items, at=at, ends=ends)


def expect_led(case, run, rate):
    """A picture: the colours of the lamps as the numbers of the wire, lamp by lamp."""
    order = case.settings["order"]
    rows = run(f"rgb_led_ws281x:din=0:wireorder={'RGBW' if len(order) == 4 else 'GRB'}:textorder=wire",
               "rgb_led_ws281x=rgb:reset")
    items, at = [[]], []
    for start, _, text in rows:
        if text == "RESET":
            if items[-1]:
                items.append([])
        else:
            if not items[-1]:
                at.append(start)
            items[-1].append(text.strip("#"))
    return dict(items=items if items[-1] else items[:-1], at=at)


def expect_em4100(case, run, rate):
    rows = run("em4100:data=0:polarity=" + case.settings.get("polarity", "active-high"), "em4100=tag")
    return dict(items=[text.split()[-1] for _, _, text in rows], at=[start for start, _, _ in rows])


def expect_cec(case, run, rate):
    """[bytes, taken]"""
    rows = run("cec:cec=0", "cec=frame:section")
    items, at = [], []
    for start, _, text in rows:
        if text.startswith("HDR"):
            items[-1][1] = text.endswith("| R: ACK")
        else:
            items.append([[int(byte, 16) for byte in text.split(":")], None])
            at.append(start)
    return dict(items=items, at=at)


def expect_wiegand(case, run, rate):
    rows = [row for row in run("wiegand:d0=0:d1=1", "wiegand=state") if " bits " in row[2]]
    return dict(items=[text.split()[-1] for _, _, text in rows], at=[start for start, _, _ in rows])


def expect_mdio(case, run, rate):
    """[what, PHY, register or device, value]. value is None if nobody drove the 0 of the turnaround. spans: of each read,
    from the turnaround to the end."""
    items, at, spans, bad = [], [], [], []
    for start, end, text in run("mdio:mdc=0:mdio=1", "mdio=frame:frame-error"):
        name, _, value = text.partition(": ")
        if text.startswith("ST"):
            items.append([value or text[-3:-1], None, None, None])
            at.append(start)
            spans.append(None)
        elif name == "OP":
            items[-1][0] = value.lower() + (" 45" if items[-1][0] == "45" else "")
        elif name in ("PHYAD", "PRTAD"):
            items[-1][1] = int(value)
        elif name in ("REGAD", "DEVAD"):
            items[-1][2] = int(value)
        elif text.startswith("TA invalid"):
            bad.append(len(items) - 1)
        elif name == "TA":
            spans[-1] = start
        elif name == "DATA":
            items[-1][3] = int(value, 16)
            spans[-1] = [spans[-1], end]
    for i in bad:
        items[i][3] = None
    return dict(items=items, at=at, spans=spans)


def expect_pdi(case, run, rate):
    """All the bytes, and who sent each one. ends: where it ends."""
    wires = "avr_pdi:reset=0:data=1"
    theirs = [(start, end) for start, end, _ in run(wires, "avr_pdi=data-dev")]
    rows = run(wires, "avr_pdi=start-bit:data-bit:stop-ok:break")
    items, at, ends = [], [], []
    for start, end, text in rows:
        if text == "Start bit":
            at.append(start)
        elif text.startswith("Data: "):
            i = bisect_right(theirs, (at[-1], float("inf"))) - 1
            items.append([int(text[6:], 16), i >= 0 and at[-1] < theirs[i][1]])
        elif text == "Stop bit":
            ends.append(end)
        else:
            raise ValueError("a BREAK: " + text)
    return dict(items=items, at=at, ends=ends)


def expect_sd(case, run, rate):
    """[from the host, the bits] of each command and each answer."""
    wires = "sdcard_sd:cmd=0:clk=1"
    bits = run(wires, "sdcard_sd=bit-0:bit-1")
    items, at, ends = [], [], []
    for start, end, text in run(wires, "sdcard_sd=field-start:field-transmission:field-end"):
        if text == "Start bit":
            at.append(start)
        elif text.startswith("Transmission"):
            items.append([text.endswith("host"), ""])
        elif text == "End bit":
            ends.append(end)
    i = -1
    for start, _, bit in bits:
        while i + 1 < len(at) and start >= at[i + 1]:
            i += 1
        if i >= 0 and i < len(ends) and start < ends[i]:
            items[i][1] += bit
    count = len(ends)
    return dict(items=items[:count], at=at[:count], ends=ends)


def expect_t55xx(case, run, rate):
    """[page, block, data, lock, password] of the bits between a start gap and the end of the gaps. The places of the
    fields are those of the data sheet, for the lengths that exist: sigrok names some of them wrong without a password."""
    items, at, bits, start = [], [], None, 0
    for when, _, text in run("t55xx:data=0", "t55xx=bit-value:start-gap:write-mode-exit"):
        if text == "Start gap":
            bits, start = "", when
        elif text in ("0", "1"):
            bits = None if bits is None else bits + text
        elif bits is not None:
            if bits == "00":
                items.append(["reset"])
            elif len(bits) in (38, 70) and bits[0] == "1":
                rest = bits[-36:]
                items.append([int(bits[1]), int(rest[33:], 2), int(rest[1:33], 2), int(rest[0]),
                              int(bits[2:34], 2) if len(bits) == 70 else None])
            if bits == "00" or len(bits) in (38, 70) and bits[0] == "1":
                at.append(start)
            bits = None
    return dict(items=items, at=at)


def expect_dsi(case, run, rate):
    rows = [row for row in run("dsi:dsi=0", "dsi=raw") if row[2].startswith("Data")]
    return dict(items=[int(text.split()[-1], 16) for _, _, text in rows], at=[start for start, _, _ in rows])


def expect_qi(case, run, rate):
    """[header, message] of the packets with a good checksum."""
    data = [(start, int(text, 16)) for start, _, text in run("qi:qi=0", "qi=byte-data")]
    items, at, first = [], [], 0
    for _, last, _ in run("qi:qi=0", "qi=packet-checksum-ok"):      # it ends with the last byte
        packet = [one for one in data if first <= one[0] <= last]
        items.append([packet[0][1], [byte for _, byte in packet[1:-1]]])
        at.append(packet[0][0])
        first = last + 1
    return dict(items=items, at=at)


def expect_j1850(case, run, rate):
    """The bytes of each frame, without the last one, the CRC. sigrok stops with an exception at the end of a frame of the
    mode 0x01, so it gets the frames one by one, each without the silence that ends it."""
    items, at, parts = [], [], []
    for edge, _ in run.edges:
        if not parts or edge - parts[-1][1] > 1e-3 * rate:
            parts.append([edge, edge])
        parts[-1][1] = edge
    for first, last in parts:
        rows = run("sae_j1850_vpw:data=0", "sae_j1850_vpw=byte", max(0, first - 100), last + round(140e-6 * rate))
        if rows:
            items.append([int(text, 16) for _, _, text in rows][:-1])
            at.append(first)
    return dict(items=items, at=at)


def expect_pt2262(case, run, rate):
    """The 12 pins of each code that ends with its synchronization. Not those with a pin U, which does not exist."""
    items, at, pins = [], [], []
    for start, _, text in run("rc_encode:data=0:linecoding=SC52x2/HX22x2", "rc_encode=bit-0:bit-1:bit-f:bit-U:bit-sync"):
        if text in ("0", "1", "f", "U"):
            pins.append((start, text.upper()))
        else:
            if len(pins) == 12 and not any(pin == "U" for _, pin in pins):
                items.append("".join(pin for _, pin in pins))
                at.append(pins[0][0])
            pins = []
    return dict(items=items, at=at)


def expect_swim(case, run, rate):
    """What the device sends: "sync", the acknowledge bits, and the bytes with header and parity, as the bits of the wire.
    ends: where each one ends. reads: [where the command begins, address, the bytes that the device gave]."""
    rows = run("swim:swim=0", "swim=enterseq:start-host:start-target:ack:nack:cmd:cmd-unknown:address:data-read")
    targets = [start for start, _, _ in run("swim:swim=0", "swim=start-target")]
    bits = [(start, text) for start, _, text in run("swim:swim=0", "swim=bit") if text in ("0", "1")]
    items, at, ends, reads, frame, command = [], [], [], [], None, None
    for start, end, text in rows:
        if text == "synchronization frame":
            new = "sync"
            if items and items[-1] == "sync" and start - ends[-1] < 50e-6 * rate:
                del items[-1], at[-1], ends[-1]                     # that was the programmer, who asks for it
        elif text == "start":
            frame, new = start, None
            if start not in targets:
                last = start
        elif text in ("ack", "nack") and frame is not None:
            if frame in targets:                                    # a byte of the device. The host acknowledges it
                new, start, end, frame = "".join(bit for s, bit in bits if frame <= s < start), frame, start, None
            else:
                new, frame = "1" if text == "ack" else "0", None
        else:
            new = None
            if text in ("read on-the-fly", "write on-the-fly"):
                command = [last, text[0]]
            elif text.startswith("address"):
                command.append(int(text.split()[-1], 16))
                if command[1] == "r":
                    reads.append([command[0], command[2], []])
            elif text.startswith("0x") and command and command[1] == "r" and len(command) > 2:
                reads[-1][2].append(int(text, 16))
        if new:
            items.append(new)
            at.append(start)
            ends.append(end)
    return dict(items=items, at=at, ends=ends, reads=reads)


def expect_dcf77(case, run, rate):
    """The bits of every minute that ends with the gap of two seconds. Only if they are 59: this decoder takes two parts of
    a pulse with a disturbance in it for two bits."""
    items, at = [], []
    for start, _, text in run("dcf77:data=0", "dcf77=raw-bit"):
        number, bit = re.fullmatch(r"Bit (\d+): ([01])", text).groups()
        if number == "0":
            items.append("")
            at.append(start)
        items[-1] += bit
    whole = [i for i, bits in enumerate(items[:-1]) if len(bits) == 59]
    return dict(items=[items[i] for i in whole], at=[at[i] for i in whole])


def expect_xy2_100(case, run, rate):
    """[X] of each frame whose parity is good."""
    rows = run("xy2-100:clk=0:sync=1:data=2", "xy2-100=position")
    return dict(items=[int(text) & 0xFFFF for _, _, text in rows], at=[start for start, _, _ in rows])


# ---- examples/uart_family, bus_family, clocked_family and em4305
def serial(case):
    parity = {"n": "none", "e": "even", "o": "odd"}[case.settings["fmt"][1]]
    return f"baudrate={case.settings['baud']}:parity={parity}:stop_bits={case.settings['fmt'][2]}.0"


def expect_midi(case, run, rate):
    """The bytes of each message, in the order of their ends."""
    items, at = [], []
    for start, _, text in sorted(run(f"uart:rx=0:{serial(case)},midi", "midi"), key=lambda row: row[1]):
        note = re.fullmatch(r"Channel (\d+): note (on|off) \(note = (\d+) .*, velocity = (\d+)\)", text)
        if note:
            channel, kind, number, velocity = note.groups()
            items.append([(0x90 if kind == "on" else 0x80) + int(channel) - 1, int(number), int(velocity)])
        elif text == "System Realtime: active sensing":
            items.append([0xFE])
        else:
            raise ValueError("a message that this function does not know: " + text)
        at.append(start)
    return dict(items=items, at=at)


def expect_dmx_lamp(case, run, rate):
    """The slots of each packet with start code 0."""
    items, at = [], []
    for start, _, text in run(f"uart:rx=0:{serial(case)},dmx512", "dmx512=startcode:databyte"):
        if text.startswith("STARTCODE"):
            items.append([] if text == "STARTCODE 0" else None)
            at.append(start)
        elif items and items[-1] is not None:
            items[-1].append(int(text.split()[-1]))
    good = [i for i, one in enumerate(items) if one is not None]
    return dict(items=[items[i] for i in good], at=[at[i] for i in good])


def expect_nmea(case, run, rate):
    """The lines that sigrok reads, from $ to the checksum, if they are whole."""
    rows = run(f"uart:rx=0:{serial(case)}", "uart=rx-data")
    text = "".join(chr(int(byte, 16)) for _, _, byte in rows)
    lines = list(re.finditer(r"\$[^$\r\n]*\*[0-9A-F]{2}(?=\r\n)", text))
    return dict(items=[line.group() for line in lines], at=[rows[line.start()][0] for line in lines])


def expect_modbus(case, run, rate):
    """[request, answer] as bytes with the address, without the CRC. spans: from the end of a request to the next one."""
    both = f"uart:rx=0{':tx=1' if 'tx' in case.channels else ''}:{serial(case)}"
    data = []
    for wire in ("rx", "tx")[:len(case.channels)]:
        data += [(start, int(text, 16)) for start, _, text in run(both, f"uart={wire}-data")]
    found = {}
    for side in ("cs", "sc"):                               # one wire for both: every frame is read both ways
        wires = f"scchannel={'TX' if 'tx' in case.channels else 'RX'}:cschannel=RX"
        begin = None
        for start, end, text in run(f"{both},modbus:{wires}", f"modbus={side}-server-id:{side}-crc"):
            if text.startswith("Slave ID"):
                begin = start
            elif text == "CRC correct" and begin is not None:
                found.setdefault(begin, {})[side] = (end, [byte for at, byte in sorted(data) if begin <= at < end][:-2])
    items, at, ends = [], [], []
    for start, sides in sorted(found.items()):
        if "sc" in sides and items and items[-1][1] is None:
            items[-1][1] = sides["sc"][1]
        elif "cs" in sides:
            items.append([sides["cs"][1], None])
            at.append(start)
            ends.append(sides["cs"][0])
    bit = rate / case.settings["baud"]                      # sigrok says where the first data bit begins
    spans = [[end, begin and round(begin - 2 * bit)] for end, begin in zip(ends, [*at[1:], None])]
    return dict(items=items, at=at, spans=spans)


def expect_em4305(case, run, rate):
    """[name, address, data] of each command. sigrok shows four rows of 8 bits, the first bit high. It is the lowest."""
    items, at = [], []
    for start, _, text in run("em4305:data=0", "em4305=opcode:address:data"):
        name, _, value = text.partition(": ")
        if name == "Data":
            items[-1][2].append(int(f"{int(value, 16):08b}"[::-1], 2))
        elif name == "Addr":
            items[-1][1] = int(value)
        elif name in ("Login", "Write word", "Read word", "Disable", "Protect"):
            items.append([name.split()[0].lower(), None, []])
            at.append(start)
    return dict(items=[[name, address, int.from_bytes(bytes(data[:4]), "little") if data else None]
                       for name, address, data in items], at=at)


def expect_max72xx(case, run, rate):
    """[register, value] of the last 16 bits at the end of each select, which is what the chip at the end of a chain keeps.
    From the SPI decoder: max72xx takes the first 16 of a select that is too long, and nothing of one that is too short."""
    items, at, last = [], [], [0, 0]
    for _, end, text in run("spi:clk=1:mosi=2:cs=0", "spi=mosi-transfer"):
        last = [*last, *(int(byte, 16) for byte in text.split())][-2:]
        if text.split():
            items.append([last[0] & 15, last[1]])
            at.append(end)
    return dict(items=items, at=at)


def expect_flexray(case, run, rate):
    """[ID, cycle, payload] of the frames with two good CRCs."""
    items, at = [], []
    rows = run(f"flexray:channel=0:channel_type={case.settings['channel']}",
               "flexray=id:cycle:data-byte:header-crc:frame-crc")
    for start, _, text in rows:
        name, _, value = text.partition(": ")
        if name == "Frame ID":
            items.append([int(value), None, [], True])
            at.append(start)
        elif name == "Cycle":
            items[-1][1] = int(value)
        elif name.endswith("CRC"):
            items[-1][3] &= value.endswith("(OK)")
        else:
            items[-1][2].append(int(value, 16))
    good = [i for i, one in enumerate(items) if one[3]]
    return dict(items=[items[i][:3] for i in good], at=[at[i] for i in good])


def expect_maple(case, run, rate):
    """The bytes of each frame, without the checksum."""
    items, at = [], []
    rows = run("maple_bus:sdcka=0:sdckb=1", "maple_bus=size:source:dest:command:data:checksum-error:size-error")
    for start, _, text in rows:
        name, _, value = text.partition(": ")
        if name == "Size":
            items.append([])
            at.append(start)
        items[-1].append(int(value, 16))
    return dict(items=items, at=at)


def expect_tdm(case, run, rate):
    """The channels of each frame that is whole."""
    count = case.settings["channels"]
    rows = run(f"tdm_audio:clock=0:frame=1:data=2:bps=16:channels={count}", "tdm_audio")
    items, at = [], []
    for start, _, text in rows:
        name, _, value = text.partition(": ")
        if name == "Channel 1":
            items.append([])
            at.append(start)
        items[-1].append(int(value, 16))
    whole = [i for i, one in enumerate(items) if len(one) == count]
    return dict(items=[items[i] for i in whole], at=[at[i] for i in whole])


def expect_ac97(case, run, rate):
    """[tag, slots 1 to 11] of what the codec sends."""
    items, at = [], []
    for start, _, text in run("ac97:sync=2:clk=0:in=1", "ac97=slot-in-raw"):
        if len(text) == 4:
            items.append([int(text, 16), []])
            at.append(start)
        elif items:
            items[-1][1].append(int(text, 16))
    whole = [i for i, one in enumerate(items) if len(one[1]) == 12]
    return dict(items=[[items[i][0], items[i][1][:11]] for i in whole], at=[at[i] for i in whole])


def expect_sle4442(case, run, rate):
    """What the card sends: ["atr" or "out", bytes] and ["busy", clocks]. spans: where. commands: [sample, text]."""
    wires = "sle44xx:rst=0:clk=1:io=2"
    sent = [(start, end, int(text.split()[-1], 16)) for start, end, text in run(wires, "sle44xx=atr-byte:out-byte")]
    items, at, spans = [], [], []
    for start, end, text in run(wires, "sle44xx=atr-data:out-data:proc-data"):
        if text.startswith("Processing"):
            items.append(["busy", int(re.search(r"(\d+) clocks", text)[1])])
        else:
            data = [byte for at_byte, _, byte in sent if start <= at_byte < end]
            items.append(["out" if text.startswith("Outgoing") else "atr", data])
        at.append(start)
        spans.append([start, end])
    return dict(items=items, at=at, spans=spans,
                commands=[[start, text] for start, _, text in run(wires, "sle44xx=cmd-data:reset-sym:intr-sym")])


def expect_sda2506(case, run, rate):
    """["read", address, byte], ["write", address, byte] and ["erase", address]. spans: where the memory drives D."""
    items, at, spans = [], [], []
    for start, end, text in run("sda2506:clk=1:d=2:ce=0", "sda2506=cmd:databyte"):
        if re.fullmatch("[0-9A-F]{2}", text):
            items[-1][2] = int(text, 16)
            spans.append([start, end])
        elif text.startswith("read: "):
            items.append(["read", int(text[6:], 16), None])
            at.append(start)
        elif text.startswith("Write to "):
            items.append(["write", int(text[9:11], 16), int(text[13:], 16)])
            at.append(start)
        elif text.startswith("Erase: "):
            items.append(["erase", int(text[7:], 16)])
            at.append(start)
    return dict(items=items, at=at, spans=spans)


def expect_microwire(case, run, rate):
    """[address, word] of each read. spans: where the memory sends the word."""
    items, at, spans = [], [], []
    for start, end, text in run("microwire:cs=0:sk=1:si=2:so=3,eeprom93xx:addresssize=6", "eeprom93xx=si-data:so-data"):
        if text.startswith("Address"):
            items.append([int(text.split()[-1], 16), None])
            at.append(start)
        elif text.startswith("Data"):
            items[-1][1] = int(text.split()[-1], 16)
            spans.append([start, end])
        elif text != "Read word":
            raise ValueError("a command that this function does not know: " + text)
    return dict(items=items, at=at, spans=spans)


def expect_sd_spi(case, run, rate):
    """The answer to the write, the block and whether the card took it."""
    rows = run("spi:clk=1:mosi=2:miso=3:cs=0,sdcard_spi", "sdcard_spi=cmd24:r1:bit")
    block = next(json.loads(text.partition(": ")[2]) for _, _, text in rows if text.startswith("Block data"))
    answer = next((start, int(text[4:], 16)) for start, _, text in rows if text.startswith("R1: "))
    taken = any(text == "Data accepted" for _, _, text in rows)
    return dict(items=[answer[1], taken, block], at=[answer[0]])


EXPECT = {name[7:]: function for name, function in list(globals().items()) if name.startswith("expect_")}
