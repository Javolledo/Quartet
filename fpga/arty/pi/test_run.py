"""run.py without a board: what it does in which order, and that its end always comes. The tests of the PHY and the self-test are
stand-ins here: they run for real in fpga/arty/sim and on the board.

    .venv/bin/python -B fpga/arty/pi/test_run.py"""
import hashlib
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402 - the path above

NETWORK = (["default via 192.0.2.1 dev eth0"], ["192.0.2.1:/root"])


class World:
    """The FPGA behind JTAG, as far as run.py looks at it, and what was done to it."""

    def __init__(self, fault):
        self.fault, self.calls, self.design, self.words, self.time = fault, [], "other", [], 0.0
        self.ir = None
        self.socket = self

    def settimeout(self, seconds):
        pass

    def command(self, text):
        if text == "irscan xc7.tap 0x%x" % run.arty.JPROGRAM:
            self.calls.append("JPROGRAM")
            self.design = "flash"

    def scan(self, ir, data, bits):
        if ir == run.arty.IDCODE_IR:
            return 0x13631093 if self.fault == "other-fpga" else 0x0362D093
        if ir == run.arty.CFG_IN:               # bit by bit, MSB first
            stream = "".join(str(data >> i & 1) for i in range(bits))
            self.words = [int(stream[i:i + 32], 2) for i in range(0, bits, 32)]
            return 0
        if ir == run.arty.CFG_OUT:
            assert self.words[1:4] == [0xAA995566, 0x20000000, 0x2800E001]
            return run.arty.reverse(0 if self.fault == "no-done" and self.design == "flash" else 1 << 14)
        if ir == run.arty.acorn.USER2 and self.design == "ours":
            return run.arty.acorn.MAGIC | 48 << 154
        return 0

    def close(self):
        pass


class Link:
    """Of the chip: its ID, and a clock that follows the time of the world."""

    def __init__(self, world):
        self.world = world

    def read_word(self, cluster, address):
        return 0x5112 if address == run.isa.CHIP_ID else 0x0102

    def time(self, cluster):
        return round(self.world.time * (30e6 if self.world.fault == "clock" else 25e6))


def go(fault=None):
    """Runs all of main() but for its look at who is there. Returns (exit status, what was done in order)."""
    world = World(fault)

    def stand_in(name, control=True):
        def test(rig, *extra):
            """A stand-in."""
            world.calls.append(name)
            if fault == "interrupt" and name == "P3":
                raise KeyboardInterrupt
            if fault == "crash" and name == "P2":
                raise OSError("openocd closed the connection")
            rig.check(fault != name, "stand-in")
            rig.control(control, "stand-in")
        return test

    class Board(run.Board):
        now = staticmethod(lambda: world.time)

        @staticmethod
        def sleep(seconds):
            world.time += seconds

        def network(self):
            return (["default via 192.0.2.9 dev eth-fpga"], NETWORK[1]) if fault == "routes" and world.design == "ours" else NETWORK

        def wrong_adapter(self):
            return ["a route goes through it"] if fault == "adapter" else []

        def open_card(self):
            card = run.arty.Card(world.scan)
            card.link = Link(world)
            return card, lambda: None

        def loader(self, *arguments, timeout=90):
            world.calls.append("detect" if arguments == ("--detect",) else "load")
            if arguments != ("--detect",):
                world.design = "ours"
            return 0, "done"

    with tempfile.TemporaryDirectory() as folder:
        bit = Path(folder, "quartet.bit")
        bit.write_bytes(b"a bitstream")
        digest = hashlib.sha256(b"another" if fault == "digest" else b"a bitstream").hexdigest()
        saved = run.Board, run.planned, run.selftest, run.arty.open_ocd, run.look.look, run.words.install, run.os.path.exists
        saved_tests = run.phy_tests.identity, run.phy_tests.write_read, run.phy_tests.rounds
        run.Board, run.planned, run.selftest = Board, lambda: [digest], stand_in("P1")
        run.arty.open_ocd, run.words.install = lambda: world, lambda: True
        run.look.look = lambda host, since: ["a terminal is open"] if fault == "somebody" else []
        run.phy_tests.identity, run.phy_tests.write_read, run.phy_tests.rounds = map(stand_in, ("P2", "P3", "P4"))
        run.os.path.exists = lambda path: path.startswith("/dev/ttyUSB") or saved[6](path)
        boot, sys.argv = run.arty.boot_from_flash, ["run.py", "--bit", str(bit), "--since", "2027-01-01 00:00", "--out", folder + "/log"]
        run.arty.boot_from_flash = lambda ocd: boot(ocd, sleep=lambda seconds: None)
        try:
            status = run.main()
        except SystemExit as error:
            status = error.code
        finally:
            run.Board, run.planned, run.selftest, run.arty.open_ocd, run.look.look, run.words.install, run.os.path.exists = saved
            run.phy_tests.identity, run.phy_tests.write_read, run.phy_tests.rounds = saved_tests
            run.arty.boot_from_flash = boot
            tempfile.tempdir = None
    return status, world.calls


END = ["JPROGRAM", "detect"]
CASES = {                                       # fault: exit status, what is done in order
    None: (0, ["load", "P1", "P2", "P3", "P4", *END]),
    "somebody": (2, []), "adapter": (2, []),
    "routes": (1, ["load", *END]), "other-fpga": (1, END), "digest": (1, END), "clock": (1, ["load", *END]),
    "P1": (1, ["load", "P1", "P2", "P3", "P4", *END]),
    "P2": (1, ["load", "P1", "P2", *END]), "crash": (1, ["load", "P1", "P2", *END]),
    "P3": (1, ["load", "P1", "P2", "P3", *END]), "interrupt": (1, ["load", "P1", "P2", "P3", *END]),
    "P4": (1, ["load", "P1", "P2", "P3", "P4", *END]),
    "no-done": (1, ["load", "P1", "P2", "P3", "P4", *END]),
}


def main():
    for fault, (status, calls) in CASES.items():
        got = go(fault)
        assert got == (status, calls), (fault, got)
    print("%d ways for a run to go, and each one ends as it has to" % len(CASES))


if __name__ == "__main__":
    main()
