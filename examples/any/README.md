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

`mode` says what the other device does: it only listens, only speaks, or sends commands (`cmd_resp`). Then `add(..., answers=[...])` takes four payloads, and the chip answers without the host. The two low bits of the first byte of a command choose. A command with a wrong check gets no answer.

`describe()` takes 12 kinds of line code, bit stuffing, a scrambler, parity or CRC, and four ways to end a frame.

`protocol.py` tests drawn protocols (`verif/draw`) against the devices of the draw. `many.py SEED N -j J` does it for a whole draw, with one line for each: `speaks`, `no fit` or `fails`.

Missing: wires with a separate clock.
