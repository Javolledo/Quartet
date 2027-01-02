"""Tests of cJTAG: the chip as the controller and as the device. ends.py has the other end.

    SIGROK=/path/to/decoders/cjtag/pd.py    also gives the wires to the decoder of sigrok
    SEED=7 WALKS=20 CLOCKS=11               other random walks, and clocks of the chip in one of TCKC
"""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import First

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import cjtag
import decoder
import ends

RTL = os.getenv("CHIP") == "rtl"
SIGROK = os.getenv("SIGROK")
SEED, WALKS, CLOCKS = (int(os.getenv(name, default)) for name, default in (("SEED", 1), ("WALKS", 4), ("CLOCKS", 12)))
CLOCK = 1000 / 60                               # ns
WIRES = {"uio0": 0, "uio1": 1}                  # controller: TCKC, TMSC
TWO = {"ui3": 0, "uio0": 1}                     # device
KEEPER = 1e9                                    # ns: a wire that nobody drives stays as it was
DATA = bytes(random.Random(SEED).randrange(256) for _ in range(40))
NOISE = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def tap():
    return cjtag.Tap(4, 0x1234_5001, 1, {
        "short": cjtag.Register(2, 8, 0xA5), "kept": cjtag.Register(3, 32, 0x8765_4321, keep=True)})


async def record(ck, io, edges):
    """Every level of the two wires: [(ps, TCKC, TMSC)]."""
    edges.append((get_sim_time("ps"), ck.read(), io.read()))
    while True:
        await First(ck.change(), io.change())
        edges.append((get_sim_time("ps"), ck.read(), io.read()))


def text(value, width):
    return f"{value:0{width}b}"


def number(data):
    return int.from_bytes(data, "little")


async def with_device(dut, function, *, div=12, mid=None, ppm=0, device_ppm=0, jitter=0.5, keeper=True, noise=False,
                      check=True, **kw):
    """The chip is the controller, and function(Cjtag) runs on the host. Returns its result, the device and the edges."""
    board = Board()
    programs = {0: cjtag.add(board, div=div, mid=mid)}
    for thread in (1, 2, 3) if noise else ():
        programs[thread] = assemble(NOISE)
        board.thread(thread, programs[thread], data={0: 0xA55A}, group=1)
    async with Chip(dut, WIRES, ppm=ppm) as chip:
        chip.pull("uio1", 1, KEEPER if keeper else 0)
        await chip.load(board, programs)
        device = ends.Device(chip.wire("uio0"), chip.wire("uio1", 1), chip.report,
                             Timebase(ppm=device_ppm, jitter_ns=jitter), ends.soft_tap(tap()), **kw)
        device.number, device.chip, edges = 1, chip, []
        for task in (device.run(), device.fights(), record(chip.wire("uio0"), chip.wire("uio1"), edges)):
            chip.spawn(task)
        out = await chip.host(lambda link: function(cjtag.Cjtag(link, div=div, mid=mid)))
        await delay(500)
        if check:
            chip.report.clean()
    return out, device, edges


def use(c):
    c.activate()
    idcode = c.read_idcode()
    c.scan_ir(3, 4)
    return idcode, c.exchange(DATA)


BACK = bytes.fromhex("21436587") + DATA[:-4]    # a register of 32 bits gives its value and then what came in


def check_use(out, device):
    assert out == (0x1234_5001, BACK), (hex(out[0]), out[1].hex())
    assert device.escapes == [10, 6] and len(device.codes) == 1, device.escapes
    (_, _, idcode), (_, code, _), (kind, sent, got) = device.scans
    assert kind == "dr" and number(DATA) == sum(bit << i for i, bit in enumerate(sent)), sent
    assert code == [1, 1, 0, 0] and idcode == [0x1234_5001 >> i & 1 for i in range(32)], (code, idcode)


@cocotb.test()
async def test_controller(dut):
    """Activation, IDCODE, an instruction and 40 bytes in both directions. TCKC is 5 MHz."""
    out, device, edges = await with_device(dut, use)
    check_use(out, device)
    if SIGROK:
        assert decoder.decode(SIGROK, edges) == [
            ["DR TDI", text(0, 32)], ["DR TDO", text(0x1234_5001, 32)], ["IR TDI", "0011"], ["IR TDO", "0001"],
            ["DR TDI", text(number(DATA), 320)], ["DR TDO", text(number(BACK), 320)]]


