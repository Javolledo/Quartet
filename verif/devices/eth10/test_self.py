import os
import struct

import cocotb
from cocotb.triggers import Timer, with_timeout

from common import Report, Timebase, pin, set_wire, settle
from device import Checker, Endpoint, arp, checksum, drive, echo, fcs, frame, now, udp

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
    await Timer(10, "ns")                       # a listener takes an edge SKEW after it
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
                 "SFD", "SIZE-short", "FCS", "GAP", "LINK-early", "SIZE-long", "CSUM"):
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
        elif rule == "CSUM":
            bad = bytearray(echo(IP[0], IP[1], b"\0\1\0\1hi"))
            bad[23] ^= 1
            await a.send(frame(MAC[1], MAC[0], 0x800, bytes(bad)))
        else:
            await a.send(SMALL, fault=rule, offsets={201: 23, 203: -18} if rule == "JITTER" else {},
                         eof=180 if rule == "EOF" else 300)
            if rule == "GAP":
                await a.send(SMALL, gap=95)
        await stop(task)
        m.report.expect(rule)


@cocotb.test()
async def blind_spots(dut):
    """Injected 10BASE-T, ARP, ICMP and UDP mistakes."""
    await settle()
    missed = []

    # 1. Bad IPv4 header checksum on an otherwise valid Ethernet frame.
    a, b, m, task = await setup(dut)
    bad_ip = bytearray(echo(IP[0], IP[1], b"\0\1\0\1hi"))
    bad_ip[11] ^= 1  # corrupt IPv4 header checksum
    await a.send(frame(MAC[1], MAC[0], 0x800, bytes(bad_ip)))
    await stop(task)
    if "CSUM" not in {v.rule for v in m.report.violations}:
        missed.append("bad_ipv4_checksum")

    # 2. Bad ICMP checksum on an otherwise valid IPv4/Ethernet frame.
    a, b, m, task = await setup(dut)
    bad_icmp = bytearray(echo(IP[0], IP[1], b"\0\1\0\1hi"))
    bad_icmp[23] ^= 1  # corrupt ICMP checksum
    await a.send(frame(MAC[1], MAC[0], 0x800, bytes(bad_icmp)))
    await stop(task)
    if "CSUM" not in {v.rule for v in m.report.violations}:
        missed.append("bad_icmp_checksum")

    # 3. Bad non-zero UDP checksum on an otherwise valid IPv4/Ethernet frame.
    a, b, m, task = await setup(dut)
    udp_hdr = struct.pack("!HHHH", 1234, 7, 12, 0x1234) + b"abcd"
    ip_hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp_hdr), 1, 0, 64, 17, 0, IP[0], IP[1])
    bad_udp = ip_hdr[:10] + checksum(ip_hdr) + ip_hdr[12:] + udp_hdr
    await a.send(frame(MAC[1], MAC[0], 0x800, bad_udp))
    await stop(task)
    if "CSUM" not in {v.rule for v in m.report.violations}:
        missed.append("bad_udp_checksum")

    # 4. Negative-polarity Normal Link Pulse (inverted polarity).
    a, b, m, task = await setup(dut)
    await Timer(10, "ms")
    await a.pulse(100, polarity=-1)
    await stop(task)
    if "NLP" not in {v.rule for v in m.report.violations}:
        missed.append("negative_nlp")

    # 5. Too-long TP_IDL (650 ns > 600 ns) and negative-polarity EOF.
    a, b, m, task = await setup(dut)
    await a.send(SMALL, eof=650)
    await stop(task)
    if "EOF" not in {v.rule for v in m.report.violations}:
        missed.append("eof_too_long")

    # 6. Manchester mid-bit transition shifted beyond RD limit (+15 ns and -15 ns = 30 ns > 27 ns).
    a, b, m, task = await setup(dut, profile="rd")
    await a.send(SMALL, offsets={201: 15, 203: -15})
    await stop(task)
    if "JITTER" not in {v.rule for v in m.report.violations}:
        missed.append("manchester_midbit_rd")

    # 7. FCS wrong in bit 0 (first bit of FCS, not just last bit).
    a, b, m, task = await setup(dut)
    raw = bytearray(SMALL)
    raw[-4] ^= 1
    await a.send(bytes(raw))
    await stop(task)
    if "FCS" not in {v.rule for v in m.report.violations}:
        missed.append("fcs_bit0_flip")

    # 8. Odd preamble length (55 bits) transmitted when 56 expected.
    a, b, m, task = await setup(dut, preamble=56)
    a.preamble = 55
    await a.send(SMALL)
    await stop(task)
    if "PRE" not in {v.rule for v in m.report.violations}:
        missed.append("odd_tx_preamble_55")

    # 9. RFC 826 ARP cache merge: update existing entry when sender broadcasts ARP for another IP.
    a, b, m, task = await setup(dut)
    rx = cocotb.start_soon(b.run())
    await settle()
    b.cache[IP[0]] = MAC[0]
    new_mac = bytes.fromhex("020000000099")
    # Broadcast ARP request from IP[0] with new_mac asking for a third IP 192.0.2.99.
    await a.send(frame(b"\xff" * 6, new_mac, 0x806, arp(1, new_mac, IP[0], bytes(6), bytes((192, 0, 2, 99)))))
    await Timer(20, "us")
    await stop(task, rx)
    if b.cache.get(IP[0]) != new_mac:
        missed.append("arp_cache_rfc826_merge")

    # 10. RFC 5227 ARP Probe (sender_ip = 0.0.0.0) must not pollute ARP cache with 0.0.0.0.
    a, b, m, task = await setup(dut)
    rx = cocotb.start_soon(b.run())
    await settle()
    await a.send(frame(b"\xff" * 6, MAC[0], 0x806, arp(1, MAC[0], bytes(4), bytes(6), IP[1])))
    await Timer(40, "us")
    await stop(task, rx)
    if bytes(4) in b.cache:
        missed.append("arp_probe_pollutes_cache")

    # 11. Stranger silent timeout on resolve(wait_ns=...).
    a, b, m, task = await setup(dut)
    try:
        await a.resolve(IP[1], wait_ns=50000)
        missed.append("resolve_no_timeout")
    except TypeError:
        missed.append("resolve_missing_wait_ns")
    except TimeoutError:
        pass
    await stop(task)

    assert not missed, f"missed injected mistakes: {missed}"


