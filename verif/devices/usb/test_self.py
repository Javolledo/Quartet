import os
import struct

import cocotb
from cocotb.triggers import First, Timer, with_timeout

from common import Report, Timebase, pin, set_wire, settle
from device import (ACK, BIT, CONFIG, DATA, DEVICE, FULL, HID_REPORT, IN, J, K, LOW, NAK, OUT, SE0, SE1,
                    SETUP, SOF, STALL, Checker, Host, Keyboard, crc5, crc16, data, delay, drive,
                    encode, now, release, sof, token)

KEY = bytes.fromhex("0000040000000000")


async def setup(dut, ppm=(0, 0), jitter=0, skew=0, ms=1e6, live=False, receiver=False, speed="low"):
    fs = speed == "full"
    set_wire(dut, 0, pull=int(fs))
    set_wire(dut, 1, pull=int(not fs))

    def pins(driver=None):
        return [pin(dut, i, driver) for i in range(2)]

    h = Host(pins(0), Timebase(ppm[0], jitter, 4), ms, skew, speed=speed)
    k = Keyboard(pins(1), Timebase(ppm[1], jitter, 5), ms, skew, speed=speed)
    m = Checker(pins(), Report(), ms, receiver, jitter, speed=speed)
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
            # In source mode, keep all same-direction edges within ±two across the whole packet
            # (constant crossover asymmetry shifts all odd edges together by one - two).
            if rx:
                down = {1: i*one, 2: i*two, 3: i*(one-two), 5: i*max(0, one-2*two)}
                up = {1: i*up1, 2: i*up2, 3: i*100}
            else:
                def dcd(raw):
                    st = encode(raw)
                    offs = {}
                    edge = 0
                    for idx in range(1, len(st)):
                        if st[idx] != st[idx - 1]:
                            edge += 1
                            if edge % 2 == 1:
                                offs[idx] = i * (one if edge == 1 else one - two)
                            elif edge == 2:
                                offs[idx] = i * two
                    return offs
                down = dcd(token(IN, 0, 1))
                up = dcd(data(0, b'\xff'*8))
            await send_pair(h, k, 2, {"offsets": down, "eop": 670 if rx else 1250},
                            {"offsets": up, "eop": 1500})
            await stop(tasks)
            m.report.clean()
            assert m.packets == [token(IN, 0, 1), data(0, b'\xff'*8)]
            # The actual endpoint receivers must also recover both envelopes.
            h, k, m, tasks = await setup(dut, live=True, receiver=rx)
            h.next_offsets = down
            k.next_offsets = up if rx else dcd(data(0, KEY))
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
                 "RESET", "RECOVER", "KEEP", "EOPT", "ADDR", "TURN-early", "RATE-device",
                 "KEEP-missing", "RXJ-upstream", "RXJ-paired", "TXJ-consecutive"):
        rule = case.split("-")[0]
        ppm = (2000 if case == "RATE" else 0, 16000 if case == "RATE-device" else 0)
        h, k, m, tasks = await setup(dut, ppm=ppm, ms=200000 if rule == "ADDR" else 1e6,
                                     live=rule == "ADDR",
                                     skew=LOW.skew_max + .1 if rule == "SKEW" else 0, receiver=rule == "RXJ")
        if rule == "ADDR":
            await h.reset()
            await h.control(0, 5, 5, 0)
            h.address = 5
            await h.sleep_ms(3)
            await h.send(token(IN, 6, 0))
            await delay(2 * BIT)
            await k.send(bytes([NAK]))
        elif rule == "LINE":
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


