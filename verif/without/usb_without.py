"""USB low speed device without the eFPGA. One thread does the wire: SYNC, NRZI, stuffing, end of packet, tokens with their CRC5,
NAK, ACK, the packets that the host computer left ready, and a bus reset. The requests of chapter 9 are answered by the host
computer (class Computer): until it has an answer, the thread says NAK, as the standard allows.

The place in the program says the level of the line and how many ones came last. An edge puts the time of the samples right.
Not in case 1: the CRC16 of the data of the other side. With `unit` the line unit makes it, with its eFPGA as wires (can_wires.v).
"""
import re
import struct

from quartet import isa

TOK0, TOK1, READY0, READY1, OPEN, FULL, COUNT, RESETS, TOK_ZERO, BAD, GOOD = range(11)    # words of the page
IN_BUF, OUT_BUF, TX0, TX1, NAKS, ACKS = 32, 64, 128, 144, 160, 164
SYNC, ACK, NAK, STALL, IN, OUT, SETUP, DATA = 0x80, 0xD2, 0x5A, 0x1E, 0x69, 0xE1, 0x2D, (0xC3, 0x4B)
NAMES = ".pin DP, uio0\n.pin DM, uio1\n" + "\n".join(f".equ {name}, {globals()[name]}" for name in (
    "TOK0 TOK1 READY0 READY1 OPEN FULL COUNT RESETS TOK_ZERO BAD GOOD IN_BUF OUT_BUF TX0 TX1 NAKS ACKS ACK IN OUT SETUP").split())


