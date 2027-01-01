"""Six protocols with a thread alone, with a line unit whose eFPGA has only wires, with logic for one job, and as in examples/."""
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
from rivals import HERE, HZ, Share, busy, example, verdict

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
    program = assemble({"thread": uart.receiver, "wires": uart.wires, "logic": lambda _: uart.logic()}[case](clocks))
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
        share = Share(chip, program)
        for start, end, pause in ((0, 30, 777.3), (30, 31, 131.1), (31, 60, 2001.7), (60, count, 10)):
            watch = chip.spawn(share.run())
            await peer.send_bytes(sent[start:end])
            watch.cancel()
            await delay(pause)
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
        return share.percent()


async def uart_rate(dut, case, clocks):
    for peer_ppm, chip_ppm in ((0, 0), (23_000, -100), (-25_000, 100)):
        why = await verdict(uart_receive(dut, case, clocks, peer_ppm, chip_ppm))
        if why:
            return f"peer {peer_ppm} ppm: {why}"


async def uart_send(dut, case, clocks, peer_ppm=0, chip_ppm=0, count=60):
    """Bytes without a gap between them."""
    sent = [(i * 91 + (i >> 3)) & 0xFF for i in range(count - 4)] + [0, 255, 0x55, 0xAA]
    frames, board = [byte << 1 | 0x200 for byte in sent], Board()
    if case == "example":
        lib = example("uart", "uart")
        lib.FASTEST_BIT = 1
        program = lib.add(board, baud=HZ / clocks)
        ring, frames = lib.TX_RING, [word | 0xFC00 for word in frames]
    else:
        ring, data = uart.RING, {word: 0 for word in range(6)}
        program = assemble(uart.transmitter(clocks) if case == "thread" else uart.wires_transmitter())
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
        share = Share(chip, program)
        watch = chip.spawn(share.run())
        await chip.write(0, uart.TX_HEAD, count)
        got = await listener
        watch.cancel()
        assert [f.data for f in got] == sent and all(f.framing_ok for f in got), "wrong bytes"
        chip.report.clean()
        each = (got[-1].start_ns - got[0].start_ns) / (count - 1) / cfg.bit_ns
        assert each < 10.3, f"{each:.1f} bits for each byte, so there are gaps"
        assert not await chip.read(0, ERR)
        return share.percent()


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

SPI_TURN = 4_000                        # ns that the select stays high for the thread alone. The example needs 35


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


async def spi_sweep(dut, case, period, mode=0, ppm=0, rounds=12, seed=1, check=True, lead=None, lag=None, stops=None):
    """Bursts of writes and reads at random registers, as test_limits of the example. `lead` and `lag`: ns from the select to SCK
    and back. `stops`: the shortest and the longest stop of SCK between two bytes."""
    tests, lib = example("spi_target", "protocol"), example("spi_target", "spi_target")
    board = Board()
    if case == "example":
        program = lib.add(board, threads=(0, 1), mode=mode)[0]
    else:
        program = assemble({"thread": spi.program, "known": spi.known}[case](mode))
        regs = [0] * 64
        regs[15], regs[32] = 0x33, 0x07
        board.thread(0, program, data={spi.TABLE + k: spi.pair(regs[2 * k], regs[2 * k + 1]) for k in range(32)} | {64: 0})
    busy(board)
    async with Chip(dut, tests.PIN_MAP, ppm=ppm) as chip:
        await chip.load(board)
        bus = tests.Bus(chip, mode, period, ppm=-ppm, high=tests.TURN, seed=seed)
        timing = None
        if case != "example":
            bus.high = SPI_TURN
            timing = tests.replace(tests.LIS3DH, output=period / 2 - tests.AROUND, disable=3_000)
        bus.controller.lead, bus.controller.lag = lead or bus.controller.lead, lag or bus.controller.lag
        if stops:
            spi_stops(bus, *stops)
        elif check:
            bus.check(timing)
        await delay(tests.GAP)
        share = Share(chip, program)
        watch, pick = chip.spawn(share.run()), bus.random.randrange
        for _ in range(rounds):
            start, more = pick(64), pick(2) * tests.NEXT
            await bus.write(more | start, [pick(256) for _ in range(pick(1, 5))])
            await bus.read(more | (start + pick(2)) % 64, pick(1, 5))
            await bus.read(pick(128), 1)
        await bus.write(15, [0xAA])
        await bus.read(15, 1)
        watch.cancel()
        if case == "example":
            await bus.finish(lib.SpiSensor(None, threads=(0, 1)))
        else:
            await delay(tests.GAP)
            words = await chip.read(0, spi.TABLE, 32)
            got = [value for word in words for value in (word >> 8, spi.reverse(word & 0xFF))]
            assert got == bus.registers, f"registers {[(k, a, b) for k, (a, b) in enumerate(zip(got, bus.registers)) if a != b][:4]}"
            assert not await chip.read(0, ERR) & 0xF
        chip.report.clean()
        return share.percent()


