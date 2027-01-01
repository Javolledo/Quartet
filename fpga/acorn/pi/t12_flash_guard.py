"""T12: the guard stops an order that it does not know, and stays closed. The last test with the flash: only a new load
opens it. Negative control: order 05, sent in the same way, leaves it open.

The wrong order is 35, which reads the configuration register: if the guard failed, nothing would be written."""
from t9_flash_id import IDENTITY

LIMIT = 60
WRONG = b"\x35\x00\x00\x00"


def closed(rig):
    return rig.card.status()["flash_closed"]


def test(rig):
    flash = rig.card_flash()
    flash.transfer(b"\x05\x00\x00\x00")
    rig.control(not closed(rig) and flash.identity() == IDENTITY,
                "after order 05 the guard is open and the flash answers")
    flash.transfer(WRONG)
    rig.check(closed(rig), "order 35 closes the guard")
    answer = flash.identity()
    rig.check(answer != IDENTITY, "after it the identity does not come", answer.hex(" "))
    rig.unwind()
    flash = rig.card_flash()
    answer = flash.identity()
    rig.check(closed(rig) and answer != IDENTITY,
              "nor after a reset of the chip, a new load of its program and the pads off and on", answer.hex(" "))
