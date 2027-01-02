"""The parts of rpi.py that any Linux can run, each with something it must find and something it must not.

    python3 fpga/acorn/pi/linux_check.py            on Linux, as root for others() and holders()

Not here: the counters of a serial port, I2C, MTD erase and lirc_open, which need the hardware."""
import os
import pty
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "sw"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rpi  # noqa: E402 - the paths above

bad = []


def check(ok, what):
    print("%-4s %s" % ("ok" if ok else "FAIL", what))
    bad.extend([] if ok else [what])


def main():
    pi = rpi.Pi()
    check(pi.run(["true"]) == (0, ""), "run: status 0")
    check(pi.run(["false"])[0] == 1, "run: status 1")
    check(pi.run(["no-such-program"])[0] == 127, "run: 127 without the program")
    check(pi.run(["sleep", "5"], timeout=1)[0] == 124, "run: 124 after the time limit")
    check(pi.run(["sh", "-c", "echo $X"], env={"X": "1"})[1] == "1\n", "run: env adds to the environment")
    check(pi.missing(("sh", "no-such-program")) == ["no-such-program"], "missing names the tool that is not there")

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        pi.UPLOADS = str(folder / "Uploads")
        pi.write(str(folder / "file"), "abc")
        check(pi.read(str(folder / "file")) == b"abc" and pi.glob(str(folder / "fi*")) == [str(folder / "file")],
              "write, read and glob")
        node = os.path.relpath(folder / "file", "/dev")
        pi.mtd_write(node, b"xyz")
        check(pi.mtd_read(node, 3) == b"xyz", "mtd_write and mtd_read, on a file")

        check(pi.others(True, set()) == [], "others: nothing on a quiet system")
        stranger = folder / "openocd"
        shutil.copy(shutil.which("sleep"), stranger)
        stranger.chmod(0o755)
        process = subprocess.Popen(["setsid", str(stranger), "30"])
        (folder / "Uploads/theirs").mkdir(parents=True)
        (folder / "Uploads/quartet-acorn").mkdir()
        for name in ("theirs/new.bit", "quartet-acorn/ours", "old.bit"):
            (folder / "Uploads" / name).write_bytes(b"")
        os.utime(folder / "Uploads/old.bit", (time.time() - 7200,) * 2)
        time.sleep(0.2)
        found = pi.others(True, set())
        process.kill()
        process.wait()
        check(len(found) == 2 and "openocd runs" in found[0] and "theirs/new.bit" in found[1],
              "others: another openocd and a fresh file of theirs, not ours nor an old one: %s" % found)
        check(pi.others(True, {os.path.realpath(folder / "Uploads/theirs/new.bit")}) == [], "others: the file we name")


        held = folder / "file"
        process = subprocess.Popen(["tail", "-f", str(held)], stdout=subprocess.DEVNULL)
        time.sleep(0.2)
        check(pi.holders(str(held)) == [process.pid], "holders: the process that has the file open")
        process.kill()
        process.wait()
        check(pi.holders(str(held)) == [], "holders: none after it")

    main_end, other_end = pty.openpty()
    tty = rpi.Tty(os.ttyname(other_end), 115200)
    check(tty.read(0.05) == b"", "tty: nothing to read")
    check(tty.write(b"\x00\r\n\xff") == 4 and os.read(main_end, 16) == b"\x00\r\n\xff", "tty: raw bytes out")
    os.write(main_end, b"\x00\r\n\x03")
    time.sleep(0.1)
    check(tty.read(0.5) == b"\x00\r\n\x03", "tty: raw bytes in")
    tty.close()

    read_end, write_end = os.pipe()
    check(pi.lirc_scancode(read_end, 0.05) is None, "lirc: no scancode in time")
    os.write(write_end, struct.pack("QHHIQ", 1, 0, 9, 0, 0x0408))
    check(pi.lirc_scancode(read_end, 0.5) == 0x0408, "lirc: the scancode of the record")
    print("FAILED: %d" % len(bad) if bad else "all passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
