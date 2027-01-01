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

`mode` is what the other device does: it only listens, only speaks, or sends commands (`cmd_resp`). Then `add(..., answers=[...])` takes four payloads, and the chip answers without the host: the two low bits of the first byte choose. A wrong check gets no answer.

`describe()` takes 12 line codes, stuffing, a scrambler, parity or CRC, four ways to end a frame, and a clock wire that the chip (`clk_chip`) or the device (`clk_dev`) drives.

`protocol.py` tests drawn protocols (`verif/draw`). `many.py SEED N -j J` tests a whole draw: `speaks`, `no fit` or `fails`.

Three draws that nobody had seen, 900 protocols: 839 speak, 60 are refused, and 1 was accepted and fails. A reviewer found another one in a fourth draw. Both are 4-PPM with a clock wire, and they are being corrected.
About a third need a chip clock of their own, not 60 MHz. When the chip sends, the host prepares the wave. The draw has no protocol with a name: those have their own folders in `examples/`. Most refusals have a clock wire and a silence as the end of the frame, and that silence can also come inside it.
