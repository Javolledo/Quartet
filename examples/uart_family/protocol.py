"""Tests of the family on one chip, with two busy neighbours. The other end is the UART device model of
verif/devices/uart, off by the clock error that each standard allows.

UART_FAMILY_SITE=<site-packages with pynmea2> adds the tests in which that library reads and judges."""
import importlib
import os
import sys
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time

import samples
import uart_family as lib
from bench import Chip
from common import Timebase, delay
from devices.uart import device
from quartet.asm import assemble
from quartet.board import Board

sys.path.extend(filter(None, [os.environ.get("UART_FAMILY_SITE")]))


try:
    pynmea2 = importlib.import_module("pynmea2")
except ImportError:
    pynmea2 = None
RTL = os.getenv("CHIP") == "rtl"                # only three short tests there
TX, RX = "uio0", "ui3"
# never stops: every turn an instruction, most of them on the bus of the data memory. The pin moves every 27 us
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


def neighbours(board):
    for thread, pin in ((1, "uo5"), (3, "uo6")):
        board.thread(thread, assemble(NEIGHBOUR, pins={"OUT": pin}))


class Inverted:
    """A wire seen through an inverter, for the lines that idle low."""

    def __init__(self, wire):
        self.w = wire

    def read(self):
        return 1 - self.w.read()

    def drive(self, value):
        self.w.drive(1 - int(value))

    def release(self):
        self.w.release()

    async def wait_level(self, level, timeout_ns=None):
        return await self.w.wait_level(1 - level, timeout_ns)

    def rising(self):
        return self.w.falling()

    def falling(self):
        return self.w.rising()

    def change(self):
        return self.w.change()


class Bench:
    """The chip with one protocol on thread 0, the neighbours, a sender and a listener."""

    def __init__(self, chip, baud, *, data_bits=8, parity="none", stop_bits=1, ppm=0, jitter_ns=0.0,
                 inverted=False, tx=TX, rx=RX):
        self.chip, self.board = chip, Board()
        self.cfg = device.UartConfig(baud=baud, data_bits=data_bits, parity=parity, stop_bits=stop_bits)
        self.inverted = inverted
        for name in {tx, rx}:
            chip.pull(name, int(not inverted))
        wrap = Inverted if inverted else (lambda wire: wire)
        self.tx_wire = wrap(chip.wire(tx))
        self.rx_wire = wrap(chip.wire(rx, 0))
        self.peer = device.UartTransmitter(self.rx_wire, self.cfg, Timebase(ppm=ppm, jitter_ns=jitter_ns))
        self.listener = device.UartReceiver(wrap(chip.wire(tx)), self.cfg, Timebase(ppm=ppm))
        if tx != rx:
            self.peer.idle()

    async def load(self, make_host):
        neighbours(self.board)
        await self.chip.load(self.board)
        self.port_host = await self.chip.host(make_host)
        await delay(30_000)

    async def run(self, function):
        return await self.chip.host(lambda _: function(self.port_host))

    def hear(self, count, timeout_ms=400):
        return self.chip.spawn(self.listener.receive_n(count, timeout_ns=timeout_ms * 1e6))


def good(frames, want):
    assert bytes(f.data for f in frames) == bytes(want), bytes(f.data for f in frames).hex()
    assert all(f.framing_ok and f.parity_ok for f in frames), [f for f in frames if not f.framing_ok]


def chip_for(dut, **routes):
    return Chip(dut, routes or {TX: 0, RX: 1}, ppm=100)


# -- MIDI -----------------------------------------------------------------------------------------------------------
async def midi_bench(chip, ppm):
    bench = Bench(chip, 31_250, ppm=ppm, jitter_ns=500)
    lib.add_midi(bench.board, pins=(TX, RX))
    await bench.load(lambda link: lib.Midi(link))
    return bench


@cocotb.test(skip=RTL)
async def midi_out(dut):
    async with chip_for(dut) as chip:
        bench = await midi_bench(chip, ppm=10_000)
        want = samples.midi_stream()
        heard = bench.hear(len(want))
        await bench.run(lambda midi: midi.send(*samples.MIDI_MESSAGES, between=samples.MIDI_BETWEEN))
        good(await heard, want)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def midi_in(dut):
    async with chip_for(dut) as chip:
        bench = await midi_bench(chip, ppm=-10_000)
        stream = samples.midi_stream()
        await bench.peer.send_bytes(stream)
        await delay(500_000)
        got = await bench.run(lambda midi: midi.read())
        assert got == samples.midi_in_order(), got
        chip.report.clean()


