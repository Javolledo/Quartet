"""The logic of the scripts without a board, against fake.py. In a checkout it needs the packages of
sw/requirements.txt; from the archive of pack.py it needs Python 3.11 alone.

    .venv/bin/python -B fpga/acorn/pi/dry.py                 the clean run and every fault of fake.FAULTS
    .venv/bin/python -B fpga/acorn/pi/dry.py --sweep 1       also an error and a Ctrl-C after every change of the Pi
    .venv/bin/python -B fpga/acorn/pi/dry.py --mhz 60        the same with a chip at 60 MHz. Without it, at 30

The eFPGA words come from a table, as on the Pi, and the compiler is hidden while the tests run. Logs in a new folder
of /tmp. What the fake cannot show: anything about the card, the Pi or the drivers themselves."""
import argparse
import contextlib
import io
import json
import os
import signal
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402 - the path above; it finds the folders of the rest
import acorn  # noqa: E402
import card_id  # noqa: E402
import fake  # noqa: E402
import rpi  # noqa: E402
import words  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="quartet-dry-"))
HZ = 30_000_000                                 # of the chip: --mhz
ARGS = argparse.Namespace(bit=None, commit=None, ignore_who=False, dry=True)


class Result:
    """One run of run.py on a fresh fake Pi."""

    def __init__(self, names, faults=(), stop_at=None, stop_with=None, alone=False, small=False, at_scan=None):
        self.pi = fake.FakePi(faults=list(faults), stop_at=stop_at, stop_with=stop_with, hz=HZ)
        if at_scan:
            self.pi.at_scan = at_scan[0], lambda: at_scan[1](self.pi)
        folder = Path(tempfile.mkdtemp(dir=OUT))
        self.log = run.common.Log(folder, quiet=True)
        rig = run.common.Rig(self.pi, self.log, small)
        rig.reference = self.pi.reference
        bitstream = self.pi.bitstream(folder)
        self.before = self.pi.initial()
        with contextlib.redirect_stdout(io.StringIO()):
            self.refused = run.preflight(rig, ARGS)
            if not self.refused:
                if alone:                       # as if T0 to T2 had passed: the card is loaded, unless T0 runs
                    self.pi.chip.loaded = names != ["T0"]
                    digest = run.hashlib.sha256(bitstream.read_bytes()).hexdigest()
                    (folder / "passed.json").write_text(json.dumps([digest, "dry", True]))
                self.ok = run.run(rig, names, ARGS, bitstream, folder / "passed.json", "dry")
        self.started = [e["test"] for e in self.log.entries if e["kind"] == "start"]
        self.ends = {e["test"]: e["ok"] for e in self.log.entries if e["kind"] == "end"}
        failed = [e for e in self.log.entries if e["ok"] is False]
        self.failures = ["%s: %s [%s]" % (e["test"], e["text"], e["value"]) for e in failed]

    def wrong(self):
        """What no run may leave behind."""
        found = ["two drivers: %s" % f for f in self.pi.chip.wires.fights[:2]]
        if self.pi.initial() != self.before:
            found.append("the Pi is not as before")
        return found


def check(bad, what, problems):
    print("%-4s %s" % ("FAIL" if problems else "ok", what), flush=True)
    for problem in problems:
        print("       " + str(problem))
    bad += [what] if problems else []


def clean(bad):
    result = Result(list(run.TESTS))
    problems = result.wrong() + ([] if result.ok else result.failures)
    if result.started != list(run.TESTS):
        problems.append("order: %s" % result.started)
    check(bad, "clean run: %d tests pass in order, no two drivers, the Pi as before" % len(result.ends), problems)
    seconds = {e["test"]: e["value"] for e in result.log.entries if e["kind"] == "end"}
    print("       time on the fake, from guesses: %s" % " ".join("%s %s," % item for item in seconds.items()))


def faults(bad, tests):
    for name, (test, text) in fake.FAULTS.items():
        if tests and test not in tests:
            continue
        if test is None:
            result = Result(list(run.TESTS), faults=[name])
            problems = [] if result.refused and not result.pi.changes else ["it started"]
            check(bad, "%-14s refused before any change: %s" % (name, text), problems)
            continue
        names = list(run.FIRST)
        if test in run.FLASH:                   # T9 before the others
            names += run.FLASH[:run.FLASH.index(test) + 1]
        elif test not in run.FIRST:
            names.append(test)
        # After T0, T1, T2 and T9 the later tests are asked for too, and must not start.
        asked = list(run.TESTS) if test in run.FIRST else list(run.FIRST + run.FLASH) if test == "T9" else names
        result = Result(asked, faults=[name])
        want = {n: n != test for n in names[:names.index(test) + 1]}
        problems = result.wrong()
        if name in ("card-flash-wel", "card-flash-wip") and result.pi.chip.flash_orders != [0x05]:
            problems.append("the flash got more orders than one 05: %s" % result.pi.chip.flash_orders)
        if result.pi.chip.trespasses or name == "visitor" and not any(f.startswith("END") for f in result.failures):
            problems.append("%d scans into the design of somebody else" % result.pi.chip.trespasses)
        if name in ("wrong-file", "held") and result.pi.chip.loaded:
            problems.append("the bitstream was loaded")
        if result.ends != want:
            problems += ["results %s, expected %s" % (result.ends, want)] + result.failures[:4]
        check(bad, "%-14s fails %-3s: %s" % (name, test, text), problems)
        first = next((f for f in result.failures if f.startswith(test)), None)
        print("       %s" % (first and first[:150]))