@cocotb.test()
async def blind_spots(dut):
    """Injected USB mistakes that a buggy chip could make."""
    await settle()
    missed = []

    # 1. Whole-packet phase wander: consecutive <= 4 ns, paired neighbors <= 8 ns,
    #    yet edge 6 wanders +24 ns relative to edge 0 (> 10 ns paired driver jitter!).
    h, k, m, tasks = await setup(dut)
    raw = data(0, b"\x00\x00\x00\x00")
    st = encode(raw)
    edge_bits = [idx for idx in range(1, len(st)) if st[idx] != st[idx - 1]]
    wander = {edge_bits[e]: 4 * (e + 1 if e < 6 else max(0, 12 - e - 1)) for e in range(min(12, len(edge_bits)))}
    await h.send(token(OUT, 0, 1))
    await delay(2 * BIT)
    await h.send(raw, offsets=wander)
    await stop(tasks)
    if "TXJ" not in {v.rule for v in m.report.violations}:
        missed.append("whole_packet_jitter_wander")

    # 2. Missing host ACK after valid IN + DATA (host starts next token instead).
    h, k, m, tasks = await setup(dut)
    await h.send(token(IN, 0, 1))
    await delay(2 * BIT)
    await k.send(data(0, KEY))
    await delay(3 * BIT)
    await h.send(token(IN, 0, 1))  # forgot ACK!
    await stop(tasks)
    if "ORDER" not in {v.rule for v in m.report.violations}:
        missed.append("missing_host_ack_after_in_data")

    # 3. Device returns NAK or STALL to SETUP + DATA0 (illegal per USB 2.0 §8.5.3).
    for bad_hand, tag in [(NAK, "nak_on_setup"), (STALL, "stall_on_setup")]:
        h, k, m, tasks = await setup(dut)
        await h.send(token(SETUP, 0, 0))
        await delay(2 * BIT)
        await h.send(data(0, bytes(8)))
        await delay(2 * BIT)
        await k.send(bytes([bad_hand]))
        await stop(tasks)
        if "ORDER" not in {v.rule for v in m.report.violations}:
            missed.append(tag)

    # 4. SETUP data packet with wrong length (4 bytes instead of mandatory 8, §9.3).
    h, k, m, tasks = await setup(dut)
    await h.send(token(SETUP, 0, 0))
    await delay(2 * BIT)
    await h.send(data(0, bytes(4)))
    await delay(2 * BIT)
    await k.send(bytes([ACK]))
    await stop(tasks)
    if "SIZE" not in {v.rule for v in m.report.violations}:
        missed.append("setup_wrong_data_size")

    # 5. Host retries < 18 BT after a corrupted DATA packet (bad CRC16).
    h, k, m, tasks = await setup(dut)
    await h.send(token(IN, 0, 1))
    await delay(2 * BIT)
    await k.send(data(0, KEY), fault="CRC16")
    await delay(5 * BIT)  # way below 18 BT timeout!
    await h.send(token(IN, 0, 1))
    await stop(tasks)
    if "TIMEOUT" not in {v.rule for v in m.report.violations}:
        missed.append("early_retry_after_corrupt_data")

    # 6. Device answers a token addressed to another address (addr 6 after SET_ADDRESS(5)).
    h, k, m, tasks = await setup(dut, ms=200000, live=True)
    await h.reset()
    await h.control(0, 5, 5, 0)
    h.address = 5
    await h.sleep_ms(3)
    # Now inject a rogue device answer to address 6!
    await h.send(token(IN, 6, 0))
    await delay(2 * BIT)
    await k.send(bytes([NAK]))
    await stop(tasks)
    if "ADDR" not in {v.rule for v in m.report.violations}:
        missed.append("device_answers_wrong_address")

    # 7. Short SE0 glitch (50 ps J -> SE0 -> J) during packet must not become NRZI 0.
    h, k, m, tasks = await setup(dut)
    drive(h.pair, K)
    await delay(BIT)
    drive(h.pair, J)
    await delay(BIT)
    drive(h.pair, SE0)
    await Timer(50, "ps")  # below the SKEW limit, returns to J (no polarity change!)
    drive(h.pair, J)
    await delay(BIT)
    await h.eop()
    await stop(tasks)
    if "LINE" not in {v.rule for v in m.report.violations}:
        missed.append("se0_glitch_seen_as_data")

    # 8. Keep-alive EOP sent < 2 BT after a packet EOP.
    h, k, m, tasks = await setup(dut)
    await h.send(token(IN, 0, 1))
    await delay(0.5 * BIT)  # total 1.5 BT from SE0-to-J (< 2 BT)
    await h.eop()
    await stop(tasks)
    if "TURN" not in {v.rule for v in m.report.violations}:
        missed.append("keep_alive_too_close_to_packet")

    # 9. Missing final stuff bit right before EOP (data(0, b'\xe7\xff') ends in 6 ones).
    h, k, m, tasks = await setup(dut)
    await h.send(token(OUT, 0, 1))
    await delay(2 * BIT)
    states = encode(data(0, b"\xe7\xff"))[:-1]  # drop final stuff transition!
    prev = J
    start = now()
    for i, st in enumerate(states):
        if st != prev:
            drive(h.pair, st)
            prev = st
        await delay(start + (i + 1) * BIT - now())
    await h.eop()
    await stop(tasks)
    if "STUFF" not in {v.rule for v in m.report.violations}:
        missed.append("missing_final_stuff_before_eop")

    # 10. Zero-length DATA packet with wrong CRC16 (0xFFFF instead of 0x0000).
    h, k, m, tasks = await setup(dut)
    await h.send(token(OUT, 0, 0))
    await delay(2 * BIT)
    await h.send(bytes([0xc3, 0xff, 0xff]))
    await stop(tasks)
    if "CRC16" not in {v.rule for v in m.report.violations}:
        missed.append("zlp_bad_crc16")

    # 11. Doubled handshake (ACK followed by a second ACK).
    h, k, m, tasks = await setup(dut)
    await h.send(token(IN, 0, 1))
    await delay(2 * BIT)
    await k.send(data(0, KEY))
    await delay(2 * BIT)
    await h.send(bytes([ACK]))
    await delay(2 * BIT)
    await h.send(bytes([ACK]))
    await stop(tasks)
    if "ORDER" not in {v.rule for v in m.report.violations}:
        missed.append("doubled_handshake")

    # 12. Wrong DATA toggle after SETUP (DATA1 on SETUP, or DATA0 on first IN after SETUP).
    h, k, m, tasks = await setup(dut)
    await h.send(token(SETUP, 0, 0))
    await delay(2 * BIT)
    await h.send(data(1, bytes(8)))  # must be DATA0!
    await stop(tasks)
    if "TOGGLE" not in {v.rule for v in m.report.violations}:
        missed.append("setup_data1")

    # 13. Flipping toggle on retry after CRC16 error (must stay DATA0).
    h, k, m, tasks = await setup(dut)
    await h.send(token(IN, 0, 1))
    await delay(2 * BIT)
    await k.send(data(0, KEY), fault="CRC16")
    await delay(19 * BIT)
    await h.send(token(IN, 0, 1))
    await delay(2 * BIT)
    await k.send(data(1, KEY))  # wrong: previous DATA0 failed, must retry DATA0!
    await stop(tasks)
    if "TOGGLE" not in {v.rule for v in m.report.violations}:
        missed.append("toggle_flipped_after_error")

    # 14. EOP too wide at source (1550 ns > 1500 ns) and too narrow at receiver (600 ns < 670 ns).
    h, k, m, tasks = await setup(dut)
    await h.send(token(IN), eop=1550)
    await stop(tasks)
    if "EOP" not in {v.rule for v in m.report.violations}:
        missed.append("eop_too_wide_source")

    h, k, m, tasks = await setup(dut, receiver=True)
    await h.send(token(IN), eop=600)
    await stop(tasks)
    if "EOP" not in {v.rule for v in m.report.violations}:
        missed.append("eop_too_narrow_receiver")

    assert not missed, f"missed injected mistakes: {missed}"


