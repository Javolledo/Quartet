"""The Arty, its PHY and its Pi without hardware, for test_run.py. The time is not real but its proportions are: a command to OpenOCD
takes 1 ms, one MDIO operation 5 ms, and the PHY is silent for 1.5 s before each negotiation. Every step that could hang is
counted, and any of them can be made to hang."""
import random
import subprocess

import arty
import phy_tests
import run
from host import FRAMES, MODES
from mdio import NoAnswer

acorn = arty.acorn
NETWORK = (["default via 192.0.2.1 dev eth0"], ["192.0.2.9 via 192.0.2.1 dev eth0"], ["192.0.2.9:/root"])
OWN = 0x1E0                                     # what the adapter of the Pi advertises, of the six bits
DONE = 1 << arty.STAT_DONE


class Phy:
    """Registers, and a negotiation that takes seconds. The link of the Pi and that of the PHY are the same here, but `lag`."""

    def __init__(self, world):
        self.world, self.rng = world, random.Random(7)
        self.ups = self.changes = 0
        self.link, self.sent, self.held, self.lost = False, None, True, True
        self.anar, self.partner, self.ends = 0x01E1, 0, None

    def start(self):
        self.drop()
        now = self.world.t
        self.talks, self.ends = now + 1.5, now + 1.5 + self.rng.uniform(2, 3)
        self.word = None

    def drop(self):
        self.ends = None
        if self.link:
            self.link, self.lost, self.since = False, True, None
            self.changes += 1

    def reset(self, held):
        if held:
            self.drop()
            self.anar, self.partner = 0x01E1, 0
        elif self.held:
            self.start()
        self.held = held

    def update(self):
        while self.ends is not None and self.world.t >= self.talks:
            if self.word is None:
                self.word = self.anar
            if self.world.t < self.ends:
                return
            if self.world.fault in ("no cable", "never a cable"):
                self.ends = None
                return
            self.sent, self.partner = self.word, 0x4001 | OWN
            if self.sent & OWN:
                self.link, self.ends, self.since = True, None, self.world.t
                self.ups, self.changes = self.ups + 1, self.changes + 1
            else:
                self.talks, self.ends, self.word = self.ends + 1.5, self.ends + 4, None

    def read(self, register):
        if self.held:
            return None
        if register == phy_tests.BMSR:
            lag = 0.5 if self.world.fault == "slow link bit" else 0
            good = self.link and self.world.t >= self.since + lag and not self.lost
            self.lost = False
            return 0x786D if good else 0x7849
        return {phy_tests.BMCR: 0x3100, phy_tests.ID1: 0x2000, phy_tests.ID2: 0x5C90, phy_tests.ANAR: self.anar,
                phy_tests.ANLPAR: self.partner, phy_tests.PHYSTS: int(self.link), phy_tests.PHYCR: 0x8001}[register]

    def write(self, register, value):
        if register == phy_tests.ANAR and not self.held:
            self.anar = value & 0xBDFF
        elif register == phy_tests.BMCR and value & phy_tests.RESTART and not self.held:
            self.start()


class Station:
    """examples/mdio, with the time that it takes over USB. As the real one it speaks over USER1 alone: with a design that is not
    ours it gets no answer, and it does not know why."""

    def __init__(self, world, card):
        self.world, self.card = world, card

    def transfer(self, frames):
        return [self.read(frame.head >> 7 & 31, frame.head >> 2 & 31) for frame in frames]

    def connected(self):
        self.world.step("command", 0.005)
        return self.world.design == "ours" and self.world.control >> acorn.C_ON & 3 == 3

    def read(self, phy, register):
        if not self.connected() or phy != phy_tests.PHY or self.world.phy.read(register) is None:
            raise NoAnswer("no PHY answers")
        return self.world.phy.read(register)

    def write(self, phy, register, value):
        if self.connected() and phy == phy_tests.PHY:
            self.world.phy.write(register, value)

    def scan(self):
        return [phy_tests.PHY] if self.connected() and not self.world.phy.held else []