def slow_jtag(bad):
    """CAP not measured: no test fails, the later ones run, and the run is still not a pass."""
    result = Result(list(run.TESTS), faults=[fake.LATE])
    lines = [e for e in result.log.entries if e["test"] == "T1" and e["kind"] in ("condition", "end") and e["ok"] == run.common.NOT_MEASURED]
    problems = result.wrong() + result.failures + ["it counts as a pass"] * result.ok
    problems += ["the results are %s" % result.ends] if len(lines) != 2 or len(result.ends) != len(run.TESTS) else []
    check(bad, "selftest-late  T1 is not measured, the others run, and the run is not a pass", problems)


def spoiled_order(bad):
    """The two ways to an old temperature: with w1-missed T8a fails and says the chip, and with an order that Linux spoils it passes."""
    for name, passes, want in ((fake.SPOILED, True, "'lost': 1, 'missed': 0, 'wrong': 0"), ("w1-missed", False, "'lost': 0, 'missed': 1, 'wrong': 0")):
        result = Result(list(run.FIRST) + ["T8a"], faults=[name])
        said = [str(e["value"]) for e in result.log.entries if e["test"] == "T8a" and "every read of the thermometer" in e["text"]]
        problems = result.wrong() + ([] if result.ends.get("T8a") == passes else ["T8a %s" % result.ends] + result.failures[:3])
        check(bad, "%-14s %s T8a, which says: %s" % (name, "passes" if passes else "fails", want), problems + ["it says %s" % said] * (want not in "".join(said)))


def slow_pads(bad):
    """Wrong words at 25 MHz are a measurement: T13 passes and says so. And the guard of the wires is needed: without it both ends drive one."""
    result = Result(list(run.FIRST) + ["T13"], faults=[fake.SLOW_PADS])
    said = [e for e in result.log.entries if e["test"] == "T13" and "only measured" in e["text"] and "NO" in e["text"]]
    check(bad, "%-14s passes T13, which says that 25 MHz fails" % fake.SLOW_PADS, result.wrong() + [] if result.ok and len(said) == 2 else ["%s, %s" % (result.ends, said)] + result.failures[:3])
    with mock.patch.object(run.TESTS["T13"], "only_inputs", lambda rig: None):
        result = Result(list(run.FIRST) + ["T13"], faults=["wire-held"])
    check(bad, "               and without its look at the card the fake notices two drivers", ["not noticed"] * (not any("two drivers" in one for one in result.wrong())))


def site_window(bad):
    """Who counts as somebody in `who`: not the window of the tmux that the site opens, unless a session is attached."""
    window, person = "pi pts/1 1970-01-07 04:35 (tmux(6172).%0)\n", "pi pts/2 2027-01-02 01:00 (192.0.2.4)\n"
    folder = Path(tempfile.mkdtemp(dir=OUT))
    (folder / "default").touch()
    cases = {"the window of the site": (window, (0, "0\n0\n"), 0), "the window with somebody in it": (window, (0, "0\n1\n"), 1),
             "the window and a person": (window + person, (0, "0\n"), 1), "a tmux that does not answer": (window, (1, "access not allowed\n"), 1),
             "a tmux that has ended": (window, (1, "no server running on /tmp/tmux-1000/default\n"), 0), "nobody": ("", (0, ""), 0),
             "the window and a person at the console": (window + "pi tty1 2027-01-02 01:00\n", (0, "0\n"), 1)}
    for what, (who, tmux, want) in cases.items():
        pi = rpi.Pi.__new__(rpi.Pi)
        pi.SOCKETS, pi.UPLOADS = str(folder / "*"), str(folder / "none")
        pi.run = lambda argv, who=who, tmux=tmux: (0, who) if argv == ["who"] else tmux
        real = open
        with mock.patch.object(rpi.glob, "glob", lambda pattern: [str(folder / "default")] if pattern == pi.SOCKETS else []), \
                mock.patch.object(rpi, "open", lambda path, *a: io.StringIO("1 (x) S 1 0") if str(path).startswith("/proc") else real(path, *a), create=True):
            found = pi.others(False, set())
        check(bad, "others(): %s" % what, [] if len(found) == want else ["found %s" % found])


