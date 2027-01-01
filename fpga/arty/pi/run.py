"""The tests of fpga/arty/PLAN.md on the Pi whose USB cable goes to the board, in order, with one log. No root.

    python3 fpga/arty/pi/run.py --bit FILE --since "DATE TIME" --detach run.out
    python3 fpga/arty/pi/run.py --finish                 # only the end: after a run that was cut in the middle

--since is in UTC. It looks first at who is there. With --detach it then goes on in the background, so that it does not need
the connection any more. Whatever happens, the last step is the same: the PHY released, and, if the design in the FPGA is ours, the FPGA
loaded again from the flash of the board (JPROGRAM, which writes nothing); then the serial port given back to Linux.
After a test that fails no later one runs, but for P1: it is about the chip alone. The log is in --out: run.jsonl and run.txt.
Its last line is the exit status: 0 all passed, 1 a fail, 2 nothing was begun, 3 no fail, but something was not measured, which
has the mark N/M and not PASS.

Every step has a limit, and all of them together take less than LONGEST seconds."""
import argparse
import hashlib
import os
import re
import signal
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
from host import Host, bounded  # noqa: E402
from quartet import isa  # noqa: E402

HZ = 25_000_000
LIMITS = {"P0": 90, "P1": 120, "P2": 30, "P3": 30, "P4": 240}      # seconds. PLAN.md says where they come from
UNDO, UNDOS = 10, 2                             # to put the PHY back after a test: for each step, and how many steps a test has at
                                                # most. Then OpenOCD has to end: Ocd.CLOSE
TRY = 75                                        # for one of the two tries at the end, and then Ocd.CLOSE
LOADER, LEAVE = 30, 5                           # for --reset and --detect, and to end the program if it hangs
CHECK = 20                                      # to compare the routes at the end
LONGEST = (sum(LIMITS.values()) + len(LIMITS) * (UNDOS * UNDO + arty.Ocd.CLOSE) + 2 * (TRY + arty.Ocd.CLOSE) + 2 * (LOADER + LEAVE)
           + 2 + CHECK + LEAVE)
SURE, EDGES = 1 / 64, 20                        # of P1: see selftest.run() and PLAN.md
FOREIGN = "is the bitstream loaded"             # what acorn.Card says if another design answers
PASSED, FAILED, NOT_MEASURED = "passed", "FAILED", common.NOT_MEASURED


class TimeLimit(BaseException):
    """Not an Exception: nothing in a test may swallow it."""


class Board(Host):
    """The Pi, and the three programs that reach the board: openocd, openFPGALoader and nothing else."""

    @staticmethod
    def open_ocd():
        return arty.Ocd()

    def open_card(self):
        ocd = self.open_ocd()
        return arty.Card(ocd.scan, ocd.scans), ocd.close

    def load(self, card, kinds, board, previous=None):
        board.plan().apply(card.link)

    def loader(self, *arguments):
        return bounded(["openFPGALoader", "-b", "arty", *arguments], LOADER, LEAVE)


class Rig(common.Rig):
    """What the end has to know."""

    def __init__(self, pi, log):
        super().__init__(pi, log)
        self.done = None                        # whether the FPGA had a design before our load
        self.loaded = False                     # a load of ours has begun
        self.stop = False                       # no later test, not even after P1


def planned():
    return re.findall(r"SHA-256:\s*`([0-9a-f]+)`", (HERE.parent / "PLAN.md").read_text())


def before_load(rig, when):
    """What the FPGA is and whether it has a design, read by JTAG. Returns (right part, DONE)."""
    ocd = rig.pi.open_ocd()
    try:
        identity, status = arty.fpga_status(ocd.scan)
    finally:
        ocd.close()
    rig.info("%s: IDCODE %08X, STAT %08X, DONE %d" % (when, identity, status, status >> arty.STAT_DONE & 1))
    return identity & 0x0FFFFFFF == arty.IDCODE, status >> arty.STAT_DONE & 1