class Ocd:
    """As arty.Ocd, also when nobody answers any more."""

    def __init__(self, world):
        self.world, self.hangs, self.words = world, False, []
        world.step("open", 0.5, arty.Ocd.OPEN, RuntimeError("openocd does not answer"))
        if world.usb_is_open:
            raise RuntimeError("openocd ended with status 1")
        world.usb_is_open = True

    def command(self, seconds=0.001):
        if self.hangs:
            raise RuntimeError("openocd does not answer any more")
        try:
            self.world.step("command", seconds, arty.Ocd.COMMAND, RuntimeError("openocd gave no answer in 30 s"))
        except RuntimeError:
            self.hangs = True
            raise

    def instruction(self, ir):
        self.command()
        if ir == arty.JPROGRAM:
            self.world.calls.append("JPROGRAM")
            if self.world.fault != "JPROGRAM without effect":
                self.world.design = "flash"
                self.world.phy.reset(True)

    def scans(self, items):
        return [self.scan(*item) for item in items]

    def scan(self, ir, data, bits):
        world = self.world
        self.command()
        if ir == arty.IDCODE_IR:
            return 0x13631093 if world.fault == "another FPGA" else 0x0362D093
        if ir == arty.CFG_IN:                   # bit by bit, MSB first
            stream = "".join(str(data >> i & 1) for i in range(bits))
            self.words = [int(stream[i:i + 32], 2) for i in range(0, bits, 32)]
            return 0
        if ir == arty.CFG_OUT:
            assert self.words[1:4] == [0xAA995566, 0x20000000, 0x2800E001]
            return arty.reverse(0 if world.design is None or world.fault in ("no DONE", "no design before") and "JPROGRAM" in world.calls else DONE)
        if ir == acorn.USER2 and world.design == "ours":
            answer = world.status()
            if data >> acorn.REG_W - 1:
                world.control = data & (1 << acorn.C_FLASH + 1) - 1
                world.phy.reset(bool(world.control >> acorn.C_FLASH & 1))
            return answer
        return 0

    def close(self):
        self.world.usb_is_open = False
        self.world.tested = "P4" in self.world.calls
        self.world.step("close", 0.1, arty.Ocd.CLOSE, subprocess.TimeoutExpired("openocd", 5))


class Link:
    """Of the chip: its ID, and a clock that follows the time of the world."""

    def __init__(self, world, ocd):
        self.world, self.ocd = world, ocd

    def read_word(self, cluster, address):
        self.ocd.command()
        return 0x5112 if address == run.isa.CHIP_ID else 0x0102

    def time(self, cluster):
        self.ocd.command()
        return round(self.world.t * (30e6 if self.world.fault == "the clock is another" else 25e6))


