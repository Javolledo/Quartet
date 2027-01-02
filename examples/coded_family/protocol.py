"""One test for each role, with two busy neighbours, the chip off by 100 ppm and the other end off by what its standard
allows. The other ends are in samples.py and here, written from the standards. On the model the wires of the sending
roles are the ones that sigrok_cases.py gives to the decoders. On the RTL (CHIP=rtl CLUSTERS=2) the same tests run with
less data and, for the slow protocols, a slower clock."""
import os

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import with_timeout

import coded_family as lib
import samples as s
from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

RTL = os.getenv("CHIP") == "rtl"
# never stops: every turn an instruction, most of them on the bus of the data memory
NEIGHBOUR = """
loop:   hi OUT
        ldi r2, 200
up:     ld r0, SYS.TIMEL
        djnz r2, up
        lo OUT
        ldi r2, 200
down:   ld r0, SYS.TIMEL
        djnz r2, down
        jmp loop
"""
# uo4: a transmitter that rests low from the first moment. uo5: a neighbour, which gives a recording its length
ROUTES = {"uio0": 0, "uio1": 1, "uio2": 2, "uo5": 3, "uo4": 4}


def chip_for(dut, hz):
    if RTL:             # a slow clock, to be short, under the limits of the receivers: no message here fills its slot, the long way of the program
        lib.pf.FIRST = (0,) * 5
    return Chip(dut, ROUTES, ppm=100, hz=hz, host_hz=min(8_000_000, hz // 8))


class Bench:
    """The chip with its neighbours, wires that somebody can play on, and a record of every edge."""

    def __init__(self, chip, pulls):
        self.chip, self.board, self.pulls = chip, Board(1), pulls
        for pin, level in pulls.items():
            chip.pull(pin, level)
        self.wires = {pin: chip.wire(pin, 0) for pin in pulls}
        self.edges = {pin: [] for pin in pulls}
        for thread, pin in ((2, "uo5"), (3, "uo6")):
            self.board.thread(thread, assemble(NEIGHBOUR, pins={"OUT": pin}))

    async def load(self, make_host):
        await self.chip.load(self.board)
        for pin in self.edges:
            self.chip.spawn(self._record(pin))
        self.side = await self.chip.host(make_host)
        await delay(50_000)

    async def _record(self, pin):
        wire = self.chip.wire(pin)
        self.edges[pin].append((get_sim_time("ns"), wire.read()))
        while True:
            await wire.change()
            self.edges[pin].append((get_sim_time("ns"), wire.read()))

    async def run(self, function):
        return await self.chip.host(lambda _: function(self.side))

    async def take(self, got):
        """What has arrived, added to `got`. The ring of a receiver holds 7 messages: read it as they come."""
        got += await self.run(lambda receiver: receiver.read())

    async def play(self, pin, wave, ppm=0, jitter_ns=0, seed=1, open_source=False):
        base, wire = Timebase(ppm=ppm, jitter_ns=jitter_ns, seed=seed), self.wires[pin]
        for level, us in s.merged(wave):
            if open_source and not level:
                wire.release()
            else:
                wire.drive(level)
            await base.wait(us * 1000)

    def runs(self, pin):
        """[(level, us)] between the edges seen so far."""
        edges = self.edges[pin]
        return [(level, (t1 - t0) / 1000) for (t0, level), (t1, _) in zip(edges, edges[1:])]

    def heard(self, pin, waves, tolerance_us):
        """The wire has exactly these waves, in order, every level of them within the tolerance."""
        seen = self.runs(pin)[1:]                               # without the rest before the first edge
        at = 0
        for number, wave in enumerate(waves):
            steps = s.merged(wave)
            rest = steps[-1][0]
            if steps[0][0] == rest:
                steps = steps[1:]                               # goes on from the pause before
            steps = steps[:-1] if steps[-1][0] == rest else steps
            got = seen[at:at + len(steps)]
            assert len(got) == len(steps), (number, len(got), len(steps))
            for place, ((level, us), (want, length)) in enumerate(zip(got, steps)):
                assert level == want and abs(us - length) <= tolerance_us, (number, place, level, us, want, length)
            at += len(steps) + 1                                # and the pause after it
        assert at >= len(seen), "%d edges too many" % (len(seen) - at)

    async def end(self):
        errors = await self.chip.read(0, isa.sys_address("ERR"), 2)
        assert errors == [0, 0], errors
        self.chip.report.clean()


# -- DSI -------------------------------------------------------------------------------------------------------------
DSI = cocotb.parametrize(rate=[600] if RTL else s.DSI_RATES)


@DSI
async def dsi_controller(dut, rate):
    hz = 2_000_000 if RTL else 60_000_000
    levels = s.DSI_LEVELS[:1] if RTL else s.DSI_LEVELS
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 0})
        port = lib.add_dsi_controller(bench.board, rate=rate, hz=hz)
        await bench.load(lambda link: lib.DsiController(link, port))
        await delay(0 if RTL else 4_000_000)                    # the decoder of sigrok wants 3 ms of rest first
        for level in levels:
            await bench.run(lambda lamp: (lamp.set_level(level), lamp.wait()))
        await delay(3_000_000)
        bench.heard("uio0", [s.dsi(level, 5e5 / rate) for level in levels], 5)
        await bench.end()


@DSI
async def dsi_lamp(dut, rate):
    hz = 2_000_000 if RTL else 60_000_000
    levels = s.DSI_LEVELS[2:3] if RTL else s.DSI_LEVELS
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_dsi_lamp(bench.board, rate=rate, hz=hz)
        await bench.load(lambda link: lib.DsiLamp(link, port))
        got = []
        for number, level in enumerate(levels):                 # a controller 10 % fast or slow
            await bench.play("uio1", s.dsi(level, 5e5 / rate), ppm=(-1) ** number * 100_000, jitter_ns=20_000)
            await bench.take(got)
        bad = 0
        if not RTL:
            half = 5e5 / rate
            await bench.play("uio1", s.dsi(0x42, half)[:11] + [(0, 5_000)])         # cut off
            await bench.play("uio1", [(1, 200), (0, 5_000)])                        # a spike
            wrong = s.dsi(0x42, half)
            wrong[6:8] = [(1, half), (1, half)]                                     # not Manchester
            await bench.play("uio1", wrong)
            await bench.play("uio1", s.dsi(0x42, half))
            levels, bad = [*levels, 0x42], 3
        await delay(3_000_000)
        await bench.take(got)
        refused = await bench.run(lambda lamp: lamp.bad)
        assert got == levels and refused == bad, (got, refused)
        await bench.end()