def load(rig, network, bitstream):
    """P0: the load and the host port. Negative control: before the load the chip does not answer."""
    part, rig.done = before_load(rig, "before the load")
    if not rig.check(part, "the FPGA is an XC7A35T"):
        raise common.Failed("another FPGA: nothing is loaded")
    try:
        rig.card.status()
        answer = "it answers"
    except RuntimeError as error:
        answer = str(error)
    rig.close_card()
    rig.control(FOREIGN in answer, "the chip does not answer before the load", answer)
    digest = hashlib.sha256(bitstream.read_bytes()).hexdigest()
    if not rig.check(digest in planned(), "the SHA-256 of the file on the Pi is the one of PLAN.md", digest):
        raise common.Failed("this is not the bitstream of PLAN.md: nothing is loaded")
    rig.loaded = True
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


def selftest(rig, network):
    """P1: the self-test of the chip, with the PHY released. Negative control: told that the clock is 60 MHz it fails."""
    import selftest as stages

    def log(line):                              # once for each stage: the link may be up
        rig.info(line)
        phy_tests.same_network(rig, network)

    hz = rig.card.hz                            # a question that writes nothing: it fails if the design is not ours
    rig.card.clear()
    results = stages.run(rig.card.link, rig.card.pins, chip_hz=hz, log=log, sure=SURE, edges=EDGES)
    late = [name for name, entry in results.items() if entry["errors"] and entry.get("late") == len(entry["errors"])]
    good = sum(entry["ok"] for entry in results.values())
    if late and good + len(late) == 12:
        rig.log.add("condition", rig.name, "all 12 stages of the self-test pass", NOT_MEASURED, "%d of 12, and not measured: %s" % (good, ", ".join(late)))
    else:
        rig.check((good, len(results)) == (12, 12), "all 12 stages of the self-test pass", "%d of %d" % (good, len(results)))
    control = stages.run(rig.card.link, rig.card.pins, chip_hz=60_000_000, stages=("host", "deadline"), log=log)
    rig.control(control["host"]["ok"] and not control["deadline"]["ok"], "chip_hz=60 MHz fails in deadline")
    if late:
        raise phy_tests.NotMeasured("the link is too slow for %s: %s" % (", ".join(late), results[late[0]]["errors"][0]))


def alarm(number, frame):
    raise TimeLimit


def interrupt(number, frame):
    raise KeyboardInterrupt


def teardown(rig):
    """The PHY and the USB after a test. If a step to put back takes too long, the others still run: each has UNDO seconds."""
    while rig.undos:
        try:
            rig.pi.alarm(UNDO)
            rig.unwind()
        except TimeLimit:
            rig.check(False, "the time limit for putting back")
        finally:
            rig.pi.alarm(0)
    try:
        rig.close_card()
    except Exception as error:                  # noqa: BLE001 - the end has to come
        rig.check(False, "closing OpenOCD", "%s: %s" % (type(error).__name__, error))


def run_test(rig, name, function, network, *args):
    """PASSED, FAILED or NOT_MEASURED."""
    rig.name, rig.passed, rig.controls, missing = name, True, 0, False
    start = rig.pi.now()
    rig.log.add("start", name, function.__doc__.split("\n")[0], None, "limit %d s" % LIMITS[name])
    try:
        rig.pi.alarm(LIMITS[name])
        function(rig, network, *args)
        phy_tests.same_network(rig, network)
    except TimeLimit:
        rig.check(False, "the time limit")
    except KeyboardInterrupt:
        rig.stop = True
        rig.check(False, "interrupted")
    except phy_tests.NotMeasured as reason:
        missing = True
        rig.log.add("condition", name, str(reason), NOT_MEASURED)
    except Exception as error:                  # noqa: BLE001 - the end has to come
        rig.check(False, "ran to its end", "%s: %s" % (type(error).__name__, error))
    finally:
        rig.pi.alarm(0)
        teardown(rig)
    if not missing:
        rig.check(rig.controls > 0, "its negative control ran")
    result = FAILED if not rig.passed else NOT_MEASURED if missing else PASSED
    rig.log.add("end", name, result, {PASSED: True, FAILED: False}.get(result, NOT_MEASURED), "%.0f s" % (rig.pi.now() - start))
    return result


