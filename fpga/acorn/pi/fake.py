"""The Raspberry Pi of the dry run: pinctrl, dtoverlay, the few files of sysfs and the devices that the tests use,
on a clock of its own. The chip behind it is fakechip.py.

What it is good for: the order of the steps, the putting back after an error in any of them, and that an error planted
on purpose (FAULTS) makes its test fail. It says nothing about the real drivers, the timing or the wires."""
import fnmatch
import hashlib
import random
import struct
import signal
import threading
import time

import bitstreams
import board as lb
import w1_log
from acorn import C_FLASH, Card, GPIO
from fakechip import GUARD_HOLDS, FakeChip
from quartet import isa

# name of the fault: (test that it has to make fail, what is wrong)
FAULTS = {
    "already-loaded": ("T0", "the card answers before the load"),
    "wrong-file": ("T0", "the bitstream is not in the table"),
    "held": ("T0", "the table says that the bitstream must not be loaded yet"),
    "other-clock": ("T0", "the chip runs at another clock than the table says"),
    "no-done": ("T0", "the loader ends with done 0"),
    "slow-clock": ("T0", "TIME advances 1 MHz too slowly"),
    "wrong-bit": ("T0", "one bit of the data memory of cluster 1 is wrong"),
    "selftest": ("T1", "one stage of the self-test fails"),
    "selftest-deaf": ("T1", "deadline passes although the clock is said to be twice as fast"),
    "visitor": ("T2", "somebody else loads a design after T1"),
    "stuck-wire": ("T2", "H5 is stuck at 0"),
    "pin-stuck": ("T2", "GPIO14 stays a transmitter whatever pinctrl sets"),
    "no-release": ("T2", "a wire that is released stays connected"),
    "uart-drop": ("T3", "one byte to the Pi is lost"),
    "uart-deaf": ("T3", "bytes arrive whatever the rate of the Pi"),
    "temp-off": ("T4", "one temperature is half a degree off"),
    "i2c-ghost": ("T4", "address 0x51 answers"),
    "flash-bit": ("T5", "one bit of the MTD device is wrong"),
    "flash-alive": ("T5", "the flash answers with its thread stopped"),
    "other-flash": ("T5", "the driver reads another ID"),
    "w1-crc": ("T6", "one read of the thermometer has a bad CRC"),
    "check-fails": ("T7", "check.py exits 1"),
    "rtc-slow": ("T7", "the DS1307 runs at half speed"),
    "dht-wrong": ("T7", "one read of the DHT11 is wrong"),
    "ir-lost": ("T8a", "one scancode does not arrive"),
    "swap-disturbs": ("T8a", "one read of the memory fails"),
    "w1-missed": ("T8a", "the chip does not carry out one good Convert T"),
    "w1-stale": ("T8a", "the chip counts one Convert T and keeps the old temperature"),
    "w1-blind": ("T8a", "one order is lost, and the recording was blind in the bit that Linux spoiled"),
    "w1-liar": ("T8a", "one order is lost, and the recording shows every order spoiled"),
    "w1-no-record": ("T8a", "one order is lost, and there is no recording"),
    "old-sensor": ("T8b", "the old address still answers"),
    "slow-jtag": ("T8b", "JTAG falls to 60 kHz after its rate was measured"),
    "card-flash-wel": ("T9", "a write is allowed in the flash of the card before we come"),
    "card-flash-wip": ("T9", "a write goes on in the flash of the card when we come"),
    "card-flash-id": ("T9", "the flash of the card gives another identity"),
    "card-flash-late": ("T9", "the data of the flash comes back 20 ns later than it may"),
    "card-flash-on": ("T9", "the flash answers with the pads released"),
    "card-flash-bit": ("T10", "one bit of one block is wrong"),
    "card-flash-easy": ("T10", "the early sample reads right data"),
    "card-flash-far": ("T11", "one bit of the image after the blocks is wrong"),
    "guard-open": ("T12", "the guard lets order 35 through"),
    "guard-forgets": ("T12", "the guard opens again when the pads go off and on"),
    "somebody": (None, "another openocd runs: nothing starts"),
    "no-tool": (None, "openFPGALoader is not installed: nothing starts"),
}
LEFT = "flash-left"                             # a run that was killed has left our design there, with the flash in hand
SPOILED = "w1-spoiled"                          # not a fault of the chip: Linux makes one bit of Convert T too long. T8a passes, and says so
LATE = "selftest-late"                          # not a fault of a test: JTAG is too slow for the check of CAP
CARD_FLASH = random.Random(9000).randbytes(0x400000 + 2_281_320)    # what the flash of the card holds here
FUNCTIONS = {14: "TXD0", 15: "RXD0"}
# As read on a free board of welland on 1 January 2027.
CONSOLE_DRIVER = "/sys/bus/amba/drivers/uart-pl011"        # the console's UART is there: nobody touches it
PCIE = "/sys/bus/pci/devices/0001:01:00.0"
I2C = "/sys/bus/i2c/devices"


