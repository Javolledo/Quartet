import os

import cocotb
from cocotb.triggers import First, Timer, with_timeout

from common import Report, Timebase, pin, set_wire, settle
from device import (ACK, BIT, CONFIG, DEVICE, HID_REPORT, IN, J, SE0, SE1,
                    Checker, Host, Keyboard, crc5, crc16, data, delay, drive, encode,
                    now, release, token)

KEY = bytes.fromhex("0000040000000000")


async def setup(dut, ppm=(0, 0), jitter=0, skew=0, ms=1e6, live=False, receiver=False):
    set_wire(dut, 0, pull=0)
    set_wire(dut, 1, pull=1)

    def pins(driver=None):
        return [pin(dut, i, driver) for i in range(2)]

    h = Host(pins(0), Timebase(ppm[0], jitter, 4), ms, skew)
    k = Keyboard(pins(1), Timebase(ppm[1], jitter, 5), ms, skew)
    m = Checker(pins(), Report(), ms, receiver, jitter)
    await settle()
    tasks = [cocotb.start_soon(x.run()) for x in ([m, k] if live else [m])]
    await settle()
    return h, k, m, tasks


async def stop(tasks):
    await settle()
    for task in tasks:
        task.cancel()
    await settle()


async def record(pair, samples):
    """48 MHz binary input to sigrok, D+ on bit 0 and D- on bit 1."""
    start = now()
    while True:
        level = pair[0].read() | (pair[1].read() << 1)
        await First(pair[0].change(), pair[1].change())
        n = round((now() - start) * .048)
        samples.extend(bytes([level]) * (n - len(samples)))
        await Timer(1, "ps")


@cocotb.test()
async def enumeration(dut):
    await settle()
    assert crc5(0) == 2 and crc16(b"123456789") == 0xb4c8
    for sign, ms in [(1, 1e6), (-1, 200000)]:
        h, k, m, tasks = await setup(dut, (sign*500, -sign*15000), .3, .099, ms, True)
        path = os.getenv("USB_CAPTURE") if sign == 1 else None
        if path:
            samples = bytearray()
            tasks.append(cocotb.start_soon(record(m.pair, samples)))
            await Timer(10, "us")
        k.reports.extend([KEY, bytes(8)])
        assert await with_timeout(h.enumerate(), 100, "ms") == (DEVICE, CONFIG)
        assert k.resets == 1 and k.address == h.address == 5 and k.configuration == 1
        assert await h.control(0x81, 6, 0x2200, len(HID_REPORT)) == HID_REPORT
        assert await h.poll() == KEY
        assert await h.poll() == bytes(8)
        assert await h.poll() is None
        await stop(tasks)
        if path:
            with open(path, "wb") as out:
                out.write(samples + b"\x02"*480)
            print("USB packet bytes", " ".join(raw.hex() for raw in m.packets))
        assert not k.reports and not h.retries and len(m.keeps) > 40
        assert len(m.packets) == len(h.sent) + len(k.sent)
        k.errors.clean()
        h.errors.clean()
        m.report.clean()


@cocotb.test()
async def retries(dut):
    await settle()
    for fault in ("DROP", "CRC16"):
        h, k, m, tasks = await setup(dut, live=True)
        k.configuration = 1
        k.reports.append(KEY)
        k.faults.append(fault)
        assert await h.transaction(IN, 1, 0) == KEY
        assert h.retries == k.toggle == 1 and not k.reports
        await stop(tasks)
        if fault == "DROP":
            m.report.clean()
        else:
            assert k.sent == [data(0, KEY)] * 2
            h.errors.expect("CRC16")
            m.report.expect("CRC16")


async def send_pair(h, k, gap=3, tx=None, rx=None):
    await h.send(token(IN, 0, 1), **(tx or {}))
    await delay((gap - 1) * BIT)
    await k.send(data(0, b'\xff'*8), **(rx or {}))


