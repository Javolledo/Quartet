"""The chip on the Acorn, from the Raspberry Pi 5 that carries it: a quartet.link.Link over JTAG.

    import acorn                                   # with sw/ on PYTHONPATH
    with acorn.open_board() as card:
        card.wire("J2", "ui3")                     # Pi transmits on GPIO14, the chip receives on ui3
        card.wire("K2", "uio0")                    # the chip sends on uio0, Pi receives on GPIO15
        card.link.read_word(isa.CHIP, isa.CHIP_ID) # any program that takes a quartet.link.Link works unchanged
        card.hz                                    # clock of the chip in this bitstream: give it to add(hz=...)

The only tool is the OpenOCD of the Pi, with its linuxgpiod driver on the header pins of the P1 cable
(TCK 11, TMS 8, TDI 10, TDO 9). USER1 is the host port of the chip, USER2 the registers of top.sv. The class Card
needs nothing but a function scan(ir, data, bits) -> int, so the simulation of top.sv runs this same file.

A program that wants a Link and nothing else takes the factory link(), for example with --link acorn:link. The wires
come from the environment, and stay as they are without it:

    QUARTET_WIRES="J2=uio0,K2=uio1,J5=uio2,H5=uio3" python3 ...

Command line: `python3 acorn.py id` says what answers, and `python3 acorn.py selftest [stage ...]` runs
sw/demo_board/selftest.py on the virtual pins, and ends with 0 (passed), 1 (failed), or 3 if nothing failed but JTAG was too
slow to measure all. Both release the four wires only for selftest.
`python3 acorn.py release` releases the wires and the configuration flash, and resets the chip. **It has to end with 0 before a
Reset of the Pi or another load of the FPGA:** either of them in the middle of an order would take CS away from the flash guard.

Runs in CPython 3.11.
"""
import atexit
import contextlib
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time

from quartet import isa
from quartet.link import Link, read_frame, to_words

USER1, USER2 = 0x02, 0x03                  # instructions of the Artix-7 TAP
IDCODE = 0x03636093                        # XC7A200T, without the version nibble
VCO_HZ = 1_200_000_000                     # of clock_gen.sv; the chip runs at VCO_HZ / CLK_DIV of the bitstream
# The linuxgpiod driver of OpenOCD has no clock setting: TCK is as fast as the system calls go. top.sv follows up to
# 1.5 MHz at 30 MHz, and twice that at 60 (TDO needs about 8 clocks after the rise of TCK); PLAN.md, T0, measures what the Pi does.

SURE, EDGES = 1 / 64, 40                   # of the self-test over JTAG: see selftest.run() and PLAN.md, T1

WIRES = ("J2", "K2", "J5", "H5")           # pi_io[0] to [3]
GPIO = {"J2": 14, "K2": 15, "J5": 3, "H5": 4}
# What a wire can be connected to, in the order of the selector of wire_matrix.sv
PINS = tuple("uio%d" % n for n in range(8)) + tuple("ui%d" % n for n in range(3, 8)) + tuple(
    "uo%d" % n for n in (0, 1, 4, 5, 6, 7))

# Register of USER2, as acorn_pkg.sv lays it out
REG_W, MAGIC = 168, 0xAC07
C_HOLD, C_SEL, C_ON, C_OD, C_LEVEL, C_DRIVE, C_PULLDN, C_METER, C_FLASH = 0, 1, 21, 25, 29, 42, 50, 58, 61
STATUS = {"magic": (0, 16), "run": (16, 1), "uio": (17, 8), "uio_oe": (25, 8), "uo": (33, 8), "wires": (41, 4),
          "edges": (45, 16), "stamp": (61, 32),
          "control": (93, 61), "clk_div": (154, 8), "flash_on": (162, 1), "flash_ready": (163, 1),
          "flash_closed": (164, 1), "flash_started": (165, 1), "flash_here": (166, 1)}


def spi_to_scan(data):
    """The bytes of one SPI command as the integer of a DR scan: first bit shifted is bit 0, SPI is MSB first."""
    return int("".join("{:08b}".format(byte)[::-1] for byte in reversed(bytes(data))), 2)


