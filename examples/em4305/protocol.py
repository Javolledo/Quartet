"""Tests of EM4305 in both roles, against the models of models.py. The host computer's side is em4305.py."""
import os
from pathlib import Path
import random

import cocotb
from cocotb.simtime import get_sim_time

import em4305 as lib
from bench import Chip
from common import delay
from models import FieldWatch, ReaderModel, TagModel, table12, text_of
from quartet.board import Board

HERE = Path(__file__).parent
MODEL = os.environ.get("CHIP", "model") == "model"
model_only = not MODEL
COIL, DEMOD = lib.PINS["reader"]
FIELD, MOD = lib.PINS["tag"]
PASSWORD = 0x50415353
WORDS = {0: 0x12345678, 1: 0xC0FFEE01, 2: PASSWORD, 3: 0x80000001, 5: 0x0F1E2D3C, 6: 0xFFFFFFFF, 7: 0, 8: 0xA5C39687}


def words(**settings):
    return {**WORDS, **{n: 0x01010101 * n for n in range(9, 14)}, 4: lib.configuration(**settings), 14: 0x8000, 15: 0}


class ReaderBench:
    """The chip is the reader, with a tag in the field and a watcher of the field."""

    def __init__(self, chip, carrier=125_000, memory=None, tag=True, settings=None, **model):
        self.chip, self.carrier, self.settings = chip, carrier, settings or {}
        chip.pull(DEMOD, 0)
        self.watch = FieldWatch(chip.wire(COIL), chip.report, carrier)
        chip.spawn(self.watch.run())
        self.tag = TagModel(chip.wire(COIL), chip.wire(DEMOD, 0), memory or words(), report=chip.report, **model)
        if tag:
            chip.spawn(self.tag.run())

    async def load(self, board=None, decode=None, **more):
        lib.add(board := board or Board(), carrier=self.carrier, **more)
        await self.chip.load(board)
        self.port = await self.chip.host(lambda link: lib.Reader(link, **self.settings, **(decode or {})))

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.port, method)(*args))

    async def fails(self, error, method, *args):
        try:
            result = await self.host(method, *args)
        except error as caught:
            print(f"noticed: {type(caught).__name__}: {caught}", flush=True)
            return
        raise AssertionError(f"{method} did not notice: {result!r}")


class TagBench:
    """The chip is the tag, in the field of a reader model."""

    def __init__(self, chip, **model):
        self.chip = chip
        self.reader = ReaderModel(chip.wire(FIELD, 0), chip.wire(MOD), **model)
        chip.spawn(self.reader.run())
        chip.spawn(self.reader.watch())

    async def load(self, memory=None, board=None, **more):
        lib.add(board := board or Board(), role="tag", words=memory or words(), **more)
        await self.chip.load(board)
        self.port = await self.chip.host(lambda link: lib.Tag(link, **{k: v[0] for k, v in more.items() if k == "threads"}))
        await self.reader.power(True)

    async def host(self, method, *args):
        return await self.chip.host(lambda _: getattr(self.port, method)(*args))


@cocotb.test()
async def reader_reads(dut):
    """The chip reads a word, and the model of the chip also logs in before it, which is long for the RTL. The bits on
    the wire are those of the data sheet."""
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, 150_000, words(rate=8))
        await bench.load(decode={"rate": 8, "power_up_ms": 3})
        if MODEL:
            await bench.host("login", PASSWORD)
        assert await bench.host("read", 3) == WORDS[3]
        assert bench.tag.commands == [("login", None, PASSWORD, True), ("read", 3, None, True)][not MODEL:]
        assert bench.watch.frames == ["00011" + table12(PASSWORD), "0" + "1001" + "1100" + "00" + "0"][not MODEL:]
        chip.report.clean()


