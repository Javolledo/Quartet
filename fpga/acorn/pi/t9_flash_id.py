"""T9: the identity and the status of the flash of the card, read by the chip at each rate. Negative control: with the
pads released nobody answers."""
import card_flash

LIMIT = 120
IDENTITY = bytes.fromhex("010219")
DIVS = (30, 8, 4, 3, 2)                         # 1, 3.75, 7.5, 10 and 15 MHz with the chip at 30 MHz
WIP, WEL = 1, 2                                 # of the status: a write goes on, writes are allowed


def rate_text(rig, div):
    return "%.2f MHz" % (rig.card.hz / div / 1e6)


def test(rig):
    flash = rig.card_flash()
    times = rig.size(20, 2)
    for div in DIVS:
        flash.rate(div)
        answers = [flash.identity() for _ in range(times)]
        good = answers.count(IDENTITY)
        rig.check(good == times, "%s: the identity is 01 02 19" % rate_text(rig, div),
                  "%d of %d, the last one %s" % (good, times, answers[-1].hex(" ")))
    rig.info("the first 8 bytes of the identity", flash.identity(8).hex(" "))
    status = flash.status()
    rig.check(not status & (WIP | WEL), "the status says: no write goes on, none is allowed", "0x%02X" % status)
    rig.check(not rig.card.status()["flash_closed"], "the guard is open: no wrong order so far")
    rig.card.flash(False)
    answer = flash.identity()
    rig.control(answer != IDENTITY, "with the pads released the identity does not come", answer.hex(" "))
