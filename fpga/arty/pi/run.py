"""The tests of fpga/arty/PLAN.md on the Pi whose USB cable goes to the board, in order, with one log. No root.

    setsid nohup python3 fpga/arty/pi/run.py --bit FILE --since "DATE TIME" >run.out 2>&1 &
    python3 fpga/arty/pi/run.py --finish                 # only the end: after a run that was cut in the middle

Started as above it goes on if the connection is lost. Whatever happens, the last step is the same: the PHY released, the FPGA
loaded again from the flash of the board (JPROGRAM, which writes nothing), and the serial port given back to Linux.
After a test that fails no later one runs, but
for P1: it is about the chip alone. The log is in --out: run.jsonl and run.txt."""
import argparse
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = map(str, (HERE, HERE.parent, ROOT / "fpga/acorn/pi", ROOT / "examples/mdio"))

import rig as common  # noqa: E402 - the path above. It adds sw/ and fpga/acorn
import words  # noqa: E402

import arty  # noqa: E402
import look  # noqa: E402
import phy_tests  # noqa: E402
from host import Host  # noqa: E402
from quartet import isa  # noqa: E402

HZ = 25_000_000
LIMITS = {"P0": 120, "P1": 300, "P2": 60, "P3": 60, "P4": 420}


class TimeLimit(BaseException):
    """Not an Exception: nothing in a test may swallow it."""


