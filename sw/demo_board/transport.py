"""The demo board (RP2350B, MicroPython): the host port of the chip, and its pins from the microcontroller.

    import transport
    link, pins = transport.start()      # selects the project, starts the 60 MHz clock and resets the chip

transfer(data) is what quartet.link.Link takes. Sources of the numbers below:
https://github.com/TinyTapeout/tt-demo-pcb#rp2-pinout and https://github.com/TinyTapeout/tt-micropython-firmware
"""
import time

from machine import PWM, SPI, Pin, SoftSPI, freq

from quartet.link import Link

PROJECT = "tt_um_javolledo_quartet"
CHIP_HZ = 60000000
# The clock of the chip is a PWM output: half the system clock is exact, with a duty cycle of 50 %. From the 150 MHz
# that MicroPython starts with, a request for 60 MHz gives 50 MHz without a word.
SYSTEM_HZ = 2 * CHIP_HZ
SPI_HZ = 8000000                    # the host port takes a sixth of the clock of the chip, 10 MHz

GPIO = {"clk": 16, "rst_n": 14}
for _n in range(8):
    GPIO["ui%d" % _n] = 17 + _n
    GPIO["uio%d" % _n] = 25 + _n
    GPIO["uo%d" % _n] = 33 + _n

_spi = None
_select = None
_clock = None                       # kept, so that the PWM object stays alive


def transfer(data):
    """One command of the host port: select low, the bytes both ways, select high."""
    answer = bytearray(len(data))
    _select.value(0)
    time.sleep_us(1)                # at least 3 clocks of the chip around each edge of the select: 1 us is 60
    _spi.write_readinto(data, answer)
    time.sleep_us(1)
    _select.value(1)
    time.sleep_us(1)
    return answer


def select_project(name=PROJECT):
    """Through the SDK that the board comes with, which knows the address of the project on this shuttle."""
    from ttboard.demoboard import DemoBoard
    board = DemoBoard.get()
    getattr(board.shuttle, name).enable()
    board.clock_project_stop()      # its clock and its choice of system clock are replaced below


def clock(hz=CHIP_HZ):
    global _clock
    freq(2 * hz)                    # before anything that derives its rate from the system clock
    _clock = PWM(Pin(GPIO["clk"]), freq=hz, duty_u16=32768)
    if _clock.freq() != hz:
        raise RuntimeError("the clock is %d Hz instead of %d" % (_clock.freq(), hz))


def reset():
    pin = Pin(GPIO["rst_n"], Pin.OUT, value=0)
    time.sleep_ms(1)
    pin.value(1)
    Pin(GPIO["rst_n"], Pin.IN, Pin.PULL_UP)     # the button of the board can pull it again


def port(baudrate=SPI_HZ, soft=False):
    """SPI on the pins of the host port. They are those of the SPI block 0; soft uses plain pins instead."""
    global _spi, _select
    _select = Pin(GPIO["ui0"], Pin.OUT, value=1)
    wires = {"sck": Pin(GPIO["ui1"]), "mosi": Pin(GPIO["ui2"]), "miso": Pin(GPIO["uo3"])}
    if soft:
        _spi = SoftSPI(baudrate=baudrate, polarity=0, phase=0, **wires)
    else:
        _spi = SPI(0, baudrate=baudrate, polarity=0, phase=0, **wires)


def start(project=PROJECT, baudrate=SPI_HZ, soft=False, hz=CHIP_HZ):
    """(link, pins). project=None keeps what is selected."""
    if project:
        select_project(project)
    clock(hz)
    for name in ["ui%d" % n for n in range(3, 8)]:
        Pin(GPIO[name], Pin.OUT, value=0)
    for n in range(8):
        Pin(GPIO["uio%d" % n], Pin.IN)
        Pin(GPIO["uo%d" % n], Pin.IN)
    port(baudrate, soft)
    reset()
    return Link(transfer), Pins()


class Pins:
    """The pins of the chip from outside. The names are those of the chip: ui3 is an input of the chip, so the
    microcontroller drives it."""

    def drive(self, name, level):
        Pin(GPIO[name], Pin.OUT, value=level)

    def release(self, name):
        Pin(GPIO[name], Pin.IN, None)

    def read(self, name, pull=None):
        """0 or 1. pull "up" or "down" holds a pin that nothing drives."""
        number = GPIO[name]
        if pull == "down":
            # Erratum E9 of the RP2350: a pin that was high can stay high against the pull-down. Take it low first.
            Pin(number, Pin.OUT, value=0)
            pin = Pin(number, Pin.IN, Pin.PULL_DOWN)
        else:
            pin = Pin(number, Pin.IN, Pin.PULL_UP if pull == "up" else None)
        time.sleep_us(2)
        return pin.value()

    def period_us(self, name, periods, timeout_us=100000):
        """Microseconds that so many periods of the wave on a pin take, or None if it stops."""
        pin = Pin(GPIO[name], Pin.IN)
        value, now, diff = pin.value, time.ticks_us, time.ticks_diff
        limit, start = now(), None
        for _ in range(periods + 1):        # one rising edge more than there are periods
            while value():
                if diff(now(), limit) > timeout_us:
                    return None
            while not value():
                if diff(now(), limit) > timeout_us:
                    return None
            if start is None:
                start = now()
        return diff(now(), start)
