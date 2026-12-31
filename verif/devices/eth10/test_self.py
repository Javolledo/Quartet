import os
import struct

import cocotb
from cocotb.triggers import Timer, with_timeout

from common import Report, Timebase, pin, set_wire, settle
from device import Checker, Endpoint, drive, fcs, frame, now

MAC = [bytes.fromhex(s) for s in ("020000000001", "020000000002")]
IP = [bytes((192, 0, 2, i)) for i in (1, 2)]
SMALL = frame(MAC[1], MAC[0], 0x88b5, b"test")


async def setup(dut, ppm=0, jitter=0, half=False, ms=1e6, profile="di", preamble=56):
    for i in range(4):
        set_wire(dut, i, pull=0)

    def pair(i, driver=None):
        return [pin(dut, 2*i+j, driver) for j in range(2)]

    ends = [Endpoint(pair(i, i), pair(1-i), Timebase(ppm * (1-2*i), jitter, 8+i),
                     MAC[i], IP[i], half, ms, preamble, profile) for i in range(2)]
    await settle()
    m = Checker([pair(0), pair(1)], Report(), half, ms, profile, preamble)
    ends[0].last = ends[1].last = now()
    task = cocotb.start_soon(m.run())
    await settle()
    return *ends, m, task


async def stop(*tasks):
    await settle()
    for task in tasks:
        task.cancel()
    await settle()


@cocotb.test()
async def limits(dut):
    await settle()
    assert fcs(b"123456789").hex() == "2639f4cb"
    for sign, profile, jitter, length in [(1, "di", 18, 47), (-1, "rd", 13.5, 56)]:
        a, b, m, task = await setup(dut, sign * 100, jitter, profile=profile, preamble=length)
        rx = cocotb.start_soon(b.run())
        await settle()
        # Explicit opposite extrema on adjacent mid-cell edges.
        pre = 12 if profile == "di" else jitter
        offsets = {1: pre, 3: -pre, 201: jitter, 203: -jitter}
        await a.send(SMALL, offsets=offsets)
        big = frame(MAC[1], MAC[0], 0x88b5, bytes(range(250))*6)
        await a.send(big, offsets=offsets)
        await stop(task, rx)
        m.report.clean()
        assert b.received == [SMALL, big] == [raw for _, raw in m.frames]


@cocotb.test()
async def conversation(dut):
    await settle()
    a, b, m, task = await setup(dut, 100, 1)
    listeners = [cocotb.start_soon(x.run()) for x in (a, b)]
    await settle()
    for src, dst in ((a, b), (b, a)):
        await src.resolve(dst.ip)
        await Timer(80, "us")
        assert src.cache[dst.ip] == dst.mac
        await src.ping(dst.ip, b"hello", 3)
        await Timer(80, "us")
        assert src.replies == [(dst.ip, b"\0\1\0\3hello")]
    await stop(task, *listeners)
    m.report.clean()
    if path := os.getenv("ETH_CAPTURE"):
        with open(path, "wb") as out:
            out.write(struct.pack("<IHHIIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1))
            for stamp, (_, raw) in zip(m.times, m.frames):
                n = len(raw) - 4
                out.write(struct.pack("<IIII", *divmod(int(stamp / 1000), 1000000), n, n))
                out.write(raw[:-4])
    assert len(m.frames) == 8
    assert [s for s, _ in m.frames] == [0, 1, 0, 1, 1, 0, 1, 0]


@cocotb.test()
async def link(dut):
    await settle()
    for ms in (1e6, 10000):
        a, b, m, task = await setup(dut, ms=ms)
        links = [cocotb.start_soon(x.link(i)) for x, i in ((a, 8), (b, 24))]
        await Timer(int(ms * 49), "ns")
        await stop(task, *links)
        m.report.clean()
        assert len(m.pulses) == 8


@cocotb.test()
async def collision(dut):
    await settle()
    for jam in (32, 12):
        a, b, m, task = await setup(dut, half=True)
        tx = cocotb.start_soon(a.send(SMALL, jam=jam))
        await Timer(10, "us")
        assert not await b.send(SMALL, force=True)
        assert not await with_timeout(tx, 1, "ms")
        await stop(task)
        assert a.collisions == b.collisions == len(m.collisions) == 1
        assert not m.frames
        if jam == 32:
            m.report.clean()
        else:
            m.report.expect("JAM")


@cocotb.test()
async def backoff(dut):
    await settle()
    a, b, m, task = await setup(dut, half=True)
    tx = [cocotb.start_soon(x.transmit(SMALL)) for x in (a, b)]
    for t in tx:
        assert await with_timeout(t, 5, "ms")
    await stop(task)
    m.report.clean()
    assert a.collisions == b.collisions == len(m.collisions) >= 1
    assert sorted(m.frames) == [(0, SMALL), (1, SMALL)]


@cocotb.test()
async def negatives(dut):
    await settle()
    for case in ("PAIR", "NLP", "LINK-missing", "MANC", "RATE", "JITTER", "EOF", "PRE",
                 "SFD", "SIZE-short", "FCS", "GAP", "LINK-early", "SIZE-long"):
        rule = case.split("-")[0]
        a, b, m, task = await setup(dut, 101 if rule == "RATE" else 0)
        if rule == "PAIR":
            for p in a.tx:
                p.drive(1)
            await Timer(100, "ns")
            drive(a.tx, 0)
        elif rule == "NLP":
            await Timer(10, "ms")
            await a.pulse(60)
        elif rule == "LINK":
            if case == "LINK-missing":
                await Timer(25, "ms")
            else:
                await Timer(6, "ms")
                await a.pulse()
        elif rule == "SIZE":
            size = 1515 if case == "SIZE-long" else 59
            await a.send(bytes(size) + fcs(bytes(size)))
        else:
            await a.send(SMALL, fault=rule, offsets={201: 23} if rule == "JITTER" else {},
                         eof=180 if rule == "EOF" else 300)
            if rule == "GAP":
                await a.send(SMALL, gap=95)
        await stop(task)
        m.report.expect(rule)
