"""A password, three words to write and three to read, with their addresses, from the 32 bytes of the draw. Addresses 5 to 12:
words of the user, without a meaning for the tag."""
from drawn import Fields

bits = Fields("em4305")


def word():
    return int.from_bytes(bytes(bits.take(8) for _ in range(4)), "little")


PASSWORD = word()
WRITTEN, HELD = {}, {}
for where in (WRITTEN, HELD):
    while len(where) < 3:
        address = 5 + bits.take(3)
        if address not in WRITTEN and address not in HELD:
            where[address] = word()
