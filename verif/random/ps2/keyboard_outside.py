"""A keyboard that can do wrong what a real one can. Written from the two texts of PLAN.md, not from verif/devices.

`events` is what a host has to find, in order: (byte, good), or (None, False) for a frame that stopped half way."""
from collections import namedtuple
from functools import partial

from cocotb.simtime import get_sim_time
from cocotb.triggers import First

now = partial(get_sim_time, "ns")
LOST = (None, False)


def odd(byte):
    return 1 ^ byte.bit_count() & 1


# One frame of the keyboard. stall: (clock 1 to 11, "high" before it falls or "low" after, time in ns)
Frame = namedtuple("Frame", "byte start parity stop stall kind", defaults=(0, 0, 1, None, "key"))
# What it does with the next byte of the host. replies: the frames that it answers with
Take = namedtuple("Take", "replies acknowledge stall late", defaults=(True, None, 0))


class Keyboard:
    def __init__(self, data, clk, time, low, high, setup, gap, sample, answer):
        self.data, self.clk, self.time = data, clk, time
        self.low, self.high, self.setup, self.gap, self.sample, self.answer = low, high, setup, gap, sample, answer
        self.queue, self.takes, self.events, self.received = [], [], [], []
        self.edge, self.direction, self.overridden = 0, None, []

    def let_go(self):
        self.data.release()
        self.clk.release()
        self.edge, self.direction = 0, None

    async def run(self):
        while True:
            if not self.clk.read():
                await self.clk.wait_level(1)
            elif not self.data.read():
                await self.take()
            else:
                await First(self.clk.falling(), self.data.falling(), self.time.wait(self.gap))
                if self.clk.read() and self.data.read():
                    if self.queue:
                        await self.give(self.queue[0])
                        await self.time.wait(5_000)             # a stop bit at 0 ends, and it is not a request of the host
            self.let_go()
            self.hangs = False
            await self.time.wait(3_000)                         # the slow pull-up

    async def held(self, ns):
        """Waits with the clock high. True if the host pulls it low in this time. Less than 2 us is noise."""
        end = now() + ns * self.time.scale
        while (left := end - now()) > 0:
            if await self.clk.wait_level(0, left) and not await self.clk.wait_level(1, 2_000):
                return True
        return False

    async def pulse(self, stall):
        """One clock. "host": it holds the clock low. "stall": we were so long low that we begin again."""
        self.edge += 1
        self.hangs = bool(stall and stall > 200_000)
        self.clk.open_drain(0)
        await self.time.wait(self.low + (stall or 0))
        self.clk.release()
        if stall and stall > 200_000:
            return "stall"
        return None if await self.clk.wait_level(1, 5_000) else "host"

    def stalled(self):
        """The host has to tell this frame as broken. It is sent again, and this time well."""
        self.events.append(LOST)
        self.queue[0] = self.queue[0]._replace(stall=None)

    async def give(self, frame):
        self.direction = "out"
        bits = [frame.start, *(frame.byte >> i & 1 for i in range(8)), odd(frame.byte) ^ frame.parity, frame.stop]
        for number, bit in enumerate(bits, 1):
            high = low = 0
            if frame.stall and frame.stall[0] == number:
                high, low = (frame.stall[2], 0) if frame.stall[1] == "high" else (0, frame.stall[2])
            if number > 1 and await self.held(self.high - self.setup):
                return self.overridden.append(number - 1)
            self.data.open_drain(bit)
            if await self.held(self.setup):
                return self.overridden.append(number - 1)
            if await self.held(high):                           # we stand still here, and the host loses its patience
                return self.stalled()
            end = await self.pulse(low)
            if end == "stall":
                return self.stalled()
            if end == "host" and number < 11:
                return self.overridden.append(number)
        good = not frame.start and not frame.parity and bool(frame.stop)
        self.events.append((frame.byte, good, frame.kind))
        self.queue.pop(0)

    async def again(self):
        """After a clock that stayed low in a byte of the host. It waits until the host has forgotten that frame too."""
        self.events.append((*LOST, "maybe"))
        self.let_go()
        await self.time.wait(600_000)

    async def take(self):
        """The host has let the clock go, with the data low."""
        plan = self.takes[0] if self.takes else Take([Frame(0xFA, kind="reply")])
        if await self.held(plan.late or self.answer):
            return
        if self.data.read():                                    # it has given up
            return
        self.direction = "in"
        if self.takes:
            self.takes.pop(0)
        bits = []
        while len(bits) < 10:
            number = len(bits) + 1
            high, low = (0, 0) if not plan.stall or plan.stall[0] != number else \
                (plan.stall[2], 0) if plan.stall[1] == "high" else (0, plan.stall[2])
            if high and number == 1:                            # we never begin
                await self.data.wait_level(1)
                return
            if await self.held(high):
                return
            if end := await self.pulse(low):
                return await self.again() if end == "stall" else None
            await self.time.wait(self.sample)
            bits.append(self.data.read())
            if len(bits) == 10 and plan.acknowledge:
                self.data.open_drain(0)
            if await self.held(self.high - self.sample):
                return
        high, low = (0, 0) if not plan.stall or plan.stall[0] != 11 else \
            (plan.stall[2], 0) if plan.stall[1] == "high" else (0, plan.stall[2])
        if await self.held(high):
            return
        if await self.pulse(low) == "stall":
            return await self.again()
        self.data.release()
        byte = sum(bit << i for i, bit in enumerate(bits[:8]))
        self.received.append((byte, bits[8] == odd(byte) and bool(bits[9])))
        self.direction = None
        # A new byte of the host: what is left of an older answer is not sent any more
        self.queue = [frame for frame in self.queue if frame.kind != "reply"]
        self.queue[:0] = plan.replies
        await self.clk.wait_level(0, self.reply_ns * self.time.scale)

    reply_ns, hangs = 200_000, False