@cocotb.test()
async def tag_answers(dut):
    """The chip answers read, and on its model also a right and a wrong login."""
    async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
        bench = TagBench(chip, carrier=150_000)
        await bench.load(words(rate=8))
        assert await bench.reader.ask("read", 1, count=45, rate=8) == "00001010" + table12(WORDS[1])
        assert abs(bench.reader.pause / bench.reader.period - 73) < 2, bench.reader.pause
        if not MODEL:
            assert await bench.host("received") == [("read", 1, None, True)]
            return
        assert await bench.reader.ask("login", value=PASSWORD ^ 1 << 31, rate=8) == "00000001"
        assert await bench.reader.ask("login", value=PASSWORD, rate=8) == "00001010"
        assert await bench.host("received") == [("read", 1, None, True), ("login", None, PASSWORD ^ 1 << 31, False),
                                                ("login", None, PASSWORD, True)]


@cocotb.test(skip=model_only)
async def reader_commands(dut):
    """Every command, accepted and refused, with the default configuration of a new tag."""
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, memory=words(write_login=True, read_login=True))
        await bench.load()
        await bench.fails(lib.Refused, "write", 9, 1)
        await bench.fails(lib.NoAnswer, "write", 4, lib.configuration(code="manchester", rate=8))      # refused with the old code
        await bench.fails(lib.Refused, "read", 9)
        await bench.fails(lib.Refused, "login", 0)
        await bench.host("login", PASSWORD)
        await bench.host("write", 9, 0xDEADBEEF)
        assert await bench.host("read", 9) == 0xDEADBEEF
        await bench.host("write_bytes", 11, b"12345678")
        assert bench.tag.words[11] == 0x34333231 and await bench.host("read_bytes", 11, 7) == b"1234567"
        await bench.host("protect", 1 << 9)
        await bench.fails(lib.Refused, "write", 9, 2)
        await bench.fails(lib.Refused, "disable")
        new = lib.configuration(code="manchester", rate=64, last=6, disable=True, reader_first=True)
        await bench.host("write", 4, new)                       # the answer comes with the new code
        assert await bench.host("read", 9) == 0xDEADBEEF
        await bench.host("disable")
        await bench.fails(lib.NoAnswer, "read", 9)
        await bench.host("field", False)
        await bench.host("field", True)
        assert await bench.host("read", 4) == new
        names = [(name, good) for name, _, _, good in bench.tag.commands]
        assert names == [("write", False), ("write", False), ("read", False), ("login", False), ("login", True), ("write", True), ("read", True),
                         *[("write", True)] * 2, *[("read", True)] * 2, ("protect", True), ("write", False), ("disable", False), ("write", True), ("read", True),
                         ("disable", True), ("read", True)]
        assert not bench.tag.garbage
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("carrier", "code", "rate", "delayed", "tmono_us", "ring", "invert", "ppm"), [
    (125_000, "manchester", 8, 0, 20, 0, False, 100), (125_000, "biphase", 8, 4, 60, 13, False, -100),
    (100_000, "manchester", 64, 0, 60, 10, True, -100), (100_000, "biphase", 16, 0, 20, 13, True, 100),
    (150_000, "biphase", 32, 4, 60, 13, False, 100), (150_000, "manchester", 16, 4, 20, 0, True, -100),
    (134_200, "manchester", 32, 8, 40, 5, False, 0), (125_000, "biphase", 64, 8, 40, 5, True, 0),
    (125_000, "manchester", 40, 4, 40, 5, False, 0), (125_000, "biphase", 40, 8, 40, 5, False, 0)]))
async def reader_limits(dut, carrier, code, rate, delayed, tmono_us, ring, invert, ppm):
    """The ends of the data sheet: field, code, rate, Delayed ON, field stop detector 20 to 60 us. Also a coil that
    swings on, up to 2 us of jitter on each edge, and both polarities of the front end."""
    memory = words(code=code, rate=rate, delayed=delayed)
    async with Chip(dut, {COIL: 0, DEMOD: 1}, ppm=ppm) as chip:
        bench = ReaderBench(chip, carrier, memory, tmono_ns=tmono_us * 1000, ring=ring, invert=invert,
                            jitter=random.Random(rate), lag_ns=(1500, 500))
        await bench.load(decode={"code": code, "rate": rate, "delayed": delayed, "invert": invert})
        for number in (0, 6, 8):
            assert await bench.host("read", number) == memory[number]
        await bench.host("write", 10, 0x00FF55AA)
        assert bench.tag.words[10] == 0x00FF55AA
        assert await bench.host("read", 10) == 0x00FF55AA
        await bench.fails(lib.Refused, "read", 2)
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("carrier", "code", "delayed"), [(150_000, "biphase", 0), (100_000, "biphase", 4),
                                                     (100_000, "manchester", 0), (125_000, "manchester", 4)]), rate=lib.RATES)
