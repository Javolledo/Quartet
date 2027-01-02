# AVR PDI

Program and Debug Interface of the AVR XMEGA: the chip is the **programmer**, or the **device** that is programmed.

**Pins**: `pins=(PDI_CLK, PDI_DATA)`, by default `uio0` and `uio1`. PDI_DATA is a `uio`. When nobody drives, both wires have to be high: PDI_CLK
(the reset of the XMEGA) with a pull-up of 10 kΩ or more. On PDI_DATA a real XMEGA keeps the last level; without one, a pull-up.
**Settings of `add`**: `role`, `threads`, `cluster`, `group`. Programmer: `div` (8 to 4095 clocks of the chip per bit), `mid` (clocks that PDI_CLK is low).
Device: `memory` and `base`, a window of 256 bytes; `locked=False` opens it without the NVM key; `keeper=True` drives only the bits that change, as an XMEGA. It needs a keeper on the wire.

```python
from quartet.board import Board
from avr_pdi import IO_BASE, Pdi, add

board = Board()
add(board, role="programmer", div=8)        # 7.5 MHz
board.plan().apply(link)                    # link: quartet.link.Link(transfer)
pdi = Pdi(link, div=8)
pdi.enter()                                 # on, device in reset, NVM key
print(pdi.read(IO_BASE + 0x90, 3).hex())    # device ID
pdi.leave()
```

**Programmer, bytes**: `enable()` first. `send(bytes)` sends any list. `send(bytes, listen=True)` then lets go of PDI_DATA, and `receive(count)` returns the bytes of the
device. `transfer(bytes, count)` does both. Return of `send` is not the end on the wire: `flush()` is. A wrong frame or no answer is a `PdiError`, and `resync()` (two BREAKs) repairs it.
Instructions: `lds sts ldcs stcs key`, and `read write` with REPEAT.

**Device, bytes**: `add(board, role="device", memory=bytes)`, then `PdiDevice(link)`: `received()` returns all good bytes of the programmer, instructions too; call it every 128 bytes.
It answers alone: LDS, LD, STS, ST, LDCS, STCS, KEY, REPEAT. What it will send is `memory`, or `write(offset, bytes)`. Outside the window, before the key, and after any write of STATUS, it reads 0. `read counters registers` show the rest.

**Resources**: programmer 1 thread, 1 line unit, 10 LUTs, 62 program words, 256 data words. Device 2 threads (0, 1 or 2, 3), 1 line unit, 13 LUTs, 366 program words, 512 data words.

**Limits at 60 MHz, chip ±100 ppm**
- Programmer: 14.65 kHz to 7.5 MHz, the highest of the Atmel-ICE: the manual gives no maximum. The device may answer up to 75 ns after the falling edge, with one stop bit or two. One `transfer` takes 128 bytes of answer.
- Device: PDI_CLK up to 4 MHz, 30 to 70 % low with halves of 121 ns or more, with jitter. The delay of the pads, [up to 22 ns](../../docs/layout.md#outside-the-tile), is not in these numbers. Its data comes 50 to 85 ns after the falling edge. Above 4.4 MHz a long ST with REPEAT loses bytes. The guard time is the one of CTRL or a little more.
- Frame errors stop the device until a BREAK, and 150 µs without a clock turn it off, as in the standard. Two BREAKs in the guard time end the answer before it begins.
- The device is on from the first clock: it answers also without the enable sequence (PDI_DATA high and 16 clocks), which a real one asks for.

**Missing**: PDI over JTAG, the commands of the NVM controller (`sts` can send them), repeat counts above 65,535, REPEAT of LDS, STS, LDCS and STCS, and in the device a stop of collisions without `keeper`.

**Standard**: XMEGA AU manual 8331F, chapter 32, and AVR1612. The decoder of sigrok stops with an exception at a BREAK: do not use `resync()` in a capture for it.
