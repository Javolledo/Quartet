"""What every test uses: conditions and their log, undoing, and the few ways in which the Pi is changed.

A test is a function test(rig). It passes if every condition holds and every negative control is noticed."""
import contextlib
import json
import re
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
for folder in ("sw", "sw/demo_board", "fpga/acorn", "examples/uart", "examples/i2c", "examples/spi_flash",
               "examples/linux_board"):
    sys.path.insert(0, str(ROOT / folder))

from acorn import C_ON, C_SEL, GPIO, PINS, WIRES  # noqa: E402 - the path above

HEADER = (3, 4, 8, 9, 10, 11, 14, 15)           # the GPIOs of the four wires and of JTAG
TTY_DEVICE = "/sys/class/tty/ttyAMA0/device"
CHIP_INPUTS = tuple("ui%d" % n for n in range(3, 8))  # the only pins that the chip cannot drive; uio is not one
INPUT_FUNCTIONS = ("ip", "no")                  # of pinctrl; and an alternate function called RXD
PIN_LINE = re.compile(r"^\s*(\d+):\s+(\S+)\s+(?:(dh|dl)\s+)?(pu|pd|pn|--)\s*\|\s*\S+\s*//.*?=\s*(\S+)", re.M)


class Failed(Exception):
    """A step that cannot go on. The test fails with this text."""


class Log:
    """JSON lines and readable text, both written at once: a run that dies leaves what it had."""

    def __init__(self, folder, quiet=False):
        folder.mkdir(parents=True, exist_ok=True)
        self.json = open(folder / "run.jsonl", "a")
        self.text = open(folder / "run.txt", "a")
        self.folder, self.quiet, self.entries = folder, quiet, []

    def add(self, kind, test, text, ok=None, value=None):
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, "test": test, "text": text, "ok": ok,
                 "value": value}
        self.entries.append(entry)
        self.json.write(json.dumps(entry, default=str) + "\n")
        mark = {True: "PASS", False: "FAIL", None: "    "}[ok]
        line = "%s %s %-3s %-9s %s%s" % (entry["time"][11:], mark, test, kind, text,
                                         "" if value is None else "  [%s]" % (value,))
        self.text.write(line + "\n")
        self.json.flush()
        self.text.flush()
        if not self.quiet:
            print(line, flush=True)


@contextlib.contextmanager
def no_interrupts():
    """While things are put back, Ctrl-C and a closed terminal wait."""
    names = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    old = [signal.signal(name, signal.SIG_IGN) for name in names]
    try:
        yield
    finally:
        for name, handler in zip(names, old):
            signal.signal(name, handler)


def parse_pins(text):
    return {int(m[1]): {"function": m[2], "drive": m[3], "pull": m[4], "name": m[5]} for m in PIN_LINE.finditer(text)}


def drives(state):
    """Whether the Pi drives a pin in this state. Anything unknown counts as driving."""
    if state["function"] in INPUT_FUNCTIONS:
        return False
    return not state["name"].startswith("RXD")