def try_to_boot(rig, sent):
    """One try to give the FPGA the design of its flash, if the one that it has is ours. `sent`: an earlier try has sent JPROGRAM.
    Returns (nothing more to do, JPROGRAM was sent): the second one also says that our design has answered during this end."""
    ocd = None
    try:
        rig.pi.alarm(TRY)
        ocd = rig.pi.open_ocd()
        ours = arty.is_ours(ocd.scan)
        if not ours and not sent:
            rig.info("the design in the FPGA is not ours, left alone")
            if rig.loaded:
                rig.check(False, "our design is still there at the end")
            return True, False
        if ours:
            sent = True
            arty.jprogram(ocd)
        identity, status, still = arty.after_boot(ocd.scan, sleep=rig.pi.sleep)
        rig.check(not still, "our design does not answer any more", "JPROGRAM had no effect" if still else None)
        rig.check(identity & 0x0FFFFFFF == arty.IDCODE, "the IDCODE is the same", "%08X" % identity)
        done = status >> arty.STAT_DONE & 1
        if rig.done is None:                    # --finish does not know it, nor a run that was cut before the load
            rig.info("DONE is now %d" % done, "%08X" % status)
        else:
            rig.check(done == rig.done, "DONE is as before the load: %d" % rig.done, "%08X" % status)
        return not still, True
    except (Exception, TimeLimit) as error:     # noqa: BLE001 - there is another try
        rig.info("this try to load the flash was cut", "%s: %s" % (type(error).__name__, error))
        return False, sent
    finally:
        rig.pi.alarm(0)
        if ocd:
            try:
                ocd.close()
            except Exception as error:          # noqa: BLE001
                rig.info("OpenOCD did not end", "%s: %s" % (type(error).__name__, error))


def openfpgaloader(rig, option, text):
    try:
        code, answer = rig.pi.loader(option)
        rig.check(code == 0, text, (answer.strip().splitlines() or [""])[-1])
    except Exception as error:                  # noqa: BLE001
        rig.check(False, text, "%s: %s" % (type(error).__name__, error))


def finish(rig, network, ports):
    """The board as after a power-up, if it has our design, and Linux with the serial port that OpenOCD took. True if all is well."""
    rig.name, rig.passed = "END", True
    with common.no_interrupts():
        done = sent = False
        for _ in range(2):
            if not done:
                done, sent = try_to_boot(rig, sent)
        if not done:
            rig.check(False, "the FPGA loads again from its flash, by OpenOCD")
            if sent:                            # never on older knowledge: somebody may have loaded another design since
                openfpgaloader(rig, "--reset", "openFPGALoader makes the FPGA load its flash. Nobody can say here whether it did")
            else:
                rig.info("nobody could ask whose design is in the FPGA: left alone")
        openfpgaloader(rig, "--detect", "openFPGALoader sees the FPGA")
        rig.pi.sleep(2)
        now = rig.pi.serial_ports()
        if ports is None:                       # --finish does not know them
            rig.info("the serial ports are now", " ".join(now) or "none")
        else:
            rig.check(now == ports, "the serial ports are those of the start", " ".join(now) or "none")
        if network:
            try:
                rig.pi.alarm(CHECK)
                rig.check(rig.pi.network() == network, "the routes and the root file system of the Pi are as before")
            except (Exception, TimeLimit) as error:     # noqa: BLE001
                rig.check(False, "the routes of the Pi can be read", type(error).__name__)
            finally:
                rig.pi.alarm(0)
    return rig.passed