@cocotb.test()
async def false_alarms(dut):
    """Legal but unusual USB traffic: real host enumeration orders, SET_CONFIG toggle reset, final stuff bit."""
    await settle()
    failures = []

    # 1. Address-first enumeration order: RESET -> SET_ADDRESS -> GET_DESCRIPTOR(8/18) -> CONFIG.
    h, k, m, tasks = await setup(dut, ms=200000, live=True)
    await h.reset()
    await h.control(0, 5, 7, 0)
    h.address = 7
    await h.sleep_ms(3)
    assert await h.control(0x80, 6, 0x100, 8) == DEVICE[:8]
    assert await h.control(0x80, 6, 0x100, 18) == DEVICE
    assert await h.control(0x80, 6, 0x200, len(CONFIG)) == CONFIG
    await h.control(0, 9, 1, 0)
    await stop(tasks)
    if k.address != 7 or m.report.violations:
        failures.append(("address_first_enum", [v.rule for v in m.report.violations[:5]]))

    # 2. Descriptor-first with second reset in between (Windows/Linux real host order).
    h, k, m, tasks = await setup(dut, ms=200000, live=True)
    await h.reset()
    assert await h.control(0x80, 6, 0x100, 8) == DEVICE[:8]
    await h.reset()
    await h.control(0, 5, 9, 0)
    h.address = 9
    await h.sleep_ms(3)
    assert await h.control(0x80, 6, 0x100, 18) == DEVICE
    await h.control(0, 9, 1, 0)
    await stop(tasks)
    if k.resets != 2 or k.address != 9 or m.report.violations:
        failures.append(("double_reset_enum", (k.resets, [v.rule for v in m.report.violations[:5]])))

    # 3. SET_CONFIGURATION resets non-control endpoint toggle back to DATA0 (§9.1.1.5 / §9.4.5).
    h, k, m, tasks = await setup(dut, ms=200000, live=True)
    k.reports.extend([KEY, bytes(8)])
    await h.enumerate()
    assert await h.poll() == KEY  # EP1 toggle advances to DATA1
    await h.control(0, 9, 1, 0)   # re-set configuration -> EP1 toggle MUST reset to DATA0!
    h.toggle = 0
    assert await h.poll() == bytes(8)
    await stop(tasks)
    if m.report.violations:
        failures.append(("set_config_resets_toggle", [v.rule for v in m.report.violations[:5]]))

    # 4. Valid packet ending in 6 ones + mandatory final 0 stuff bit immediately before EOP.
    h, k, m, tasks = await setup(dut)
    await h.send(token(OUT, 0, 1))
    await delay(2 * BIT)
    await h.send(data(0, b"\xe7\xff"))
    await delay(2 * BIT)
    await k.send(bytes([ACK]))
    await stop(tasks)
    if m.report.violations or m.packets[1] != data(0, b"\xe7\xff"):
        failures.append(("final_stuff_before_eop", [v.rule for v in m.report.violations[:5]]))

    assert not failures, f"false alarms / failures: {failures}"