class Board(Host):
    """The Pi, and the three programs that reach the board: openocd, openFPGALoader and nothing else."""

    def open_card(self):
        ocd = arty.open_ocd()
        ocd.socket.settimeout(30)
        return arty.Card(ocd.scan), ocd.close

    def load(self, card, kinds, board, previous=None):
        board.plan().apply(card.link)

    def loader(self, *arguments, timeout=90):
        done = subprocess.run(["openFPGALoader", "-b", "arty", *arguments], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", timeout=timeout, check=False)
        return done.returncode, done.stdout


def planned():
    return re.findall(r"SHA-256:\s*`([0-9a-f]+)`", (HERE.parent / "PLAN.md").read_text())


def before_load(rig, when):
    """What the FPGA is and whether it has a design, read by JTAG. Returns (right part, DONE)."""
    ocd = arty.open_ocd()
    try:
        identity, status = arty.fpga_status(ocd.scan)
    finally:
        ocd.close()
    rig.info("%s: IDCODE %08X, STAT %08X, DONE %d" % (when, identity, status, status >> arty.STAT_DONE & 1))
    return identity & 0x0FFFFFFF == arty.IDCODE, status >> arty.STAT_DONE & 1


def load(rig, bitstream, network):
    """P0: the load and the host port. Negative control: before the load the chip does not answer."""
    part, _ = before_load(rig, "before the load")
    if not rig.check(part, "the FPGA is an XC7A35T"):
        raise common.Failed("another FPGA: nothing is loaded")
    try:
        rig.card.status()
        answer = "it answers"
    except RuntimeError as error:
        answer = str(error)
    rig.close_card()
    rig.control("is the bitstream loaded" in answer, "the chip does not answer before the load", answer)
    digest = hashlib.sha256(bitstream.read_bytes()).hexdigest()
    if not rig.check(digest in planned(), "the SHA-256 of the file on the Pi is the one of PLAN.md", digest):
        raise common.Failed("this is not the bitstream of PLAN.md: nothing is loaded")
    status, text = rig.pi.loader(str(bitstream))        # into the memory of the FPGA. -f, which writes the flash, is never used
    last = (text.strip().splitlines() or [""])[-1]
    rig.check(status == 0, "openFPGALoader ends well", last)
    part, done = before_load(rig, "after the load")
    rig.check(part and done, "DONE is 1 after the load")
    card = rig.card
    rig.check(card.hz == HZ, "the clock is %d Hz" % HZ, card.hz)
    identity, size = (card.link.read_word(isa.CHIP, at) for at in (isa.CHIP_ID, isa.CHIP_SIZE))
    rig.check((identity, size) == (0x5112, 0x0102), "ID 5112, SIZE 0102", "%04X %04X" % (identity, size))

    def moment():
        before = rig.pi.now()
        ticks = card.link.time(0)
        return (before + rig.pi.now()) / 2, ticks

    (t0, c0), _, (t1, c1) = moment(), rig.pi.sleep(10), moment()
    rate = (c1 - c0 & 0xFFFFFFFF) / (t1 - t0)
    rig.check(abs(rate / HZ - 1) <= 0.005, "TIME advances at 25 MHz within 0.5 %, over 10 s of the Pi", round(rate))
    phy_tests.same_network(rig, network)        # the PHY runs since the load, and the link may be up


def selftest(rig):
    """P1: the self-test of the chip, with the PHY released. Negative control: told that the clock is 60 MHz it fails."""
    import selftest as stages

    rig.card.clear()
    results = stages.run(rig.card.link, rig.card.pins, chip_hz=rig.card.hz, log=rig.info)
    good = sum(entry["ok"] for entry in results.values())
    rig.check((good, len(results)) == (12, 12), "all 12 stages of the self-test pass", "%d of %d" % (good, len(results)))
    results = stages.run(rig.card.link, rig.card.pins, chip_hz=60_000_000, stages=("host", "deadline"), log=rig.info)
    rig.control(results["host"]["ok"] and not results["deadline"]["ok"], "chip_hz=60 MHz fails in deadline")


def alarm(number, frame):
    raise TimeLimit


def interrupt(number, frame):
    raise KeyboardInterrupt


def run_test(rig, name, function, *args):
    rig.name, rig.passed, rig.controls = name, True, 0
    start = rig.pi.now()
    rig.log.add("start", name, function.__doc__.split("\n")[0], None, "limit %d s" % LIMITS[name])
    signal.alarm(LIMITS[name])
    try:
        function(rig, *args)
    except TimeLimit:
        rig.check(False, "the time limit")
    except KeyboardInterrupt:
        rig.check(False, "interrupted")
        raise
    except Exception as error:                  # noqa: BLE001 - the end has to come
        rig.check(False, "ran to its end", "%s: %s" % (type(error).__name__, error))
    finally:
        signal.alarm(0)
        rig.unwind()
        try:
            rig.close_card()
        except Exception as error:              # noqa: BLE001
            rig.check(False, "closing OpenOCD", str(error))
    rig.check(rig.controls > 0, "its negative control ran")
    rig.log.add("end", name, "passed" if rig.passed else "FAILED", rig.passed, "%.0f s" % (rig.pi.now() - start))
    return rig.passed


def finish(rig, network):
    """The board as after a power-up, and Linux with the serial port that OpenOCD took."""
    rig.name, rig.passed = "END", True
    with common.no_interrupts():
        try:
            ocd = arty.open_ocd()
            try:
                identity, status = arty.boot_from_flash(ocd)
            finally:
                ocd.close()
            rig.check(identity & 0x0FFFFFFF == arty.IDCODE, "the IDCODE is the same", "%08X" % identity)
            rig.check(status >> arty.STAT_DONE & 1, "the FPGA has loaded the design of its flash: DONE is 1", "%08X" % status)
        except Exception as error:              # noqa: BLE001 - the serial port comes back also then
            rig.check(False, "the FPGA loads again from its flash", "%s: %s" % (type(error).__name__, error))
        code, text = rig.pi.loader("--detect")
        rig.check(code == 0, "openFPGALoader sees the FPGA", (text.strip().splitlines() or [""])[-1])
        rig.pi.sleep(2)
        rig.check(os.path.exists("/dev/ttyUSB0") and os.path.exists("/dev/ttyUSB1"), "both serial ports are there")
        if network:
            rig.check(rig.pi.network() == network, "the routes and the root file system of the Pi are as before")
    return rig.passed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bit", type=Path)
    parser.add_argument("--since", help="when we last looked at who uses the board: see look.py")
    parser.add_argument("--finish", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("quartet-log"))
    args = parser.parse_args()
    if not args.finish and not (args.bit and args.bit.is_file() and args.since):
        parser.error("--bit FILE and --since are needed, or --finish")
    rig = common.Rig(Board(), common.Log(args.out / time.strftime("%Y%m%d-%H%M%S")))
    tempfile.tempdir = str(args.out.resolve())      # the logs of OpenOCD: nothing of ours outside our folders
    if args.finish:
        return int(not finish(rig, None))
    since = time.mktime(time.strptime(args.since, "%Y-%m-%d %H:%M"))
    reasons = look.look(rig.pi, since) + rig.pi.wrong_adapter()
    if not words.install():
        reasons.append("no words.json: make the pack with fpga/acorn/pi/pack.py")
    if reasons:
        parser.error("nothing is loaded: " + "; ".join(reasons))
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGALRM, alarm)
    commit = ROOT / "commit.txt"
    rig.log.add("header", "-", "commit", None, commit.read_text().strip() if commit.is_file() else "unknown")
    rig.log.add("header", "-", "started", None, time.strftime("%Y-%m-%d %H:%M:%S %z"))
    network, results = rig.pi.network(), {}
    tests = (("P0", load, args.bit, network), ("P1", selftest), ("P2", phy_tests.identity), ("P3", phy_tests.write_read),
             ("P4", phy_tests.rounds, network))
    try:
        for name, function, *extra in tests:
            results[name] = run_test(rig, name, function, *extra)
            if not results[name] and name != "P1":
                break
    except KeyboardInterrupt:
        results["interrupted"] = False
    finally:
        ended = finish(rig, network)
    good = sum(results.values())
    rig.log.add("summary", "-", "%d of %d tests passed" % (good, len(tests)), good == len(tests) and ended)
    return int(not (good == len(tests) and ended))


if __name__ == "__main__":
    sys.exit(main())
