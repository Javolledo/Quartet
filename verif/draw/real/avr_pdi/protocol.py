"""The programs of examples/avr_pdi meet the device and the programmer of verif/devices/avr_pdi."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "avr_pdi")]

from avr_pdi import Pdi, PdiDevice, add                                                     # noqa: E402
from bench import Chip                                                                      # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.avr_pdi.device import Checker, Programmer, Target                              # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from traffic import BASE, HELD, KEY, WRITTEN                                                # noqa: E402

CLK, DATA = "uio0", "uio1"


def little(word):
    return int.from_bytes(word, "little")


async def programmer(dut, spoil=False):
    """The chip gives the key, writes four words and reads three."""
    board = Board()
    add(board, role="programmer", div=8)                # 7.5 MHz
    async with Chip(dut, {CLK: 0, DATA: 1}) as chip:
        memory = {address + k: byte for address, word in HELD for k, byte in enumerate(word)}
        if spoil:
            memory[HELD[1][0]] ^= 0x10
        target = Target([chip.wire(CLK), chip.wire(DATA, 0)], memory=memory, enable=True)
        checker = Checker([chip.wire(CLK), chip.wire(DATA)], chip.report, enable=True)
        chip.spawn(target.run())
        chip.spawn(checker.run())
        await chip.load(board)

        def talk(link):
            pdi = Pdi(link, div=8)
            pdi.enable()
            pdi.key()
            for address, word in WRITTEN:
                pdi.sts(address, little(word), size=4)
            read = [pdi.lds(address, size=4) for address, _ in HELD]
            pdi.flush()
            return read
        read = await chip.host(talk)
        await delay(5_000)
        assert all(bytes(memory[address + k] for k in range(4)) == word for address, word in WRITTEN)
        checker.finish()
        chip.report.clean()
        return read


@cocotb.test()
async def chip_programmer(dut):
    assert await programmer(dut) == [little(word) for _, word in HELD]


@cocotb.test()
async def programmer_wrong_bit(dut):
    """One bit of the memory is wrong, and the comparison notices."""
    assert await programmer(dut, spoil=True) != [little(word) for _, word in HELD]


@cocotb.test()
async def chip_device(dut):
    """The chip is the device. It opens its memory with the key. PDI_CLK of 4 MHz, 100 ppm fast, with jitter."""
    board = Board()
    memory = bytearray(256)
    for address, word in HELD:
        memory[address - BASE:address - BASE + 4] = word
    add(board, role="device", memory=bytes(memory), base=BASE, pins=(CLK, DATA))
    async with Chip(dut, {CLK: 0, DATA: 1}) as chip:
        host = Programmer([chip.wire(CLK, 0), chip.wire(DATA, 0)], Timebase(ppm=100, jitter_ns=2), hz=4_000_000)
        host.clk.drive(1)
        host.data.drive(0)                              # the clock has to start soon after DATA rises
        checker = Checker([chip.wire(CLK), chip.wire(DATA)], chip.report, enable=True)
        chip.spawn(checker.run())
        await chip.load(board)
        sent = [b"\xe0" + KEY] + [b"\x4f" + address.to_bytes(4, "little") + word for address, word in WRITTEN]
        await host.enable()
        for request in sent:
            await host.transfer(request)
        read = []
        for address, _ in HELD:
            sent.append(b"\x0f" + address.to_bytes(4, "little"))
            read.append(await host.transfer(sent[-1], 4))
        for _ in range(4):
            await host.cycle(1)

        def look(link):
            device = PdiDevice(link)
            device.tail = 0                             # everything since the load
            return device.received(), [device.read(address - BASE, 4) for address, _ in WRITTEN], device.counters()
        received, written, counters = await chip.host(look)
        assert read == [word for _, word in HELD]
        assert received == b"".join(sent)
        assert written == [word for _, word in WRITTEN]
        assert counters[0] == 0, counters
        checker.finish()
        chip.report.clean()
