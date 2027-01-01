"""The chip of the Tiny Tapeout demo board over its USB port, or the C++ model without a board. CPython with pyserial.

    from quartet import usb
    link = usb.link()                  # the board that is plugged in: a quartet.link.Link
    link = usb.link("/dev/ttyACM1")    # a port by name, also from the variable QUARTET_PORT
    link = usb.link("model")           # no board

Nothing is installed on the board and nothing is written to its flash: demo_board/transport.py and demo_board/server.py
are sent to its memory through the raw REPL of MicroPython. The chip keeps running after the script ends.
"""
import atexit
import importlib.util
import os
import time
from pathlib import Path

from quartet.link import Link, LinkError

DEMO = Path(__file__).resolve().parents[1] / "demo_board"
USB_ID = (0x2E8A, 0x0005)               # MicroPython on an RP2040 or RP2350
BANNER = b"raw REPL; CTRL-B to exit\r\n>"
ANSWER_S, TRIES = 1.0, 5                # wait for an answer, and how often a request is sent
START_S = 20.0                          # the SDK reads its tables when it starts
INTERRUPT = b"\x03"                     # Ctrl-C
CHIP_HZ, SPI_HZ = 60000000, 8000000

# Before transport.py: it imports the Link of the computer, which the board does not need
STUB = """import sys
class _Stub:
    Link = staticmethod(lambda transfer: None)
_Stub.link = _Stub
sys.modules["quartet"] = sys.modules["quartet.link"] = _Stub
"""


def _load(name):
    spec = importlib.util.spec_from_file_location("quartet_" + name, DEMO / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


frames = _load("server")


def program(project, hz, baudrate, soft):
    """What the board runs."""
    start = "start(baudrate=%d, soft=%r, hz=%d%s)" % (baudrate, soft, hz,
                                                      "" if project is None else ", project=%r" % project)
    transport, server = [(DEMO / name).read_text() for name in ("transport.py", "server.py")]
    return "\n".join([STUB, transport, 'del sys.modules["quartet"], sys.modules["quartet.link"]',
                      server, start, "serve(transfer)", ""])


def find_port():
    try:
        from serial.tools import list_ports
    except ImportError:
        raise LinkError("pyserial is missing: python3 -m pip install pyserial") from None
    found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == USB_ID]
    if len(found) == 1:
        return found[0]
    if not found:
        raise LinkError("no demo board found. Plug it in with a USB cable that carries data, or name its port: "
                        "link(\"/dev/...\") or QUARTET_PORT. Without a board: link(\"model\") or QUARTET_PORT=model")
    raise LinkError("%d boards with MicroPython: %s. Name one: link(port) or QUARTET_PORT"
                    % (len(found), " ".join(found)))


