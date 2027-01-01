"""What a debug port has to do with each request, from ARM IHI 0031C. And the clocks of SWCLK that the host has to give.

Written from the text, and not from the model in verif/devices. The access port is the small one of that model:
a word memory of 1 KiB behind CSW, TAR and DRW, and its IDR."""
OK, WAIT, FAULT = 1, 2, 4
STICKYORUN, STICKYERR, WDATAERR = 1 << 1, 1 << 5, 1 << 7
ORUNDETECT = 1
READOK = 1 << 6


def parity(value):
    return value.bit_count() & 1


def request_bits(ap, read, addr):
    """4.3.1: start, APnDP, RnW, A2, A3, parity, stop, park."""
    field = [int(ap), int(read), addr >> 2 & 1, addr >> 3 & 1]
    return [1, *field, sum(field) & 1, 0, 1]


def host_clocks(ap, read, addr, turn, ack, overrun, data, parity_bit):
    """Level that the host drives at each rising edge of SWCLK, None where it has let go. With the idle clocks of this driver."""
    free, word = [None], [data >> i & 1 for i in range(32)] + [parity_bit]
    clocks = request_bits(ap, read, addr) + free * (turn + 3)
    if ack not in (OK, WAIT, FAULT):
        return clocks + free * (33 + turn)                  # 4.3.6: the line alone, for the length of a data phase
    phase = ack == OK or overrun                            # 4.3.7
    if read:
        clocks += free * (33 * phase + turn)
    else:
        clocks += free * turn + word * phase
    return clocks + [0] * 8                                 # 4.1: eight idle clocks before SWCLK stops


class Port:
    def __init__(self, dpidr, idr):
        self.dpidr, self.idr = dpidr, idr
        self.ctrl = self.sticky = self.select = 0
        self.turn = 1
        self.posted = self.resend = None                    # None: the text says that the value is unknown
        self.csw, self.tar, self.memory = 0x23000042, 0, {}

    @property
    def bank(self):
        return self.select & 15

    def ack(self, ap, read, addr, waits):
        always = not ap and (addr == 0 or read and addr == 4 and self.bank == 0)
        answer = OK if always else FAULT if self.sticky else WAIT if waits else OK      # 4.3.4, 4.3.5
        if answer != OK and self.ctrl & ORUNDETECT:
            self.sticky |= STICKYORUN
        return answer

    def value(self, ap, addr):
        """What a read with OK gives, None if the text does not say it."""
        if ap:
            return self.posted
        if addr == 4 and self.bank == 1:
            return (self.turn - 1) << 8 | 0x40
        return {0: self.dpidr, 4: self.ctrl | self.sticky, 8: self.resend, 12: self.posted}[addr]

    def has_read(self, ap, addr, seen):
        """After a read with OK. seen: the value on the wire, which RESEND gives again."""
        if ap:
            self.resend, self.posted = seen, self._ap_read(addr)
        elif addr == 12:
            self.resend, self.posted = seen, None

    def has_written(self, ap, addr, data, good):
        """After a write with OK. good: the parity of the data."""
        self.posted = self.resend = None
        if not good:
            self.sticky |= WDATAERR | (STICKYORUN if self.ctrl & ORUNDETECT else 0)     # 4.2.5
        elif ap:
            self._ap_write(addr, data)
        elif addr == 0:
            for bit, flag in ((2, STICKYERR), (3, WDATAERR), (4, STICKYORUN)):
                if data >> bit & 1:
                    self.sticky &= ~flag
        elif addr == 8:
            self.select = data
        elif addr == 4 and self.bank == 0:
            self.ctrl = data & 0x50000001 | (data & 0x50000000) << 1
        elif addr == 4 and self.bank == 1:
            self.turn = 1 + (data >> 8 & 3)

    def protocol_error(self):
        if self.ctrl & ORUNDETECT:
            self.sticky |= STICKYORUN

    def line_reset(self):
        self.turn = 1                                       # 4.4.3
        self.protocol_error()                               # 4.3.7: STICKYORUN also with a line reset

    def _register(self, addr):
        return self.select & 0xF0 | addr if self.select >> 24 == 0 else None

    def _ap_read(self, addr):
        register = self._register(addr)
        if register == 12:
            return self._memory()
        return {0: self.csw, 4: self.tar, 0xFC: self.idr}.get(register, 0)

    def _ap_write(self, addr, data):
        register = self._register(addr)
        if register == 0:
            self.csw = 0x23000042 | data & 0x10
        elif register == 4:
            self.tar = data
        elif register == 12:
            self._memory(data)

    def _memory(self, data=None):
        at = self.tar
        if at % 4 or at >= 1024:
            self.sticky |= STICKYERR
            value = None
        else:
            value = self.memory.get(at, 0)
            if data is not None:
                self.memory[at] = data
        if self.csw & 0x10 and value is not None:
            self.tar = (at + 4) % 1024
        return value
