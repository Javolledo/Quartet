"""The other end of the port for usb_link.py: fake_board.py under micropython, the model behind it, and the cable to the
client, where the errors go in.

    client - pseudo-terminal - relay - pseudo-terminal - micropython - two pipes - model
"""
import fcntl
import os
import select
import subprocess
import termios
import threading
import time
import tty
from pathlib import Path

from quartet import isa, usb

HERE = Path(__file__).resolve().parent


class Zeros:
    """A chip that takes no time: what is left is the link. It has an ID, for the start."""

    def transfer(self, data):
        return bytes(4) + isa.ID_VALUE.to_bytes(2, "big") if data == bytes((0x70, 0, 0, 0, 0, 0)) else bytes(len(data))


class FakeBoard:
    def __init__(self, mode="", chip=None):
        self.chip = chip or usb._load("model_chip").Chip()
        self.commands = []              # what reached the chip
        self.to_board = self.from_board = None      # faults: bytes -> bytes
        from_board, board_out = os.pipe()
        board_in, to_chip = os.pipe()
        self.pipes = (from_board, to_chip)
        self.master, slave = os.openpty()           # the terminal of micropython
        self._terminal(slave)
        self.process = subprocess.Popen(
            ["micropython", "-X", "heapsize=8M", str(HERE / "fake_board.py"), str(board_out), str(board_in), mode],
            stdin=slave, stdout=slave, stderr=slave, pass_fds=(board_out, board_in), start_new_session=True,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        for fd in (slave, board_out, board_in):
            os.close(fd)
        greeting = b""                  # a Ctrl-C before micropython runs would end it: a board is already running
        while not greeting.endswith(b">>> "):
            assert select.select([self.master], [], [], 5)[0], "micropython does not start"
            greeting += os.read(self.master, 100)
        self.host, self.host_slave = os.openpty()   # the port of the computer
        tty.setraw(self.host_slave)
        self.port = os.ttyname(self.host_slave)
        self.stop, wake = os.pipe()
        self.wake = wake
        self.threads = [threading.Thread(target=self._relay, daemon=True),
                        threading.Thread(target=self._chip, daemon=True)]
        for thread in self.threads:
            thread.start()

    @staticmethod
    def _terminal(fd):
        """Bytes pass as they are, and Ctrl-C is a signal: what the USB port of MicroPython does."""
        flags = termios.tcgetattr(fd)
        flags[0] = 0
        flags[1] = 0
        flags[3] = termios.ISIG | termios.NOFLSH
        flags[6][termios.VMIN], flags[6][termios.VTIME] = 1, 0
        flags[6][termios.VQUIT] = flags[6][termios.VSUSP] = os.fpathconf(fd, "PC_VDISABLE")
        termios.tcsetattr(fd, termios.TCSANOW, flags)

    def _relay(self):
        waiting = {self.master: bytearray(), self.host: bytearray()}
        for fd in waiting:
            os.set_blocking(fd, False)
        while True:
            full = [fd for fd, data in waiting.items() if data and fd >= 0]
            alive = [fd for fd in (self.master, self.host, self.stop) if fd >= 0]
            try:
                readable, writable, _ = select.select(alive, full, [], 0.05)
            except OSError:             # unplugged meanwhile
                continue
            if self.stop in readable:
                return
            for fd in readable:
                try:
                    data = os.read(fd, 4096)
                except OSError:
                    continue
                fault = self.to_board if fd == self.host else self.from_board
                other = self.master if fd == self.host else self.host
                if other >= 0:
                    waiting[other] += fault(data) if fault else data
            for fd in writable:
                try:
                    del waiting[fd][:os.write(fd, waiting[fd])]
                except OSError:
                    pass

    def _chip(self):
        read, write = self.pipes

        def exactly(count):
            data = b""
            while len(data) < count:
                part = os.read(read, count - len(data))
                if not part:
                    raise EOFError
                data += part
            return data

        try:
            while True:
                head = exactly(6)
                data = exactly(head[4] << 8 | head[5])
                self.commands.append(data)
                os.write(write, head + self.chip.transfer(data))
        except (EOFError, OSError):
            pass

    def unplug(self):
        host, self.host = self.host, -1
        time.sleep(0.1)
        os.close(host)
        os.close(self.host_slave)

    def close(self):
        os.write(self.wake, b"x")
        self.threads[0].join()
        self.process.kill()
        self.process.wait()
        self.threads[1].join()
        host = (self.host, self.host_slave) if self.host >= 0 else ()       # unplug() has closed them
        for fd in (self.master, self.stop, self.wake, *host, *self.pipes):
            if fd >= 0:
                os.close(fd)


class Once:
    """A fault in one byte of a stream: drops it, or puts another in its place."""

    def __init__(self, at, new=None):
        self.at, self.new, self.seen, self.done = at, new, 0, False

    def __call__(self, data):
        at, self.seen = self.at - self.seen, self.seen + len(data)
        if self.done or not 0 <= at < len(data):
            return data
        self.done = True
        new = b"" if self.new is None else bytes([self.new if data[at] != self.new else self.new + 1])
        return data[:at] + new + data[at + 1:]
