"""One protocol-facing host API for all three back ends."""
from collections import deque
import json
import os
from pathlib import Path
import random

import cocotb
from cocotb.task import bridge, resume
from cocotb.triggers import Lock, Timer, ValueChange, with_timeout
from common import Report, delay, pin, set_wire, settle
from quartet import isa, link
from model import Model, ps


class Rules(Report):
    def __init__(self, chip):
        super().__init__()
        self.chip = chip

    def add(self, rule, text):
        if not self.violations:
            self.first = self.chip.describe()
        super().add(rule, text)


class Spi:
    def __init__(self, chip, hz):
        self.cs, self.sck, self.mosi, self.irq, self.miso = chip.host_pins
        self.raw_miso = chip.dut.miso
        self.half = round(5e11 / hz)
        if self.half < 3 * chip.period:
            raise ValueError("host clock violates section 12")
        self.cs.drive(1)
        self.sck.drive(0)
        self.mosi.drive(0)

    async def transfer(self, frame):
        await Timer(self.half, "ps")
        self.cs.drive(0)
        read = not frame[0] & 128
        answer = 0
        for index, byte in enumerate(frame):
            for bit in reversed(range(8)):
                self.mosi.drive((byte >> bit) & 1)
                await Timer(self.half, "ps")
                self.sck.drive(1)
                if read and index >= 4:
                    if str(self.raw_miso.value) not in "01":
                        address = ((frame[0] << 8 | frame[1]) + (index - 4) // 2) & 0xFFF
                        self.sck.drive(0)               # leave the port ready for a test that expects this error
                        self.cs.drive(1)
                        await Timer(self.half, "ps")
                        raise AssertionError(f"the host reads an unknown bit at address 0x{address:03x}: nobody wrote it")
                    answer = (answer << 1) | self.miso.read()
                await Timer(self.half, "ps")
                self.sck.drive(0)
        await Timer(self.half, "ps")
        self.cs.drive(1)
        await Timer(self.half, "ps")
        return link.to_words(answer.to_bytes(len(frame) - 4, "big")) if read else []


class Chip:
    def __init__(self, dut, routes, *, hz=60_000_000, ppm=0, aperture_ps=0, seed=1,
                 host_hz=8_000_000, clusters=1, luts=16, cfg_words=39):
        self.dut, self.bus = dut, dut.bus
        self.clusters, self.luts, self.cfg_words = clusters, luts, cfg_words
        self.period = 1e12 / (hz * (1 + ppm * 1e-6))
        self.rng, self.aperture = random.Random(seed), aperture_ps
        if not 0 <= aperture_ps < self.period / 2:
            raise ValueError("overlapping sampling windows")
        names = [*isa.READ_PINS[:13], *isa.DRIVE_PINS[8:]]
        if not routes.keys() <= set(names) or any(v not in range(19) for v in routes.values()):
            raise ValueError("map physical protocol pins to wire numbers 0..18")
        unused = iter(sorted(set(range(19)) - set(routes.values())))
        self.routes = {k: routes[k] if k in routes else next(unused) for k in names}
        dut.routes.value = sum(self.routes[k] << (5*i) for i, k in enumerate(names))
        self.host_pins = [pin(self.bus, i, 0 if i < 22 else None) for i in range(19, 24)]
        self.hardware = os.environ.get("CHIP", "model") != "model"
        if os.environ.get("CHIP") == "rtl" and clusters > int(os.getenv("CLUSTERS", "1")):
            raise ValueError("set CLUSTERS=2 to build the RTL with two clusters")
        if not self.hardware:
            self.dut.result.value = 0
        else:
            self.dut.rst_n.value = 0
        if self.hardware and aperture_ps:
            raise ValueError("sampling uncertainty requires CHIP=model")
        self.transport = (Spi(self, host_hz) if self.hardware else
                          Model(self, json.loads(os.getenv("QUARTET_FABRICS", "[]")), host_hz))
        self.log = deque(maxlen=16)
        self.tasks, self.source = [], {}
        self.devices, self.pulled = [], []
        self.lock = Lock()
        self.sent = link.Sent()         # of every task that writes
        self.start_ps = ps()
        self.report = Rules(self)
        self.board = None

    def time_of(self, clock):
        return self.start_ps + round(clock * self.period)

    @property
    def clock(self):
        if self.hardware:
            return int(self.dut.edges.value) - self.base_edge
        edge = int((ps() - self.start_ps) / self.period)
        return edge + (ps() >= self.time_of(edge+1))

    def wire(self, name, device=None):
        if device is not None and device not in range(4):
            raise ValueError("device drivers are numbered 0..3")
        found = pin(self.bus, self.routes[name], device)
        if device is not None:
            self.devices.append(found)
        return found

    def pull(self, name, level=1, rise_ns=0):
        self.pulled.append(self.routes[name])
        set_wire(self.bus, self.routes[name], level, rise_ns)

    def sensed(self):
        """The levels that the chip sees, one bit for each pin that it can read."""
        if not self.dut.sense.value.is_resolvable:
            raise AssertionError(self.fights())
        return int(self.dut.sense.value)

    def fights(self):
        """The wires without a level, and who drives each one."""
        names = [f"device {n}" for n in range(4)] + [f"the chip with {name}" for name in isa.DRIVE_PINS]
        text = []
        for name, number in self.routes.items():
            wire = self.bus.pin[number]
            if not wire.w.value.is_resolvable:
                used = str(wire.used.value)[::-1]
                text.append(f"wire {number} ({name}) is {wire.w.value}, driven by "
                            + (" and ".join(n for n, u in zip(names, used) if u != "0") or "nobody"))
        return f"at {ps()/1000:.3f} ns: " + "; ".join(text)

    def spawn(self, coro):
        task = cocotb.start_soon(coro)
        self.tasks.append(task)
        return task

    async def _inputs(self):
        while True:
            await ValueChange(self.dut.sense)
            self.transport.wake.set()

    async def _trace(self):
        last = str(self.dut.levels.value)[::-1]
        while True:
            await ValueChange(self.dut.levels)
            now = str(self.dut.levels.value)[::-1]
            changes = [f"w{i}={b}" for i, (a, b) in enumerate(zip(last, now)) if a != b]
            self.log.append(f"{ps()/1000:.3f} ns c{self.clock} " + " ".join(changes))
            last = now

    async def __aenter__(self):
        await settle()
        self.start_ps = ps()
        self.spawn(self._trace())
        if self.hardware:
            self.base_edge = int(self.dut.edges.value)
            self.dut.period_ps.value = self.period
            await delay(6 * self.period / 1000)
            self.dut.rst_n.value = 1
            await delay(6 * self.period / 1000)
        else:
            self.spawn(self._inputs())
            self.spawn(self.transport.run())
            await Timer(1, "ps")
        # Everything outside moves against the clock and the turns of the threads. Otherwise each test sees only one phase.
        if phase := float(os.getenv("QUARTET_PHASE", "0")):
            await Timer(round(phase * self.period), "ps")
        return self

    async def __aexit__(self, typ, exc, tb):
        if exc:
            if self.report.violations:
                violation = self.report.violations[0]
                print(f"{violation.rule}: {violation.text}\n{self.report.first}", flush=True)
            else:
                print(self.describe(), flush=True)
        # Cocotb cancellation is cooperative. Let a cancelled waiter
        # unwind before releasing model memory or returning to its parent.
        for task in self.tasks:
            if not task.done():
                task.cancel()
                await Timer(1, "ps")
        if self.hardware:                   # the chip lets go of the wires
            self.dut.rst_n.value = 0
        else:
            self.transport.close()
            self.dut.result.value = 0
        for device in self.devices:         # and so do the devices, for the next test
            device.release()
        for number in self.pulled:
            set_wire(self.bus, number)

    def describe(self):
        lines = [f"at {ps()/1000:.3f} ns, clock {self.clock}"]
        if self.hardware:
            lines.append("PC unavailable on external pins")
        else:
            for i, pc in enumerate(self.transport.history()[:4*self.clusters]):
                c, t = divmod(i, 4)
                text = self.source.get((c, pc), "no listing")
                if pc < 0:
                    text = "stopped" if pc == -1 else "no issue"
                else:
                    text = f"pc={pc:03x} {text}"
                lines.append(f"c{c}.t{t} {text}")
        return "\n".join(lines + list(self.log))

    async def _frame(self, frame):
        async with self.lock:
            return await with_timeout(self.transport.transfer(frame), round(max(10e9, 600_000 * self.period)), "ps")   # longer with a slow clock

    async def read(self, cluster, address, count=None):
        values = await self._frame(link.read_frame(cluster, address, 1 if count is None else count))
        return values[0] if count is None else values

    async def write(self, cluster, address, data):
        words = [data] if isinstance(data, int) else list(data)
        await self._frame(link.write_frame(cluster, address, words))
        self.sent.add(cluster, address, words)

    async def host(self, function, *args):
        """Runs blocking code of the host computer, the same as with the real chip: function(link, *args).

        Its reads and writes take simulated time. Between them the simulation stands still, so waiting means reading."""
        return await bridge(function)(link.Link(resume(self._bytes), self.sent), *args)

    async def _bytes(self, frame):
        """The transport of quartet.link: as many bytes back as it sends. What it does not mean comes back as zeros."""
        words = await self._frame(bytes(frame))
        return bytes(4) + link.to_bytes(words) if words and not frame[0] & 128 else bytes(len(frame))

    async def wait_irq(self, timeout_ns=1_000_000):
        if not await self.host_pins[3].wait_level(1, timeout_ns):
            raise AssertionError("IRQ timeout")
        # Allow other signals at this edge to propagate before returning.
        await Timer(1, "ps")

    async def until(self, path, value, mask=0xffffffff, timeout_ns=1_000_000):
        """Optional model-only diagnostic breakpoint on a q_read path."""
        if self.hardware:
            raise ValueError("named state requires CHIP=model")
        await with_timeout(self.transport.until(path, value, mask), timeout_ns, "ns")

    async def stop(self, thread, cluster=0):
        reg = isa.sys_address("RUN")
        await self.write(cluster, reg, (await self.read(cluster, reg)) & ~(1 << thread))

    async def start(self, thread, cluster=0):
        reg = isa.sys_address("RUN")
        await self.write(cluster, reg, (await self.read(cluster, reg)) | (1 << thread))

    async def load(self, board, sources=None, *, restart=(), longest=None):
        """Async equivalent of Plan.apply. Subsequent loads use the previous board."""
        plan = board.plan(previous=self.board, restart=restart)
        if await self.read(isa.CHIP, isa.CHIP_ID) != isa.ID_VALUE:
            raise AssertionError("wrong chip ID")
        if (await self.read(isa.CHIP, isa.CHIP_SIZE) & 15) < board.n_cluster:
            raise AssertionError("too few clusters")
        running = [await self.read(c, isa.sys_address("RUN")) for c in range(board.n_cluster)]
        restarts = self.sent.restarts
        for w in plan.load(running, longest):
            await self.write(w.cluster, w.address, w.words)
        total = await self.read(isa.CHIP, isa.CHIP_SUM)
        expected = self.sent.sum
        herr = await self.read(isa.CHIP, isa.CHIP_HERR)
        if total != expected or herr & 1:
            raise AssertionError(f"SUM {total:04x} expected {expected:04x}, HERR {herr}")
        if self.sent.restarts != restarts + 1:
            raise AssertionError("another load wrote SUM meanwhile")
        for c, t in plan.replaced:
            for a in range(256):
                self.source.pop((c, 256*t+a), None)
        for key, asm in (sources or {}).items():
            c, t = key if isinstance(key, tuple) else (0, key)
            listing = asm.listing.splitlines()
            for a, line in enumerate(asm.lines):
                self.source[c, 256*t+a] = f"{Path(asm.filename).name}:{line} {listing[line-1].strip()}"
        for w in plan.start(running):
            await self.write(w.cluster, w.address, w.words)
            if (await self.read(w.cluster, w.address) & 15) != w.words[0]:
                raise AssertionError(f"RUN failed in cluster {w.cluster}")
        self.board = board.copy()
        return plan