@cocotb.test()
async def full_speed(dut):
    """USB 1.1/2.0 full speed (12 Mbit/s): SOF framing, opposite clock extremes, 64B payload, negatives."""
    await settle()
    # 1. Full-speed enumeration & polling at opposite max clock tolerances (+500 vs -2500 ppm).
    h, k, m, tasks = await setup(dut, (500, -2500), .05, .099, ms=200000, live=True, speed="full")
    k.reports.extend([KEY, bytes(8)])
    assert await with_timeout(h.enumerate(), 100, "ms") == (DEVICE, CONFIG)
    assert await h.poll() == KEY
    assert await h.poll() == bytes(8)
    assert await h.poll() is None
    await stop(tasks)
    assert len(m.keeps) > 40 and any(p[0] == SOF for p in m.packets)
    k.errors.clean()
    h.errors.clean()
    m.report.clean()

    # 2. 64-byte full-speed data packet (illegal at low speed, legal at full speed).
    h, k, m, tasks = await setup(dut, speed="full")
    big = data(0, bytes(range(64)))
    await h.send(token(OUT, 0, 1))
    await delay(2 * FULL.bit)
    await h.send(big)
    await delay(2 * FULL.bit)
    await k.send(bytes([ACK]))
    await stop(tasks)
    assert m.packets[1] == big
    m.report.clean()

    # 3. Full-speed negative controls: RATE (+3000 ppm device), EOP (150 ns < 160 ns), TXJ (5 ns > 4 ns), SOF CRC5.
    for rule in ("RATE", "EOP", "TXJ", "CRC5"):
        ppm = (0, 3000 if rule == "RATE" else 0)
        h, k, m, tasks = await setup(dut, ppm=ppm, speed="full")
        if rule == "RATE":
            await h.send(token(IN, 0, 1))
            await delay(2 * FULL.bit)
            await k.send(data(0, b"fs"))
        elif rule == "EOP":
            await h.send(sof(1), eop=150)
        elif rule == "TXJ":
            await h.send(token(IN, 0, 1), offsets={2: 5})
        elif rule == "CRC5":
            await h.send(sof(1), fault="CRC5")
        await stop(tasks)
        m.report.expect(rule)


