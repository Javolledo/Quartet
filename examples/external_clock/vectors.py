"""What is on the wires in the tests that sigrok judges (sigrok_cases.py). The chip has to have received the same list."""
import random

_rng = random.Random(25)

# I2S, slots of 32 bits. The chip needs the first frame to find its place, and takes the others. One of zeros comes after them,
# because sigrok gives a word when the next one begins
I2S_CLOCKS = {"even": (25e6, .5, 0), "45": (23.1e6, .45, 1), "35": (17.9e6, .35, 1)}        # Hz, high part, jitter in ns
I2S_FRAMES = [(0x80000001, 0x7FFFFFFE), (0, 0xFFFFFFFF), (0x55555555, 0xAAAAAAAA)]
I2S_FRAMES += [(_rng.getrandbits(32), _rng.getrandbits(32)) for _ in range(30)]

# SPI: the controller sends these transfers, and the device answers with the byte before, or FIRST
SPI_CLOCKS = {"mode0": (25e6, 0, .5, 0), "mode3": (25e6, 3, .5, 0), "45": (23.1e6, 0, .45, 1), "35": (17.9e6, 3, .35, 1)}
SPI_MOSI = [[0xA5], [0x01, 0x80], [0xFF, 0x00, 0xFF]] + [[_rng.randrange(256) for _ in range(n)] for n in (4, 5, 64, 1, 7, 100, 9)]
FIRST = 0x96
SPI_MISO = [[FIRST, *sent[:-1]] for sent in SPI_MOSI]

# SPI stream: transfers of these sizes, in words
STREAM = [_rng.getrandbits(16) for _ in range(12)]
STREAM_SIZES = (1, 12, 3, 20)
