"""Tests of the SD bus. The card and the rules are written here from the SD Physical Layer Simplified Specification 6.00 (the
text), and from the timing tables that it leaves blank as SanDisk and other makers print them: NCR 2 to 64 clocks, NID 5,
NAC 2 or more, NRC and NCC 8, NWR 2, output delay 0 to 14 ns (0 to 50 ns in the identification)."""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import Timebase, delay
from quartet.asm import assemble
from quartet.board import Board

import sdcard_sd as sd

RTL = os.getenv("CHIP") == "rtl"
WIRES = {"uio0": 0, "uio1": 1, "uio2": 2, "uio3": 3, "uio4": 4, "uio5": 5}
CID = 0x03_5344_5355303847_80_12345678_0_14A
CSD = 0x400E00325B5900003B377F800A4040
IDLE, READY, IDENT, STBY, TRAN, DATA, RCV, PRG, DIS = range(9)
NEIGHBOUR = """
loop:   ld    r0, [0]
        st    r0, [0]
        add   r1, r0
        jmp   loop
"""


def now():
    return get_sim_time("ns")


# ---- arithmetic of its own: bit by bit, as the standard draws it --------------------------------------
def crc_bits(bits, size, poly):
    reg = 0
    for bit in bits:
        top = reg >> size - 1 & 1
        reg = reg << 1 & (1 << size) - 1
        if top ^ bit:
            reg ^= poly
    return [reg >> i & 1 for i in range(size - 1, -1, -1)]


def bits_of(value, size):
    return [value >> i & 1 for i in range(size - 1, -1, -1)]


def number(bits):
    return int("".join(map(str, bits)), 2)


