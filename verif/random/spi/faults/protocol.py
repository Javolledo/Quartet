"""The smallest case of each fault that the random sessions of the SPI controller found. A test here fails while its
fault is there.

    COCOTB_TEST_FILTER=start_hides_a_cut_select .venv/bin/python -B verif/bench/run.py verif/random/spi/faults
"""
import sys
from pathlib import Path

import cocotb

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "examples/spi"))
import spi as lib                                   # noqa: E402
from bench import Chip                              # noqa: E402
from common import Timebase, delay                  # noqa: E402
from devices.spi import device                      # noqa: E402
from quartet import isa                             # noqa: E402
from quartet.board import Board                     # noqa: E402

PINS = {"cs": "uio0", "sck": "uio1", "mosi": "uio2", "miso": "ui3"}
RUN = isa.sys_address("RUN")


class TwoPrograms:
    """The link of the host with a second program of the same host on it. That one starts the thread again, and its
    word goes over the link right after the driver has looked whether the thread was started."""

    def __init__(self, link, flags):
        self.link, self.flags, self.armed = link, flags, False

    def read_word(self, cluster, address):
        value = self.link.read_word(cluster, address)
        if self.armed and address == self.flags:
            self.armed = False
            self.link.write(cluster, RUN, [1])
        return value

    def __getattr__(self, name):
        return getattr(self.link, name)


@cocotb.test()
async def start_hides_a_cut_select(dut):
    """Two calls for one select: a command with hold_cs, then its data. Between them the host stops the thread, and
    starts it while the second call runs. The README says that CS goes high at the start. So the device gets the data
    as a new select, which is a new command for it, and the host must be told: the driver has an SpiError for this."""
    async with Chip(dut, {name: number for number, name in enumerate(PINS.values())}) as chip:
        chip.pull(PINS["cs"])
        chip.pull(PINS["miso"])
        pins = [chip.wire(name, 0) for name in PINS.values()]
        target = device.Target(pins, Timebase(), device.Format(mode=0, width=8))
        chip.spawn(target.run())
        falls = []

        async def count():
            while True:
                await pins[0].falling()
                falls.append(1)
        chip.spawn(count())
        board = Board()
        lib.add(board, pins=PINS)
        await chip.load(board)

        def host(link):
            spi = lib.Spi(TwoPrograms(link, isa.data_address(0, 0) + 3))
            spi.transfer([0x02, 0x00, 0x10, 0xF0], hold_cs=True)       # page program at 0x0010F0, and CS stays low
            link.write(0, RUN, [0])
            spi.link.armed = True
            try:
                spi.transfer([0xC7, 0x60])                              # the data. Alone they are a command: erase all
            except lib.SpiError as error:
                return str(error)
        told = await chip.host(host)
        await delay(2_000)
        assert told or len(falls) == 1, (
            f"the device was selected {len(falls)} times and got {target.transactions}, and the host was told nothing")


class StopsBetweenBuffers:
    """The link of the host with a second program on it: it stops the thread and starts it again just before the driver
    gives the thread its second buffer of words."""

    def __init__(self, link, page):
        self.link, self.page, self.headers = link, page, 0

    def write(self, cluster, address, data):
        if address == self.page:
            self.headers += 1
            if self.headers == 2:
                self.link.write(cluster, RUN, [0])
                self.link.write(cluster, RUN, [1])
        return self.link.write(cluster, address, data)

    def __getattr__(self, name):
        return getattr(self.link, name)


@cocotb.test()
async def start_hides_a_cut_call(dut):
    """One call with more words than a buffer of the thread holds, 248: the driver gives them in parts and CS stays low.
    Between two parts the host stops the thread and starts it. CS goes high, the rest of the words is a new select for
    the device, and the host must be told."""
    async with Chip(dut, {name: number for number, name in enumerate(PINS.values())}) as chip:
        chip.pull(PINS["cs"])
        chip.pull(PINS["miso"])
        pins = [chip.wire(name, 0) for name in PINS.values()]
        target = device.Target(pins, Timebase(), device.Format(mode=0, width=8))
        chip.spawn(target.run())
        board = Board()
        lib.add(board, pins=PINS)
        await chip.load(board)

        def host(link):
            spi = lib.Spi(StopsBetweenBuffers(link, isa.data_address(0, 0)))
            try:
                spi.transfer([number & 0xFF for number in range(300)])
            except lib.SpiError as error:
                return str(error)
        told = await chip.host(host)
        await delay(2_000)
        assert told or len(target.transactions) == 1, (
            f"the device got the 300 words in {len(target.transactions)} selects, of "
            f"{[len(words) for words in target.transactions]} words, and the host was told nothing")