class Rig:
    def __init__(self, pi, log, small=False):
        self.pi, self.log, self.small = pi, log, small
        self.name, self.passed, self.controls = "-", True, 0
        self.undos = []
        self._card = self._close_card = None

    # -- conditions -------------------------------------------------------------
    def check(self, ok, text, value=None):
        """A pass condition of PLAN.md."""
        self.passed &= bool(ok)
        self.log.add("condition", self.name, text, bool(ok), value)
        return ok

    def control(self, noticed, text, value=None):
        """A negative control: noticed has to be True."""
        self.passed &= bool(noticed)
        self.controls += 1
        self.log.add("control", self.name, text + (": noticed" if noticed else ": NOT NOTICED"), bool(noticed), value)

    def info(self, text, value=None):
        self.log.add("info", self.name, text, None, value)

    def size(self, full, small):
        """How much of something: all of it on the board, a little in the simulations."""
        return small if self.small else full

    # -- undoing ------------------------------------------------------------------
    def undo(self, function, *args):
        """Register before the change is made: whatever stops the test, it runs. It may run when nothing changed."""
        self.undos.append((function, args))

    def unwind(self):
        with no_interrupts():
            while self.undos:
                function, args = self.undos.pop()
                try:
                    function(*args)
                except Exception as error:      # noqa: BLE001 - one step that fails does not stop the others
                    self.passed = False
                    self.log.add("condition", self.name, "putting back failed", False,
                                 "%s: %s" % (type(error).__name__, error))

    # -- commands ---------------------------------------------------------------------
    def sh(self, *argv, timeout=20, env=None):
        status, text = self.pi.run(list(argv), timeout=timeout, env=env)
        if status:
            raise Failed("%s ended with %d: %s" % (" ".join(argv), status, text.strip()[-500:]))
        return text

    def wait(self, what, function, timeout=10.0):
        """Until function() gives something."""
        end = self.pi.now() + timeout
        while True:
            value = function()
            if value:
                return value
            if self.pi.now() > end:
                raise Failed("no %s after %d s" % (what, timeout))
            self.pi.sleep(0.1)

    def new(self, what, pattern, before, timeout=10.0):
        """The path that appeared since before = set(rig.pi.glob(pattern))."""
        return self.wait(what, lambda: [p for p in self.pi.glob(pattern) if p not in before], timeout)[0]

    # -- the Pi's pins ---------------------------------------------------------------
    def pins(self):
        state = parse_pins(self.sh("pinctrl", "get", ",".join(map(str, HEADER))))
        if sorted(state) != list(HEADER):
            raise Failed("pinctrl get did not say all of GPIO %s" % (HEADER,))
        return state

    def pin_set(self, gpio, *words):
        self.sh("pinctrl", "set", str(gpio), *words)

    def pin_restore(self, gpio, state):
        words = [state["function"]] + ([state["drive"]] if state["drive"] else [])
        self.pin_set(gpio, *words, *([state["pull"]] if state["pull"] != "--" else []))

    def inputs(self, *gpios, pull="pu"):
        """Makes these GPIOs inputs of the Pi until the end of the test."""
        state = self.pins()
        for gpio in gpios:
            self.undo(self.pin_restore, gpio, state[gpio])
            self.pin_set(gpio, "ip", pull)

    def level(self, gpio):
        return int(self.sh("pinctrl", "lev", str(gpio)).split()[0])

    def pi_drive(self, wire, level):
        """The Pi drives a wire. Only onto an input of the chip, or a wire that is not connected."""
        control = self.card.status()["control"]
        number = WIRES.index(wire)
        pin = PINS[control >> C_SEL + 5 * number & 31]
        if control >> C_ON + number & 1 and pin not in CHIP_INPUTS:
            raise Failed("rule 1: the Pi was about to drive %s, which is on %s" % (wire, pin))
        self.pin_set(GPIO[wire], "op", "dh" if level else "dl")

    # -- the chip --------------------------------------------------------------------
    @property
    def card(self):
        if self._card is None:
            self._card, self._close_card = self.pi.open_card()
        return self._card

    def close_card(self):
        """Only one program at a time can hold JTAG."""
        if self._card is not None:
            close, self._card = self._close_card, None
            close()

    def connect(self, wire, pin, open_drain=False):
        """A Pi wire to a pin of the chip, until the end of the test. Rule 1 of PLAN.md."""
        if pin not in CHIP_INPUTS:
            self.not_driven(wire, pin)
        self.undo(self.release, wire)
        self.card.wire(wire, pin, open_drain)

    def not_driven(self, wire, pin):
        state = self.pins()[GPIO[wire]]
        if drives(state):
            raise Failed("rule 1: GPIO%d is %s (%s), so %s cannot go to %s"
                         % (GPIO[wire], state["function"], state["name"], wire, pin))

    def release(self, wire):
        self.card.wire(wire, None)

    def release_all(self):
        for wire in WIRES:
            self.card.wire(wire, None)

    def fresh(self):
        """All wires released and the chip reset: no pin driven, no thread running."""
        self.card.clear()
        self.card.reset()

    def load(self, kinds, board, previous=None, **options):
        self.pi.load(self.card, kinds, board, previous, **options)

    # -- the serial port and the overlays --------------------------------------------
    def uart_device(self):
        """(driver, device) behind ttyAMA0, from the link of the device: never a name that is written here, because the
        Pi has a second UART of the same kind, the console."""
        # .../1f00030000.serial/1f00030000.serial:0/1f00030000.serial:0.0: the serial core sits on the device
        parts = self.pi.realpath(TTY_DEVICE).split("/")
        name = parts[-1].split(":")[0]
        if name not in parts[:-1]:
            raise Failed("no device behind ttyAMA0: %s" % "/".join(parts))
        return self.pi.realpath("/".join(parts[:parts.index(name) + 1]) + "/driver"), name

    def uart_unbind(self):
        """Takes the serial port off GPIO14 and 15 until the end of the test, and makes both inputs."""
        state = self.pins()
        driver, name = self.uart_device()
        for gpio in (14, 15):
            self.undo(self.pin_restore, gpio, state[gpio])
        self.undo(self.uart_bind, (driver, name))   # runs first: binding sets the pin functions again
        self.pi.write(driver + "/unbind", name)
        for gpio in (14, 15):
            self.pin_set(gpio, "ip", "pu")

    def uart_bind(self, device):
        driver, name = device
        if not self.pi.exists(driver + "/" + name):
            self.pi.write(driver + "/bind", name)

    def overlays(self):
        return re.findall(r"^\s*\d+:\s+([\w-]+)", self.sh("dtoverlay", "-l"), re.M)

    def overlay(self, name, *params, folder=None):
        self.undo(self.overlay_remove, name)
        self.sh("dtoverlay", *(["-d", folder] if folder else []), name, *params)

    def overlay_remove(self, name):
        for loaded in self.overlays():
            if loaded in (name, name + "-pi5"):     # a Pi 5 may load the variant of its own under that name
                self.sh("dtoverlay", "-r", loaded)

    def modprobe(self, *modules):
        for module in modules:
            self.sh("modprobe", module)

    def i2c_bus(self, sda, scl, bus=3):
        """i2c-gpio on two GPIOs, as /dev/i2c-<bus>."""
        if self.pi.exists("/sys/bus/i2c/devices/i2c-%d" % bus):
            raise Failed("there is an I2C bus %d already" % bus)
        self.modprobe("i2c-dev", "i2c-gpio")
        self.overlay("i2c-gpio", "i2c_gpio_sda=%d" % sda, "i2c_gpio_scl=%d" % scl, "i2c_gpio_delay_us=10",
                     "bus=%d" % bus)
        self.wait("I2C bus %d" % bus, lambda: self.pi.exists("/sys/bus/i2c/devices/i2c-%d" % bus))

    def i2c_device(self, kind, address, bus=3):
        """Binds the driver of a kind to an address; returns the folder of the device."""
        folder = "/sys/bus/i2c/devices/i2c-%d" % bus
        self.undo(self.i2c_delete, address, bus)
        self.pi.write(folder + "/new_device", "%s 0x%02x\n" % (kind, address))
        return "/sys/bus/i2c/devices/%d-%04x" % (bus, address)

    def i2c_delete(self, address, bus=3):
        if self.pi.exists("/sys/bus/i2c/devices/%d-%04x" % (bus, address)):
            self.pi.write("/sys/bus/i2c/devices/i2c-%d/delete_device" % bus, "0x%02x\n" % address)

    def number(self, path):
        return int(self.pi.read(path).strip())

    # -- the kernel log --------------------------------------------------------------
    def mark(self):
        text = "quartet-test %s %.3f" % (self.name, self.pi.now())
        self.pi.write("/dev/kmsg", text)
        return text

    def kernel_since(self, mark):
        lines = self.sh("dmesg").splitlines()
        for i in range(len(lines) - 1, -1, -1):
            if mark in lines[i]:
                return lines[i + 1:]
        raise Failed("the mark is not in the kernel log any more")
