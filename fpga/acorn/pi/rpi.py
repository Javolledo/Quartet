"""Everything the tests touch on the Raspberry Pi. fake.py has the same methods for the dry run.

Standard library only. The chip is reached through acorn.py and OpenOCD."""
import contextlib
import fcntl
import glob
import json
import os
import platform
import select
import shutil
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import acorn

sys.path.append(str(Path(__file__).resolve().parents[2] / "arty/pi"))
import look  # noqa: E402 - the path above: the same rule for the window of the site

TIOCGICOUNT = 0x545D                            # struct serial_icounter_struct, 20 ints
I2C_SLAVE = 0x0703
MEMERASE = 0x40084D02                           # struct erase_info_user {u32 start, length}
LIRC_SET_REC_MODE, LIRC_SCANCODE = 0x40046912, 8


def busy(name, argv):
    """The program that drives the board, or None, from the name of a process and its command line. The one that reads the flash is
    a Python script: the kernel cuts its name off, and sudo is in front of it."""
    if name in ("openocd", "openFPGALoader", "picocom"):
        return name
    return next((tool for tool in (os.path.basename(word) for word in argv) if tool == "fpgas-acorn-flash"), None)


class Recorder:
    """w1_record.py beside the test. Without it the test goes on, and `problem` says why there is no recording."""
    now = staticmethod(time.monotonic_ns)

    def __init__(self, gpio, seconds, *device):
        self.problem = None
        self.process = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("w1_record.py")), str(gpio), str(seconds), *device],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if not select.select([self.process.stdout], [], [], 5)[0]:
            self.process.kill()
            self.problem = "it does not start in 5 s"
        elif self.process.stdout.readline().strip() != "ready":
            self.problem = "it does not start: %s" % self.process.communicate()[0].strip()[-200:]

    def stop(self):
        """(edges, blind) for w1_log.py."""
        if self.problem:
            return [], []
        try:
            self.process.terminate()
            return json.loads(self.process.communicate(timeout=20)[0])
        except (ValueError, subprocess.TimeoutExpired) as error:
            self.problem = "%s: %s" % (type(error).__name__, str(error)[:200])
            return [], []

    def close(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.communicate()


class Tty:
    """/dev/ttyAMA0, raw 8N1."""

    def __init__(self, path, baud):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        self.saved = termios.tcgetattr(self.fd)
        speed = getattr(termios, "B%d" % baud)
        control = self.saved[6][:]
        control[termios.VMIN] = control[termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSANOW,
                          [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0, speed, speed, control])
        termios.tcflush(self.fd, termios.TCIOFLUSH)

    def write(self, data):
        """How many bytes the kernel took now."""
        if not select.select([], [self.fd], [], 0)[1]:
            return 0
        return os.write(self.fd, data)

    def read(self, timeout=0.0):
        """What is there, after waiting up to timeout for the first byte."""
        if not select.select([self.fd], [], [], timeout)[0]:
            return b""
        return os.read(self.fd, 4096)

    def flush_input(self):
        termios.tcflush(self.fd, termios.TCIFLUSH)

    def counters(self):
        values = struct.unpack("20i", fcntl.ioctl(self.fd, TIOCGICOUNT, bytes(80)))
        return {"frame": values[6], "overrun": values[7], "parity": values[8], "buf_overrun": values[10]}

    def close(self):
        with contextlib.suppress(termios.error):
            termios.tcsetattr(self.fd, termios.TCSANOW, self.saved)
        os.close(self.fd)


class Pi:
    TTY = "/dev/ttyAMA0"

    UPLOADS = "/home/pi/Uploads"

    def __init__(self):
        self.kernel = platform.release()
        os.environ["PATH"] += ":/usr/sbin:/sbin"    # modprobe is there, and a shell of ssh does not look

    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def run(self, argv, timeout=20, env=None):
        """(exit status, stdout and stderr). A status of 124 is the time limit, 127 a missing program."""
        try:
            done = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                                  timeout=timeout, env=None if env is None else {**os.environ, **env})
        except subprocess.TimeoutExpired as error:
            text = error.stdout or ""
            text = text if isinstance(text, str) else text.decode(errors="replace")
            return 124, text + "\ntime limit of %d s" % timeout
        except FileNotFoundError:
            return 127, "%s is not installed" % argv[0]
        return done.returncode, done.stdout

    # -- files ----------------------------------------------------------------
    def read(self, path):
        with open(path, "rb") as handle:
            return handle.read()

    def write(self, path, data):
        with open(path, "wb", buffering=0) as handle:
            handle.write(data.encode() if isinstance(data, str) else data)

    exists = staticmethod(os.path.exists)
    realpath = staticmethod(os.path.realpath)

    def glob(self, pattern):
        return sorted(glob.glob(pattern))

    def missing(self, tools):
        return [tool for tool in tools if not shutil.which(tool)]

    def others(self, ignore_who, own):
        """Signs that somebody else is using the board: a program that drives JTAG or the serial port, a login, or an
        upload of the last hour. own: paths and name prefixes of our files."""
        mine, found = [os.getpid()], []
        while mine[-1] > 1:
            with open("/proc/%d/stat" % mine[-1]) as handle:
                mine.append(int(handle.read().rsplit(")", 1)[1].split()[1]))
        for path in glob.glob("/proc/[0-9]*/comm"):
            with contextlib.suppress(OSError):
                with open(path) as handle:
                    name = handle.read().strip()
                with open(path.replace("/comm", "/cmdline")) as handle:
                    tool = busy(name, handle.read().split("\0"))
                if tool and int(path.split("/")[2]) not in mine:
                    found.append("%s runs, process %s" % (tool, path.split("/")[2]))
        if not ignore_who:
            ours = set()
            for pid in mine:
                for number in (0, 1, 2):
                    with contextlib.suppress(OSError):
                        ours.add(os.readlink("/proc/%d/fd/%d" % (pid, number)))
            who = self.run(["who"])[1]
            windows = set(look.terminals(who)) - set(look.terminals(who, self.nobody_attached()))
            found += ["who: %s (--ignore-who if this is you)" % line
                      for line in who.splitlines() if line not in windows and "/dev/" + line.split()[1] not in ours]
        for folder, _, names in os.walk(self.UPLOADS):
            for name in names:
                path = os.path.join(folder, name)
                top = os.path.relpath(path, self.UPLOADS).split(os.sep)[0]
                with contextlib.suppress(OSError):
                    fresh = time.time() - os.path.getmtime(path) < 3600
                    if fresh and not top.startswith("quartet") and os.path.realpath(path) not in own:
                        found.append("a file of the last hour that is not ours: %s" % path)
        return found

    SOCKETS = "/tmp/tmux-*/*"

    def nobody_attached(self):
        """Whether every tmux of this Pi says that nobody looks at it. Then its windows in `who` are nobody: the site opens one by itself."""
        for path in glob.glob(self.SOCKETS):
            status, text = self.run(["tmux", "-S", path, "list-sessions", "-F", "#{session_attached}"])
            if status and "no server running" not in text or not status and any(line.strip() != "0" for line in text.splitlines()):
                return False
        return True

    def holders(self, path):
        """Programs that have this device open."""
        target, found = os.path.realpath(path), set()
        for link in glob.glob("/proc/[0-9]*/fd/*"):
            with contextlib.suppress(OSError):
                if os.path.realpath(link) == target and int(link.split("/")[2]) != os.getpid():
                    found.add(int(link.split("/")[2]))
        return sorted(found)

    # -- devices --------------------------------------------------------------
    def tty(self, baud):
        return Tty(self.TTY, baud)

    def w1_recorder(self, gpio, seconds):
        return Recorder(gpio, seconds)

    def i2c_read(self, bus, address, write=b"", count=1):
        """Writes `write`, then reads count bytes. OSError if nobody answers."""
        fd = os.open("/dev/i2c-%d" % bus, os.O_RDWR)
        try:
            fcntl.ioctl(fd, I2C_SLAVE, address)
            if write:
                os.write(fd, write)
            return os.read(fd, count)
        finally:
            os.close(fd)

    def mtd_read(self, node, count):
        fd = os.open("/dev/" + node, os.O_RDONLY)
        try:
            return os.pread(fd, count, 0)
        finally:
            os.close(fd)

    def mtd_erase(self, node, length):
        fd = os.open("/dev/" + node, os.O_RDWR)
        try:
            fcntl.ioctl(fd, MEMERASE, struct.pack("II", 0, length))
        finally:
            os.close(fd)

    def mtd_write(self, node, data):
        fd = os.open("/dev/" + node, os.O_RDWR)
        try:
            if os.pwrite(fd, data, 0) != len(data):
                raise OSError("short write to %s" % node)
        finally:
            os.close(fd)

    def lirc_open(self, node):
        fd = os.open("/dev/" + node, os.O_RDONLY | os.O_NONBLOCK)
        fcntl.ioctl(fd, LIRC_SET_REC_MODE, struct.pack("I", LIRC_SCANCODE))
        return fd

    def lirc_scancode(self, fd, timeout):
        """The next decoded scancode, or None. struct lirc_scancode: time, flags, protocol, keycode, scancode."""
        if not select.select([fd], [], [], timeout)[0]:
            return None
        return struct.unpack("QHHIQ", os.read(fd, 24))[4]

    lirc_close = staticmethod(os.close)

    # -- the chip -------------------------------------------------------------
    def open_card(self):
        """(acorn.Card, close). Its own process group: Ctrl-C must not kill OpenOCD before the wires are released."""
        ocd = acorn.OpenOcd(command=("openocd",), group=0)
        ocd.socket.settimeout(30)
        return acorn.Card(ocd.scan, ocd.scans), ocd.close

    def selftest(self, card, chip_hz, stages, log):
        import selftest                             # sw/demo_board

        return selftest.run(card.link, card.pins, chip_hz=chip_hz, stages=stages, log=log)

    def load(self, card, kinds, board, previous=None, longest=None, link=None):
        """kinds: what the board does, for the dry run, which has no threads to run it."""
        plan = board.plan() if previous is None else board.plan(previous=previous)
        plan.apply(link or card.link, longest)