@cocotb.test()
async def full_speed_negatives(dut):
    """The rules that full_speed does not break, each with one error."""
    await settle()
    bt, limit = FULL.bit, FULL.skew_max
    ending = len(encode(data(0, b"\xe7\xff"), None, FULL))           # the CRC ends in six ones and their stuffed zero
    for case in ("SKEW", "EOPT-early", "EOPT-late", "RXJ-next", "RXJ-paired", "KEEP-late", "KEEP-missing", "LINE-SE1", "LINE-glitch",
                 "ORDER-ACK", "ORDER-SOF", "EOP-alone", "EOP-receiver", "STUFF", "STUFF-end", "STUFF-dribble", "SIZE", "TURN",
                 "TIMEOUT", "TOGGLE", "SYNC", "PID", "CRC16"):
        rule, _, how = case.partition("-")
        h, k, m, tasks = await setup(dut, skew=limit + .01 if rule == "SKEW" else 0, speed="full",
                                     receiver=rule == "RXJ" or how in ("receiver", "dribble"))
        poll = token(IN, 0, 1)
        if rule == "EOPT":
            await h.send(token(OUT, 0, 1))
            await delay(2 * bt)
            raw = data(0, b"\xff" * 8)                            # its last bit begins with an edge
            await h.send(raw, offsets={len(encode(raw, None, FULL)): -2.5 if how == "early" else 5.5})
        elif rule == "RXJ":
            # Consecutive edges may move 18.5 ns, and every second one 9 ns.
            await h.send(poll, offsets={2: 19} if how == "next" else {2: 9.5})
        elif rule == "KEEP":
            await h.send(sof(1))
            await delay((1_000_600 if how == "late" else 1_100_000) - 35 * bt)
            if how == "late":
                await h.send(sof(2))
        elif rule == "LINE":
            drive(h.pair, SE1 if how == "SE1" else FULL.k)
            await delay(bt)
            if how == "glitch":
                drive(h.pair, SE0)
                await delay(.05)
                drive(h.pair, FULL.k)                           # shorter than SKEW, and the same level as before: no edge
            else:
                drive(h.pair, FULL.j)
            await delay(bt)
            drive(h.pair, FULL.j)
            await delay(bt)
            release(h.pair)
        elif case == "ORDER-ACK":
            await k.send(bytes([ACK]))
        elif case == "ORDER-SOF":
            await h.send(token(OUT, 0, 1))
            await delay(2 * bt)
            await h.send(sof(1))
        elif case == "EOP-alone":
            await h.eop()
        elif case == "EOP-receiver":
            await h.send(poll, eop=80)
        elif case in ("STUFF-end", "STUFF-dribble"):
            # The stuffed zero is a one. With receiver=True the checker takes one bit more from a hub, but not this one.
            await h.send(token(OUT, 0, 1))
            await delay(2 * bt)
            await states(h, encode(data(0, b"\xe7\xff"), None, FULL)[:-1] + [None], ending)
        elif rule in ("TURN", "TOGGLE"):
            await h.send(poll)
            await delay((8 if rule == "TURN" else 2) * bt)
            await k.send(data(int(rule == "TOGGLE"), b"fs"))
        elif rule == "TIMEOUT":
            await h.send(poll)
            await delay(16 * bt)
            await h.send(poll)
        elif rule == "SIZE":
            await h.send(data(0, bytes(65)))
        elif rule in ("CRC16", "STUFF"):
            await h.send(data(0, b"\x00\x3f"), fault=rule)
        else:
            await h.send(poll, fault=rule)
        await stop(tasks)
        try:
            m.report.expect(rule)
        except AssertionError as error:
            raise AssertionError(case) from error


