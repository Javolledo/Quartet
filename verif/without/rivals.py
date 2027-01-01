"""What all the cases share: busy neighbours, the time that a thread has left, and the verdict of a rate."""
import importlib.util
import os
import sys
from pathlib import Path

from cocotb.triggers import Timer
from common import delay
from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HZ = 60_000_000
SLOT = 4e9 / HZ                         # ns between two instructions of a thread
NOISE = "top: " + "ld r0, [0]\nst r0, [1]\n" * 60 + "jmp top\n"


def example(name, module):
    """A module of examples/`name`, without its `protocol` in the way of ours."""
    folder = ROOT / "examples" / name
    key = f"{name}_{module}"
    if key not in sys.modules:
        sys.path.insert(0, str(folder))
        hidden = sys.modules.pop("protocol", None)
        try:
            spec = importlib.util.spec_from_file_location(key, folder / f"{module}.py")
            sys.modules[key] = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sys.modules[key])
        finally:
            sys.path.remove(str(folder))
            if hidden:
                sys.modules["protocol"] = hidden
    return sys.modules[key]


def busy(board, threads=(2, 3)):
    """Two neighbours of another group that use the bus in every instruction."""
    code = assemble(NOISE)
    for thread in threads:
        board.thread(thread, code, data={0: 0, 1: 0}, group=1)


class Share:
    """Share of its instructions in which a thread does nothing: `nop`, a wait for the line unit, and each turn of a loop that
    only looks and changes nothing outside the registers. A wait for an edge of a pin is not free time: it has to react."""
    FREE, WORK = ("nop", "waite LU"), ("st ", "out ", "in ", "hi ", "lo ", "z ", "signal", "notify", "waitp")

    def __init__(self, chip, program, thread=0):
        self.chip, self.thread = chip, thread
        Share.words = len(program.words)
        listing = program.listing.splitlines()
        self.text = [listing[line - 1].split(";")[0][22:].split(":")[-1].strip() for line in program.lines]
        self.seen = self.spare = 0

    def _turn(self, turn):
        words = [self.text[pc] for pc in turn]
        self.seen += len(words)
        idle = not any(word.startswith(self.WORK) for word in words)
        self.spare += len(words) if idle else sum(word.startswith(self.FREE) for word in words)

    async def run(self):
        base, turn = 0x100 * self.thread, []
        while True:
            pc = self.chip.transport.history()[self.thread] - base
            if 0 <= pc < len(self.text):
                if turn and pc < turn[-1]:                  # a jump back: a turn of a loop is complete
                    self._turn(turn)
                    turn = []
                turn.append(pc)
            await Timer(round(4 * self.chip.period), "ps")

    def percent(self):
        return round(100 * self.spare / max(self.seen, 1))


async def verdict(attempt):
    """None if the transfer passes, or why not."""
    try:
        await attempt
    except Exception as error:              # the drivers of the examples have their own classes
        return (str(error) or type(error).__name__).split("\n")[0][:110]