@cocotb.test(skip=RTL)
async def midi_in_spoilt(dut):
    """One message has a byte without its stop bit: it is dropped, and what follows is not."""
    async with chip_for(dut) as chip:
        bench = await midi_bench(chip, ppm=-10_000)
        await bench.peer.send_bytes([0x90, 60, 100, 0x90, 61, 5], inject_at={1: device.UartErrorInjection(
            framing_error=True)})
        await delay(500_000)
        got = await bench.run(lambda midi: midi.read())
        assert got == [lib.note_on(1, 61, 5)], got
        chip.report.clean()


@cocotb.test(skip=RTL)
async def midi_in_cut(dut):
    """Any status byte but those of real time ends a system exclusive: both messages come. F9 and FD are not defined:
    they are ignored, and the running status stays."""
    async with chip_for(dut) as chip:
        bench = await midi_bench(chip, ppm=10_000)
        await bench.peer.send_bytes([0xF0, 1, 0xF8, 2, 0x90, 60, 96, 61, 0xF9, 0xFD, 97])
        await delay(500_000)
        got = await bench.run(lambda midi: midi.read())
        assert got == [b"\xF8", b"\xF0\x01\x02", lib.note_on(1, 60, 96), lib.note_on(1, 61, 97)], got
        chip.report.clean()


# -- DMX512 ---------------------------------------------------------------------------------------------------------
async def edges(wire, seen):
    while True:
        await wire.change()
        seen.append((get_sim_time("ns"), wire.read()))


async def dmx_controller_run(dut, packets, slots=64):
    async with chip_for(dut) as chip:
        bench = Bench(chip, 250_000, stop_bits=2, ppm=20_000)
        port = lib.add_dmx_controller(bench.board, slots=slots, pin=TX)
        await bench.load(lambda link: lib.DmxController(link, port))
        seen = []
        chip.spawn(edges(chip.wire(TX), seen))
        total = sum(len(data) + 2 for _, data in packets)              # one 0x00 of the break, and the start code
        heard = bench.hear(total)
        for code, data in packets:
            await bench.run(lambda dmx: dmx.send(data, code))
        await bench.run(lambda dmx: dmx.flush())
        frames = await heard
        at = 0
        for code, data in packets:
            packet = frames[at:at + len(data) + 2]
            assert packet[0].data == 0 and not packet[0].framing_ok and packet[0].is_break, packet[0]
            good(packet[1:], bytes((code,)) + data)
            at += len(data) + 2
        lows = [(t0, t1 - t0) for (t0, v0), (t1, _) in zip(seen, seen[1:]) if v0 == 0 and t1 - t0 > 80_000]
        triples = zip(seen, seen[1:], seen[2:])
        highs = [t2 - t1 for (t0, v0), (t1, _), (t2, _) in triples if v0 == 0 and t1 - t0 > 80_000]
        starts = [t for t, _ in lows]
        assert len(lows) == len(packets) and all(abs(length - 132_000) < 100 for _, length in lows), lows
        assert all(mark >= 12_000 for mark in highs), highs
        assert all(b - a >= 1_204_000 for a, b in zip(starts, starts[1:])), starts
        chip.report.clean()


@cocotb.test()
async def dmx_controller(dut):
    await dmx_controller_run(dut, samples.DMX_PACKETS)


@cocotb.test(skip=RTL)
async def dmx_controller_512(dut):
    await dmx_controller_run(dut, [(0, samples.slots(512, 9))], slots=512)


@cocotb.test(skip=RTL)
async def dmx_lamp(dut):
    """Breaks of 88 us and marks of 8 us, the least that a receiver has to take, from a controller 2 % slow."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, 250_000, stop_bits=2, ppm=-20_000)
        lib.add_dmx_lamp(bench.board, pin=RX, out=TX)
        await bench.load(lambda link: lib.DmxLamp(link, address=20, channels=5))
        wide = samples.slots(512, 7)

        async def controller(packets):
            for code, data in packets:
                start = get_sim_time("ns")
                await bench.peer.send_break(bits=22, recovery_bits=2)
                await bench.peer.send_bytes(bytes((code,)) + data)
                await delay(max(1_210_000 - (get_sim_time("ns") - start), 1))     # break to break: 1,204 us at least

        async def lamp(packets):
            sender = chip.spawn(controller(packets))
            found = []
            while not sender.done():
                found += await bench.run(lambda dmx: dmx.read())
                await delay(200_000)
            await delay(100_000)
            return found + await bench.run(lambda dmx: dmx.read())

        got = await lamp(samples.DMX_PACKETS + [(0, wide)])
        want = [data[19:24] for code, data in samples.DMX_PACKETS if code == 0] + [wide[19:24]]
        assert got == want, got
        chip.report.clean()


@cocotb.test(skip=RTL)
async def dmx_lamp_spoilt(dut):
    """A slot without its stop bit before the channels of the lamp: that packet gives nothing."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, 250_000, stop_bits=2)
        lib.add_dmx_lamp(bench.board, pin=RX, out=TX)
        await bench.load(lambda link: lib.DmxLamp(link, address=20, channels=5))
        await bench.peer.send_break(bits=22, recovery_bits=2)
        await bench.peer.send_bytes(bytes(30), inject_at={10: device.UartErrorInjection(framing_error=True,
                                                                                        stop_bits=1)})
        await delay(200_000)
        got = await bench.run(lambda dmx: dmx.read())
        assert got == [], got
        chip.report.clean()


