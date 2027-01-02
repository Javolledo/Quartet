"""Builds and drives verif/flags/run.cpp."""

import atexit
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_binary = os.environ.get("QUARTET_FLAG_RUNNER")


def flag_bit(thread, name):
    """Bit of `name` in SYS.FLAGS for `thread`."""
    if name == "MAIL0":
        return 2 * thread
    if name == "MAIL1":
        return 2 * thread + 1
    unit, kind = name.split(".")
    lu = thread // 2 if unit == "LU" else 1 - thread // 2
    offset = ("TXE", "RXF", "EV0", "EV1").index(kind)
    return 8 + 4 * lu + offset


def mask_for(thread, names):
    value = 0
    for name in names:
        value |= 1 << flag_bit(thread, name)
    return value


def compiled():
    """Path of the compiled runner."""
    global _binary
    if _binary is None:
        folder = tempfile.mkdtemp()
        atexit.register(shutil.rmtree, folder, True)
        _binary = os.path.join(folder, "run_flags")
        model = HERE.parent / "model"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-o", _binary, HERE / "run.cpp", model / "model.cpp", model / "generate.cpp"], check=True)
    return _binary


class Runner:
    """One persistent C++ process comparing clean and dirty runs."""

    def __init__(self, path=None):
        self.process = subprocess.Popen([path or compiled()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def close(self):
        self.process.stdin.close()
        self.process.wait()
        self.process.stdout.close()

    def load(self, words):
        print("P", len(words), *words, file=self.process.stdin)

    def compare(self, thread, seed, clocks, old_mask, partner_mode):
        print("R", thread, seed, clocks, old_mask, partner_mode, file=self.process.stdin, flush=True)
        parts = self.process.stdout.readline().split()
        if parts[0] == "OK":
            return None
        return (int(parts[1]), int(parts[2]), parts[3], int(parts[4]), int(parts[5]))
