"""Single-drop SWJ-DP with one word-only MEM-AP. Pins SWCLK, SWDIO."""
from dataclasses import dataclass

from cocotb.simtime import get_sim_time
from cocotb.triggers import First

OK, WAIT, FAULT = 1, 2, 4
ORUN, STICKYERR, WDATAERR = 2, 32, 128


def bits(value, n):
    return [value >> i & 1 for i in range(n)]


def unpack(seq):
    return sum(b << i for i, b in enumerate(seq))


@dataclass(frozen=True)
class Transfer:
    ap: bool
    read: bool
    addr: int
    ack: int
    data: int | None
    parity_ok: bool = True


class Controller:
    def __init__(self, pins, time, period=100, high=None):
        self.ck, self.io = pins
        self.time = time
        self.high = period / 2 if high is None else high
        self.low = period - self.high
        self.ck.drive(0)
        self.io.drive(1)
        self.turn, self.bank, self.overrun = 1, 0, False

    async def clock(self, value=None, late=0, glitch=False):
        if late:
            await self.time.wait(late)
        # A receive clock begins at the falling edge that samples the
        # response launched on the preceding rising edge.
        if value is None:
            sample = self.io.read()
            self.io.release()
        else:
            self.io.drive(value)
        await self.time.wait(self.low - late)
        if value is not None:
            sample = self.io.read()
        self.ck.drive(1)
        if glitch:
            await self.time.wait(.5)
            self.io.drive(1 - value)
        await self.time.wait(self.high - (.5 if glitch else 0))
        self.ck.drive(0)
        return sample

    async def send(self, seq):
        for bit in seq:
            await self.clock(bit)

    async def receive(self, n):
        return unpack([await self.clock() for _ in range(n)])

    async def reset(self, switch=False, ones=56, idle=8):
        if switch:
            await self.send([1] * 56 + bits(0xe79e, 16))
        await self.send([1] * ones + [0] * idle)
        self.turn = 1

    async def transfer(self, ap, read, addr, data=0, idle=8, flip=None, drive_turn=False):
        field = [int(ap), int(read), (addr >> 2) & 1, (addr >> 3) & 1]
        request = [1] + field + [sum(field) & 1, 0, 1]
        if flip is not None:
            request[flip] ^= 1
        await self.send(request)
        await self.send([1 if drive_turn else None] * self.turn)
        ack = await self.receive(3)
        valid = True
        payload = None
        if ack not in (OK, WAIT, FAULT):
            await self.receive(33 + self.turn)
            return Transfer(ap, read, addr, ack, None)
        phase = ack == OK or self.overrun
        if read and phase:
            if ack == OK:
                payload = await self.receive(32)
                valid = (payload.bit_count() & 1) == await self.clock()
            else:
                await self.receive(33)
        await self.receive(self.turn)
        if not read and phase:
            payload = data & 0xffffffff
            await self.send(bits(payload, 32) + [(payload.bit_count() & 1) ^ self.bad_write])
            valid = not self.bad_write
            if not ap and ack == OK and valid:
                if addr == 8:
                    self.bank = data & 15
                elif addr == 4 and self.bank == 1:
                    self.turn = 1 + (data >> 8 & 3)
                elif addr == 4 and self.bank == 0:
                    self.overrun = bool(data & 1)
        await self.send([0] * idle)
        return Transfer(ap, read, addr, ack, payload, valid)

    bad_write = False


