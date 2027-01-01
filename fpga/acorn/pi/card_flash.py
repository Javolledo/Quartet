"""The chip as the SPI controller of the configuration flash of the card, an S25FL256S. It only reads.

    board = Board()
    card_flash.add(board, hz=card.hz)           # cluster 0, thread 0, line unit 0
    board.plan().apply(card.link)
    card.flash(True)                            # the guard of the FPGA drives the pads, and uio4-6 and ui7 are the flash
    flash = card_flash.CardFlash(card.link, hz=card.hz)
    flash.identity(), flash.status(), flash.read(0x400000, 4096)

The program is examples/spi with other pins and another moment of the sample (flash_late.v), in words of 16 bits:
with 8 bits its loop is too long for the fastest rate. There is no order here that writes, and if there were one,
flash_guard.sv would stop it and close until the next load."""
from pathlib import Path

import spi
from quartet.asm import assemble_file

HERE = Path(__file__).resolve().parent
PINS = {"cs": "uio4", "sck": "uio5", "mosi": "uio6", "miso": "ui7"}     # as acorn_pkg.sv connects them
IDENTITY, STATUS, READ = 0x9F, 0x05, 0x03
SIZE = 1 << 24                                  # what three bytes of address reach: the first half
WIDTH = 16
# From the falling edge of SCK at the guard until its bit of MISO is at the first flip-flop of the chip, at most: the 25 of
# PLAN.md, "Speeds", and 2.4 of the traces of the card (timing.xdc), and some more.
BACK_NS = 28
RATES_MHZ = (1, 3.75, 7.5, 10, 15, 20, 30)      # of SCK, where the clock of the chip gives them. Order 03 goes up to 50


def back_ns(hz, div, late):
    """Time between the falling edge of SCK at the guard and the sample of its bit: see flash_late.v."""
    return (div - 2 + late) * 1e9 / hz


def late_for(hz, div):
    """How late the sample has to be at 1/div of the clock: 1, or 2 where 1 comes before the data."""
    for late in (1, 2):
        if back_ns(hz, div, late) >= BACK_NS:
            return late
    raise ValueError("SCK at 1/%d of %d Hz: the data comes back after the last sample" % (div, hz))


def rates(hz):
    """(div, late) for each of RATES_MHZ that this clock can give, the slowest first. The line unit needs 2 clocks a bit."""
    divs = [hz / (mhz * 1e6) for mhz in RATES_MHZ]
    return tuple((int(div), late_for(hz, int(div))) for div in divs if div >= 2 and div == int(div))


def add(board, *, hz, cluster=0, thread=0, group=0):
    """The program for the chip, whose clock is hz. It begins with the slowest rate."""
    from quartet import isa
    div, late = rates(hz)[0]
    spi._rate(div, None)
    unit = thread // 2
    program = assemble_file(HERE.parents[2] / "examples/spi/spi.s", pins={"CS": PINS["cs"]})
    board.thread(thread, program, data={0: 0, 4: div, 5: div // 2}, group=group, cluster=cluster)
    board.line_unit(unit, group=group, cluster=cluster, fabric=HERE / "flash_late.v", ctrl=spi._ctrl_word(WIDTH, False),
                    txc=spi._txc_word(WIDTH, late), div=div, mid=div // 2,
                    psel=0xFFF0 | isa.READ_PINS.index(PINS["miso"]))
    board.pin(PINS["cs"], group=group, cluster=cluster, idle=1)
    board.pin(PINS["sck"], group=group, cluster=cluster, line=(unit, 0), enable="always", idle=0)
    board.pin(PINS["mosi"], group=group, cluster=cluster, line=(unit, 1), enable="always", idle=0)


class CardFlash:
    def __init__(self, link, *, hz, cluster=0, thread=0):
        self.hz = hz
        self.div, self.late = rates(hz)[0]
        self.spi = spi.Spi(link, cluster=cluster, thread=thread, mode=0, width=WIDTH)

    def rate(self, div, late=None):
        """SCK is the clock of the chip / div, from 2 on. late: 0 to 2, see flash_late.v. Without it, what this clock needs."""
        self.div, self.late = div, late_for(self.hz, div) if late is None else late

    def rate_text(self):
        """For the log: what was chosen, and why it is right."""
        return "%.2f MHz (DIV %d, late %d: sample after %.1f ns)" % (
            self.hz / self.div / 1e6, self.div, self.late, back_ns(self.hz, self.div, self.late))

    def transfer(self, data):
        """One selection: an even number of bytes out, and those that came back."""
        words = [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)]
        # The field of the mode carries the moment of the sample: flash_late.v knows only mode 0.
        back = self.spi.transfer(words, mode=self.late, div=self.div)
        return b"".join(word.to_bytes(2, "big") for word in back)

    def identity(self, count=3):
        return self.transfer(bytes([IDENTITY]) + bytes(count + 1 - count % 2))[1:1 + count]

    def status(self):
        return self.transfer(bytes([STATUS, 0]))[1]

    def read(self, address, count):
        """count bytes from address, in one selection. The clock stops while the computer takes each 496 bytes."""
        if address < 0 or count < 1 or address + count > SIZE:
            raise ValueError("%d bytes from 0x%X: the order reads below 0x%X" % (count, address, SIZE))
        return self.transfer(bytes([READ]) + address.to_bytes(3, "big") + bytes(count + count % 2))[4:4 + count]
