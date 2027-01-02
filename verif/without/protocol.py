"""Six protocols with a thread alone, with a line unit whose eFPGA has only wires, with logic for one job, and as in examples/: the
highest rate of each one, and the time that its thread has left."""
import itertools
from binascii import crc32
from types import SimpleNamespace

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import with_timeout
from bench import Chip
from common import Timebase, delay
from devices.can import device as can_device
from devices.eth10 import device as eth10_device
from devices.uart import device as uart_device
from quartet import isa
from quartet.asm import assemble, assemble_file
from quartet.board import Board

import can_without as can
import eth10_without as eth10
import i2s_without as i2s
import spi_without as spi
import uart_without as uart
import usb_without as usb
from rivals import HERE, HZ, busy, example, verdict
from spare import Window, Work, make

ERR, ERR2 = isa.sys_address("ERR"), isa.sys_address("ERR2")


# ---------------------------------------------------------------- UART

def uart_board(case, clocks):
    board, data = Board(), {word: 0 for word in range(6)}
    if case == "example":
        lib = example("uart", "uart")
        lib.FASTEST_BIT = 4                                 # past what `add` takes
        program = lib.add(board, baud=HZ / clocks)
        busy(board)
        return board, program
    program = make({"thread": uart.receiver, "wires": uart.wires, "logic": lambda _: uart.logic()}[case](clocks))
    board.thread(0, program, data=data)
    pins = 0xFFF0 | isa.READ_PINS.index("ui3")
    if case == "wires":
        div, mid, _ = uart.settings(clocks)
        board.line_unit(0, fabric=HERE / "uart_wires.v", ctrl=isa.CTRL_RXEN | isa.CTRL_ALIGN | isa.CTRL_FABEN | 8 << isa.CTRL_RXNB_SHIFT,
                        div=div, mid=mid, psel=pins)
    if case == "logic":
        board.line_unit(0, fabric=HERE / "uart_logic.v", ctrl=isa.CTRL_RXEN | isa.CTRL_FABEN | 9 << isa.CTRL_RXNB_SHIFT,
                        div=clocks, mid=clocks // 2 - 1, psel=pins)
    busy(board)
    return board, program


async def uart_receive(dut, case, clocks, peer_ppm=0, chip_ppm=0, count=100):
    """Bytes without a gap between them, in three bursts that start at any phase."""
    board, program = uart_board(case, clocks)
    async with Chip(dut, {"uio0": 0, "ui3": 1}, ppm=chip_ppm) as chip:
        chip.pull("uio0")
        chip.pull("ui3")
        peer = uart_device.UartTransmitter(chip.wire("ui3", 0), uart_device.UartConfig(baud=HZ / clocks), Timebase(ppm=peer_ppm))
        peer.idle()
        await chip.load(board)
        await delay(5_000)
        sent = [(i * 91 + (i >> 3)) & 0xFF for i in range(count - 8)] + [0, 255, 0x55, 0xAA, 0, 0, 255, 255]
        share = Window(chip)
        for start, end, pause in ((0, 30, 777.3), (30, 31, 131.1), (31, 60, 2001.7), (60, count, 10)):
            await peer.send_bytes(sent[start:end])
            await delay(pause)
        share.stop()
        await delay(5_000)
        head = await chip.read(0, uart.RX_HEAD)
        assert head == count, f"{head} bytes, not {count}"
        words = await chip.read(0, uart.RING, count)
        got = [w >> {"thread": 8, "logic": 1}.get(case, 0) & 0xFF for w in words]
        wrong = [i for i in range(count) if got[i] != sent[i]]
        assert not wrong, f"{len(wrong)} wrong bytes, the first is number {wrong[0]}"
        stop = {"example": 0x100, "logic": 0x200}.get(case)
        good = all(w & stop for w in words) if stop else await chip.read(0, uart.GOOD) & (0x8000 if case == "thread" else 0x100)
        assert good, "stop bit"
        assert not await chip.read(0, ERR)
        return len(program.words)


async def uart_rate(dut, case, clocks):
    for peer_ppm, chip_ppm in ((0, 0), (23_000, -100), (-25_000, 100)):
        why = await verdict(uart_receive(dut, case, clocks, peer_ppm, chip_ppm))
        if why:
            return f"peer {peer_ppm} ppm: {why}"


async def uart_send(dut, case, clocks, peer_ppm=0, chip_ppm=0, count=60, parts=()):
    """Bytes without a gap between them. Then `parts`: so many more each time, from where the ring is, when the ones before have gone."""
    sent = [(i * 91 + (i >> 3)) & 0xFF for i in range(count - 4)] + [0, 255, 0x55, 0xAA]
    frames, board = [byte << 1 | 0x200 for byte in sent], Board()
    if case == "example":
        lib = example("uart", "uart")
        lib.FASTEST_BIT = 1
        program = lib.add(board, baud=HZ / clocks)
        ring, frames = lib.TX_RING, [word | 0xFC00 for word in frames]
    else:
        ring, data = uart.RING, {word: 0 for word in range(6)}
        program = make(uart.transmitter(clocks) if case == "thread" else uart.wires_transmitter(clocks))
        board.thread(0, program, data=data)
    if case == "wires":
        frames = [word ^ 0x3FF for word in frames]
        board.line_unit(0, fabric=HERE / "uart_wires.v", ctrl=isa.CTRL_TXEN | isa.CTRL_FABEN, txc=9, div=clocks, mid=0, psel=0xFFFF)
        board.pin("uio0", line=(0, 0), enable="always", idle=1)
    busy(board)
    async with Chip(dut, {"uio0": 0, "ui3": 1}, ppm=chip_ppm) as chip:
        chip.pull("uio0")
        chip.pull("ui3")
        cfg = uart_device.UartConfig(baud=HZ / clocks)
        await chip.load(board)
        await delay(3_000)
        chip.spawn(uart_device.UartChecker(chip.wire("uio0"), chip.report, cfg).run())
        listener = chip.spawn(uart_device.UartReceiver(chip.wire("uio0"), cfg, Timebase(ppm=peer_ppm)).receive_n(count, 200_000))
        await chip.write(0, ring, frames)
        share = Window(chip)
        await chip.write(0, uart.TX_HEAD, count)
        got = await listener
        share.stop()
        assert [f.data for f in got] == sent and all(f.framing_ok for f in got), "wrong bytes"
        chip.report.clean()
        each = (got[-1].start_ns - got[0].start_ns) / (count - 1) / cfg.bit_ns
        assert each < 10.3, f"{each:.1f} bits for each byte, so there are gaps"
        for size in parts:
            sent = [(count + k) * 37 + 11 & 0xFF for k in range(size)]
            for k, byte in enumerate(sent):
                await chip.write(0, ring + (count + k) % 128, (byte << 1 | 0x200) ^ (0x3FF if case == "wires" else 0))
            listener = chip.spawn(uart_device.UartReceiver(chip.wire("uio0"), cfg, Timebase(ppm=peer_ppm)).receive_n(size, 200_000))
            count += size
            await chip.write(0, uart.TX_HEAD, count)
            assert [f.data for f in await listener] == sent, f"{size} bytes more"
            await delay(2_000)
            assert await chip.read(0, uart.TX_TAIL) == count
        chip.report.clean()
        assert not await chip.read(0, ERR) and not await chip.read(0, ERR2)
        return len(program.words)


async def uart_send_rate(dut, case, clocks):
    for peer_ppm, chip_ppm in ((0, 0), (23_000, -100), (-25_000, 100)):
        why = await verdict(uart_send(dut, case, clocks, peer_ppm, chip_ppm))
        if why:
            return f"peer {peer_ppm} ppm: {why}"


async def uart_rough(dut, case, clocks, peer_ppm):
    """What the sweep does not have: bytes alone, with pauses around 65,536 clocks, then more bytes than the ring has, and a break."""
    board, _ = uart_board(case, clocks)
    shift, cfg = {"thread": 8, "wires": 0, "logic": 1}[case], uart_device.UartConfig(baud=HZ / clocks)
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        chip.pull("uio0")
        chip.pull("ui3")
        peer = uart_device.UartTransmitter(chip.wire("ui3", 0), cfg, Timebase(ppm=peer_ppm))
        peer.idle()
        await chip.load(board)
        await delay(3_000)

        async def arrived(first, sent):
            await delay(2_000)
            head = await chip.read(0, uart.RX_HEAD)
            words = [await chip.read(0, uart.RING + k % 128) for k in range(first, first + len(sent))]
            assert head == first + len(sent) and [word >> shift & 0xFF for word in words] == sent, f"{head} bytes, from {first} on"
            return words

        async def stops(words):
            if case == "logic":
                return all(word & 0x200 for word in words)
            return bool(await chip.read(0, uart.GOOD) & (0x8000 if case == "thread" else 0x100))

        sent = [k * 91 & 0xFF | (k & 1) << 7 for k in range(32)]
        for k, byte in enumerate(sent):
            await peer.send_frame(byte)
            await delay((65_536 - 20 * clocks - 60 + 7.7 * k if k % 2 else 3.3 * k) * 1e9 / HZ)
        words = await arrived(0, sent)
        await chip.write(0, uart.RX_TAIL, 32)
        sent = [(k * 37 + 11) & 0xFF for k in range(150)]
        await peer.send_bytes(sent)
        words += await arrived(32, sent[:128])
        assert await chip.read(0, uart.LOST), "nothing was counted as lost"
        await chip.write(0, uart.RX_TAIL, 160)
        await peer.send_bytes(sent[:16])
        words += await arrived(160, sent[:16])
        assert await stops(words), "stop bit"
        await peer.send_bytes([0x5A])
        await peer.send_break(15)
        await peer.send_bytes([0x5A])
        await delay(2_000)
        head = await chip.read(0, uart.RX_HEAD)
        assert not await stops([await chip.read(0, uart.RING + k % 128) for k in range(176, head)]), "the break was not seen"


# ---------------------------------------------------------------- SPI target

SPI_TURN = 4_000                        # ns that the select stays high: the thread alone needs them
SPI_STOP = {"thread": 500, "known": 1_100, "example": 30_000}           # ns that SCK may stop inside a transfer


def spi_stops(bus, shortest, longest):
    """From now on SCK stops between two bytes, at its level of rest."""
    wait, transfer, count = bus.time.wait, bus.controller.transfer, 0

    def later(ns):
        nonlocal count
        count += 1                                          # one for the select, one for the lead, and two for each bit
        between = count > 2 and (count - 2) % 16 == 0
        return wait(ns + between * bus.random.uniform(shortest, longest))

    async def again(*what):
        nonlocal count
        count = 0
        return await transfer(*what)
    bus.time.wait, bus.controller.transfer = later, again


async def spi_sweep(dut, case, period, mode=0, ppm=0, rounds=12, seed=1, check=True, lead=None, lag=None, stops=None, high=SPI_TURN):
    """Bursts of writes and reads at random registers, as test_limits of the example. `lead` and `lag`: ns from the select to SCK
    and back. `stops`: the shortest and the longest stop of SCK between two bytes."""
    tests, lib = example("spi_target", "protocol"), example("spi_target", "spi_target")
    board = Board()
    if case == "example":
        program = lib.add(board, threads=(0, 1), mode=mode)[0]
    else:
        program = make({"thread": spi.program, "known": spi.known}[case](mode))
        regs = [0] * 64
        regs[15], regs[32] = 0x33, 0x07
        board.thread(0, program, data={spi.TABLE + k: spi.pair(regs[2 * k], regs[2 * k + 1]) for k in range(32)} | {64: 0})
    busy(board)
    async with Chip(dut, tests.PIN_MAP, ppm=ppm) as chip:
        await chip.load(board)
        bus = tests.Bus(chip, mode, period, ppm=-ppm, high=high, seed=seed)
        timing = None
        if case != "example":
            timing = tests.replace(tests.LIS3DH, output=period / 2 - tests.AROUND, disable=3_000)
        bus.controller.lead, bus.controller.lag = lead or bus.controller.lead, lag or bus.controller.lag
        if stops:
            spi_stops(bus, *stops)
        elif check:
            if case == "example":
                bus.controller.lead = tests.TURN_ON         # MISO turns on before the first edge, at any phase
            bus.check(timing)
        await delay(tests.GAP)
        pick = bus.random.randrange
        for _ in range(rounds):
            start, more = pick(64), pick(2) * tests.NEXT
            await bus.write(more | start, [pick(256) for _ in range(pick(1, 5))])
            await bus.read(more | (start + pick(2)) % 64, pick(1, 5))
            await bus.read(pick(128), 1)
        await bus.write(15, [0xAA])
        await bus.read(15, 1)
        if case == "example":
            await bus.finish(lib.SpiSensor(None, threads=(0, 1)))
        else:
            await delay(tests.GAP)
            words = await chip.read(0, spi.TABLE, 32)
            got = [value for word in words for value in (word >> 8, spi.reverse(word & 0xFF))]
            assert got == bus.registers, f"registers {[(k, a, b) for k, (a, b) in enumerate(zip(got, bus.registers)) if a != b][:4]}"
            assert not await chip.read(0, ERR) & 0xF
        chip.report.clean()
        return len(program.words)


async def spi_rate(dut, case, period):
    """Both modes, and then another distance from the select to SCK and back, and stops of SCK."""
    short = example("spi_target", "protocol").TURN          # only the example is also tried with the select high for so little
    for mode in (0, 3):
        for ppm, high in itertools.product((100, -100), (SPI_TURN, short) if case == "example" else (SPI_TURN,)):
            why = await verdict(spi_sweep(dut, case, period, mode, ppm, seed=mode + 2 + (ppm > 0), high=high))
            if why:
                return f"mode {mode}, {ppm} ppm: {why}"
        for seed, how in ((3, {"lead": 50}), (3, {"lead": 900, "lag": 700}), *((seed, {"stops": (0, SPI_STOP[case])}) for seed in range(3, 7))):
            why = await verdict(spi_sweep(dut, case, period, mode, 100, rounds=6, seed=seed, check=False, **how))
            if why:
                return f"mode {mode}, {how}, seed {seed}: {why}"


# ---------------------------------------------------------------- I2S receiver

async def i2s_duplex(dut, clocks, duty=.5, ppm=0, phase=0, frames=14):
    """The example of today. Its thread sends at the same time, and both directions have to be right."""
    tests, lib = example("i2s", "protocol"), example("i2s", "i2s")
    back, sent = tests.make_samples(frames, 24, seed=11), tests.make_samples(frames, 24, seed=29)
    board, programs = tests.build(bits=24, slot=32, tx_preload=back + [(0, 0)])
    busy(board)
    async with Chip(dut, tests.PIN_MAP, ppm=-ppm / 20) as chip:
        await chip.load(board)
        pins = [chip.wire(lib.DEFAULT_PINS[name], None if name == "sd_out" else 0) for name in tests.ORDER]
        device = tests.I2sControllerDevice(pins, Timebase(ppm=ppm, jitter_ns=0.3), sck_hz=HZ / clocks, slot=32, bits=24, duty=duty)
        pins[0].drive(0)
        pins[1].drive(1)
        await delay(5_000 + phase)
        heard = await device.exchange(sent, lead_frames=0)
        await delay(3_000)
        head = await chip.read(0, lib.RX_HEAD)
        assert head == 4 * frames, f"{head} words, not {4 * frames}"
        got = lib.unpack_frames(await chip.read(0, lib.RX_RING, head))
        assert got == sent, f"received: {sum(a != b for a, b in zip(got, sent))} wrong frames"
        assert heard == back, f"sent: {sum(a != b for a, b in zip(heard, back))} wrong frames"
        return len(programs[0].words)


class Late:
    """A wire of a device that reaches the chip some ns later."""

    def __init__(self, chip, wire, ns):
        self.chip, self.wire, self.ns = chip, wire, ns

    async def _later(self, level):
        await delay(self.ns)
        self.wire.drive(level)

    def drive(self, level):
        self.chip.spawn(self._later(level))

    def release(self):
        self.wire.release()


async def i2s_receive(dut, case, clocks, duty=.5, ppm=0, phase=0, frames=28, late=0, odd=None):
    """24 bits in slots of 32 clocks of SCK, which is the controller's. `clocks` of the chip for one of SCK. WS and SD change
    `late` ns after SCK falls. `odd`: half frames of another length, among the first ones. Then only the last ten frames count."""
    if case == "example":
        await i2s_duplex(dut, clocks, duty, ppm, phase)
        return await i2s_duplex(dut, clocks, duty, ppm, phase + 5.5)        # it has room for 14 frames, and the others get 28
    tests, lib = example("i2s", "protocol"), example("i2s", "i2s")
    board, unit = Board(), case in ("wires", "logic")
    program = make(i2s.one_rate(clocks) if case == "thread" else {"any": i2s.any_rate, "wires": i2s.wires, "logic": i2s.logic}[case]())
    board.thread(0, program, data={word: 0 for word in range(6)})
    if unit:
        i2s.line_unit(board, case, HERE)
    busy(board)
    async with Chip(dut, tests.PIN_MAP, ppm=-ppm / 20) as chip:
        await chip.load(board)
        pins = [chip.wire(lib.DEFAULT_PINS[name], None if name == "sd_out" else 0) for name in tests.ORDER]
        chip.pull("uio0")
        sent = tests.make_samples(frames, 24, seed=29)
        if late:
            pins[1:3] = [Late(chip, pin, late) for pin in pins[1:3]]
        device = tests.I2sControllerDevice(pins, Timebase(ppm=ppm, jitter_ns=0.3), sck_hz=HZ / clocks, slot=32, bits=24, duty=duty,
                                           odd_slots=odd)
        await delay(20 + phase)
        await device.exchange(sent, lead_frames=2)
        await delay(2_000)
        head = await chip.read(0, uart.RX_HEAD)
        if odd:
            sent, frames = sent[-10:], 10
        assert head % 4 == 0 and head // 4 >= frames, f"{head} words"
        words = await chip.read(0, uart.RING, 128)
        words = [words[k % 128] for k in range(head - 4 * frames, head)]
        if not unit:
            words = [word if k % 2 == 0 else (word & 0xFF) << 8 for k, word in enumerate(words)]
        got = lib.unpack_frames(words)
        wrong = [k for k in range(frames) if got[k] != sent[k]]
        assert not wrong, f"{len(wrong)} wrong frames"
        errors = await chip.read(0, ERR), await chip.read(0, ERR2)
        assert errors == (0, 0), f"errors {errors}"
        return len(program.words)


async def i2s_rate(dut, case, clocks):
    for k, (duty, ppm) in enumerate(((.5, 2000), (.35, -2000), (.65, 2000), (.35, 2000), (.65, -2000), (.5, 0)) * 2):
        why = await verdict(i2s_receive(dut, case, clocks, duty, ppm, phase=k * 11.1))
        if why:
            return f"duty {duty}, {ppm} ppm: {why}"


# ---------------------------------------------------------------- 10BASE-T receiver

def with_end(words, size):
    """The frame in `words`: the end is where the CRC is right. None if there is none within three bytes."""
    data = b"".join(word.to_bytes(2, "little") for word in words)
    for length in range(len(data), max(len(data) - 9, 4), -1):
        if crc32(data[:length - 4]).to_bytes(4, "little") == data[length - 4:length]:
            return data[:length]


async def eth_receive(dut, case, clocks, ppm=0, chip_ppm=0, sizes=(64, 65, 300), seed=1):
    """Frames from the station of verif/devices/eth10, with edges 8 ns early or late. The host reads while they come."""
    if case == "example":
        return await eth_example(dut, ppm, chip_ppm, sizes, seed)
    tests = example("eth10", "protocol")
    board = Board()
    program = make(eth10.thread(clocks) if case == "thread" else eth10.wires())
    if case == "wires":
        eth10.wires_board(board, program, HERE)
    else:
        board.thread(0, program, data={word: 0 for word in range(8)})
    busy(board)
    async with Chip(dut, {"ui3": 0, "ui4": 1, "uio0": 2, "uio1": 3}, ppm=chip_ppm) as chip:
        await chip.load(board)
        time = Timebase(ppm, 8.0, seed=seed)
        time.scale *= clocks / 6
        pair = [tuple(chip.wire(pin, 0) for pin in ("ui3", "ui4")), tuple(chip.wire(pin) for pin in ("uio0", "uio1"))]
        station = eth10_device.Endpoint(pair[0], pair[1], time, tests.THEIRS, tests.THEIR_IP)
        await delay(5_000)
        taken = 0
        for n, size in enumerate(sizes):
            await delay(time.random.random() * 100)
            frame, words = tests.message(size, n + seed), []
            sending = chip.spawn(station.send(frame))
            while True:
                done = sending.done()
                if done:
                    await delay(40 * clocks * 1000 / 60)
                head = await chip.read(0, uart.RX_HEAD)
                count = head - taken & 0xFFFF
                assert count <= 128, "the host is late"
                if count:
                    place = taken % 128
                    words += await chip.read(0, uart.RING + place, min(count, 128 - place))
                    if place + count > 128:
                        words += await chip.read(0, uart.RING, place + count - 128)
                    taken = head
                if done:
                    break
            assert await chip.read(0, eth10.FRAMES) == n + 1, f"frame {n}: {await chip.read(0, eth10.FRAMES)} ends"
            assert with_end(words, size) == frame, f"frame {n} of {size} bytes, {len(words)} words"
        assert not await chip.read(0, ERR)
        return len(program.words)


async def eth_example(dut, ppm, chip_ppm, sizes=(64, 65, 300), seed=1):
    """The interface of today receives. The chip checks the CRC."""
    tests, lib = example("eth10", "protocol"), example("eth10", "eth10")
    rig = tests.Rig(dut, chip_ppm=chip_ppm, ppm=ppm, jitter=8.0, longest_receive=max(sizes), pages=1)
    rig.time = Timebase(ppm, 8.0, seed=seed)
    busy(rig.board)
    async with rig:
        for n, size in enumerate(sizes):
            frame = tests.message(size, n + seed)
            await rig.station.send(frame)
            assert await rig.taken() == [frame[:-4]], f"frame {n} of {size} bytes"
        await rig.healthy()
        return len(assemble_file(lib.HERE / "eth10.s").words)


async def eth_rate(dut, case, clocks, seeds=6, **how):
    for seed in range(1, seeds + 1):
        for ppm in (0, 100, -100):
            why = await verdict(eth_receive(dut, case, clocks, ppm, -ppm, seed=seed, **how))
            if why:
                return f"{ppm} ppm, seed {seed}: {why}"


# ---------------------------------------------------------------- CAN

class Plain:
    """A chip with a program of can_without, a node and a checker: for the tests the same as the `Rig` of examples/can."""

    def __init__(self, dut, case, clocks, sample, node_ppm, chip_ppm):
        self.sample, self.ppm, self.unit = (clocks, sample, case == "wires"), node_ppm, case == "wires"
        self.chip, self.heard, self.asked = Chip(dut, {"uio0": 0}, hz=clocks * 1_000_000, ppm=chip_ppm), 0, 0
        self.board = Board()
        self.program = make(can.program(*self.sample, work=3 if Work.now else 0))
        self.board.thread(0, self.program, data={word: 0 for word in range(16)} | can.table(self.program))
        if self.unit:
            can.line_unit(self.board, HERE)

    async def __aenter__(self):
        chip = await self.chip.__aenter__()
        chip.pull("uio0", rise_ns=20)
        timing = can_device.Timing(rate=1_000_000)
        self.nodes = [can_device.Node(chip.wire("uio0", 0), Timebase(self.ppm), timing)]
        chip.spawn(can_device.Checker(chip.wire("uio0"), Timebase(), chip.report, timing, 0).run())
        await chip.load(self.board)
        await delay(20_000)
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    async def taken(self):
        head, frames = await self.chip.read(0, can.HEAD), []
        while self.heard != head:
            frames.append(can_device.Frame(*can.unpack(await self.chip.read(0, can.SLOTS + self.heard % 8 * can.SLOT, 11))))
            self.heard = self.heard + 1 & 0xFFFF
        return frames

    async def give(self, frame):
        wire, _ = can_device.encode(frame)
        await self.chip.write(0, can.LIST, can.pack(wire[:-9]))          # up to the delimiter of the CRC
        await self.chip.write(0, can.REQUEST, 1)
        self.asked += 1

    async def done(self):
        return await self.chip.read(0, can.SENT) == self.asked

    async def faults(self):
        return await self.chip.read(0, can.FLAGS)

    async def healthy(self):
        errors = await self.chip.read(0, ERR), await self.chip.read(0, ERR2)
        assert errors == (0, 0), errors


def can_rig(dut, case, clocks, sample=None, node_ppm=0, chip_ppm=0):
    if case != "example":
        rig = Plain(dut, case, clocks, sample, node_ppm, chip_ppm)
    else:
        tests = example("can", "protocol")
        tests.can.bit_time = lambda hz, rate: (clocks, clocks - clocks // 4, clocks // 4)           # it refuses less than 60
        rig = tests.Rig(dut, hz=clocks * 1_000_000, chip_ppm=chip_ppm, node_ppm=(node_ppm,))
        rig.program = assemble_file(tests.can.HERE / "can.s")

        async def done():
            return not await rig.host("waiting")

        async def faults():
            return (await rig.host("status")).errors
        rig.done, rig.faults = done, faults
    busy(rig.board)
    return rig


def can_frames():
    tests = example("can", "protocol")
    return [*tests.SAMPLES, tests.STUFFED]


async def can_talk(dut, case, clocks, sample=None, node_ppm=0, chip_ppm=0, seed=1):
    """Frames of a node of verif/devices/can at 1 Mbit/s, one after the other without a pause, while the host reads them. Then the
    chip sends the same ones. `clocks` of the chip for each bit."""
    frames, same = can_frames(), example("can", "protocol").same
    async with can_rig(dut, case, clocks, sample, node_ppm, chip_ppm) as rig:
        node, got = rig.nodes[0], []
        await delay(seed * 13.7)
        quiet = Window(rig.chip, "quiet")
        await delay(200_000)
        quiet.stop()

        async def host():
            while len(got) < len(frames):
                got.extend(await rig.taken())
        reader, share = rig.chip.spawn(host()), Window(rig.chip)
        for n, frame in enumerate(frames):
            result = await with_timeout(node.attempt(frame), 300, "us")
            assert result == "sent", f"frame {n}: {result} {node.errors}"
        share.stop()
        await with_timeout(reader, 2, "ms")
        wrong = [n for n, (mine, frame) in enumerate(zip(got, frames)) if not same(mine, frame)]
        assert not wrong, f"frame {wrong[0]}: {got[wrong[0]]}"
        for n, frame in enumerate(frames):
            listen = rig.chip.spawn(node.attempt())
            await rig.give(frame)
            result = await with_timeout(listen, 300, "us")
            assert result == "received" and same(node.received[-1], frame), f"sent {n}: {result} {node.errors}"
            await delay(14_000)
            assert await rig.done(), f"sent {n}: no answer seen"
        rig.chip.report.clean()
        assert not node.errors and not await rig.faults()
        await rig.healthy()
        return len(rig.program.words)


async def can_faults(dut, case, clocks, sample=None, node_ppm=0, chip_ppm=0, every=False):
    """Frames with a fault of each kind, or with `every` one dominant level in the place of a recessive one, in each bit of a frame.
    The chip has to answer with six dominant bits, keep no frame, and receive the next good one."""
    tests = example("can", "protocol")
    async with can_rig(dut, case, clocks, sample, node_ppm, chip_ppm) as rig:
        chip, node, flags, changes, count = rig.chip, rig.nodes[0], [], [], 0
        wire, used, other = chip.wire("uio0"), chip.wire("uio0").used, chip.wire("uio0", 1)

        async def watch():
            """When the chip drives the bus: how long after the last change of the level, and for how long."""
            start = None
            while True:
                await used.value_change
                driven = int(used.value) >> 4 != 0
                if driven and start is None:
                    start = get_sim_time("ns")
                    equal = start - max([when for when in changes if when < start - 500], default=0)
                elif not driven and start is not None:
                    flags.append((round(equal), round(get_sim_time("ns") - start)))
                    start = None

        async def levels():
            while True:
                await wire.change()
                changes.append(get_sim_time("ns"))
                del changes[:-8]

        async def answered(what):
            result = "?"
            try:
                result = await with_timeout(what, 300, "us")
            finally:
                other.release()
            await delay(30_000)
            return result

        async def spoil(bit):
            """A dominant level in that bit of the frame, and a little before and after."""
            await wire.falling()
            await node.clock.time.wait(1_000 * bit - 50)
            other.drive(0)
            await delay(1_100)
            other.release()
        chip.spawn(watch())
        chip.spawn(levels())
        if every:
            frame = tests.SAMPLES[3]
            for bit, level in enumerate(can_device.encode(frame)[0][:-17]):
                if not level:
                    continue
                flags.clear()
                chip.spawn(spoil(bit))
                result = await answered(node.attempt(frame))
                count += 1
                assert flags and 5_400 < flags[0][0] < 6_700 and 5_500 < flags[0][1] < 6_500, f"bit {bit}: {result}, flags {flags}"
                assert await rig.faults() == count, f"bit {bit}: {await rig.faults()} faults, not {count}"
                node.tec = node.rec = 0
            chip.report.violations.clear()
            await rig.taken()
        else:
            for fault in tests.FAULTS:
                for frame in (tests.SAMPLES[1], tests.SAMPLES[5]):
                    flags.clear()
                    result = await answered(node.attempt(frame, fault=fault))
                    count += 1
                    assert result not in ("sent", "received") and any(5_500 < long < 6_500 for _, long in flags), f"{fault}: {result} {flags}"
                    assert await rig.faults() == count and not await rig.taken(), fault
                    chip.report.expect(fault)
                    chip.report.violations.clear()
        assert await node.attempt(tests.SAMPLES[0]) == "sent"
        await delay(20_000)
        assert len(await rig.taken()) == 1
        await rig.healthy()
        chip.report.clean()


async def can_rate(dut, case, clocks, sample=None):
    for node_ppm, chip_ppm in ((0, 0), (6250, -100), (-6250, 100)):
        for seed in (1, 2):
            why = await verdict(can_talk(dut, case, clocks, sample, node_ppm, chip_ppm, seed))
            if why:
                return f"node {node_ppm} ppm, seed {seed}: {why}"
        for every in (False, True):
            why = await verdict(can_faults(dut, case, clocks, sample, node_ppm, chip_ppm, every))
            if why:
                return f"node {node_ppm} ppm, faults: {why}"


# ---------------------------------------------------------------- USB low speed

async def usb_talk(dut, case, clocks=40, ppm=0, host_ppm=0):
    """Enumeration, three reports, NAK, the lights and a refused request, with the USB host and the checker of verif/devices/usb.
    The line has 1.5 Mbit/s. `clocks` of the chip for each bit."""
    tests, lib = example("usb", "protocol"), example("usb", "usb")
    hz = clocks * 1_500_000
    if case == "example":
        tests.HARDWARE = False
        lib.HZ_MIN = tests.usb.HZ_MIN = 0
        bus = tests.Bus(dut, ppm=ppm, host_ppm=host_ppm, jitter=0.3, skew=0.099, hz=hz)
        busy(bus.board)
        program = lib.assemble_file(lib.HERE / "usb.s", pins={"DM": "uio1"}, defines={
            "N_REQUESTS": lib.N_FIXED + len(bus.device.descriptors), "N_CONFIGURED": len(lib.CONFIGURED)})
        async with bus:
            async def lights():
                return await bus.keyboard(lambda keyboard: keyboard.lights())
            await usb_host(tests, bus.chip, bus.host, bus.checker, bus.device.descriptors, lights,
                           lambda report: bus.keyboard(lambda keyboard: keyboard.send(report)), True)
            await bus.good(1)
        return len(program.words)
    board, unit, dev = Board(), case == "wires", tests.dev
    program = make(usb.program(clocks, unit))
    usb.place(board, program, lib.token, unit, HERE)
    busy(board)
    async with Chip(dut, {"uio0": 0, "uio1": 1}, hz=hz, ppm=ppm) as chip:
        chip.pull("uio0", 0)
        chip.pull("uio1", 1)
        await chip.load(board)
        pair = lambda device=None: [chip.wire(name, device) for name in ("uio0", "uio1")]   # noqa: E731
        host = tests.Host(pair(0), Timebase(host_ppm, 0.3, 4), tests.SHORT, 0.099)
        checker = dev.Checker(pair(), chip.report, tests.SHORT, edge_error=0.3)
        chip.spawn(checker.run())
        want = lib.descriptors(0x1209, 1, 0x0100, "Quartet", lib.REPORT_DESCRIPTOR, 10, True, 100)
        computer = usb.Computer(chip, want, lib.token)

        async def work():
            while True:
                await computer.turn()

        async def lights():
            return computer.lights
        await delay(20_000)
        chip.spawn(work())
        await usb_host(tests, chip, host, checker, want, lights, computer.report, unit)
        assert not await chip.read(0, ERR) & 0xF
        assert await chip.read(0, usb.BAD) == unit, "the wrong CRC16"
        return len(program.words)


async def usb_host(tests, chip, host, checker, want, lights, press, crc):
    """What the USB host does, the same in all the cases. `crc`: the chip looks at the CRC16 of the data that it receives."""
    dev = tests.dev
    assert await host.enumerate() == (want[tests.DEVICE], want[tests.CONFIG]), "descriptors"
    share = Window(chip)
    assert await host.request(tests.REPORT, 200) == want[tests.REPORT], "report descriptor"
    share.stop()
    for report in (tests.KEY, tests.NO_KEY, bytes(range(248, 256))):
        ready, quiet = chip.spawn(press(report)), Window(chip, "quiet")
        await host.sleep_ms(2)
        quiet.stop()
        got = await host.transaction(dev.IN, 1, host.toggle)
        assert got == report, f"report {got}"
        host.toggle ^= 1
        await ready
    assert await host.transaction(dev.IN, 1, host.toggle) is None
    await host.request((0x0921, 0x0200, 0), data=b"\x02")
    assert await lights() == 2
    await host.refused((0x0600, 0x0100, 0))
    if crc:                                                 # only a right CRC16 has an ACK
        await host.send(dev.token(dev.SETUP, 5, 0))
        await delay(2 * dev.BIT)
        await host.silent(dev.data(0, bytes.fromhex("8008000000000100")), fault="CRC16")
        chip.report.violations = [broken for broken in chip.report.violations if broken.rule != "CRC16"]
        await host.sleep_ms(1)
    chip.report.clean()
    assert not host.retries, f"{host.retries} retries"
    turn = tests.Bus.turns(SimpleNamespace(checker=checker, op=None))[1]
    assert turn <= 6.5, f"an answer after {turn:.1f} bits"


async def usb_rate(dut, case, clocks=40):
    for ppm, host_ppm in ((0, 0), (14900, -500), (-14900, 500)):
        why = await verdict(with_timeout(usb_talk(dut, case, clocks, ppm, host_ppm), 60, "ms"))
        if why:
            return f"chip {ppm} ppm: {why}"


# ---------------------------------------------------------------- the table

# protocol: the sweep over clocks and phases, one plain transfer, which counts the program words, and for each case the highest rate and the
# next step, which has to fail. All in clocks of the chip for one bit, but SPI in ns for one clock of SCK. `example` is the one of
# examples/, pushed past what its driver promises.
TABLE = {
    "uart_receive": (uart_rate, uart_receive, {"thread": ((10.01,), (10,)), "wires": ((8,), (7,)), "logic": ((3,), (2,)), "example": ((7,), (6,))}),
    "uart_send": (uart_send_rate, uart_send, {"thread": ((8,), (7,)), "wires": ((1,), None), "example": ((7,), (6,))}),
    "spi_target": (spi_rate, spi_sweep, {"thread": ((388,), (387,)), "known": ((268,), (267,)), "example": ((197,), (196,))}),
    "i2s_receive": (i2s_rate, i2s_receive, {"thread": ((7.87,), (7.8,)), "any": ((14.9,), (14.8,)), "wires": ((2.95,), (2.92,)),
                                            "logic": ((2.95,), (2.92,)), "example": ((9.2,), (9.15,))}),
    "can": (can_rate, can_talk, {"thread": ((56, 16), (52, 16)), "wires": ((52, 16), (48, 16)), "example": ((60,), (56,))}),
    "eth10_receive": (eth_rate, eth_receive, {"thread": ((18.01,), (18,)), "wires": ((6,), (5.9,)), "example": ((6,), None)}),
    "usb_low_speed": (usb_rate, usb_talk, {"thread": ((36,), (32,)), "wires": ((36,), (32,)), "example": ((33,), (32,))}),
}


def limit(protocol, case):
    async def run(dut):
        sweep, once, cases = TABLE[protocol]
        good, bad = cases[case]
        why = await sweep(dut, case, *good)
        assert not why, f"at {good[0]}: {why}"
        why, words = "no next step", await once(dut, case, *good)
        if bad:
            why = await sweep(dut, case, *bad)
            assert why, f"{bad[0]} passes too, so {good[0]} is not the limit"
        print(f"WITHOUT {protocol} {case}: {good[0]} passes, {bad[0] if bad else '-'} fails ({why[:70]}), "
              f"{words} program words", flush=True)
    run.__name__ = run.__qualname__ = f"{protocol}_{case}"
    return run


for protocol_ in TABLE:
    for case_ in TABLE[protocol_][2]:
        globals()[f"{protocol_}_{case_}"] = cocotb.test()(limit(protocol_, case_))


# ---------------------------------------------------------------- the free time of the thread, see spare.py

async def uart_checks(dut, case, clocks):
    """The sweep and, for a receiver of this folder, the rough cases."""
    return await uart_rate(dut, case, clocks) or case != "example" and await verdict(uart_rough(dut, case, clocks, 23_000))


async def can_lesson(dut, case, *rate):
    """Runs that show how long each wait lasts at least."""
    for node_ppm, chip_ppm in ((0, 0), (6250, -100), (-6250, 100)):
        for run in (can_talk, can_faults):
            why = await verdict(run(dut, case, *rate, node_ppm, chip_ppm))
            if why:
                return why


async def usb_lesson(dut, case, clocks):
    return await verdict(usb_talk(dut, case, clocks))


def in_loops(wait):
    return lambda how: {"polls": {wait: how[0]}}


def in_source(function):
    return lambda how: {"edit": lambda source: function(source, *how)}


def in_usb(how):
    return {"polls": dict(zip(("first", "byte"), how)), "edit": usb.example_with_work}


# protocol: the checks, a shorter lesson, the run that is measured, and for each case the rate, how the work goes in the waits, how much
# of it passes, and how much is too much. Without that the work only goes where the thread had nothing to do. All with a chip of 60 MHz.
FREE = {
    "uart_receive": (uart_checks, uart_rate, uart_receive, {
        "thread": ((12,),), "wires": ((12,),), "logic": ((12,), in_loops("waite LU.RXF"), (21,), (24,)),
        "example": ((12,), in_source(uart.example_with_work), (4,), (5,))}),
    "uart_send": (uart_send_rate, uart_send_rate, uart_send, {
        "thread": ((12,),), "wires": ((12,), in_loops("waite LU.TXE"), (24,), (27,)),
        "example": ((12,), in_source(uart.example_with_work), (4,), (5,))}),
    "can": (can_rate, can_lesson, can_talk, {
        "thread": ((60, 24),), "wires": ((60, 32),), "example": ((60, None), in_source(can.example_with_work), (4, 5), (5, 3))}),
    "usb_low_speed": (usb_rate, usb_lesson, usb_talk, {
        "thread": ((40,), in_loops("waitp DM, 0"), (4,), (6,)), "wires": ((40,), in_loops("waitp DM, 0"), (3,), (4,)),
        "example": ((40,), in_usb, (30, 3), (30, 4))}),
}
MODULES = {"uart_receive": lambda: [example("uart", "uart")], "uart_send": lambda: [example("uart", "uart")],
           "usb_low_speed": lambda: [example("usb", "usb"), example("usb", "protocol").usb]}


async def with_work(dut, protocol, case, rate, **how):
    """Why it fails, if it does, and the work."""
    checks, lesson, once, _ = FREE[protocol]
    work = Work(modules=MODULES.get(protocol, list)() if case == "example" else (), **how)
    with work:
        why = await lesson(dut, case, *rate)
        if not why:
            work.settle()
            work.watch = False
            why = await checks(dut, case, *rate)
            work.watch = True
        return why or await verdict(once(dut, case, *rate)), work


def free(protocol, case):
    async def run(dut):
        rate, how, good, bad = (*FREE[protocol][3][case], None, None, None)[:4]
        why, work = await with_work(dut, protocol, case, rate, **how(good) if how else {})
        assert not why, why
        shares = ", ".join(f"{name} {share:.0f} %" for name, share in work.shares.items())
        if how:
            why, _ = await with_work(dut, protocol, case, rate, **how(bad))
            assert why, f"{bad} passes too, so {good} is not the limit"
        print(f"FREE {protocol} {case}: {shares}. {len(work.text.program.words)} words with the work. More work: {why and why[:70]}", flush=True)
    run.__name__ = run.__qualname__ = f"{protocol}_free_{case}"
    return run


for protocol_ in FREE:
    for case_ in FREE[protocol_][3]:
        globals()[f"{protocol_}_free_{case_}"] = cocotb.test()(free(protocol_, case_))


@cocotb.test()
async def free_measure(dut):
    """A thread that does nothing else has all its time. And a sum that is not that of the steps is noticed."""
    for stray, line in ((False, "nop"), (True, "st r4, PAIR.0")):
        with Work() as work:
            board = Board()
            board.thread(0, make("\n".join(["ldi r4, 5", "top:", *["nop"] * 240, line, "jmp top"])))
            busy(board)

            async def alone():
                async with Chip(dut, {}) as chip:
                    await chip.load(board)
                    share = Window(chip)
                    await delay(300_000)
                    share.stop()
            why = await verdict(alone())
        assert work.shares["busy"] > 98 and bool(why) == stray, f"{work.shares} {why}"


@cocotb.test()
async def uart_receive_rough(dut):
    """The new receivers at their highest rate."""
    for case in ("thread", "wires", "logic"):
        for peer_ppm in (0, 23_000, -25_000):
            why = await verdict(uart_rough(dut, case, TABLE["uart_receive"][2][case][0][0], peer_ppm))
            assert not why, f"{case}, peer {peer_ppm} ppm: {why}"


@cocotb.test()
async def uart_send_rough(dut):
    """Parts of any length, which end anywhere in the ring."""
    for case, clocks in (("thread", 8), ("wires", 1), ("wires", 2)):
        for peer_ppm in (23_000, -25_000):
            why = await verdict(uart_send(dut, case, clocks, peer_ppm, parts=(1, 2, 5, 63, 64, 65, 128, 127, 101, 128)))
            assert not why, f"{case}, {clocks} clocks, peer {peer_ppm} ppm: {why}"


@cocotb.test()
async def spi_target_stops(dut):
    """What the example takes and a thread alone does not: the select high for only 60 ns, and a stop of SCK inside a transfer, in which the
    thread alone loses an edge while it looks at the select."""
    for case, period in (("thread", 388), ("known", 268), ("example", 200)):
        for how in ({"high": example("spi_target", "protocol").TURN}, {"stops": (900, 9_000)}):
            why = await verdict(spi_sweep(dut, case, period, 0, 100, rounds=6, seed=3, **how))
            assert bool(why) == (case != "example"), f"{case}, {how}: {why}"


@cocotb.test()
async def spi_target_known_range(dut):
    """The program for a known clock takes 268 to 285 ns, not 290."""
    for period in (275, 280, 285, 290):
        why = await spi_rate(dut, "known", period)
        assert bool(why) == (period == 290), f"{period} ns: {why}"


@cocotb.test()
async def i2s_receive_late(dut):
    """At 6 clocks for a bit SD and WS may come 30 ns after the falling edge of SCK with the logic, and a half frame of another length
    costs a frame or two. At 3 clocks it is the other way: only the wires take them 15 ns late."""
    for late, good in ((5, True), (15, False)):
        why = await verdict(i2s_receive(dut, "logic", 3, ppm=2000, late=late))
        assert bool(why) != good, f"logic, 3 clocks, {late} ns: {why}"
    assert not (why := await verdict(i2s_receive(dut, "wires", 3, ppm=2000, late=15))), why
    for how, wires in (({"late": 15}, True), ({"late": 30}, False), ({"odd": {9: 31}}, False), ({"odd": {8: 40}}, False)):
        for case, good in (("logic", True), ("wires", wires)):
            why = await verdict(i2s_receive(dut, case, 6, ppm=2000, **how))
            assert bool(why) != good, f"{case} {how}: {why}"


@cocotb.test()
async def nothing_without_fabric(dut):
    """The bit FABEN at 0: no bit received, no event, no CRC and the lines at 0, whatever the pins and the thread do."""
    board = Board()
    board.thread(0, assemble("top: li r0, 0x5A5A\n st r0, LU.TXD\n waitp ui3, 1\n waitp ui3, 0\n jmp top"), data={0: 0})
    board.line_unit(0, fabric=HERE / "uart_wires.v", ctrl=isa.CTRL_TXEN | isa.CTRL_RXEN | 7 << isa.CTRL_RXNB_SHIFT, txc=15, div=4,
                    psel=0xFFF0 | isa.READ_PINS.index("ui3"), poly=0x80050000, seed=0xFFFF0000)
    board.pin("uio0", line=(0, 0), enable="always")
    async with Chip(dut, {"uio0": 0, "ui3": 1}) as chip:
        await chip.load(board)
        wire, out, high = chip.wire("ui3", 0), chip.wire("uio0"), 0
        wire.drive(0)
        await chip.write(0, isa.lu_address(0, "CRCL"), 0)
        for k in range(300):
            await delay(77.7)
            wire.drive(k & 1)
            high += out.read() != 0
        assert not high, "the line moves"
        flags = await chip.read(0, isa.sys_address("FLAGS")) >> 8 & 0xF
        assert flags & 0b1110 == 0, f"flags {flags:04b}"
        assert await chip.read(0, isa.lu_address(0, "CRCH")) == 0xFFFF, "the CRC moved"
