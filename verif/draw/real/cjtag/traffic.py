"""Eight words of 32 bits from the draw. The register of the device holds the first one, and the controller sends the other seven:
each scan gives back the word before."""
from drawn import Fields

bits = Fields("cjtag")
WORDS = [int.from_bytes(bytes(bits.take(8) for _ in range(4)), "little") for _ in range(8)]
HELD, SENT = WORDS[0], WORDS[1:]
DATA = 2                                                # the instruction that selects the register, as in the device