class Card:
    """An SDHC card, or an old one with high=False."""

    def __init__(self, chip, *, ncr=2, nid=5, nac=2, delay_ns=14, high=True, busy_ns=3000, polls=2, rca=0x1234):
        self.ck = chip.wire("uio5")
        self.cmd = chip.wire("uio4", 1)
        self.dat = [chip.wire(f"uio{i}", 1) for i in range(4)]
        self.report = chip.report
        self.ncr, self.nid, self.nac, self.delay_ns = ncr, nid, nac, delay_ns
        self.high, self.busy_ns, self.polls, self.new_rca = high, busy_ns, polls, rca
        self.memory = {}
        self.log = []                   # (number, argument) of every good command
        self.wrong = []                 # the 48 bits of every bad one
        self.spoil_cmd = self.spoil_dat = None      # number of a bit to turn in the next answer or block
        self.mute = False
        self.reset()

    def reset(self):
        self.state, self.rca, self.app, self.width, self.status, self.length = IDLE, 0, False, 1, 0, 512
        self.out_cmd, self.out_dat, self.got, self.taking, self.block, self.after = [], [], [], None, None, None

    # -- the wires
    async def run(self):
        level = 1
        while True:
            await self.ck.rising()
            self.rise()
            if self.busy_until and now() >= self.busy_until and self.out_dat and self.out_dat[0] == "busy":
                self.out_dat.pop(0)
                self.busy_until = 0
                self.state = TRAN
            await self.ck.falling()
            await delay(self.delay_ns if self.state >= STBY else max(self.delay_ns, 50) if self.delay_ns == 14 else self.delay_ns)
            bit = self.out_cmd.pop(0) if self.out_cmd else None
            self.cmd.release() if bit is None else self.cmd.drive(bit)
            lanes = (self.out_dat[0] if self.out_dat[0] == "busy" else self.out_dat.pop(0)) if self.out_dat else None
            for i, pin in enumerate(self.dat):
                if lanes == "busy":
                    pin.drive(0) if i == 0 else pin.release()
                elif lanes is None or lanes[i] is None:
                    pin.release()
                else:
                    pin.drive(lanes[i])

    busy_until = 0

    def rise(self):
        if not self.out_cmd and not int(self.cmd.driver.en.value):
            bit = self.cmd.read()
            if self.got or not bit:
                self.got.append(bit)
                if len(self.got) == 48:
                    bits, self.got = self.got, []
                    self.command(bits)
        if self.taking is not None:
            self.take([pin.read() for pin in self.dat[:self.width]])

    # -- data from the host
    def take(self, lanes):
        if not self.taking and all(lanes):
            return
        self.taking.append(lanes)
        size = 8 * self.size // self.width
        if len(self.taking) < size + 18:
            return
        frame, self.taking = self.taking, None
        columns = [[row[i] for row in frame] for i in range(self.width)]
        good = all(c[0] == 0 and c[-1] == 1 and crc_bits(c[1:size + 1], 16, 0x1021) == c[size + 1:-1] for c in columns)
        if good:
            bits = [row[i] for row in frame[1:size + 1] for i in reversed(range(self.width))]
            self.memory[self.block] = number(bits).to_bytes(self.size, "big")
        status = [0, *([0, 1, 0] if good else [1, 0, 1]), 1]
        self.out_dat = [None, None] + [[b, None, None, None] for b in status]
        if good:
            self.out_dat.append("busy")
            self.busy_until = now() + self.busy_ns
            self.state = PRG
        else:
            self.state = TRAN

    # -- data to the host
    def give(self, data):
        rows = [[0] * self.width]
        bits = [b for byte in data for b in bits_of(byte, 8)]
        body = [bits[i:i + self.width][::-1] for i in range(0, len(bits), self.width)]      # the lowest line has the lowest bit
        checks = [crc_bits([row[i] for row in body], 16, 0x1021) for i in range(self.width)]
        rows += body + [[c[k] for c in checks] for k in range(16)] + [[1] * self.width]
        if self.spoil_dat is not None:
            rows[self.spoil_dat][0] ^= 1
            self.spoil_dat = None
        # NAC counts from the end bit of the command
        self.out_dat = [None] * self.nac + [row + [None] * (4 - self.width) for row in rows]

    # -- commands
    def answer(self, index, value, size=32, crc=True, wait=None):
        if self.mute:
            return
        body = [0, 0] + bits_of(index, 6) + bits_of(value, size)
        if size == 32:
            body += crc_bits(body, 7, 0x09) if crc else [1] * 7
        body += [1]
        if self.spoil_cmd is not None:
            body[self.spoil_cmd] ^= 1
            self.spoil_cmd = None
        self.out_cmd = [None] * (wait or self.ncr) + body

    def r1(self, index, extra=0):
        self.answer(index, self.status | self.state << 9 | 0x100 | extra)
        self.status = 0

    def command(self, bits):
        if bits[1] != 1 or bits[47] != 1 or crc_bits(bits[:40], 7, 0x09) != bits[40:47]:
            self.wrong.append(bits)
            self.status |= 1 << 23
            return
        index, arg = number(bits[2:8]), number(bits[8:40])
        app, self.app = self.app, False
        self.log.append((index, arg))
        mine = arg >> 16 == self.rca
        if index == 0:
            self.reset()
        elif index == 8 and self.high and self.state == IDLE:
            if arg >> 8 & 15 == 1:
                self.answer(8, arg & 0xFFF)
        elif index == 55 and mine:
            self.app = True
            self.r1(55, 0x20)
        elif app and index == 41 and self.state == IDLE:
            self.polls -= 1
            if self.polls <= 0:
                self.state = READY
            self.answer(0x3F, 0x00FF8000 | (self.state == READY) << 31 | (self.high and self.state == READY) << 30, crc=False, wait=self.nid)
        elif index == 2 and self.state == READY:
            self.answer(0x3F, self.register(CID), 127, wait=self.nid)
            self.state = IDENT
        elif index == 3 and self.state in (IDENT, STBY):
            self.rca = self.new_rca
            self.answer(3, self.rca << 16 | self.state << 9 | 0x100)
            self.state = STBY
        elif index == 9 and self.state == STBY and mine:
            self.answer(0x3F, self.register(CSD), 127)
        elif index == 7 and self.state in (STBY, TRAN):
            if mine:
                self.r1(7)
                self.out_dat = ["busy"]
                self.busy_until = now() + 2000
            else:
                self.state = STBY
        elif index == 13 and mine and self.state >= STBY:
            self.r1(13)
        elif index == 16 and self.state == TRAN:
            self.length = arg
            self.r1(16)
        elif app and index == 6 and self.state == TRAN:
            self.r1(6, 0x20)
            self.width = 4 if arg == 2 else 1
        elif app and index == 51 and self.state == TRAN:
            self.r1(51, 0x20)
            self.give(bytes.fromhex("0235800100000000"))
        elif index == 17 and self.state == TRAN:
            self.r1(17)
            self.give(self.memory.get(self.where(arg), bytes(512)))
        elif index == 24 and self.state == TRAN:
            self.r1(24)
            self.block, self.size, self.taking, self.state = self.where(arg), 512, [], RCV
        else:
            self.status |= 1 << 22

    def where(self, arg):
        return arg if self.high else arg // 512

    @staticmethod
    def register(value):
        """127 bits: 120 and their CRC. The last bit of the register is the end bit."""
        return value << 7 | number(crc_bits(bits_of(value, 120), 7, 0x09))


