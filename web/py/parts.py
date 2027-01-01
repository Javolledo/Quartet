# SPDX-License-Identifier: Apache-2.0
"""The protocols of the page: where each one lives in the chip, and the files that it is made of.

Each one is an example of this repository, with its own `add`. The two that the page edits first, the terminal and the
strip, have a program of their own in web/programs, because the host computer has nothing to do in them."""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file
from quartet.board import Board

import can
import eth10
import i2c
import uart

ROOT = Path(__file__).resolve().parents[2]
PROGRAMS, EXAMPLES = ROOT / "web/programs", ROOT / "examples"
SENSOR = 0x48                           # address of the I2C sensor
BAUD = 1_000_000
STEP = 7                                # clocks of one of the 11 steps of a WS2812B bit, see programs/strip.v
SPI_LINES = isa.CTRL_TXEN | isa.CTRL_FABEN | isa.CTRL_MSB


class Part:
    def __init__(self, title, cluster, thread, unit, group, pins, program, verilog, what):
        self.title, self.cluster, self.thread, self.unit, self.group = title, cluster, thread, unit, group
        self.pins, self.program, self.verilog, self.what = pins, program, verilog, what

    @property
    def place(self):
        return dict(cluster=self.cluster, threads=(self.thread,), group=self.group)


PARTS = {
    "terminal": Part("UART terminal", 0, 0, 0, 0, ("uo4", "ui3"), PROGRAMS / "terminal.s", EXAMPLES / "uart/uart.v",
                     "1 Mbaud, 8N1"),
    "strip": Part("LED strip", 0, 2, 1, 1, ("uo0",), PROGRAMS / "strip.s", PROGRAMS / "strip.v",
                  "WS2812B, 780 kbit/s"),
    "ethernet": Part("Ethernet", 0, 2, 1, 1, ("uo0", "uo1", "ui5"), EXAMPLES / "eth10/eth10.s",
                     EXAMPLES / "eth10/eth10.v", "10BASE-T, 10 Mbit/s"),
    "can": Part("CAN", 1, 0, 0, 0, ("ui4", "uio7"), EXAMPLES / "can/can.s", EXAMPLES / "can/can.v", "500 kbit/s"),
    "i2c": Part("I2C sensor", 1, 2, None, 1, ("uio2", "uio3"), EXAMPLES / "i2c/target.s", None, "400 kbit/s"),
}
SLOT = ("strip", "ethernet")            # one of these two, in the same thread, line unit and pins
SLOT_PINS = ("uo0", "uo1")              # low while nobody uses them


def _terminal(board, part):
    """As examples/uart/uart.py does it, with another program."""
    frame = uart.Frame()
    div, _ = uart.divider(BAUD, 60_000_000)
    board.thread(part.thread, assemble_file(part.program), group=part.group, cluster=part.cluster)
    board.line_unit(part.unit, group=part.group, cluster=part.cluster, fabric=part.verilog, div=div, mid=div // 2 - 1,
                    ctrl=uart.TXEN | uart.RXEN | uart.FABEN | (frame.received_bits - 1) << uart.RXNB_SHIFT,
                    txc=frame.received_bits + frame.stop_bits - 1, psel=0xFFF0 | isa.READ_PINS.index(part.pins[1]))
    board.pin(part.pins[0], line=(part.unit, 0), enable="always", cluster=part.cluster, idle=1)


def _strip(board, part):
    board.thread(part.thread, assemble_file(part.program), group=part.group, cluster=part.cluster)
    board.line_unit(part.unit, group=part.group, cluster=part.cluster, fabric=part.verilog, ctrl=SPI_LINES, txc=8 - 1,
                    div=STEP, psel=0xFFFF)
    board.pin(part.pins[0], line=(part.unit, 0), enable="always", cluster=part.cluster, idle=0)


ADD = {
    "terminal": _terminal,
    "strip": _strip,
    "ethernet": lambda board, part: eth10.add(board, pins=("ui5", "uo0", "uo1"), **part.place),
    "can": lambda board, part: can.add(board, pins=part.pins, rate=500_000, **part.place),
    "i2c": lambda board, part: i2c.add(board, pins=part.pins, role="target", address=SENSOR, speed=400_000,
                                       registers=bytes([21, 128]), **part.place),
}


def build(names):
    """A new board with these protocols, and what each `add` has returned."""
    board, ports = Board(2), {}
    for name in names:
        ports[name] = ADD[name](board, PARTS[name])
    for pin in SLOT_PINS:
        if not any(pin in PARTS[name].pins for name in names):
            board.pin(pin, idle=0, group=PARTS["strip"].group, cluster=PARTS["strip"].cluster)
    return board, ports
