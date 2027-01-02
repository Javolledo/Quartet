"""PS/2, as host of a keyboard or as the keyboard: the set-up of the chip, and the code of the host computer."""
from collections import namedtuple
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file

HERE = Path(__file__).parent

# Words of the page of the thread, as in host.s and keyboard.s
SEND, SENT, COMMAND, RESULT, RX_HEAD, RX_TAIL, PHASE, FILTER, INHIBIT, SETUP, ANSWER, SENT_RX = range(12)
TX_HEAD, TX_TAIL, KB_RX_HEAD, KB_RX_TAIL, REPLY, EXPECT = range(6)
KB_SETUP, LOW, LOOK, HIGH, GAP, KB_ANSWER, SAMPLE, REST, CHECKED = range(11, 20)
ACK_LIST, RESEND_LIST, ECHO_LIST, ID_LIST, LAST_LIST, TABLE = 20, 22, 24, 26, 30, 32
HOST_RING, TX_RING, KB_RX_RING, SIZE = 64, 64, 128, 64
ACKED, NOT_ACKED, NO_CLOCK = 1, 2, 3

# Times in microseconds. The keyboard gives the clock, so the host only has limits of patience.
HOST_US = {PHASE: 200, FILTER: 2, INHIBIT: 120, SETUP: 6}
ANSWER_MS = 15                  # first clock after a command
KEYBOARD_US = {KB_SETUP: 15, LOW: 40, LOOK: 5, HIGH: 20, GAP: 55, KB_ANSWER: 100, SAMPLE: 8, REST: 17}

SET_LEDS, ECHO, ACK, RESEND = 0xED, 0xEE, 0xFA, 0xFE

# The keyboard role: what each command gets from the thread, and what it changes
ONE, MANY, KEEP, DROP = 1, 2, 4, 8  # one value follows; any number of them; leaves that as it is; empties the queue
ANSWERS = {ACK_LIST: (ACK,), RESEND_LIST: (RESEND,), ECHO_LIST: (ECHO,), ID_LIST: (ACK, 0xAB, 0x83),
           LAST_LIST: (0xAA,)}      # the thread keeps the last byte it has sent in this one
COMMANDS = {
    0xED: (ACK_LIST, ONE),          # set the lights
    0xEE: (ECHO_LIST, 0),
    0xEF: (RESEND_LIST, KEEP),      # invalid
    0xF0: (ACK_LIST, ONE | DROP),   # scan code set
    0xF1: (RESEND_LIST, KEEP),      # invalid
    0xF2: (ID_LIST, 0),             # read identification
    0xF3: (ACK_LIST, ONE),          # typematic rate and delay
    **{byte: (ACK_LIST, DROP) for byte in range(0xF4, 0xFB)},          # enable, disable, default, all keys
    **{byte: (ACK_LIST, MANY | DROP) for byte in (0xFB, 0xFC, 0xFD)},  # kind of some keys
    0xFE: (LAST_LIST, KEEP),        # resend
    0xFF: (ACK_LIST, DROP),         # reset
}
KEYBOARD_WORDS = TABLE + len(COMMANDS)

Code = namedtuple("Code", "data ok")


class Ps2Error(Exception):
    pass


def odd_parity(byte):
    return 1 ^ bin(byte).count("1") & 1


def command_word(byte):
    """Data, parity and stop: what a host sends after the start bit."""
    return byte | odd_parity(byte) << 8 | 1 << 9


def key_frame(byte):
    """Start, data, parity and stop: what a keyboard sends."""
    return command_word(byte) << 1


def add(board, *, cluster=0, threads=(0,), unit=None, group=0, pins=("uio0", "uio1"), role="host", hz=60_000_000,
        times=None):
    """Puts one side of PS/2 on one thread. No line unit, unit is not used. pins: (data, clk), two of uio0 to uio7,
    each with its pull-up. role: "host" or "keyboard". times: {word of the page: microseconds} to replace."""
    thread, = threads
    data_pin, clk_pin = pins
    if role not in ("host", "keyboard"):
        raise ValueError("role is host or keyboard")
    program = assemble_file(str(HERE / (role + ".s")), pins={"DATA": data_pin, "CLK": clk_pin})
    us = dict(HOST_US if role == "host" else KEYBOARD_US)
    us.update(times or {})
    data = {word: round(value * hz / 1e6) for word, value in us.items()}
    if any(not 0 < clocks <= 32767 for clocks in data.values()):
        raise ValueError("these times do not fit at %d Hz" % hz)
    if role == "host":
        data.update({word: 0 for word in (SEND, SENT, COMMAND, RESULT, RX_HEAD, RX_TAIL, SENT_RX)})
        data[ANSWER] = round(ANSWER_MS * 1000 / us[PHASE])
    else:
        data.update({word: 0 for word in (TX_HEAD, TX_TAIL, KB_RX_HEAD, KB_RX_TAIL, REPLY, EXPECT)})
        data[CHECKED] = 0x7FC0
        for start, answer in ANSWERS.items():
            data.update({start + i: key_frame(byte) for i, byte in enumerate(answer)})
            data[start + len(answer)] = 0
        data.update({TABLE + byte - 0xED: start << 8 | flags for byte, (start, flags) in COMMANDS.items()})
    board.thread(thread, program, data=data, group=group, cluster=cluster)
    for name in pins:
        board.pin(name, group=group, cluster=cluster, enable="opendrain")
    return program