# -- Qi --------------------------------------------------------------------------------------------------------------
def qi_read(runs):
    """The packets that a charger reads from the runs of a wire: lists of bytes, checksum included."""
    packets, halves = [], ""
    for level, us in runs + [(0, 9_000)]:
        if us < 400:
            halves += str(level)
        elif us < 650:
            halves += str(level) * 2
        elif halves:
            # the run that ends a packet is longer than a bit: the last half before it is the stop bit
            start = next(i for i in range(len(halves) - 1) if halves[i] == halves[i + 1])
            halves += str(level) * ((len(halves) - start) % 2)
            bits = [int(halves[i] != halves[i + 1]) for i in range(start, len(halves), 2)]
            data = []
            for at in range(0, len(bits), 11):
                byte = bits[at:at + 11]
                assert len(byte) == 11 and byte[0] == 0 and byte[10] == 1 and sum(byte[1:10]) % 2, byte
                data.append(sum(bit << i for i, bit in enumerate(byte[1:9])))
            packets.append(data)
            halves = ""
    return packets


@cocotb.test()
async def qi_phone(dut):
    hz = 2_000_000 if RTL else 60_000_000
    packets = s.QI_PACKETS[:1] if RTL else s.QI_PACKETS
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 0})
        port = lib.add_qi_phone(bench.board, hz=hz)
        await bench.load(lambda link: lib.QiPhone(link, port))
        for header, message in packets:
            await bench.run(lambda phone: (phone.send(header, message), phone.wait()))
            await delay(2_000_000)
        runs = bench.runs("uio0")[1:]
        assert all(abs(us - 250) < 2 or abs(us - 500) < 2 or us > 900 for _, us in runs), runs
        got = qi_read(runs)
        assert got == [s.qi_packet(*packet) for packet in packets], got
        await bench.end()


@cocotb.test()
async def qi_phone_even(dut):
    """The modulator is off after every packet. With an even number of bytes there is no edge for it."""
    hz = 2_000_000 if RTL else 60_000_000
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 0})
        port = lib.add_qi_phone(bench.board, hz=hz)
        await bench.load(lambda link: lib.QiPhone(link, port))
        packets = s.QI_EVEN[:1] if RTL else [*s.QI_EVEN, s.QI_PACKETS[0], *s.QI_EVEN]
        for header, message in packets:
            await bench.run(lambda phone: (phone.send(header, message), phone.wait()))
            await delay(2_000_000)
            assert bench.wires["uio0"].read() == 0, "the modulator stays on"
        bench.heard("uio0", [s.qi(s.qi_packet(*packet)) for packet in packets], 2)
        await bench.end()


@cocotb.test()
async def qi_charger(dut):
    hz = 2_000_000 if RTL else 60_000_000
    packets = s.QI_EVEN[:1] if RTL else s.QI_PACKETS + s.QI_EVEN
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_qi_charger(bench.board, hz=hz)
        await bench.load(lambda link: lib.QiCharger(link, port))
        level, got = 0, []

        async def send(data, **kw):
            nonlocal level
            wave = s.qi(data, level=level, **kw)
            await bench.play("uio1", wave, ppm=kw_ppm, jitter_ns=5_000)
            level = wave[-1][0]
            await bench.take(got)
        for number, packet in enumerate(packets):               # 2 kbit/s, 4 % fast or slow
            kw_ppm = (-1) ** number * 40_000
            await send(s.qi_packet(*packet))
        bad = 0
        if not RTL:
            await send(s.qi_packet(1, b"\x80", checksum=0))
            await send(s.qi_packet(1, b"\x80"), parity_wrong=1)
            await send(s.qi_packet(1, b"\x80\x81"))                                 # longer than its header says
            await send(s.qi_packet(*packets[0]), preamble=25)
            await send(s.qi_packet(*packets[0]), off=500)                           # the modulator goes off late
            packets, bad = [*packets, packets[0], packets[0]], 3
        refused = await bench.run(lambda charger: charger.bad)
        assert got == [lib.QiPacket(*packet) for packet in packets] and refused == bad, (got, refused)
        await bench.end()


