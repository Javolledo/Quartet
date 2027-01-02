## How it works

Quartet is a protocol emulator that is programmed after it is made. It has no UART, SPI or I2C inside, but the parts to build them, and others that do not exist yet.

- **Threads.** Each cluster runs four programs at the same time. They take turns, one clock each, so every thread executes one instruction every four clocks whatever the others do. An
  instruction can move a pin at an exact clock, decided before.
- **Line units.** Two per cluster, for lines that are too fast for a program: shift registers, bit timers and a CRC of any polynomial, around an eFPGA of 16 LUTs. The line code is
  written in Verilog, and a compiler turns it into 39 configuration words and proves that they do the same.
- **Groups.** Threads, blocks of memory, line units and pins belong to groups. A protocol cannot touch what belongs to another one, so it can be replaced while the others keep running.
- **Host port.** An SPI port loads programs, data and configuration, and reads the results.

The complete description is in [spec.md](spec.md).

## How to test

1. Connect nothing else yet. Hold the reset low, give a clock of 60 MHz, select the project and then release the reset: before a reset the bidirectional pins can drive any level.
2. Connect a host to `ui[0]` (select, active low), `ui[1]` (clock), `ui[2]` (data in), `uo[3]` (data out) and `uo[2]` (interrupt). It is SPI mode 0, at most a sixth of the clock of
   the chip. On the demo board the microcontroller is the host.
3. Read register 0 of cluster 7. The answer is `0x5112`. Now the other devices can be connected.
4. Load an example with the Python tools of the repository, that also run in MicroPython. `sw/README.md` starts with a UART transmitter on `uo[4]`. On the demo board that pin goes to
   the microcontroller, and nothing passes it on to the USB port by itself: `sw/demo_board/README.md` has the lines that read it, and the MicroPython prompt then shows `b'A'`, the letter
   that the host sent. With a USB to serial adapter of 3.3 V on `uo[4]`, a terminal at 115,200 baud shows it too.

## External hardware

None for the UART. For the other protocols, the device that speaks it, connected to the pins that the program chooses. Lines with an open drain, as I2C and 1-Wire, need a pull-up resistor.
