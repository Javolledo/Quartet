"""The driver of an example as it is, or a copy of the example with an error planted on purpose (QUARTET_PLANT)."""
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile

from cocotb.simtime import get_sim_time

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sessions = load("sessions", HERE / "common.py")         # by its path: the bench has another module called common

if os.getenv("TELL"):                                   # each note at once: a fight on a wire ends the simulation without a word
    _note = sessions.Session.note

    def note(self, text):
        print(f"   {get_sim_time('us'):.1f} us: {text}", flush=True)
        _note(self, text)

    sessions.Session.note = note


def driver(name, plants, file=None):
    """examples/<name>/<file or name>.py. plants: {error: (file, text that is there once, what goes in its place)}, or several
    texts as two tuples. An error whose file is None is of the device, and the session itself plants it."""
    folder = HERE.parents[1] / "examples" / name
    if sessions.PLANT and sessions.PLANT not in plants:
        raise ValueError(f"no planted error is called {sessions.PLANT}: {', '.join(plants)}")
    if sessions.PLANT and plants[sessions.PLANT][0]:
        where, old, new = plants[sessions.PLANT]
        copy = Path(tempfile.mkdtemp(prefix="planted-")) / name
        shutil.copytree(folder, copy, ignore=shutil.ignore_patterns("__pycache__", "protocol.py"))
        text = (copy / where).read_text()
        for before, after in zip(old, new) if isinstance(old, tuple) else ((old, new),):
            if text.count(before) != 1:
                raise ValueError(f"{sessions.PLANT}: the text to break is {text.count(before)} times in {where}")
            text = text.replace(before, after)
        (copy / where).write_text(text)
        folder = copy
    return load(file or name, folder / f"{file or name}.py")


def raises(error, function, *args, **kw):
    try:
        function(*args, **kw)
    except error:
        return True
    return False


def cut(link, after, function, *args, **kw):
    """Runs a call of a driver, and the computer interrupts it before transfer number `after`. True if it came so far."""
    real, left = link.transfer, [after]

    def transfer(frame):
        if not left[0]:
            raise KeyboardInterrupt
        left[0] -= 1
        return real(frame)

    link.transfer = transfer
    try:
        return raises(KeyboardInterrupt, function, *args, **kw)
    finally:
        link.transfer = real


async def clear_memory(chip, clusters):
    """Only for the RTL: its memory has no value before somebody writes it, and the host of the sessions reads at any address."""
    if os.getenv("CHIP") == "rtl":
        for cluster in range(clusters):
            for address in range(0, 0x400, 64):
                await chip.write(cluster, address, [0] * 64)
