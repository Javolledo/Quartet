"""The registers of the card, the addresses and two blocks, from the bytes of the draw."""
from drawn import Fields

bits = Fields("sdcard_sd", 32 + 1024)
CID = bits.take(120)
RCA = bits.take(16)
WHERE = bits.take(15), bits.take(15)                # the block that is written and the one that is read
STATUS = bits.take(23)                              # of a command that no card has: see raw() in protocol.py
WRITTEN, HELD = bits.bytes[32:544], bits.bytes[544:]
