"""run.py without a board, on fake.py: what it does in which order, that its end always comes and when, and that each correction of
the review is needed: the old code is put back, and has to be noticed.

    .venv/bin/python -B fpga/arty/pi/test_run.py"""
import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402 - the path above
import fake  # noqa: E402
import phy_tests  # noqa: E402

PROMISED = 17 * 60                              # seconds, in PLAN.md


class Result:
    """All of main() on a fake Pi."""

    def __init__(self, fault=None, hang=None, event=None, finish=False, patches=(), out=None, **change):
        self.world = world = fake.World(fault, hang, event)
        for name, value in change.items():
            setattr(world, name, value)

        def noted(name, function):
            def test(rig, *args):
                world.calls.append(name)
                return function(rig, *args)
            test.__doc__ = function.__doc__
            return test

        reasons = ["a terminal is open"] if fault == "somebody is there" else []
        since = time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + (7200 if fault == "a date to come" else -3600)))
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            bit = Path(folder, "quartet.bit")
            bit.write_bytes(b"a bitstream")
            digest = hashlib.sha256(b"another" if fault == "another SHA-256" else b"a bitstream").hexdigest()
            arguments = ["--finish"] if finish else ["--bit", str(bit), "--since", since]
            for target, name, value in (
                    (run, "Board", lambda: world), (run, "planned", lambda: [digest]), (run.words, "install", lambda: True),
                    (run.look, "look", lambda host, since: (reasons, [])), (run.signal, "signal", lambda *args: None),
                    (run, "selftest", noted("P1", run.selftest)), (phy_tests, "station", fake.station(world)),
                    (phy_tests, "identity", noted("P2", phy_tests.identity)), (phy_tests, "write_read", noted("P3", phy_tests.write_read)),
                    (phy_tests, "rounds", noted("P4", phy_tests.rounds)),
                    (sys, "argv", ["run.py", *arguments, "--out", out or folder + "/log"]), *patches):
                stack.enter_context(mock.patch.object(target, name, value))
            stack.enter_context(mock.patch.dict(sys.modules, selftest=fake.Selftest(world)))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            try:
                self.status = run.main()
            except SystemExit as error:
                self.status = error.code
            finally:
                tempfile.tempdir = None
            self.text = "".join(path.read_text() for path in Path(folder, "log").glob("*/run.txt"))
            entries = [json.loads(line) for path in Path(folder, "log").glob("*/run.jsonl") for line in path.read_text().splitlines()]
            assert [entry["text"] for entry in entries if entry["text"] not in self.text] == []
            assert len(entries) == len(self.text.splitlines())
        self.calls, self.design = world.calls, world.design
        self.ends = re.findall(r"(P\d)\s+end\s+(passed|FAILED|not measured)", self.text)
        last = self.text.strip().split("\n")[-1]
        assert not self.text or last.endswith("exit %d" % self.status), last
        assert not re.search(r"PASS.*not measured", self.text.replace("0 not measured", "")), self.text
        self.failed = re.findall(r"FAIL \S+\s+(?:condition|control)\s+(.*)", self.text)


LEFT = ["detect"]
END = ["JPROGRAM", "detect"]
ALL = ["load", "P1", "P2", "P3", "P4"]
CASES = {                                       # fault: exit status, what is done in order, whose design is there at the end
    None: (0, [*ALL, *END], "flash"),
    "somebody is there": (2, [], "another"), "wrong adapter": (2, [], "another"), "a date to come": (2, [], "another"),
    "another FPGA": (1, LEFT, "another"), "another SHA-256": (1, LEFT, "another"),
    "the load breaks off": (1, ["load", *LEFT], None),
    "the clock is another": (1, ["load", *END], "flash"),
    "a route moves with the load": (1, ["load", *END], "flash"),
    "a route moves in P1": (1, ["load", "P1", *END], "flash"),
    "a stage fails": (1, [*ALL, *END], "flash"), "slow, and a stage fails": (1, [*ALL, *END], "flash"),
    "the link is too slow": (3, [*ALL, *END], "flash"),
    "never a cable": (3, [*ALL, *END], "flash"), "first link": (0, [*ALL, *END], "flash"),
    "no cable": (1, [*ALL, *END], "flash"),
    "slow link bit": (0, [*ALL, *END], "flash"), "the speed comes late": (0, [*ALL, *END], "flash"),
    "JPROGRAM without effect": (1, [*ALL, "JPROGRAM", "JPROGRAM", "reset", "detect"], "flash"),
    "no DONE": (1, [*ALL, *END], "flash"), "no design before": (0, [*ALL, *END], "flash"),
    "OpenOCD opens at the second try": (0, [*ALL, "no OpenOCD", *END], "flash"),
    "OpenOCD does not open at the end": (1, [*ALL, "no OpenOCD", "no OpenOCD", "detect"], "ours"),
    "a serial port is lost": (1, [*ALL, *END], "flash"),
}


