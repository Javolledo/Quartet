"""One chip is the whole board: six protocols at the same time, and one of them is replaced while the rest keep running.

    desk = build()                                  # USB, I2C, CAN, PS/2, LIN and a UART
    desk.board.plan().apply(link)
    serial = desk.driver("usb", link)               # the class of each example, for the host computer

    other = add(desk, "eth")                        # 10BASE-T in the place of the UART
    other.board.plan(previous=desk.board).apply(link, longest=16)       # the other tasks go on using the link
"""
import sys
from pathlib import Path

from quartet import isa
from quartet.board import Board

EXAMPLES = Path(__file__).resolve().parent.parent
FOLDERS = ("usb_full", "i2c", "can", "ps2", "lin", "uart_messages", "eth10")
sys.path += [str(EXAMPLES / name) for name in FOLDERS if str(EXAMPLES / name) not in sys.path]

import can
import eth10
import i2c
import lin
import ps2
import uart_messages
import usb_full

SENSOR = 0x48                       # address of our I2C sensor
# Data memory of the slot, outside the page of its thread: the half of the LIN page that LIN does not use.
RING, TO_SEND = (0x380, 64), (0x3C0, 64)
# The frames of Modbus RTU, cut by a silence of 3 characters. At this rate the standard asks for longer silences.
MESSAGES = dict(baud=115_200, parity="even", crc=True, timeout=33, gap=38.5, maximum=64)

# Who has what. Each protocol is a group of its own: cluster, threads, group, pins, and the settings of its example.
PLACES = {
    "usb": (usb_full, dict(cluster=0, threads=(0, 1, 2), group=0, pins=("uio0", "uio1"), attach="uo5")),
    "i2c": (i2c, dict(cluster=0, threads=(3,), group=1, pins=("uio2", "uio3"), role="target", address=SENSOR,
                      speed=400_000)),
    "can": (can, dict(cluster=1, threads=(0,), group=0, pins=("ui4", "uio7"), rate=500_000)),
    "ps2": (ps2, dict(cluster=1, threads=(1,), group=1, pins=("uio4", "uio5"), role="keyboard")),
    "lin": (lin, dict(cluster=1, threads=(3,), group=3, pins=("uio6",), role="commander", baud=19_200)),
    # The slot: one of these two
    "uart": (uart_messages, dict(cluster=1, threads=(2,), group=2, pins=("uo4", "ui3"), rx=RING, tx=TO_SEND, **MESSAGES)),
    "eth": (eth10, dict(cluster=1, threads=(2,), group=2, pins=("ui5", "uo0", "uo1"))),
}
STAY = ("usb", "i2c", "can", "ps2", "lin")
SLOT = ("uart", "eth")
SLOT_CLUSTER, SLOT_THREAD, SLOT_UNIT, SLOT_GROUP = 1, 2, 1, 2
SLOT_PINS = {"uart": {"uo4": 1}, "eth": {"uo0": 0, "uo1": 0}}       # and their level while the protocol is away


class Desk:
    """A set-up of the chip, and what each add() returned."""

    def __init__(self, board, ports):
        self.board, self.ports = board, ports

    def driver(self, name, link):
        """The object of the example `name` that the host computer talks to."""
        where, port = PLACES[name][1], self.ports[name]
        place = {"thread": where["threads"][0], "cluster": where["cluster"]}
        return {"usb": lambda: usb_full.Serial(link, port), "i2c": lambda: i2c.I2cSensor(link, **place),
                "can": lambda: can.Can(link, port), "ps2": lambda: ps2.Ps2Keyboard(link, **place),
                "lin": lambda: lin.LinCommander(link, **place), "uart": lambda: uart_messages.Messages(link, port),
                "eth": lambda: eth10.Ethernet(link, port)}[name]()


def _put(desk, name):
    library, settings = PLACES[name]
    desk.ports[name] = library.add(desk.board, **settings)


def _rest(board, present=None):
    """What the slot keeps while its protocols are away. The output pins hold the level of a quiet line, because a UART
    line that goes low is a break. The memory stays in the group of the slot from the first load on, because half of it
    is in the page of a neighbour, and that cannot change while the neighbour runs."""
    for name in SLOT:
        if name != present:
            for pin, level in SLOT_PINS[name].items():
                board.pin(pin, idle=level, group=SLOT_GROUP, cluster=SLOT_CLUSTER)
    if present != "uart":
        for address, size in (RING, TO_SEND):
            board.memory(address, size=size, group=SLOT_GROUP, cluster=SLOT_CLUSTER)


def build(names=(*STAY, "uart")):
    """A new board with these protocols, one of SLOT at most."""
    desk = Desk(Board(2), {})
    for name in names:
        _put(desk, name)
    _rest(desk.board, next((name for name in names if name in SLOT), None))
    return desk


def _without_slot(desk):
    board = desk.board.copy()
    board.drop_thread(SLOT_THREAD, cluster=SLOT_CLUSTER)
    board.drop_line_unit(SLOT_UNIT, cluster=SLOT_CLUSTER)
    for pins in SLOT_PINS.values():
        for pin in pins:
            board.drop_pin(pin)
    for address, _ in (RING, TO_SEND):
        board.drop_memory(address, cluster=SLOT_CLUSTER)
    return Desk(board, {name: port for name, port in desk.ports.items() if name not in SLOT})


def add(desk, name):
    """A copy of the board with one protocol more. One of SLOT takes the place of the other."""
    if name not in SLOT:
        new = Desk(desk.board.copy(), dict(desk.ports))
        _put(new, name)
        return new
    new = _without_slot(desk)
    _put(new, name)
    _rest(new.board, name)
    return new


def words_of(name):
    """(program words, words of data memory that belong to its group)"""
    board, where = build((*STAY, name if name in SLOT else "uart")).board, PLACES[name][1]
    cluster = where["cluster"]
    groups = board._image().memgrp[cluster]
    used = {2 * t + half for t in range(isa.N_THREAD) if (cluster, t) in board._threads for half in (0, 1)}
    blocks = sum(groups >> 2 * block & 3 == where["group"] for block in used)
    return sum(len(board._threads[cluster, t]["words"]) for t in where["threads"]), blocks * isa.BLOCK_WORDS


def table():
    """The table of README.md: who has what."""
    lines = ["| Protocol | Cluster | Group | Threads | Line units | Pins | Program words | Data words |",
             "|---|---|---|---|---|---|---|---|"]
    for name, (library, where) in PLACES.items():
        library.add(alone := Board(2), **where)
        pins = (*where["pins"], *([where["attach"]] if "attach" in where else ()))
        lines.append("| %s | %d | %d | %s | %s | `%s` | %d | %d |" % (
            name, where["cluster"], where["group"], ", ".join(map(str, where["threads"])),
            ", ".join(str(unit) for _, unit in sorted(alone._units)) or "none", " ".join(pins), *words_of(name)))
    return lines


if __name__ == "__main__":
    print("\n".join(table()))
