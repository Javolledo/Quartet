"""The tests of PLAN.md on the Pi that carries the card, in order, with one log.

    sudo python3 fpga/acorn/pi/run.py --bit quartet-acorn-d40-s3.bit            # all of T0 to T8b
    sudo python3 fpga/acorn/pi/run.py --bit ... T4 T5                           # only these, after T0 to T2 passed
    sudo python3 fpga/acorn/pi/run.py --bit ... --flash FILE T0 T1 T2 T9 T10 T11 T12    # the flash of the card
    python3 fpga/acorn/pi/run.py --dry                                          # no board: fake.py

After a failure of T0, T1 or T2 nothing else runs, and after one of T9 nothing that uses the flash of the card. Whatever a test changes on the Pi is put back, also after an error,
Ctrl-C or a closed terminal. The log is in --out: run.jsonl and run.txt."""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rig as common  # noqa: E402 - the path above
import words  # noqa: E402

import t0_load, t1_selftest, t2_wires, t3_uart, t4_i2c  # noqa: E402,E401
import t5_flash, t6_onewire, t7_drivers, t8a_swap, t8b_stream  # noqa: E402,E401
import t13_outside_clock  # noqa: E402
import t9_flash_id, t10_flash_blocks, t11_flash_image, t12_flash_guard  # noqa: E402,E401

TESTS = {"T0": t0_load, "T1": t1_selftest, "T2": t2_wires, "T3": t3_uart, "T4": t4_i2c, "T5": t5_flash,
         "T6": t6_onewire, "T7": t7_drivers, "T8a": t8a_swap, "T8b": t8b_stream, "T13": t13_outside_clock,
         "T9": t9_flash_id, "T10": t10_flash_blocks, "T11": t11_flash_image, "T12": t12_flash_guard}
FLASH = ("T9", "T10", "T11", "T12")             # only if they are named, and with --flash
FIRST = ("T0", "T1", "T2")
SEEDS = "100, 2001-2002, 3001-3005, 4001-4011, 5001-5002, 6001, 8001-8004, 9001, 13001-13002"
TOOLS = ("openocd", "openFPGALoader", "pinctrl", "dtoverlay", "dtc", "gpiodetect", "modprobe", "dmesg", "hwclock")


class TimeLimit(BaseException):
    """Not an Exception: nothing in a test may swallow it."""


def interrupt(number, frame):
    raise KeyboardInterrupt


def alarm(number, frame):
    raise TimeLimit


def signals():
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, interrupt)
    signal.signal(signal.SIGALRM, alarm)


def preflight(rig, args):
    """Reasons why the run cannot start. Nothing is changed."""
    own = {str(args.bit.resolve())} if args.bit else set()
    wrong = rig.pi.others(args.ignore_who, own)
    if sys.version_info < (3, 11):
        wrong.append("Python 3.11 or later is needed")
    wrong += ["%s is not installed" % tool for tool in rig.pi.missing(TOOLS)]
    if not words.install() and importlib.util.find_spec("pysat") is None:
        wrong.append("no words.json and no eFPGA compiler: make the pack with pack.sh")
    if not rig.pi.exists("/sys/class/tty/ttyAMA0"):
        wrong.append("no ttyAMA0 (dtoverlay=uart0-pi5)")
        return wrong
    if rig.pi.run(["systemctl", "is-active", "serial-getty@ttyAMA0"])[1].strip() == "active":
        wrong.append("a login runs on ttyAMA0: sudo systemctl stop serial-getty@ttyAMA0")
    if rig.pi.holders(rig.pi.TTY):
        wrong.append("ttyAMA0 is open in process %s" % rig.pi.holders(rig.pi.TTY))
    if b"console=ttyAMA0" in rig.pi.read("/proc/cmdline"):
        wrong.append("the kernel console is on ttyAMA0")
    return wrong


def snapshot(rig):
    return {"pins": rig.pins(), "overlays": rig.overlays()}


def step(rig, what, function, *args):
    """One step of putting things back. If it fails it says so and the others still run."""
    try:
        return function(*args)
    except Exception as error:                  # noqa: BLE001
        rig.passed = False
        reason = "%s: %s" % (type(error).__name__, error)
        rig.log.add("condition", rig.name, "putting back failed: " + what, False, reason)
        return None