@cocotb.test(skip=RTL)
async def dmx_lamp_last_slots(dut):
    """The last three channels of a full universe: the computer has to keep up with 512 slots without a pause."""
    async with chip_for(dut) as chip:
        bench = Bench(chip, 250_000, stop_bits=2, ppm=20_000)
        lib.add_dmx_lamp(bench.board, pin=RX, out=TX)
        await bench.load(lambda link: lib.DmxLamp(link, address=510, channels=3))
        data = samples.slots(512, 11)

        async def controller():
            for _ in range(2):
                await bench.peer.send_break(bits=22, recovery_bits=2)
                await bench.peer.send_bytes(b"\0" + data)
        sender = chip.spawn(controller())
        found = []
        while not sender.done():
            found += await bench.run(lambda dmx: dmx.read())
        found += await bench.run(lambda dmx: dmx.read())
        assert found == [data[-3:]] * 2, found
        chip.report.clean()


# -- SBUS -----------------------------------------------------------------------------------------------------------
async def sbus_bench(chip, ppm, period_ms=None):
    bench = Bench(chip, 100_000, parity="even", stop_bits=2, ppm=ppm, jitter_ns=100, inverted=True)
    port = lib.add_sbus(bench.board, pins=(TX, RX), period_ms=period_ms)
    await bench.load(lambda link: lib.Sbus(link, port))
    return bench


@cocotb.test(skip=RTL)
async def sbus_out(dut):
    """Three frames, one every 7 ms (58 words of 120 us)."""
    async with chip_for(dut) as chip:
        bench = await sbus_bench(chip, ppm=20_000, period_ms=7)
        heard = bench.hear(75)
        for frame in samples.SBUS_FRAMES:
            await bench.run(lambda sbus: sbus.send(*frame))
        frames = await heard
        good(frames, b"".join(lib.sbus_bytes(f) for f in samples.SBUS_FRAMES))
        periods = [frames[25 * i].start_ns - frames[25 * i - 25].start_ns for i in (1, 2)]
        assert all(abs(p - 6_960_000) < 2_000 for p in periods), periods
        print("SBUS periods", [round(p / 1e6, 4) for p in periods], "ms", flush=True)
        await bench.run(lambda sbus: sbus.flush())
        chip.report.clean()


@cocotb.test()
async def sbus_in(dut):
    async with chip_for(dut) as chip:
        bench = await sbus_bench(chip, ppm=-20_000)
        for frame in samples.SBUS_FRAMES:
            await bench.peer.send_bytes(lib.sbus_bytes(frame))
            await delay(4_000_000)
        got = await bench.run(lambda sbus: sbus.read())
        assert got == samples.SBUS_FRAMES, got
        chip.report.clean()


@cocotb.test(skip=RTL)
async def sbus_in_spoilt(dut):
    """A parity error, a frame joined in its middle, and then a good one."""
    async with chip_for(dut) as chip:
        bench = await sbus_bench(chip, ppm=-20_000)
        spoilt = lib.sbus_bytes(samples.SBUS_FRAMES[0])
        await bench.peer.send_bytes(spoilt, inject_at={7: device.UartErrorInjection(parity_error=True)})
        await delay(4_000_000)
        await bench.peer.send_bytes(spoilt[5:])                          # joined in the middle of a frame
        await delay(4_000_000)
        await bench.peer.send_bytes(spoilt)
        await delay(1_000_000)
        got = await bench.run(lambda sbus: (sbus.read(), sbus.bad))
        assert got == ([samples.SBUS_FRAMES[0]], 1), got
        chip.report.clean()