async def spi_rate(dut, case, period, **how):
    for mode in (0, 3):
        for ppm in (100, -100):
            why = await verdict(spi_sweep(dut, case, period, mode, ppm, seed=mode + 2 + (ppm > 0), **how))
            if why:
                return f"mode {mode}, {ppm} ppm: {why}"


# ---------------------------------------------------------------- I2S receiver

async def i2s_duplex(dut, clocks, duty=.5, ppm=0, phase=0, frames=12):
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
        share = Share(chip, programs[0])
        watch = chip.spawn(share.run())
        heard = await device.exchange(sent, lead_frames=0)
        watch.cancel()
        await delay(3_000)
        head = await chip.read(0, lib.RX_HEAD)
        assert head == 4 * frames, f"{head} words, not {4 * frames}"
        got = lib.unpack_frames(await chip.read(0, lib.RX_RING, head))
        assert got == sent, f"received: {sum(a != b for a, b in zip(got, sent))} wrong frames"
        assert heard == back, f"sent: {sum(a != b for a, b in zip(heard, back))} wrong frames"
        return share.percent()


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
        return await i2s_duplex(dut, clocks, duty, ppm, phase)
    tests, lib = example("i2s", "protocol"), example("i2s", "i2s")
    board, unit = Board(), case in ("wires", "logic")
    program = assemble(i2s.one_rate(clocks) if case == "thread" else {"any": i2s.any_rate, "wires": i2s.wires, "logic": i2s.logic}[case]())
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
        share = Share(chip, program)
        watch = chip.spawn(share.run())
        await delay(20 + phase)
        await device.exchange(sent, lead_frames=2)
        watch.cancel()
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
        return share.percent()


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
    program = assemble(eth10.thread(clocks) if case == "thread" else eth10.wires())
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
        share, taken = Share(chip, program), 0
        for n, size in enumerate(sizes):
            await delay(time.random.random() * 100)
            frame, words = tests.message(size, n + seed), []
            sending, watch = chip.spawn(station.send(frame)), chip.spawn(share.run())
            while True:
                done = sending.done()
                if done:
                    watch.cancel()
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
        return share.percent()


async def eth_example(dut, ppm, chip_ppm, sizes=(64, 65, 300), seed=1):
    """The interface of today receives. The chip checks the CRC."""
    tests, lib = example("eth10", "protocol"), example("eth10", "eth10")
    rig = tests.Rig(dut, chip_ppm=chip_ppm, ppm=ppm, jitter=8.0, longest_receive=max(sizes), pages=1)
    rig.time = Timebase(ppm, 8.0, seed=seed)
    busy(rig.board)
    async with rig:
        share = Share(rig.chip, assemble_file(lib.HERE / "eth10.s"))
        for n, size in enumerate(sizes):
            frame = tests.message(size, n + seed)
            watch = rig.chip.spawn(share.run())
            await rig.station.send(frame)
            watch.cancel()
            assert await rig.taken() == [frame[:-4]], f"frame {n} of {size} bytes"
        await rig.healthy()
        return share.percent()


