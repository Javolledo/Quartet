"""What is measured on the ports while the programs of cases.py run on the netlist, from events that go to the log.

  open-drain pins   their level (uio_out) and their enable (uio_oe) are never 1 together: a pin that never sends a 1
                    to the wire has no skew between level and enable that could drive it high
  SPI targets       the time from the falling edge of SCK at the port to the new bit on MISO at the port, and the time
                    left until the rising edge that samples it

The sensor and the flash take their pins as in their README: SCK on ui3, CS on ui5, MISO on uio0."""
import re

OPEN_DRAIN = {"i2c": (0, 1), "onewire": (0,), "ps2": (0, 1, 2, 3), "lin": (0, 2), "can": (0,)}
SPI = ("spi_target", "spi_flash")


def probes(case):
    """{label: signal of the netlist} for one case."""
    found = {}
    for pin in OPEN_DRAIN.get(case, ()):
        found[f"level{pin}"] = f"/bench/chip/uio_out[{pin}]"
        found[f"enable{pin}"] = f"/bench/chip/uio_oe[{pin}]"
    if case in SPI:
        found.update(sck="/bench/chip/ui_in[3]", cs="/bench/chip/ui_in[5]", miso="/bench/chip/uio_out[0]")
    return found


def events(text):
    """(time in ps, label, value) of every change that a probe saw, in the order of the log."""
    return [(int(m[2]), m[1], m[3]) for m in re.finditer(r"^# EV (\w+) (\d+)(?: ps)? (\S+)", text, re.M)]


def open_drain(text, case):
    """(times an open-drain pin drove a 1: its level and its enable 1 together, times an enable moved). A level of 1
    with the enable off does not reach the wire."""
    level, enable, driven, moves = {}, {}, 0, 0
    for _, label, value in events(text):
        kind = label.rstrip("0123456789")
        if kind not in ("level", "enable"):
            continue
        pin, one = label[len(kind):], value.endswith("1")
        before = level.get(pin) and enable.get(pin)
        (level if kind == "level" else enable)[pin] = one
        moves += kind == "enable"
        driven += bool(level.get(pin) and enable.get(pin)) and not before
    return driven, moves


def sck_to_miso(text):
    """(changes of MISO after a falling edge, longest ns from that edge, shortest ns left to the rising edge,
    changes of MISO while SCK was high)."""
    select, clock, fall, waiting = "1", None, None, []
    longest, shortest, count, high = 0.0, 1e12, 0, 0
    for time, label, value in events(text):
        value = value[-1]
        if label == "cs":
            select, fall, waiting = value, None, []
        elif label == "sck":
            if value == "0" and clock == "1":
                fall = time
            elif value == "1" and clock == "0":
                for changed in waiting:
                    shortest = min(shortest, (time - changed) / 1000)
                waiting, fall = [], None
            clock = value
        elif label == "miso" and select == "0":
            if fall is not None:
                count += 1
                longest = max(longest, (time - fall) / 1000)
                waiting.append(time)
            elif clock == "1":
                high += 1
    return count, longest, shortest, high
