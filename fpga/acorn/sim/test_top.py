"""Tests of top.sv through its JTAG port and its four wires. The host side is acorn.py, as on the Pi; the other end
of the wires are the device models of verif/devices.

The JTAG adapter here does what the bit-banging drivers of OpenOCD do: TDO is read while TCK is low, before the rise.
TCK_NS is its period. Every test has the seed that moves the phase of TCK against the clock of the chip."""
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import cocotb
from cocotb.task import bridge, resume
from cocotb.triggers import Timer

import acorn
import selftest
from common import delay, pin, set_wire, settle
from devices.i2c.device import I2cController
from devices.uart.device import UartConfig, UartReceiver, UartTransmitter
from i2c import I2cSensor
from i2c import add as add_i2c
from quartet import isa
from quartet.board import Board
from uart import Uart
from uart import add as add_uart

HZ = int(os.getenv("HZ", "30000000"))      # clock of the chip: run.py builds top.sv for it
J2, K2, J5, H5 = range(4)                  # numbers of the wires: GPIO14, GPIO15, GPIO3, GPIO4


class Jtag:
    def __init__(self, dut, tck_ns=1000, seed=1):
        self.dut, self.half = dut, tck_ns / 2
        self.random = random.Random(seed)
        self.ir = None

    async def clock(self, tms, tdi=0):
        self.dut.tck.value = 0
        self.dut.tms.value = tms
        self.dut.tdi.value = tdi
        await delay(self.half)
        tdo = self.dut.tdo.value
        self.dut.tck.value = 1
        await delay(self.half)
        return tdo

    async def start(self):
        await delay(500 + self.random.random() * 20)        # the MMCM locks, and the phase of this seed
        for tms in (1, 1, 1, 1, 1, 0):
            await self.clock(tms)
        return self

    async def shift(self, value, bits):
        """From Exit of the walk to Shift, out again to Idle. Returns what came out."""
        result = 0
        for i in range(bits):
            tdo = await self.clock(int(i == bits - 1), value >> i & 1)
            result |= int(tdo) << i
        await self.clock(1)
        await self.clock(0)
        return result

    async def irscan(self, instruction):
        for tms in (1, 1, 0, 0):
            await self.clock(tms)
        await self.shift(instruction, 6)

    async def scan_async(self, ir, data, bits):
        if ir != self.ir:
            await self.irscan(ir)
            self.ir = ir
        for tms in (1, 0, 0):
            await self.clock(tms)
        result = await self.shift(data, bits)
        await Timer(1, "ns")
        self.dut.tck.value = 0
        return result

    def scan(self, ir, data, bits):
        """For acorn.Card, from a thread started with bridge()."""
        return resume(self.scan_async)(ir, data, bits)


async def setup(dut, tck_ns=1000, seed=1):
    await settle()
    for n in range(4):
        set_wire(dut.bus, n, pull=1)
    jtag = await Jtag(dut, tck_ns, seed).start()
    return jtag, acorn.Card(jtag.scan)


def load(card, board, previous=None):
    plan = board.plan() if previous is None else board.plan(previous=previous)
    plan.apply(card.link)


@cocotb.test()
async def test_host_port(dut):
    """ID, SIZE, a burst and the write checksum, with three lengths of TCK. Seed 1."""
    for tck_ns in (2000, 1000, 667):
        jtag, card = await setup(dut, tck_ns)

        def check():
            card.status()
            card.clear()
            card.link.write(isa.CHIP, isa.CHIP_HERR, 1)
            assert card.link.read_word(isa.CHIP, isa.CHIP_ID) == isa.ID_VALUE
            assert card.link.read_word(isa.CHIP, isa.CHIP_SIZE) == 0x0102       # 2 clusters, 16 LUTs
            words = [random.Random(2).randrange(0x10000) for _ in range(64)]
            for cluster in (0, 1):
                card.link.write(cluster, isa.data_address(0), words)
                assert card.link.read(cluster, isa.data_address(0), 64) == words
            card.link.write(isa.CHIP, isa.CHIP_SUM, 0)
            card.link.write(0, isa.data_address(1), words)
            assert card.link.read_word(isa.CHIP, isa.CHIP_SUM) == sum(words) & 0xFFFF
            assert card.link.read_word(isa.CHIP, isa.CHIP_HERR) == 0

        await bridge(check)()
        dut._log.info("TCK of %d ns: the host port answers", tck_ns)


