"""demo_board/transport.py against a stand-in of the board: what it does to the pins, in order, and what the chip sees.

The stand-in of the SDK does what the public one does when it selects a project (TinyTapeout/tt-micropython-firmware,
f2e54ebe, project_mux.py and demoboard.py): unless its board says apply_configs = False, it stops the clock, gives the
project a reset of its own and releases it. The chip has to be held in reset from before it is selected until its clock
is there: its enables are only 0 after a reset.
"""
import json
import os
import re
import sys
import types

import pytest

from conftest import SW
from quartet import isa
from quartet.asm import assemble

FOLDER = os.path.join(SW, "demo_board")
with open(os.path.join(FOLDER, "transport.py"), encoding="utf-8") as handle:
    SOURCE = handle.read()
with open(os.path.join(FOLDER, "README.md"), encoding="utf-8") as handle:
    README = handle.read()
with open(os.path.join(SW, "README.md"), encoding="utf-8") as handle:
    MANUAL = handle.read()

CLK, RST_N, CS, SCK, UI3, UO4 = 16, 14, 17, 18, 20, 37
UIO, UO = range(25, 33), range(33, 41)
IN, OUT = 0, 1


class BenchBoard:
    """The pins of the microcontroller, the multiplexer of the chip and the state of our tile."""

    def __init__(self, chip):
        self.chip, self.events, self.problems = chip, [], []
        self.pins = {}              # number -> level that the microcontroller drives
        self.hz = self.system = None
        self.selected = self.clean = False      # clean: it has had a reset with its clock since it was selected
        self.reset_us = 0

    def level(self, number):
        return self.pins.get(number, 1 if number == RST_N else 0)       # the board pulls the reset high

    def note(self, *event):
        self.events.append(event)
        if self.level(RST_N) == 0:
            if self.clean and event[:1] != ("sleep",):
                self.clean = False
                self.reset_us = 0
        elif self.selected and not self.clean:
            self.problems.append("selected and out of reset: %s" % (event,))
        if self.selected and not self.clean and (self.level(CS), self.level(SCK)) != (1, 0):
            self.problems.append("selected without select high and clock low: %s" % (event,))
        for number in (*UIO, *UO):
            if number in self.pins:
                self.problems.append("drives GPIO%d: %s" % (number, event))

    def select(self):
        self.selected, self.clean, self.reset_us = True, False, 0
        if not self.hz:
            self.problems.append("selected without a clock")
        self.note("select")

    def set_clock(self, hz):
        if self.selected and self.level(RST_N):
            self.problems.append("the clock changes out of reset")
        self.hz = hz
        self.note("clock", hz)

    def sleep(self, us):
        if self.selected and self.hz and self.level(RST_N) == 0:
            self.reset_us += us
            self.clean = self.reset_us * self.hz >= 4e6         # four clocks
        self.note("sleep", us)

    def transfer(self, data):
        ready = self.selected and self.clean and self.hz and self.level(RST_N) and self.level(CS) == 0
        self.note("transfer", bytes(data))
        return self.chip(data) if ready else bytes(len(data))

    # The modules that transport.py imports

    def machine(self):
        board = self

        class Pin:
            IN, OUT, PULL_UP, PULL_DOWN = 0, 1, 1, 2

            def __init__(self, number, mode=None, pull=None, value=None):
                self.number = number
                if mode == OUT:
                    board.pins[number] = value if value is not None else board.level(number)
                elif mode == IN:
                    board.pins.pop(number, None)
                if mode is not None:
                    board.note("pin", number, mode, value)

            def value(self, level=None):
                if level is None:
                    return board.level(self.number)
                board.pins[self.number] = level
                board.note("level", self.number, level)

        class PWM:
            def __init__(self, pin, freq, duty_u16):
                assert pin.number == CLK and board.system == 2 * freq
                board.set_clock(freq)

            def freq(self):
                return board.hz

        class SPI:
            def __init__(self, *number, **options):
                board.note("spi", *number)

            def write_readinto(self, data, answer):
                answer[:] = board.transfer(data)

        class UART:
            def __init__(self, number, baudrate, tx, rx):
                # Table of functions of the RP2350: TX on every fourth pin, RX after it, block 1 in the second four
                assert number == 1 and tx.number % 4 == 0 and rx.number % 4 == 1
                assert all((n + 4) // 8 % 2 == number for n in (tx.number, rx.number))
                self.waiting = b""
                board.uart = self
                board.note("uart", baudrate, tx.number, rx.number)

            def read(self):
                data, self.waiting = self.waiting, b""
                return data or None

        def freq(hz):
            board.system = hz
            board.note("system", hz)

        return types.SimpleNamespace(Pin=Pin, PWM=PWM, SPI=SPI, SoftSPI=SPI, UART=UART, freq=freq)

    def sdk(self):
        world = self

        class Shuttle:
            def __getattr__(self, name):
                if name != "tt_um_javolledo_quartet":
                    raise AttributeError("What is '%s'?" % name)
                # The first look reads the name of the shuttle from another project, and moves the reset for it
                world.pins[RST_N] = 0
                world.pins.pop(RST_N)
                world.events.append(("look",))
                return types.SimpleNamespace(enable=self.enable)

            def enable(self):
                world.selected = False
                for number in UIO:
                    world.pins.pop(number, None)
                world.select()
                if sdk.apply_configs:
                    sdk.clock_project_stop()
                    for level in (0, 1):
                        world.pins[RST_N] = level
                        world.sleep(2000)
                    world.pins.pop(RST_N)
                    world.note("first reset of the SDK")
                return True

        sdk = types.SimpleNamespace(shuttle=Shuttle(), apply_configs=True,
                                    clock_project_stop=lambda: self.set_clock(None))
        return types.SimpleNamespace(DemoBoard=types.SimpleNamespace(get=lambda: sdk)), sdk


def load(monkeypatch, chip, source=SOURCE):
    """(transport, board, SDK) with the stand-ins in place."""
    board = BenchBoard(chip)
    demoboard, sdk = board.sdk()
    monkeypatch.setitem(sys.modules, "machine", board.machine())
    monkeypatch.setitem(sys.modules, "ttboard", types.ModuleType("ttboard"))
    monkeypatch.setitem(sys.modules, "ttboard.demoboard", demoboard)
    monkeypatch.setitem(sys.modules, "time", types.SimpleNamespace(
        sleep_us=board.sleep, sleep_ms=lambda ms: board.sleep(1000 * ms)))
    transport = types.ModuleType("transport")
    exec(source, transport.__dict__)
    return transport, board, sdk


def place(board, *event):
    """Where the last event that starts so is."""
    return max(i for i, found in enumerate(board.events) if found[:len(event)] == event)


def test_the_chip_is_held_in_reset_from_before_it_is_selected(monkeypatch, chip):
    transport, board, sdk = load(monkeypatch, chip)
    link, _ = transport.start()
    assert board.problems == []
    order = [place(board, *event) for event in (("look",), ("pin", RST_N, OUT, 0), ("clock", 60000000), ("select",),
                                                ("level", RST_N, 1), ("transfer", bytes((0x70, 0, 0, 0, 0, 0))))]
    assert order == sorted(order), board.events
    assert sdk.apply_configs is True                # as it was
    assert link.read_word(isa.CHIP, isa.CHIP_ID) == isa.ID_VALUE


def test_a_second_start_and_one_that_keeps_the_project(monkeypatch, chip):
    transport, board, _ = load(monkeypatch, chip)
    transport.start()
    transport.start(soft=True, hz=30000000, baudrate=4000000)
    transport.start(project=None)
    assert board.problems == []


def test_start_ends_with_an_error_if_the_id_is_wrong(monkeypatch, chip):
    chip.id = 0x5111
    transport, _, _ = load(monkeypatch, chip)
    with pytest.raises(RuntimeError, match="0x5111 instead of 0x5112"):
        transport.start()


PLANTED = {
    "the SDK gives its own reset": ("board.apply_configs = False", "board.apply_configs = True"),
    "selected before the reset": ("    reset_pin = hold()\n", "    select_project(board, design)\n    reset_pin = hold()\n"),
    "no reset": ("    reset_pin = hold()\n", "    reset_pin = Pin(GPIO[\"rst_n\"])\n"),
    "no clock": ("    clock(hz)\n", ""),
    "select low": ("Pin(GPIO[\"ui0\"], Pin.OUT, value=1)", "Pin(GPIO[\"ui0\"], Pin.OUT, value=0)"),
    "no time in reset": ("    time.sleep_ms(1)                # power", "    # power"),
}


@pytest.mark.parametrize("name", PLANTED)
def test_a_planted_error_is_noticed(monkeypatch, chip, name):
    right, wrong = PLANTED[name]
    assert SOURCE.count(right) == 1
    transport, board, _ = load(monkeypatch, chip, SOURCE.replace(right, wrong))
    try:
        transport.start()
    except RuntimeError:
        return
    assert board.problems


def test_the_letter_of_the_readme(monkeypatch, chip, tmp_path):
    """The lines of README.md, with the program of the manual: the letter that the host sends is what the UART reads."""
    script = re.search(r"<!-- run: uart -->\n```python\n(.*?)```", README, re.S)[1]
    program = assemble(re.search(r"<!-- file: uart_tx.s -->\n```asm\n(.*?)```", MANUAL, re.S)[1], "uart_tx.s")
    transport, board, _ = load(monkeypatch, chip)

    def sent(chip, cluster, mask):
        board.uart.waiting += bytes([chip.memory[cluster, isa.data_address(0, 1)]])

    chip.on_mail = sent
    monkeypatch.setitem(sys.modules, "transport", transport)
    (tmp_path / "tx.json").write_text(json.dumps(program.to_dict()))
    monkeypatch.chdir(tmp_path)
    printed = []
    exec(script, {"print": printed.append})
    assert printed == [b"A"]
    assert ("uart", 115200, UI3, UO4) in board.events
    assert chip.run() == 0b0001