@cocotb.test(skip=RTL)
async def test_controller_rates(dut):
    """15 MHz with a device that takes 32 ns for TDO, both clocks off, late release, a pull-up in place of a keeper, and 15 kHz."""
    for div, mid, kw in ((4, 2, {"ppm": 100, "device_ppm": -1000, "output": 32, "jitter": 0}),
                         (4, 2, {"ppm": -100, "device_ppm": 1000, "output": 32, "jitter": 0, "keeper": False, "release": 1}),
                         (5, 3, {"output": 48, "release": 1}),
                         (8, 4, {"output": 64, "late": True, "release": 31}),
                         (12, None, {"late": True, "release": 26, "always": True, "keeper": False, "jitter": 2}),
                         (64, 2, {}), (64, 62, {"output": 900})):
        out, device, _ = await with_device(dut, use, div=div, mid=mid, **kw)
        check_use(out, device)

    def changes(c):
        c.rate(4096)
        c.activate()
        c.rate(9, 5)
        return c.read_idcode()

    out, _, _ = await with_device(dut, changes)
    assert out == 0x1234_5001


@cocotb.test(skip=RTL)
async def test_controller_lengths(dut):
    """Scans of any length, also longer than one list of the thread (2,000 bits)."""
    pick = random.Random(SEED)

    def scans(c):
        c.activate()
        c.scan_ir(15, 4)
        for width in (1, 2, 15, 16, 17, 18, 33, 5000):
            value = pick.getrandbits(width)
            assert c.scan_dr(value, width) == value << 1 & (1 << width) - 1, width
        c.activate(reset=False)                 # again, and the device was not reset
        c.offline()
        c.activate()
        return c.read_idcode()

    out, device, _ = await with_device(dut, scans, div=5)
    assert out == 0x1234_5001 and device.escapes == [10, 6, 6, 10, 10, 6]


@cocotb.test(skip=RTL)
async def test_controller_neighbours(dut):
    """The edges of a list are the same in every clock when the other threads use the bus all the time."""
    async def capture(noise):
        out, device, edges = await with_device(dut, use, noise=noise)
        check_use(out, device)
        runs, last = [], None                   # the host starts each list at another moment: compare from edge to edge
        for t, ck, io in edges[1:]:
            runs.append((0 if last is None or t - last > 5e6 * 1 else round((t - last) / 1e3), ck, io))
            last = t
        return [run for run in runs if run[0] < 300]

    assert await capture(False) == await capture(True)


@cocotb.test(skip=RTL)
async def test_controller_faults(dut):
    """No device, wrong settings, a thread that is stopped in the middle, and a call that is interrupted."""
    def fails(error, function, *args, **kw):
        try:
            function(*args, **kw)
        except error:
            return True
        return False

    for div, mid in ((3, None), (4097, None), (4, 1), (4, 3)):
        assert fails(ValueError, cjtag.add, Board(), div=div, mid=mid), (div, mid)

    def alone(c):
        c.activate(code=0x0CC)                  # the device refuses it
        assert fails(cjtag.CjtagError, c.read_idcode) and fails(cjtag.CjtagError, c.scan_ir, 1, 4)
        for call in (lambda: c.scan_dr(0, 0), lambda: c.tms(0, 17), lambda: c._escape(5), lambda: c.rate(2)):
            assert fails(ValueError, call)
        return use(c)

    out, device, _ = await with_device(dut, alone, check=False)
    assert out == (0x1234_5001, BACK) and {v.rule for v in device.report.violations} == {"CODE"}, device.report.violations

    def stopped(c):
        c.activate()
        run, at = isa.sys_address("RUN"), 0
        real, cuts = c.link.transfer, 0
        for after in range(4, 40, 3):
            left = [after]

            def transfer(frame):
                left[0] -= 1
                if not left[0]:
                    real(bytes([0x86, run & 255, 0, 0]))
                    real(bytes([0x86, run & 255, 0, 1]))
                return real(frame)

            c.link.transfer = transfer
            cut = fails(cjtag.CjtagError, c.scan_dr, 0, 300)
            c.link.transfer = real
            if cut:
                cuts += 1
                assert fails(cjtag.CjtagError, c.scan_dr, 0, 8)
                c.activate()
            assert c.read_idcode() == 0x1234_5001
        return cuts

    cuts, _, _ = await with_device(dut, stopped, div=40)
    assert cuts > 2, cuts

    def stopped_long(c):
        """A scan of several lists, where the first ones also leave the TAP inside: the right data or an error."""
        c.activate()
        run, cuts, whole, real = isa.sys_address("RUN"), 0, cjtag.MAX_PAIRS, c.link.transfer
        cjtag.MAX_PAIRS = 3
        try:
            for after in range(4, 60, 3):
                left = [after]

                def transfer(frame):
                    left[0] -= 1
                    if not left[0]:
                        real(bytes([0x86, run & 255, 0, 0]))
                        real(bytes([0x86, run & 255, 0, 1]))
                    return real(frame)

                c.reset()
                c.link.transfer = transfer
                try:
                    got = c.scan_dr(number(DATA), 32 + 8 * len(DATA))
                except cjtag.CjtagError:
                    got = None
                c.link.transfer = real
                assert got in (None, 0x1234_5001 | number(DATA) << 32), (after, hex(got))
                if got is None:
                    cuts += 1
                    c.activate()
        finally:
            cjtag.MAX_PAIRS, c.link.transfer = whole, real
        return cuts

    cuts, _, _ = await with_device(dut, stopped_long, div=40)
    assert cuts > 2, cuts


