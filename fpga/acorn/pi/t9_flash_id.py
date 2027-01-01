"""T9: the status of the flash of the card, and its identity, read by the chip at each rate. Negative control: with the
pads released nobody answers.

The status is the first order that the flash gets. If it says that a write goes on or is allowed, it is also the last:
the pads are released, and run.py starts no other test of the flash after a T9 that fails."""
import card_flash
from rig import Failed

LIMIT = 120
IDENTITY = bytes.fromhex("010219")
DIVS = (30, 8, 4, 3, 2)                         # 1, 3.75, 7.5, 10 and 15 MHz with the chip at 30 MHz
WIP, WEL = 1, 2                                 # of the status: a write goes on, writes are allowed


def rate_text(rig, div):
    return "%.2f MHz" % (rig.card.hz / div / 1e6)


def at_rest(rig, flash, when):
    status = flash.status()
    return rig.check(not status & (WIP | WEL), "the status says, %s: no write goes on, none is allowed" % when,
                     "0x%02X" % status)


def test(rig):
    flash = rig.card_flash()
    flash.rate(DIVS[0])
    if not at_rest(rig, flash, "before any other order"):
        rig.card.flash(False)
        raise Failed("the flash is not at rest: its pads are released and it gets no other order")
    times = rig.size(20, 2)
    for div in DIVS:
        flash.rate(div)
        answers = [flash.identity() for _ in range(times)]
        good = answers.count(IDENTITY)
        rig.check(good == times, "%s: the identity is 01 02 19" % rate_text(rig, div),
                  "%d of %d, the last one %s" % (good, times, answers[-1].hex(" ")))
    rig.info("the first 8 bytes of the identity", flash.identity(8).hex(" "))
    at_rest(rig, flash, "at the end")
    rig.check(not rig.card.status()["flash_closed"], "the guard is open: no wrong order so far")
    rig.card.flash(False)
    answer = flash.identity()
    rig.control(answer != IDENTITY, "with the pads released the identity does not come", answer.hex(" "))
