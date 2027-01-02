# First hour with the chip

For the demo board with the RP2350B and MicroPython. Set the input switches off and plug nothing into the PMOD connectors: the test drives and reads every pin.

## Before you connect anything

**Nothing may drive a pin of the chip, or listen to one, before the chip has its ID read.** The chip gets its power when it is selected, and only a reset releases its eight `uio` pins: before it, each of them can drive
any level. So connect other devices, or enable their drivers, after `transport.start()` or `usb.link()` has returned, and take them off before the next one. An input that acts on a level, such as the enable of a motor, needs
a resistor or a switch of its own. `start()` holds the reset low, sets the select high and the SPI clock low, starts the 60 MHz, selects the project, waits 1 ms, releases the reset and reads the ID `0x5112`. If it
reads something else it ends with an error. Any reset, also the button of the board, loses the programs and the data: load them again. MISO (`uo3`) stays driven when the select rises, so it needs a wire of its own.

## The self-test

To run scripts on the computer instead, with nothing to copy: [over USB](#from-the-computer-over-usb).

Copy, from this folder:

```sh
mpremote mkdir :quartet
mpremote cp ../quartet/__init__.py ../quartet/isa.py ../quartet/link.py :quartet/
mpremote cp transport.py selftest.py programs.json :
mpremote
```

Then:

```python
import transport, selftest
link, pins = transport.start()      # reset low, 60 MHz clock, selects the project, reset high, reads the ID
results = selftest.run(link, pins)
```

Read the first `FAIL`: later stages build on earlier ones. All errors are in `results[stage]["errors"]`.

| Stage | Shows | If it fails |
|---|---|---|
| host, or `start()` | ID, registers answer, number of clusters | `transport.start(soft=True, baudrate=1000000)`; is the project on this shuttle? |
| registers | every readable register | |
| memory, sum | stuck or swapped lines; write check sum | slower port, as above |
| threads, paths | every instruction on four threads; shared paths | |
| deadline | period of a wave | check the clock |
| pins | output, released, input | switches, PMODs |
| mail | mailboxes, flags, interrupt | |
| lines | line units in loopback: rates, CRC, start pattern | |
| efpga | LUTs, flip-flops, selectors | |
| groups | isolation and its error report | |

The `lines` and `efpga` stages write each of the 609 configuration bits of each eFPGA as 0 and as 1, and every value of every multiplexer: of the outputs, of the 4 inputs of the 16 LUTs (1,024) and of the controls of the counter (48). Measured on the C++ model, with errors planted in the configuration words, all are noticed: 1,218 stuck bits; 762, 15,360 and 720 cases of an output, LUT input or control taking a wrong source; 2,048 and 93 inputs of the LUT and control multiplexers stuck at 0 or 1. Not planted: the 3 that change nothing (the constant 0 of count, clear or CE stuck at 0).

One stage: `selftest.run(link, pins, stages=("host", "lines"))`.

Half speed: `transport.start(hz=30000000, baudrate=4000000)` and `selftest.run(link, pins, chip_hz=30000000)`. What passes only there is a timing problem.

After editing `programs/`, run `python build.py`. In simulation: `verif/bench/run.py sw/demo_board/tests`. The measure of the eFPGA, about 9 minutes with 4 processes: `python -B tests/cover.py`.

## A UART at the prompt

`uo4` goes to the microcontroller and not to the USB port. `transport.uart()` is the UART of the microcontroller on `uo4` and, to send, `ui3`. To see the letter of the [manual](../README.md#example-a-uart-transmitter):

```sh
python -m quartet.asm uart_tx.s --json tx.json      # in sw/, on the computer
mpremote cp tx.json : + cp quartet/board.py :quartet/
```

<!-- run: uart -->
```python
import json, time, transport
from quartet import isa
from quartet.board import Board

link, pins = transport.start()
board = Board()
board.thread(0, json.load(open("tx.json")))
board.pin("uo4", idle=1)
board.plan().apply(link)
port = transport.uart(115200)                   # after the load: before, uo4 is low, which a UART takes as a break
link.write(0, isa.data_address(0, 1), ord("A"))
link.write(0, isa.sys_address("MAIL"), 1)
time.sleep_ms(1)
print(port.read())                              # b'A'
```

Over USB, as below, the port is busy with the commands of the chip and nobody reads `uo4`.

## From the computer, over USB

Plug the demo board in and run a script on the computer. The same script runs without a board on the C++ model, to
try it first.

<!-- file: my_protocol.py -->
```python
"""A UART on the chip that talks to itself: it sends and receives on the pin uio0, so there is nothing to wire."""
import sys
sys.path[:0] = ["sw", "examples/uart"]          # run it from the root of the repository

from quartet import usb
from quartet.board import Board
from uart import Uart, add

link = usb.link("model" if "--model" in sys.argv else None)
board = Board()
add(board, baud=115200, pins=("uio0", "uio0")) # (transmit, receive)
board.plan().apply(link)                        # checks, loads and starts the chip

port = Uart(link)
port.send(b"Hello from the chip")
answer = port.receive(19)
assert not any(byte.framing or byte.parity or byte.lost for byte in answer)
print(bytes(byte.data for byte in answer).decode())
```

```sh
python3 -m pip install -r sw/requirements.txt   # compiles the Verilog of the line unit
python3 -m pip install pyserial                 # only for the board
python3 my_protocol.py                  # on the board: Hello from the chip
python3 my_protocol.py --model          # on the model: the same
```

It needs Python 3.11, and the model a C++17 compiler.

- `usb.link()` takes the only board that it finds. `usb.link("/dev/ttyACM1")` or `QUARTET_PORT=...` names a port, and
  `QUARTET_PORT=model` runs any script that calls `usb.link()` on the model.
- `link()` sends `transport.py` and `server.py` to the memory of the microcontroller, which [starts the chip](#before-you-connect-anything) through the SDK of the board. Nothing is installed or written to its flash. The chip goes on
  after the script ends.
- On the model, as on a board with nothing plugged in, a uio pin that the chip drives reads its own level, a released
  one reads 1 and `ui3` to `ui7` read 0. Time in the chip passes only while the script talks to it.

**When something goes wrong**, the script gets a `LinkError` that says what to do. Each request has a number and a
CRC-32: a damaged or lost one is sent again and the chip does it once. A board that is unplugged, hangs or stops the
server, and a second script on the same port, are errors. A new script takes over from one that was killed. Not
covered: the SPI wires between microcontroller and chip have no check of their own (`apply` compares SUM after a load,
`link.read_sum()` does it after your writes), and a program that opens the port without locking it, such as `screen`,
is only seen as a bad answer.

**Speed.** One request is one command of the chip, so a long burst is the fast way: `link.write(0, address, words)`.
Writes are not collected into one request: of the some 320 commands of the script above most are reads that wait for
the bytes to arrive, and a read has to wait for its answer anyway.

| | One register read | Long write |
|---|---|---|
| Measured: pseudo-terminal, MicroPython of Unix, no chip behind it | 0.06 to 0.1 ms | 650 to 800 kB/s |
| Real board: **estimate, not measured** | 1 to 3 ms, the round trip of USB | 50 to 150 kB/s, the byte loop of the server |

Tests, against `server.py` under the MicroPython of Unix with the model as the chip (needs `micropython`, `pyserial`):

```sh
python -B sw/demo_board/tests/usb_link.py           # lost and changed bytes, killed, unplugged, second script;
                                                    # then each planted error has to make its test fail
python -B sw/demo_board/tests/usb_link.py times     # the measured row of the table
```

Only a real board can show: that the SDK and raw REPL behave like the stand-in (`tests/fake_board.py`), the real speed,
and that `uio0` reads its own output through the multiplexer of Tiny Tapeout.
