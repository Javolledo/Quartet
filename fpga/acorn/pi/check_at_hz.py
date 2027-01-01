"""examples/linux_board/pi/check.py, unchanged, with three things it cannot know:

1. the chip of this card runs at QUARTET_HZ, and check.py builds its programs for 60 MHz;
2. it takes the first IIO device and the first remote-control device of the Pi, and a Pi 5 may have others already:
   here only those that appear after the start count;
3. a Pi without ir-keytable: the scancode is then read from /dev/lirc, which is said in the output."""
import functools
import glob
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples/linux_board/pi"))

import check  # noqa: E402 - the path above; it adds its own folders
from rpi import Pi  # noqa: E402
import words  # noqa: E402

words.install()                                 # the Pi has no eFPGA compiler
check.lb.build = functools.partial(check.lb.build, hz=int(os.environ["QUARTET_HZ"]))
OLD = {pattern: set(glob.glob(pattern)) for pattern in ("/sys/bus/iio/devices/iio:device*", "/sys/class/rc/rc*")}
wait_for_glob = check.wait_for_glob


def only_new(pattern, timeout=10.0):
    if pattern not in OLD:
        return wait_for_glob(pattern, timeout)
    for _ in range(int(timeout * 10)):
        found = sorted(set(glob.glob(pattern)) - OLD[pattern])
        if found:
            return found[0]
        check.time.sleep(0.1)
    raise TimeoutError("no new %s" % pattern)


def from_lirc(rc_dev, trigger_fn, timeout=3.0):
    """check.capture_nec_scancode without ir-keytable."""
    pi = Pi()
    pi.write("/sys/class/rc/%s/protocols" % rc_dev, "nec\n")
    fd = pi.lirc_open(os.path.basename(glob.glob("/sys/class/rc/%s/lirc*" % rc_dev)[0]))
    try:
        trigger_fn()
        code = pi.lirc_scancode(fd, timeout)
    finally:
        pi.lirc_close(fd)
    if code is None:
        raise TimeoutError("no NEC scancode from /dev/lirc")
    return code


check.wait_for_glob = only_new
if not shutil.which("ir-keytable"):
    print("ir-keytable is not installed: the scancodes of the live swap are read from /dev/lirc")
    check.capture_nec_scancode = from_lirc
sys.exit(check.main())
