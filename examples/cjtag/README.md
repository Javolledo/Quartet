# cJTAG

JTAG on two wires (IEEE 1149.7, class T4, format OScan1): the chip as the controller, or as a device with a TAP whose registers the host sees and sets. The program of the TAP is the one of [jtag_target](../jtag_target).

**Pins, controller:** `tckc` (`uio0`), `tmsc` (`uio1`). **Device:** `tckc` (`ui3`), `tmsc` (`uio0`). Others with `pins={"tmsc": ...}`.
**Wires:** TMSC needs a pull-up (10 kOhm) or a keeper. Nobody drives it in the TDO clock outside Shift. The controller drives TCKC always, low at rest, and TMSC at rest too. Before the load nobody drives: give TCKC a pull-down.
**Settings, controller:** `div` (4 to 4096), clocks of the chip in one of TCKC. `mid` (2 to `div` − 2, normally `div` / 2): how many of them TCKC is low. Other values are a `ValueError`. Device: a `Tap` with its registers, as in jtag_target.

```python
from quartet.board import Board
from cjtag import Cjtag, CjtagTarget, Register, Tap, add, add_target

board = Board(2)                                    # both ends in one chip; normally one of them
add(board, cluster=1, pins={"tckc": "uio2", "tmsc": "uio1"}, div=14)
tap = Tap(ir_width=4, idcode=0x1234_5001, idcode_code=1, registers={"data": Register(3, 32, value=0, keep=True)})
add_target(board, tap, cluster=0)
board.plan().apply(link)

c = Cjtag(link, cluster=1, div=14)                  # the same div as in add()
c.activate()                                        # escapes and code; ends in OScan1, Run-Test/Idle
c.read_idcode()
c.scan_ir(3, 4)                                     # value, bits; also scan_dr
back = c.exchange(b"\x01\x02\x03\x04")              # one DR scan: sends these bytes, returns those of TDO
t = CjtagTarget(link, tap, cluster=0)
number, value = t.read("data")                      # the last Update-DR: number 1, 2, ... and value
t.write("data", 0x5566_7788)                        # what the next Capture-DR gives
```

**To send and receive bytes** (the first byte first, and bit 0 of each first): controller `exchange(bytes)`, both at once. Device `write(name, value)` and `read(name)`, one value for each scan; for a queue of 16-bit words use `Mailbox`, `send` and `receive`. A `read` takes about 15 µs, and it sees the last Update only.
**On the wire:** `activate()` sends one plain clock with TMS = 0, an escape of 10 edges, 24 plain clocks with TMS = 1, one with 0, an escape of 6 edges, 12 bits (OAC 1100, EC 1000, check packet 0000, bit 0 of each first) and seven packets: TMS 1 six times, and 0.

**Resources:** controller: 1 thread, 1 line unit, 15 LUTs, 52 program words, 256 data words. Device: threads 0 and 2 and both line units of its cluster, 16 + 15 LUTs, 85 + 151 program words, 512 data words (and 128 more with a mailbox or a register of 33 to 64 bits).

**Limits (60 MHz, at the pins of the chip; the pads add up to 15.5 ns out and 6.5 in, [slow corner, computed](../../docs/layout.md#outside-the-tile)):**
- Controller: TCKC from 14.65 kHz to 15 MHz. TDO has to be there when TCKC rises: at 15 MHz the pads leave the device 11 ns for it. A device that lets go of TMSC only after the next falling edge has 33 ns for it (17 ns if `mid` < 4).
- Device: TCKC up to 5 MHz, high for 40 to 60 %; 3.3 MHz with a mailbox or a long register. No lowest rate. TMSC: 17 ns of set-up, 0 of hold. It drives TDO 33 to 51 ns after the falling edge, and lets go 33 to 51 ns after the rising one, with the delays of the layout and without pads. Faster is not noticed. The free documents give no times or rates for cJTAG. The tests have both clocks off by up to 1000 ppm.
- The device takes the check packets 0000 and 0100, and refuses any other code until the next selection (`activations()` counts both). An escape of 4, 5 or 8 and more edges takes it offline and resets the TAP. A selection alone leaves the TAP where it is, if that is Run-Test/Idle or Pause. After an activation with a reset it is in Test-Logic-Reset.

**Missing:** the activation with the long code and the one with zero-bit scans and commands (TI CC13xx and CC26xx need it), all the other formats, several devices on the wires, and plain JTAG while offline. Written from free descriptions, not from the text of the standard. Not tested with a real device.
**Tests:** `python -B verif/bench/run.py examples/cjtag`. `SIGROK=.../cjtag/pd.py` also gives the wires to the decoder of sigrok. `CHIP=rtl CLUSTERS=2` runs four of them on the RTL.