def program(clocks=40, unit=False):
    """`clocks`: of a bit, a multiple of 4. The thread looks `sample` clocks after the start of a bit, and answers `turn` bits after
    the end of a packet, as it sees it. With `unit` it has more to do until then and less room, so it goes a little before."""
    sample, turn = clocks * 2 // 5 // 4 * 4, 5.86 if unit else 6
    lines = [NAMES, f"ldi r0, {clocks + sample - 12}", f"ldi r3, {clocks}", "li r5, 0x8000", "jmp reset"]
    add = lambda *more: lines.extend(more)                                                  # noqa: E731
    # ---- receive. r0 from an edge to the sample of the next bit, r1 place, r2 the bits, r3 one bit, r5 0x8000, r7 bits of the byte
    byte = ["st r2, [r1]", *(["st r2, LU.TXD"] if unit else []), "addi r1, 1", "ldi r7, 8"]      # the CRC takes the byte before this one
    for level, pin, turned in (("K", 1, "J"), ("J", 0, "K")):
        add(f"{level}_edge: sync r0", f"{level}_zero: shr r2, r2", f"djnz r7, {turned}0", *byte, f"jmp {turned}0")
        for ones in range(7):
            here, after = f"{level}{ones}", f"{level}{ones + 1}"
            ended = ["tstp DP, 1", "bz eop_near"] if level == "K" else []
            if ones < 6:
                add(f"{here}: waitp DM, {pin}, to", f"bnz {level}_edge", f"{here}_late:", *ended, "waitt r3", "shr r2, r2", "or r2, r5", f"djnz r7, {after}",
                    *byte,                                  # the edge may have passed already
                    f"tstp DM, {pin}", f"bz {after}_late", "waitt r3", f"jmp {level}_zero" if ones < 5 else f"jmp {turned}0")
            else:                                           # a stuffed zero has to come, and is not a bit of the packet
                add(f"{here}: waitp DM, {pin}, to", f"bz {here}_late", "sync r0", f"jmp {turned}0", f"{here}_late:", *ended, "jmp junk_near")
        if level == "K":
            add("eop_near: jmp eop", "junk_near: jmp junk")

    add("reset: ld r6, [TOK_ZERO]", "st r6, [TOK0]", "ldi r6, 0", "st r6, [TOK1]", "st r6, [READY0]", "st r6, [READY1]", "st r6, [FULL]",
        "ld r6, [RESETS]", "addi r6, 1", "st r6, [RESETS]", "high: waitp DM, 1")
    add("listen: ldi r1, IN_BUF", "data_next: ldi r7, 15", *(["ldi r2, 0", "st r2, LU.CRCL"] if unit else []), "waitp DM, 0", "sync r0", "jmp K0")

    # ---- the end of a packet: the bytes are in the words from r1 & 0x60 on, as in examples/usb
    add("eop: li r4, " + str(round(turn * clocks)), "sync r4", "mov r4, r1", "andi r4, 0x60", "andi r1, 31",
        "ld r2, [r4]", "swap r2, r2", "andi r2, 0xFF           ; PID", "waitp DM, 1, to", "bz reset", "cmpi r1, 0", "bz listen               ; a keep-alive",
        "ld r6, [OPEN]", "ldi r7, 0", "st r7, [OPEN]", "tsti r2, 2", "bnz other")
    add("ld r6, [r4+2]", "ld r7, [TOK0]", "cmp r6, r7", "bz ep0", "ld r7, [TOK1]", "cmp r6, r7", "bnz listen",
        "cmpi r2, IN", "bnz listen", "ld r6, [READY1]", "ldi r1, TX1", "ldi r4, 2", "jmp answer")
    add("ep0: cmpi r2, IN", "bz in0", "st r2, [OPEN]", "cmpi r2, SETUP", "bz own_buffer", "ld r6, [FULL]", "or r6, r6", "bnz listen",
        "own_buffer: ldi r1, OUT_BUF", "jmp data_next")
    add("in0: ld r6, [READY0]", "ldi r1, TX0", "ldi r4, 1", "answer: or r6, r6", "bz nak", "st r4, [OPEN]", "jmp reply")
    add("other: cmpi r2, ACK", "bnz data", "cmpi r6, 2", "bz ack1", "cmpi r6, 1", "bnz listen",
        "st r7, [READY0]", "jmp listen", "ack1: st r7, [READY1]", "jmp listen")
    add("data: cmpi r6, SETUP", "bz check", "cmpi r6, OUT", "bnz listen", "ld r7, [FULL]", "or r7, r7", "bnz nak", "check: st r1, [COUNT]")
    if unit:
        add("add r4, r1", "addi r4, -1", "ld r7, [r4]", "swap r7, r7", "st r7, LU.TXD          ; the last byte", "tsti r2, 0x80",
            "bnz kind", "addi r1, 10             ; DATA1", "kind: ld r7, [r1+GOOD]", "ld r4, LU.CRCH", "cmp r4, r7", "bnz wrong")
    add("st r6, [FULL]", "cmpi r6, SETUP", "bnz ack", "ldi r7, 0", "st r7, [READY0]",
        "jmp ack", "nak: ldi r1, NAKS", "jmp reply", "ack: ldi r1, ACKS", "reply: jal r4, send", "jmp listen")
    add("wrong: ld r7, [BAD]", "addi r7, 1", "st r7, [BAD]", "jmp listen")
    add("junk: waitp DP, 0           ; seven ones, or no zero after six: wait for the end", "tstp DM, 1", "bnz junk", "jmp high")

    # ---- send the list at r1, pairs of a number of bits plus one and the bits, and go back to r4. r6 bits left, r7 bits. The first bit
    # of SYNC is a zero. At the end of a word there is no time to shift the old one, so the shift is in the other way.
    change = {"J": "lo DM, pair=DP", "K": "hi DM, pair=DP"}
    add("send: ld r6, [r1]", "ld r7, [r1+1]", "addi r1, 2", "jmp TJ_zero")
    for level, turned in (("J", "K"), ("K", "J")):
        def more(here, state, end):
            return [f"djnz r6, {here}_shift", "ld r6, [r1]", "ld r7, [r1+1]", "addi r1, 2", f"djnz r6, {state}", f"jmp {end}",
                    f"{here}_shift: shr r7, r7", f"jmp {state}"]
        for ones in range(6):
            here = f"T{level}{ones}"
            add(f"{here}: tsti r7, 1", f"bz T{level}_zero", "waitt r3", *more(here, f"T{level}{ones + 1}", f"T{level}_end" if ones < 5 else f"T{level}_last"))
        add(f"T{level}6: waitt r3", change[level], f"jmp T{turned}0", f"T{level}_last: waitt r3", change[level], f"jmp T{turned}_end")
        add(f"T{level}_zero: waitt r3", change[level], *more(f"T{level}_zero", f"T{turned}0", f"T{turned}_end"))
        add(f"T{level}_end: waitt r3", "lo DM" if level == "J" else "lo DP", *(["jmp se0"] if level == "J" else []))
    add("se0: waitt r3", "waitt r3", "hi DM, pair=DP", "waitt r3", "z DM, pair=DP", "jr r4")
    return "\n".join(lines)


def crc16(data):
    crc = 0xFFFF
    for byte in data:
        for bit in range(8):
            crc = crc >> 1 ^ (0xA001 if (crc ^ byte >> bit) & 1 else 0)
    return crc ^ 0xFFFF


def register(pid, size):
    """The CRC register of the line unit after SYNC, a PID and a good packet of `size` bytes, its CRC16 among them."""
    data, crc = bytes(size - 2), 0xFFFF
    for byte in bytes([SYNC, pid]) + data + struct.pack("<H", crc16(data)):
        for bit in range(8):
            crc = crc << 1 & 0xFFFF ^ (0x8005 if (crc >> 15 ^ byte >> bit) & 1 else 0)
    return crc


def packet(pid, payload=None):
    """The list of a packet for `send`."""
    words = [16, pid << 8 | SYNC]
    if payload is not None:
        raw = bytes(payload) + struct.pack("<H", crc16(payload))
        for at in range(0, len(raw), 2):
            part = raw[at:at + 2]
            words += [8 * len(part) + 1, int.from_bytes(part, "little")]
    return [*words, 1, 0]