async def reader_hurries(dut, carrier, code, delayed, rate):
    """Each command follows the one before without a pause, after every kind of answer and at every rate. The field
    stop has to wait for the end of the last bit of the answer: the model of the tag says AFTER-ANSWER if not."""
    memory = words(code=code, rate=rate, delayed=delayed, write_login=True)
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, carrier, memory)
        await bench.load(decode={"code": code, "rate": rate, "delayed": delayed})

        def refused(function, *args):
            try:
                function(*args)
            except lib.Refused:
                return True

        def talk(_):
            port = bench.port
            assert refused(port.write, 3, 1) and refused(port.login, 1)
            port.login(PASSWORD)
            assert port.read(8) == memory[8] and refused(port.read, 2)
            port.write(10, 0x80000001)
            assert port.read(10) == 0x80000001                     # the last bit of parity is a 1
            port.protect(1 << 10)
            assert refused(port.write, 10, 0) and refused(port.disable)
            assert len(port.send(lib.READ, 1)) == lib.ANSWER_BITS   # without saying how many bits
            return port.read(1)
        assert await chip.host(talk) == memory[1]
        pauses = bench.tag.pauses
        print(f"{carrier} Hz {code} RF/{rate}: field stop {min(pauses):.1f} to {max(pauses):.1f} periods after the answer",
              flush=True)
        assert len(pauses) == 11, pauses
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("code", "rate", "delayed", "invert"), [
    ("biphase", 32, 4, False), ("manchester", 64, 0, True), ("manchester", 8, 4, False), ("biphase", 8, 0, True)]))
async def reader_listens(dut, code, rate, delayed, invert):
    """The default read of 128 bits, like FDX-B. It begins anywhere."""
    memory = words(code=code, rate=rate, delayed=delayed)
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, memory=memory, invert=invert)
        await bench.load(decode={"code": code, "rate": rate, "delayed": delayed, "invert": invert})
        got = "".join(map(str, await bench.host("listen", 200)))
        message = bench.tag.message()
        assert len(message) == 128 and len(got) == 200 and got in message * 3, got
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize(code=["biphase", "manchester"], rate=[8], delayed=[4, 8, 0])
async def reader_listens_from_anywhere(dut, code, rate, delayed):
    """The chip begins to listen at 32 moments spread over four bits. Words with few and with many changes."""
    memory = {**words(code=code, rate=rate, delayed=delayed), 7: 0x55555555}
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, memory=memory)
        await bench.load(decode={"code": code, "rate": rate, "delayed": delayed})
        for step in range(32):
            await delay(rate * 8000 / 8 + 130 * step)
            got = "".join(map(str, await bench.host("listen", 24)))
            assert got in bench.tag.message() * 2, (step, got)


@cocotb.test(skip=model_only)
async def reader_bad_tags(dut):
    """No tag, a tag that waits for commands, a wrong parity and an answer that breaks off. Then a good one."""
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, tag=False, memory=words(rate=16, reader_first=True))
        await bench.load(decode={"rate": 16})
        await bench.fails(lib.NoAnswer, "read", 5)
        await bench.host("field", False)
        chip.spawn(bench.tag.run())
        await bench.host("field", True)
        await bench.fails(lib.NoAnswer, "listen", 64)
        for spoil in ("parity", "short"):
            bench.tag.spoil = spoil
            await bench.fails(lib.BadAnswer, "read", 5)
        bench.tag.spoil = None
        assert await bench.host("read", 5) == WORDS[5]
        chip.report.clean()