def die(pi, for_good=False):
    pi.dead, pi.no_more = True, for_good
    raise RuntimeError("openocd closed the connection")


def fail(pi):
    raise fake.Injected("injected with the flash in hand")


def kill(pi, number):
    pi.ignored = signal.getsignal(number) == signal.SIG_IGN         # the flash is being released: then the signal changes nothing
    os.kill(os.getpid(), number)


WAYS_OUT = {"an error": fail, "a dead OpenOCD": die, "an OpenOCD that does not come back": lambda pi: die(pi, True),
            **{name: lambda pi, number=getattr(signal, name): kill(pi, number) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGALRM")}}


def flash_held(pi):
    return pi.chip.control >> acorn.C_FLASH & 1


def says_released(result):
    """Whether the log allows a Reset."""
    ends = [e for e in result.log.entries if e["test"] == "END" and e["kind"] == "condition" and "a Reset or a load may come" in e["text"]]
    return len(ends) == 1 and ends[0]["ok"] is True


def ways_out(bad):
    """Each way out of a test that has the flash, at about ten of the scans with it, the first and the last among them: the chip has let
    go of it before run.py ends, or the log says that no Reset may come. Signals are real ones."""
    for name in run.FLASH:
        last = Result([name], alone=True, small=True).pi.chip.flash_scans
        for what, way in WAYS_OUT.items():
            problems = []
            points = sorted({last, *range(1, last, max(1, last // 9))})
            for at in points:
                result = Result([name], alone=True, small=True, at_scan=(at, way))
                problems += result.wrong() + ["it did not happen"] * (result.pi.at_scan is not None) + ["the run passes"] * (result.ok and not result.pi.ignored)
                if result.pi.no_more:
                    if not flash_held(result.pi) or says_released(result) or not any(run.NO_RESET in f for f in result.failures):
                        problems.append("scan %d: nothing says that no Reset may come: %s" % (at, result.failures))
                elif flash_held(result.pi) or not says_released(result):
                    problems.append("scan %d of %d: the flash is still in hand: %s" % (at, last, result.failures))
            check(bad, "%-3s %s at %d of the %d scans with the flash: %s" % (
                name, what, len(points), last, "NO RESET in the log" if what.endswith("come back") else "released at the end"), problems[:4])


def held_guard(bad):
    """A guard that does not let go, a card that a killed run has left with the flash in hand, and `acorn.py release` for both."""
    result = Result(list(run.FIRST + run.FLASH), faults=[fake.GUARD_HOLDS], small=True)
    problems = result.wrong() + ["it passes"] * result.ok + ["results %s" % result.ends] * (not all(result.ends.values()))
    problems += result.failures if len(result.failures) != 2 or run.NO_RESET not in result.failures[0] else []     # the other is the summary
    check(bad, "guard-holds    fails END: the guard does not release the flash, and no Reset may come", problems)

    result = Result(list(run.TESTS), faults=[fake.LEFT])
    problems = result.wrong() + ["results %s" % result.ends] * (result.ends != {"T0": False})
    problems += ["the flash is still in hand"] * (flash_held(result.pi) or not says_released(result))
    problems += ["T0 does not ask for acorn.py release"] * (not any("acorn.py release" in f for f in result.failures))
    check(bad, "flash-left     fails T0: nothing is loaded over a chip that has the flash, and the end releases it", problems)
    result.pi.chip.control, result.pi.pcie = 1 << acorn.C_FLASH, False
    result.pi.run(["openFPGALoader"])
    check(bad, "               and the fake notices a load with the flash in hand", ["not noticed"] * (not result.wrong()))

    for what, options, loaded, want in (("releases what was left", [fake.LEFT], True, 0), ("sees a guard that holds", [fake.LEFT, fake.GUARD_HOLDS], True, 1),
                                        ("writes nothing into another design", [fake.LEFT], False, None)):
        pi = fake.FakePi(faults=options, hz=HZ)
        pi.chip.loaded = loaded
        ocd = argparse.Namespace(scan=pi.chip.scan, scans=None, close=lambda: None)
        said = io.StringIO()
        with mock.patch.object(acorn, "OpenOcd", lambda: ocd), contextlib.redirect_stdout(said):
            try:
                status = acorn.main(["release"])
            except RuntimeError:
                status = None
        problems = ["exit %s: %s" % (status, said.getvalue())] * (status != want) + ["it wrote"] * bool(pi.chip.trespasses)
        check(bad, "acorn.py release %s" % what, problems + ["the flash is in hand"] * (loaded and flash_held(pi)))


def stubborn(bad):
    """While an OpenOCD lives nobody else can release the flash, so one that does not end is killed."""
    ocd, process = acorn.OpenOcd.__new__(acorn.OpenOcd), mock.Mock()
    process.wait.side_effect = [acorn.subprocess.TimeoutExpired("openocd", 10), 0]
    ocd.process, ocd.socket, ocd.log, ocd.on_pi = process, mock.Mock(), mock.Mock(), False
    with mock.patch.object(ocd, "command", side_effect=TimeoutError, create=True):
        ocd.close()
    check(bad, "an OpenOCD that does not end is killed", ["it lives"] * (not process.kill.called))


def busy(bad):
    """Which processes are a reason not to start."""
    tool = "/usr/bin/fpgas-acorn-flash"
    cases = [("openocd", ["openocd"], True), ("fpgas-acorn-fla", ["/usr/bin/python3", tool, "dump", "x.bin"], True), ("sudo", ["sudo", tool[9:], "dump"], True),
             ("python3", ["/usr/bin/python3", "/usr/local/lib/fpgas-online/fleet/fleet_agent.py"], False), ("bash", ["-bash"], False), ("kthreadd", [""], False)]
    check(bad, "a program that has the flash or JTAG is a reason not to start", [name for name, argv, want in cases if bool(rpi.busy(name, argv)) != want])


def without_t9(bad):
    """T10, T11 and T12 do not start alone if T9 has not passed."""
    for name in run.FLASH[1:]:
        result = Result(list(run.FIRST) + [name])
        problems = ["it started"] if result.started or result.ok else []
        check(bad, "%-14s does not start without T9" % name, problems)


def other_cards(bad):
    """card_id.py, on folders like those of Linux."""
    cases = [("the card", {}, True), ("another device", {"device": 0x7011}, False),
             ("another maker", {"vendor": 0x8086}, False),
             ("another board with the same number", {"subsystem_vendor": 0x10EE, "subsystem_device": 7}, False),
             ("no card", None, False)]
    for what, other, good in cases:
        folder = Path(tempfile.mkdtemp(dir=OUT))
        for name, value in {**card_id.CARD, **other}.items() if other is not None else ():
            (folder / name).write_text("0x%04x\n" % value)
        with contextlib.redirect_stdout(io.StringIO()):
            status = card_id.main([str(folder)])
        check(bad, "card_id.py    %s %s" % ("goes on with" if good else "stops with", what),
              [] if status == (0 if good else 1) else ["exit %d" % status])


def sweep(bad, stride, tests):
    for name in tests or run.TESTS:
        names = [name]                  # alone, as if the first three had passed
        total = Result(names, alone=True, small=True).pi.changes
        for error in (fake.Injected, KeyboardInterrupt):
            problems, said = [], 0
            for at in range(1, total + 1, stride):
                result = Result(names, stop_at=at, stop_with=error, alone=True, small=True)
                wrong = result.wrong()
                if wrong and any("as before" in f or "putting back" in f for f in result.failures):
                    said += 1                   # the error hit the cleaning itself, and the log says so
                elif wrong:
                    problems.append("change %d: %s" % (at, wrong))
            check(bad, "%-3s %s after each of %d changes (every %d.): the Pi as before%s"
                  % (name, error.__name__, total, stride,
                     "; %d times it was the cleaning that failed, and the log says so" % said if said else ""),
                  problems[:5])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sweep", type=int, metavar="STRIDE", help="inject after every STRIDE-th change")
    parser.add_argument("--only", choices=("clean", "faults", "sweep"))
    parser.add_argument("--tests", nargs="+", default=[], choices=list(run.TESTS), help="only the faults and the sweep of these tests")
    parser.add_argument("--mhz", type=int, choices=(30, 60), default=30, help="clock of the chip, 30 without it")
    args = parser.parse_args()
    global HZ
    HZ = args.mhz * 1_000_000
    print("the chip of the fake runs at %d MHz" % args.mhz)
    table = words.TABLE                             # there in the archive of pack.py
    if not table.is_file():
        table = OUT / "words.json"
        words.build(table)
    os.environ["QUARTET_WORDS"] = str(table)
    sys.modules["pysat"] = sys.modules["yowasp_yosys"] = None       # the Pi has neither
    run.signals()
    bad = []
    if args.only in (None, "clean"):
        clean(bad)
    if args.only in (None, "faults"):
        faults(bad, args.tests)
        slow_jtag(bad)
        if not args.tests or "T8a" in args.tests:
            spoiled_order(bad)
            site_window(bad)
        if not args.tests or "T13" in args.tests:
            slow_pads(bad)
        if not args.tests or set(args.tests) & set(run.FLASH):
            without_t9(bad)
            other_cards(bad)
            held_guard(bad)
            ways_out(bad)
            busy(bad)
            stubborn(bad)
    if args.sweep and args.only in (None, "sweep"):
        sweep(bad, args.sweep, args.tests)
    print("logs: %s" % OUT)
    print("FAILED: %d" % len(bad) if bad else "all passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