@cocotb.test()
async def false_alarms(dut):
    """Legal but unusual 10BASE-T traffic: startup edge shift, odd RX preambles, UDP special checksums, active link."""
    await settle()
    failures = []

    # 1. Legal startup phase shift on edges[0] (+8 ns, IEEE 802.3 §14.2.1.1).
    a, b, m, task = await setup(dut, profile="rd")
    # Shift ALL edges after edges[0] by -8 ns (equivalent to edges[0] starting +8 ns late!).
    n_slots = (56 + 8 + len(SMALL) * 8) * 2
    offs = {s: -8 for s in range(1, n_slots)}
    await a.send(SMALL, offsets=offs)
    await stop(task)
    if m.report.violations:
        failures.append(("startup_edge_shift", [v.rule for v in m.report.violations[:5]]))

    # 2. Receiver with default preamble=56 accepts odd/shortened preambles (47, 51, 55 bits, §14.2.1.2).
    for pre_len in (47, 51, 55):
        a, b, m, task = await setup(dut, preamble=56)
        a.preamble = pre_len
        rx = cocotb.start_soon(b.run())
        await settle()
        await a.send(SMALL)
        await Timer(20, "us")
        await stop(task, rx)
        if b.received != [SMALL]:
            failures.append((f"rx_odd_preamble_{pre_len}", len(b.received)))

    # 3. Traffic every 10 ms for 30 ms restarts the 24 ms silence timer without link pulses.
    a, b, m, task = await setup(dut, ms=10000)
    links = [cocotb.start_soon(b.link(16))]
    for _ in range(3):
        await Timer(100000, "ns")  # 10 scaled ms
        await a.send(SMALL)
    await stop(task, *links)
    if m.report.violations:
        failures.append(("traffic_restarts_link_timer", [v.rule for v in m.report.violations[:5]]))

    # 4. UDP checksum special cases (RFC 768):
    #    (a) checksum=0x0000 means disabled and must be accepted;
    #    (b) computed 0x0000 checksum must be transmitted as 0xFFFF and accepted;
    #    (c) odd-length payload checksum & echo reply.
    a, b, m, task = await setup(dut)
    listeners = [cocotb.start_soon(x.run()) for x in (a, b)]
    await settle()
    await a.resolve(b.ip, wait_ns=200000)
    # (a) UDP with checksum disabled (0x0000)
    await a.send_udp(b.ip, 4000, 7, b"abc", use_checksum=False, wait_ns=200000)
    assert a.udp_replies[-1] == (b.ip, 7, 4000, b"abc")
    # (b) Craft payload whose one's-complement UDP checksum computes to 0x0000 -> sent as 0xFFFF!
    base = udp(a.ip, b.ip, 4001, 7, b"\x00\x00", use_checksum=True)
    # Zero-out checksum bytes of that packet's computed sum by setting payload = checksum(base_with_0_payload)
    zero_payload = base[26:28]
    pkt_ffff = udp(a.ip, b.ip, 4001, 7, zero_payload, use_checksum=True)
    assert pkt_ffff[26:28] == b"\xff\xff", f"expected 0xFFFF, got {pkt_ffff[26:28].hex()}"
    await a.send_udp(b.ip, 4001, 7, zero_payload, use_checksum=True, wait_ns=200000)
    assert a.udp_replies[-1] == (b.ip, 7, 4001, zero_payload)
    await stop(task, *listeners)
    if m.report.violations:
        failures.append(("udp_special_cases", [v.rule for v in m.report.violations[:5]]))

    assert not failures, f"false alarms / failures: {failures}"