class Injected(Exception):
    """The error that dry.py puts into one step."""


class FakeTty:
    def __init__(self, pi, baud):
        self.pi, self.baud, self.input = pi, baud, bytearray()
        self.open = True

    def write(self, data):
        taken = data[:max(0, 4096 - len(self.pi.chip.to_chip))]
        uart = self.pi.chip.kind("uart")
        right = uart and (int(uart.split(":")[1]) == self.baud or self.pi.fault("uart-deaf"))
        if self.pi.on_uart(14):
            self.pi.chip.to_chip += taken if right else bytes(b ^ 0x5A for b in taken)
        return len(taken)

    def read(self, timeout=0.0):
        if not self.input and timeout:
            self.pi.sleep(timeout)
        got = bytes(self.input)
        self.input.clear()
        return got

    def flush_input(self):
        self.input.clear()

    def counters(self):
        return {"frame": 0, "overrun": 0, "parity": 0, "buf_overrun": 0}

    def close(self):
        self.open = False


class FakeRecorder:
    """The 1-Wire bus as Linux drives it, on a clock that moves only when there is an order."""

    def __init__(self, pi):
        self.pi, self.ns, self.edges, self.blind = pi, 1_000_000, [], []
        self.problem = "no such device" if pi.fault("w1-no-record") else None

    def now(self):
        self.ns += 1000
        return self.ns

    def pulse(self, low, high):
        for level, us in ((0, low), (1, high)):
            self.edges.append((self.ns - 700, self.ns + 700, level))
            self.ns += round(1000 * us)

    def order(self, command, late=None, blind=False):
        """Reset, presence, Match ROM and the command. late: this bit, a 1, is low for 40 us. blind: the recorder does not see that bit."""
        self.pulse(500, 30)
        self.pulse(144, 900)
        for n, one in enumerate(w1_log.order(lb.ds18b20_rom(), command)):
            if blind and n == late:
                self.blind.append((self.ns, self.ns + 70_000))
                self.ns += 70_000
            else:
                self.pulse(40 if n == late else 6.5 if one == "1" else 60.5, 64 if one == "1" else 10)
        for _ in range(w1_log.SCRATCHPAD if command == w1_log.READ else 0):
            self.pulse(6.5, 64)
        self.ns += 1_000_000

    def stop(self):
        self.pi.recorder = None
        return ([], []) if self.problem else (self.edges, self.blind)

    def close(self):
        self.pi.recorder = None