@cocotb.test(skip=model_only)
@cocotb.parametrize((("carrier", "code", "rate", "delayed", "zero", "stop", "rest"), [
    (100_000, "manchester", 8, 0, (18, 14), 20, 0), (100_000, "biphase", 64, 8, (18, 23), 55, 1),
    (150_000, "manchester", 8, 4, (18, 23), 55, 1), (150_000, "biphase", 32, 4, (16, 14), 20, 0),
    (150_000, "biphase", 16, 8, (20, 23), 200, 0), (125_000, "manchester", 64, 4, (18, 14), 55, 0),
    (134_200, "manchester", 40, 4, (18, 23), 55, 0), (134_200, "biphase", 40, 8, (18, 23), 55, 1),
    (125_625, "biphase", 32, 0, (30, 23), 55, 0)]))
async def tag_limits(dut, carrier, code, rate, delayed, zero, stop, rest):
    """A reader at both ends of the field, with the shortest and the longest stops, and a field that rests at 0 or 1."""
    memory = words(code=code, rate=rate, delayed=delayed)
    early = 0 if not delayed else {4: 16, 8: 8}[delayed] if rate == 40 else rate // delayed
    how = {"code": code, "rate": rate, "early": early}
    async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
        bench = TagBench(chip, carrier=carrier, zero=zero, stop=stop, rest=rest, jitter=random.Random(1))
        await bench.load(memory)
        for number in (0, 6, 8):
            assert await bench.reader.ask("read", number, count=45, **how) == "00001010" + table12(memory[number])
        periods = bench.reader.pause / bench.reader.period
        assert abs(periods - 73) < 2, periods
        assert await bench.reader.ask("write", 10, 0x00FF55AA, **how) == "00001010"
        assert abs(bench.reader.pause / bench.reader.period - 1352) < 3
        assert await bench.host("word", 10) == 0x00FF55AA
        assert await bench.reader.ask("read", 2, **how) == "00000001"
        assert await bench.host("word", 2) == PASSWORD


@cocotb.test(skip=model_only)
async def tag_margin(dut):
    """The tag works between two edges of the field. Above the 150 kHz of the data sheet: raises the field until it fails."""
    best = 0
    for carrier in (160_000, 170_000, 180_000, 190_000, 200_000, 250_000):
        async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
            bench = TagBench(chip, carrier=carrier)
            await bench.load(words(code="manchester", rate=8, delayed=4))
            how = {"code": "manchester", "rate": 8, "early": 2}
            try:
                assert await bench.reader.ask("write", 10, 0x00FF55AA, **how) == "00001010"
                assert abs(bench.reader.pause / bench.reader.period - 1352) < 3
                assert await bench.reader.ask("read", 10, count=45, **how) == "00001010" + table12(0x00FF55AA)
            except AssertionError as error:
                print(f"fails at {carrier} Hz: {str(error).splitlines()[0]}", flush=True)
                break
            best = carrier
    print(f"highest field that passes: {best} Hz", flush=True)
    assert best >= 180_000 and f"up to {best // 1000} kHz" in readme_text()