class Rules:
    """What the host has to keep, seen on the wires: the clock, set-up and hold, the pauses."""

    def __init__(self, chip, card=None):
        self.ck, self.report, self.card = chip.wire("uio5"), chip.report, card
        self.lines = {f"uio{i}": chip.wire(f"uio{i}") for i in range(5)}
        self.rises, self.periods = [], []
        self.chip_drives = lambda pin: int(pin.used.value) >> 4
        self.command_end = None
        self.clocks = 0

    def start(self, chip):
        chip.spawn(self.clock())
        chip.spawn(self.command())
        for name, pin in self.lines.items():
            chip.spawn(self.data(name, pin))

    async def clock(self):
        up = down = None
        while True:
            await self.ck.rising()
            if down is not None:
                self.report.at_least("CLK-LOW", now() - down, 10)
            if up is not None:
                least = 40 if self.card is None or self.card.state >= STBY else 2500
                self.report.at_least("CLK-RATE", now() - up, least - 0.01)
                self.periods.append(now() - up)
            up = now()
            self.rises.append(up)
            self.clocks += 1
            await self.ck.falling()
            self.report.at_least("CLK-HIGH", now() - up, 10)
            down = now()

    async def data(self, name, pin):
        driven = 0
        while True:
            await pin.change()
            before, driven = driven, self.chip_drives(pin)
            if not before and not driven or not self.rises:
                continue
            moved = now()
            self.report.at_least("HOLD", moved - self.rises[-1], 5)
            count = self.clocks
            await delay(5)
            if self.clocks != count:
                self.report.add("SETUP", f"{name} moved {self.rises[-1] - moved:.1f} ns before the rising edge of CLK")
            driven = self.chip_drives(pin)

    async def command(self):
        """The pauses on CMD, whoever sends: 8 clocks after an end bit before the next command, 74 after power-up."""
        pin, free, left = self.lines["uio4"], 0, 0
        first = True
        while True:
            await self.ck.rising()
            bit = pin.read()
            if left:
                left -= 1
                free = 0
            elif bit:
                free += 1
            else:
                host = bool(self.chip_drives(pin))
                if host and first:
                    self.report.at_least("POWER-UP", free, 74)
                    first = False
                elif host:
                    self.report.at_least("NCC", free, 8)
                await self.ck.rising()
                await self.ck.rising()
                left = 45 if host or not self.long(pin) else 133

    def long(self, pin):
        return self.card is not None and len(self.card.out_cmd) > 50


def board_of(div=sd.SLOW, noisy=False, cluster=0, thread=0, **more):
    board = Board(cluster + 1)
    programs = sd.add(board, div=div, cluster=cluster, thread=thread, **more)
    sources = {(cluster, thread + i): program for i, program in enumerate(programs)}
    if noisy:
        other = assemble(NEIGHBOUR)
        for c in range(cluster + 1):
            for t in range(4):
                if (c, t) not in sources:
                    board.thread(t, other, data={0: 0xA55A}, group=1, cluster=c)
                    sources[c, t] = other
    return board, sources


def payload(seed, size=512):
    return random.Random(seed).randbytes(size)


# ---- the chip is the host ------------------------------------------------------------------------------------
@cocotb.test()
async def test_host_commands(dut):
    """CMD0, CMD8 and the identification at 395 kHz."""
    board, sources = board_of()
    print("RESOURCES host: " + " + ".join(f"{len(p.words)} words" for p in sources.values()), flush=True)
    async with Chip(dut, WIRES) as chip:
        card = Card(chip)
        rules = Rules(chip, card)
        rules.start(chip)
        chip.spawn(card.run())
        await chip.load(board, sources)

        def host(link):
            h = sd.SdHost(link)
            h.command(0, 0, None)
            return h.transfer(bytes.fromhex("48000001aa87")), h.command(8, 0x1AA, "R7")
        await delay(200_000)
        frame, answer = await chip.host(host)
        assert frame == bytes.fromhex("08000001aa13") and answer.value == 0x1AA, (frame.hex(), answer)
        assert card.log == [(0, 0), (8, 0x1AA), (8, 0x1AA)] and not card.wrong
        chip.report.clean()


