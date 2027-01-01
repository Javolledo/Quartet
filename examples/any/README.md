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

Two draws that nobody had seen, 600 protocols: 566 speak, 34 do not fit, none fails. Most refusals have a clock wire and a silence as the end of the frame, and that silence can also come inside it.