def restore(rig, before):
    """The net under the undo stacks: also what a program that a test started has left."""
    with common.no_interrupts():
        for name in reversed(step(rig, "list of overlays", rig.overlays) or []):
            if name not in before["overlays"]:
                rig.log.add("info", rig.name, "an overlay was left: removed", None, name)
                step(rig, "overlay " + name, rig.overlay_remove, name)
        now = step(rig, "pin states", rig.pins) or {}
        for gpio, state in before["pins"].items():
            if now.get(gpio) != state:
                step(rig, "GPIO%d" % gpio, rig.pin_restore, gpio, state)


def run_test(rig, name, bitstream, before):
    module = TESTS[name]
    rig.name, rig.passed, rig.controls = name, True, 0
    start = rig.pi.now()
    rig.log.add("start", name, module.__doc__.split("\n")[0], None, "limit %d s" % module.LIMIT)
    try:
        signal.alarm(module.LIMIT)
        try:
            module.test(rig, bitstream) if name == "T0" else module.test(rig)
        finally:
            signal.alarm(0)
    except TimeLimit:
        rig.check(False, "the time limit of %d s" % module.LIMIT)
    except KeyboardInterrupt:
        rig.check(False, "interrupted")
        raise
    except Exception as error:                  # noqa: BLE001 - every test reports and the run goes on
        rig.check(False, "ran to its end", "%s: %s" % (type(error).__name__, error))
    finally:
        with common.no_interrupts():            # also between the steps
            rig.unwind()
            try:
                rig.close_card()
            except Exception as error:          # noqa: BLE001
                rig.check(False, "closing OpenOCD", str(error))
            restore(rig, before)
    rig.check(rig.controls > 0, "its negative control ran")
    missed = rig.passed and name in rig.unmeasured
    rig.log.add("end", name, common.NOT_MEASURED if missed else "passed" if rig.passed else "FAILED", common.NOT_MEASURED if missed else rig.passed,
                "%.0f s" % (rig.pi.now() - start))
    return rig.passed


NO_RESET = "NO RESET and no load of the FPGA before `acorn.py release` has ended with 0"


def final(rig, before, loaded):
    """Rule 5: wires and flash released, and the Pi as it was. loaded: our design has to be there. If another one answers nothing is
    written. Twice, if the first time fails: an OpenOCD that has died is no reason to leave the flash with the chip."""
    rig.name, rig.passed = "END", True
    with common.no_interrupts():
        released, error = None, None
        for _ in range(2):
            try:
                try:
                    released = rig.release_flash()
                finally:                        # OpenOCD ends also if it is not our design that answers
                    rig.close_card()
            except Exception as failure:        # noqa: BLE001 - before T0 there is no chip to release
                error = failure
                rig.info("the card could not be reached: %s" % failure)
            if released is not None:
                break
        if released is not None:
            rig.check(released, "the guard has released the flash: a Reset or a load may come", None if released else NO_RESET)
        elif loaded:
            rig.check(False, "our design still answers", "%s. %s" % (error, NO_RESET))
        restore(rig, before)
        after = step(rig, "look at the Pi", snapshot, rig)
        rig.check(after == before, "the pins and the overlays of the Pi are as before")


def header(rig, args, bitstream):
    commit = args.commit
    if not commit:
        with contextlib.suppress(OSError):
            commit = (common.ROOT / "commit.txt").read_text().strip()
    if not commit:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            command = ["git", "-C", str(common.ROOT), "rev-parse", "HEAD"]
            commit = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    digest = hashlib.sha256(bitstream.read_bytes()).hexdigest() if bitstream else None
    for text, value in (("commit", commit or "unknown"), ("SHA-256 of the bitstream", digest),
                        ("kernel", rig.pi.kernel), ("seeds", SEEDS),
                        ("started", time.strftime("%Y-%m-%d %H:%M:%S %z")), ("dry run", bool(args.dry))):
        rig.log.add("header", "-", text, None, value)
    return digest


def passed_before(state, digest, boot):
    """Whether T0 to T2 passed with this bitstream since the Pi booted, and whether T9 did after them."""
    with contextlib.suppress(OSError, ValueError):
        before = json.loads(state.read_text())
        if before[:2] == [digest, boot]:
            return True, before[2:] == [True]
    return False, False