def whole_use(width, div, block=7, **place):
    def host(link):
        h = sd.SdHost(link, **place)
        found = h.start(width=width, div=div)
        scr = h.receive(lambda also: h.app_command(51, _also=also), 8)
        h.write_block(block, payload(1))
        if RTL:
            return found, scr, h.read_block(block)
        h.write_block(block + 1, payload(2))
        return found, scr, h.read_block(block), h.read_block(block + 1), h.read_block(block + 2)
    return host


async def whole(dut, width, div, high=True, ppm=0, noisy=False, cluster=0, thread=0, **card_settings):
    board, sources = board_of(noisy=noisy, cluster=cluster, thread=thread)
    async with Chip(dut, WIRES, ppm=ppm, clusters=cluster + 1) as chip:
        card = Card(chip, high=high, **card_settings)
        rules = Rules(chip, card)
        rules.start(chip)
        chip.spawn(card.run())
        await chip.load(board, sources)
        found, scr, *blocks = await chip.host(whole_use(width, div, cluster=cluster, thread=thread))
        assert found.cid >> 8 == CID and found.csd >> 8 == CSD and found.rca == 0x1234 and found.high_capacity == high, found
        assert scr == bytes.fromhex("0235800100000000")
        assert blocks == [payload(1), payload(2), bytes(512)][:len(blocks)]
        assert card.memory == ({7: payload(1)} if RTL else {7: payload(1), 8: payload(2)}) and not card.wrong and card.width == width
        chip.report.clean()
        return min(rules.periods)


@cocotb.test()
async def test_host_whole_4(dut):
    """Power-up to blocks, 4 lines at 7.5 MHz."""
    await whole(dut, 4, 8)


@cocotb.test(skip=RTL)
async def test_host_whole_1(dut):
    """An old card that does not know CMD8, 1 line at 7.5 MHz."""
    await whole(dut, 1, 8, high=False)


# ---- the chip is the card ------------------------------------------------------------------------------------------
class Host:
    """A host with a clock of its own. It moves CMD and DAT0 at the falling edge of CLK and samples at the rising one."""

    def __init__(self, chip, ns=2500, ppm=0, jitter_ns=0, low=0.5, move_ns=0):
        self.ck, self.cmd, self.dat = (chip.wire(name, 1) for name in ("uio5", "uio4", "uio0"))
        self.base, self.ns, self.low, self.move_ns = Timebase(ppm=ppm, jitter_ns=jitter_ns), ns, low, move_ns
        self.report = chip.report
        self.ck.drive(0)
        self.cmd.release()
        self.seen = []                  # DAT0 at each rising edge
        self.waits = []                 # clocks between each command and its answer
        for pin in (self.cmd, self.dat):
            chip.spawn(self.output(pin))

    fell = 0.0

    async def output(self, pin):
        """What the card moves has to move 0 to 50 ns after a falling edge: the limit of the identification."""
        while True:
            await pin.change()
            if int(pin.used.value) >> 4:
                self.report.at_most("ODLY", now() - self.fell, 50.1)

    async def tick(self, cmd=None, dat=None):
        """One clock: these bits go out at the falling edge. Returns what CMD has at the rising one."""
        self.ck.drive(0)
        self.fell = now()
        if self.move_ns:
            await delay(self.move_ns)
        for pin, bit in ((self.cmd, cmd), (self.dat, dat)):
            pin.release() if bit is None else pin.drive(bit)
        await self.base.wait(self.ns * self.low - self.move_ns)
        level = self.cmd.read()
        self.seen.append(self.dat.read())
        self.ck.drive(1)
        await self.base.wait(self.ns * (1 - self.low))
        return level

    async def ticks(self, count):
        for _ in range(count):
            await self.tick()

    async def raw(self, bits, size):
        """Sends 48 bits and takes an answer of `size` bits, or None after 64 clocks."""
        for bit in bits:
            await self.tick(bit)
        for wait in range(66):
            if not await self.tick():
                break
        else:
            return None
        got = [0] + [await self.tick() for _ in range(size - 1)]
        self.waits.append(wait)
        await self.ticks(8)
        return got

    async def command(self, index, arg=0, kind="R1", wrong=None):
        bits = [0, 1] + bits_of(index, 6) + bits_of(arg, 32)
        bits += crc_bits(bits, 7, 0x09) + [1]
        if wrong is not None:
            bits[wrong] ^= 1
        got = await self.raw(bits, 136 if kind == "R2" else 48)
        if got is None:
            return None
        assert got[1] == 0 and got[-1] == 1, got
        if kind == "R2":
            assert got[2:8] == [1] * 6 and crc_bits(got[8:128], 7, 0x09) == got[128:135], got
            return number(got[8:128])
        if kind == "R3":
            assert got[2:8] == [1] * 6 and got[40:47] == [1] * 7, got
        else:
            assert number(got[2:8]) == index and crc_bits(got[:40], 7, 0x09) == got[40:47], got
        return number(got[8:40])

    async def read(self, index, arg, size, limit=20000):
        start = len(self.seen) + 48
        status = await self.command(index, arg)
        place = start
        while True:
            while place >= len(self.seen):
                await self.tick()
            if not self.seen[place]:
                break
            place += 1
            assert place - start < limit, "no block"
        end = place + 8 * size + 18
        while len(self.seen) < end + 8:
            await self.tick()
        body = self.seen[place + 1:end]
        assert body[-1] == 1 and crc_bits(body[:-17], 16, 0x1021) == body[-17:-1], f"wrong CRC of a block {number(body):x}"
        return status, number(body[:-17]).to_bytes(size, "big")

    async def write(self, arg, data, wrong=None):
        """Returns the CRC status, and for how many clocks the card was busy."""
        status = await self.command(24, arg)
        bits = [b for byte in data for b in bits_of(byte, 8)]
        bits = [0, *bits, *crc_bits(bits, 16, 0x1021), 1]
        if wrong is not None:
            bits[wrong] ^= 1
        for bit in bits:
            await self.tick(None, bit)
        place = len(self.seen)
        await self.ticks(8)
        assert self.seen[place:place + 3] == [1, 1, 0], ("the status does not start after two clocks", self.seen[place:])
        busy = 0
        while not self.seen[-1]:
            await self.tick()
            busy += 1
            assert busy < 50000, "busy for ever"
        await self.ticks(8)
        return status, "".join(map(str, self.seen[place + 3:place + 7])), busy

    async def identify(self, high=False):
        await self.ticks(80)
        assert await self.command(0) is None
        assert await self.command(8, 0x1AA) == 0x1AA
        assert await self.command(55) == 0x120
        assert await self.command(41, 0, "R3") == 0x80FF8000
        for _ in range(10):
            assert await self.command(55) == 0x120
            ocr = await self.command(41, 0x40FF8000, "R3")
            if ocr >> 31:
                break
        cid = await self.command(2, 0, "R2")
        answer = await self.command(3)
        assert answer & 0xFFFF == 0x500, hex(answer)            # ident
        rca = answer & 0xFFFF0000
        csd = await self.command(9, rca, "R2")
        return cid, rca, csd


