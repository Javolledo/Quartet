"""What the programmer and the device say to each other, from the 32 bytes of the draw: an address, four words of 32 bits to
write at it, and three that the device has behind them."""
from drawn import Fields

bits = Fields("avr_pdi")
BASE = bits.take(24) << 8
START = BASE + bits.take(8) % (256 - 28)                # all seven words in one window of 256 bytes
WORDS = [bytes(bits.take(8) for _ in range(4)) for _ in range(7)]
WRITTEN = [(START + 4 * k, word) for k, word in enumerate(WORDS[:4])]
HELD = [(START + 16 + 4 * k, word) for k, word in enumerate(WORDS[4:])]
KEY = bytes.fromhex("1289AB45CDD888FF")[::-1]           # XMEGA AU manual, 32.5.6.7: the lowest byte goes first