def scan_to_spi(value, count):
    """count bytes of MISO from the integer that the scan gave back."""
    return bytes(int("{:08b}".format(value >> 8 * i & 0xFF)[::-1], 2) for i in range(count))


class Card:
    """The registers of top.sv and the host port of the chip. Every change is one scan of USER2."""

    def __init__(self, scan, scans=None):
        """scans: several scans in a row with no more delay than needed, [(ir, data, bits)] -> [int]."""
        self.scan = scan
        self.scans = scans or (lambda items: [scan(*item) for item in items])
        self.link = Link(self.transfer)
        self.pins = Pins(self)
        self.control = None                     # read from the FPGA before the first change
        self.asked = False                      # whether we know that the design is ours

    def _ask(self):
        """Before anything is written: somebody else may have loaded a design since the last test. status() fails then."""
        if not self.asked:
            self.status()

    def transfer(self, data):
        """One command of the host port, as quartet.link.Link asks for it."""
        self._ask()
        return scan_to_spi(self.scan(USER1, spi_to_scan(data), 8 * len(data)), len(data))

    @property
    def hz(self):
        """Clock of the chip in hertz."""
        return VCO_HZ // self.status()["clk_div"]

    def status(self):
        value = self.scan(USER2, 0, REG_W)
        result = {name: value >> at & (1 << width) - 1 for name, (at, width) in STATUS.items()}
        if result["magic"] != MAGIC:
            raise RuntimeError("USER2 answers 0x%04X instead of 0x%04X: is the bitstream loaded?"
                               % (result["magic"], MAGIC))
        self.asked = True
        return result

    def _change(self, at, width, value):
        """The scan of USER2 that changes one field."""
        self._ask()
        if self.control is None:                # what another program left stays
            status = self.status()
            self.control = status["control"] | status["flash_on"] << C_FLASH
        self.control = self.control & ~((1 << width) - 1 << at) | value << at
        return self.control | 1 << REG_W - 1

    def _set(self, at, width, value):
        self.scan(USER2, self._change(at, width, value), REG_W)

    def clear(self):
        """All wires released, virtual drivers off, chip out of reset: the state after the load."""
        self.control = 0
        self._set(C_HOLD, 1, 0)

    def reset(self):
        """Resets the chip. Every register is 0 and the wires stay connected.

        Load the programs and their data again after it. In the chip the memories keep their content, but here they are
        block RAM whose address comes from registers with an asynchronous reset, and a reset in the middle of an access
        can spoil a word (Vivado, REQP-1840)."""
        self._set(C_HOLD, 1, 1)
        self._set(C_HOLD, 1, 0)

    def wire(self, name, pin, open_drain=False):
        """Connects a Pi wire to a pin of the chip, or releases it with pin=None.

        uio pins go both ways and follow the enable of the chip. ui pins only take the wire in. uo pins only drive it;
        open_drain makes such a wire release instead of driving 1."""
        n = WIRES.index(name)
        if pin is not None:
            self._set(C_SEL + 5 * n, 5, PINS.index(pin))
        self._set(C_OD + n, 1, int(open_drain))
        self._set(C_ON + n, 1, int(pin is not None))

    def flash(self, on):
        """Gives the configuration flash of the card to the chip: uio4 is CS, uio5 SCK, uio6 MOSI and ui7 MISO, in SPI
        mode 0. flash_guard.sv lets only orders 9F, 05 and 03 through. After another one it is closed until the next
        load, and `flash_closed` of status() is 1."""
        if on and not self.status()["flash_here"]:
            raise RuntimeError("this bitstream has no way to the flash")
        self._set(C_FLASH, 1, int(on))
        if on and not self.status()["flash_ready"]:     # the spare clocks take 2 us, less than a scan
            raise RuntimeError("the guard of the flash does not start")

    def release(self):
        """Wires and flash released, and the chip reset. Whether the guard has let go of the flash: it has raised CS and is off.
        Only then may the FPGA be loaded again or the Pi be reset."""
        self.clear()
        self.reset()
        status = self.status()              # the guard needs 12 clocks for it, less than a scan
        return not status["flash_on"] and not status["flash_ready"]