def card_board(noisy=False, **more):
    board = Board()
    sources = sd.add_card(board, **more)
    if noisy:
        other = assemble("loop: ld r0, [0]\n add r1, r0\n jmp loop")
        for t in (1, 3):                    # the memory of the cluster is all ours: they only read
            board.thread(t, other)
            sources[t] = other
    return board, sources


def serving(chip):
    """The computer behind the card, all the time. Returns the SdCard once it has started."""
    found = {}

    def once(link):
        card = found.setdefault("card", sd.SdCard(link))
        return card.serve()

    async def run():
        while True:
            await chip.host(once)
            await delay(2000)
    chip.spawn(run())
    return found


@cocotb.test()
async def test_card_identify(dut):
    """The card is found at 400 kHz: every answer after exactly five clocks, as the identification asks."""
    board, sources = card_board()
    print("RESOURCES card: " + " + ".join(f"{len(p.words)} words" for p in sources.values()), flush=True)
    async with Chip(dut, WIRES) as chip:
        host = Host(chip)
        await chip.load(board, sources)
        cid, rca, csd = await host.identify()
        assert cid == sd.CID and csd == sd.make_csd(65536) and rca == 0x51540000, (hex(cid), hex(rca), hex(csd))
        assert set(host.waits) == {5}, host.waits
        assert await host.command(13, rca) == 0x700             # stand-by
        found = await chip.host(lambda link: sd.SdCard(link).commands())
        assert found[:3] == [(0, 0), (8, 0x1AA), (55, 0)] and found[-1] == (13, rca) and len(found) == 10, found
        chip.report.clean()