async def eth_rate(dut, case, clocks, seeds=3, **how):
    for seed in range(1, seeds + 1):
        for ppm in (0, 100, -100):
            why = await verdict(eth_receive(dut, case, clocks, ppm, -ppm, seed=seed, **how))
            if why:
                return f"{ppm} ppm, seed {seed}: {why}"


# ---------------------------------------------------------------- CAN

async def can_talk(dut, case, clocks, sample=None, node_ppm=0, chip_ppm=0, seed=1, frames=None, send=True):
    """Frames in both directions with a node of verif/devices/can, at 1 Mbit/s and with `clocks` of the chip for each bit."""
    if case == "example":
        return await can_today(dut, clocks, node_ppm, chip_ppm)
    tests = example("can", "protocol")
    frames = frames or [*tests.SAMPLES, tests.STUFFED]
    board = Board()
    unit = case == "wires"
    program = assemble(can.program(clocks, sample, unit))
    board.thread(0, program, data={word: 0 for word in range(16)} | can.table(program))
    if unit:
        can.line_unit(board, HERE)
    busy(board)
    async with Chip(dut, {"uio0": 0}, hz=clocks * 1_000_000, ppm=chip_ppm) as chip:
        chip.pull("uio0", rise_ns=20)
        timing = can_device.Timing(rate=1_000_000)
        node = can_device.Node(chip.wire("uio0", 0), Timebase(node_ppm, seed=seed), timing)
        checker = can_device.Checker(chip.wire("uio0"), Timebase(), chip.report, timing, 0)
        chip.spawn(checker.run())
        await chip.load(board)
        await delay(20_000 + seed * 13.7)
        share = Share(chip, program)
        watch = chip.spawn(share.run())
        for n, frame in enumerate(frames):
            result = await with_timeout(node.attempt(frame), 300, "us")
            assert result == "sent", f"frame {n}: {result} {node.errors}"
            await delay(2_000)
            assert await chip.read(0, can.HEAD) == n + 1, f"frame {n} did not arrive"
            got = can.unpack(await chip.read(0, can.SLOTS + n % 8 * can.SLOT, 11))
            assert got == (frame.identifier, frame.data, frame.extended, frame.remote, frame.dlc), f"frame {n}: {got}"
            await delay(8_000 + 7.3 * n)
        watch.cancel()
        for n, frame in enumerate(frames if send else ()):
            wire, _ = can_device.encode(frame)
            listen = chip.spawn(node.attempt())
            await chip.write(0, can.LIST, can.pack(wire[:-9]))      # up to the delimiter of the CRC
            await chip.write(0, can.REQUEST, 1)
            result = await with_timeout(listen, 300, "us")
            assert result == "received" and node.received[-1] == frame, f"sent {n}: {result} {node.errors}"
            await delay(14_000)
            assert await chip.read(0, can.SENT) == n + 1, f"sent {n}: no answer seen"
        chip.report.clean()
        assert not node.errors and not await chip.read(0, ERR) & 0xF
        return share.percent()