@cocotb.test(skip=model_only)
async def tag_commands(dut):
    """Login, protection, configuration and disable, as the data sheet says, and the records for the host."""
    async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
        bench = TagBench(chip)
        ask = bench.reader.ask
        good, bad = "00001010", "00000001"
        await bench.load(words(rate=16, write_login=True, read_login=True))
        steps = [("write", 9, 1, bad), ("protect", None, 1, bad), ("read", 9, None, bad), ("read", 0, None, good),
                 ("login", None, 5, bad), ("login", None, PASSWORD, good), ("write", 9, 0xDEADBEEF, good),
                 ("read", 9, None, good), ("write", 2, 77, good), ("write", 1, 1, bad), ("write", 14, 1, bad),
                 ("protect", None, 1 << 9, good), ("protect", None, 1 << 3, good), ("write", 9, 2, bad),
                 ("write", 3, 2, bad), ("write", 10, 3, good), ("disable", None, 0xFFFFFFFF, bad)]
        for name, address, value, expected in steps:
            got = await ask(name, address, value, rate=16)
            assert got == expected, (name, address, value, got)
        assert await bench.host("word", 9) == 0xDEADBEEF and await bench.host("word", 2) == 77
        assert {await bench.host("word", 14), await bench.host("word", 15)} == {0, 0x8000 | 1 << 9 | 1 << 3}
        seen = await bench.host("received")
        wanted = [(name, address, value, expected == good) for name, address, value, expected in steps][-16:]
        assert seen == wanted, [pair for pair in zip(seen, wanted) if pair[0] != pair[1]]
        # the field goes away: the login is lost
        await bench.reader.power(False)
        await bench.reader.power(True)
        assert await ask("write", 10, 4, rate=16) == bad
        assert await ask("login", value=77, rate=16) == good
        new = lib.configuration(code="manchester", rate=8, disable=True)
        how = {"code": "manchester", "rate": 8}
        assert await ask("write", 4, new, **how) == good        # the answer comes with the new code
        assert await ask("protect", None, 1 << 14, **how) == good
        assert await ask("protect", None, 1, **how) == bad
        assert await ask("disable", value=0xFFFFFFFE, **how) == bad
        assert await ask("disable", value=0xFFFFFFFF, timeout_ns=3_000_000, **how) is None
        assert await ask("read", 1, timeout_ns=3_000_000, **how) is None
        await bench.reader.power(False)
        await bench.reader.power(True)
        assert await ask("read", 4, count=45, **how) == good + table12(new)


@cocotb.test(skip=model_only)
async def tag_wrong_commands(dut):
    """A wrong parity in the code or a 1 at the start gives no message, and one in an argument the error pattern."""
    async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
        bench = TagBench(chip)
        await bench.load(words(rate=8, reader_first=True))
        for spoil in (0, 2, 4):
            # the rest of the command is new to the tag and may look like the start of another one: wait for its end
            got = await bench.reader.ask("read", 3, spoil=spoil, rate=8, timeout_ns=3_000_000)
            assert got not in ("00001010", "00000001"), (spoil, got)
            await delay(57 * 32 * 8000)
        await bench.host("received")
        for spoil in (5, 9, 11):
            assert await bench.reader.ask("read", 3, spoil=spoil, rate=8) == "00000001", spoil
        for spoil in (12, 20, 30, 47, 50, 56):
            assert await bench.reader.ask("write", 3, 0x12345678, spoil=spoil, rate=8) == "00000001", spoil
        assert await bench.host("word", 3) == WORDS[3]
        seen = await bench.host("received")
        assert [c.accepted for c in seen] == [False] * 9, seen
        assert await bench.reader.ask("read", 3, count=45, rate=8) == "00001010" + table12(WORDS[3])


@cocotb.test(skip=model_only)
@cocotb.parametrize((("code", "rate", "pigeon", "last"), [
    ("manchester", 8, False, 13), ("biphase", 32, False, 8), ("manchester", 64, True, 5), ("biphase", 16, False, 5)]))
async def tag_default_read(dut, code, rate, pigeon, last):
    """Words 5 to the last one again and again, or the 64 bits of a pigeon, from the end of the power-up."""
    memory = words(code=code, rate=rate, pigeon=pigeon, last=last)
    async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
        bench = TagBench(chip)
        bench.reader.sent = 0
        await bench.load(memory)
        message = text_of(memory[5]) + text_of(memory[6], 16) + text_of(memory[7], 16) if pigeon else \
            "".join(text_of(memory[n]) for n in range(5, last + 1))
        count = len(message) * 3 // 2
        await bench.reader.power(False)
        bench.reader.edges.clear()
        start = get_sim_time("ns")
        bench.reader.on = True
        # Manchester begins with the middle of the first 0: with a 1 first, half a bit earlier
        shift = rate // 2 if code == "manchester" and message[0] == "1" else 0
        got = await bench.reader.answer(count - 8, rate, code, early=shift)
        assert got == (message * 2)[:count], (got, message)
        assert abs((bench.reader.edges[0][0] - start) / 8000 - 412) < 34