class FakePi:
    TTY = "/dev/ttyAMA0"
    kernel = "6.12.119+rpt-rpi-v8"

    def __init__(self, faults=(), stop_at=None, stop_with=Injected, hz=30_000_000):
        """stop_at: the n-th change of the state of the Pi raises stop_with, after the change."""
        unknown = set(faults) - set({*FAULTS, SPOILED, LATE, LEFT, GUARD_HOLDS})
        if unknown:
            raise ValueError("no fault %s" % " ".join(unknown))
        self.faults, self.stop_at, self.stop_with = set(faults), stop_at, stop_with
        self.t, self.scans, self.bits, self.changes = 1000.0, 0, 0, 0
        self.lock = threading.RLock()
        self.pins = {gpio: ["ip", None, "pu"] for gpio in (2, 3, 4)}
        self.pins.update({14: ["a4", None, "pn"], 15: ["a4", None, "pu"]})
        self.pins.update({gpio: ["ip", None, "pd"] for gpio in (8, 9, 10, 11)})
        self.overlays, self.devices, self.kmsg = ["fpgas-cam-lens"], {}, []
        self.tty_open = None
        self.recorder = None                                # of the 1-Wire bus, while T8a has one
        self.card_open, self.pcie = False, True
        self.swapped = False                                # the infrared receiver has been loaded once
        self.rtc = None                                     # (seconds set, clock of the Pi then)
        self.counted = {}
        self.reference = CARD_FLASH
        self.chip = FakeChip(self, hz)
        self.chip.loaded = "already-loaded" in faults or LEFT in faults
        self.chip.control = (LEFT in faults) << C_FLASH
        self.at_scan = None                                 # (n, function): what happens at the n-th scan with the flash in hand
        self.ignored = False                                # a signal came while signals wait
        self.dead, self.no_more = False, False              # OpenOCD has died; and no other one starts

    def initial(self):
        """The state that a run has to leave behind."""
        pins = {gpio: list(state) for gpio, state in self.pins.items()}
        tty = bool(self.tty_open and self.tty_open.open)
        return pins, list(self.overlays), self.card_open, sorted(self.devices), tty

    def on_uart(self, gpio):
        return self.pins[gpio][0] == "a4"

    def fault(self, name):
        return name in self.faults

    def once(self, name):
        """True the second time that a fault with one wrong answer is asked."""
        self.counted[name] = self.counted.get(name, 0) + 1
        return name in self.faults and self.counted[name] == 2

    def changed(self):
        """Called after each change of the Pi's state. stop_at: raise after that change, once."""
        self.changes += 1
        if self.stop_at is None or self.changes < self.stop_at:
            return
        if self.stop_with is KeyboardInterrupt and signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
            return                                  # no Ctrl-C while things are put back
        self.stop_at = None
        raise self.stop_with("injected at change %d" % self.changes)

    def scanned(self):
        """Called in each scan, before anything of it has happened."""
        if self.dead:
            raise RuntimeError("openocd ended with status 1")
        if self.at_scan and self.chip.flash_scans == self.at_scan[0]:
            (_, happens), self.at_scan = self.at_scan, None
            happens()

    def missing(self, tools):
        gone = {"ir-keytable"} | ({"openFPGALoader"} if self.fault("no-tool") else set())
        return [tool for tool in tools if tool in gone]

    def others(self, ignore_who, own):
        return ["openocd runs, process 812"] if self.fault("somebody") else []

    def bitstream(self, folder):
        """A file that is in the table as far as the dry run can: the table has this one and nothing else."""
        path = folder / "fake.bit"
        path.write_bytes(b"fake bitstream\n")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        planned = "0" * 64 if self.fault("wrong-file") else digest
        hz = self.chip.hz // 2 if self.fault("other-clock") else self.chip.hz
        held = "a reason" if self.fault("held") else ""
        bitstreams.TABLE = (bitstreams.Bitstream(path.name, planned, hz, held),)
        return path

    # -- time ---------------------------------------------------------------
    def now(self):
        return self.t

    def advance(self, seconds):
        if threading.current_thread() is not threading.main_thread():
            return                                          # a loop beside the test does not move the fake clock
        with self.lock:
            self.t += seconds
            self.chip.advance(seconds)

    def sleep(self, seconds):
        time.sleep(0.0005)                                  # the loops beside the test get their turn
        self.advance(seconds)

    def from_chip(self, byte, baud):
        tty = self.tty_open
        if not (tty and tty.open and self.on_uart(15)):
            return
        if self.once("uart-drop") and baud == 460800:
            return
        if baud != 460800:
            self.counted.pop("uart-drop", None)
        tty.input.append(byte if tty.baud == baud or self.fault("uart-deaf") else byte ^ 0x5A)

    # -- pins ------------------------------------------------------------------
    def spi_outputs(self):
        return (3, 14, 4) if "quartet-spi" in self.overlays else ()

    def pi_side(self, gpio):
        """(the level that the Pi drives, or None; its pull)."""
        function, drive, pull = self.pins[gpio]
        if gpio in self.spi_outputs():
            return 0, pull
        if function == "op":
            return int(drive == "dh"), pull
        if function.startswith("a") and not FUNCTIONS.get(gpio, "?").startswith("RXD"):
            return 1, pull
        return None, pull

    def pinctrl(self, argv):
        if argv[1] == "get":
            lines = []
            for gpio in map(int, argv[2].split(",")):
                function, drive, pull = self.pins[gpio]
                name = {"ip": "input", "op": "output", "no": "none"}.get(function, FUNCTIONS.get(gpio, "ALT"))
                lines.append("%2d: %-5s %s%s | hi // GPIO%d = %s" % (gpio, function, drive + " " if drive else "", pull,
                                                                    gpio, name))
            return 0, "\n".join(lines) + "\n"
        if argv[1] == "lev":
            gpio = int(argv[2])
            wire = next(w for w, g in GPIO.items() if g == gpio)
            return 0, "%d\n" % self.chip.wires.level(wire)
        gpio = int(argv[2])
        if not (self.fault("pin-stuck") and gpio == 14):
            state = self.pins[gpio]
            for word in argv[3:]:
                if word in ("dh", "dl"):
                    state[1] = word
                elif word in ("pu", "pd", "pn"):
                    state[2] = word
                else:
                    state[0] = word
                    state[1] = None
        self.chip.wires.check()
        self.changed()
        return 0, ""

    # -- commands ------------------------------------------------------------------
    def run(self, argv, timeout=20, env=None):
        self.advance(0.005)
        tool = argv[0]
        if tool == "pinctrl":
            return self.pinctrl(argv)
        if tool == "dtoverlay":
            return self.dtoverlay(argv)
        if tool == "gpiodetect":
            return 0, "gpiochip15 [pinctrl-rp1] (54 lines)\ngpiochip15 [pinctrl-rp1] (54 lines)\n"
        if tool == "openFPGALoader":
            return self.load_fpga()
        if tool == "dmesg":
            return 0, "".join("[1.0] %s\n" % line for line in self.kmsg)
        if tool == "hwclock":
            self.rtc = (1_800_000_000, self.t)
            return 0, ""
        if tool == "python3":
            return self.python(argv, env)
        if tool == "systemctl":
            return 3, "inactive\n"
        return 0, ""                                        # modprobe, dtc

    def load_fpga(self):
        if self.chip.control >> C_FLASH & 1:
            self.chip.wires.fights.append("the FPGA was loaded with the flash in hand")
        if self.pcie:
            return 1, "the Pi reboots: the card is still on the PCIe bus"
        for gpio in (8, 10, 11):
            self.pins[gpio] = ["op", "dl", "pd"]
        self.changed()
        self.advance(95)
        done = 0 if self.fault("no-done") else 1
        self.chip.loaded = bool(done)
        return 0, "Load SRAM\nir: 1 isc_done 1 isc_ena 0 init 1 done %d\n" % done

    def python(self, argv, env):
        if argv[1].endswith("acorn.py") and argv[2] == "id":
            if self.chip.loaded:
                return 0, "clock %d Hz, chip ID 0x5112, SIZE 0x0102\n" % self.chip.hz
            return 1, "RuntimeError: USER2 answers 0x0000 instead of 0xAC07: is the bitstream loaded?\n"
        if argv[1].endswith("acorn.py"):
            good = 11 if self.fault("selftest") or self.fault(LATE) else 12
            self.advance(60)
            return 3 if self.fault(LATE) else int(good < 12), "%d of 12 stages passed\n" % good
        assert argv[1].endswith("check_at_hz.py")
        self.advance(20)
        self.overlays.append("w1-gpio")                     # a program that leaves something: restore() has to see it
        self.changed()
        self.overlays.remove("w1-gpio")
        return (1, "SUMMARY: 5/6 passed\n") if self.fault("check-fails") else (0, "SUMMARY: 6/6 passed\n")

    def selftest(self, card, chip_hz, stages, log):
        deaf = self.fault("selftest-deaf")
        if self.fault("visitor"):
            self.chip.loaded = False
        return {"host": {"ok": True, "errors": []},
                "deadline": {"ok": chip_hz == self.chip.hz or deaf, "errors": [] if deaf else ["the period is twice"]}}

    def dtoverlay(self, argv):
        words = argv[1:]
        if words[0] == "-l":
            if not self.overlays:
                return 0, "No overlays loaded\n"
            return 0, "Overlays (in load order):\n" + "".join("%d:  %s\n" % e for e in enumerate(self.overlays))
        if words[0] == "-r":
            if words[1] not in self.overlays:
                return 1, "overlay %s is not loaded" % words[1]
            self.overlays.remove(words[1])
            name = words[1].removesuffix("-pi5")
            for key, owner in list(self.devices.items()):
                if owner == name:
                    del self.devices[key]
            self.changed()
            return 0, ""
        if words[0] == "-d":
            words = words[2:]
        name, params = words[0], dict(p.split("=") for p in words[1:])
        needs = {"quartet-spi": (3, 4, 14, 15), "i2c-gpio": (int(params.get("i2c_gpio_sda", 0)),
                 int(params.get("i2c_gpio_scl", 0)))}.get(name, ())
        if any(self.on_uart(gpio) for gpio in set(needs) & {14, 15}):
            return 1, "two functions on one pin"
        self.swapped |= words[0] == "gpio-ir"
        self.overlays.append(name + ("-pi5" if name == "w1-gpio" else ""))     # the worst that the Pi's map can do
        if name == "i2c-gpio":
            self.devices["i2c-" + params["bus"]] = name
            self.i2c_pins = (int(params["i2c_gpio_sda"]), int(params["i2c_gpio_scl"]))
        elif name == "w1-gpio":
            self.devices["w1"] = name
        elif name == "dht11":
            self.devices["iio"] = name
        elif name == "gpio-ir":
            self.devices["rc"] = name
        elif name == "quartet-spi":
            self.chip.wires.check()
            if self.chip.flash_answers():
                self.devices["mtd"] = name
        self.changed()
        return 0, ""

    # -- files -----------------------------------------------------------------------
    def files(self):
        """Every path that there is, with what reading it gives."""
        found = {"/sys/class/tty/ttyAMA0": b"", "/proc/cmdline": b"console=ttyAMA10",
                 "/sys/class/iio/rp1-adc": b"", "/sys/bus/iio/devices/iio:device0": b"",
                 "/sys/class/rc/rc0": b"", "/dev/lirc0": b"", CONSOLE_DRIVER + "/107d001000.serial": b""}
        if self.pcie:
            found[PCIE] = b""
        if "mtd" in self.devices:
            found.update({"/sys/class/mtd/mtd0": b"", "/sys/class/mtd/mtd0ro": b"",
                          "/sys/class/mtd/mtd0/erasesize": b"4096\n",
                          "/sys/class/mtd/mtd0/device/spi-nor/jedec_id": b"%s\n" % (b"ef4016" if self.fault("other-flash") else b"ef4017"),
                          "/sys/class/mtd/mtd0/device/spi-nor/partname": b"w25q64\n"})
        if "iio" in self.devices:
            found["/sys/bus/iio/devices/iio:device1"] = b""
        if "rc" in self.devices:
            found.update({"/sys/class/rc/rc1": b"", "/dev/lirc1": b""})
        if "w1" in self.devices and "linux" in self.chip.kinds and self.chip.connected(J5="uio2"):
            rom = lb.ds18b20_rom()
            self.w1_name = "/sys/bus/w1/devices/28-%s" % rom[6:0:-1].hex()
        if "w1" in self.devices and getattr(self, "w1_name", None):
            found[self.w1_name] = b""
        if "i2c-3" in self.devices:
            found[I2C + "/i2c-3"] = b""
            for key in self.devices:
                if key.startswith("3-"):
                    folder = I2C + "/" + key
                    found[folder] = b""
                    if key == "3-0048":
                        found[folder + "/hwmon/hwmon3"] = b""
                    if key == "3-0050":
                        found[folder + "/eeprom"] = b""
                    if key == "3-0068":
                        found[folder + "/rtc/rtc1"] = b""
        return found

    def glob(self, pattern):
        depth = pattern.count("/")
        return sorted(p for p in self.files() if p.count("/") == depth and fnmatch.fnmatchcase(p, pattern))

    def exists(self, path):
        return path in self.files()

    def realpath(self, path):
        return path

    def holders(self, path):
        return []

    def read(self, path):
        with self.lock:
            self.advance(0.002)
            if path.endswith("/w1_slave"):
                return self.w1_slave()
            if path.endswith("/temp1_input"):
                return self.temperature()
            if path.endswith("/eeprom"):
                return self.eeprom()
            if "/iio:device1/" in path:
                return self.dht(path)
            if path.endswith("/since_epoch"):
                set_to, then = self.rtc or (1_800_000_000, 0)
                speed = 0.5 if self.fault("rtc-slow") else 1
                return b"%d\n" % int(set_to + (self.t - then) * speed)
            found = self.files()
            if path not in found:
                raise FileNotFoundError(path)
            return found[path]

    def write(self, path, data):
        data = data.encode() if isinstance(data, str) else bytes(data)
        if path == PCIE + "/remove":
            self.pcie = False
        elif path.startswith(CONSOLE_DRIVER):
            self.chip.wires.fights.append("the console's UART was touched: " + path)
        elif path == "/dev/kmsg":
            self.kmsg += data.decode().split("\n")[:-1]     # a line without its end is not shown
            return
        elif path.endswith("/new_device"):
            self.devices["3-%04x" % int(data.split()[1], 16)] = "i2c-gpio"
        elif path.endswith("/delete_device"):
            del self.devices["3-%04x" % int(data, 16)]
        elif path.endswith("/eeprom"):
            self.set_eeprom(data)
        elif not path.endswith("/protocols"):
            raise FileNotFoundError(path)
        self.changed()

    # -- what the drivers see ------------------------------------------------------------
    def i2c_registers(self, address):
        if "i2c-gpio" not in self.overlays or self.i2c_pins != (4, 3):
            raise OSError("no bus on these wires")
        registers = self.chip.registers(address)
        if registers is None:
            raise OSError(121, "Remote I/O error")
        return registers

    def board_i2c(self):
        """The I2C devices of examples/linux_board answer on GPIO14 and 15."""
        if "linux" not in self.chip.kinds or not self.chip.connected(J2="uio0", K2="uio1"):
            raise OSError(121, "Remote I/O error")

    def i2c_read(self, bus, address, write=b"", count=1):
        self.advance(0.005)
        if address == 0x51 and self.fault("i2c-ghost"):
            return bytes(count)
        start = write[0] if write else 0
        return self.i2c_registers(address)[start:start + count]

    def temperature(self):
        if self.chip.kind("target"):
            word = int.from_bytes(self.i2c_registers(0x48)[:2], "big")
        else:
            self.board_i2c()
            word = self.chip.get(0, isa.data_address(lb.I2C_THREAD, lb.I2C_LM75_TEMP))
        value = round(lb.lm75_decode(word) * 1000)
        return b"%d\n" % (value + (500 if self.once("temp-off") else 0))

    def eeprom(self):
        if self.chip.kind("target"):
            return self.i2c_registers(0x50)
        self.board_i2c()
        beside = threading.current_thread() is not threading.main_thread()
        if self.fault("swap-disturbs") and beside and self.swapped:
            self.faults.remove("swap-disturbs")             # one read
            raise OSError(121, "Remote I/O error")
        return bytes(self.chip.get(0, lb.AT24_BASE + i) & 0xFF for i in range(256))

    def set_eeprom(self, data):
        if self.chip.kind("target"):
            self.i2c_registers(0x50)
            for register, value in enumerate(data):
                self.chip.set_register(0x50, register, value)
        else:
            self.board_i2c()
            for i, value in enumerate(data):
                self.chip.put(0, lb.AT24_BASE + i, value)

    def w1_slave(self):
        self.advance(0.8)
        if "linux" not in self.chip.kinds or not self.chip.connected(J5="uio2"):
            raise OSError(19, "No such device")
        page, spoils = isa.data_address(lb.W1_THREAD), ("w1-blind", "w1-liar", "w1-no-record", SPOILED)
        lost = None
        if self.recorder:
            time.sleep(0.002)                               # a read lasts longer than one of the other drivers
            if self.swapped:                                # one order, in the middle of the test
                lost = next((name for name in (*spoils, "w1-missed", "w1-stale") if self.fault(name) and not self.counted.get(name)), None)
                self.counted[lost] = 1
            self.recorder.order(w1_log.CONVERT, late=11 if lost in spoils or self.fault("w1-liar") else None, blind=lost == "w1-blind")
            self.recorder.order(w1_log.READ)
        if lost in (None, "w1-stale"):
            self.count_w1(lb.W1_CNT_CONV)
        if lost is None:
            raw = self.chip.get(lb.W1_CLUSTER, page + lb.W1_HOST_TEMP)
            self.chip.put(lb.W1_CLUSTER, page + lb.W1_PAD, raw & 0xFF)
            self.chip.put(lb.W1_CLUSTER, page + lb.W1_PAD + 1, raw >> 8)
        self.count_w1(lb.W1_CNT_READ)
        raw = self.chip.get(lb.W1_CLUSTER, page + lb.W1_PAD) | self.chip.get(lb.W1_CLUSTER, page + lb.W1_PAD + 1) << 8
        crc = "NO" if self.once("w1-crc") else "YES"
        return ("aa bb : crc=5c %s\naa bb t=%d\n" % (crc, round(lb.ds18b20_decode(raw) * 1000))).encode()

    def count_w1(self, at):
        at += isa.data_address(lb.W1_THREAD)
        self.chip.put(lb.W1_CLUSTER, at, self.chip.get(lb.W1_CLUSTER, at) + 1 & 0xFFFF)

    def w1_recorder(self, gpio, seconds):
        self.recorder = FakeRecorder(self)
        return self.recorder

    def dht(self, path):
        if "dht11" not in self.chip.kinds or not self.chip.connected(H5="uio3"):
            raise OSError(110, "Connection timed out")
        page = isa.data_address(lb.SLOT_THREAD)
        at = lb.DHT_HUM if "humidity" in path else lb.DHT_TEMP
        value = 1000 * (self.chip.get(lb.SLOT_CLUSTER, page + at) >> 8)
        if "temp" in path and self.once("dht-wrong"):
            value += 1000
        return b"%d\n" % value

    def tty(self, baud):
        self.tty_open = FakeTty(self, baud)
        return self.tty_open

    def mtd_read(self, node, count):
        self.advance(0.02)
        if "mtd" not in self.devices or not self.chip.flash_answers():
            raise OSError(5, "Input/output error")
        image = bytearray(self.chip.flash())
        if self.once("flash-bit"):
            image[100] ^= 1
        return bytes(image[:count])

    def mtd_erase(self, node, length):
        self.advance(0.1)
        self.chip.set_flash(b"\xff" * 1024)
        self.changed()

    def mtd_write(self, node, data):
        self.advance(0.05)
        self.chip.set_flash(bytes(a & b for a, b in zip(self.chip.flash(), data)))
        self.changed()

    def lirc_open(self, node):
        self.chip.remote.clear()
        return 7

    def lirc_scancode(self, fd, timeout):
        self.advance(0.07)
        if "gpio-ir" not in self.overlays or not self.chip.remote:
            self.advance(timeout)
            return None
        code = self.chip.remote.pop(0)
        return None if self.once("ir-lost") else code

    def lirc_close(self, fd):
        pass

    # -- the chip -------------------------------------------------------------------------
    def open_card(self):
        if self.card_open or self.no_more:
            raise RuntimeError("openocd does not open its Tcl port")
        self.dead = False
        self.card_open = True
        try:
            self.changed()
        except BaseException:                       # acorn.OpenOcd ends its process if the start is cut off
            self.card_open = False
            raise

        def close():
            self.card_open = False
            self.changed()

        return Card(self.chip.scan), close

    def load(self, card, kinds, board, previous=None, longest=None, link=None):
        plan = board.plan() if previous is None else board.plan(previous=previous)
        plan.apply(link or card.link, longest)
        self.chip.loaded_board(tuple(kinds))
        self.changed()


assert struct.calcsize("QHHIQ") == 24               # the record of lirc that rpi.py reads
