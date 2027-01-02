"""Records the 1-Wire bus on a GPIO of the Raspberry Pi 5 while the kernel drives it. It reads one register of the RP1, again and again,
and changes nothing: no driver, no overlay, no pin. gpiomon cannot do it, as w1-gpio has the pin.

    python3 fpga/acorn/pi/w1_record.py GPIO SECONDS        "ready", and after a SIGTERM or that time one line of JSON.
                                                           A third argument: a file instead of the device

The register is the synchronised level of bank 0: 0x8 of SYS_RIO0, at 0x10000 of /dev/gpiomem0 (pinctrl of raspberrypi/utils has the
same numbers). A process of its own, because in a test with other threads Python would look too seldom."""
import contextlib
import gc
import json
import mmap
import os
import signal
import sys
import time

DEVICE, SIZE, LEVELS = "/dev/gpiomem0", 0x30000, (0x10000 + 0x8) // 4
BLIND = 5000                                    # ns, as in w1_log.py


def record(registers, index, mask, now, stop, limit):
    """(edges, blind) as w1_log.py wants them, until `stop` has something in it or `limit`, a time of now(), comes."""
    edges, blind = [], []
    last, level = now(), registers[index] & mask
    while not stop and last < limit:
        time_ = now()                           # before the look: the level of this look is at least this new
        seen = registers[index] & mask
        if seen != level:
            level = seen
            edges.append((last, now(), int(bool(seen))))
        if time_ - last > BLIND:
            blind.append((last, now()))
        last = time_
    return edges, blind


def main(gpio, seconds, device=DEVICE):
    stop = []
    signal.signal(signal.SIGTERM, lambda number, frame: stop.append(number))
    signal.signal(signal.SIGINT, signal.SIG_IGN)            # Ctrl-C is for run.py, which ends this one
    with contextlib.suppress(OSError):
        os.nice(-10)                                        # of this process only
    handle = os.open(device, os.O_RDONLY)
    registers = memoryview(mmap.mmap(handle, SIZE, mmap.MAP_SHARED, mmap.PROT_READ)).cast("I")
    gc.disable()
    print("ready", flush=True)
    edges, blind = record(registers, LEVELS, 1 << gpio, time.monotonic_ns, stop, time.monotonic_ns() + int(seconds * 1e9))
    print(json.dumps([edges, blind]), flush=True)


if __name__ == "__main__":
    main(int(sys.argv[1]), float(sys.argv[2]), *sys.argv[3:])