# -- Modbus RTU -----------------------------------------------------------------------------------------------------
def adu(server, pdu):
    body = bytes((server,)) + pdu
    crc = 0xFFFF
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    return body + bytes((crc & 0xFF, crc >> 8))


async def modbus_bench(chip, ppm, make_host):
    bench = Bench(chip, 19_200, parity="even", ppm=ppm, jitter_ns=500)
    port = lib.add_modbus(bench.board, pins=(TX, RX))
    await bench.load(lambda link: make_host(link, port))
    return bench


async def modbus_server_run(dut, spoil):
    async with chip_for(dut) as chip:
        bench = await modbus_bench(chip, -20_000, lambda link, port: lib.ModbusServer(
            link, port, samples.MODBUS_SERVER, holding=samples.MODBUS_HOLDING, inputs=samples.MODBUS_INPUTS,
            coils=samples.MODBUS_COILS))

        async def ask(data, answer):
            heard = bench.hear(len(answer)) if answer else None
            await bench.peer.send_bytes(data)
            sent = get_sim_time("ns")
            await delay(3_000_000)                                       # 3.5 characters are 2 ms
            await bench.run(lambda server: server.poll())
            if answer:
                frames = await heard
                good(frames, answer)
                assert frames[0].start_ns - sent > 3.5 * 11 * bench.cfg.bit_ns, frames[0].start_ns - sent

        if not spoil:
            for request, reply in samples.MODBUS_TRANSACTIONS:
                await ask(adu(samples.MODBUS_SERVER, request), adu(samples.MODBUS_SERVER, reply))
            chip.report.clean()
            return
        request, reply = samples.MODBUS_REFUSAL
        await ask(adu(samples.MODBUS_SERVER, request), adu(samples.MODBUS_SERVER, reply))
        before = len(bench.listener.frames)
        spoilt = bytearray(adu(samples.MODBUS_SERVER, bytes((6, 0, 0, 0, 0))))
        spoilt[4] ^= 1
        for silent in (bytes(spoilt), adu(samples.MODBUS_SERVER + 1, bytes((3, 0, 0, 0, 1))),
                       adu(0, bytes((6, 0, 7, 0x55, 0xAA)))):
            chip.spawn(bench.listener.receive_frame(timeout_ns=100e6))
            await ask(silent, b"")
        holding = await bench.run(lambda server: server.holding)
        assert holding == samples.MODBUS_HOLDING[:7] + [0x55AA], holding
        assert len(bench.listener.frames) == before, "an answer to a request that wants none"
        chip.report.clean()


@cocotb.test(skip=RTL)
async def modbus_server(dut):
    await modbus_server_run(dut, spoil=False)


@cocotb.test(skip=RTL)
async def modbus_server_spoilt(dut):
    """A wrong CRC and another address get no answer and change nothing. A broadcast is obeyed and not answered."""
    await modbus_server_run(dut, spoil=True)


async def modbus_client_run(dut, spoil):
    async with chip_for(dut) as chip:
        bench = await modbus_bench(chip, 20_000, lib.ModbusClient)

        async def server(request, reply):
            frames = await bench.listener.receive_n(len(request), timeout_ns=100e6)
            good(frames, request)
            await delay(2_500_000)
            await bench.peer.send_bytes(reply)

        if not spoil:
            for request, reply in samples.MODBUS_TRANSACTIONS:
                task = chip.spawn(server(adu(samples.MODBUS_SERVER, request), adu(samples.MODBUS_SERVER, reply)))
                got = await bench.run(lambda client: client.request(samples.MODBUS_SERVER, request))
                assert got == reply, got
                await task
            chip.report.clean()
            return
        request, reply = samples.MODBUS_REFUSAL
        task = chip.spawn(server(adu(samples.MODBUS_SERVER, request), adu(samples.MODBUS_SERVER, reply)))

        def read_too_far(client):
            try:
                client.read_holding_registers(samples.MODBUS_SERVER, 100, 1)
            except lib.ModbusError as error:
                return error.code
        assert await bench.run(read_too_far) == 2
        await task
        spoilt = bytearray(adu(samples.MODBUS_SERVER, samples.MODBUS_TRANSACTIONS[0][1]))
        spoilt[3] ^= 4
        task = chip.spawn(server(adu(samples.MODBUS_SERVER, samples.MODBUS_TRANSACTIONS[0][0]), spoilt))

        def refused(client):
            try:
                client.read_holding_registers(samples.MODBUS_SERVER, 0, 3)
            except lib.ModbusError as error:
                return str(error)
        text = await bench.run(refused)
        assert text and "bad answer" in text, text
        await task
        chip.report.clean()


