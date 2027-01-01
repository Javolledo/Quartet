"""Faults planted between the self-test and the chip: a layer that changes one thing. And a recorder of the calls,
for the check of the self-test under MicroPython."""
from quartet import isa

# The stages that have to fail with each fault, and no others.
EXPECTED = {
    "host_bit": {"host"},                           # the rest is skipped
    "data_bit": {"memory", "threads", "paths", "groups"},
    "address_write": {"memory", "paths"},
    "address_both": {"threads", "paths"},           # the host alone cannot see it
    "pin": {"pins"},
    "thread": {"threads", "mail"},
    "shift": {"lines", "efpga"},
    "config": {"efpga"},
}


class Link:
    def __init__(self, link):
        self.link = link

    def read(self, cluster, address, count=1):
        return self.link.read(cluster, address, count)

    def read_word(self, cluster, address):
        return self.read(cluster, address)[0]

    def write(self, cluster, address, words):
        self.link.write(cluster, address, [words] if isinstance(words, int) else list(words))


class HostBit(Link):
    """Bit 3 of everything that the chip says is stuck at 1."""

    def read(self, cluster, address, count=1):
        return [word | 8 for word in self.link.read(cluster, address, count)]


class DataBit(Link):
    """Bit 5 of the data memory of cluster 0 is stuck at 0."""

    def read(self, cluster, address, count=1):
        words = self.link.read(cluster, address, count)
        return [w & ~0x20 if cluster == 0 and address + i < 0x400 else w for i, w in enumerate(words)]


def swap(address):
    """Address lines 3 and 7 of the data memory, crossed."""
    if address >= 0x400 or not (address >> 3 ^ address >> 7) & 1:
        return address
    return address ^ 0x88


class AddressWrite(Link):
    """Crossed on the way in only."""

    def write(self, cluster, address, words):
        if cluster != 0 or address >= 0x400:
            return Link.write(self, cluster, address, words)
        for i, word in enumerate([words] if isinstance(words, int) else words):
            self.link.write(cluster, swap(address + i), word)


class AddressBoth(AddressWrite):
    """Crossed for every access of the host, so that it reads back what it wrote: only the threads can tell."""

    def read(self, cluster, address, count=1):
        if cluster != 0 or address >= 0x400:
            return self.link.read(cluster, address, count)
        return [self.link.read_word(cluster, swap(address + i)) for i in range(count)]


class Thread(Link):
    """Thread 2 of cluster 0 never runs, although RUN reads as it was written."""

    asked = 0

    def write(self, cluster, address, words):
        if cluster == 0 and address == isa.sys_address("RUN"):
            value = words if isinstance(words, int) else words[0]
            self.asked, words = value & 4, value & ~4
        Link.write(self, cluster, address, words)

    def read(self, cluster, address, count=1):
        words = self.link.read(cluster, address, count)
        if cluster == 0 and address == isa.sys_address("RUN"):
            words[0] |= self.asked
        return words


class Shift(Link):
    """Line unit 0 of cluster 0 sends the first bit of a word and does not shift."""

    def write(self, cluster, address, words):
        if cluster == 0 and address == isa.lu_address(0, "TXC"):
            words = (words if isinstance(words, int) else words[0]) & ~0xF
        Link.write(self, cluster, address, words)


class Config(Link):
    """One configuration bit of the eFPGA of line unit 0 of cluster 0 is wrong: bit 5 of the table of element 9."""

    def write(self, cluster, address, words):
        words = [words] if isinstance(words, int) else list(words)
        at = isa.ADDR_LU[0] + isa.LU_CFG + 2 * 9 - address
        if cluster == 0 and 0 <= at < len(words):
            words[at] ^= 0x20
        Link.write(self, cluster, address, words)


class Pins:
    def __init__(self, pins):
        self.pins = pins

    def drive(self, name, level):
        self.pins.drive(name, level)

    def release(self, name):
        self.pins.release(name)

    def read(self, name, pull=None):
        return self.pins.read(name, pull)

    def period_us(self, name, periods):
        return self.pins.period_us(name, periods)


class Stuck(Pins):
    """uio5 is shorted to ground."""

    def drive(self, name, level):
        self.pins.drive(name, 0 if name == "uio5" else level)

    def read(self, name, pull=None):
        value = self.pins.read(name, pull)
        return 0 if name == "uio5" else value


LINKS = {"host_bit": HostBit, "data_bit": DataBit, "address_write": AddressWrite, "address_both": AddressBoth,
         "thread": Thread, "shift": Shift, "config": Config}


def apply(name, link, pins):
    if name and name not in EXPECTED:
        raise ValueError("no fault %s; there are %s" % (name, ", ".join(EXPECTED)))
    return LINKS.get(name, Link)(link), (Stuck if name == "pin" else Pins)(pins)


def record(link, pins):
    """(link, pins, calls): every call with its arguments and its answer."""
    calls = []

    def logged(name, function):
        def call(*args):
            args = [list(a) if isinstance(a, (list, tuple)) else a for a in args]
            answer = function(*args)
            calls.append([name, args, answer])
            return answer
        return call

    left, right = Link(link), Pins(pins)
    left.read, left.write = logged("read", link.read), logged("write", link.write)
    for name in ("drive", "release", "read", "period_us"):
        setattr(right, name, logged("pin_" + name, getattr(pins, name)))
    return left, right, calls
