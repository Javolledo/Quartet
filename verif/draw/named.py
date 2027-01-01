"""Draw real protocols from a list that was published before the draw.

    python3 verif/draw/named.py SEED [COUNT]
    python3 verif/draw/named.py SEED NAME [BYTES]       # the bytes that the judge sends with that protocol, 32 if not said

SEED is the `randomness` of the drand round that README.md names. The same seed gives the same list on any computer.
"""

import hashlib
import sys

# The decoders of sigrok that read the wires themselves, except the ones of the table of README.md. In the order of the alphabet.
POOL = ("ac97 aud avr_pdi caliper cec cjtag dali dcf77 dsi em4100 em4305 flexray ir_rc5 ir_rc6 ir_sirc maple_bus mdio microwire pjdl qi "
        "rc_encode rgb_led_ws281x sae_j1850_vpw sda2506 sdcard_sd sdq sle44xx st7735 swim t55xx tdm_audio tlc5620 usb_power_delivery wiegand "
        "xy2-100").split()


def draw(seed, count=8):
    """The names with the smallest SHA-256 of seed and name: no order of the list and no remainder can favour one."""
    return sorted(POOL, key=lambda name: hashlib.sha256(f"{seed} {name}".encode()).digest())[:count]


def payload(seed, name, count=32):
    """Bytes for the judge: SHA-256 of seed and name, and more blocks with a number behind. Fields take their bits from here, in order."""
    blocks = [f"{seed} {name}"] + [f"{seed} {name} {k}" for k in range(1, count // 32 + 1)]
    return b"".join(hashlib.sha256(block.encode()).digest() for block in blocks)[:count]


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3, 4):
        sys.exit(__doc__)
    if len(sys.argv) > 2 and sys.argv[2] in POOL:
        sys.exit(print(payload(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) == 4 else 32).hex()))
    print("\n".join(draw(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 8)))
