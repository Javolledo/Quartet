"""What goes to the board, run by the Unix port of MicroPython: transport.py, quartet.link and selftest.py, with
stand-ins for the hardware modules. The stand-in of the SPI block answers what the simulation answered.

    TRACE=trace.json .venv/bin/python -B verif/bench/run.py sw/demo_board/tests
    micropython -X heapsize=64M sw/demo_board/tests/micropython_check.py trace.json
"""
import json
import sys
import time

HERE = sys.argv[0].rsplit("/", 1)[0] if "/" in sys.argv[0] else "."
sys.path.insert(0, HERE + "/..")            # demo_board
sys.path.insert(1, HERE + "/../..")         # sw: quartet

events = []                                 # what transport.py did to the hardware
levels = {}


class Calls:
    """The recorded calls, one after the other; a call that differs from the recorded one is an error."""

    def __init__(self, calls):
        self.calls, self.at = calls, 0

    def take(self, name, args):
        if self.at >= len(self.calls):
            raise RuntimeError("one call more than in the simulation: %s %s" % (name, args))
        recorded = self.calls[self.at]
        self.at += 1
        if recorded[0] != name or recorded[1] != args:
            raise RuntimeError("call %d is %s %s, in the simulation %s %s" % (self.at, name, args, recorded[0],
                                                                              recorded[1]))
        return recorded[2]


class Stand:
    pass


class Pin:
    IN, OUT, PULL_UP, PULL_DOWN = 0, 1, 1, 2

    def __init__(self, number, mode=None, pull=None, value=None):
        self.number = number
        if mode is not None:
            events.append(("pin", number, mode, value))
        if value is not None:
            levels[number] = value

    def value(self, level=None):
        if level is None:
            if self.number == 33:                   # uo0: a wave of 1 ms
                return time.ticks_us() // 500 & 1
            return levels.get(self.number, 0)
        levels[self.number] = level
        events.append(("level", self.number, level))


class PWM:
    def __init__(self, pin, freq, duty_u16):
        events.append(("pwm", pin.number, freq, duty_u16))
        self.hz = freq

    def freq(self):
        return self.hz


class SPI:
    calls = None

    def __init__(self, number=None, **options):
        events.append(("spi", number, options["sck"].number, options["mosi"].number, options["miso"].number,
                       options["baudrate"]))

    def write_readinto(self, data, answer):
        words = [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)]
        cluster, address = words[0] >> 12 & 7, words[0] & 0xFFF
        if SPI.calls is None:                       # start() reads the ID
            assert words == [0x7000, 0, 0], words
            events.append(("id",))
            answer[4:] = b"\x51\x12"
            return
        if words[0] & 0x8000:
            recorded = SPI.calls.calls[SPI.calls.at][1]
            # quartet.link takes a word or a list: the record keeps which of the two
            value = words[1] if len(recorded) == 3 and isinstance(recorded[2], int) else words[1:]
            SPI.calls.take("write", [cluster, address, value])
            return
        count = len(words) - 2
        recorded = SPI.calls.calls[SPI.calls.at][1]
        args = [cluster, address] if len(recorded) == 2 and count == 1 else [cluster, address, count]
        for i, word in enumerate(SPI.calls.take("read", args)):
            answer[4 + 2 * i] = word >> 8
            answer[5 + 2 * i] = word & 0xFF


class Recorded:
    """pins of the self-test, answered by the record."""

    def __init__(self, calls):
        self.calls = calls

    def drive(self, name, level):
        self.calls.take("pin_drive", [name, level])

    def release(self, name):
        self.calls.take("pin_release", [name])

    def read(self, name, pull=None):
        recorded = self.calls.calls[self.calls.at][1]
        return self.calls.take("pin_read", [name] if len(recorded) == 1 else [name, pull])

    def period_us(self, name, periods):
        return self.calls.take("pin_period_us", [name, periods])


machine = Stand()
machine.Pin, machine.PWM, machine.SPI, machine.SoftSPI, machine.UART = Pin, PWM, SPI, SPI, Stand
machine.freq = lambda hz: events.append(("freq", hz))
sys.modules["machine"] = machine

design, board = Stand(), Stand()
design.enable = lambda: events.append(("enable", board.apply_configs))
board.apply_configs = True
board.shuttle = Stand()
board.shuttle.tt_um_javolledo_quartet = design
board.clock_project_stop = lambda: events.append(("sdk clock off",))
sdk, demoboard = Stand(), Stand()
demoboard.DemoBoard = Stand()
demoboard.DemoBoard.get = lambda: board
sys.modules["ttboard"], sys.modules["ttboard.demoboard"] = sdk, demoboard
sdk.demoboard = demoboard

import selftest
import transport

with open(sys.argv[1]) as handle:
    trace = json.load(handle)
link, pins = transport.start()
order = [events.index(event) for event in (("pin", 14, 1, 0), ("pwm", 16, 60000000, 32768), ("enable", False),
                                           ("level", 14, 1), ("id",))]
assert order == sorted(order) and board.apply_configs, events     # sw/tests/test_demo_board.py has the whole of it
assert ("freq", 120000000) in events and ("pwm", 16, 60000000, 32768) in events
assert ("spi", 0, 18, 19, 36, 8000000) in events
assert [e for e in events if e[0] == "level" and e[1] == 14] == [("level", 14, 1)]

# transport.Pins on the stand-ins
pins.drive("ui3", 1)
assert levels[20] == 1 and pins.read("uio0", "up") == 0 and pins.read("uio0", "down") == 0
pins.release("uio0")
us = pins.period_us("uo0", 5)
assert 4500 < us < 5500, us
assert pins.period_us("uo1", 1, timeout_us=2000) is None

SPI.calls = calls = Calls(trace["calls"])
results = selftest.run(link, Recorded(calls), quick=trace["quick"], stages=trace["stages"])
assert calls.at == len(calls.calls), "%d calls of the simulation were not made" % (len(calls.calls) - calls.at)
for name, entry in trace["results"].items():
    for key, value in entry.items():
        assert results[name][key] == value, "%s %s: %s in MicroPython, %s in the simulation" % (
            name, key, results[name][key], value)
print("%s %s: %d calls, the same results as in the simulation" % (sys.implementation.name,
                                                                 ".".join(str(n) for n in sys.version_info[:3]),
                                                                 calls.at))