class World(run.Board):
    """A Pi with a board. fault: what is wrong in it. hang: (number of the first step that hangs, how many of them, or None for
    all those after it, or "slow": all those after it answer, but just before their limit). event: (number of a step, what happens then)."""

    def __init__(self, fault=None, hang=None, event=None):
        super().__init__()
        self.fault, self.hang, self.event = fault, hang, event
        self.t, self.until, self.steps, self.kinds = 0.0, None, 0, []
        self.calls, self.usb_is_open, self.control = [], False, 0
        self.design = None if fault == "no design before" else "another"
        self.tested = False                     # P4 has ended
        self.phy = Phy(self)
        self.phy.ups, self.phy.changes = (0, 0) if fault in ("never a cable", "first link") else (2, 4)
        self.routes = NETWORK

    # -- time ---------------------------------------------------------------------
    def now(self):
        return self.t

    def alarm(self, seconds):
        self.until = self.t + seconds if seconds else None

    def sleep(self, seconds):
        if self.until is not None and self.t + seconds >= self.until:
            self.t, self.until = max(self.t, self.until), None
            self.phy.update()
            raise run.TimeLimit
        self.t += seconds
        self.phy.update()

    def step(self, kind, seconds, limit=None, error=None):
        """Something that takes time and can hang: then it takes `limit` and raises `error`."""
        number, self.steps = self.steps, self.steps + 1
        self.kinds.append(kind)
        if self.event and number == self.event[0]:
            self.event[1](self)
        hangs = self.hang and number >= self.hang[0] and limit
        if hangs and self.hang[1] == "slow":
            self.sleep(0.99 * limit)
            return
        if hangs and (self.hang[1] is None or number < self.hang[0] + self.hang[1]):
            self.sleep(limit)
            raise error
        self.sleep(seconds)

    # -- the board -------------------------------------------------------------------
    def open_ocd(self):
        if self.fault == "OpenOCD does not open at the end" and self.tested or (
                self.fault == "OpenOCD opens at the second try" and self.tested and "no OpenOCD" not in self.calls):
            self.calls.append("no OpenOCD")
            raise RuntimeError("openocd ended with status 1")
        return Ocd(self)

    def open_card(self):
        ocd = self.open_ocd()
        card = arty.Card(ocd.scan, ocd.scans)
        card.link = Link(self, ocd)
        return card, ocd.close

    def status(self):
        fields = {"magic": acorn.MAGIC, "run": 1, "control": self.control, "clk_div": 48,
                  "flash_on": self.control >> acorn.C_FLASH & 1, "flash_closed": 1, "flash_started": 1}
        return sum((value & (1 << acorn.STATUS[name][1]) - 1) << acorn.STATUS[name][0] for name, value in fields.items())

    def loader(self, *arguments):
        name = {"--detect": "detect", "--reset": "reset"}.get(arguments[0], "load")
        assert name != "load" or len(arguments) == 1, arguments
        self.calls.append(name)
        self.step("loader", 4, run.LOADER + run.LEAVE, subprocess.TimeoutExpired("openFPGALoader", run.LOADER))
        if self.usb_is_open:
            return 1, "unable to open ftdi device"
        if name == "load":
            if self.fault == "the load breaks off":
                self.design = None
                return 1, "error"
            self.design, self.control = "ours", 0
            self.phy.reset(True)
            self.phy.reset(False)
        if name == "reset":
            self.design = "flash"
        return 0, "done"

    # -- the Pi -------------------------------------------------------------------------
    def reading(self):
        self.step("read", 0.03, 15, subprocess.TimeoutExpired("ip", 10))

    def network(self):
        for _ in range(2):
            self.reading()
        if self.fault == "a route moves with the load" and self.design == "ours":
            return (["default via 192.0.2.8 dev eth-fpga"], *NETWORK[1:])
        return self.routes

    def wrong_adapter(self):
        return ["a route goes through it"] if self.fault == "wrong adapter" else []

    def serial_ports(self):
        return ["/dev/ttyUSB0"] if self.fault == "a serial port is lost" and "detect" in self.calls else ["/dev/ttyUSB0", "/dev/ttyUSB1"]

    def carrier(self):
        return self.phy.ups, self.phy.changes

    def ethtool(self):
        self.reading()
        phy = self.phy

        def modes(word):
            return " ".join(name for name, bit in MODES.items() if word & bit)

        def frames(word):
            return next(name for name, bits in FRAMES.items() if bits == word & 0xC00)

        lines = ["Settings for eth-fpga:", "\tAdvertised link modes:  " + modes(OWN), "\tAdvertised pause frame use: No"]
        if phy.link:
            lines += ["\tLink partner advertised link modes:  " + modes(phy.sent), "\tLink partner advertised pause frame use: " + frames(phy.sent)]
        known = phy.link and not (self.fault == "the speed comes late" and self.t < phy.since + 1)
        lines.append("\tSpeed: %s" % (("%dMb/s" % phy_tests.speed(phy.sent & OWN)) if known else "Unknown!"))
        return "\n".join([*lines, "\tLink detected: %s" % ("yes" if phy.link else "no")])


class Selftest:
    """In the place of sw/demo_board/selftest.py: 31,354 commands, some of them counted as steps."""

    def __init__(self, world):
        self.world = world

    def run(self, link, pins, chip_hz, stages=tuple("host registers memory sum threads paths deadline pins mail lines efpga groups".split()),
            log=print, sure=1, edges=10):
        results = {}
        for name in stages:
            link.ocd.command(2.0)
            results[name] = {"ok": True, "errors": []}
            if name == "efpga":
                late = self.world.fault in ("the link is too slow", "slow, and a stage fails")
                results[name] = {"ok": not late, "errors": ["CAP not measured"] * late, "late": int(late)}
            if name == "deadline" and chip_hz != 25_000_000 or name == "sum" and self.world.fault in ("a stage fails", "slow, and a stage fails"):
                results[name] = {"ok": False, "errors": ["wrong"]}
            if name == "pins" and self.world.fault == "a route moves in P1":
                self.world.routes = ([], *NETWORK[1:])
            log(name)
        return results


def station(world):
    """In the place of phy_tests.station: the same, without the program."""
    def start(rig):
        rig.card.status()
        rig.undo(rig.card.release_phy)
        rig.card.connect_phy()
        rig.card.phy_reset()
        rig.pi.sleep(0.2)
        return Station(world, rig.card)
    return start
