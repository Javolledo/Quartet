# Quartet

**A chip that emulates the device at the other end of a serial bus, or the controller that talks to it.** It contains no UART, SPI or I2C block. It runs eight small programs at the same time, and next to the pins it has four small eFPGAs that you
program in Verilog. It is made for the 8x4 tile of [Tiny Tapeout](https://tinytapeout.com) in the 130 nm CMOS process of IHP, with a clock of 60 MHz.

![The chip in a web page: an LED strip has been replaced with Ethernet, and the other three protocols did not notice](docs/web.png)

**[Try it without a chip](https://javolledo.github.io/Quartet/).** [A web page](web) runs it in your browser: change a program or the Verilog of an eFPGA, and the wires change. In this picture Ethernet has just replaced an LED strip.
The shaded time is the load, 1.11 ms, and the page has compared every pin of the other three protocols with a second chip that got no load. `web/build.sh --serve` makes the page and shows it.

![Block diagram](docs/architecture.svg)

## Words used here

| Word | Meaning |
|---|---|
| **Cluster** | Half of the chip: four threads, their memories and two line units. The chip has two |
| **Thread** | A small program that runs at the same time as the others |
| **Line unit** | The fast part next to the pins: shift registers, bit timers, a CRC and one eFPGA |
| **eFPGA** | 16 LUTs inside a line unit, programmed in Verilog |
| **Group** | What belongs to one protocol: threads, line units, memory and pins that others cannot touch |
| **Host** | The computer or microcontroller that loads the programs through an SPI port |

## What is different

- **The line code is Verilog, not a program.** Manchester, NRZI, bit stuffing or a code that you invent today take a few LUTs, with a decision in every clock. A compiler turns the Verilog into 39 words and
  proves, for every input, that the chip with those words does the same. No design can be too slow for the eFPGA or have a loop: its structure does not allow it.
- **Every program keeps its time.** Eight threads take turns that never change, and a pin can move in an exact clock decided before. What one thread does never delays another.
- **One chip is a whole board.** Each protocol lives in a group with its own threads, pins, memory and eFPGA. One of them can be replaced while the others keep running, and they do not notice: this is
  [proved](verif/isolation) on the RTL of the whole chip. [Seen on the wires](examples/board): USB, I2C, CAN, PS/2, LIN and a UART at the same time. In 1.6 ms the UART becomes an Ethernet port, eFPGA
  included, and none of the 130,000 edges of the other five moves.

[Architecture](docs/architecture.md) explains the parts and the reasons, also against the PIO of the Raspberry Pi and the PRU of TI. [Specification](docs/spec.md) is the exact behaviour, with the
instruction set.

## Protocols

Each one is a folder with the program, the Verilog of its eFPGA, the driver for the host computer and its tests. The device at the other end of the wires is a model written from the standard, by somebody else except for I2S, S/PDIF and the four families of protocols. Those four were [checked against the standards](docs/verification.md) by another model, and corrected.

| Protocol | The chip is | Speed | Threads, line units, LUTs |
|---|---|---|---|
| [UART](examples/uart) | Both directions at once. 7 or 8 bits, parity, 1 or 2 stop bits | 7,400 baud to 5 Mbaud. Both directions without a pause: 2 Mbaud | 1, 1, 10 |
| [UART messages](examples/uart_messages) | The same, and it cuts whole messages: start bytes, end bytes, fixed length, a length field or a silence, alone or together. Modbus RTU ready to use | 7,330 baud to 1.25 Mbaud with any rule | 1, 1, 10 |
| [MIDI, DMX512, SBUS, Modbus RTU, NMEA 0183, SDI-12](examples/uart_family) | The sender or controller of each one. In Modbus, NMEA and SDI-12 also the other end. The programs are the two of above, with other settings | 1,200 baud to 250 kbaud | 1, 1, 10 to 14 |
| [SPI](examples/spi) | Controller, modes 0 to 3, words of 8 to 32 bits. Reads and programs a flash memory | 15 MHz. 20 with words of 10 bits or more, if the other chip answers in 11 ns | 1, 1, 6 |
| [SPI](examples/spi_target) | A sensor with 64 registers | 5 MHz | 1, 1, 16 |
| [SPI](examples/spi_flash) | The boot flash of a microcontroller, 1,024 bytes | 5 MHz, fast read 5.9 MHz | 1, 1, 15 |
| [SPI](examples/spi_tap) | In the middle of the wire between a controller and its flash: changes bytes on the fly, keeps a log, and gives a trigger in an exact clock | 4.2 MHz, or 6 when it only listens | 2, 1, 16 |
| [SPI, and I2S receive, with a fast clock](examples/external_clock) | Listens to both data lines of a bus, or receives I2S. A capture of up to 512 or 896 words, not a flow | 25 MHz with equal halves of the clock, 17.9 with 35 % and 1 ns of jitter | 2 or 1, 1, 7 or 5 |
| [NES gamepad, SSI encoder, AD7920, MAX7219, SD card in SPI mode, EDID, MCP23008, SMBus](examples/bus_family) | Each of these devices, and the one that talks to it. The first four are one program with other tables | 83 kHz to 4 MHz. EDID and MCP23008 400 kbit/s, SMBus 100 | 1 or 2, 1 or 0, 7 |
| [Microwire, SLE4442, TLC5620, ST7735, TDM, SDA2506, AC'97, Maple, FlexRay, AUD](examples/clocked_family) | Both ends of each, but AC'97 only as the controller. FlexRay: coding and frame, no cycle | 50 kHz to 15 MHz. FlexRay 10 Mbit/s, AC'97 12.288 MHz | 1, 1 or 0, 5 to 16 |
| [I2C](examples/i2c) | Controller, with stretching, lost arbitration and a memory driver | Modes of 100 kbit/s, 400 kbit/s and 1 Mbit/s: 99, 395 and 883 with the slowest pull-ups | 1, 0, 0 |
| [I2C](examples/i2c) | A sensor with 256 registers | 492 kbit/s, or 1.18 Mbit/s with a line unit | 1, 0, 0 or 1, 1, 15 |
| [USB](examples/usb) | A keyboard, low speed. The chip answers the computer alone | 1.5 Mbit/s | 1, 1, 16 |
| [USB](examples/usb_full) | A serial port, full speed, 64-byte packets in both directions. Needs no driver | 12 Mbit/s, 824 kB/s to the chip and 811 from it | 3, 2, 16 + 9 |
| [I2S](examples/i2s) | Audio in both directions, as target or controller. 16, 24 or 32 bits | 6.1 MHz (96 kHz in two channels of 32 bits). As controller 32, 44.1 and 48 kHz with no error on average, one clock of jitter | 1, 1, 16 or 14 |
| [S/PDIF](examples/spdif) | Digital audio on one wire, sender or receiver. The receiver finds the rate and the clock in the signal | 44.1, 48 and 96 kHz | 1, 1, 9 or 16 |
| [JTAG](examples/jtag) | Controller, chains of several devices | 15 MHz | 1, 1, 7 |
| [JTAG](examples/jtag_target) | A device on a chain: IDCODE, registers of up to 64 bits that the host sees and sets, and a mailbox. No boundary scan | 1.76 MHz, or 1.15 MHz with more than 32 bits or the mailbox | 1, 1, 16 |
| [SWD](examples/swd) | Debugger, with WAIT, FAULT and parity | 15 MHz. 20 if the other chip answers in 11 ns | 1, 1, 7 |
| [1-Wire](examples/onewire) | Controller, standard and overdrive | 72 kbit/s | 1, 1, 7 |
| [PS/2](examples/ps2) | Computer or keyboard | 83 kHz | 1, 0, 0 |
| [LIN](examples/lin) | Commander or responder | 20 kbit/s, tried up to 400 as commander and 200 as responder | 1, 0, 0 |
| [SIRC, RC-6, WS2812, HDMI CEC, Wiegand, EM4100, calipers, AM2302](examples/pulse_family) | Protocols where the length of a pulse is the bit. Seven are two programs with a table, CEC has its own | From 360 us to 2.4 ms for each bit, LEDs at 769 kbit/s | 1 or 2, 0, 0. LED lamps 1, 1, 8 |
| [DSI lamps, Qi, SAE J1850 VPW, T55xx, SWIM, SDQ, EV1527 and PT2262, PJDL](examples/coded_family) | Codes on one wire, both ends of each. DSI at its 1200 bit/s, but sigrok reads it only at 600 | 1200 bit/s to SWIM at low speed, 364 kbit/s | 1 or 2, 1 or 0, 7 |
| [CAN](examples/can) | Controller, standard and extended frames, with arbitration, acknowledge, error counters and bus-off | 21 kbit/s to 1 Mbit/s | 1, 1, 16 |
| [10BASE-T](examples/eth10) | Ethernet port, with link pulses and CRC | 10 Mbit/s. Short frames without a pause: 90 % of the line received, 69 % sent | 1, 1, 15 |
| [SpaceWire](examples/spacewire) | One link, full duplex: packets, flow control, time codes, restart after errors. External LVDS drivers | 10 Mbit/s on the wire each way. 381 to 558 kB/s in one direction, 261 in both | 4, 2, 15 + 12 |
| [RC-5](examples/ir_rc5) | Infrared remote control or its receiver, both at once. With and without the carrier of 36 kHz | 1.778 ms for each bit | 1, 1, 7 |
| [MDIO](examples/mdio) | Management of Ethernet PHYs, clauses 22 and 45: the station, or a PHY with its registers | 2.4 MHz, tried up to 10. PHY 2.5 MHz | 1, 1, 5 or 13 |
| [XY2-100](examples/xy2_100) | Laser scan heads: the controller, or a head of two axes. 16 and 18 bits, commands and status | 2 MHz, 100,000 positions a second. Head up to 4 MHz | 2, 1, 15 or 16 |
| [SD card](examples/sdcard_sd) | Host of a card in SD mode, 1 or 4 lines. Or a card of 1 line, slower than the standard asks | 7.5 MHz. Card 2.5 MHz | 2, 1, 10 or 2, 2, 12 + 12 |
| [EM4305](examples/em4305) | RFID at 125 kHz: a reader, or a tag with its memory | Up to one bit every 8 periods of the field | 1, 1, 1 or 1, 0, 0 |
| [cJTAG](examples/cjtag) | JTAG on two wires, OScan1: the controller, or a device with registers | 15 MHz. Device 5 MHz | 1, 1, 15 or 2, 2, 16 + 15 |
| [PDI](examples/avr_pdi) | Programmer of AVR XMEGA, or the device | 7.5 MHz. Device 4 MHz | 1, 1, 10 or 2, 1, 13 |
| [DCF77](examples/dcf77) | Time by radio, on the wire behind a receiver module: the clock, or the transmitter | One bit a second | 1, 0, 0 |

We did not choose the last eight. [A public random number drew them](verif/draw#real-protocols-that-we-did-not-choose) from a list of 35 that was published before, and eight sessions of an AI model that had never seen this chip wrote them from its documents.
[The result](verif/draw#the-result), with what failed.

The chip has 8 threads and 4 line units. [Six protocols at once](examples/board) use them all.

**A protocol without a name.** [`examples/any`](examples/any) writes the Verilog and the program from a description: line code, rate, start pattern, length, check. In random draws 849 of 900 descriptions that it had never seen worked on the model of the chip at their worst clock and jitter, 50 were refused before they ran, one could not be judged, and none failed after it was accepted.

## Try it

You need Python 3.11 to 3.14 (cocotb does not install on 3.15 yet), a C++ compiler and [Icarus Verilog](https://github.com/steveicarus/iverilog).

```sh
python3 -m venv .venv
.venv/bin/pip install -r test/requirements.txt
.venv/bin/python -B verif/bench/run.py examples/spi              # on the model of the chip, seconds
CHIP=rtl .venv/bin/python -B verif/bench/run.py examples/spi     # on the RTL
```

With the chip on the demo board, start with [the first hour](sw/demo_board): a self-test that goes from the host port to the eFPGAs and says what fails.

To write your own protocol, read [Programming the chip](sw/README.md) (threads), [From Verilog to pins](sw/FABRIC.md) (eFPGA) and [A protocol test from an empty folder](verif/bench/README.md).

## How it was checked

The RTL and a model in C++, written by different authors from the same text, are compared in every clock: 160 million clocks in a minute, without a difference. Each function of the eFPGA comes with a proof, and another one shows that no group can disturb its neighbours.
Each protocol talks to a device written from the standard, nearly always by somebody else. The chip also runs in an FPGA, where the stock drivers of a Raspberry Pi 5 use [six of its devices on four wires](fpga/acorn/PLAN.md#runs), and where it read 2 MB from a real flash memory. And each of these checks is tested with errors planted on purpose. [How the chip was verified](docs/verification.md) has the
details, the faults that were found, what is not checked, and how AI was used.

## Where everything is

| Folder | Content |
|---|---|
| `src/` | The chip, in SystemVerilog |
| `sw/` | Assembler, compiler of the eFPGA, loader. Python, and MicroPython for the demo board |
| `examples/` | Protocols, ready to load |
| `verif/` | Model of the chip in C++, comparison with the RTL clock by clock, test bench, device models |
| `web/` | The chip in a web page |
| `test/` | The entry point of the Tiny Tapeout tests |
| `phys/` | Layout: the flow, its checks and [the result](docs/layout.md) |
| `docs/` | Architecture, specification, verification, coding rules |
| `prototype/` | The first models, and the study that chose the size of the eFPGA |

## Licence

[Apache 2.0](LICENSE). Copyright 2026 Javier Lledo.
