"""T11: the whole first image of the flash of the card, about 2 MB, at the fastest rate and at half of it, against the
reading of another tool. Negative control: with its first piece read from address 1 the SHA-256 is another one."""
import hashlib

from t10_flash_blocks import GOLDEN

LIMIT = 1500
PIECE = 1 << 16
# acorn-cle-215p-golden-sqrl_acorn_fallback.bin of the release vivado-bitstreams-acorn-pcie-20261001-ge568a408e7bd
PUBLISHED = "a508e0c421569fcc2501857211bc4e763c7d0df4eb51ab751945893a62be5806"


def digest(pieces):
    return hashlib.sha256(b"".join(pieces)).hexdigest()


def test(rig):
    flash = rig.card_flash()
    size = rig.size(GOLDEN[1], 1024)
    piece = min(PIECE, size // 2)
    want = hashlib.sha256(rig.reference[:size]).hexdigest()
    rig.info("the other tool has read what the makers of the card published", want == PUBLISHED)
    for div in (2, 4):                          # late follows from the clock: card_flash.late_for
        flash.rate(div)
        start = rig.pi.now()
        pieces = [flash.read(at, min(piece, size - at)) for at in range(0, size, piece)]
        seconds = rig.pi.now() - start
        got = digest(pieces)
        rig.check(got == want, "%d bytes at %s have the SHA-256 of the other tool" % (size, flash.rate_text()), got)
        rig.info("bytes per second, JTAG included", round(size / seconds))
    pieces[0] = flash.read(1, piece)
    rig.control(digest(pieces) != want, "the first piece from address 1 gives another SHA-256")
    rig.check(not rig.card.status()["flash_closed"], "the guard is open: no wrong order so far")