class Target:
    def __init__(self, pins, time, delay=3, jtag=True, dpidr=0x2ba01477):
        self.ck, self.io = pins
        self.time, self.delay, self.jtag, self.dpidr = time, delay, jtag, dpidr
        self.select = self.ctrl = self.sticky = self.posted = self.resend = 0
        self.turn, self.csw, self.tar = 1, 0x23000042, 0
        self.mem = bytearray(1024)
        self.waits, self.force_fault, self.bad_read, self.bad_ack = 0, False, False, False

    def access(self, ap, read, addr, data=0):
        if not ap:
            bank = self.select & 15
            if read:
                if addr == 4 and bank == 1:
                    return 0x40 | ((self.turn - 1) << 8)
                if addr == 12:
                    self.resend = self.posted
                return {0: self.dpidr, 4: self.ctrl | self.sticky,
                        8: self.resend, 12: self.posted}[addr]
            if addr == 0:
                for mask, flag in ((4, STICKYERR), (8, WDATAERR), (16, ORUN)):
                    if data & mask:
                        self.sticky &= ~flag
            elif addr == 8:
                self.select = data
            elif addr == 4 and bank == 0:
                self.ctrl = (data & 0x50000001) | ((data & 0x50000000) << 1)
            elif addr == 4 and bank == 1:
                self.turn = 1 + (data >> 8 & 3)
            return
        reg = (self.select & 0xf0) | addr
        value = 0
        if self.select >> 24:
            pass  # absent AP
        elif reg == 0xfc:
            value = 0x24770011
        elif reg == 0:
            value = self.csw
            if not read:
                self.csw = 0x23000042 | (data & 0x10)
        elif reg == 4:
            value = self.tar
            if not read:
                self.tar = data
        elif reg == 12:
            a = self.tar
            if a % 4 or a >= len(self.mem):
                self.sticky |= STICKYERR
            else:
                value = int.from_bytes(self.mem[a:a+4], 'little')
                if not read:
                    self.mem[a:a+4] = data.to_bytes(4, 'little')
                if self.csw & 0x10:
                    self.tar = (a + 4) % 1024
        if read:
            self.resend, self.posted = self.posted, value
            return self.resend

    async def sample(self):
        await self.ck.rising()
        return self.io.read()

    async def transmit(self, seq):
        for bit in seq:
            await self.time.wait(self.delay)
            self.io.drive(bit)
            await self.ck.rising()
        await self.time.wait(self.delay)
        self.io.release()

    async def run(self):
        self.io.release()
        locked, ones = True, 0
        while True:
            if await self.sample():
                ones += 1
                if ones == 50:
                    self.turn = 1
                    if self.ctrl & 1:
                        self.sticky |= ORUN
                continue
            if ones >= 50:
                if self.jtag:
                    key = unpack([0] + [await self.sample() for _ in range(15)])
                    self.jtag = key != 0xe79e
                else:
                    locked = bool(await self.sample())
                ones = 0
                continue
            if locked or self.jtag or not ones:
                ones = 0
                continue
            header = [1] * ones + [0]
            ones = 0
            header += [await self.sample() for _ in range(8 - len(header))]
            if len(header) != 8 or header[6:] != [0, 1] or sum(header[1:6]) % 2:
                if self.ctrl & 1:
                    self.sticky |= ORUN
                locked = True
                continue
            ap, read = header[1:3]
            addr = unpack(header[3:5]) * 4
            exempt = not ap and (addr == 0 or (read and addr == 4 and not self.select & 15))
            ack = OK
            if not exempt:
                if self.force_fault or self.sticky:
                    ack = FAULT
                    if self.force_fault:
                        self.sticky |= STICKYERR
                elif self.waits:
                    self.waits -= 1
                    ack = WAIT
            if ack != OK and self.ctrl & 1:
                self.sticky |= ORUN
            if self.bad_ack:
                ack = 7
            for _ in range(self.turn):
                await self.sample()
            response = bits(ack, 3)
            phase = ack == OK or (ack in (WAIT, FAULT) and self.ctrl & 1)
            if read and ack == OK:
                value = self.access(ap, read, addr)
                response += bits(value, 32) + [(value.bit_count() & 1) ^ self.bad_read]
            await self.transmit(response)
            if read and phase and ack != OK:
                for _ in range(33):
                    await self.sample()
            for _ in range(self.turn):
                await self.sample()
            if not read and phase:
                data = unpack([await self.sample() for _ in range(32)])
                parity = await self.sample()
                if ack == OK:
                    if parity != data.bit_count() & 1:
                        self.sticky |= WDATAERR
                        if self.ctrl & 1:
                            self.sticky |= ORUN
                    else:
                        self.access(ap, read, addr, data)


