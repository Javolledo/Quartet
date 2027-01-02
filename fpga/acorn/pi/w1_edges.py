"""The recorder of T8a: our own chip keeps the time of every edge of the 1-Wire bus, to one of its clocks. w1_edges.s says what is in the memory.

    w1_edges.add(setup.board)                   # before the load: beside the thermometer, in the other cluster
    tap = w1_edges.Tap(link, hz)
    tap.start()                                 # the bus is quiet
    ...                                         # Linux sends an order, and with it the chip has no work for the host
    recording = tap.stop()                      # a w1_log.Recording

The memory is enough for two orders and a half. So the host takes it in the 750 ms that Linux waits for the temperature, and again at the end."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "sw"), str(ROOT / "examples/linux_board")]

import board as lb  # noqa: E402 - the path above
import w1_log  # noqa: E402
from quartet import isa  # noqa: E402
from quartet.asm import assemble_file  # noqa: E402

HERE = Path(__file__).resolve().parent
CLUSTER, GROUP, THREAD, UNIT = lb.I2C_CLUSTER, lb.I2C_GROUP, 3, 1
PAGE = isa.data_address(THREAD)
NEXT, LIST, SKIPPED, SHORT, SHORT_AT, FULL, RISE_T, RISE_H = 0, 1, 2, 4, 5, 6, 16, 17
TABLE, WORDS = 20, 32                           # in the page: the list of the pieces, and where the first one starts
LIST_AT, LIST_ROOM = 0x080, 16                  # entries of three words
PIECES = ((PAGE + WORDS, 0x400), (0x290, 0x300), (LIST_AT + 3 * LIST_ROOM, 0x100))     # what I2C and RTC leave free
ROOM = sum(end - start for start, end in PIECES)
START = 0x8000                                  # SKIPPED before the first low
KEEP = 2 + w1_log.ORDER                         # the presence and the bits, and one more
QUIET_MS = 3                                    # the bus has to be quiet for so long before the end: no order is cut
RESET_US = 300                                  # longer than any bit that Linux may send, shorter than what the thermometer takes for a reset


def page(hz):
    """The first words of the page, as each recording begins. COUNT is as after a whole order, so the first reset begins one, whatever TIME is."""
    (first, end), *rest = PIECES
    words = [first, LIST_AT, START, KEEP, 0, 0, 0, round(RESET_US * hz / 1e6), KEEP, LIST_AT + 3 * LIST_ROOM, end, PAGE + TABLE] + [0] * 8
    return words + [at for piece in rest for at in piece] + [0]


def add(board, hz):
    board.thread(THREAD, assemble_file(str(HERE / "w1_edges.s"), pins={"W1": lb.PINS["w1"]}), group=GROUP, cluster=CLUSTER, data=dict(enumerate(page(hz))))
    for start, end in ((LIST_AT, 0x100), (0x290, 0x300)):
        board.memory(start, size=end - start, group=GROUP, cluster=CLUSTER)
    board.line_unit(UNIT, group=GROUP, cluster=CLUSTER, ctrl=isa.CTRL_FABEN, div=1, psel=isa.READ_PINS.index(lb.PINS["w1"]) | 0xFFF0,
                    fabric=str(HERE / "w1_edges.v"))


def decode(head, entries, words, hz, level=1, time=None):
    """A Recording from the memory. words: of all the pieces, one after the other. time: TIME at the end."""
    places = [at for start, end in PIECES for at in range(start, end)]
    count = len(places) if head[FULL] else places.index(head[NEXT])
    more = {at: (high, skipped) for at, high, skipped in zip(*[iter(entries[:head[LIST] - LIST_AT])] * 3)}
    times, left_out, high, before, early = [], [], None, 0, 0
    for n, (at, word) in enumerate(zip(places[:count], words)):
        if at in more:
            high, skipped = more[at]
            if n:
                left_out.append((n // 2, skipped))
            else:
                early = skipped & ~START
        elif word < before:
            high += 1
        before = word
        times.append((high & 0xFFFF) << 16 | word)
    start = times[0] if times else 0
    times = [time - start & 0xFFFFFFFF for time in times]
    problems = ["the memory was full"] * bool(head[FULL]) + ["%d events too short to keep, the last one beside low %d" % (
        head[SHORT], places.index(head[SHORT_AT]) // 2 if head[SHORT_AT] in places else -1)] * bool(head[SHORT]) + ["the bus is low at the end"] * (not level) + ["%d lows before the first reset" % early] * bool(early)
    if time is not None and times and (time - (head[RISE_H] << 16 | head[RISE_T]) & 0xFFFFFFFF) < QUIET_MS * hz / 1000:
        problems.append("the bus was not quiet at the end")
    last = head[SKIPPED] & ~START
    return w1_log.Recording(list(zip(times[::2], times[1::2])), [pair for pair in left_out if pair[1]] + [(count // 2, last)] * bool(last), "; ".join(problems), hz)


class Tap:
    def __init__(self, link, hz):
        self.link, self.hz = link, hz
        self.run = isa.sys_address("RUN")

    def _run(self, on):
        """Nothing else writes RUN of this cluster while it works."""
        others = self.link.read_word(CLUSTER, self.run) & ~(1 << THREAD)
        self.link.write(CLUSTER, self.run, [others | on << THREAD])

    def start(self):
        self._run(0)
        self.link.write(CLUSTER, PAGE, page(self.hz))
        self._run(1)

    def stop(self):
        level = self.link.read_word(CLUSTER, isa.sys_address("PINS")) >> isa.READ_PINS.index(lb.PINS["w1"]) & 1
        time = self.link.time(CLUSTER)
        self._run(0)
        head = self.link.read(CLUSTER, PAGE, TABLE)
        if not (head[FULL] or any(start <= head[NEXT] < end for start, end in PIECES)) or not LIST_AT <= head[LIST] <= LIST_AT + 3 * LIST_ROOM:
            return w1_log.Recording([], [], "the head of the recording makes no sense: %s" % head, self.hz)
        entries = self.link.read(CLUSTER, LIST_AT, head[LIST] - LIST_AT) if head[LIST] > LIST_AT else []
        words, left = [], ROOM if head[FULL] else None
        for start, end in PIECES:
            here = end - start if left or not start <= head[NEXT] < end else head[NEXT] - start
            words += self.link.read(CLUSTER, start, here) if here else []
            if not left and start <= head[NEXT] < end:
                break
        return decode(head, entries, words, self.hz, level, time)