async def can_faults(dut, case, clocks, sample, node_ppm=0, chip_ppm=0):
    """Frames of the node with a fault of each kind: six dominant bits of the chip for each, no frame kept, and the next good one is."""
    tests = example("can", "protocol")
    board = Board()
    program = assemble(can.program(clocks, sample, case == "wires"))
    board.thread(0, program, data={word: 0 for word in range(16)} | can.table(program))
    if case == "wires":
        can.line_unit(board, HERE)
    busy(board)
    async with Chip(dut, {"uio0": 0}, hz=clocks * 1_000_000, ppm=chip_ppm) as chip:
        chip.pull("uio0", rise_ns=20)
        timing, used, flags = can_device.Timing(rate=1_000_000), chip.wire("uio0").used, []
        node = can_device.Node(chip.wire("uio0", 0), Timebase(node_ppm), timing)
        chip.spawn(can_device.Checker(chip.wire("uio0"), Timebase(), chip.report, timing, 0).run())
        await chip.load(board)
        await delay(20_000)

        async def watch():
            """How long the chip drives the bus each time."""
            start = None
            while True:
                await used.value_change
                driven = int(used.value) >> 4 != 0
                if driven and start is None:
                    start = get_sim_time("ns")
                elif not driven and start is not None:
                    flags.append(get_sim_time("ns") - start)
                    start = None
        chip.spawn(watch())
        for n, (fault, frame) in enumerate((fault, frame) for fault in tests.FAULTS for frame in (tests.SAMPLES[1], tests.SAMPLES[5])):
            flags.clear()
            result = await with_timeout(node.attempt(frame, fault=fault), 300, "us")
            await delay(30_000)
            assert result not in ("sent", "received") and any(5_500 < length < 6_500 for length in flags), f"{fault}: {result} {flags}"
            assert [await chip.read(0, can.FLAGS), await chip.read(0, can.HEAD)] == [n + 1, 0], fault
            chip.report.expect(fault)
            chip.report.violations.clear()
        assert await node.attempt(tests.SAMPLES[0]) == "sent"
        await delay(20_000)
        assert await chip.read(0, can.HEAD) == 1
        assert not await chip.read(0, ERR) and not await chip.read(0, ERR2)
        chip.report.clean()