@cocotb.test(skip=RTL)
async def modbus_client(dut):
    await modbus_client_run(dut, spoil=False)


@cocotb.test(skip=RTL)
async def modbus_client_spoilt(dut):
    """An answer with one bit changed is refused."""
    await modbus_client_run(dut, spoil=True)


MODBUS_ANSWERS = dict(ok=(True, "06 0000 dead"), other_server=(True, "06 0000 dead"), echo=(False, "06 0001 dead"),
                      echo_many=(False, "10 0000 0001"), short=(False, "03 02 1234"), long_count=(False, "03 04 1234"),
                      bits=(False, "01 01 05"))


@cocotb.test(skip=RTL)
@cocotb.parametrize(case=list(MODBUS_ANSWERS))
async def modbus_client_checks(dut, case):
    """A good frame that is no answer to the request. Of another server: the client waits on, and the right one comes
    2.6 ms later. The echo of a write or the byte count of a read does not fit: ModbusError."""
    right, answer = MODBUS_ANSWERS[case]
    answer = bytes.fromhex(answer)
    function = answer[0]
    request = bytes.fromhex({1: "01 0000 000a", 3: "03 0000 0002", 6: "06 0000 dead",
                             16: "10 0000 0002 04 0001 0002"}[function])
    async with chip_for(dut) as chip:
        bench = await modbus_bench(chip, 0, lib.ModbusClient)

        async def server():
            good(await bench.listener.receive_n(len(request) + 3, timeout_ns=100e6), adu(1, request))
            for who in (2, 1) if case == "other_server" else (1,):
                await delay(2_600_000)
                await bench.peer.send_bytes(adu(who, answer))

        def ask(client):
            call = {1: lambda: client.read_coils(1, 0, 10), 3: lambda: client.read_holding_registers(1, 0, 2),
                    6: lambda: client.write_register(1, 0, 0xDEAD), 16: lambda: client.write_registers(1, 0, [1, 2])}
            try:
                call[function]()
            except lib.ModbusError as error:
                return str(error)
        task = chip.spawn(server())
        text = await bench.run(ask)
        assert (text is None) == right, text
        await task
        chip.report.clean()


@cocotb.test(skip=RTL)
async def modbus_client_deadline(dut):
    """Another server never stops. The time for the answer goes on: the client gives up all the same."""
    async with chip_for(dut) as chip:
        bench = await modbus_bench(chip, 0, lib.ModbusClient)

        async def others():
            while True:
                await bench.peer.send_bytes(adu(2, b"\x06\0\0\0\1"))
                await delay(2_600_000)
        chip.spawn(others())

        def ask(client):
            client.line.patience = 40
            try:
                client.write_register(1, 0, 1)
            except lib.ModbusError as error:
                return str(error)
        before = get_sim_time("ns")
        text = await bench.run(ask)
        assert "does not answer" in text and get_sim_time("ns") - before < 60e6, text
        chip.report.clean()


@cocotb.test(skip=RTL)
@cocotb.parametrize(silence_us=[1_940, 1_975])
async def modbus_server_noise(dut, silence_us):
    """A byte of noise before a good write. 3.5 characters are 2,005 us, and the chip cuts at 1,953: see README.md."""
    async with chip_for(dut) as chip:
        bench = await modbus_bench(chip, 0, lambda link, port: lib.ModbusServer(link, port, 1, holding=[0]))
        await bench.peer.send_bytes(b"\x55")
        await delay(silence_us * 1_000)
        await bench.peer.send_bytes(adu(1, b"\x06\0\0\xDE\xAD"))
        await delay(3_000_000)
        got = await bench.run(lambda server: (server.poll(), server.holding))
        assert got == ((1, [0xDEAD]) if silence_us > 1_953 else (0, [0])), got


# -- NMEA 0183 ------------------------------------------------------------------------------------------------------
def sentence(body):
    return b"$%s*%02X\r\n" % (body.encode(), lib.nmea_checksum(body.encode()))


async def nmea_bench(chip, baud, ppm):
    bench = Bench(chip, baud, ppm=ppm, jitter_ns=500)
    port = lib.add_nmea(bench.board, baud=baud, pins=(TX, RX))
    await bench.load(lambda link: lib.Nmea(link, port))
    return bench