class AsDevice:
    """async with AsDevice(dut) as d: the chip is the device. d.c: the controller. d.call(f): f(CjtagTarget) on the host."""

    def __init__(self, dut, clocks=CLOCKS, *, the_tap=None, ppm=0, other_ppm=0, jitter=0.5, keeper=True, noise=(),
                 defines=None, check=True, **kw):
        self.tap, self.period, self.keeper, self.check, self.kw = the_tap or tap(), clocks * CLOCK, keeper, check, kw
        if "high" in kw:
            kw["high"] *= self.period
        self.time = Timebase(ppm=other_ppm, jitter_ns=jitter, seed=SEED)
        self.chip, self.board, self.edges = Chip(dut, TWO, ppm=ppm), Board(), []
        self.programs = cjtag.add_target(self.board, self.tap, defines=defines)
        for thread in noise:
            self.programs[thread] = assemble(NOISE)
            self.board.thread(thread, self.programs[thread], data={0: 0xA55A}, group=1)

    async def __aenter__(self):
        chip = await self.chip.__aenter__()
        chip.pull("uio0", 1, KEEPER if self.keeper else 0)
        self.c = ends.Controller(chip.wire("ui3", 0), chip.wire("uio0", 1), self.time, ends.soft_tap(self.tap), self.period,
                                 **self.kw)
        await chip.load(self.board, self.programs)
        chip.spawn(record(chip.wire("ui3"), chip.wire("uio0"), self.edges))
        await delay(20_000)
        return self

    async def call(self, function):
        return await self.chip.host(lambda link: function(cjtag.CjtagTarget(link, self.tap)))

    async def updates(self):
        """The host sees the last Update of each register."""
        await delay(10_000)
        last = {name: (0, {0}) for name in self.tap.registers if name != self.tap.mailbox}
        last.update({name: (k + 1, values) for k, (name, values) in enumerate(self.c.soft.updates)})
        for name, (count, values) in last.items():
            got = await self.call(lambda t: t.read(name))
            assert got.number == count and got.value in values, (name, got, count, values)

    async def __aexit__(self, kind, error, trace):
        try:
            if not error and self.check:
                await self.call(lambda t: t.check_errors())
        finally:
            await self.chip.__aexit__(kind, error, trace)


async def talk(d, idle=1):
    """IDCODE, a register that is written and read back, and one with a value of the host."""
    c = d.c
    await c.activate()
    await c.packet(0)
    assert await c.scan(0, 32) == 0x1234_5001
    await c.scan(3, 4, ir=True, idle=idle)
    for k in range(0, 40, 4):
        await c.scan(number(DATA[k:k + 4]), 32, idle=idle)
    await d.updates()
    await d.call(lambda t: t.write("short", 0x3C))
    c.soft.value["short"] = 0x3C
    await c.scan(2, 4, ir=True)
    assert await c.scan(0x77, 8) == 0x3C
    await d.updates()