def place(board, program_, token, unit=False, folder=None):
    """`token(address, endpoint)`: 16 bits with the CRC5."""
    data = {word: 0 for word in range(170)} | {TOK_ZERO: token(0, 0), TOK0: token(0, 0)}
    data |= {NAKS + k: word for k, word in enumerate(packet(NAK))} | {ACKS + k: word for k, word in enumerate(packet(ACK))}
    if unit:                                                # by the kind of packet and the count of words in the buffer
        data |= {GOOD + 10 * kind + size + 1: register(DATA[kind], size) for kind in (0, 1) for size in range(2, 11)}
    board.thread(0, program_, data=data)
    if unit:
        board.line_unit(0, fabric=folder / "can_wires.v", ctrl=isa.CTRL_TXEN | isa.CTRL_FABEN, txc=7, div=1, mid=0, psel=0xFFFF,
                        poly=0x80050000, seed=0xFFFF0000)


class Computer:
    """What the host computer does behind the chip: chapter 9 and the reports. `chip` has read and write of the data memory."""

    def __init__(self, chip, replies, token):
        self.chip, self.replies, self.token = chip, replies, token
        self.chunks, self.after, self.config, self.lights, self.toggle, self.resets = [], None, 0, 0, 0, 0

    async def put(self, where, ready, words):
        await self.chip.write(0, where, words)
        await self.chip.write(0, ready, 1)

    async def turn(self):
        """One look at the chip."""
        state = await self.chip.read(0, READY0, RESETS - READY0 + 1)
        ready, _, _, full, count, resets = state
        if resets != self.resets:
            self.resets, self.chunks, self.after, self.config, self.toggle = resets, [], None, 0, 0
        elif full:
            words = await self.chip.read(0, OUT_BUF, 12)
            raw = bytes(word >> 8 for word in words[1:count - 2])
            await self.chip.write(0, FULL, 0)
            if full == SETUP:
                await self.request(raw)
            elif raw:                                       # the data of SET_REPORT
                self.lights, self.chunks = raw[0], [packet(DATA[1], b"")]
                await self.next()
        elif not ready:
            if self.chunks:
                await self.next()
            elif self.after:
                await self.after()
                self.after = None

    async def next(self):
        await self.put(TX0, READY0, self.chunks.pop(0))

    async def request(self, raw):
        key, value, index, length = struct.unpack("<4H", raw)
        self.chunks, self.after, reply = [], None, None
        if (key, value, index) in self.replies:
            reply = self.replies[key, value, index]
        elif key == 0x0880:
            reply = bytes([self.config])
        elif key == 0x0500:
            async def address():
                await self.chip.write(0, TOK0, [self.token(value, 0), self.token(value, 1)])
            self.after, reply = address, b""
        elif key == 0x0900 and value < 2:
            self.config, self.toggle, reply = value, 0, b""
        elif key == 0x0A21:
            reply = b""
        elif key == 0x0921 and length == 1:
            return                                          # its byte comes in the next packet
        if reply is None:
            self.chunks = [packet(STALL)]
        else:
            reply = reply[:length]
            size = len(reply) // 8 + (len(reply) < length or len(reply) % 8 > 0 or not reply)
            self.chunks = [packet(DATA[(k + 1) % 2], reply[8 * k:8 * k + 8]) for k in range(size)]
        await self.next()

    async def report(self, data):
        """For the interrupt endpoint."""
        while await self.chip.read(0, READY1):
            pass
        await self.put(TX1, READY1, packet(DATA[self.toggle], data))
        self.toggle ^= 1


def example_with_work(source):
    """examples/usb/usb.s for the measure of its free time: the wait for the first byte of a packet is a place of its own. Nobody needs the
    CRC right after that byte, and the next one comes 80 instructions later, so the thread may see it late."""
    wait = "byte:   waite LU.RXF | LU.EV0, get\n"
    first = ["first: waite LU.RXF | LU.EV0, get", "tsti r7, 2              ; RXF", "bz got", "ld r0, LU.RXD", "swap r0, r0", "st r0, [r1]",
             "addi r1, 1", "tsti r7, F_EV0          ; a packet of one byte is over already", "bnz eop", wait + "got:", ""]
    parts = re.split("(?=; ---- a request)|(?=^set_address:)", source, flags=re.M)
    assert len(parts) == 3 and parts[0].count(wait) == 1 and parts[0].endswith("jmp   listen\n\n")
    front, requests, orders = parts                         # the table has 8 bits for the address of an order, so they go before
    back = front.rindex("jmp ")
    return (front[:back] + "back: " + front[back:]).replace(wait, "\n".join(first)) + orders + re.sub(r"\blisten\b", "back", requests)