async def nmea_talker_run(dut, baud, judged=False):
    async with chip_for(dut) as chip:
        bench = await nmea_bench(chip, baud, ppm=20_000)
        want = b"".join(map(sentence, samples.NMEA_BODIES))
        heard = bench.hear(len(want))
        for body in samples.NMEA_BODIES:
            await bench.run(lambda nmea: nmea.send(body))
        frames = await heard
        good(frames, want)
        if judged:
            lines = bytes(f.data for f in frames).decode("ascii").split("\r\n")[:-1]
            read = [pynmea2.parse(line, check=True) for line in lines]
            assert [m.render(checksum=False)[1:] for m in read] == samples.NMEA_BODIES, read
            print("pynmea2 read from the chip:", *(repr(m)[:60] for m in read), sep="\n  ", flush=True)
        chip.report.clean()


async def nmea_listener_run(dut, baud, judged=False):
    """The last sentence has one character changed on the way: its checksum does not fit."""
    async with chip_for(dut) as chip:
        bench = await nmea_bench(chip, baud, ppm=-20_000)
        want = [sentence(body)[:-2].decode() for body in samples.NMEA_BODIES]
        if judged:                                                       # the other end is the library
            want = [str(pynmea2.parse("$" + body)) for body in samples.NMEA_BODIES]
        spoilt = bytearray(sentence(samples.NMEA_BODIES[0]))
        spoilt[10] ^= 1
        for line in want:
            await bench.peer.send_bytes(line.encode() + b"\r\n")
        await bench.peer.send_bytes(bytes(spoilt))
        await delay(20e9 / baud)
        got, bad = await bench.run(lambda nmea: (nmea.read(), nmea.bad))
        assert got == want and bad == 1, (got, bad)
        if judged:
            read = [pynmea2.parse(line, check=True) for line in got]
            assert [m.render(checksum=False)[1:] for m in read] == samples.NMEA_BODIES, read
            try:
                pynmea2.parse(bytes(spoilt).decode().strip(), check=True)
                raise AssertionError("pynmea2 takes the spoilt sentence")
            except pynmea2.ChecksumError:
                print("pynmea2 reads what the chip received, and refuses the spoilt sentence", flush=True)
        chip.report.clean()


@cocotb.test(skip=RTL)
@cocotb.parametrize(baud=[4_800, 38_400])
async def nmea_talker(dut, baud):
    await nmea_talker_run(dut, baud)


@cocotb.test(skip=RTL)
@cocotb.parametrize(baud=[4_800, 38_400])
async def nmea_listener(dut, baud):
    await nmea_listener_run(dut, baud)


@cocotb.test(skip=RTL or pynmea2 is None)
@cocotb.parametrize(baud=[4_800, 38_400])
async def nmea_talker_pynmea2(dut, baud):
    await nmea_talker_run(dut, baud, judged=True)


@cocotb.test(skip=RTL or pynmea2 is None)
@cocotb.parametrize(baud=[4_800, 38_400])
async def nmea_listener_pynmea2(dut, baud):
    await nmea_listener_run(dut, baud, judged=True)


@cocotb.test(skip=RTL)
async def nmea_listener_strict(dut):
    """What IEC 61162-1, 7.4, wants a listener to find, each with the right checksum: a character that is not allowed, a
    wrong length of the address, and no CR LF. Before them, good ones: of a manufacturer, and one of 82 characters."""
    async with chip_for(dut) as chip:
        bench = await nmea_bench(chip, 38_400, ppm=0)
        fine = [sentence("PGRMZ,93,f,3"), sentence("GPTXT," + "~" * 70), sentence("HCHDG,1^F8,,,,")]
        longest = sentence("PGRM," + "A" * 71)
        wrong = [longest[:-2] + b"xx", sentence("GPHDG,12\0.0,,,,"), sentence("GPHDG,12\x7F,,,,"),
                 sentence("GHDG,120.0,,,,"), sentence("GPSHDG,120.0,,,,"), sentence("PGR,1")]
        assert len(longest) == len(fine[1]) == 82
        for line in fine + wrong + fine[:1]:
            await bench.peer.send_bytes(line)
        await delay(1_000_000)
        got = await bench.run(lambda nmea: (nmea.read(), nmea.bad))
        assert got == ([line[:-2].decode() for line in fine + fine[:1]], len(wrong)), got
        chip.report.clean()


@cocotb.test()
async def slow_fabric(dut):
    """uart_slow.v both ways, one after the other, in a short run that also suits the RTL: 7,200 baud."""
    async with chip_for(dut) as chip:
        bench = await nmea_bench(chip, 7_200, ppm=20_000)
        want = sentence("PXYZ,1")
        heard = bench.hear(len(want))
        await bench.run(lambda nmea: nmea.send("PXYZ,1"))
        good(await heard, want)
        await delay(2_000_000)
        await bench.peer.send_bytes(want)
        await delay(2_000_000)
        assert await bench.run(lambda nmea: nmea.read()) == [want[:-2].decode()]
        chip.report.clean()


