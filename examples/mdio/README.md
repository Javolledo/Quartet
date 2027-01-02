# MDIO

The management bus between an Ethernet MAC and its PHYs (IEEE 802.3, clauses 22 and 45). The chip is the **station**, which makes the clock and asks, or a **PHY**, which answers. Both at once need two threads and two line units.

**Pins:** station `mdc` = `uio0`, `mdio` = `uio1`. PHY `mdc` = `ui3`, `mdio` = `uio2`. `mdio` has to be a `uio`. Change them with `pins={...}`.
**Levels at rest:** MDC low, driven by the station. Nobody drives MDIO: it needs a pull-up of 1.5 kΩ and is then high.

```python
from quartet.board import Board
from mdio import Phy, Station, add, add_phy, address45, read22, read45, write22, write45

board = Board()
add(board, div=25)                                       # station in thread 0, MDC = 60 MHz / 25
add_phy(board, phy=5, registers={2: 0x0022}, device=3, base=0, registers45={7: 0x1234})     # thread 2
board.plan().apply(link)                                 # link: quartet.link.Link(transfer)

station, phy = Station(link), Phy(link)
station.transfer([write22(5, 4, 0x01E1), read22(5, 4), address45(5, 3, 7), read45(5, 3)])
station.read(5, 2), station.read_mmd(5, 3, 7), station.scan()           # write, write_mmd(phy, device, address, value)
phy.received()                                           # [Write(device=None, register=4, value=0x01E1)]
phy.set(1, 0x796D), phy.get(4), phy.set_mmd(7, 1), phy.get_mmd(7)
```

**To test it:** `Station.transfer(frames)` sends up to 124 frames and returns one item for each: the value that was read, `None` if nobody answered, or the value that was sent. Frames: `write22(phy, register, value)`, `read22(phy, register)`, `address45(phy, device, address)`, `write45(phy, device, value)`, `read45(phy, device)`, `read45_next(phy, device)`. `Phy.received()` returns the writes of the station since the last call, oldest first. In clause 45 `register` is the address. Address frames and reads are not in the list. What a PHY answers is what `registers=`, `set` and the writes left in it.

**Settings:** station `div` 6 to 4096 clocks of MDC, `mid` (3 to `div` - 2) of them low. PHY `phy` 0 to 31, `clause22=False` for none, `device` 0 to 31 or `None`, `base`: first of its 128 registers of clause 45. Other addresses read 0. Out of range is a `ValueError`; a bus driven by somebody else, a stopped thread, or an error of the chip is an `MdioError`.

**Resources:** station 1 thread, 1 line unit, 5 LUTs, 62 program words, 256 data words. PHY 1 thread, 1 line unit, 13 LUTs, 160 program words, 256 data words.

**Limits** at 60 MHz, at the pins of the chip, without the delay of the pads. With it (up to 22 ns out and back, [slow corner, computed](../../docs/layout.md#outside-the-tile)) the PHY that our station reads has 361 ns at 2.4 MHz, 344 at `div=24`, and the 100 and 30 ns of the faster rates still hold; the answer of our PHY takes up to 88 ns.
- Station: 2.4 MHz by default. `div=24` is 2.5 MHz, the most that the standard allows, but a crystal that is fast then makes the period shorter than 400 ns. It takes a PHY that answers 0 to 300 ns after the rise of MDC. Above the standard: 5 MHz with an answer in 100 ns, 10 MHz with 30 ns.
- PHY: any MDC up to 2.5 MHz, high and low for 160 ns. 2.9 MHz passes, 3.2 MHz fails. It answers in 73 ns with the delays of the layout, without pads. **MDIO has to be stable from 17 ns before the rise of MDC; the standard only promises 10.** Hold: 0 ns. Stations that change MDIO at the falling edge, or right after the rise, are fine.
- A read without a PHY is only seen if the pull-up raises MDIO within 500 ns.
- The PHY wants the whole preamble, 32 ones. Register 1, bit 6 has to stay 0.
- If the station stops in the middle of a write, the ones of its next preamble take the place of the missing data bits. In the middle of a read, leave MDIO free for 32 clocks. The standard has no defence against either.
- The ring of `received()` has 16 writes. More are only in the registers, and `phy.lost` counts them.

**Missing:** read-only or self-clearing registers, clause 45 through registers 13 and 14, more than one MMD, no-preamble mode, the 1.2 V levels of clause 45 (they need a level shifter). Not tested on a real chip.

**Tests:** `.venv/bin/python -B verif/bench/run.py examples/mdio`. With `SIGROK_MDIO=pd.py`, the decoder of sigrok reads the same levels.