async def states(port, levels, count):
    """Sends these levels, one in each bit. None: no change."""
    assert len(levels) == count
    for level in levels:
        if level is not None:
            drive(port.pair, level)
        await delay(port.sp.bit)
    await port.eop()


@cocotb.test()
async def skew_limit(dut):
    """Just below the limit of each speed, and what a real chip has, break no rule."""
    await settle()
    for speed, limit in (("low", LOW.skew_max), ("full", FULL.skew_max)):
        assert 1 < limit < (20 if speed == "low" else 1.1), limit
        for skew in (.197, limit - .01):
            h, k, m, tasks = await setup(dut, skew=skew, speed=speed)
            await h.send(token(IN, 0, 1))
            await delay(2 * h.sp.bit)
            await k.send(data(0, b"\xff" * 8))
            await stop(tasks)
            m.report.clean()
            k.errors.clean()


@cocotb.test()
async def toggles_restart(dut):
    """SET_INTERFACE and CLEAR_FEATURE(ENDPOINT_HALT) take their endpoints back to DATA0, §§9.1.1.5, 9.4.5, and no other."""
    await settle()

    async def transfer(h, k, op, endpoint, toggle):
        await h.send(token(op, 0, endpoint))
        await delay(2 * h.sp.bit)
        sender, other = (k, h) if op == IN else (h, k)
        await sender.send(data(toggle, b"12"))
        await delay(2 * h.sp.bit)
        await other.send(bytes([ACK]))
        await delay(2 * h.sp.bit)

    async def request(h, k, *fields):
        await h.send(token(SETUP, 0, 0))
        await delay(2 * h.sp.bit)
        await h.send(data(0, struct.pack("<BBHHH", *fields)))
        await delay(2 * h.sp.bit)
        await k.send(bytes([ACK]))
        await delay(2 * h.sp.bit)
        await h.send(token(IN, 0, 0))
        await delay(2 * h.sp.bit)
        await k.send(data(1))
        await delay(2 * h.sp.bit)
        await h.send(bytes([ACK]))
        await delay(2 * h.sp.bit)

    interfaces = {0: (0x82,), 1: (0x01, 0x81)}
    both = ((IN, 1), (OUT, 1))
    for fields, restarted in (((1, 11, 0, 1, 0), both), ((1, 11, 0, 0, 0), ((IN, 2),)), ((2, 1, 0, 0x81, 0), ((IN, 1),)),
                              ((2, 1, 0, 0x01, 0), ((OUT, 1),)), ((0, 9, 1, 0, 0), (*both, (IN, 2))), ((2, 3, 0, 0x81, 0), ())):
        for wrong in (None, *both, (IN, 2)):
            h, k, m, tasks = await setup(dut, speed="full")
            m.interfaces = interfaces
            for op, endpoint in (*both, (IN, 2)):
                await transfer(h, k, op, endpoint, 0)
            await request(h, k, *fields)
            for where in (*both, (IN, 2)):
                await transfer(h, k, *where, int((where in restarted) == (where == wrong)))
            await stop(tasks)
            try:
                m.report.clean() if wrong is None else m.report.expect("TOGGLE")
            except AssertionError as error:
                raise AssertionError((fields, wrong)) from error
    # The keyboard of this library does both
    h, k, m, tasks = await setup(dut, ms=200000, live=True)
    k.reports.extend([KEY, bytes(8), KEY])
    await h.enumerate()
    for fields in ((1, 11, 0, 0), (2, 1, 0, 0, 0x81)):
        assert await h.poll() is not None
        await h.control(*fields)
        h.toggle = 0
    assert await h.poll() == KEY
    await stop(tasks)
    m.report.clean()