@cocotb.test()
async def test_tck_too_fast(dut):
    """Negative control: with a TCK of 60 ns, under the 4 clocks of each half, the ID must not come out."""
    jtag, card = await setup(dut, tck_ns=60)
    try:
        answer = await bridge(card.link.read_word)(isa.CHIP, isa.CHIP_ID)
    except Exception as error:                      # noqa: BLE001 - also an unknown bit on TDO
        dut._log.info("as expected: %s", error)
    else:
        assert answer != isa.ID_VALUE


@cocotb.test()
async def test_wires_released(dut):
    """After configuration, after clear() and for a wire taken away nobody drives a wire: a pull of 0 reads 0."""
    jtag, card = await setup(dut)

    async def released(expected):
        for n in range(4):
            set_wire(dut.bus, n, pull=0)
        await delay(2000)
        for n in range(4):
            set_wire(dut.bus, n, pull=1)
        await delay(100)
        for n in range(4):
            set_wire(dut.bus, n, pull=0)
        await delay(100)
        # wires.v keeps the last level of its devices, which are off here: a high wire is one that top.sv drives
        got = [int(dut.bus.pin[n].w.value) for n in range(4)]
        for n in range(4):
            set_wire(dut.bus, n, pull=1)
        assert got == expected, (got, expected)

    def high():
        card.link.write(isa.CHIP, isa.CHIP_PIN0 + 8, 0x400)     # uo0 starts at level 1

    await released([0, 0, 0, 0])
    await bridge(card.clear)()
    await released([0, 0, 0, 0])
    await bridge(high)()
    await bridge(card.wire)("H5", "uo0")
    await released([0, 0, 0, 1])                                # the negative control: a driven wire is seen
    await bridge(card.wire)("H5", "uo0", open_drain=True)
    await released([0, 0, 0, 0])
    await bridge(card.wire)("H5", "uo0")
    await bridge(card.wire)("H5", None)
    await released([0, 0, 0, 0])


def uart_and_sensor(board, baud, hz):
    add_uart(board, threads=(0,), baud=baud, pins=("uio0", "ui3"), hz=hz)
    add_i2c(board, role="target", threads=(2,), address=0x2B, registers=b"\x12\x34\x56\x78", hz=hz)


def wire_up(card):
    card.clear()
    card.wire("J2", "ui3")                  # GPIO14, the Pi transmits
    card.wire("K2", "uio0")                 # GPIO15, the Pi receives
    card.wire("J5", "uio3")                 # GPIO3, SCL
    card.wire("H5", "uio2")                 # GPIO4, SDA


def pi_uart(dut, baud):
    config = UartConfig(baud=baud)
    sends = UartTransmitter(pin(dut.bus, J2, 0), config)
    sends.idle()
    return sends, UartReceiver(pin(dut.bus, K2), config)


def pi_i2c(dut):
    master = I2cController(pin(dut.bus, H5, 0), pin(dut.bus, J5, 0), mode="standard")
    master.idle()
    return master


async def exchange(dut, card, uart, baud, sends, receives, count, seed):
    """count random bytes each way, both at once."""
    data = random.Random(seed)
    to_pi = bytes(data.randrange(256) for _ in range(count))
    to_chip = bytes(data.randrange(256) for _ in range(count))

    async def listen():
        return await receives.receive_n(count)

    heard = cocotb.start_soon(listen())
    talk = cocotb.start_soon(sends.send_bytes(to_chip, gap_ns=1000))
    await bridge(uart.send)(to_pi)
    frames = await heard
    await talk
    assert bytes(f.data for f in frames) == to_pi, "chip to Pi"
    assert all(f.framing_ok for f in frames)
    got = await bridge(uart.receive)(count)
    assert bytes(f.data for f in got) == to_chip, "Pi to chip"
    assert not any(f.framing or f.parity or f.lost for f in got)
    dut._log.info("UART at %d baud: %d bytes each way", baud, count)