async def can_today(dut, clocks, node_ppm, chip_ppm):
    """The controller of today, as `talk` of its tests, with its two busy neighbours."""
    tests = example("can", "protocol")
    lib = tests.can
    lib.bit_time = lambda hz, rate: (clocks, clocks - clocks // 4, clocks // 4)             # it refuses less than 60
    rig = tests.Rig(dut, hz=clocks * 1_000_000, chip_ppm=chip_ppm, node_ppm=(node_ppm,))
    busy(rig.board)
    frames = [*tests.SAMPLES, tests.STUFFED]
    async with rig:
        share = Share(rig.chip, assemble_file(lib.HERE / "can.s"))
        watch = rig.chip.spawn(share.run())
        for n, frame in enumerate(frames):
            result = await with_timeout(rig.nodes[0].attempt(frame), 300, "us")
            assert result == "sent", f"frame {n}: {result} {rig.nodes[0].errors}"
            await delay(8_000 + 7.3 * n)
            if n % 3 == 2:
                await rig.expect(*frames[n - 2:n + 1])
        watch.cancel()
        for frame in frames:
            listen = rig.chip.spawn(rig.nodes[0].attempt())
            await rig.give(frame)
            result = await with_timeout(listen, 300, "us")
            assert result == "received" and rig.nodes[0].received[-1] == frame, f"sent: {result}"
            await delay(14_000)
        rig.chip.report.clean()
        await rig.healthy()
        return share.percent()


async def can_rate(dut, case, clocks, sample=None):
    for node_ppm, chip_ppm in ((0, 0), (6250, -100), (-6250, 100)):
        for seed in (1, 2):
            why = await verdict(can_talk(dut, case, clocks, sample, node_ppm, chip_ppm, seed))
            if why:
                return f"node {node_ppm} ppm, seed {seed}: {why}"
        why = case != "example" and await verdict(can_faults(dut, case, clocks, sample, node_ppm, chip_ppm))
        if why:
            return f"node {node_ppm} ppm, faults: {why}"


# ---------------------------------------------------------------- USB low speed

async def usb_talk(dut, case, clocks=40, ppm=0, host_ppm=0):
    """Enumeration, reports, NAK, the lights and a refused request, with the USB host and the checker of verif/devices/usb.
    The line has 1.5 Mbit/s. `clocks` of the chip for each bit."""
    tests, lib = example("usb", "protocol"), example("usb", "usb")
    dev, hz = tests.dev, clocks * 1_500_000
    DEVICE, CONFIG, REPORT = tests.DEVICE, tests.CONFIG, tests.REPORT
    if case == "example":
        tests.HARDWARE = False
        lib.HZ_MIN = tests.usb.HZ_MIN = 0
        async with tests.Bus(dut, ppm=ppm, host_ppm=host_ppm, jitter=0.3, skew=0.099, hz=hz, neighbours=True) as bus:
            share = Share(bus.chip, assemble_file(lib.HERE / "usb.s", pins={"DM": "uio1"}, defines={
                "N_REQUESTS": lib.N_FIXED + len(bus.device.descriptors), "N_CONFIGURED": len(lib.CONFIGURED)}))
            bus.chip.spawn(share.run())
            want = bus.device.descriptors
            assert await bus.enumerate() == (want[DEVICE], want[CONFIG])
            assert await bus.host.request(REPORT, 200) == want[REPORT]
            await bus.deliver(tests.KEY)
            assert await bus.host.transaction(dev.IN, 1, bus.host.toggle) is None
            await bus.good()
            assert not bus.host.retries, f"{bus.host.retries} retries"
            assert bus.turns()[1] <= 6.5, f"an answer after {bus.turns()[1]:.1f} bits"
            return share.percent()
    board, unit = Board(), case == "wires"
    program = assemble(usb.program(clocks, unit))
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
        await delay(20_000)
        chip.spawn(work())
        share = Share(chip, program)
        chip.spawn(share.run())
        assert await host.enumerate() == (want[DEVICE], want[CONFIG]), "descriptors"
        assert await host.request(REPORT, 200) == want[REPORT], "report descriptor"
        for report in (tests.KEY, tests.NO_KEY, bytes(range(248, 256))):
            ready = chip.spawn(computer.report(report))
            await host.sleep_ms(2)
            await ready
            got = await host.transaction(dev.IN, 1, host.toggle)
            assert got == report, f"report {got}"
            host.toggle ^= 1
        assert await host.transaction(dev.IN, 1, host.toggle) is None
        await host.request((0x0921, 0x0200, 0), data=b"\x02")
        assert computer.lights == 2
        await host.refused((0x0600, 0x0100, 0))
        if unit:                                            # only a right CRC16 has an ACK
            await host.send(dev.token(dev.SETUP, 5, 0))
            await delay(2 * dev.BIT)
            await host.silent(dev.data(0, bytes.fromhex("8008000000000100")), fault="CRC16")
            chip.report.violations = [broken for broken in chip.report.violations if broken.rule != "CRC16"]
            await host.sleep_ms(1)
            assert await chip.read(0, usb.BAD) == 1, "the wrong CRC16"
        chip.report.clean()
        assert not host.retries, f"{host.retries} retries"
        seen = tests.Bus.turns(SimpleNamespace(checker=checker, op=None))
        assert seen[1] <= 6.5, f"an answer after {seen[1]:.1f} bits"
        assert not await chip.read(0, ERR) & 0xF
        return share.percent()


async def usb_rate(dut, case, clocks=40):
    for ppm, host_ppm in ((0, 0), (14900, -500), (-14900, 500)):
        why = await verdict(with_timeout(usb_talk(dut, case, clocks, ppm, host_ppm), 60, "ms"))
        if why:
            return f"chip {ppm} ppm: {why}"


# ---------------------------------------------------------------- the table

# protocol: the sweep over clocks and phases, one plain transfer for the free share, and for each case the highest rate and the
# next step, which has to fail. All in clocks of the chip for one bit, but SPI in ns for one clock of SCK. `example` is the one of
# examples/, pushed past what its driver promises.
TABLE = {
    "uart_receive": (uart_rate, uart_receive, {"thread": ((10.01,), (10,)), "wires": ((8,), (7,)), "logic": ((3,), (2,)), "example": ((7,), (6,))}),
    "uart_send": (uart_send_rate, uart_send, {"thread": ((8,), (7,)), "wires": ((2,), (1,)), "example": ((7,), (6,))}),
    "spi_target": (spi_rate, spi_sweep, {"thread": ((376,), (374,)), "known": ((270,), (266,)), "example": ((193,), (192,))}),
    "i2s_receive": (i2s_rate, i2s_receive, {"thread": ((7.87,), (7.8,)), "any": ((14.9,), (14.8,)), "wires": ((2.95,), (2.92,)),
                                            "logic": ((2.95,), (2.92,)), "example": ((9.5,), (9.4,))}),
    "can": (can_rate, can_talk, {"thread": ((56, 16), (52, 16)), "wires": ((52, 16), (48, 16)), "example": ((60,), (56,))}),
    "eth10_receive": (eth_rate, eth_receive, {"thread": ((18.79,), (18.54,)), "wires": ((6,), (5.9,)), "example": ((6,), None)}),
    "usb_low_speed": (usb_rate, usb_talk, {"thread": ((36,), (32,)), "wires": ((36,), (32,)), "example": ((34,), (33,))}),
}


def limit(protocol, case):
    async def run(dut):
        sweep, once, cases = TABLE[protocol]
        good, bad = cases[case]
        seeds = {"seeds": 6} if protocol == "eth10_receive" and case == "thread" else {}
        why = await sweep(dut, case, *good, **seeds)
        assert not why, f"at {good[0]}: {why}"
        why, free = "the clock and the rate are fixed", await once(dut, case, *good)
        words = Share.words
        if bad:
            why = await sweep(dut, case, *bad, **seeds)
            assert why, f"{bad[0]} passes too, so {good[0]} is not the limit"
        print(f"WITHOUT {protocol} {case}: {good[0]} passes, {bad[0] if bad else '-'} fails ({why[:70]}), thread free {free} %, "
              f"{words} program words", flush=True)
    run.__name__ = run.__qualname__ = f"{protocol}_{case}"
    return run


for protocol_ in TABLE:
    for case_ in TABLE[protocol_][2]:
        globals()[f"{protocol_}_{case_}"] = cocotb.test()(limit(protocol_, case_))


@cocotb.test()
async def uart_receive_rough(dut):
    """The new receivers at their highest rate."""
    for case in ("thread", "wires", "logic"):
        for peer_ppm in (0, 23_000, -25_000):
            why = await verdict(uart_rough(dut, case, TABLE["uart_receive"][2][case][0][0], peer_ppm))
            assert not why, f"{case}, peer {peer_ppm} ppm: {why}"


@cocotb.test()
async def spi_target_stops(dut):
    """Another distance from the select to SCK does no harm. A stop of SCK in a transfer: the thread alone loses an edge while it looks
    at the select, if the stop is long. The example takes any."""
    for case, period, short in (("thread", 376, 500), ("known", 270, 1_300), ("example", 200, 30_000)):
        for mode in (0, 3):
            for how in ({"lead": 20 if case != "example" else 50}, {"lead": 900, "lag": 700}, {"stops": (0, short)}):
                why = await verdict(spi_sweep(dut, case, period, mode, 100, rounds=6, seed=3, check=False, **how))
                assert not why, f"{case}, mode {mode}, {how}: {why}"
        if case != "example":
            why = await verdict(spi_sweep(dut, case, period, 0, 100, rounds=6, seed=3, stops=(900, 9_000)))
            assert why, f"{case}: no stop does harm"


@cocotb.test()
async def i2s_receive_late(dut):
    """What the logic gives: at 6 clocks for a bit SD and WS may come 30 ns after the falling edge of SCK, and a half frame of another length costs a frame or two."""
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