def detach(out):
    """The rest of this program in the background, in a session of its own, with its output in a file. The first process ends here."""
    sys.stdout.flush()
    try:
        handle = open(out, "ab", buffering=0)
    except OSError:                             # a full disk: --finish goes on without it
        handle = open(os.devnull, "wb")
    with handle, open(os.devnull, "rb") as nothing:
        child = os.fork()
        if child:
            print("it goes on as process %d, and writes to %s" % (child, out), flush=True)
            os._exit(0)
        os.setsid()
        os.dup2(nothing.fileno(), 0)
        os.dup2(handle.fileno(), 1)
        os.dup2(handle.fileno(), 2)


def run(rig, bit, notes, network, ports, ups):
    """All the tests and the end. Returns the exit status."""
    commit = ROOT / "commit.txt"
    rig.log.add("header", "-", "commit", None, commit.read_text().strip() if commit.is_file() else "unknown")
    for note in notes:
        rig.log.add("header", "-", note)
    results = {}
    rig.log.add("header", "-", "serial ports", None, " ".join(ports) or "none")
    rig.log.add("header", "-", "links of the adapter since the Pi started", None, ups)
    tests = (("P0", load, bit), ("P1", selftest), ("P2", phy_tests.identity), ("P3", phy_tests.write_read),
             ("P4", phy_tests.rounds, ups > 0))
    try:
        for name, function, *extra in tests:
            results[name] = run_test(rig, name, function, network, *extra)
            if rig.stop or results[name] != PASSED and name != "P1":
                break
    except KeyboardInterrupt:                   # between two tests
        results["interrupted"] = FAILED
    finally:
        ended = finish(rig, network, ports)
    count = [sum(result == kind for result in results.values()) for kind in (PASSED, FAILED, NOT_MEASURED)]
    status = 1 if count[1] or not ended or rig.log.lost else 0 if count[0] == len(tests) else 3
    rig.log.add("summary", "-", "%d of %d tests passed, %d failed, %d not measured; the end %s"
                % (count[0], len(tests), *count[1:], "as planned" if ended else "FAILED"), {0: True, 1: False, 3: NOT_MEASURED}[status])
    if rig.log.lost:
        print("%d lines of the log could not be written" % rig.log.lost)
        return 1
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bit", type=Path)
    parser.add_argument("--since", help="when we last looked at who uses the board, in UTC: see look.py")
    parser.add_argument("--finish", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("quartet-log"))
    parser.add_argument("--detach", metavar="FILE", help="go on in the background after the look, with the output in FILE")
    args = parser.parse_args()
    if not args.finish and not (args.bit and args.bit.is_file() and args.since):
        parser.error("--bit FILE and --since are needed, or --finish")
    pi = Board()
    if not args.finish:
        try:
            since = look.moment(args.since)
        except ValueError as error:
            parser.error("nothing is loaded: %s" % error)
        try:
            reasons, notes = look.look(pi, since)
            reasons += pi.wrong_adapter()
            network, ports, (ups, _) = pi.network(), pi.serial_ports(), pi.carrier()
        except Exception as error:              # noqa: BLE001 - whatever it is, nobody has looked well
            parser.error("nothing is loaded: the look was cut, %s" % type(error).__name__)
        if not words.install():
            reasons.append("no words.json: make the pack with fpga/acorn/pi/pack.py")
        if reasons:
            parser.error("nothing is loaded: " + "; ".join(reasons))
        print("nobody is here: " + "; ".join(notes))
    rig = Rig(pi, common.Log(args.out / time.strftime("%Y%m%d-%H%M%S")))
    if rig.log.lost and not args.finish:
        parser.error("nothing is loaded: the log cannot be written")
    tempfile.tempdir = str(args.out.resolve())      # the logs of OpenOCD: nothing of ours outside our folders
    if args.detach:
        detach(args.detach)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGALRM, alarm)
    status = 1
    try:
        rig.log.add("header", "-", "here it is", None, look.clock())
        if args.finish:
            status = int(not finish(rig, None, None))
        else:
            status = run(rig, args.bit, notes, network, ports, ups)
    finally:
        rig.log.add("exit", "-", "exit %d" % status)
    return status


if __name__ == "__main__":
    sys.exit(main())
