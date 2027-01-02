"""The chip on the Arty A7-35T, from a computer with its USB cable: acorn.Card with the pins of the Ethernet PHY.

    with arty.open_board() as card:
        card.connect_phy()                      # uio0 is MDC and uio1 MDIO, as examples/mdio has them
        card.phy_reset()
        card.link, card.hz, card.pins           # as on the Acorn

The only tool is OpenOCD with the FT2232H of the board. It takes the first of its two channels from the serial driver of
Linux, which does not come back by itself: run.py gives it back at the end. No root is needed.

Runs in CPython 3.11."""
import contextlib
import os
import subprocess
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


class Ocd(acorn.OpenOcd):
    """OpenOCD with the USB of the Arty, which never keeps us waiting for long. It is a child of this program and runs as the same
    user, so a hanging one is ended by its process number."""

    TIMEOUT = 10                                    # seconds until it answers for the first time
    COMMAND = 30                                    # for each answer after that
    LEAVE = 5                                       # to end by itself, and again after the signal
    OPEN = 2 * 10 + 10                              # the most that a start can take: the port, an answer, the end
    CLOSE = 3 * LEAVE

    def __init__(self, **options):
        """Its own process group: Ctrl-C must not kill OpenOCD before the PHY is put back."""
        self.hangs = self.ready = False
        super().__init__(**{"command": ("openocd",), "adapter": list(ADAPTER), "group": 0, "idcode": IDCODE, **options})
        self.socket.settimeout(self.COMMAND)
        self.ready = True

    def _open_log(self):
        try:
            return super()._open_log()
        except OSError:                             # a full disk must not stop the end of a run
            return open(os.devnull, "wb")

    def command(self, text):
        """After one answer that does not come, nothing waits again."""
        if self.hangs:
            raise RuntimeError("openocd does not answer any more")
        try:
            return super().command(text)
        except TimeoutError:
            if not self.ready:                      # _connect() knows what to do
                raise
            self.hangs = True
            raise RuntimeError("openocd gave no answer in %d s" % self.socket.gettimeout()) from None

    def instruction(self, ir):
        """An IR scan alone. OpenOCD says nothing if it went well."""
        self.ir = None
        answer = self.command("irscan xc7.tap 0x%x" % ir)
        if answer:
            raise RuntimeError("irscan 0x%x: %s" % (ir, answer))

    def close(self):
        with contextlib.suppress(OSError, RuntimeError):
            self.socket.settimeout(self.LEAVE)
            self.command("shutdown")
        self.socket.close()
        try:
            self.process.wait(timeout=self.LEAVE)
        except subprocess.TimeoutExpired:
            self.process.kill()                     # this child, by its number
            self.process.wait(timeout=self.LEAVE)
        finally:
            self.log.close()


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


def is_ours(scan):
    """Whether the design in the FPGA is the one of top.sv. The scan writes nothing: bit 167 is 0."""
    return scan(acorn.USER2, 0, acorn.REG_W) & 0xFFFF == acorn.MAGIC


def jprogram(ocd):
    """The FPGA forgets its design and loads the one of the flash of the board, as at power-up. It writes nothing."""
    ocd.instruction(JPROGRAM)
    ocd.instruction(BYPASS)


def after_boot(scan, wait=10.0, sleep=time.sleep):
    """(IDCODE, STAT, whether our design is still there) after jprogram(). Nobody asks during `wait` seconds, because a question
    could disturb the load: 17.5 Mbit at the slowest usual 3 MHz are 6 s. If DONE is 0 then, it waits as long again."""
    for _ in range(2):
        sleep(wait)
        identity, status = fpga_status(scan)
        if status >> STAT_DONE & 1:
            break
    return identity, status, is_ours(scan)


@contextlib.contextmanager
def open_board():
    ocd = Ocd()
    try:
        card = Card(ocd.scan, ocd.scans)
        card.status()                           # fails if the bitstream is not there
        yield card
    finally:
        ocd.close()