@cocotb.test()
async def test_device(dut):
    """Activation, IDCODE, 40 bytes to the host and back to the controller. TCKC is 5 MHz."""
    async with AsDevice(dut) as d:
        await talk(d)
        assert await d.call(lambda t: t.activations()) == (1, 0)
    if SIGROK:
        words = [0x8765_4321] + [number(DATA[k:k + 4]) for k in range(0, 40, 4)]
        expected = [["DR TDI", text(0, 32)], ["DR TDO", text(0x1234_5001, 32)], ["IR TDI", "0011"], ["IR TDO", "0001"]]
        for new, old in zip(words[1:], words):
            expected += [["DR TDI", text(new, 32)], ["DR TDO", text(old, 32)]]
        expected += [["IR TDI", "0010"], ["IR TDO", "0001"], ["DR TDI", text(0x77, 8)], ["DR TDO", text(0x3C, 8)]]
        assert decoder.decode(SIGROK, d.edges) == expected


async def walk(d, packets):
    """Random steps through the 16 states, and instructions that exist more often than not."""
    c, pick, plan = d.c, random.Random(d.c.random.random()), []
    for _ in range(packets):
        if c.soft.state == "capture ir" and not plan and pick.random() < 0.8:
            code = d.tap.codes[pick.choice(list(d.tap.codes))]
            plan = [(0, 0)] + [(int(i == d.tap.ir_width - 1), code >> i & 1) for i in range(d.tap.ir_width)] + [(1, 0)]
        elif c.soft.state == "capture dr" and not plan and pick.random() < 0.4:
            plan = [(0, pick.randrange(2)) for _ in range(pick.randrange(1, 60))]
        tms, tdi = plan.pop(0) if plan else (int(pick.random() < 0.5), pick.randrange(2))
        await c.packet(tms, tdi)


@cocotb.test(skip=RTL)
async def test_device_walks(dut):
    """Random paths, with the host at work, two busy threads, both clocks off, TCKC high for 40 to 60 %, TMSC right only
    from 17 ns before the edge until the edge, and escapes in the middle."""
    for k in range(WALKS):
        pick = random.Random(1000 * SEED + k)
        high = (0.5, 0.4, 0.6)[k % 3]
        async with AsDevice(dut, CLOCKS + k % 2 * 0.37, noise=(1, 3), ppm=pick.choice((-100, 100)), keeper=k % 2 == 0,
                            other_ppm=pick.choice((-1000, 1000)), jitter=0 if k % 4 == 2 else 1, high=high, seed=SEED + k,
                            window=(17, 0) if k % 4 == 2 else None) as d:

            def host(link):
                t = cjtag.CjtagTarget(link, d.tap)
                for _ in range(40):
                    t.read("kept")
                    t.link.read(0, 0, 16)

            d.chip.spawn(d.chip.host(host))
            for turn in range(6):
                await d.c.activate(ones=pick.choice((0, 3, 24)), reset=pick.choice((8, 9, 10, 15)))
                await walk(d, pick.randrange(20, 250))
                if turn % 2:                    # a selection without a reset: the TAP stays in Idle or in Pause-DR
                    await d.c.reset()
                    for tms in (1, 0, 0, 0, 1, 0) if turn == 3 else ():
                        await d.c.packet(tms, pick.randrange(2))
                    await d.c.activate(ones=0, reset=0)
                    await walk(d, 60)
            await d.updates()


@cocotb.test(skip=RTL)
async def test_device_codes(dut):
    """Every code of activation with up to two wrong bits, and others. The chip stays offline until the next selection."""
    good = {0x08C, 0x48C}
    codes = [0x08C ^ 1 << a ^ 1 << b for a in range(12) for b in range(a, 12)]
    codes += [0x08C ^ 1 << a for a in range(12)] + [random.Random(SEED).getrandbits(12) for _ in range(40)]
    async with AsDevice(dut) as d:
        c, right, wrong = d.c, 0, 0
        for code in codes:
            await c.escape(8, end=0)
            c.soft.reset()
            await c.plain(0)
            await c.escape(6, end=0)
            await c.code(code)
            if code in good:
                right += 1
                await c.reset()
                continue
            wrong += 1
            await c.code()                      # the right one, without a selection
            for k in range(30):                 # packets of a controller that does not notice: nobody answers
                await c.plain(k % 3 == 0)
                assert not int(c.io.used.value) & 1, f"code {code:03x}"
        await talk(d)
        assert await d.call(lambda t: t.activations()) == (right + 1, wrong)