@cocotb.test(skip=RTL)
async def qi_charger_noise(dut):
    """What a demodulator gives before a packet: a level of 740 us, and two equal halves. Four ones have to be in front
    of the start bit, not three."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_qi_charger(bench.board)
        await bench.load(lambda link: lib.QiCharger(link, port))
        packet, got, refused = s.QI_PACKETS[1], [], []
        data = s.qi_packet(*packet)
        broken = s.qi(data, level=1)
        broken[60:61] = [(broken[60][0], 700)]                                      # a level longer than a bit, inside
        for wave in ([(1, 740)] + s.qi(data, level=1), [(1, 250), (0, 250), (1, 500)] + s.qi(data, level=1),
                     [(1, 500), (0, 300), (1, 400)] + s.qi(data, level=1), s.qi(data, preamble=4),
                     s.qi(data, preamble=3), broken):
            await bench.play("uio1", wave + [(0, 3_000)])
            await bench.take(got)
            refused.append(await bench.run(lambda charger: charger.bad))
        assert got == [lib.QiPacket(*packet)] * 4, got
        assert refused[:4] == [0] * 4 and 0 < refused[4] < refused[5], refused
        await bench.end()


# -- SAE J1850 VPW ---------------------------------------------------------------------------------------------------
def vpw_read(runs):
    """The frames, with their CRC, in the runs of a bus, with the windows of the standard."""
    frames, bits = [], None
    for level, us in runs + [(0, 9_000)]:
        if level and 163 <= us < 240:
            bits = ""
        elif bits is None:
            continue
        elif not level and us >= 163:
            assert len(bits) % 8 == 0, bits
            frames.append(bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)))
            bits = None
        else:
            assert 34 <= us < 163, (level, us)
            bits += str(int((us >= 96) != level))
    return frames


@cocotb.test()
async def j1850_node(dut):
    """Sends, receives, and loses an arbitration: then sends again."""
    hz = 10_000_000 if RTL else 60_000_000
    mine, theirs = s.J1850_FRAMES[:1] if RTL else s.J1850_FRAMES[:2], s.J1850_FRAMES[2:3] if RTL else s.J1850_FRAMES[2:]
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 0})
        port = lib.add_j1850(bench.board, hz=hz)
        await bench.load(lambda link: lib.J1850(link, port))
        for frame in mine:
            assert await bench.run(lambda node: node.send(frame)) == 0
        await delay(400_000)
        for number, frame in enumerate(theirs):                 # another node, its clock 2 % off
            await bench.play("uio0", s.vpw_symbols(frame) + [(0, 400)], ppm=(-1) ** number * 20_000,
                             open_source=True)
        bench.wires["uio0"].release()

        async def other():
            wire = bench.chip.wire("uio0")
            await wire.rising()                                 # both start at once
            await delay(2_000)
            await bench.play("uio0", s.vpw_symbols(s.J1850_WINNER) + [(0, 50)], ppm=10_000, open_source=True)
            bench.wires["uio0"].release()

        task = cocotb.start_soon(other())
        lost = await bench.run(lambda node: node.send(mine[0]))
        await task
        await delay(600_000)
        assert lost == 1, lost
        order = [*mine, *theirs, s.J1850_WINNER, mine[0]]
        wire = vpw_read(bench.runs("uio0"))
        assert wire == [frame + bytes((s.crc_j1850(frame),)) for frame in order], wire
        got, refused = await bench.run(lambda node: (node.read(), node.bad))
        assert got == order and refused == 0, (got, refused)
        await bench.end()


@cocotb.test(skip=RTL)
async def j1850_refuses(dut):
    """A wrong CRC, a frame cut inside a byte and a wrong start of frame are counted, not delivered."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 0})
        port = lib.add_j1850(bench.board)
        await bench.load(lambda link: lib.J1850(link, port))
        frame = s.J1850_FRAMES[2]
        for wave in (s.vpw_symbols(frame, crc=0), s.vpw_symbols(frame)[:12], s.vpw_symbols(frame, sof=100),
                     s.vpw_symbols(frame)):
            await bench.play("uio0", wave + [(0, 400)], open_source=True)
        bench.wires["uio0"].release()
        got, refused = await bench.run(lambda node: (node.read(), node.bad))
        assert got == [frame] and refused == 3, (got, refused)
        for data in (s.J1850_LONGEST, s.J1850_LONGEST + b"\0"):             # a good CRC, and 12 and 13 bytes with it
            await bench.play("uio0", s.vpw_symbols(data) + [(0, 400)], open_source=True)
        bench.wires["uio0"].release()
        got, refused = await bench.run(lambda node: (node.read(), node.bad))
        assert got == [s.J1850_LONGEST] and refused == 4, (got, refused)
        await bench.end()


# -- T55xx -----------------------------------------------------------------------------------------------------------
@cocotb.test()
async def t55xx_writer(dut):
    hz = 5_000_000 if RTL else 60_000_000
    writes = s.T55_WRITES[:1] if RTL else s.T55_WRITES
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 0, "uio2": 0})
        port = lib.add_t55xx_writer(bench.board, hz=hz)
        await bench.load(lambda link: lib.T55xxWriter(link, port))
        await delay(1_500_000)
        for page, block, data, lock, password in writes:
            await bench.run(lambda w: (w.write(block, data, page=page, lock=lock, password=password), w.wait()))
        if not RTL:
            await bench.run(lambda w: (w.reset(), w.wait()))
        await delay(2_000_000)
        # the field of the coil: every pause longer than a period of the field is a gap
        on, gaps, since, last = [], [], None, None
        for t, level in bench.edges["uio2"][1:]:
            if last is not None and t - last > 12_000:
                on.append((last - since) / 8_000)
                gaps.append((t - last) / 8_000)
                since = t
            since, last = t if since is None else since, t
        commands = [s.t55_bits(*write) for write in writes] + ([] if RTL else ["00"])
        bits, frames = "", []
        for number, (field, gap) in enumerate(zip(on, gaps)):
            if 16 <= field <= 31 or 48 <= field <= 63:
                bits += "1" if field > 40 else "0"
                assert 8 <= gap <= 20, (number, gap)            # write gap
            else:
                # start gap. A tag needs up to 6 ms from the last gap on to write its memory: 750 periods
                assert field > (750 if number else 64) and 8 <= gap <= 50, (number, field, gap)
                frames.append(bits)
                bits = ""
        assert frames[1:] + [bits] == commands, (frames, bits)
        await bench.end()


def t55_carrier(field, khz=125.0):
    """The wave of the coil, as a logic signal, for [(on, us)]."""
    half = 500 / khz
    wave = []
    for on, us in field:
        wave += [(1, half), (0, half)] * round(us / (2 * half) * khz / 125) if on else [(0, us)]
    return wave