async def card_blocks(dut, ns, ppm=0, jitter_ns=0, low=0.5, move_ns=0, noisy=False, chip_ppm=0):
    board, sources = card_board(noisy)
    async with Chip(dut, WIRES, ppm=chip_ppm) as chip:
        host = Host(chip, ppm=ppm, jitter_ns=jitter_ns, low=low, move_ns=move_ns)
        await chip.load(board, sources)
        found = serving(chip)
        _, rca, _ = await host.identify()
        host.ns = ns
        assert await host.command(7, rca) == 0x700
        assert await host.command(16, 512) == 0x900
        assert await host.command(55, rca) == 0x920
        assert await host.read(51, 0, 8) == (0x900, bytes.fromhex("0201000000000000"))
        for block in (3, 4)[:1 if RTL else 2]:
            status, token, busy = await host.write(512 * block, payload(block))
            assert (status, token) == (0x900, "0101") and busy, (hex(status), token, busy)
        for block in (3,) if RTL else (4, 3, 5):
            status, data = await host.read(17, 512 * block, 512)
            assert status == 0x900 and data == (payload(block) if block < 5 else bytes(512))
        assert await host.command(13, rca) == 0x900
        assert found["card"].blocks == ({3: payload(3)} if RTL else {3: payload(3), 4: payload(4)})
        assert max(host.waits) <= 64, host.waits
        errors = await chip.read(0, 0x607, 2)
        assert errors == [0, 0], errors
        chip.report.clean()
        return host.waits


@cocotb.test()
async def test_card_blocks(dut):
    """Blocks in both directions at 2 MHz."""
    await card_blocks(dut, 500)


@cocotb.test(skip=RTL)
async def test_card_limits(dut):
    """3 MHz, CLK 35 % low, both clocks off in opposite directions, jitter, a busy neighbour. CARD_NS=250 fails."""
    await card_blocks(dut, float(os.getenv("CARD_NS", "333.3")), ppm=100, chip_ppm=-100, jitter_ns=2, low=0.35, noisy=True)


@cocotb.test(skip=RTL)
async def test_card_refuses(dut):
    """Each bit of a command wrong, commands that are illegal, for another card or with a bad argument, a command cut short."""
    board, sources = card_board()
    async with Chip(dut, WIRES) as chip:
        host = Host(chip)
        await chip.load(board, sources)
        assert await host.command(17) is None                   # illegal before anything else
        assert await host.command(55) == 0x400120               # and the next answer says so
        assert await host.command(0) is None
        assert await host.command(8, 0x2AA) is None             # not our voltage
        _, rca, _ = await host.identify()
        host.ns = 400
        for bit in range(1, 48):
            assert await host.command(13, rca, wrong=bit) is None, bit
        assert await host.command(13, rca) == 0x800700          # COM_CRC_ERROR
        assert await host.command(13, rca) == 0x700             # once
        assert await host.command(7, rca + 0x10000) is None
        assert await host.command(13, rca) == 0x700
        assert await host.command(7, rca) == 0x700
        assert await host.command(16, 1024) == 0x20000900       # BLOCK_LEN_ERROR
        assert await host.command(55, rca) == 0x920
        assert await host.command(6, 2) == 0x80000900           # four lines: OUT_OF_RANGE
        assert await host.command(7, 0) is None                 # somebody else is selected
        assert await host.command(13, rca) == 0x700             # stand-by again
        for length in (2, 9, 30):                               # the host stops in the middle
            for bit in [0, 1] + [0] * (length - 2):
                await host.tick(bit)
            await host.ticks(70)
            assert await host.command(13, rca) == 0x800700, length
        assert await host.command(0) is None
        assert (await host.identify())[1] == rca
        bad = await chip.host(lambda link: sd.SdCard(link).bad_commands())
        assert bad == 46 + 3, bad                               # a wrong transmission bit is not a command
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_card_data_errors(dut):
    """A block with a wrong bit, a block that never comes, CMD0 in the middle of a block, a clock that stands still."""
    board, sources = card_board()
    async with Chip(dut, WIRES) as chip:
        host = Host(chip)
        await chip.load(board, sources)
        found = serving(chip)
        _, rca, _ = await host.identify()
        host.ns = 400
        await host.command(7, rca)
        for wrong in (1, 2000, 4096, 4097, 4112):
            status, token, busy = await host.write(512, payload(9), wrong=wrong)
            assert (status, token, busy) == (0x900, "1011", 0), (wrong, token, busy)
        assert found["card"].blocks == {}
        assert (await host.write(512, payload(9)))[1] == "0101"
        assert found["card"].blocks == {1: payload(9)}
        assert await host.command(24, 512) == 0x900
        assert await host.command(13, rca) == 0xD00             # waits for the block
        for clocks in (500, 3000):                              # before the computer has the block, and inside of it
            await host.command(0)
            _, rca, _ = await host.identify()
            await host.command(7, rca)
            assert await host.command(17, 512) == 0x900
            await host.ticks(clocks)
        assert 0 in host.seen[-500:]
        await host.command(0)
        await host.ticks(100)
        _, rca, _ = await host.identify()
        await host.command(7, rca)
        await delay(300_000)                                    # CLK stands still
        assert await host.read(17, 512, 512) == (0x900, payload(9))
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_card_planted_error(dut):
    """Broken on purpose: seven free clocks before an answer, and blocks without their CRC. The host notices."""
    board, sources = card_board(defines={"FREE5": 0x26}, dat_defines={"OUTCRC": 0x3F})
    async with Chip(dut, WIRES) as chip:
        host = Host(chip)
        await chip.load(board, sources)
        found = serving(chip)
        _, rca, _ = await host.identify()
        found["card"].blocks[0] = payload(1)
        assert set(host.waits) == {7}, host.waits
        await host.command(7, rca)
        try:
            await host.read(17, 0, 512)
        except AssertionError as error:
            assert "wrong CRC of a block" in str(error), error
        else:
            raise AssertionError("nobody noticed")