@cocotb.test(skip=RTL)
async def test_device_escapes(dut):
    """1 to 3 edges are nothing, 4 and 5 deselect, 6 and 7 select, 8 to 20 reset. Before, in and between packets."""
    async with AsDevice(dut) as d:
        c = d.c
        for edges in (*range(1, 18), 20):
            await c.activate()
            await c.reset()
            await c.scan(3, 4, ir=True)
            for phase in range(3):              # an escape in this clock of a packet that would go to Select-DR
                if edges < 4 and phase == 2:
                    continue
                if edges < 4:
                    await c.time.wait(0.1)
                    c._put(1)
                    if phase:
                        await c.plain(1)
                        await c.escape(edges, end=edges & 1)
                    else:
                        await c.escape(edges, end=1 ^ edges & 1)
                        await c.plain(1)
                    c.io.release()
                    await c.plain_free()
                    c.soft.rise(1, 0)
                    c.soft.fall()
                    for tms in (1, 1, 1, 1, 0):
                        await c.packet(tms)
                    await c.scan(3, 4, ir=True)
                    continue
                for _ in range(phase):
                    await c.plain(1)
                await c.escape(edges, end=0)
                if edges in (6, 7):
                    await c.code()
                    await c.reset()
                else:
                    for k in range(9):
                        await c.plain(k & 1)
                        assert not int(c.io.used.value) & 1
                    c.soft.reset()
                    await c.escape(6, end=0)
                    await c.code()
                    await c.packet(0)
                    assert await c.scan(0, 32) == 0x1234_5001
                await c.scan(3, 4, ir=True)
                await c.scan(edges << 8 | phase, 32)
        await d.updates()


@cocotb.test(skip=RTL)
async def test_device_big(dut):
    """A register of 40 bits and the mailbox, with TCKC of 3.3 MHz."""
    big = cjtag.Tap(5, 0x1234_5001, 1, {"long": cjtag.Register(8, 40, 0x12_3456_789A), "box": cjtag.Mailbox(4)})
    async with AsDevice(dut, 18, the_tap=big) as d:
        c = d.c
        await c.activate()
        await c.packet(0)
        await c.scan(8, 5, ir=True)
        assert await c.scan(0xAB_CDEF_0123, 40) == 0x12_3456_789A
        await d.updates()
        await c.scan(4, 5, ir=True)
        assert await d.call(lambda t: t.send([0x1234, 0xABCD])) == 2
        c.packet = c.packet_raw                 # the software TAP has no mailbox
        got, sent = [], [0x5500 + k for k in range(20)]
        await c.scan(0, 18)
        left = list(sent)
        while left:
            out = await c.scan(left[0] | 3 << 16, 18)
            if out >> 17:
                got.append(out & 0xFFFF)
            if out >> 16 & 1:                   # there was room for the word
                left.pop(0)
        await delay(20_000)
        assert got == [0x1234, 0xABCD], got
        assert await d.call(lambda t: t.receive()) == sent


@cocotb.test(skip=RTL)
async def test_device_restart(dut):
    """RUN 0 and 1 in the middle: the chip is offline, and the next activation works."""
    async with AsDevice(dut, check=False) as d:
        for packets in (3, 20, 41):
            await d.c.activate()
            await d.c.packet(0)
            await walk(d, packets)
            await d.chip.write(0, isa.sys_address("RUN"), 0)
            await d.chip.write(0, isa.sys_address("RUN"), 5)
            await delay(30_000)
            d.c._put(0)
            d.c.soft = ends.soft_tap(d.tap)
            await d.call(lambda t: t.clear_errors())
            d.c.soft.value["kept"] = None
            await d.c.activate()
            await d.c.packet(0)
            assert await d.c.scan(0, 32) == 0x1234_5001