@cocotb.test()
async def test_uart_and_i2c(dut):
    """examples/uart and the I2C sensor at the same time, each on two of the four wires. Seed 3."""
    jtag, card = await setup(dut, tck_ns=667, seed=3)
    baud = 115_200
    board = Board()
    uart_and_sensor(board, baud, await bridge(lambda: card.hz)())
    sends, receives = pi_uart(dut, baud)
    master = pi_i2c(dut)

    def start():
        wire_up(card)
        load(card, board)
        return Uart(card.link), I2cSensor(card.link, thread=2)

    uart, sensor = await bridge(start)()

    async def read_registers(first, count):
        result = await master.transfer(0x2B, [first], read=count)
        assert result.data is not None and len(result.data) == count, result
        return bytes(result.data)

    registers = cocotb.start_soon(read_registers(0, 4))
    await exchange(dut, card, uart, baud, sends, receives, 16, seed=3)
    assert await registers == b"\x12\x34\x56\x78"
    await bridge(sensor.set)(0, 2500)
    assert await read_registers(0, 2) == (2500).to_bytes(2, "big")
    result = await master.transfer(0x2B, [10, 0xAB])
    assert await bridge(sensor.read)(10, 1) == b"\xab", result
    dut._log.info("I2C: registers read, set by the host, written by the controller")
    errors = await bridge(card.link.read_word)(0, isa.sys_address("ERR"))
    assert errors == 0, hex(errors)

    # Negative control: the same without J2 and H5. The bytes do not arrive (ui3 falls to its virtual level, 0, which the
    # UART takes as a break), and the sensor does not answer.
    await bridge(card.wire)("J2", None)
    await bridge(card.wire)("H5", None)
    await sends.send_bytes(b"\x55\xAA")
    await delay(500_000)
    stray = await bridge(uart.receive)()
    assert all(f.framing and f.data == 0 for f in stray), stray
    assert not (await master.transfer(0x2B, [0], read=2)).data


@cocotb.test()
async def test_replace_one(dut):
    """The sensor is replaced by another one while the UART receives a stream that must arrive whole. Seed 4."""
    jtag, card = await setup(dut, tck_ns=667, seed=4)
    baud = 9600
    old = Board()
    hz = await bridge(lambda: card.hz)()
    assert hz == HZ
    uart_and_sensor(old, baud, hz)
    new = old.copy()
    new.drop_thread(2)
    new.drop_pin("uio2")
    new.drop_pin("uio3")
    add_i2c(new, role="target", threads=(2,), address=0x2C, registers=b"\xC0\xDE", hz=hz)
    sends, receives = pi_uart(dut, baud)
    master = pi_i2c(dut)

    def start():
        wire_up(card)
        load(card, old)
        return Uart(card.link)

    uart = await bridge(start)()
    sent = bytes(random.Random(4).randrange(256) for _ in range(60))
    talk = cocotb.start_soon(sends.send_bytes(sent))
    await delay(2_000_000)
    assert not talk.done()
    await bridge(load)(card, new, old)
    assert not talk.done(), "the stream ended before the replacement did: no proof"
    await talk
    got = await bridge(uart.receive)(len(sent))
    assert bytes(f.data for f in got) == sent and not any(f.framing or f.lost for f in got)
    assert (await master.transfer(0x2C, [0], read=2)).data == [0xC0, 0xDE]
    assert not (await master.transfer(0x2B, [0], read=2)).data
    dut._log.info("replaced under a stream of %d bytes at %d baud", len(sent), baud)


