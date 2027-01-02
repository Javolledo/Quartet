"""The parts of rpi.py that any Linux can run, each with something it must find and something it must not.

    python3 fpga/acorn/pi/linux_check.py            on Linux, as root for others() and holders()
                                                    with two free cores for the recorder

Not here: the counters of a serial port, I2C, MTD erase and lirc_open, which need the hardware."""
import mmap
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
import w1_log  # noqa: E402
import w1_record  # noqa: E402

bad = []


def check(ok, what):
    print("%-4s %s" % ("ok" if ok else "FAIL", what))
    bad.extend([] if ok else [what])


def recorder(folder):
    """w1_record.py in its own process, on a file whose word a loop here changes as Linux changes the wire. This loop may be late too, so
    what it did is taken from its own times."""
    device, now = folder / "levels", time.monotonic_ns
    device.write_bytes(bytes(w1_record.SIZE))
    with open(device, "r+b") as handle:
        levels = memoryview(mmap.mmap(handle.fileno(), w1_record.SIZE)).cast("I")
    drawn, orders, rom = [], [], bytes(range(1, 9))

    def pulse(low, high):
        for level, us in ((0, low), (1, high)):
            before = now()
            levels[w1_record.LEVELS] = level << 3
            drawn.append((before, now(), level))
            while now() < before + 1000 * us:
                pass
    levels[w1_record.LEVELS] = 1 << 3
    wire = rpi.Recorder(3, 20, str(device))
    time.sleep(0.05)                            # its first look comes after "ready"
    for late in (False, True) * 8:
        start = now()
        pulse(500, 30)
        pulse(144, 900)
        for n, one in enumerate(w1_log.order(rom, w1_log.CONVERT)):
            pulse(45 if late and n == 2 else 6 if one == "1" else 60, 64 if one == "1" else 10)
        time.sleep(0.002)
        orders.append((start, now()))
    edges, blind = wire.stop()
    wire.close()
    wrong, right = [], []
    for start, end in orders:
        true, seen = ({what for what, _ in w1_log.converts([e for e in one if start < e[1] and e[0] < end], dark, rom)} for one, dark in ((drawn, []), (edges, blind)))
        if seen == {w1_log.SPOILED} and w1_log.GOOD in true or w1_log.GOOD in seen and w1_log.GOOD not in true:
            wrong.append((true, seen))
        right += seen if seen == true else ()
    check(wire.problem is None and not wrong and min(right.count(w1_log.GOOD), right.count(w1_log.SPOILED)) >= 3,
          "the recorder of the 1-Wire bus: of 16 orders it sees %d good and %d spoiled ones, and none wrong: %s" % (
              right.count(w1_log.GOOD), right.count(w1_log.SPOILED), wrong))
    wire = rpi.Recorder(3, 20, str(folder / "nothing"))
    check("No such file" in wire.problem and wire.stop() == ([], []), "the recorder says why there is no recording")
    wire.close()
    wire = rpi.Recorder(3, 20, str(device))
    wire.close()
    check(wire.process.poll() is not None, "a recorder that is closed has ended")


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

        recorder(folder)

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