@cocotb.test()
async def late_packets(dut):
    """Who waits for a packet gives up 16 to 18 bits after the last one, §7.1.19.1. An ACK of the host that comes later does not
    count, so the device has to repeat its data, and data that come later get no answer."""
    await settle()
    for speed in ("low", "full"):
        for gap, toggle, rules in ((2, 1, set()), (2, 0, {"TOGGLE"}), (17, 0, {"TURN"}), (17, 1, {"TURN"}), (19, 0, {"TURN"}),
                                   (19, 1, {"TURN", "TOGGLE"})):
            h, k, m, tasks = await setup(dut, speed=speed)
            bt = h.sp.bit
            for toggled, wait in ((0, gap), (toggle, 2)):
                await h.send(token(IN, 0, 1))
                await delay(2 * bt)
                await k.send(data(toggled, b"12"))
                await delay((wait - 1) * bt)
                await h.send(bytes([ACK]))
                await delay(20 * bt)
            await stop(tasks)
            assert {v.rule for v in m.report.violations} == rules, (speed, gap, toggle, m.report.violations)
        for gap, answer, rules in ((2, True, set()), (19, False, {"TURN"}), (19, True, {"TURN", "ORDER"})):
            h, k, m, tasks = await setup(dut, speed=speed)
            await h.send(token(OUT, 0, 1))
            await delay((gap - 1) * h.sp.bit)
            await h.send(data(0, b"12"))
            await delay(2 * h.sp.bit)
            if answer:
                await k.send(bytes([ACK]))
            await stop(tasks)
            assert {v.rule for v in m.report.violations} == rules, (speed, gap, answer, m.report.violations)


@cocotb.test()
async def nak_flow_control(dut):
    await settle()
    h, k, m, tasks = await setup(dut, live=True, speed="full")
    await h.reset()
    reply = k.reply
    busy = 5

    def respond(raw):
        nonlocal busy
        if raw[0] == IN and busy:
            busy -= 1
            return bytes([NAK])
        return reply(raw)

    k.reply = respond
    assert await h.control(0x80, 6, 0x100, 8) == DEVICE[:8]
    starts = [ev.start for ev in m.events if ev.raw == token(IN)]
    assert len(starts) == 6 and all(any(a < t < b for t in m.keeps) for a, b in zip(starts, starts[1:]))
    assert h.retries == 0
    busy = 3
    try:
        await h.transaction(IN, 0, 1, attempts=1, naks=1)
    except TimeoutError:
        pass
    else:
        raise AssertionError("exceeded NAK budget")
    assert busy == 1 and h.retries == 0
    k.configuration = 1
    k.reports.append(KEY)
    assert await h.transaction(IN, 1, 0, naks=1) == KEY
    assert h.naks == 8
    await stop(tasks)
    m.report.clean()