class Pins:
    """The pins of the chip from the JTAG side, for sw/demo_board/selftest.py: no wire is needed."""

    def __init__(self, card):
        self.card = card

    def _external(self, name):
        """Number of a pin among uio0-7 and ui3-7: the bit of its level."""
        number = PINS.index(name)
        if number >= PINS.index("uo0"):
            raise ValueError("%s is an output of the chip" % name)
        return number

    def drive(self, name, level):
        number = self._external(name)
        self.card._set(C_LEVEL + number, 1, level)
        if name.startswith("uio"):
            self.card._set(C_DRIVE + number, 1, 1)

    def timed_drive(self, name, level):
        """For the self-test: (time before, time after) a change of a ui pin, with one command to OpenOCD.

        Between the two readings of TIMEL there are four scans and nothing else: JTAG is slow, and CAP comes round after
        65,536 clocks. The first time is never after the edge and the second one never before it."""
        frames = [read_frame(0, isa.sys_address(word), count) for word, count in (("TIMEH", 1), ("TIMEL", 2))]
        high, both = ((USER1, spi_to_scan(frame), 8 * len(frame)) for frame in frames)
        edge = (USER2, self.card._change(C_LEVEL + self._external(name), 1, level), REG_W)
        answers = self.card.scans([high, both, edge, both])
        (first,), (low, high), (low2, high2) = (
            to_words(scan_to_spi(answers[i], len(frame)))[2:] for i, frame in ((0, frames[0]), (1, frames[1]), (3, frames[1])))
        # TIMEH is read right after TIMEL. If it has changed since `first`, TIMEL says when: a small one is from after the change,
        # a large one from before it. Never the moment of the change itself: a CAP stuck at 0 would then look right too often.
        # If TIMEH changes inside the second reading, that time is 65,536 too late: the edge does not count
        return (high - (high != first and low >= 0x8000) & 0xFFFF) << 16 | low, high2 << 16 | low2

    def release(self, name):
        number = self._external(name)
        if name.startswith("uio"):
            self.card._set(C_DRIVE + number, 1, 0)
        else:
            self.card._set(C_LEVEL + number, 1, 0)

    def read(self, name, pull=None):
        n = int(name.lstrip("uio"))
        if name.startswith("uio"):
            if pull is not None:
                self.card._set(C_PULLDN + n, 1, int(pull == "down"))
            return self.card.status()["uio"] >> n & 1
        return self.card.status()["uo"] >> n & 1

    def period_us(self, name, periods):
        """Microseconds that so many periods of a uo pin take, counted in clocks of the FPGA, or None if it stops:
        1000 reads of the status without an edge.

        The mean over at least `periods` periods, scaled to `periods`."""
        self.card._set(C_METER, 3, int(name.lstrip("uo")))
        status = self.card.status()
        seen, hz = status["edges"], VCO_HZ // status["clk_div"]
        first, stale = None, 0                      # stale: reads of the status since the last edge
        while stale < 1000:
            now = self.card.status()
            if now["edges"] == seen:
                stale += 1
                continue
            seen, stale = now["edges"], 0
            if first is None:
                first = now
                continue
            count = (now["edges"] - first["edges"]) & 0xFFFF
            if count >= periods:
                clocks = (now["stamp"] - first["stamp"]) & 0xFFFFFFFF
                return clocks * periods / count * 1e6 / hz
        return None


def header_gpio_chip():
    """Number of the gpiochip of the 40-pin header: 15 with kernel 6.12 on a Pi 5."""
    listing = subprocess.run(["gpiodetect"], capture_output=True, text=True, check=True).stdout
    found = re.search(r"^gpiochip(\d+) \[pinctrl-rp1\]", listing, re.M)
    if not found:
        raise RuntimeError("no pinctrl-rp1 chip in gpiodetect:\n" + listing)
    return int(found[1])