def old_negotiate(rig, mdio, value, network):
    """As it was: it wants a loss and a link, also if there was no link to lose."""
    _, changes = rig.pi.carrier()
    mdio.write(phy_tests.PHY, phy_tests.ANAR, value | phy_tests.SELECTOR)
    phy_tests.restart(mdio)
    text, up = phy_tests.watch(rig, "link", lambda text: phy_tests.linked(text) and rig.pi.carrier()[1] >= changes + 2
                               and phy_tests.abilities(text, "Link partner advertised") is not None)
    phy_tests.same_network(rig, network)
    return text, up


def old_settled(rig, mdio):
    """As it was: one look, at once."""
    mdio.read(phy_tests.PHY, phy_tests.BMSR)
    return mdio.read(phy_tests.PHY, phy_tests.BMSR)


class FullDisk:
    """A log on a disk that is full after some lines."""

    def __init__(self, lines):
        self.lines = lines

    def write(self, text):
        self.lines -= 1
        if self.lines < 0:
            raise OSError(28, "No space left on device")

    def flush(self):
        pass


def full_disk(lines, old=False):
    """A run whose log stops after so many lines. old: with the way of writing that it had."""
    def start(log, folder):
        log.json, log.text, log.folder, log.quiet, log.entries, log.lost = FullDisk(lines), FullDisk(lines), folder, True, [], 0

    def add(log, kind, test, text, ok=None, value=None):
        log.entries.append({"kind": kind, "test": test, "text": text, "ok": ok, "value": value})
        log.text.write(text)

    patches = [(run.common.Log, "__init__", start)] + [(run.common.Log, "add", add)] * old
    try:
        return Result(patches=patches)
    except OSError:
        return None


def somebody_loads(world):
    world.design = "another"


class Foreign:
    """Somebody else's design: USER1 and USER2 give zeros. It notes what is sent to it."""

    def __init__(self):
        self.writes = 0

    def scan(self, ir, data, bits):
        acorn = run.arty.acorn
        self.writes += ir == acorn.USER1 or ir == acorn.USER2 and data >> acorn.REG_W - 1
        return 0


def writes(test, *args):
    """How many scans that could change something a test sends to a design that is not ours, with the real station()."""
    design = Foreign()

    class Pi(run.Board):
        sleep = staticmethod(lambda seconds: None)

        def open_card(self):
            return run.arty.Card(design.scan), lambda: None

        def network(self):
            return "same"

    class Quiet:
        def add(self, *args):
            pass

    rig = run.Rig(Pi(), Quiet())
    try:
        test(rig, "same", *args)
    except Exception as error:                  # noqa: BLE001
        return design.writes, str(error)
    return design.writes, ""


def old_question(rig, sent):
    """As it was: that the design is ours is known from the load, and not from this end."""
    done, sent = TRY_TO_BOOT(rig, sent)
    return done, sent or rig.loaded


TRY_TO_BOOT = run.try_to_boot


def erased(patches=()):
    """A visitor loads at many moments after our load, and at the end OpenOCD does not open: (moments, designs erased)."""
    fault = "OpenOCD does not open at the end"
    kinds = Result(fault).world.kinds
    first, last = kinds.index("loader") + 1, len(kinds) - 1 - kinds[::-1].index("loader")
    got = [Result(fault, event=(step, somebody_loads), patches=patches) for step in range(first, last, 5)]
    return len(got), sum(result.design != "another" for result in got)


def undone_after_a_limit():
    """A step of putting back that takes too long does not skip those that are left."""
    world, seen = fake.World(), []
    rig = run.Rig(world, mock.Mock())
    rig.undo(seen.append, "the first change")
    rig.undo(world.sleep, 1000)
    with mock.patch.object(run.signal, "signal"):
        run.teardown(rig)
    return seen == ["the first change"] and not rig.passed and world.t <= run.UNDOS * run.UNDO