@cocotb.test()
async def test_selftest(dut):
    """Stages of sw/demo_board/selftest.py that use the pins, through the virtual pins of USER2. Seed 5."""
    stages = tuple(os.getenv("STAGES", "host,registers,pins,deadline,mail").split(","))
    jtag, card = await setup(dut, tck_ns=667, seed=5)

    def run():
        card.clear()
        return selftest.run(card.link, card.pins, quick=True, stages=stages, chip_hz=card.hz, log=dut._log.info)

    results = await bridge(run)()
    wrong = {name: entry["errors"][:5] for name, entry in results.items() if not entry["ok"]}
    assert not wrong, wrong


async def bitbang(dut, server, deaf=False):
    """The TAP of the simulation behind the remote_bitbang adapter of one OpenOCD, until it leaves. deaf: an error on
    purpose, TDO is always 0."""
    connection, _ = server.accept()
    connection.settimeout(900)                  # an OpenOCD that nobody speaks to would stop the test for good
    running = True
    while running:
        for char in connection.recv(4096).decode() or "Q":
            if char in "01234567":
                level = int(char)
                dut.tck.value, dut.tms.value, dut.tdi.value = level >> 2, level >> 1 & 1, level & 1
                await delay(500)
            elif char == "R":
                connection.sendall(b"1" if str(dut.tdo.value) == "1" and not deaf else b"0")
            elif char == "Q":
                running = False
                break
    connection.close()


@cocotb.test(skip=not os.getenv("OPENOCD"))
async def test_openocd(dut):
    """The way of the Pi with a real OpenOCD (image quartet-openocd:1, see Dockerfile.openocd): acorn.OpenOcd and
    acorn.Card drive the TAP of the simulation through the remote_bitbang adapter. OPENOCD=1 runs it."""
    await settle()
    for n in range(4):
        set_wire(dut.bus, n, pull=1)
    await delay(500)
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(120)
    failed, seen = [], []

    def pi():                                   # an ordinary thread: it only talks to sockets
        try:
            adapter = ["bindto 0.0.0.0", "adapter driver remote_bitbang", "remote_bitbang host host.docker.internal",
                       "remote_bitbang port %d" % server.getsockname()[1]]
            port = acorn.free_port()
            command = ("docker", "run", "--rm", "-p", "127.0.0.1:%d:%d" % (port, port), "quartet-openocd:1", "openocd")
            ocd = acorn.OpenOcd(port=port, command=command, adapter=adapter)
            try:
                card = acorn.Card(ocd.scan, ocd.scans)
                card.status()
                card.clear()
                assert card.link.read_word(isa.CHIP, isa.CHIP_ID) == isa.ID_VALUE
                words = [random.Random(6).randrange(0x10000) for _ in range(40)]
                card.link.write(1, isa.data_address(0), words)
                assert card.link.read(1, isa.data_address(0), 40) == words
                card.wire("K2", "uo0")
                assert card.status()["control"] >> acorn.C_ON == 2 and card.hz == HZ
                start = card.link.time(0)           # the self-test needs both readings in one line of Tcl
                before, after = card.pins.timed_drive("ui3", 1)
                assert start < before < after < card.link.time(0), (start, before, after)
                assert card.status()["control"] >> acorn.C_LEVEL + 8 & 1 == 1
                seen.append(True)
            finally:
                ocd.close()
        except BaseException as error:          # noqa: BLE001 - the test reports it
            failed.append(error)

    thread = threading.Thread(target=pi, daemon=True)
    thread.start()
    await bitbang(dut, server)
    thread.join(60)
    assert seen and not failed, failed
    server.close()


ACORN = Path(acorn.__file__).resolve().parent
LINK = """import acorn
link = acorn.link()
print("ID 0x%04X" % link.read_word(7, 0))
"""
WORDS = """import random
from quartet import isa
from rpi import Pi
card, close = Pi().open_card()
card.scan.__self__.socket.settimeout(3000)          # the simulation takes minutes for what the Pi does in a second
rng = random.Random(100)
words = [rng.randrange(0x10000) for _ in range(1024)]
try:
    card.link.write(0, isa.data_address(0), words)
    back = card.link.read(0, isa.data_address(0), 1024)
    print("%d of 1024 words of seed 100 equal" % sum(a == b for a, b in zip(words, back)))
finally:
    close()
"""


