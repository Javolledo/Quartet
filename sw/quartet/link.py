"""Words of the SPI port of the host (docs/spec.md, section 12).

The transport is a function that is passed in:

    transfer(data: bytes) -> bytes

It takes the select low, sends the bytes (SPI mode 0, most significant bit first) while it receives the same number
of bytes, takes the select high and returns what it received. One call is one command of the chip.

Runs in CPython 3.11 or later and in MicroPython.
"""

from quartet import isa


class LinkError(Exception):
    pass


def command(write, cluster, address):
    """First word after the select: {write, cluster[2:0], address[11:0]}."""
    if not 0 <= cluster <= 7:
        raise LinkError("cluster %d: the field has 3 bits" % cluster)
    if not 0 <= address < isa.ADDR_END:
        raise LinkError("address 0x%X does not fit in 12 bits" % address)
    return (0x8000 if write else 0) | cluster << 12 | address


def to_bytes(words):
    data = bytearray()
    for word in words:
        if not 0 <= word <= isa.WORD_MASK:
            raise LinkError("%d is not a 16-bit word" % word)
        data.append(word >> 8)
        data.append(word & 0xFF)
    return bytes(data)


def to_words(data):
    return [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)]


def _check_burst(address, count):
    if count < 1:
        raise LinkError("a burst has one word at least")
    if address + count > isa.ADDR_END:
        raise LinkError("%d words from 0x%03X run past the 12 bits of the address" % (count, address))


def write_frame(cluster, address, words):
    """Bytes of a write: the command, then the words. The address adds one after each."""
    first = command(True, cluster, address)
    _check_burst(address, len(words))
    return to_bytes([first] + list(words))


def read_frame(cluster, address, count=1):
    """Bytes of a read: the command, one word that comes back without meaning, and one for each word to read."""
    first = command(False, cluster, address)
    _check_burst(address, count)
    return to_bytes([first] + [0] * (count + 1))


class Sent:
    """What SUM has to read: the words of all the writes since the last one to SUM, added up as the chip does.

    There is one for each chip. If several tasks have a Link of their own to the same chip, all of them get the same Sent."""

    def __init__(self):
        self.sum = 0
        self.restarts = 0           # how many times somebody has written SUM

    def add(self, cluster, address, words):
        if cluster == isa.CHIP and address <= isa.CHIP_SUM < address + len(words):
            words = words[isa.CHIP_SUM - address:]      # SUM takes its own word and forgets the earlier ones
            self.sum = 0
            self.restarts += 1
        self.sum = (self.sum + sum(words)) & isa.WORD_MASK


class Link:
    """The commands of one chip. Tasks that can interrupt each other need a lock around each call."""

    def __init__(self, transfer, sent=None):
        self.transfer = transfer
        self.sent = Sent() if sent is None else sent

    def write(self, cluster, address, words):
        """Writes one word, or a list of words at consecutive addresses."""
        if isinstance(words, int):
            words = [words]
        self.transfer(write_frame(cluster, address, words))
        self.sent.add(cluster, address, words)

    def read(self, cluster, address, count=1):
        """List of count words from consecutive addresses."""
        frame = read_frame(cluster, address, count)
        received = self.transfer(frame)
        if received is None or len(received) != len(frame):
            raise LinkError("the transport has to return as many bytes as it sends")
        return to_words(received)[2:]       # during the command, and the word without meaning

    def read_word(self, cluster, address):
        return self.read(cluster, address)[0]

    def time(self, cluster):
        """TIME of the chip, 32 bits: a moment within this call.

        The halves are not read in the same clock. If the high one changes meanwhile, the answer is the moment of that
        change."""
        before = self.read_word(cluster, isa.sys_address("TIMEH"))
        low, high = self.read(cluster, isa.sys_address("TIMEL"), 2)
        return high << 16 | (low if high == before else 0)

    def read_sum(self):
        """(SUM of the chip, what it has to be). They differ if a word was lost or changed on the way."""
        value = self.read_word(isa.CHIP, isa.CHIP_SUM)
        return value, self.sent.sum