@cocotb.test(skip=model_only)
async def both_on_one_chip(dut):
    """The reader on thread 3 and the tag on thread 0 of the same chip, in groups of their own, joined by two wires."""
    async with Chip(dut, {COIL: 0, FIELD: 0, DEMOD: 1, "uo1": 1}) as chip:
        watch = FieldWatch(chip.wire(COIL), chip.report)
        chip.spawn(watch.run())
        board = Board()
        lib.add(board, threads=(3,), group=2)
        lib.add(board, role="tag", words=words(rate=8), pins=(FIELD, "uo1"))
        await chip.load(board)

        def talk(link):
            reader, tag = lib.Reader(link, thread=3, rate=8), lib.Tag(link)
            reader.write(12, 0xCAFE0001)
            return reader.read(12), reader.read(3), tag.word(12), tag.received()
        *values, seen = await chip.host(talk)
        assert values == [0xCAFE0001, WORDS[3], 0xCAFE0001], values
        assert seen == [("write", 12, 0xCAFE0001, True), ("read", 12, None, True), ("read", 3, None, True)]
        chip.report.clean()


@cocotb.test(skip=model_only)
async def elsewhere(dut):
    """The reader in cluster 1, on thread 2 with the line unit of the others, and its third pin: 1 in each field stop."""
    mod = "uio7"
    async with Chip(dut, {"uio3": 0, "uio4": 1, mod: 2}, clusters=2) as chip:
        tag = TagModel(chip.wire("uio3"), chip.wire("uio4", 0), words())
        chip.spawn(tag.run())
        stops = []

        async def watch():
            while True:
                await chip.wire(mod).rising()
                start = get_sim_time("ns")
                await chip.wire(mod).falling()
                stops.append(round((get_sim_time("ns") - start) / 8000, 2))
        lib.add(board := Board(2), threads=(2,), unit=0, cluster=1, group=3, pins=("uio3", "uio4", mod))
        await chip.load(board)
        port = await chip.host(lambda link: lib.Reader(link, thread=2, unit=0, cluster=1))
        chip.spawn(watch())
        assert await chip.host(lambda _: port.read(3)) == WORDS[3]
        assert stops == [55] + [23] * 8, stops          # 0 1001 1100 00 0: eight zeros


BUSY = """
.pin OUT, uio6
        ldi r0, 7
again:  sync r0
        hi OUT
        waitt r0
        lo OUT
        st r0, [1]
        ld r1, [1]
        jmp again
"""


async def edges_of_run(dut, role, noise):
    """The edges of the wire that the chip moves, from the first one, in a fixed conversation."""
    from quartet.asm import assemble
    async with Chip(dut, {"uo0": 0, DEMOD: 1, FIELD: 2, "uio6": 3}) as chip:
        edges = []

        async def record(wire):
            while True:
                await wire.change()
                edges.append((get_sim_time("ps"), wire.read()))
        chip.spawn(record(chip.wire("uo0")))
        board = Board()
        if noise:
            for thread in (2, 3):
                board.thread(thread, assemble(BUSY.replace("uio6", f"uio{4 + thread}")), group=1)
        if role == "reader":
            bench = ReaderBench(chip, memory=words(rate=8))
            await bench.load(board, decode={"rate": 8})
            edges.clear()
            assert await bench.host("read", 8) == WORDS[8]
            count = 2 * 300                         # the rest depends on when the host stops asking
            first = next(i for i in range(1, len(edges)) if edges[i][0] - edges[i - 1][0] > 1e8)
            edges = edges[first:first + count]
        else:
            bench = TagBench(chip, carrier=60_000_000 / 480)
            await bench.load(words(rate=8), board)
            edges.clear()
            task = chip.spawn(bench.reader.ask("read", 8, count=45, rate=8))
            if noise:                               # and a host that never rests
                while not task.done():
                    await chip.read(0, 0, 32)
            assert await task == "00001010" + table12(WORDS[8])
            edges = edges[4:100]
        return [(time - edges[0][0], level) for time, level in edges]