class Checker:
    """Optional enables() reads host and target output enables for tristate checks."""
    def __init__(self, pins, report, jtag=True, enables=None):
        self.ck, self.io = pins
        self.report, self.enables, self.jtag = report, enables, jtag
        self.transactions = []
        self.turn, self.bank, self.overrun = 1, 0, False
        self.rise = self.fall = self.changed = -1e15
        self.host = False
        self.idle = None

    def stopped(self):
        """Call at the end of a capture if SWCLK has been stopped."""
        if self.idle is not None:
            self.report.at_least("STOP", self.idle, 8)

    async def sample(self, owner="host"):
        r = self.report
        first_change = None
        while True:
            event = await First(self.ck.change(), self.io.change())
            stamp = get_sim_time("ps") / 1000
            io_now = self.io.read()
            if io_now != self.last_io or event.signal is self.io.wire:
                self.changed = stamp
                if first_change is None and stamp >= self.rise:
                    first_change = stamp
                if self.host:
                    r.at_least("HOLD", round(stamp - self.rise, 3), 1)
                self.last_io = io_now
            if self.level == self.ck.read():
                continue
            self.level = self.ck.read()
            prev = self.fall if self.level else self.rise
            if prev >= 0:
                duration = round(stamp - prev, 3)
                r.at_least("PULSE", duration, 10)
                r.at_most("SLOW", duration, 500000)
            if not self.level:
                self.fall = stamp
                received = self.io.read()
                continue
            self.host = owner == "host"
            if self.enables:
                en = [bool(e) for e in self.enables()]
                if owner == "turn" and any(en):
                    r.add("TURN", "driver active during turnaround")
                elif owner != "turn" and sum(en) > 1:
                    r.add("TURN", "both drivers active simultaneously")
            if self.host:
                r.at_least("SETUP", round(stamp - self.changed, 3), 4)
            elif owner == "target" and first_change is not None:
                r.at_least("OUT-H", round(first_change - self.rise, 3), 1)
                r.at_most("VALID", round(self.changed - self.rise, 3),
                          round((stamp - self.rise) / 2, 3))
            self.rise = stamp
            return received if owner == "target" else io_now

    async def take(self, n, owner="host"):
        return [await self.sample(owner) for _ in range(n)]

    async def run(self):
        self.level = self.ck.read()
        self.last_io = self.io.read()
        r = self.report
        if self.jtag:
            count = 0
            while await self.sample():
                count += 1
            if count < 50 or unpack([0] + await self.take(15)) != 0xe79e:
                r.add("SWITCH", "invalid JTAG to SWD select")
                return
        reset = True
        need_dpidr = False
        while True:
            highs = 0
            while await self.sample():
                highs += 1
            if not highs and self.idle is not None:
                self.idle += 1
            if reset or highs >= 50:
                self.idle = None
                r.at_least("RESET", highs, 50)
                if await self.sample():
                    r.add("IDLE", "missing second low after line reset")
                    return
                self.turn = 1
                reset = False
                need_dpidr = True
                continue
            if not highs:
                continue
            h = [1] * highs + [0] + await self.take(7 - highs)
            if len(h) != 8 or h[6:] != [0, 1]:
                r.add("HEADER", "invalid stop or park")
                return
            if sum(h[1:6]) & 1:
                r.add("REQUEST", "bad request parity")
                return
            ap, read, addr = h[1], h[2], 4 * unpack(h[3:5])
            if need_dpidr:
                if (ap, read, addr) != (0, 1, 0):
                    r.add("DPIDR", "first transaction after line reset must read DPIDR")
                need_dpidr = False
            await self.take(self.turn, "turn")
            ack = unpack(await self.take(3, "target"))
            if ack not in (OK, WAIT, FAULT):
                r.add("ACK", f"reserved ACK {ack}")
                return
            exempt = not ap and (addr == 0 or (read and addr == 4 and not self.bank))
            if exempt and ack != OK:
                r.add("ACK", f"illegal ACK {ack} for exempt DP access")
            seq = []
            if read:
                if ack == OK:
                    seq = await self.take(33, "target")
                elif self.overrun:
                    await self.take(33, "turn")
                await self.take(self.turn, "turn")
            else:
                await self.take(self.turn, "turn")
                if ack == OK or self.overrun:
                    seq = await self.take(33, "host")
            valid = True if ack != OK else not (sum(seq) & 1)
            data = unpack(seq[:32]) if seq else None
            if not valid:
                r.add("DATA", "bad data parity")
            elif ack == OK and not read and not ap:
                if addr == 8:
                    self.bank = data & 15
                elif addr == 4 and self.bank == 1:
                    self.turn = (data >> 8 & 3) + 1
                elif addr == 4 and self.bank == 0:
                    self.overrun = bool(data & 1)
            self.transactions.append(Transfer(ap, read, addr, ack, data, valid))
            self.idle = 0