LEAVE_FLASH = """import acorn
with acorn.open_board() as card:
    card.flash(True)
    print("flash %(flash_on)d %(flash_ready)d" % card.status())
"""


@cocotb.test(skip=not os.getenv("OPENOCD"))
async def test_cli(dut):
    """The command line of acorn.py, acorn.link() and the card of fpga/acorn/pi/rpi.py, each as a process of its own,
    unchanged. shims/ stands for sudo, gpiodetect, pinctrl and openocd; the openocd there reaches the TAP of the
    simulation. Negative control: with TDO dead `acorn.py id` fails. STAGES chooses the stages of the self-test, host alone without it. OPENOCD=1 runs it."""
    await settle()
    for n in range(4):
        set_wire(dut.bus, n, pull=1)
    await delay(500)
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(120)
    root = ACORN.parents[1]
    with tempfile.TemporaryDirectory() as folder:
        notes = Path(folder, "shims.log")
        env = dict(os.environ, SHIM_LOG=str(notes), BITBANG_PORT=str(server.getsockname()[1]),
                   PATH=str(Path(__file__).resolve().parent / "shims") + os.pathsep + os.environ["PATH"],
                   PYTHONPATH=os.pathsep.join(map(str, (root / "sw", root / "sw/demo_board", ACORN, ACORN / "pi"))))

        async def run(*argv, deaf=False, **extra):
            result = []

            def process():
                result.append(subprocess.run([sys.executable, "-B", *argv], env=dict(env, **extra), cwd=folder,
                                             capture_output=True, text=True, timeout=3000))

            thread = threading.Thread(target=process, daemon=True)
            thread.start()
            await bitbang(dut, server, deaf)
            thread.join(60)
            assert result and bool(result[0].returncode) == deaf, result and (result[0].stdout, result[0].stderr)
            said = (result[0].stderr.strip().splitlines() or [""])[-1] if deaf else result[0].stdout.strip()
            dut._log.info("%s: %s", " ".join(argv)[-60:], said)
            return said

        def control(text):
            return int(text.split("control ")[1], 16)

        command = str(ACORN / "acorn.py")
        text = await run(command, "id")
        assert text.startswith("clock %d Hz, chip ID 0x5112, SIZE 0x0102, control " % HZ), text     # wires may be left
        assert "ID 0x5112" in await run("-c", LINK, QUARTET_WIRES="K2=uo0,J2=ui3")
        wired = control(await run(command, "id")) >> acorn.C_ON & 15
        assert wired == 0b0011, "QUARTET_WIRES connected %s" % bin(wired)          # J2 is bit 0, K2 bit 1
        stages = os.getenv("STAGES", "host").split()
        text = await run(command, "selftest", *stages)
        assert "FAIL" not in text, text
        assert control(await run(command, "id")) >> acorn.C_ON & 15 == 0, "selftest leaves a wire connected"
        assert "1024 of 1024 words of seed 100 equal" in await run("-c", WORDS)
        assert await run("-c", LEAVE_FLASH) == "flash 1 1"          # a program that ends with the flash in hand
        assert int(dut.dut.flash_released.value) == 0
        assert "are released" in await run(command, "release")
        assert int(dut.dut.flash_released.value) == 1
        said = await run(command, "id", deaf=True)
        assert "openocd" in said or "bitstream" in said, said
        seen = notes.read_text().splitlines()
        for line in ("adapter gpio tck 11 -chip 15", "adapter gpio tms 8 -chip 15", "adapter gpio tdi 10 -chip 15",
                     "adapter gpio tdo 9 -chip 15", "pinctrl set 8 ip pd", "pinctrl set 11 ip pd"):
            assert line in seen, (line, seen)
    server.close()