def free_port():
    """A port of this computer that nobody listens on now."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Stranger(RuntimeError):
    """Somebody else's OpenOCD answers where ours should."""


class OpenOcd:
    """An OpenOCD that stays up, spoken to over its Tcl port: scan() is irscan and drscan.

    Somebody else may have an OpenOCD on this computer too, with another board behind it or the same one. So ours gets a free
    port and a word that only it knows, and nothing is sent, not even `shutdown`, unless our own process lives and has said
    that word."""

    TIMEOUT = 600                                   # seconds for one answer: the simulation is slow
    TRIES = int(os.getenv("QUARTET_OPENOCD_TRIES", "100"))      # to reach the port, 0.1 s apart. The simulation needs more

    def __init__(self, port=None, command=("sudo", "openocd"), adapter=None, group=None,
                 idcode=IDCODE):
        """adapter: the lines of OpenOCD that choose another adapter: the simulation, or the Arty with its idcode.
        group=0: its own process group, so that Ctrl-C reaches this program first and it can still release the wires."""
        port = port or free_port()
        self.word = secrets.token_hex(8)
        self.on_pi = adapter is None
        if adapter is None:
            chip = header_gpio_chip()
            adapter = ["bindto 127.0.0.1", "adapter driver linuxgpiod"]
            adapter += ["adapter gpio %s %d -chip %d" % (signal, gpio, chip)
                        for signal, gpio in (("tck", 11), ("tms", 8), ("tdi", 10), ("tdo", 9))]
        setup = ["set quartet_word " + self.word, "tcl_port %d" % port, "gdb_port disabled", "telnet_port disabled", *adapter]
        setup += ["transport select jtag",
                  "jtag newtap xc7 tap -irlen 6 -expected-id 0x%08x -ignore-version" % idcode, "init"]
        arguments = list(command)
        for line in setup:
            arguments += ["-c", line]
        self.log = self._open_log()
        self.process = subprocess.Popen(arguments, stdout=self.log, stderr=subprocess.STDOUT, process_group=group)
        self.ir, self.answers, self.owed = None, bytearray(), 0
        try:
            self._connect(port)
        except BaseException:                       # also Ctrl-C: nothing else would end an OpenOCD of group 0
            self.process.kill()
            self.process.wait(timeout=10)
            raise

    def _open_log(self):
        return tempfile.NamedTemporaryFile(prefix="openocd-", suffix=".log", delete=False)

    def _connect(self, port):
        for _ in range(self.TRIES):                 # until it answers: a forwarded port accepts before that
            self._alive()
            try:
                self.socket = socket.create_connection(("127.0.0.1", port), timeout=self.TIMEOUT)
                try:
                    word = self.command("set quartet_word")
                except (OSError, RuntimeError):
                    self.socket.close()
                    raise
                if word != self.word:
                    self.socket.close()
                    self._alive()
                    raise Stranger("another program answers on the port of our openocd, see %s" % self.log.name)
                break
            except Stranger:
                raise
            except TimeoutError:
                raise RuntimeError("openocd does not answer, see %s" % self.log.name) from None
            except (OSError, RuntimeError):
                self._alive()
                self.answers, self.owed = bytearray(), 0
                time.sleep(0.1)
        else:
            raise RuntimeError("openocd does not open its Tcl port, see %s" % self.log.name)

    def _alive(self):
        if self.process.poll() is not None:
            raise RuntimeError("openocd ended with status %d, see %s" % (self.process.returncode, self.log.name))

    def command(self, text):
        """The answer to this command. Ctrl-C may have cut off the reading of an earlier one: its answer is still to
        come, and is thrown away."""
        self._alive()
        self.socket.sendall(text.encode() + b"\x1a")
        self.owed += 1
        while self.owed:
            end = self.answers.find(b"\x1a")
            if end < 0:
                piece = self.socket.recv(65536)
                if not piece:
                    raise RuntimeError("openocd closed the connection")
                self.answers += piece
                continue
            answer = bytes(self.answers[:end])
            del self.answers[:end + 1]
            self.owed -= 1
        return answer.decode().strip()

    def scan(self, ir, data, bits):
        if ir != self.ir:
            self.ir = None                          # unknown if Ctrl-C cuts the next command off
            self.command("irscan xc7.tap 0x%x" % ir)
            self.ir = ir
        answer = self.command("drscan xc7.tap %d 0x%x" % (bits, data))
        if not re.fullmatch(r"[0-9a-fA-F]+", answer):
            raise RuntimeError("drscan of %d bits: %s" % (bits, answer))
        return int(answer, 16)

    def scans(self, items):
        """As scan() for each (ir, data, bits), in one command. OpenOCD does not read back the capture of the IR meanwhile: over USB
        that would be one more trip each time."""
        script, now = ["set quartet {}", "verify_ircapture disable"], self.ir
        for ir, data, bits in items:
            if ir != now:
                script.append("irscan xc7.tap 0x%x" % ir)
                now = ir
            script.append("lappend quartet [drscan xc7.tap %d 0x%x]" % (bits, data))
        script += ["verify_ircapture enable", "set quartet"]
        self.ir = None                              # unknown if this is cut off
        answers = self.command("; ".join(script)).split()
        if len(answers) != len(items) or not all(re.fullmatch(r"[0-9a-fA-F]+", answer) for answer in answers):
            raise RuntimeError("%d scans: %s" % (len(items), " ".join(answers)))
        self.ir = now
        return [int(answer, 16) for answer in answers]

    def close(self):
        with contextlib.suppress(OSError, RuntimeError):
            self.command("shutdown")
        self.socket.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:           # while it lives nobody else can release the flash
            self.process.kill()
            self.process.wait(timeout=10)
        self.log.close()
        # The JTAG lines go back to inputs, as the pages of fpgas.online ask.
        for gpio in (8, 9, 10, 11) if self.on_pi else ():
            subprocess.run(["sudo", "pinctrl", "set", str(gpio), "ip", "pd"], check=False)


