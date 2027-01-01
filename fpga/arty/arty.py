"""The chip on the Arty A7-35T, from a computer with its USB cable: acorn.Card with the pins of the Ethernet PHY.

    with arty.open_board() as card:
        card.connect_phy()                      # uio0 is MDC and uio1 MDIO, as examples/mdio has them
        card.phy_reset()
        card.link, card.hz, card.pins           # as on the Acorn

The only tool is OpenOCD with the FT2232H of the board. It takes the first of its two channels from the serial driver of
Linux, which does not come back by itself: run.py gives it back at the end. No root is needed.

Runs in CPython 3.11."""
import contextlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acorn"))

import acorn  # noqa: E402 - the path above

IDCODE = 0x0362D093                             # XC7A35T, without the version nibble
TCK_KHZ = 1000                                  # top.sv follows up to 1.25 MHz at 25 MHz
ADAPTER = ("bindto 127.0.0.1", "adapter driver ftdi", "ftdi vid_pid 0x0403 0x6010", "ftdi channel 0",
           "ftdi layout_init 0x0088 0x008b", "reset_config none", "adapter speed %d" % TCK_KHZ)
WIRES = {"MDC": "J2", "MDIO": "K2"}             # wires 0 and 1 of wire_matrix.sv, with the names of the Acorn
# The bits that are about the flash on the Acorn
STATUS = {"flash_on": "phy_held", "flash_ready": "phy_runs", "flash_closed": "address_strap_ok",
          "flash_started": "mode_straps_ok"}
CFG_OUT, CFG_IN, JPROGRAM, IDCODE_IR, BYPASS = 0x04, 0x05, 0x0B, 0x09, 0x3F
STAT_DONE = 14                                  # bit of the STAT register, UG470


class Card(acorn.Card):
    def status(self):
        status = super().status()
        status.update({name: status[old] for old, name in STATUS.items()})
        return status

    def connect_phy(self):
        self.wire(WIRES["MDC"], "uio0")
        self.wire(WIRES["MDIO"], "uio1")

    def release_phy(self):
        self.wire(WIRES["MDC"], None)
        self.wire(WIRES["MDIO"], None)

    def phy_hold(self, held):
        self._set(acorn.C_FLASH, 1, int(held))

    def phy_reset(self):
        """A pulse on RESET_N, of 20 us at least. The PHY answers 3 us after it."""
        self.phy_hold(True)
        self.phy_hold(False)


def reverse(word):
    return int("{:032b}".format(word)[::-1], 2)


def fpga_status(scan):
    """(IDCODE, STAT) of the FPGA, whatever design it has. The configuration logic takes words of 32 bits, MSB first."""
    identity = scan(IDCODE_IR, 0, 32)
    words = (0xFFFFFFFF, 0xAA995566, 0x20000000, 0x2800E001, 0x20000000, 0x20000000)        # one word of STAT
    scan(CFG_IN, sum(reverse(word) << 32 * i for i, word in enumerate(words)), 32 * len(words))
    status = reverse(scan(CFG_OUT, 0, 32))
    words = (0x30008001, 0x0000000D, 0x20000000, 0x20000000)                                # DESYNC
    scan(CFG_IN, sum(reverse(word) << 32 * i for i, word in enumerate(words)), 32 * len(words))
    scan(BYPASS, 0, 1)
    return identity, status


def boot_from_flash(ocd, wait=10.0, sleep=time.sleep):
    """JPROGRAM: the FPGA forgets its design and loads the one of the flash of the board, as at power-up. It writes nothing.
    Returns (IDCODE, STAT). Nobody asks during `wait` seconds, because a question could disturb the load: 17.5 Mbit at the
    slowest usual 3 MHz are 6 s. If DONE is 0 then, it waits as long again."""
    ocd.command("irscan xc7.tap 0x%x" % JPROGRAM)
    ocd.command("irscan xc7.tap 0x%x" % BYPASS)
    ocd.ir = None
    for _ in range(2):
        sleep(wait)
        identity, status = fpga_status(ocd.scan)
        if status >> STAT_DONE & 1:
            break
    return identity, status


def open_ocd():
    """Its own process group: Ctrl-C must not kill OpenOCD before the PHY is put back."""
    return acorn.OpenOcd(command=("openocd",), adapter=list(ADAPTER), group=0, idcode=IDCODE)


@contextlib.contextmanager
def open_board():
    ocd = open_ocd()
    try:
        card = Card(ocd.scan)
        card.status()                           # fails if the bitstream is not there
        yield card
    finally:
        ocd.close()
