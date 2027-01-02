"""The PIO of the RP1 of a Raspberry Pi 5 as a serial controller with its own clock of 200 MHz: a clock, two data lines and a select, on the four wires of
the card. It uses the ioctls of /dev/pio0 (rp1_pio_if.h of raspberrypi/utils), which the group gpio may open. Standard library only.

    python3 fpga/acorn/pi/pio.py            a trial with no pin: how fast the kernel feeds a state machine. It changes no GPIO

    out pins, 2  side 0 [half - 1]          the data change with the falling edge of the clock
    nop          side 1 [half - 1]          and stay for the whole half after the rising one

If the next word is late the clock waits low. So a slow Linux makes the clock irregular, never wrong."""
import ctypes
import fcntl
import os
import struct
import sys
import time

DEVICE, CLOCK_HZ = "/dev/pio0", 200_000_000
CLOCK, SELECT, DATA = 4, 3, 14                  # GPIOs. DATA and the next one. The select has the pull-up of 1.8 kOhm, so the slow line is there
PINS = (CLOCK, SELECT, DATA, DATA + 1)
MAGIC, IN, INOUT = 102, 1, 3
ORIGIN_ANY = 0xFFFF
OUT_2, NOP, SIDE = 0x6002, 0xA042, 0x1000
SET_PINS = 0xE000
FUNCTION = 7                                    # of a GPIO, for the PIO: RP1_GPIO_FUNC_PIO. pinctrl calls it a7
TO_SM, MACHINES, FIFO = 0, 4, 8


def program(half):
    """half: clocks of the state machine in each half of the clock, 1 to 16."""
    if not 1 <= half <= 16:
        raise ValueError("a half has 1 to 16 clocks")
    return [OUT_2 | half - 1 << 8, NOP | SIDE | half - 1 << 8]


def config(origin, div, length=2):
    """CLKDIV, EXECCTRL, SHIFTCTRL, PINCTRL: the clock is the side pin; 32 bits, the highest first, with autopull and all the FIFO for sending."""
    return (div << 16, origin + length - 1 << 12 | origin << 7, 1 << 30 | 1 << 17,
            1 << 29 | 1 << 26 | 2 << 20 | CLOCK << 10 | SELECT << 5 | DATA)


def pairs(first, second):
    """Words for the FIFO from the bits of both lines, the first one on DATA. Both as long, and in the last word zeros after the end."""
    if len(first) != len(second):
        raise ValueError("the two lines have different lengths")
    bits = [b << 1 | a for a, b in zip(first, second)]
    bits += [0] * (-len(bits) % 16)
    return [sum(pair << 30 - 2 * n for n, pair in enumerate(bits[at:at + 16])) for at in range(0, len(bits), 16)]


class Busy(Exception):
    """Somebody else has a state machine."""


class Pio:
    """One state machine, from open() to close(). It takes no pin before take_pins(). close() stops it and frees everything, also if open() was
    interrupted; the pins are of who called."""

    def __init__(self, device=DEVICE):
        self.device, self.fd, self.sm, self.origin = device, None, None, None

    def open(self):
        self.fd = os.open(self.device, os.O_RDWR | os.O_CLOEXEC)
        taken = [sm for sm in range(MACHINES) if self._call(22, "H", 1 << sm)]
        if taken:
            raise Busy("state machines %s of the PIO are taken" % taken)
        self.sm = self._call(20, "H", 0)                # any
        self._call(0, "4H", self.sm, TO_SM, 4096, 4)    # the DMA of the kernel: 4 buffers

    def _call(self, number, form, *values, way=IN):
        data = bytearray(struct.pack(form, *values))
        done = fcntl.ioctl(self.fd, way << 30 | len(data) << 16 | MAGIC << 8 | number, data)
        return struct.unpack(form, data) if way == INOUT else done

    def setup(self, half, div):
        """The clock: CLOCK_HZ / (2 * half * div), with equal halves. It waits low until there are data."""
        self.enable(False)
        words = program(half)
        if self.origin is not None:
            self._call(12, "2H", len(words), self.origin)
        self.origin = self._call(11, "34H", len(words), ORIGIN_ANY, *words, *[0] * (32 - len(words)))
        self._call(33, "H", self.sm)                    # empties the FIFO
        self._call(30, "2H4I", self.sm, self.origin, *config(self.origin, div))

    def take_pins(self):
        """From now on the PIO drives the four wires: clock low, select high. The levels come first, and then the pins."""
        mask = sum(1 << pin for pin in PINS)
        self._call(35, "2H2I", self.sm, 0, 1 << SELECT, mask)
        self._call(36, "2H2I", self.sm, 0, mask, mask)
        for pin in PINS:
            self._call(51, "2H", pin, FUNCTION)

    def enable(self, on):
        self._call(37, "H2B", 1 << self.sm, on, 0)

    def select(self, level):
        self._call(32, "2H2B", self.sm, SET_PINS | level, 1, 0)

    def send(self, words):
        """Waits until the last bit has gone, and a little more. Seconds that the kernel needed."""
        data = struct.pack("=%dI" % len(words), *words)
        address = ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p).value
        before = time.monotonic()
        self._call(2, "2HIP", self.sm, TO_SM, len(data), address)
        needed = time.monotonic() - before
        end = before + 2
        while not self._call(44, "H2BH2B", self.sm, 1, 0, 0, 0, 0, way=INOUT)[4]:
            if time.monotonic() > end:
                raise TimeoutError("the PIO does not empty its FIFO")
        time.sleep(0.0005)                              # the last word: 16 bits, at 1 MHz 16 us
        return needed

    def close(self):
        """The kernel frees the state machine, its program and its DMA with the file."""
        if self.fd is not None:
            fd, self.fd = self.fd, None
            try:
                if self.sm is not None:
                    fcntl.ioctl(fd, IN << 30 | 4 << 16 | MAGIC << 8 | 37, struct.pack("H2B", 1 << self.sm, 0, 0))
            finally:
                os.close(fd)


def main():
    pio = Pio()
    try:
        pio.open()
        print("state machine %d of %s, Python of %d bits, no pin is taken" % (pio.sm, DEVICE, 8 * struct.calcsize("P")))
        for half, div in ((10, 10), (10, 2), (10, 1), (7, 1), (5, 1), (4, 1), (1, 1)):
            pio.setup(half, div)
            pio.enable(True)
            rate = CLOCK_HZ / (2 * half * div)
            for count in (256, 16384):
                needed = min(pio.send([0x1B2D4E8F] * count) for _ in range(5))
                print("%6.2f MHz: %5d words take %8.1f us, without a pause they are %8.1f" % (rate / 1e6, count, 1e6 * needed, 16e6 * count / rate))
    finally:
        pio.close()


if __name__ == "__main__":
    sys.exit(main())