@contextlib.contextmanager
def open_board(clear=False, **options):
    """A Card over OpenOCD. Wires and reset stay as the last program left them; clear=True releases every wire.

    One program at a time: the header lines are taken while it runs."""
    ocd = OpenOcd(**options)
    try:
        card = Card(ocd.scan, ocd.scans)
        card.status()                           # fails if the bitstream is not there
        if clear:
            card.clear()
        yield card
    finally:
        ocd.close()


def link():
    """A quartet.link.Link for the rest of the life of this program. OpenOCD ends with it.

    QUARTET_WIRES, if set, releases all wires and then connects those it names, as NAME=pin."""
    context = open_board()
    card = context.__enter__()
    atexit.register(context.__exit__, None, None, None)
    wires = os.environ.get("QUARTET_WIRES")
    if wires:
        pairs = [item.split("=") for item in wires.split(",")]
        for name in WIRES:
            card.wire(name, None)
        for name, pin in pairs:
            card.wire(name.strip(), pin.strip())
    return card.link


def main(arguments):
    command = arguments[0] if arguments else "id"
    with open_board(clear=command == "selftest") as card:
        if command == "selftest":
            import selftest                         # sw/demo_board, on PYTHONPATH

            options = {"stages": tuple(arguments[1:])} if arguments[1:] else {}
            results = selftest.run(card.link, card.pins, chip_hz=card.hz, sure=SURE, edges=EDGES, **options)
            wrong = [entry for entry in results.values() if not entry["ok"]]
            return 0 if not wrong else 3 if all(entry.get("late", 0) == len(entry["errors"]) > 0 for entry in wrong) else 1
        if command == "release":
            released = card.release()
            print("the wires and the flash are released: a Reset or a load may come" if released
                  else "THE FLASH IS NOT RELEASED: no Reset and no load")
            return int(not released)
        status = card.status()
        print("clock %d Hz, chip ID 0x%04X, SIZE 0x%04X, control 0x%X"
              % (card.hz, card.link.read_word(7, 0), card.link.read_word(7, 1), status["control"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
