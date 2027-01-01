"""What goes in each direction, from the 32 bytes of the draw: three pairs of positions, two pairs of commands, and a status for
each frame."""
from drawn import Fields

bits = Fields("xy2-100")
FRAMES = [tuple(("position", bits.take(16)) for _ in "xy") for _ in range(3)]
FRAMES += [tuple(("command", (bits.take(8), bits.take(8))) for _ in "xy") for _ in range(2)]
BACK = [bits.take(16) for _ in FRAMES]
