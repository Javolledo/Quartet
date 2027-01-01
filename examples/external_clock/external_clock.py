"""Three programs for a serial clock that comes from outside: I2S receive and SPI listen up to 25 MHz, and a small SPI device.

Each takes one line unit of a cluster and one thread, the listener two. The eFPGA looks at the clock in every clock of the chip. README.md says what
the clock has to be like."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble

HERE = Path(__file__).resolve().parent
I2S_PINS = {"sck": "ui3", "ws": "ui4", "sd": "ui5"}
LISTEN_PINS = {"sck": "ui3", "mosi": "ui4", "cs": "ui5", "miso": "ui6"}
STREAM_PINS = {"sck": "ui3", "cs": "ui5", "miso": "uio0"}
NONE = 15                                       # no input, in PSEL

WHERE, COUNT = 0, 1                             # words of the page, in the three programs
LIST_END, WORDS, LIST, LIST_ROOM = 0, 4, 16, 80 # page of spi_ends.s. WORDS: where the program of spi_listen.s takes each of four words
RXEN = isa.CTRL_RXEN
LISTEN = isa.CTRL_MSB | isa.CTRL_FABEN | isa.CTRL_ALIGN | 15 << isa.CTRL_RXNB_SHIFT

Transfer = namedtuple("Transfer", "mosi miso time")          # time: when the select rose, low 16 bits of TIME


class Lost(Exception):
    pass


def _program(name, spare):
    """spare: instructions that the loop wastes, to measure the time that it has left."""
    return assemble((HERE / (name + ".s")).read_text().replace(";SPARE\n", "        nop\n" * spare), name + ".s")


def _unit(name, *pins):
    """The eFPGA of a program and its inputs 0 to 3."""
    psel = sum((NONE if pin is None else isa.READ_PINS.index(pin)) << 4 * i for i, pin in enumerate(pins))
    return {"fabric": HERE / (name + ".v"), "psel": psel}


def add_i2s(board, words=256, where=0x200, thread=0, group=0, cluster=0, pins=I2S_PINS, spare=0):
    """I2S receiver. words: of 16 bits, for one capture."""
    program = _program("i2s_receive", spare)
    board.thread(thread, program, group=group, cluster=cluster,
                 data={WHERE: where, COUNT: words, 2: LISTEN, 3: LISTEN | RXEN})
    board.memory(where, size=words, group=group, cluster=cluster)
    board.line_unit(thread // 2, group=group, cluster=cluster, ctrl=LISTEN, div=1,
                    **_unit("i2s_receive", pins["sck"], pins["ws"], pins["sd"]))
    return program


def add_listener(board, words=256, where=0x200, thread=0, group=0, cluster=0, pins=LISTEN_PINS, spare=0):
    """Listens to MOSI and MISO. thread: the first of the two of a line unit. words: each holds one byte of both lines."""
    program, ends = _program("spi_listen", spare), _program("spi_ends", 0)
    board.thread(thread, program, group=group, cluster=cluster,
                 data={WHERE: where, COUNT: words // 4, 3: LISTEN, 4: LISTEN | RXEN})
    taken = {WORDS + k: program.names["word%d" % k]["value"] for k in range(4)}
    board.thread(thread + 1, ends, group=group, cluster=cluster,
                 data={1: LIST_ROOM, 2: isa.sys_address("PC0") + thread, **taken})
    board.memory(where, size=words, group=group, cluster=cluster)
    board.line_unit(thread // 2, group=group, cluster=cluster, ctrl=LISTEN, div=1,
                    **_unit("spi_listen", pins["sck"], pins["miso"], pins["mosi"], pins["cs"]))
    return program


def add_stream(board, frame, where=0x200, thread=0, group=0, cluster=0, pins=STREAM_PINS, spare=0):
    """SPI device that sends the words of frame, two or more, in every transfer."""
    program = _program("spi_stream", spare)
    txc = 15 | isa.TXC_MORE
    board.thread(thread, program, group=group, cluster=cluster,
                 data={WHERE: where, COUNT: len(frame), 2: txc, 3: txc | 1 << isa.TXC_TAG_SHIFT})
    board.memory(where, frame, group=group, cluster=cluster)
    board.line_unit(thread // 2, group=group, cluster=cluster, div=1,
                    ctrl=isa.CTRL_TXEN | isa.CTRL_MSB | isa.CTRL_ALIGN | isa.CTRL_FABEN,
                    **_unit("spi_stream", pins["sck"], None, None, pins["cs"]))
    board.pin(pins["miso"], line=(thread // 2, 0), enable="neighbour", cluster=cluster)
    return program


class Capture:
    """Host side of add_i2s()."""
    threads = 1

    def __init__(self, link, thread=0, cluster=0):
        self.link, self.thread, self.cluster = link, thread, cluster
        self.page = thread * isa.PAGE_WORDS

    def _sys(self, name):
        return isa.sys_address(name)

    def start(self):
        """Also in the middle of a capture: the threads begin again."""
        link, mine = self.link, (1 << self.threads) - 1 << self.thread
        flags = (1 << 2 * self.threads) - 1 << 2 * self.thread
        running = link.read_word(self.cluster, self._sys("RUN"))
        link.write(self.cluster, self._sys("RUN"), [running & ~mine])
        for name, mask in (("FLAGS", flags), ("HEV", flags), ("ERR2", 0x15 << self.thread // 2)):
            link.write(self.cluster, self._sys(name), [mask])
        link.write(self.cluster, self._sys("RUN"), [running | mine])
        link.write(self.cluster, self._sys("MAIL"), [1 << 2 * self.thread])

    def done(self):
        """The memory is full."""
        return bool(self.link.read_word(self.cluster, self._sys("HEV")) >> 2 * self.thread & 1)

    def check(self):
        errors = self.link.read_word(self.cluster, self._sys("ERR2")) >> self.thread // 2 & 0x15
        if errors:
            raise Lost("bits were lost: ERR2 = 0x%02X" % errors)

    def words(self):
        self.check()
        where, count = self.link.read(self.cluster, self.page, 2)
        return self.link.read(self.cluster, where, count)


class Listener(Capture):
    """Host side of add_listener()."""
    threads = 2

    def transfers(self, rest=False):
        """The whole transfers until now. Without waiting for done(), if the bus is quiet.

        rest: after done(), also what the memory has of the transfer that did not fit, as the last one, without a time."""
        self.check()
        link, cluster, second = self.link, self.cluster, self.page + isa.PAGE_WORDS
        where, turns = link.read(cluster, self.page, 2)
        room = where + 4 * turns
        count = (link.read_word(cluster, second + LIST_END) - second - LIST) // 3 + 1
        taken = link.read(cluster, second + WORDS, 4)
        records = link.read(cluster, second + LIST, 3 * count) if count else []
        ends, times = [], []
        for i in range(0, len(records), 3):
            time, pc, end = records[i:i + 3]
            if end >= room:                                     # it did not fit
                break
            ends.append(end + sum(pc & 0xFF > place for place in taken))
            times.append(time)
        if rest and self.done() and (ends or [where])[-1] < room:
            ends.append(room)
            times.append(None)
        words = link.read(cluster, where, ends[-1] - where) if ends and ends[-1] > where else []
        return [Transfer(*_lines(words[begin - where:end - where]), time) for begin, end, time in zip([where] + ends, ends, times)]


def _lines(words):
    def line(first):
        return bytes(sum((word >> 2 * bit + first & 1) << bit for bit in range(8)) for word in words)
    return line(0), line(1)
