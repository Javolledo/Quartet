"""T10: blocks of the flash of the card at each rate, twice each, against the reading of another tool. Negative control:
the sample of examples/spi, one clock earlier, reads wrong data at the fastest rate."""
import hashlib
import random

import card_flash
from t9_flash_id import DIVS, rate_text

LIMIT = 300
BLOCK = 4096
GOLDEN, OPERATIONAL = (0, 2_051_024), (0x400000, 2_281_320)     # address and length of the two images of the card


def addresses():
    """The start of each image, and four places of seed 9001 inside of them: what is after them is blank."""
    rng = random.Random(9001)
    inside = [start + rng.randrange(length - BLOCK) for start, length in (GOLDEN, OPERATIONAL) * 2]
    return [GOLDEN[0], OPERATIONAL[0], *inside]


def short(data):
    return hashlib.sha256(data).hexdigest()


def test(rig):
    flash = rig.card_flash()
    size = rig.size(BLOCK, 64)
    for address in addresses():
        want = rig.reference[address:address + size]
        rig.check(len(want) == size and len(set(want)) > 8,
                  "0x%06X: the other tool has read this block, and it is not blank" % address, short(want))
        for div in DIVS:
            flash.rate(div)
            reads = [flash.read(address, size) for _ in range(2)]
            rig.check(reads == [want, want], "0x%06X at %s: both reads equal that one" % (address, rate_text(rig, div)),
                      " ".join(short(data) for data in reads))
    want = rig.reference[:size]
    flash.rate(DIVS[-1], late=2)
    later = flash.read(0, size)
    rig.info("with the sample one clock later still, at the fastest rate, block 0 is", "right" if later == want else "wrong")
    flash.rate(DIVS[-1], late=0)
    data = flash.read(0, size)
    rig.control(data != want, "the sample of examples/spi at the fastest rate reads other data",
                "%d of %d bytes wrong" % (sum(a != b for a, b in zip(data, want)), size))
    status = rig.card.status()
    rig.check(not status["flash_closed"], "the guard is open: no wrong order so far")