@cocotb.test()
async def t55xx_tag(dut):
    hz = 3_000_000 if RTL else 60_000_000
    writes = s.T55_WRITES[:1] if RTL else s.T55_WRITES
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_t55xx_tag(bench.board, hz=hz)
        await bench.load(lambda link: lib.T55xxTag(link, port))
        got = []
        for number, write in enumerate(writes):                 # the ends of each time, and the field 2 % off
            zero, one, gap = [(24, 56, 15), (18, 50, 9), (30, 62, 19), (24, 56, 10)][number % 4]
            field = s.t55_field(s.t55_bits(*write), zero, one, gap)
            await bench.play("uio1", t55_carrier(field), ppm=(-1) ** number * 20_000)
        want = [lib.T55Command(*write) for write in writes]
        bad = 0
        if not RTL:
            await bench.play("uio1", t55_carrier(s.t55_field("00")))
            await bench.play("uio1", t55_carrier(s.t55_field("10" + "1" * 20)))             # cut off
            await bench.play("uio1", t55_carrier(s.t55_field(s.t55_bits(*writes[0]), one=40)))
            want, bad = [*want, lib.T55Command(0, None, None, 0, None)], 2
        await delay(1_000_000)
        await bench.take(got)
        refused = await bench.run(lambda tag: tag.bad)
        assert got == want and refused == bad, (got, refused)
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(off=[-20_000, 20_000])
async def t55xx_tag_ends(dut, off):
    """Both ends of every time of the data sheet, with the field 2 % fast or slow."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_t55xx_tag(bench.board)
        await bench.load(lambda link: lib.T55xxTag(link, port))
        got, write = [], s.T55_WRITES[1]
        for zero, one, gap, start in ((16, 48, 8, 8), (32, 64, 20, 50), (16, 48, 20, 50), (32, 64, 8, 8)):
            await bench.play("uio1", t55_carrier(s.t55_field(s.t55_bits(*write), zero, one, gap, start)), ppm=off)
            await bench.take(got)
        assert got == [lib.T55Command(*write)] * 4, got
        await bench.end()


# -- SWIM ------------------------------------------------------------------------------------------------------------
SWIM_FASTER = 20


class SwimEnd:
    """What both models do with the wire. clock: ns of the SWIM clock, 125 at 8 MHz."""

    def __init__(self, bench, pin, clock=125.0):
        self.wire, self.out, self.report = bench.chip.wire(pin), bench.wires[pin], bench.chip.report
        self.clock = clock
        self.rose = 0

    async def low(self, check=True):
        """Waits for the next low and returns its length in SWIM clocks."""
        await self.wire.falling()
        fell = get_sim_time("ns")
        await self.wire.rising()
        self.rose = get_sim_time("ns")
        return (self.rose - fell) / self.clock

    async def pulse(self, ns):
        self.out.drive(0)
        await delay(round(ns))
        self.out.release()

    async def bit(self, one):
        await self.pulse((2 if one else 20) * self.clock)
        await delay(round((20 if one else 2) * self.clock))

    async def send(self, value, header, wrong=0):
        """A byte, with its header and parity. wrong: these bits turn over on the way."""
        seen = value ^ wrong
        for place in [header] + [seen >> i & 1 for i in range(7, -1, -1)] + [bin(value).count("1") % 2]:
            await self.bit(place)

    async def receive(self):
        """One bit of the other end, and its low time within what UM0470 gives it (table 3)."""
        clocks = await self.low()
        ns = clocks * self.clock
        one = clocks <= 8
        if not (150 <= ns <= 270 if one else 1_600 <= ns <= 2_400):
            self.report.add("SWIM-LOW", "a %d low for %d ns" % (one, ns))
        return int(one)


async def stm8(end, memory, log, faults, faster=SWIM_FASTER if RTL else 1):
    """The target: synchronization frame after the entry sequence, then SRST, ROTF and WOTF. faults: how many of the
    next bytes that are written it does not acknowledge (nack), and how many that are read have a wrong bit."""
    rises = []
    await end.wire.falling()
    while len(rises) < 9:                                       # from rise to rise: four of 1 ms, four of 0.5 ms
        await end.wire.rising()
        rises.append(get_sim_time("ns"))
        periods = [b - a for a, b in zip(rises, rises[1:])]
    ms = 1e6 / faster
    assert all(abs(p - ms) < 0.1 * ms for p in periods[:4]) and all(abs(p - ms / 2) < 0.05 * ms for p in periods[4:])
    await delay(20_000)
    await end.pulse(128 * end.clock)
    while True:
        clocks = await end.low()
        if clocks > 64:                                         # communication reset
            await delay(2_000)
            await end.pulse(128 * end.clock)
            continue
        assert clocks >= 9, "the header of the host is a 0"
        bits = [await end.receive() for _ in range(4)]
        command = bits[0] << 2 | bits[1] << 1 | bits[2]
        await delay(3_000)
        await end.bit(sum(bits) % 2 == 0)
        log.append(command)
        if command == 0:
            continue

        async def byte(fault=None):
            while True:
                assert await end.receive() == 0
                bits = [await end.receive() for _ in range(9)]
                await delay(3_000)
                good = sum(bits) % 2 == 0 and not faults.get(fault)
                await end.bit(good)
                if good:
                    return sum(bit << (7 - i) for i, bit in enumerate(bits[:8]))
                faults[fault] -= 1
        count = await byte()
        address = await byte() << 16 | await byte() << 8 | await byte()
        for at in range(address, address + count):
            if command == 2:
                memory[at] = await byte("nack")
            else:
                good = False
                while not good:                             # not acknowledged: the same byte again (3.5.2)
                    good = not faults.get("corrupt")
                    await delay(4_000)
                    await end.send(memory.get(at, 0), 1, 0 if good else 0x10)
                    assert await end.receive() == good, "acknowledge of the host"
                    faults["corrupt"] = faults.get("corrupt", 0) - (not good)


@cocotb.test()
async def swim_programmer(dut):
    data = s.SWIM_DATA[:1] if RTL else s.SWIM_DATA
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_swim(bench.board)
        await bench.load(lambda link: lib.Swim(link, port))
        if RTL:                                                 # the entry sequence takes 6 ms: 20 times faster
            await chip.write(0, isa.data_address(0, 15), 30_000 // SWIM_FASTER)
        memory, log = {}, []
        cocotb.start_soon(stm8(SwimEnd(bench, "uio0", 125 * 1.04), memory, log, {}))         # HSI 4 % slow
        sync = await bench.run(lambda swim: swim.enter())
        assert abs(sync - 16.6) < 0.4, sync

        def use(swim):
            swim.system_reset()
            swim.write(s.SWIM_ADDRESS, data)
            return swim.read(s.SWIM_ADDRESS, len(data)), swim.communication_reset()
        got, sync = await bench.run(use)
        assert got == data and log == [0, 2, 1] and abs(sync - 16.6) < 0.4, (got.hex(), log, sync)
        if not RTL:
            def long(swim):
                swim.write(0x0050C0, s.SWIM_LONG)
                return swim.read(0x0050C0, len(s.SWIM_LONG))
            assert await bench.run(long) == s.SWIM_LONG
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(fault=["nack", "corrupt"])
async def swim_programmer_repeats(dut, fault):
    """A byte that the device does not acknowledge goes again, and one that comes with a wrong parity is not
    acknowledged and comes again (UM0470, 3.4, 3.5). Not for ever."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_swim(bench.board)
        await bench.load(lambda link: lib.Swim(link, port))
        await chip.write(0, isa.data_address(0, 15), 30_000 // SWIM_FASTER)
        await chip.write(0, isa.data_address(0, 18), 5)
        memory, faults = {}, {"nack": 2, "corrupt": 3}

        cocotb.start_soon(stm8(SwimEnd(bench, "uio0"), memory, [], faults, SWIM_FASTER))

        def use(swim):
            swim.enter()
            swim.write(s.SWIM_ADDRESS, s.SWIM_DATA)
            return swim.read(s.SWIM_ADDRESS, len(s.SWIM_DATA))
        got = await bench.run(use)
        assert got == s.SWIM_DATA and not any(faults.values()), (got.hex(), faults)

        def refusal(swim):
            try:
                swim.write(s.SWIM_ADDRESS, b"a") if fault == "nack" else swim.read(s.SWIM_ADDRESS, 1)
            except lib.SwimError as error:
                return str(error)
        faults[fault] = 100
        assert await bench.run(refusal) == {"nack": "not acknowledged", "corrupt": "parity"}[fault]
        assert faults[fault] in (94, 95), faults
        await bench.end()


@cocotb.test(skip=RTL)
async def swim_refused(dut):
    """The programmer says so when nobody answers, and when the device does not acknowledge."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_swim(bench.board)
        await bench.load(lambda link: lib.Swim(link, port))
        await chip.write(0, isa.data_address(0, 18), 1)         # no frame twice
        end = SwimEnd(bench, "uio0", 125)

        def refusal(swim):
            try:
                swim.system_reset()
            except lib.SwimError as error:
                return str(error)
        assert await bench.run(refusal) == "no answer"

        async def nack():
            for _ in range(5):                                  # header, command, parity
                await end.receive()
            await delay(3_000)
            await end.bit(0)
        task = cocotb.start_soon(nack())
        assert await bench.run(refusal) == "not acknowledged"
        await task
        await bench.end()


@cocotb.test()
async def swim_device(dut):
    data = s.SWIM_DATA[:1] if RTL else s.SWIM_DATA
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_swim_device(bench.board)
        await bench.load(lambda link: lib.SwimDevice(link, port))
        end = SwimEnd(bench, "uio0", 125 * 0.96)                # a programmer 4 % fast

        async def synchronized():
            clocks = await end.low()
            assert 120 < clocks < 136, clocks

        async def frame(value, bits):
            """Header 0, the bits, parity; returns the acknowledge of the chip."""
            await delay(3_000)
            for bit in [0] + [value >> i & 1 for i in range(bits - 1, -1, -1)] + [bin(value).count("1") % 2]:
                await end.bit(bit)
            return await with_timeout(end.receive(), 100, "us")

        async def byte_from_chip():
            assert await with_timeout(end.receive(), 100, "us") == 1
            bits = [await end.receive() for _ in range(9)]
            assert sum(bits) % 2 == 0, bits
            await delay(3_000)
            await end.bit(1)
            return sum(bit << (7 - i) for i, bit in enumerate(bits[:8]))

        async def command(code, count, address):
            for value, bits in [(code, 3), (count, 8), *((b, 8) for b in address.to_bytes(3, "big"))]:
                assert await frame(value, bits) == 1

        faster = SWIM_FASTER if RTL else 1                      # the device takes an entry sequence of any speed
        await end.pulse(40_000)                                 # the activation, as UM0470 draws it
        for half in [500_000] * 4 + [250_000] * 4:
            await delay(half // faster)
            await end.pulse(half // faster)
        await synchronized()
        await delay(5_000)
        assert await frame(0, 3) == 1                           # SRST
        await command(2, len(data), s.SWIM_ADDRESS)
        for value in data:
            assert await frame(value, 8) == 1
        await command(1, len(data), s.SWIM_ADDRESS)
        got = bytes([await byte_from_chip() for _ in data])
        assert got == data, got.hex()
        if not RTL:
            await end.pulse(128 * end.clock)                    # communication reset
            await synchronized()
            await delay(5_000)                                  # a command with a wrong parity: not acknowledged
            for bit in (0, 0, 0, 1, 0):
                await end.bit(bit)
            assert await with_timeout(end.receive(), 100, "us") == 0
        stored = await bench.run(lambda device: device.dump(len(data), s.SWIM_ADDRESS))
        assert stored == data, stored.hex()
        await bench.end()


@cocotb.test(skip=RTL)
async def swim_device_errors(dut):
    """Wrong parities, a byte that the programmer wants again, and resets of more than 64 clocks at any moment, also
    while the device talks (UM0470, 3.4 to 3.6)."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_swim_device(bench.board)
        await bench.load(lambda link: lib.SwimDevice(link, port))
        await bench.run(lambda device: device.load(b"\xa5\x00\x3c", 0x10))
        end = SwimEnd(bench, "uio0")

        async def synchronized():
            assert 126 < await with_timeout(end.low(), 50, "us") < 130
            await delay(5_000)

        async def frame(value, bits, wrong=0, header_ns=2_500):
            await end.pulse(header_ns)
            await delay(250)
            for bit in [value >> i & 1 for i in range(bits - 1, -1, -1)] + [bin(value ^ wrong).count("1") % 2]:
                await end.bit(bit)
            acknowledge = await with_timeout(end.receive(), 100, "us")
            await delay(3_000)
            return acknowledge

        async def command(code, count, address):
            for value, bits in [(code, 3), (count, 8), (0, 8), (0, 8), (address, 8)]:
                assert await frame(value, bits) == 1

        async def byte_from_chip(acknowledge):
            bits = [await with_timeout(end.receive(), 100, "us") for _ in range(10)]
            assert bits[0] == 1 and sum(bits) % 2, bits
            await delay(3_000)
            await end.bit(acknowledge)
            return int("".join(map(str, bits[1:9])), 2)

        await end.pulse(16_000)
        for half in [500_000 // SWIM_FASTER] * 4 + [250_000 // SWIM_FASTER] * 4:
            await delay(half)
            await end.pulse(half)
        await synchronized()
        assert await frame(2, 3, wrong=1) == 0                  # a command, a count and a byte with a wrong parity
        assert await frame(2, 3) == 1
        assert await frame(1, 8, wrong=1) == 0
        for value in (1, 0, 0, 0x11):
            assert await frame(value, 8) == 1
        assert await frame(0x77, 8, wrong=4) == 0
        assert await frame(0x77, 8) == 1
        await command(1, 3, 0x10)
        got = [await byte_from_chip(acknowledge) for acknowledge in (0, 0, 1, 0, 1, 1)]
        assert got == [0xA5] * 3 + [0x77] * 2 + [0x3C], got
        await delay(5_000)
        assert await frame(0, 3, header_ns=64 * 125) == 1       # 64 clocks are a long 0, more are a reset
        for clocks in (67, 128, 400):
            await end.pulse(clocks * 125)
            await synchronized()
            await command(1, 1, 0x12)
            assert await byte_from_chip(1) == 0x3C
            await delay(5_000)
        for bits in range(10):                                  # the reset falls on each bit of a byte of zeros
            await command(1, 1, 0x20)
            for _ in range(bits + 1):
                await with_timeout(end.receive(), 100, "us")
            await end.pulse(128 * 125)
            await synchronized()
        await bench.end()


@cocotb.test(skip=RTL)
@cocotb.parametrize(slow=[0, 1, 4 / 3, 3, 0.5], before=[50, 700])
async def swim_entry(dut, slow, before):
    """The device looks at the ratio of the two frequencies (UM0470, 3.2): a programmer may be slow, as an ST-Link with
    its 750 Hz and 1.5 kHz (4/3), or fast. 0: another ratio, too few pulses or one of another length is no entry."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_swim_device(bench.board)
        await bench.load(lambda link: lib.SwimDevice(link, port))
        end = SwimEnd(bench, "uio0", 125)

        async def entry(halves, activation=16):
            """True if the synchronization frame comes."""
            await end.pulse(activation * 1000)
            for half in halves:
                await delay(half * 1000)
                await end.pulse(half * 1000)
            falls = cocotb.start_soon(end.low())
            await delay(100_000)
            if not falls.done():
                falls.cancel()
                return False
            assert 120 < falls.result() < 136, falls.result()
            return True
        for halves in ([500] * 8, [500] * 4 + [333] * 4, [500] * 4 + [170] * 4, [500] * 3 + [250] * 4,
                       [500] * 4 + [250] * 3, [500, 500, 600, 500] + [250] * 4,
                       [250] * 4 + [500] * 4) if not slow else ():
            assert not await entry(halves), halves
            await delay(3_000_000)
        slow = slow or 1
        await end.pulse(300_000)                                # noise, so that the time before the activation ...
        await delay(before * 1000)                              # ... can look like a period of 1 ms
        # the low of the recorded ST-Link
        assert await entry([500 * slow] * 4 + [250 * slow] * 4, 300 if before == 700 else 1_317)
        await bench.end()


# -- SDQ -------------------------------------------------------------------------------------------------------------
async def bq_battery(bench, pin, log, faults):
    """A battery with the times at the slow end of the data sheet. faults: for each command, the place of the byte of
    its answer that has a wrong bit."""
    wire, out = bench.chip.wire(pin), bench.wires[pin]
    bits, answer = None, []
    while True:
        await wire.falling()
        fell = get_sim_time("ns")
        if bits is not None and len(bits) >= 32:                # the host reads
            place = len(bits) - 32
            if place < 8 * len(answer) and not answer[place // 8] >> (place % 8) & 1:
                out.drive(0)
                await delay(45_000)
                out.release()
                if (get_sim_time("ns") - fell) > 100_000:
                    bits = None
            else:
                await delay(20_000)
            bits.append(1)
            if wire.read():
                continue
        await wire.rising()
        low = get_sim_time("ns") - fell
        if low >= 480_000:
            await delay(60_000)
            out.drive(0)
            await delay(120_000)
            out.release()
            await wire.wait_level(1, timeout_ns=10_000)
            bits = []
        elif bits is not None and len(bits) < 32:
            bits.append(int(low < 30_000))
            if not (1_000 <= low <= 13_000 or 60_000 <= low <= 120_000):
                bench.chip.report.add("SDQ-LOW", "%d ns" % low)
            if len(bits) == 32:
                command = [sum(bit << i for i, bit in enumerate(bits[at:at + 8])) for at in range(0, 32, 8)]
                log.append(bytes(command))
                answer = s.sdq_answer(command[2], len(s.SDQ_MEMORY) - command[2])
                if faults:
                    answer[faults.pop(0)] ^= 0x08


@cocotb.test()
async def sdq_host(dut):
    hz = 6_000_000 if RTL else 60_000_000
    reads = [(0, 2)] if RTL else s.SDQ_READS
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 1})
        lib.add_sdq_host(bench.board, hz=hz)
        await bench.load(lambda link: lib.SdqHost(link, hz=hz))
        log = []
        cocotb.start_soon(bq_battery(bench, "uio0", log, []))
        for address, count in reads:
            got = await bench.run(lambda host: host.read_memory(address, count))
            assert got == s.SDQ_MEMORY[address:address + count], got.hex()
        assert log == [bytes((0xCC, 0xF0, address, 0)) for address, _ in reads], log
        await bench.end()


@cocotb.test(skip=RTL)
async def sdq_host_crc(dut):
    """A wrong CRC of the command, or of data that reach the end of the memory: everything again, three times."""
    async with chip_for(dut, 60_000_000) as chip:
        bench = Bench(chip, {"uio0": 1})
        lib.add_sdq_host(bench.board)
        await bench.load(lambda link: lib.SdqHost(link))

        def read(host):
            try:
                return host.read_memory(0x7C, 4)
            except lib.onewire.CrcError:
                return "CRC"
        log, faults = [], [0, 3]
        cocotb.start_soon(bq_battery(bench, "uio0", log, faults))
        for planted, want, commands in (([0, 3], s.SDQ_MEMORY[0x7C:], 3), ([5, 5, 5], "CRC", 6)):
            faults[:] = planted
            got = await bench.run(read)
            assert got == want and len(log) == commands, (got, log)
        await bench.end()


@cocotb.test()
async def sdq_battery(dut):
    hz = 6_000_000 if RTL else 60_000_000
    reads = [(0, 2)] if RTL else s.SDQ_READS
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 1})
        port = lib.add_sdq_battery(bench.board, hz=hz)
        await bench.load(lambda link: lib.SdqBattery(link, port))
        await bench.run(lambda battery: battery.load(s.SDQ_MEMORY))
        wire, out = bench.chip.wire("uio0"), bench.wires["uio0"]

        async def slot(low_us, sample_us=None, slot_us=70):
            out.drive(0)
            start = get_sim_time("ns")
            await delay(low_us * 1000)
            out.release()
            value = None
            if sample_us:
                await delay((sample_us - low_us) * 1000)
                value = wire.read()
            await delay(round(slot_us * 1000 - (get_sim_time("ns") - start)))
            return value

        async def reset():
            out.drive(0)
            await delay(500_000)
            out.release()
            await delay(70_000)
            assert wire.read() == 0, "no presence pulse"
            await delay(430_000)
            assert wire.read() == 1

        for number, (address, count) in enumerate(reads):       # the two ends of the times of a host
            one, zero, sample, period = [(2, 119, 15, 120), (13, 60, 14, 61)][number % 2]
            await reset()
            for byte in (0xCC, 0xF0, address, 0):
                for place in range(8):
                    await slot(one if byte >> place & 1 else zero, slot_us=period)
            want = bytes(s.sdq_answer(address, count))
            got = bytearray(len(want))
            for place in range(8 * len(want)):
                got[place // 8] |= await slot(5 if one == 2 else one, sample, period) << (place % 8)
            assert bytes(got) == want, (got.hex(), want.hex())
        asked = await bench.run(lambda battery: battery.asked())
        assert asked == (len(reads), bytes((0xCC, 0xF0, reads[-1][0], 0))), asked
        for command in () if RTL else s.SDQ_REFUSED:            # no answer: the two bytes behind them are ones
            await reset()
            for place in range(32):
                await slot(5 if command[place // 8] >> (place % 8) & 1 else 65)
            assert all([await slot(5, 15) for _ in range(16)]), command
        await bench.end()


# -- garage doors ----------------------------------------------------------------------------------------------------
@cocotb.parametrize(code=["ev1527"] if RTL else ["ev1527", "pt2262"])
async def garage_remote(dut, code):
    hz = 1_000_000 if RTL else 60_000_000
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uo4": 0})
        port = lib.add_garage_remote(bench.board, "uo4", hz=hz)
        await bench.load(lambda link: lib.GarageRemote(link, port))
        times = 1 if RTL else 2
        if code == "ev1527":
            keys = s.EV1527[:1] if RTL else s.EV1527
            for key in keys:
                await bench.run(lambda remote: (remote.press(*key, times=times), remote.wait()))
            frames = [s.rc_frame(s.ev1527_bits(*key), first=True) for key in keys for _ in range(times)]
        else:
            await bench.run(lambda remote: (remote.press_pt2262(s.PT2262, times=times), remote.wait()))
            frames = [s.rc_frame(s.pt2262_bits(s.PT2262))] * times
        await delay(4_000_000)                                  # the decoder wants 3 ms of rest behind the last one
        bench.heard("uo4", frames, 5)
        await bench.end()


@cocotb.test()
async def garage_receiver(dut):
    hz = 1_000_000 if RTL else 60_000_000
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_garage_receiver(bench.board, hz=hz)
        await bench.load(lambda link: lib.GarageReceiver(link, port))
        keys, got = s.EV1527[:1] if RTL else s.EV1527, []
        for number, key in enumerate(keys):                     # a remote 25 % fast or slow
            wave = s.rc_frame(s.ev1527_bits(*key), 350 * (1.25 if number else 0.75), first=True)
            await bench.play("uio1", wave + [(0, 12_000)], jitter_ns=20_000)        # one frame, nothing behind it
        bad = 0
        if not RTL:
            await bench.play("uio1", s.rc_frame(s.pt2262_bits(s.PT2262)))
            await bench.play("uio1", s.rc_frame(s.ev1527_bits(*keys[0])[:20]))      # too short
            await bench.play("uio1", [(1, 5_000), (0, 5_000)])
            await bench.take(got)
            await bench.play("uio1", s.rc_frame(s.pt2262_bits(s.PT2262)[1:]))       # its first bit is lost: 23, a pulse
            cut = s.rc_frame(s.ev1527_bits(*keys[1])[:22], first=True)
            await bench.play("uio1", cut + [(0, 12_000)])
            held = s.rc_frame(s.ev1527_bits(*keys[1]), first=True) * 2              # two frames of a key that is held
            await bench.play("uio1", held + [(0, 12_000)])
            bad = 4
        await delay(3_000_000)
        await bench.take(got)
        refused = await bench.run(lambda receiver: receiver.bad)
        want = [tuple(key) for key in keys]
        assert [(code.address, code.buttons) for code in got[:len(keys)]] == want and refused == bad, (got, refused)
        assert RTL or got[2].trits == s.PT2262 and [tuple(code[:2]) for code in got[3:]] == [keys[1]] * 2, got
        await bench.end()


@cocotb.test(skip=RTL)
async def receiver_limits(dut):
    """The fastest settings with which the programs are in time, and one a little faster: refused."""
    def taken(add, **settings):
        try:
            add(Board(), **settings)
        except ValueError:
            return False
        return True
    for add, name, good, bad in ((lib.add_dsi_lamp, "rate", 32_000, 33_000), (lib.add_garage_receiver, "unit_us", 17.9, 17.8),
                                 (lib.add_swim_device, "hz", 60_000_000, 53_000_000),
                                 (lib.add_pjdl_receiver, "hz", 6_000_000, 5_900_000)):
        assert taken(add, **{name: good}) and not taken(add, **{name: bad}), name
    # low: no bits, and then the time high can be short. high: a bit, and the time low has to be longer. Then two limits that are too near
    for low, high, good in ((9, (5.1, 12, 13), True), (9, (4.9, 12, 13), False), (8.8, (5.1, 12, 13), False), (9, (5.1, 12, 12.5), False)):
        assert good == taken(lib.pf.add_length_receiver, pin="uio1", low=[(low, 20, "")], end=50,
                             high=[(high[0], high[1], "0"), (high[2], 20, "1")]), (low, high)


# -- PJDL ------------------------------------------------------------------------------------------------------------
def pjdl_read(runs, bit=44, pad=110):
    """Frames from the runs of a wire: a byte after each pad, sampled in the middle of its bits."""
    times, t = [], 0.0
    for level, us in runs + [(0, 2_000)]:
        times.append((t, t + us, level))
        t += us

    def level_at(when):
        return next((level for start, end, level in times if start <= when < end), 0)
    frames, frame, pads, t = [], [], 0, 0.0
    while t < times[-1][1]:
        if not level_at(t):
            t += 1
            if frame and not any(level_at(t + ahead) for ahead in range(0, 200, 10)):
                frames.append(bytes(frame))
                frame, pads = [], 0
            continue
        fall = next(end for start, end, _ in times if start <= t < end)
        assert fall - t >= pad - 6, ("pad", fall - t)
        assert not level_at(fall + bit / 2)
        pads += 1
        if pads > 3:
            frame.append(sum(level_at(fall + bit * (1.5 + i)) << i for i in range(8)))
        t = fall + bit * (1 if pads <= 3 else 9)
    return frames


PJDL = cocotb.parametrize(mode=[1] if RTL else list(s.PJDL_MODES))


@PJDL
async def pjdl_sender(dut, mode):
    hz = 30_000_000 if RTL else 60_000_000
    bit, pad = s.PJDL_MODES[mode]
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio0": 0})
        port = lib.add_pjdl_sender(bench.board, mode=mode, hz=hz)
        await bench.load(lambda link: lib.PjdlSender(link, port))
        frames = [s.PJDL_FRAMES[0][:2]] if RTL else s.PJDL_FRAMES
        for frame in frames:
            await bench.run(lambda sender: (sender.send(frame), sender.wait()))
        await delay(2_000_000)
        bench.heard("uio0", [s.pjdl(frame, bit, pad) for frame in frames], 0.1)
        assert pjdl_read(bench.runs("uio0")[1:], bit, pad) == frames
        await bench.end()


@PJDL
async def pjdl_around(dut, mode):
    """What PJDL puts around a frame: a preamble of up to 100 pads before it, and behind it the short highs of a sender
    that waits and the response: a pad and a byte 6, which is not of the frame."""
    hz = 30_000_000 if RTL else 60_000_000
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_pjdl_receiver(bench.board, mode=mode, hz=hz)
        await bench.load(lambda link: lib.PjdlReceiver(link, port))
        bit, pad = s.PJDL_MODES[mode]
        answer = [(1, pad), (0, 2 * bit), (1, 2 * bit), (0, 5 * bit)]
        frame, got, want = bytes.fromhex("2c80"), [], []
        for late, preamble in ((0, 300),) if RTL else ((0, 0), (0, 300), (s.PJDL_TOLERANCE[mode][1], 100 * pad)):
            wave = s.pjdl(frame, bit + late / 9, pad, preamble)[:-1]
            busy = [(1, bit / 4 + (10 if late else 0)), (0, 2 * s.PJDL_LATENCY[mode])] * 4
            await bench.play("uio1", wave + busy + answer + [(0, 1_000)])
            want.append(frame)
            got += await bench.run(lambda receiver: receiver.read())
        refused = await bench.run(lambda receiver: receiver.bad)
        assert got == want and refused == 0, (got, refused)
        await bench.end()


@PJDL
async def pjdl_receiver(dut, mode):
    hz = 30_000_000 if RTL else 60_000_000
    async with chip_for(dut, hz) as chip:
        bench = Bench(chip, {"uio1": 0})
        port = lib.add_pjdl_receiver(bench.board, mode=mode, hz=hz)
        await bench.load(lambda link: lib.PjdlReceiver(link, port))
        frames = [s.PJDL_FRAMES[1][:2]] if RTL else s.PJDL_FRAMES
        bit, pad = s.PJDL_MODES[mode]
        down, up = s.PJDL_TOLERANCE[mode]                       # us of a pad, and of the nine bits behind it
        times = [(bit, pad), (bit + up / 9, pad + up), (bit - down / 9, pad - down)]
        for frame, (a_bit, a_pad) in zip(frames, times):
            await bench.play("uio1", s.pjdl(frame, a_bit, a_pad), jitter_ns=500)
        if not RTL:
            ones = bytes.fromhex("80ff01c0")                    # bytes that end with a 1: a pad goes on from it
            for a_bit, a_pad in times:
                await bench.play("uio1", s.pjdl(ones, a_bit, a_pad), jitter_ns=500)
            frames = [*frames, *[ones] * 3]
        bad = 0
        if not RTL:
            wrong = s.pjdl(frames[0], bit, pad)
            at = next(i for i in range(8, len(wrong)) if wrong[i] == (1, pad))
            wrong[at + 1] = (1, bit)                            # the low bit of a pad is high
            await bench.play("uio1", wrong)
            await bench.play("uio1", [(1, 20), (0, 1_000)])     # a spike
            await bench.play("uio1", s.pjdl(frames[0], bit, pad)[:5] + [(0, 1_000)])            # only the start
            await bench.play("uio1", s.pjdl(frames[0], bit, pad))
            frames, bad = [*frames, frames[0]], 2
        got, refused = await bench.run(lambda receiver: (receiver.read(), receiver.bad))
        assert got == frames and refused == bad, (got, refused)
        await bench.end()