@cocotb.test(skip=model_only)
@cocotb.parametrize(role=["reader", "tag"])
async def neighbours(dut, role):
    """The wire moves the same with two busy threads in another group, and for the tag also a busy host."""
    alone, crowded = await edges_of_run(dut, role, False), await edges_of_run(dut, role, True)
    off = max(abs(a[0] - b[0]) for a, b in zip(alone, crowded))
    print(f"{role}: {len(alone)} edges, at most {off / 1000:.1f} ns apart", flush=True)
    assert len(alone) == len(crowded) > 60 and [e[1] for e in alone] == [e[1] for e in crowded]
    # the model of the reader has a clock of its own, so an edge may fall in the next poll of the tag: 12 clocks
    assert off <= (0 if role == "reader" else 12 * 16_667), off


@cocotb.test(skip=model_only)
async def planted_error_reader(dut):
    """The stop of a 0 three periods too late and much too short. The watcher and the tag have to notice."""
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip, memory=words(rate=8))
        await bench.load(decode={"rate": 8}, times=(55, 32, 21, 4))
        await bench.fails(lib.Em4305Error, "read", 3)
        assert {"ON", "STOP"} <= {v.rule for v in chip.report.violations} and not bench.tag.commands


@cocotb.test(skip=model_only)
async def planted_error_hurry(dut):
    """The reader without its rest after an answer, as it was at first: the next field stop cuts the last bit."""
    from quartet.asm import assemble
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip)
        source = (HERE / "reader.s").read_text()
        rest = "        sync r1\n        waitt r2\n        waitt r2\n"
        assert source.count(rest) == 1
        lib.add(board := Board())
        data = board.page(0)
        board.drop_thread(0)
        board.thread(0, assemble(source.replace(rest, "")), data=data)
        await chip.load(board)
        port = await chip.host(lambda link: lib.Reader(link))
        await chip.host(lambda _: [port.read(3) for _ in range(2)])
        chip.report.expect("AFTER-ANSWER")
        print("noticed:", chip.report.violations[0].text, flush=True)


@cocotb.test(skip=model_only)
async def planted_error_tag(dut):
    """A wrong bit in the program of the tag: the column parity of the answer starts from 1."""
    async with Chip(dut, {FIELD: 0, MOD: 1}) as chip:
        bench = TagBench(chip)
        board = Board()
        source = (HERE / "tag.s").read_text()
        good = "        ldi r0, 0\n        st r0, [COLUMN]\n        st r0, [ROW]\nbyte:"
        assert source.count(good) == 1
        from quartet.asm import assemble
        lib.add(board, role="tag", words=words(rate=8))
        data = board.page(0)
        board.drop_thread(0)
        board.thread(0, assemble(source.replace(good, good.replace("ldi r0, 0", "ldi r0, 1", 1))), data=data)
        await chip.load(board)
        await bench.reader.power(True)
        assert await bench.reader.ask("read", 3, count=45, rate=8) != "00001010" + table12(WORDS[3])


def readme_text():
    return " ".join((HERE / "README.md").read_text().split())


@cocotb.test(skip=model_only)
async def readme(dut):
    """The numbers of README.md, and its example."""
    text = readme_text()
    for role in ("reader", "tag"):
        size = len(lib.add(Board(), role=role, threads=(0,)).words)
        assert f"{size} program words" in text, (role, size)
    code = (HERE / "README.md").read_text().split("```python\n")[1].split("```")[0]
    async with Chip(dut, {COIL: 0, DEMOD: 1}) as chip:
        bench = ReaderBench(chip)
        import contextlib
        import io
        out = io.StringIO()

        def run(link):
            with contextlib.redirect_stdout(out):
                exec(code, {"link": link})
        await chip.host(run)
        assert bench.tag.words[9] == 0x12345678 and "0x12345678" in out.getvalue(), out.getvalue()