@cocotb.test(skip=RTL)
async def readme(dut):
    """The use in README.md, as written."""
    code = (Path(__file__).parent / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with chip_for(dut) as chip:
        bench = Bench(chip, 250_000, stop_bits=2)
        frames = bench.hear(1 + 1 + 3)
        await chip.host(lambda link: exec(code, {"link": link}))
        got = await frames
        assert got[0].is_break, got[0]
        good(got[1:], [0, 255, 0, 128])
        await delay(2_000_000)
        chip.report.clean()


# -- SDI-12 ---------------------------------------------------------------------------------------------------------
async def sdi_bench(chip, role, ppm):
    bench = Bench(chip, 1_200, data_bits=7, parity="even", ppm=ppm, jitter_ns=2_000, inverted=True, tx=TX, rx=TX)
    port = lib.add_sdi12(bench.board, role=role, pin=TX)
    host = lib.Sdi12Recorder if role == "recorder" else lib.Sdi12Sensor
    await bench.load(lambda link: host(link, port))
    return bench


@cocotb.test(skip=RTL)
async def sdi12_recorder(dut):
    """The sensor of the test drives the same wire, 10 ms after it heard the command."""
    async with chip_for(dut, **{TX: 0}) as chip:
        bench = await sdi_bench(chip, "recorder", ppm=20_000)
        seen = []
        chip.spawn(edges(bench.tx_wire, seen))

        async def sensor(command, reply):
            brk = await bench.listener.receive_frame(timeout_ns=200e6)
            assert brk.data == 0 and not brk.framing_ok, brk
            frames = await bench.listener.receive_n(len(command), timeout_ns=100e6)
            good(frames, command.encode())
            await delay(10_000_000)
            await bench.peer.send_bytes(reply.encode() + b"\r\n")
            bench.rx_wire.release()

        for command, reply in samples.SDI_EXCHANGES:
            task = chip.spawn(sensor(command, reply))
            got = await bench.run(lambda recorder: recorder.command(command))
            assert got == reply, got
            await task
        lows = [t1 - t0 for (t0, v0), (t1, _) in zip(seen, seen[1:]) if v0 == 0 and t1 - t0 > 10e6]
        marks = [t2 - t1 for (t0, v0), (t1, _), (t2, _) in zip(seen, seen[1:], seen[2:]) if v0 == 0 and t1 - t0 > 10e6]
        assert len(lows) == 3 and all(12e6 < t < 20e6 for t in lows), lows     # seen through the inverter
        assert all(t >= 8.33e6 for t in marks), marks
        chip.report.clean()


@cocotb.test(skip=RTL)
async def sdi12_sensor(dut):
    async with chip_for(dut, **{TX: 0}) as chip:
        bench = await sdi_bench(chip, "sensor", ppm=-20_000)

        async def recorder(command, inject=None):
            await bench.peer.send_break(bits=16, recovery_bits=10)       # 13.3 ms and 8.33 ms
            await bench.peer.send_bytes(command.encode(), inject_at=inject)
            bench.rx_wire.release()
            await delay(3_000_000)

        for command, reply in samples.SDI_EXCHANGES:
            await recorder(command)
            got = await bench.run(lambda sensor: sensor.read())
            assert got == [(True, command)], got
            heard = bench.hear(len(reply) + 2)
            await bench.run(lambda sensor: sensor.reply(reply))
            good(await heard, reply.encode() + b"\r\n")
            await bench.run(lambda sensor: sensor.flush())
            await delay(5_000_000)
        chip.report.clean()


@cocotb.test(skip=RTL)
async def sdi12_sensor_spoilt(dut):
    async with chip_for(dut, **{TX: 0}) as chip:
        bench = await sdi_bench(chip, "sensor", ppm=0)

        async def recorder(command, inject):
            await bench.peer.send_break(bits=16, recovery_bits=10)
            await bench.peer.send_bytes(command.encode(), inject_at=inject)
            bench.rx_wire.release()
            await delay(3_000_000)

        await recorder("0M!", {1: device.UartErrorInjection(parity_error=True)})
        got = await bench.run(lambda sensor: (sensor.read(), sensor.bad))
        assert got == ([], 1), got
        chip.report.clean()


@cocotb.test(skip=RTL)
@cocotb.parametrize(case=["least", "restart", "others", "framing", "short_mark", "gap", "pieces"])
async def sdi12_sensor_rules(dut, case):
    """least: the shortest break and mark of the standard, with their tolerance. restart: a break cuts a command, and
    the next one is whole. others: another sensor answers, and then our command comes without a break. framing: a
    character without its stop bit. short_mark: 4.2 ms after the break and not 8.33. gap: 3 ms inside a command, and
    1.66 is the most. pieces: 11 ms, so that "M!" comes alone, which is no command for the sensor M."""
    async with chip_for(dut, **{TX: 0}) as chip:
        bench = await sdi_bench(chip, "sensor", ppm=0)

        async def send(data, gap_ms=0, inject=None, wake=(16, 10)):
            if wake:
                await bench.peer.send_break(bits=wake[0], recovery_bits=wake[1])
            await bench.peer.send_bytes(data, gap_ns=gap_ms * 1e6, inject_at=inject)

        async def read():
            bench.rx_wire.release()
            await delay(3_000_000)
            return await bench.run(lambda sensor: (sensor.read(), sensor.bad))

        want, bad = [(True, "0M!")], 0
        if case == "least":
            await send(b"0M!", gap_ms=1.66, wake=(14.4, 9.52))
        elif case == "restart":
            await send(b"0M")
            await send(b"0M!")
            bad = 1
        elif case == "others":
            await send(b"1M!")
            await delay(9_000_000)
            await send(b"10013\r\n", wake=None)
            await delay(20_000_000)
            await send(b"0M!", wake=None)
            want = [(True, "1M!"), (False, "0M!")]
        elif case == "pieces":
            await send(b"0")
            await delay(11_000_000)
            await send(b"M!", wake=None)
            want, bad = [], 2
        else:
            spoil = {1: device.UartErrorInjection(framing_error=case == "framing")}
            await send(b"0M!", gap_ms=3 * (case == "gap"), inject=spoil, wake=(16, 5 if case == "short_mark" else 10))
            want, bad = [], 1
        assert await read() == (want, bad)
        await delay(20_000_000)
        await send(b"0M!", wake=None)                   # the next try, 16.67 to 87 ms later and without a break
        assert await read() == ([(False, "0M!")], bad)
        chip.report.clean()


@cocotb.test(skip=RTL)
@cocotb.parametrize(case=["asleep", "spoilt", "dead", "awake"])
async def sdi12_recorder_retry(dut, case):
    """Standard 7.2. asleep: the sensor hears nothing before 99 ms after the break. spoilt: its first answer has a wrong
    parity. dead: no answer. awake: wake=False, and one command without a break is enough. The command goes again 16.67
    to 87 ms after the one before, and one comes later than 100 ms after the break. All that is done three times."""
    async with chip_for(dut, **{TX: 0}) as chip:
        bench = await sdi_bench(chip, "recorder", ppm=0)
        sent, breaks = [], []

        async def sensor():
            while True:
                frame = await bench.listener.receive_frame(timeout_ns=300e6)
                if not frame.framing_ok:
                    breaks.append(frame.start_ns + 20 * bench.cfg.bit_ns)       # its end
                    frame = await bench.listener.receive_frame()
                good([frame, await bench.listener.receive_frame()], b"0!")
                sent.append((frame.start_ns, get_sim_time("ns")))
                if case == "dead" or case == "asleep" and frame.start_ns - breaks[-1] < 99e6:
                    continue
                await delay(9_000_000)
                hurt = case == "spoilt" and len(sent) == 1
                await bench.peer.send_bytes(b"0\r\n", inject_at={0: device.UartErrorInjection(parity_error=hurt)})
                bench.rx_wire.release()
                if not hurt:
                    return

        def ask(recorder):
            try:
                return recorder.command("0!", wake=case != "awake")
            except TimeoutError:
                return None
        task = chip.spawn(sensor())
        got = await bench.run(ask)
        assert got == (None if case == "dead" else "0"), got
        counts = dict(asleep=(3, 1), spoilt=(2, 1), dead=(9, 3), awake=(1, 0))
        assert (len(sent), len(breaks)) == counts[case], (sent, breaks)
        silences = [(b[0] - a[1]) / 1e6 for a, b in zip(sent, sent[1:])]
        if case in ("asleep", "dead"):
            assert all(16.67 <= t <= 87 or case == "dead" and i % 3 == 2 for i, t in enumerate(silences)), silences
            assert sent[2][0] - breaks[0] > 100e6, sent
        if case != "dead":
            await task
        chip.report.clean()
