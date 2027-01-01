"""The programs of examples/sdcard_sd meet the card and the host of verif/devices/sdcard_sd.

Those two have only CMD and CLK, as the decoder of sigrok. So the judge adds the lines of data here, with the CRC16 of Python's
`binascii` (the polynomial 0x1021 that starts at 0, section 4.5 of the standard)."""
import sys
from binascii import crc_hqx
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "sdcard_sd")]

from bench import Chip                                                                      # noqa: E402
from common import delay                                                                    # noqa: E402
from devices.sdcard_sd import device as dev                                                 # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from sdcard_sd import SdCard, SdHost, add, add_card                                         # noqa: E402
from traffic import CID, HELD, RCA, WHERE, WRITTEN                                          # noqa: E402

CLK, CMD, DAT = "uio5", "uio4", ("uio0", "uio1", "uio2", "uio3")
WIRES = {CLK: 0, CMD: 1, **{name: 2 + k for k, name in enumerate(DAT)}}
ACCEPTED, REFUSED = "00101", "01011"                # CRC status: start, three bits, end


def lanes(data, width):
    """The rows of a block on the lines DAT0.. : start, data, CRC of each line, end. With four lines DAT3 has the highest bit."""
    bits = "".join(f"{byte:08b}" for byte in data)
    each = [bits[width - 1 - k::width] for k in range(width)]
    each = [line + f"{crc_hqx(int(line, 2).to_bytes(len(line) // 8, 'big'), 0):016b}" for line in each]
    return [(0,) * width, *(tuple(map(int, row)) for row in zip(*each)), (1,) * width]


def unpack(rows, width):
    """The bytes of a block that came, or None if its CRC or its end is wrong."""
    size = (len(rows) - 18) * width // 8
    bits = "".join(str(bit) for row in rows[1:-17] for bit in reversed(row))
    data = int(bits, 2).to_bytes(size, "big")
    return data if rows == lanes(data, width) else None


class Registers(dev.SDHC):
    """The card of the device, that also knows CMD17 and CMD24 and the width of the bus."""
    width = 1

    def __call__(self, index, arg):
        app, state = self.app, self.state
        if index in (17, 24) and state == 4:
            self.app = False
            return 0x900
        status = super().__call__(index, arg)
        if app and index == 6 and status is not None:
            self.width = 4 if arg & 3 == 2 else 1
        return status


class DataCard(dev.Card):
    """A card with blocks. Its data move like its answers: after the falling edge."""

    def __init__(self, clk, cmd, dat, reply, spoil=False):
        super().__init__(clk, cmd, reply, gap=2, delay_ns=14)
        self.dat, self.blocks, self.spoil, self.refused = dat, {}, spoil, 0

    async def send(self, frame, gap):
        await super().send(frame, gap)
        index, arg = self.commands[-1]
        if index == 17:
            rows = lanes(self.blocks[arg], self.reply.width)
            if self.spoil:                          # one bit wrong, with its CRC right
                data = bytearray(self.blocks[arg])
                data[100] ^= 4
                rows = lanes(data, self.reply.width)
            await self.give([(None,) * 4] * 3 + rows)
        elif index == 24:
            await self.take(arg)

    async def give(self, rows):
        for row in rows:
            for pin, bit in zip(self.dat, row):
                pin.release() if bit is None else pin.drive(bit)
            await self.clk.falling()
            await delay(self.delay_ns)
        for pin in self.dat:
            pin.release()

    async def take(self, block):
        pins = self.dat[:self.reply.width]
        rows = []
        while len(rows) < 4096 // len(pins) + 18:
            await self.clk.rising()
            row = tuple(pin.read() for pin in pins)
            if rows or not all(row):
                rows.append(row)
        data = unpack(rows, len(pins))
        self.blocks[block] = data
        self.refused += data is None
        await self.clk.falling()
        await delay(self.delay_ns)
        await self.give([(None,)] * 2 + [(int(bit),) for bit in (ACCEPTED if data else REFUSED)] + [(0,)] * 40)


async def host_role(dut, width, spoil=False):
    """From power-up to one block written and one read, at 395 kHz and then at 7.5 MHz."""
    board = Board()
    add(board)
    async with Chip(dut, WIRES) as chip:
        cmd = chip.wire(CMD, 0)
        dat = [chip.wire(name, 0) for name in DAT]
        card = DataCard(chip.wire(CLK), cmd, dat, Registers(rca=RCA, cid=CID), spoil)
        card.blocks[WHERE[1]] = HELD
        checker = dev.Checker(chip.wire(CLK), chip.wire(CMD), chip.report, mode="ident", power_up=True,
                              driven=lambda: int(chip.wire(CMD).used.value))
        await chip.load(board)
        chip.spawn(card.run())
        chip.spawn(checker.run())
        host = await chip.host(SdHost)

        def start(link):
            host.link = link
            clock = host.clock

            def faster(div):
                checker.mode = "ident" if div > 8 else "default"
                clock(div)
            host.clock = faster
            return host.start(width=width)

        def blocks(link):
            host.link = link
            host.write_block(WHERE[0], WRITTEN)
            return host.read_block(WHERE[1])
        found = await chip.host(start)
        read = await chip.host(blocks)
        await delay(5_000)
        assert (found.cid >> 8, found.rca, found.csd >> 8) == (CID, RCA, card.reply.csd), found      # without the CRC
        assert card.blocks[WHERE[0]] == WRITTEN and not card.refused and not card.rejected
        assert card.reply.width == width
        checker.finish()
        chip.report.clean()
        return read