@cocotb.test(skip=RTL)
async def test_host_limits(dut):
    """Chip 100 ppm fast, six busy neighbours, a card with late answers. In the last two threads of the chip."""
    fastest = await whole(dut, 4, 8, ppm=100, noisy=True, cluster=1, thread=2, ncr=64, nac=900, busy_ns=200_000)
    assert abs(fastest - 133.32) < 0.02, fastest


@cocotb.test(skip=RTL)
async def test_host_slow_blocks(dut):
    """Blocks at 1.88 MHz and 395 kHz, with both widths, and no delay in the card. -100 ppm."""
    board, sources = board_of()
    async with Chip(dut, WIRES, ppm=-100) as chip:
        card = Card(chip, delay_ns=0)
        rules = Rules(chip, card)
        rules.start(chip)
        chip.spawn(card.run())
        await chip.load(board, sources)

        def host(link):
            h = sd.SdHost(link)
            for width, div, size in ((4, 32, 512), (1, 32, 64), (4, 152, 64), (1, 36, 64)):
                h.start(width=width, div=div)
                if size == 512:
                    h.write_block(5, payload(div))
                    assert h.read_block(5) == payload(div), (width, div)
                scr = h.receive(lambda also: h.app_command(51, _also=also), 8)
                assert scr == bytes.fromhex("0235800100000000"), (width, div, scr.hex())
            for div in (8, 5, 8):
                h.clock(div)
                assert h.command(13, 0x12340000).value == 0x900
            assert h.receive(lambda also: h.app_command(51, _also=also), 8) == scr
        await chip.host(host)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_host_fast_commands(dut):
    """CMD at 15 MHz, with the first and the last moment of an answer and the slowest outputs."""
    board, sources = board_of()
    async with Chip(dut, WIRES, ppm=100) as chip:
        card = Card(chip)
        rules = Rules(chip, card)
        rules.start(chip)
        chip.spawn(card.run())
        await chip.load(board, sources)
        h = await chip.host(sd.SdHost)
        await chip.host(lambda link: h.start(width=1, div=4))
        for card.ncr in (2, 3, 4, 5, 6, 7, 64):
            assert (await chip.host(lambda link: h.command(13, 0x12340000))).value == 0x900
        assert min(rules.periods) < 66.7
        card.ncr = 90                                           # too late
        assert await chip.host(lambda link: h.transfer(sd.frame(13, 0x12340000))) is None
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_host_errors(dut):
    """Every wrong bit of an answer, no answer, wrong bits in a block, no block, a block refused, stopped threads."""
    board, sources = board_of()
    async with Chip(dut, WIRES) as chip:
        card = Card(chip)
        chip.spawn(card.run())
        await chip.load(board, sources)
        h = await chip.host(sd.SdHost)
        await chip.host(lambda link: h.start())

        async def fails(text, function):
            def run(link):
                try:
                    function()
                except sd.SdError as error:
                    return str(error)
                return "no error"
            said = await chip.host(run)
            assert text in said, (text, said)

        def status():
            return h.command(13, 0x12340000)
        for card.spoil_cmd in range(1, 48):
            await fails("response", status)
        assert (await chip.host(lambda link: status())).value == 0x900
        card.mute = True
        await fails("no response", status)
        await fails("no response", lambda: h.read_block(1))
        card.mute = False
        card.memory[1] = payload(3)
        for card.spoil_dat in (1, 500, 1024, 1025, 1040, 1041):
            await fails("block", lambda: h.read_block(1))
        assert await chip.host(lambda link: h.read_block(1)) == payload(3)
        await fails("no block", lambda: h.receive(lambda also: h.command(13, 0x12340000, _also=also), 512, seconds=0.001))
        await chip.host(lambda link: h.command(24, 2))
        await fails("CRC error in the block", lambda: h.send(payload(4), crc=[1, 2, 3, 4]))
        assert 2 not in card.memory
        await chip.host(lambda link: h.write_block(2, payload(4)))
        assert card.memory[2] == payload(4)
        await fails("no CRC status", lambda: h.send(payload(4)))        # without a command
        for thread in (0, 1):                                           # RUN 0 and 1 in the middle
            await chip.write(0, 0x000, [2, 260, 64, 8, 0, 0, 128, 0])
            await chip.write(0, 0x605, 1 << 2 * thread)
            await chip.stop(thread)
            await chip.start(thread)
            assert await chip.host(lambda link: h.read_block(2)) == payload(4)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def test_host_planted_error(dut):
    """Broken on purpose: words of 15 bits. The card finds no good command and says so."""
    board, sources = board_of(defines={"TXC_WORD": 0x1E})
    async with Chip(dut, WIRES) as chip:
        card = Card(chip)
        chip.spawn(card.run())
        await chip.load(board, sources)
        h = await chip.host(sd.SdHost)
        await delay(200_000)
        assert await chip.host(lambda link: h.transfer(sd.frame(8, 0x1AA))) is None
        await delay(50_000)
        assert not card.log and len(card.wrong) == 1, (card.log, card.wrong)