class _Page:
    def __init__(self, link, thread, cluster, patience):
        """patience: the longest wait, in units of 65536 clocks of the chip (1.1 ms at 60 MHz)."""
        self.link, self.cluster, self.patience = link, cluster, patience
        self.page = isa.data_address(thread)

    def _get(self, word):
        return self.link.read_word(self.cluster, self.page + word)

    def _put(self, word, value):
        self.link.write(self.cluster, self.page + word, value)

    def _time(self):
        return self.link.read_word(self.cluster, isa.sys_address("TIMEH"))

    def _wait(self, ready, what, patience=None):
        since = self._time()
        while not ready():
            if (self._time() - since) & 0xFFFF > (patience or self.patience):
                raise Ps2Error(what)

    def _take(self, head_word, tail_word, ring):
        """The new words of a ring, oldest first. None in place of those that the thread has written over."""
        head, tail = self._get(head_word), self._get(tail_word)
        words = []
        while tail != head:
            words.append(self._get(ring + tail % SIZE))
            tail = (tail + 1) & 0xFFFF
        if words:
            written = (self._get(head_word) - (tail - len(words))) & 0xFFFF   # also while we were reading
            if written > SIZE:
                words[:written - SIZE] = [None]
            self._put(tail_word, tail)                      # only now may a thread that waits for room go on
        self._tail = tail
        return words


class Ps2Host(_Page):
    """The computer's side of role "host". thread and cluster as given to add()."""

    def __init__(self, link, *, thread=0, cluster=0, patience=60):
        super().__init__(link, thread, cluster, patience)
        self.number = self._get(SENT)
        self.pending = []

    def _fetch(self):
        words = self._take(RX_HEAD, RX_TAIL, HOST_RING)
        start = (self._tail - len(words)) & 0xFFFF
        for i, word in enumerate(words):
            pos = (start + i) & 0xFFFF
            if word & 1:                                        # the clock stopped half way
                self.pending.append((pos, Code(None, False)))
                continue
            data = word >> 6 & 0xFF
            good = not word >> 5 & 1 and word >> 14 & 1 == odd_parity(data) and bool(word >> 15)
            self.pending.append((pos, Code(data, good)))

    def receive(self, count=None):
        """List of Code(data, ok): what has arrived, or `count` of them. data is None for a frame that stopped."""
        if count is None:
            self._fetch()
            count = len(self.pending)
        else:
            def ready():
                self._fetch()
                return len(self.pending) >= count
            self._wait(ready, "the keyboard sends nothing")
        result, self.pending = [code for _, code in self.pending[:count]], self.pending[count:]
        return result

    def send(self, byte):
        """One byte to the keyboard. Raises Ps2Error if it gives no clock or does not acknowledge."""
        self._put(COMMAND, command_word(byte))
        self.number = (self.number + 1) & 0xFFFF
        self._put(SEND, self.number)
        self._wait(lambda: self._get(SENT) == self.number, "no answer: CLK stays low, or the thread is not running")
        result = self._get(RESULT)
        if result != ACKED:
            raise Ps2Error("the keyboard gives no clock" if result == NO_CLOCK else "no acknowledge")

    @staticmethod
    def _at_or_after(pos, mark):
        return (pos - mark) & 0xFFFF < 0x8000

    def _acknowledged(self, byte, started=None):
        """Sends a byte and takes the reply of the keyboard: False if that is RESEND, or a bad frame. Codes of keys
        that arrive meanwhile are kept for receive()."""
        self.send(byte)
        after = self._get(SENT_RX)
        found = []

        def answered():
            self._fetch()
            if started is not None:
                # A broken reply from an earlier try may arrive whole before the next byte goes out
                self.pending[:] = [(pos, code) for pos, code in self.pending
                                   if not (self._at_or_after(pos, started) and not self._at_or_after(pos, after)
                                           and (code.data in (ACK, RESEND) or code == Code(None, False)))]
            found[:] = [i for i, (pos, code) in enumerate(self.pending)
                        if self._at_or_after(pos, after) and (code.data in (ACK, RESEND) or not code.ok)]
            return found
        self._wait(answered, "no reply to 0x%02X" % byte)
        return self.pending.pop(found[0])[1] == Code(ACK, True), after

    def command(self, byte, value=None, tries=3):
        """Sends a command, and its value byte if it has one, each to be acknowledged. If the keyboard asks for one
        again, or its answer is bad, both are sent again."""
        parts = (byte,) if value is None else (byte, value)
        started = None
        for _ in range(tries):
            ok = True
            for part in parts:
                ok, after = self._acknowledged(part, started)
                if started is None:
                    started = after
                if not ok:
                    break
            if ok:
                return
        raise Ps2Error("0x%02X is not accepted" % byte)

    def set_leds(self, scroll=False, num=False, caps=False):
        self.command(SET_LEDS, bool(scroll) | bool(num) << 1 | bool(caps) << 2)


class Ps2Keyboard(_Page):
    """The computer's side of role "keyboard": queues codes and reads the commands of the host."""

    def __init__(self, link, *, thread=0, cluster=0, patience=60):
        super().__init__(link, thread, cluster, patience)
        self.head = self._get(TX_HEAD)

    def type(self, codes):
        for code in codes:
            self._wait(lambda: (self.head - self._get(TX_TAIL)) & 0xFFFF < SIZE, "the host does not take the codes")
            self._put(TX_RING + self.head % SIZE, key_frame(code))
            self.head = (self.head + 1) & 0xFFFF
            self._put(TX_HEAD, self.head)

    def flush(self):
        self._wait(lambda: self._get(TX_TAIL) == self.head, "the host does not take the codes")

    def commands(self):
        """List of Code(data, ok) that the host has sent. The thread has already answered each.
        Only the last 64 are kept: Code(None, False) stands for older ones that were written over."""
        result = []
        for word in self._take(KB_RX_HEAD, KB_RX_TAIL, KB_RX_RING):
            if word is None:
                result.append(Code(None, False))
                continue
            data = word >> 6 & 0xFF
            result.append(Code(data, word >> 14 & 1 == odd_parity(data) and bool(word >> 15)))
        return result