@cocotb.test()
async def host_4(dut):
    assert await host_role(dut, 4) == HELD


@cocotb.test()
async def host_1(dut):
    assert await host_role(dut, 1) == HELD


@cocotb.test()
async def host_wrong_bit(dut):
    """One bit of the block is wrong, with its CRC right, and the comparison notices."""
    assert await host_role(dut, 4, spoil=True) != HELD


class DataHost(dev.Host):
    """The host of the device, that also looks at DAT0 at every rising edge and sends and takes blocks there."""

    def __init__(self, clk, cmd, dat, **more):
        super().__init__(clk, cmd, **more)
        self.dat, self.seen = dat, []
        dat.release()

    async def tick(self):
        await self.time.wait(self.half)
        self.clk.drive(1)
        bit = self.cmd.read()
        self.seen.append(self.dat.read())
        await self.time.wait(self.half)
        self.clk.drive(0)
        return bit

    async def read(self, block):
        status = await self.command(17, block)
        start = len(self.seen)                      # the card of this project waits for its computer, so nothing came before
        while len(self.seen) == start or all(self.seen[start:]):
            await self.tick()
            assert len(self.seen) < start + 200_000, "no block"
        first = self.seen.index(0, start)
        await self.idle(4096 + 18 + 8)
        return status, unpack([(bit,) for bit in self.seen[first:first + 4114]], 1)

    async def write(self, block, data):
        status = await self.command(24, block)
        for bit, in lanes(data, 1):
            self.dat.drive(bit)
            await self.tick()
        self.dat.release()
        end = len(self.seen)
        await self.idle(8)
        answer = "".join(map(str, self.seen[end:]))
        busy = 0
        while not self.seen[-1]:
            await self.tick()
            busy += 1
            assert busy < 200_000, "busy for ever"
        await self.idle(8)
        return status, answer, busy


async def card_role(dut, hz):
    """The chip is the card: identification at 400 kHz, and blocks at `hz` in 1 line."""
    board = Board()
    add_card(board, cid=CID, rca=RCA)
    async with Chip(dut, WIRES) as chip:
        host = DataHost(chip.wire(CLK, 0), chip.wire(CMD, 0), chip.wire(DAT[0], 0), hz=400_000)
        checker = dev.Checker(chip.wire(CLK), chip.wire(CMD), chip.report, mode="ident", power_up=True,
                              driven=lambda: int(chip.wire(CMD).used.value))
        await chip.load(board)
        chip.spawn(checker.run())
        found = {}

        async def computer():
            def once(link):
                if "card" not in found:
                    found["card"] = SdCard(link)
                    found["card"].blocks[WHERE[1]] = HELD
                found["card"].link = link
                found["card"].serve()
            while True:
                await chip.host(once)
                await delay(2_000)
        chip.spawn(computer())
        address = RCA << 16
        await host.idle(80)
        assert await host.command(0) is None
        assert await host.command(8, 0x1AA) == 0x1AA
        for _ in range(10):
            assert await host.command(55) == 0x120
            if await host.command(41, 0x40FF8000) >> 31:
                break
        assert await host.command(2) == CID
        assert await host.command(3) == address | 0x500
        csd = await host.command(9, address)
        assert await host.command(7, address) == 0x700
        host.half = 5e8 / hz
        checker.mode = "default"
        assert await host.command(16, 512) == 0x900
        size = 512                                  # the CSD of the chip is of version 1: addresses are bytes
        assert csd >> 118 == 0
        status, answer, busy = await host.write(size * WHERE[0], WRITTEN)
        assert (status, answer[:7]) == (0x900, "11" + ACCEPTED), (hex(status), answer, busy)
        status, data = await host.read(size * WHERE[1])
        assert status == 0x900 and data == HELD
        assert found["card"].blocks[WHERE[0]] == WRITTEN
        checker.finish()
        return chip.report


@cocotb.test()
async def card_2_5_mhz(dut):
    """Every rule but one is kept. The outputs of the chip move 33 to 50 ns after the falling edge: 50 ns are allowed in the
    identification, and 14 ns later."""
    report = await card_role(dut, 2_500_000)
    late = [float(v.text.split(" at ")[1].split(" ns")[0]) for v in report.violations if v.rule == "OUT-V"]
    print(f"OUT-V: {len(late)} times, {min(late)} to {max(late)} ns after the falling edge", flush=True)
    report.expect("OUT-V")
    assert max(late) <= 50.1