def planted():
    """(what, whether it was noticed)."""
    last = "at the end register 4 is 01E1 again, and the Pi sees it"
    yield "1: two changes of the carrier wanted", Result(patches=[(phy_tests, "negotiate", old_negotiate)]).failed == [last]
    effectless = Result("JPROGRAM without effect", patches=[(run.arty, "is_ours", lambda scan, real=run.arty.is_ours, seen=[]:
                                                             not seen and not seen.append(1) and real(scan))])
    yield "2: nobody asks whether our design is still there", effectless.status == 0        # so the question is what notices it
    always = [(run.arty, "is_ours", lambda scan: True)]
    yield "3: JPROGRAM without a question", "JPROGRAM" in Result("another SHA-256", patches=always).calls
    yield "the same with --finish", "JPROGRAM" in Result(finish=True, patches=always).calls
    moments, gone = erased([(run, "try_to_boot", old_question)])
    yield "a1: --reset on what was known from the load: %d of %d" % (gone, moments), gone > 0
    with mock.patch.object(run.arty.Card, "_ask", lambda card: None), mock.patch.object(run.arty.Card, "status", lambda card: {"clk_div": 48}):
        yield "a5: no question before the first write", writes(phy_tests.identity)[0] > 0 and writes(run.selftest)[0] > 0
    yield "9: one look at register 1", Result("slow link bit", patches=[(phy_tests, "settled", old_settled)]).status == 1


def main():
    clean = Result()
    for fault, (status, calls, design) in CASES.items():
        got = Result(fault)
        assert (got.status, got.calls, got.design) == (status, calls, design), (fault, got.status, got.calls, got.design, got.failed)
    print("%d ways for a run to go, and each one ends as it has to. A clean one takes %d s" % (len(CASES), clean.world.t))

    count = 0
    for what, noticed in planted():
        assert noticed, what
        count += 1
    print("%d planted errors of the script, all noticed" % count)

    moments, gone = erased()
    assert gone == 0
    print("a visitor loads and OpenOCD does not open at the end: %d moments, %d designs erased" % (moments, gone))
    for test in (run.selftest, phy_tests.identity, phy_tests.write_read, phy_tests.rounds):
        count, said = writes(test)
        assert count == 0 and run.FOREIGN in said, (test, count, said)
    print("P1 to P4 write nothing into a design that is not ours")
    assert undone_after_a_limit()

    for lines in range(0, 100, 7):
        got = full_disk(lines)
        assert (got.status, got.calls[-2:], got.design) == (1, END, "flash"), (lines, got.calls)
        assert full_disk(lines, old=True) is None
    print("a full disk stops no run and no end, but it is not a pass. With the old way of writing it did")

    nowhere = __file__ + "/log"                 # no folder can be made there
    got = Result(out=nowhere)
    assert (got.status, got.calls) == (2, []), got.calls
    got = Result(out=nowhere, finish=True, design="ours")
    assert (got.status, got.calls, got.design) == (0, END, "flash"), got.calls
    print("without any log no run begins, and --finish still works")

    # --finish: our design, that of somebody else, and no OpenOCD
    for design, calls, status in (("ours", END, 0), ("another", LEFT, 0), ("flash", LEFT, 0)):
        got = Result(finish=True, design=design)
        assert (got.calls, got.status) == (calls, status), (design, got.calls, got.failed)
    got = Result(finish=True, design="ours", hang=(0, None))
    assert "JPROGRAM" not in got.calls and "reset" not in got.calls and got.status == 1 and "nobody could ask whose" in got.text
    print("--finish takes away our design only, and nothing if nobody can say whose it is")

    # Somebody else loads in the middle, at any step after our load
    first = clean.world.kinds.index("loader") + 1
    last = len(clean.world.kinds) - 1 - clean.world.kinds[::-1].index("loader")      # the one of --detect
    tried = 0
    for step in range(first, last, 7):
        got = Result(event=(step, somebody_loads))
        if "JPROGRAM" in got.calls[:-1] and got.design == "another" and got.status == 0:
            continue                            # after our end
        after = got.world.kinds[step:]
        assert got.status == 1 and "reset" not in got.calls, (step, got.calls)
        assert got.design == "another", (step, got.calls, after[:5])
        tried += 1
    print("somebody else loads in the middle: %d moments, and that design is never taken away" % tried)

    # A hang at every step: alone, and with everything after it
    assert run.LONGEST <= PROMISED, run.LONGEST
    worst, hangs = 0, 0
    for step in range(len(clean.world.kinds)):
        for number in (1, None, "slow"):
            if number == "slow" and step % 5:
                continue                        # these take the longest
            got = Result(hang=(step, number))
            assert got.world.t <= run.LONGEST, (step, number, got.world.t)
            assert got.calls[-1:] == ["detect"] or got.status == 2, (step, number, got.calls)
            assert number != 1 or got.design in ("flash", "another"), (step, got.calls, got.design, got.failed)
            worst, hangs = max(worst, got.world.t), hangs + 1
    print("%d hangs: the end always comes, after %d s at most. By the limits %d s, and the plan promises %d" % (
        hangs, worst, run.LONGEST, PROMISED))


if __name__ == "__main__":
    main()
