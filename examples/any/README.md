# Any protocol

From the description of a serial protocol to a chip that speaks it: `any.py` writes the Verilog of the eFPGA and the program, and rehearses both with the worst clock and jitter of the description. If something is too fast or too big, it raises `NoFit` with the limit in numbers, before anything runs.

```python
import any as protocols

common = dict(rate_bps=1_000_000, line_code="manchester_10", start="11010101", check=("crc", 8, 0x07, 0))
board = Board()
sender = protocols.add(board, protocols.describe(**common, mode="only_listen"), thread=0)
receiver = protocols.add(board, protocols.describe(**common, mode="only_speak"), thread=2)
# load board and protocols.program_of(...) at sender.hz, then on the host:
out, back = protocols.open_port(link, sender), protocols.open_port(link, receiver)
out.send(b"hello")
back.receive()                      # [(b"hello", True)]
```

`mode` is what the other device does: it only listens, only speaks, or sends commands (`cmd_resp`). Then `add(..., answers=[...])` takes four payloads, and the two low bits of the first byte of a command choose one. The chip answers alone. It never asks.

`fit()` needs Icarus Verilog, and from some seconds to some minutes: the slowest protocols take the longest.

## The number

**849 of 900** protocols that the compiler had never seen speak. It refused 50, the checker cannot read one, and none failed after it had accepted them.

```sh
python examples/any/many.py SEED 300 -j 4       # SEED: any text. One line for each protocol, and it goes on after a stop
```

`results/` has the last three draws of 300, with a line for each protocol. The first line is the command that repeats it. The seeds came after the last change of the compiler: two from the clock, by its author, and a random one (`own-`), by somebody else on a copy of the finished files. Earlier draws found mistakes of ours: their causes are fixed, and their numbers do not count. Two of the three were stopped from outside, and the same command went on.

**Speaks** means: six frames of random bytes on the model of the chip, with the jitter and the error of the clock at both limits, one frame with a wrong bit, and a ring that gets full. The checker of `verif/draw` judges, and it does not know the compiler. With a clock wire, `clock_bench.py` starts and stops CLK for the device, so that part is not independent.

**Who makes the wave.** In those draws, for 101 of the 277 that only listen and that the chip can talk to, the host leaves bytes, and the chip does the check, the scrambling, the stuffing and the line code (`maker.py`). For the others, and for all the answers, the host prepares the wave: pulses whose width, distance or position is the bit, clock wires, and what is too big for one eFPGA.

**The clock.** At 60 MHz a protocol lives together with USB and the rest. Of the 849 that speak in those draws, 664 do it at 60 MHz and 185 need a clock of their own.

**Refused** has three reasons: the description is ambiguous (a silence ends the frame and can also come inside it), this compiler has a limit (size, time, memory), or the rehearsal found one. A mistake of the compiler counts as `our error`, never as a refusal.

## What the draw leaves out

It has no protocol with a name. UART, SPI, I2C, CAN, USB, I2S, JTAG, SWD, 1-Wire, PS/2, LIN, 10BASE-T, S/PDIF, MDIO, WS2812 and Modbus have [their own programs](..). DALI and HDLC have none here. The draw never has a third wire, arbitration, start and stop bits in each byte, a break, addresses, or a rate below 10 kbit/s or above 10 Mbit/s. It throws away what the chip is too slow for: 23 % of what it draws has a level shorter than 75 ns, and the fastest that stays is 8.4 Mbit/s.