def run(rig, names, args, bitstream, state, boot):
    digest = header(rig, args, bitstream)
    missing = [name for name in FIRST if name not in names]
    firsts_before, t9_before = passed_before(state, digest, boot)
    if missing and not firsts_before:
        why = "T0, T1 and T2 run first (rule 4): they have not passed here with this bitstream"
        rig.log.add("condition", "-", why, False)
        return False
    if set(names) & set(FLASH[1:]) and "T9" not in names and not (t9_before and missing == list(FIRST)):
        why = "T9 runs before T10, T11 and T12 (rule 7): it has not passed here after this load"
        rig.log.add("condition", "-", why, False)
        return False
    before = snapshot(rig)
    results, firsts = {}, set()
    try:
        for name in sorted(names, key=list(TESTS).index):
            if name == "T9" or (name == "T0" and firsts_before):    # T9 has to pass again
                state.write_text(json.dumps([digest, boot]))
            results[name] = run_test(rig, name, bitstream, before)
            if name in FIRST and not results[name]:
                rig.log.add("info", "-", "%s failed: no later test runs (rule 4)" % name)
                break
            if name == "T9" and not results[name]:
                rig.log.add("info", "-", "T9 failed: no other test uses the flash of the card (rule 7)")
                break
            firsts |= {name} & set(FIRST)
            if name in FIRST and firsts == set(FIRST):
                state.write_text(json.dumps([digest, boot]))
            if name == "T9":
                state.write_text(json.dumps([digest, boot, True]))
    except KeyboardInterrupt:
        rig.log.add("info", "-", "interrupted by the user")
        results["interrupted"] = False
    finally:
        final(rig, before, results.get("T0", firsts_before))
    missed = {name for name, ok in results.items() if ok} & rig.unmeasured
    good = sum(results.values()) - len(missed)
    whole = good + len(missed) == len(names) and rig.passed and not rig.log.lost
    rig.log.add("summary", "-", "%d of %d tests passed" % (good, len(names)), common.NOT_MEASURED if whole and missed else whole,
                " ".join("%s=%s" % (name, common.NOT_MEASURED if name in missed else "pass" if ok else "fail") for name, ok in results.items()))
    if rig.log.lost:
        print("%d lines of the log could not be written: this run is not a pass" % rig.log.lost)
    return good == len(names) and rig.passed and not rig.log.lost


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tests", nargs="*", help="of %s; T0 to T8b and T13 without it" % " ".join(TESTS))
    parser.add_argument("--bit", type=Path, help="bitstream for T0")
    parser.add_argument("--flash", type=Path, help="the flash of the card, read by another tool: for T9 to T12")
    parser.add_argument("--out", type=Path, default=Path("quartet-log"), help="folder of the log")
    parser.add_argument("--commit", help="of the sources, if there is neither commit.txt nor git")
    parser.add_argument("--ignore-who", action="store_true", help="a login that is listed is your own")
    parser.add_argument("--dry", action="store_true", help="no board: the fake of fake.py")
    parser.add_argument("--mhz", type=int, choices=(30, 60), default=30, help="with --dry: the clock of the chip")
    parser.add_argument("--fault", action="append", default=[], help="with --dry: an error on purpose, see fake.FAULTS")
    args = parser.parse_args(arguments)
    unknown = [name for name in args.tests if name not in TESTS]
    if unknown:
        parser.error("no test %s" % " ".join(unknown))
    names = args.tests or [name for name in TESTS if name not in FLASH]
    signals()
    folder = args.out / time.strftime("%Y%m%d-%H%M%S")
    if args.dry:
        import fake                             # only here: the board does not need it
        pi = fake.FakePi(faults=args.fault, hz=args.mhz * 1_000_000)
        rig = common.Rig(pi, common.Log(folder))
        bitstream = args.bit or pi.bitstream(folder)
        rig.reference = pi.reference
        wrong = preflight(rig, args)
        if wrong:
            parser.error("; ".join(wrong))
        ok = run(rig, names, args, bitstream, folder / "passed.json", "dry")
        print("JTAG of the fake: %d scans, %d kbit" % (pi.scans, pi.bits // 1000))
    else:
        if args.fault:
            parser.error("--fault only with --dry")
        if os.geteuid() != 0:
            parser.error("run it with sudo")
        if "T0" in names and not (args.bit and args.bit.is_file()):
            parser.error("T0 needs --bit FILE")
        from rpi import Pi
        if set(names) & set(FLASH) and not (args.flash and args.flash.is_file()):
            parser.error("T9 to T12 need --flash FILE, what another tool has read from the flash of the card")
        rig = common.Rig(Pi(), common.Log(folder))
        rig.reference = args.flash.read_bytes() if args.flash else b""
        wrong = preflight(rig, args) + ["the log cannot be written"] * bool(rig.log.lost)
        if wrong:
            parser.error("; ".join(wrong))
        boot = rig.pi.read("/proc/sys/kernel/random/boot_id").decode().strip()
        ok = run(rig, names, args, args.bit, args.out / "passed.json", boot)
    print("log: %s" % folder)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
