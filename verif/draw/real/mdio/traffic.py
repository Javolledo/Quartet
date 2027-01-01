"""What the two ends say to each other, from the bytes of the draw: first 32 bytes for clause 22, and 32 more for clause 45."""
from drawn import Fields

bits = Fields("mdio", 64)
PHY = bits.take(5)
C22 = [(op, bits.take(5), bits.take(16)) for op in ("write", "read") * 5]
bits.take(len(bits.bits) - 256)
PORT, DEVICE = bits.take(5), bits.take(5)
C45 = [(op, (DEVICE, bits.take(7)), bits.take(16)) for op in ("write", "read") * 5]
