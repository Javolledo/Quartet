"""Cocotb transport for the public model API and the native prediction loop."""
from ctypes import byref, CDLL, Structure, c_int, c_uint, c_uint64, c_void_p, c_char_p, cast
import os

from cocotb.triggers import Event, First, Timer
from cocotb.simtime import get_sim_time


class Ops(Structure):
    _fields_ = [(name, c_void_p) for name in ("clone_state", "copy_state", "drop")]


def library(path):
    dll = CDLL(str(path))
    ptr, u = c_void_p, c_uint
    for name, result, *args in [
        ("q_read", c_int, ptr, c_char_p, ptr),
        ("q_create", ptr, u, u, u), ("q_destroy", None, ptr),
        ("q_attach_stateful", c_int, ptr, u, u, ptr, ptr, Ops),
        ("q_scramble", None, ptr, u), ("engine_new", ptr, ptr), ("engine_free", None, ptr),
        ("request", None, ptr, u, u), ("change", None, ptr, u, u, u),
        ("predict", u, ptr, u, c_char_p, u, u), ("commit_span", c_uint64, ptr, u),
        ("history", None, ptr, c_uint64, ptr),
    ]:
        fn = getattr(dll, name)
        fn.restype, fn.argtypes = result, args
    return dll


def ps():
    return int(get_sim_time("step"))


class Model:
    def __init__(self, chip, fabrics, host_hz):
        self.chip = chip
        self.half = round(5e11 / host_hz) if host_hz else 0   # half a clock of the SPI of the host
        self.lib = lib = library(os.environ["QUARTET_MODEL"])
        self.handle = lib.q_create(chip.clusters, chip.luts, chip.cfg_words)
        if not self.handle:
            raise ValueError("invalid chip size")
        if seed := int(os.getenv("QUARTET_SEED", 1)):
            lib.q_scramble(self.handle, seed)
        self.contexts = []
        self.engine = lib.engine_new(self.handle)
        used = {(cluster, unit) for cluster, unit, _ in fabrics}
        configured = [(c, u, os.environ["QUARTET_LOGIC"]) for c in range(chip.clusters) for u in range(2)
                      if (c, u) not in used and chip.cfg_words == 39 and "QUARTET_LOGIC" in os.environ]
        for cluster, unit, path in [*fabrics, *configured]:
            fab = CDLL(path)
            fab.create.restype = c_void_p
            fab.drop.argtypes = [c_void_p]
            fab.drop.restype = None
            ctx = fab.create()
            self.contexts.append((fab, ctx))
            ops = Ops(*(cast(getattr(fab, k), c_void_p) for k, _ in Ops._fields_))
            if not lib.q_attach_stateful(self.handle, cluster, unit, fab.tick, ctx, ops):
                raise ValueError(f"bad fabric slot {cluster}/{unit}")
        self.edge = 0
        self.pending = self.watch = None
        self.wake, self.grant, self.hit = Event(), Event(), Event()
        self.limit = int(os.getenv("SPAN", 512))
        if not 1 <= self.limit <= 1_000_000:
            raise ValueError("SPAN must be 1..1000000")

    def close(self):
        self.lib.engine_free(self.engine)
        self.lib.q_destroy(self.handle)
        for fab, ctx in self.contexts:
            fab.drop(ctx)

    def history(self):
        slots = (c_int * 8)()
        self.lib.history(self.engine, self.chip.clock, slots)
        return slots

    async def transfer(self, frame):
        from quartet.link import to_words
        cmd, *words = to_words(frame)
        write = cmd & 0x8000
        if not write and not self.half:
            words = words[1:]
        word_time = 32 * self.half
        start = ps() + self.half                             # the select falls
        values = []
        for off, data in enumerate(words):
            # Section 12: a write is requested when its last bit arrives, a read when the word before it starts. So a read
            # also reads the word after the last one.
            await self._at(start + word_time * (off + (2 if write else 1)))
            self.pending = ((cmd & 0xf000) | ((cmd + off) & 4095), data)
            self.grant.clear()
            self.wake.set()
            await self.grant.wait()
            values.append(self.reply)
            # Even the fastest physical host separates successive writes.
            # Leave room for the LU configuration cooldown and CFG visibility.
            if not self.half and write and 0x400 <= (self.last_cmd & 4095) < 0x600:
                await Timer(round(3 * self.chip.period), "ps")
        await self._at(start + word_time * (len(words) + 1) + 2 * self.half if self.half else 0)
        return values[:-1] if self.half else values

    async def _at(self, time):
        if time > ps():
            await Timer(time - ps(), "ps")

    async def until(self, path, value, mask):
        if self.watch:
            raise RuntimeError("another condition is active")
        self.watch = (path.encode(), mask, value)
        self.hit.clear()
        self.wake.set()
        try:
            await self.hit.wait()
        finally:
            self.watch = None
            self.wake.set()

    async def run(self):
        chip, lib, e = self.chip, self.lib, self.engine
        raw = int(chip.dut.sense.value)
        lib.change(e, raw, 0, 0)
        prev = 0
        while True:
            self.wake.clear()
            if self.pending is not None:
                self.last_cmd = self.pending[0]
                lib.request(e, *self.pending)
                self.pending = None
            watch = self.watch
            n = lib.predict(e, self.limit, *(watch or (None, 0, 0)))
            if not n:
                raise ValueError(f"checkpoint or condition failed: {watch}")
            end = chip.time_of(self.edge + n)
            await First(Timer(end - ps(), "ps"), self.wake.wait())
            elapsed = chip.clock - self.edge
            out = lib.commit_span(e, elapsed)
            self.edge += elapsed
            pins = out & ((1 << 33) - 1)
            if pins != prev:
                chip.dut.result.value = prev = pins
            if elapsed and out >> 33 & 1:
                self.reply = out >> 34
                self.grant.set()
            if watch and self.watch == watch:
                v = c_uint()
                if not lib.q_read(self.handle, watch[0], byref(v)):
                    raise ValueError(watch[0])
                if v.value & watch[1] == watch[2]:
                    self.watch = None
                    self.hit.set()
            new = int(chip.dut.sense.value)
            if new != raw:
                # A change in the hold window can affect the sample just
                # captured. A setup violation can instead defer the next one.
                early = late = 0
                dt = ps() - chip.time_of(self.edge)
                left = chip.time_of(self.edge + 1) - ps()
                if chip.aperture and min(dt, left) <= chip.aperture:
                    bits = (new ^ raw) & chip.rng.getrandbits(13)
                    if dt < left:
                        early = bits
                    else:
                        late = bits
                lib.change(e, new, early, late)
                raw = new
