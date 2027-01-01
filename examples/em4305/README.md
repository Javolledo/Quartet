# EM4305

Reader of the 125 kHz tags EM4205 and EM4305, or the tag: login, read, write, protect, disable, default read. Field of 100 to 150 kHz, RF/8 to RF/64, Manchester or bi-phase, Delayed ON. One thread each.

| | Pins (`pins=`) | Resources |
|---|---|---|
| Reader | `uo0` coil driver: the field as a square wave, low while it stops. `uio1` demodulated signal. A third one, if given: 1 stops the field, for a front end with its own oscillator | 1 line unit, 1 LUT (2 with the third pin), 217 program words, 96 data words |
| Tag | `uio2` the field as a clock, still at 0 or 1 while it stops. `uo0` load modulator, 1 is on | 442 program words (also the page of the next thread), 192 data words |

Outputs are always driven. The demodulated signal needs a pull-down (or up, with `invert`) only if its front end can let go of it. It rests while the modulator is off. The coil needs a driver, and both inputs a comparator.

Settings of `add`: `role`, `carrier`, `times`, `words` (memory of the tag), `hz`, `threads`, `unit`, `group`, `cluster`. Both roles on one chip need other pins for one.

```python
from quartet.board import Board
from em4305 import Reader, add

board = Board()
add(board, role="reader", pins=("uo0", "uio1"), carrier=125_000)
board.plan().apply(link)                # link: quartet.link.Link(transfer)
reader = Reader(link, code="biphase", rate=32)      # as a new tag; decode() changes it
reader.login(0x50415353)
reader.write(9, 0x12345678)
print(hex(reader.read(9)))
```

**Reader:** `write_bytes(address, data)` sends four bytes a word, `write(address, value)` one word and `send(command, address, data)` any command. `read(address)` and `read_bytes(address, count)` return what the tag sent, `listen(count)` the bits of its default read. Errors: `Refused` (error pattern), `NoAnswer`, `BadAnswer`. Commands can follow each other without a pause: the chip rests until 16 periods after the last bit of an answer.

**Tag:** `add(board, role="tag", words={5: value})`, then `Tag(link).received()` returns the commands as `(name, address, data, accepted)`, and `word(n)`, `set_word(n, value)` the memory. It answers alone.

**Measured** on models from the data sheet: detector of the tag 20 to 60 us, a coil that swings 13 periods more, edges 2 us off, chip ±100 ppm. The tag follows the field and works up to 180 kHz.

**For sigrok** (on the coil pin): it shows each byte with its first bit highest, loses ones at the end of a command (odd address parity in `read`), and a command with nine ones in a row, longer than its 300 periods.

**Limits:** a glitch on the demodulated signal spoils the answer. The memory of the tag is RAM: the host has to keep it. Word 4 written by the host counts from the next power-up. Tried with models only, no coil.

**Missing:** several tags at once (the protocol has no anticollision), EM4469 and EM4569, decoding of EM4100 or FDX-B from the default read.

Standard: data sheet 4205-4305-DS-01, version 6.0.