@cocotb.test()
async def boundaries(dut):
    await settle()
    for rx, one, two, up1, up2 in [(True, 75, 45, 152, 200), (False, 25, 10, 25, 10)]:
        for i in (-1, 1):
            h, k, m, tasks = await setup(dut, receiver=rx)
            # Shift consecutive SYNC transitions while keeping all paired deltas in range.
            down = {1: i*one, 2: i*two, 3: i*(one-two), 5: i*max(0, one-2*two)}
            up = {1: i*up1, 2: i*up2, 3: i*100} if rx else down
            await send_pair(h, k, 2, {"offsets": down, "eop": 670 if rx else 1250},
                            {"offsets": up, "eop": 1500})
            await stop(tasks)
            m.report.clean()
            assert m.packets == [token(IN, 0, 1), data(0, b'\xff'*8)]
            # The actual endpoint receivers must also recover both envelopes.
            h, k, m, tasks = await setup(dut, live=True, receiver=rx)
            h.next_offsets, k.next_offsets = down, up
            k.configuration = 1
            k.reports.append(KEY)
            assert await h.poll() == KEY
            await stop(tasks)
            m.report.clean()
            h.errors.clean()
            k.errors.clean()


@cocotb.test()
async def negatives(dut):
    await settle()
    for case in ("SYNC", "STUFF", "PID", "CRC5", "CRC16", "SIZE", "EOP", "LINE",
                 "SKEW", "RATE", "TXJ", "RXJ", "TURN", "TIMEOUT", "ORDER", "TOGGLE",
                 "RESET", "RECOVER", "KEEP", "EOPT", "TURN-early", "RATE-device",
                 "KEEP-missing", "RXJ-upstream", "RXJ-paired", "TXJ-consecutive"):
        rule = case.split("-")[0]
        ppm = (2000 if case == "RATE" else 0, 16000 if case == "RATE-device" else 0)
        h, k, m, tasks = await setup(dut, ppm=ppm,
                                     skew=.100 if rule == "SKEW" else 0, receiver=rule == "RXJ")
        if rule == "LINE":
            drive(h.pair, SE1)
            await delay(BIT)
            drive(h.pair, J)
            await delay(BIT)
            release(h.pair)
        elif rule in ("RESET", "RECOVER"):
            drive(h.pair, SE0)
            await Timer(9 if rule == "RESET" else 51, "ms")
            release(h.pair)
            await Timer(20, "us")
            if rule == "RECOVER":
                await h.send(token(IN))
        elif case == "KEEP-missing":
            await h.eop()
            await Timer(1100, "us")
        elif rule == "KEEP":
            await h.eop()
            await Timer(1, "ms")
            await h.eop()
        elif rule == "STUFF":
            await h.send(token(IN, 0, 1))
            await delay(2 * BIT)
            await k.send(data(0, b'\x00\x3f'), fault="STUFF")
        elif case == "TURN-early":
            await send_pair(h, k, 1.8)
        elif case == "RATE-device":
            await h.send(token(IN, 0, 1))
            await delay(2 * BIT)
            await k.send(data(0, b'a'))
        elif case == "RXJ-upstream":
            await send_pair(h, k, rx={"offsets": {2: 160}})
        elif rule == "EOPT":
            await send_pair(h, k, rx={"offsets": {len(encode(data(0, b'\xff'*8))): -50}})
        elif rule in ("CRC16", "TURN"):
            await send_pair(h, k, 8 if rule == "TURN" else 3, rx={"fault": rule})
        elif rule == "TIMEOUT":
            await h.send(token(IN))
            await delay(16 * BIT)
            await h.send(token(IN))
        elif case == "RXJ-paired":
            await h.send(token(IN), offsets={2: 48})
        elif case == "TXJ-consecutive":
            await h.send(token(IN), offsets={1: 26, 3: 20, 5: 10})
        elif rule in ("TXJ", "RXJ"):
            await h.send(token(IN), offsets={2: 80 if rule == "RXJ" else 15})
        elif rule == "ORDER":
            await k.send(bytes([ACK]))
        elif rule == "TOGGLE":
            await h.send(token(IN, 0, 1))
            await delay(2 * BIT)
            await k.send(data(1, KEY))
        elif rule == "SIZE":
            await k.send(data(0, bytes(9)))
        else:
            await h.send(token(IN), fault=rule, eop=1200 if rule == "EOP" else 2 * BIT)
        await stop(tasks)
        m.report.expect(rule)
