"""What all the cases share: busy neighbours, the programs of examples/ and the verdict of a rate."""
import importlib.util
import sys
from pathlib import Path

from quartet.asm import assemble

from spare import SUM, Work

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HZ = 60_000_000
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
    """Two neighbours of another group that use the bus in every instruction. And the sum of the work of spare.py is 0."""
    if Work.now:
        board.memory(SUM, [0])
    code = assemble(NOISE)
    for thread in threads:
        board.thread(thread, code, data={0: 0, 1: 0}, group=1)


async def verdict(attempt):
    """None if the transfer passes, or why not."""
    try:
        await attempt
    except Exception as error:              # the drivers of the examples have their own classes
        return (str(error) or type(error).__name__).split("\n")[0][:110]