@cocotb.test(skip=RTL and os.getenv("CLUSTERS") != "2")
async def test_pair(dut):
    """One chip is both ends: the device in cluster 0, the controller in cluster 1, two wires between them."""
    board = Board(2)
    programs = {(0, t): p for t, p in cjtag.add_target(board, tap()).items()}
    programs[1, 0] = cjtag.add(board, cluster=1, pins={"tckc": "uio2", "tmsc": "uio1"}, div=14)
    async with Chip(dut, {"ui3": 0, "uio0": 1, "uio1": 1, "uio2": 0}, clusters=2) as chip:
        chip.pull("uio0", 1, KEEPER)
        await chip.load(board, programs)
        await delay(20_000)

        def both(link):
            c, t = cjtag.Cjtag(link, cluster=1, div=14), cjtag.CjtagTarget(link, tap())
            c.activate()
            idcode = c.read_idcode()
            c.scan_ir(3, 4)
            got = []
            for k in range(0, 16, 4):
                back = c.exchange(DATA[k:k + 4])
                got.append((back, t.read("kept").value.to_bytes(4, "little")))
            t.check_errors()
            return idcode, got

        idcode, got = await chip.host(both)
    assert idcode == 0x1234_5001, hex(idcode)
    assert got == [(BACK[k:k + 4], DATA[k:k + 4]) for k in range(0, 16, 4)], got


@cocotb.test(skip=RTL)
async def test_readme(dut):
    """The example of README.md, as it is."""
    code, names = (cjtag.HERE / "README.md").read_text().split("```python\n")[1].split("```")[0], {}
    async with Chip(dut, {"ui3": 0, "uio0": 1, "uio1": 1, "uio2": 0}, clusters=2) as chip:
        await chip.host(lambda link: exec(code, names, names) if names.update(link=link) is None else None)
    assert (names["back"], names["number"], names["value"]) == (bytes(4), 1, 0x0403_0201)


@cocotb.test()
async def test_planted(dut):
    """An error on purpose in each program, and the tests see it: the chip takes only a wrong code, and the last
    bit of a scan does not leave Shift."""
    async def notices(run):
        try:
            await run()
        except (AssertionError, cjtag.CjtagError) as error:
            return str(error)
        raise RuntimeError("nobody noticed it")

    async def device():
        async with AsDevice(dut, defines={"GOOD": 0x08D, "GOOD_TOO": 0x08D}) as d:
            await talk(d)

    async def controller():
        real = cjtag.EXIT
        cjtag.EXIT = 0                          # the last bit of a scan goes out with TMS = 0
        try:
            check_use(*(await with_device(dut, use))[:2])
        finally:
            cjtag.EXIT = real

    assert "TMSC driven in TDO: False" in await notices(device)
    await notices(controller)


@cocotb.test(skip=RTL)
async def test_ends(dut):
    """The two ends of ends.py understand each other without the chip, and each rule is broken once."""
    async def run(period=200, report=None, **kw):
        rules = {k: kw.pop(k) for k in ("output", "late", "release") if k in kw}
        async with Chip(dut, TWO) as chip:
            chip.pull("uio0", 1, KEEPER)
            c = ends.Controller(chip.wire("ui3", 0), chip.wire("uio0", 1), Timebase(), ends.soft_tap(tap()), period, **kw)
            device = ends.Device(chip.wire("ui3"), chip.wire("uio0", 2), chip.report, Timebase(), ends.soft_tap(tap()), **rules)
            device.number = 2
            chip.spawn(device.run())
            chip.spawn(device.fights())
            await delay(100)
            await c.activate()
            if report == "ESCAPE":
                await c.escape(2)
            elif report == "CODE":
                await c.escape(6, end=0)
                await c.code(0x0CC)
            else:
                width = 32
                if report == "FIGHT":           # one bit of TDO, 1, and then nTDI, also 1
                    c.packet, width = c.packet_raw, 1
                await c.packet(0)
                assert await c.scan(0, width) == 0x1234_5001 & (1 << width) - 1
            await delay(50)
            if report:
                assert report in {v.rule for v in chip.report.violations}, (report, chip.report.violations)
            else:
                chip.report.clean()

    await run()
    await run(56, high=28)
    await run(report="ESCAPE")
    await run(report="CODE")
    await run(50, report="PERIOD")
    await run(100, high=19, report="HIGH")
    await run(100, high=81, report="LOW")
    await run(window=(7, 20), report="SETUP")
    await run(window=(20, 8), report="HOLD")
    await run(late=True, release=0.9, hand=0.2, report="FIGHT")