@cocotb.test()
async def indexed_control_write(dut):
    await settle()
    h, k, m, tasks = await setup(dut, live=True, speed="full")
    # The device NAKs the first OUT. The retry must repeat DATA1 and its payload.
    answers = iter([bytes([ACK]), bytes([NAK]), bytes([ACK]), bytes([ACK]), data(1)])
    k.reply = lambda raw: next(answers) if raw[0] in DATA + (IN,) else None
    payload = bytes(range(11))
    assert await h.control(0x41, 0x20, 0, 11, index=2, payload=payload) == b""
    assert h.sent == [token(SETUP), data(0, bytes.fromhex("4120000002000b00")),
                      token(OUT), data(1, payload[:8]), token(OUT), data(1, payload[:8]),
                      token(OUT), data(0, payload[8:]), token(IN), bytes([ACK])]
    # CDC ACM SET_LINE_CODING and GET_LINE_CODING for interface 2.
    coding = bytes.fromhex("00c20100000008")
    answers = iter([bytes([ACK]), bytes([ACK]), data(1), bytes([ACK]), data(1, coding), bytes([ACK])])
    assert await h.control(0x21, 0x20, 0, 7, index=2, payload=coding) == b""
    assert await h.control(0xa1, 0x21, 0, 7, index=2) == coding
    assert h.sent[-12:] == [token(SETUP), data(0, bytes.fromhex("2120000002000700")),
                            token(OUT), data(1, coding), token(IN), bytes([ACK]),
                            token(SETUP), data(0, bytes.fromhex("a121000002000700")),
                            token(IN), bytes([ACK]), token(OUT), data(1)]
    for typ, length in [(0x21, 10), (0xa1, 11)]:
        try:
            await h.control(typ, 0x20, 0, length, index=2, payload=payload)
        except ValueError:
            pass
        else:
            raise AssertionError("inconsistent setup and data stage")
    await stop(tasks)
    m.report.clean()


@cocotb.test()
async def frame_budget(dut):
    await settle()
    for op in (IN, OUT):
        h, k, m, tasks = await setup(dut, speed="full", live=True)
        await h.reset()
        payload = b"\xff" * 64
        k.configuration = 1
        k.reports.append(payload)
        if op == OUT:
            reply = k.reply
            k.reply = lambda raw: bytes([ACK]) if raw == data(0, payload) else reply(raw)
        await delay(h.due - now() - 50_000)
        boundary = h.due
        assert await h.transaction(op, 1, 0, payload if op == OUT else b"") == (payload if op == IN else b"")
        assert abs(m.keeps[-1] - boundary) < .001
        assert next(e.start for e in m.events if e.raw == token(op, 0, 1)) > boundary
        await stop(tasks)
        m.report.clean()


@cocotb.test()
async def dribble(dut):
    await settle()
    for speed in ("low", "full"):
        h, k, m, tasks = await setup(dut, receiver=True, speed=speed)
        bt = h.sp.bit
        # The first CRC ends in five ones. Dribble can look like the sixth.
        for toggle, payload in [(0, b"\x06\x30"), (1, KEY), (0, b"\xe7\xff")]:
            raw = data(toggle, payload)
            await h.send(token(OUT, 0, 1))
            await delay(2 * bt)
            reader = cocotb.start_soon(k.read())
            await settle()
            await h.send(raw, offsets={len(encode(raw)): .75 * bt}, eop=1.25 * bt)
            assert (await reader).raw == raw
            await delay(2 * bt)
            await k.send(bytes([ACK]))
            await delay(2 * bt)
            assert m.packets[-2] == raw
        await stop(tasks)
        k.errors.clean()
        m.report.clean()

        for rule, payload, extra in [("SIZE", KEY, 2), ("STUFF", b"\x06\x30", 2), ("CRC16", KEY, .75)]:
            h, k, m, tasks = await setup(dut, receiver=True, speed=speed)
            await h.send(token(OUT, 0, 1))
            await delay(2 * bt)
            raw = data(0, payload)
            fault = "CRC16" if rule == "CRC16" else None
            await h.send(raw, fault=fault, offsets={len(encode(raw, fault)): extra * bt})
            await stop(tasks)
            m.report.expect(rule)