@cocotb.test(skip=RTL)
async def test_rules(dut):
    """Each rule of the checker, broken once by a host that we drive by hand."""
    for rule, low, high, moves in (("CLK-LOW", 9, 60, None), ("CLK-HIGH", 60, 9, None), ("CLK-RATE", 16, 16, None),
                                   ("SETUP", 50, 50, -4), ("HOLD", 50, 50, 4), ("POWER-UP", 50, 50, -20)):
        async with Chip(dut, WIRES) as chip:
            rules = Rules(chip)
            ck, cmd = chip.wire("uio5", 1), chip.wire("uio4", 1)
            rules.chip_drives = lambda pin: int(pin.used.value)
            ck.drive(0)
            cmd.drive(1)
            await delay(100)
            rules.start(chip)
            for clock in range(60):
                move = moves if clock == 50 else None
                if move is not None and move < 0:
                    await delay(low + move)
                    cmd.drive(0)
                    await delay(-move)
                else:
                    await delay(low)
                ck.drive(1)
                if move is not None and move > 0:
                    await delay(move)
                    cmd.drive(0)
                    await delay(high - move)
                else:
                    await delay(high)
                ck.drive(0)
            found = {v.rule for v in chip.report.violations}
            assert rule in found and found <= {rule, "POWER-UP"}, (rule, found)


@cocotb.test()
async def test_card_dat_restart_old_mail0(dut):
    """Old MAIL0 on card_dat.s across RUN restart must not drop it into receive mode and hang later reads."""
    from quartet import isa
    board, sources = card_board()
    async with Chip(dut, WIRES) as chip:
        host = Host(chip)
        await chip.load(board, sources)
        found = serving(chip)
        _, rca, _ = await host.identify()
        host.ns = 500
        assert await host.command(7, rca) == 0x700
        status, token, busy = await host.write(512 * 3, payload(3))
        assert (status, token) == (0x900, "0101") and busy

        # Stop card_dat (thread 2), send CMD24 so card_cmd raises FAR0 (thread 2 MAIL0), then restart both card threads.
        await chip.stop(2)
        assert await host.command(24, 512 * 4) == 0x900
        flags = await chip.read(0, isa.sys_address("FLAGS"))
        assert flags & (1 << 4), f"expected thread 2 MAIL0 set, FLAGS={flags:04x}"
        await chip.stop(0)
        await chip.start(0)
        await chip.start(2)
        await delay(50_000)

        # Card restarted in idle state: bring it to transfer state without CMD0, then read block 3.
        assert await host.command(8, 0x1AA) == 0x1AA
        assert await host.command(55) == 0x120
        assert await host.command(41, 0x40FF8000, "R3") >> 31
        await host.command(2, 0, "R2")
        rca = await host.command(3) & 0xFFFF0000
        assert await host.command(7, rca) == 0x700
        status, data = await host.read(17, 512 * 3, 512)
        assert status == 0x900 and data == payload(3)
        chip.report.clean()