class Usb:
    """One serial port with the server at its other end."""

    def __init__(self, port):
        try:
            import serial
        except ImportError:
            raise LinkError("pyserial is missing: python3 -m pip install pyserial") from None
        self.name, self.number, self.got = port, 0, bytearray()
        try:
            self.serial = serial.Serial(port, 115200, timeout=0.02, write_timeout=5, exclusive=True)
        except (OSError, ValueError) as error:
            text = str(error)
            if "Errno 13" in text:          # Linux
                why = "no permission: add your user to the group of the port (often dialout) and log in again"
            elif "lock" in text or "busy" in text.lower() or "PermissionError" in text:      # the last one: Windows
                why = "another program has it: end the other script, mpremote, Thonny or the serial monitor"
            else:
                why = "is the board plugged in, and is this its port?"
            raise LinkError("cannot open %s (%s). %s" % (port, text, why)) from None

    # The port, and one error for all that it can raise

    def _gone(self, error):
        self.close(interrupt=False)
        return LinkError("the board is gone from %s (%s). Plug it in and run the script again: the chip has to be "
                         "loaded again" % (self.name, error))

    def _write(self, data):
        if self.serial is None:
            raise LinkError("the port %s is closed" % self.name)
        try:
            self.serial.write(data)
        except Exception as error:      # SerialException, OSError, termios.error
            raise self._gone(error) from None

    def _read(self):
        """Adds what has arrived to self.got, after 20 ms at most."""
        if self.serial is None:
            raise LinkError("the port %s is closed" % self.name)
        try:
            data = self.serial.read(self.serial.in_waiting or 1)
        except Exception as error:
            raise self._gone(error) from None
        self.got += data
        return data

    def _until(self, ending, seconds, what):
        """What arrives before `ending`, which is taken too."""
        end = time.monotonic() + seconds
        while (at := self.got.find(ending)) < 0:
            if time.monotonic() > end:
                raise LinkError("the board on %s does not %s. Unplug it, plug it in and run the script again. It "
                                "said: %r" % (self.name, what, bytes(self.got[-200:])))
            self._read()
        before = bytes(self.got[:at])
        del self.got[:at + len(ending)]
        return before

    # The raw REPL of MicroPython

    def _raw_repl(self):
        """From whatever the board does: the server of a dead script, a program, the prompt."""
        for attempt in range(3):
            self._write(b"\r" + INTERRUPT)
            time.sleep(0.1)             # apart: a second Ctrl-C before the first is served ends some ports
            self._write(INTERRUPT)
            end = time.monotonic() + 1
            while self._read() and time.monotonic() < end:
                pass
            self.got.clear()
            self._write(b"\r\x01")
            try:
                return self._until(BANNER, 2, "answer with its prompt (MicroPython)")
            except LinkError:
                if attempt == 2:
                    raise

    def start(self, code):
        self._raw_repl()
        self._write(b"\x04")            # soft reset: a clean memory
        self._until(b"soft reboot\r\n", 10, "restart MicroPython")
        self._until(BANNER, 10, "come back after the restart")
        data = code.encode()
        for at in range(0, len(data), 256):
            self._write(data[at:at + 256])
            time.sleep(0.005)
        self._write(b"\x04")
        self._until(b"OK", 5, "take the program")
        end = time.monotonic() + START_S
        while True:
            if b"\x04" in self.got:     # the program ended: what follows is its error
                self._until(b"\x04", 1, "")
                self._failed(self._until(b"\x04", 2, "finish its error message").decode(errors="replace"))
            for line in bytes(self.got).split(b"\n")[:-1]:
                answer = frames.unpack(line[line.rfind(b"~") + 1:]) if b"~" in line else None
                if answer and answer[0] == frames.READY:
                    self.got.clear()
                    return
            if time.monotonic() > end:
                raise LinkError("the server did not start on %s within %d s. It said: %r"
                                % (self.name, START_S, bytes(self.got[-300:])))
            self._read()

    def _failed(self, trace):
        last = (trace.strip().splitlines() or ["no message"])[-1]
        if "ttboard" in last:
            why = "This MicroPython has no Tiny Tapeout SDK: flash the firmware of the demo board"
        elif "AttributeError" in last:
            why = "Is the project on the chip of this board? Give its name: link(project=...)"
        else:
            why = "The whole message is above"
            print(trace)
        raise LinkError("the board could not start: %s. %s" % (last, why))

    # Requests

    def transfer(self, data):
        """One command of the host port, as quartet.link.Link asks for it. The chip does it once, or not at all with
        a LinkError."""
        data = bytes(data)
        self.number = self.number % 0xFFFF + 1
        line = frames.pack(frames.TRANSFER, self.number, data)
        if len(line) > frames.LONGEST:
            raise LinkError("a command of %d bytes is too long for one request" % len(data))
        for _ in range(TRIES):
            self._write(line)
            answer = self._answer(ANSWER_S + len(data) / 10000)
            if answer is None:
                continue
            if answer[0] == frames.FAILED:
                raise LinkError("the board failed to send the command to the chip: %s" % answer[2].decode())
            if len(answer[2]) != len(data):
                raise LinkError("the board answered %d bytes for %d" % (len(answer[2]), len(data)))
            return answer[2]
        raise LinkError("no good answer from %s after %d tries: it is not known whether the chip did the command. Run "
                        "the script again" % (self.name, TRIES))

    def _answer(self, seconds):
        """(kind, number, data) of this request, or None to send it again."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            at = self.got.find(b"\n")
            if at < 0:
                self._read()
                continue
            line = bytes(self.got[:at])
            del self.got[:at + 1]
            if b"~" not in line:
                continue
            answer = frames.unpack(line[line.rfind(b"~") + 1:])
            if answer is None or answer[0] == frames.BAD:
                return None
            # An old number is a second answer to an old request. A request echoed by a prompt has another kind.
            if answer[0] in (frames.DONE, frames.FAILED) and answer[1] == self.number:
                return answer
        return None

    def close(self, interrupt=True):
        """Ends the server, so that the prompt of the board is free again. The chip goes on."""
        port, self.serial = getattr(self, "serial", None), None
        if port is None:
            return
        try:
            if interrupt:
                port.write(INTERRUPT)
            port.close()
        except Exception:               # the board went first
            pass


def link(port=None, *, project=None, hz=CHIP_HZ, baudrate=None, soft=False):
    """A quartet.link.Link. project: its name on the shuttle, if not that of transport.py. hz: clock of the chip.
    baudrate: of the SPI port of the host, at most a sixth of hz. soft: plain pins instead of the SPI block.

    The board version starts the chip from reset. link.close() frees the port; the end of the script does it too."""
    port = port or os.environ.get("QUARTET_PORT") or find_port()
    baudrate = baudrate or min(SPI_HZ, hz // 7)
    if port == "model":
        chip = _load("model_chip").Chip(hz=hz, spi_hz=baudrate)
        result = Link(chip.transfer)
        result.close = lambda: None
        return result
    usb = Usb(port)
    try:
        usb.start(program(project, hz, baudrate, soft))
    except BaseException:
        usb.close()
        raise
    atexit.register(usb.close)
    result = Link(usb.transfer)
    result.close = usb.close
    return result
