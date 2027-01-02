import cocotb
from cocotb.triggers import Timer, with_timeout

from common import Report, Timebase, pin, settle
from device import Frame, Timing, Node, Checker, bits, crc15, encode


async def setup(dut, rate=500000, ppm=(0, 0), jitter=0):
    t = Timing(rate)
    nodes = [Node(pin(dut, 0, i), Timebase(p, jitter, i+1), t) for i, p in enumerate(ppm)]
    for node in nodes:
        node.bus.release()
    await settle()
    m = Checker(pin(dut, 0), Timebase(), Report(), t, jitter)
    task = cocotb.start_soon(m.run())
    await settle()
    return nodes, m, task


async def exchange(nodes, frames, fault=None):
    tasks = [cocotb.start_soon(node.attempt(frame, fault if i == 0 else None))
             for i, (node, frame) in enumerate(zip(nodes, frames))]
    results = [await with_timeout(task, 3, "ms") for task in tasks]
    await Timer(20000, "ns")
    return results


async def stop(task):
    task.cancel()
    await settle()


@cocotb.test()
async def speeds(dut):
    await settle()
    assert crc15([b for c in b"123456789" for b in bits(c, 8)]) == 0x059e
    for rate in (125000, 250000, 500000, 1000000):
        for sign in (-1, 1):
            ppm = Timing(rate).ppm * sign
            nodes, m, task = await setup(dut, rate, (ppm, -ppm), .05)
            for f in [Frame(0, bytes(8)), Frame(0x1fffffff, b"\xff"*8, True),
                      Frame(0x7ff, remote=True, dlc=8), Frame(0xabcde, b"", True, True, 2)]:
                result = await exchange(nodes, [f, None])
                assert result == ["sent", "received"], (result, rate, sign, f, m.errors)
                assert nodes[1].received[-1] == f and m.frames[-1] == f
            assert nodes[1].clock.corrections
            await stop(task)
            m.report.clean()


@cocotb.test()
async def arbitration(dut):
    await settle()
    nodes, m, task = await setup(dut, ppm=(0, 0, 0))
    data = Frame(0x123, b"abc")
    remote = Frame(0x123, remote=True, dlc=3)
    extended = Frame(0x123 << 18, b"", True)
    nodes[1].overloads = 2
    assert await exchange(nodes, [extended, remote, data]) == ["received", "received", "sent"]
    assert m.overloads == 2
    assert await exchange(nodes, [extended, remote, None]) == ["received", "sent", "received"]
    assert await exchange(nodes, [extended, None, None]) == ["sent", "received", "received"]
    assert m.frames == [data, remote, extended]
    assert [n.lost for n in nodes] == [2, 1, 0]
    await stop(task)
    m.report.clean()

    # With unequal clocks, the common prefix still has to arbitrate on
    # the wire. The lowest identifier must win independent of node order.
    nodes, m, task = await setup(dut, rate=1000000, ppm=(-6250, 0, 6250))
    frames = [Frame(0x71), Frame(0x100), Frame(0x70)]
    assert await exchange(nodes, frames) == ["received", "received", "sent"]
    assert m.frames == [frames[-1]]
    await stop(task)
    m.report.clean()


@cocotb.test()
async def negatives(dut):
    await settle()
    for fault in ("STUFF", "CRC", "CRCDEL", "ACK", "ACKDEL", "EOF", "RATE", "OVERLOAD"):
        nodes, m, task = await setup(dut, ppm=(8000 if fault == "RATE" else 0, 0))
        if fault == "ACK":
            nodes.pop()
        if fault == "OVERLOAD":
            nodes[1].overloads = 3
        await exchange(nodes, [Frame(0, b"test"), None], fault)
        await stop(task)
        if fault not in ("RATE", "OVERLOAD"):
            assert nodes[0].tec == 8
            if len(nodes) > 1:
                assert nodes[1].rec >= 1
        m.report.expect(fault)


@cocotb.test()
async def retries(dut):
    await settle()
    nodes, m, task = await setup(dut, ppm=(0, 0, 0))
    a, b, rx = nodes
    listener = cocotb.start_soon(rx.receive())
    frames = [Frame(0x1f0, bytes(4)), Frame(0x100, b"aa")]
    rx.rec, a.tec = 128, 9
    first = cocotb.start_soon(a.send(frames[0]))
    second = cocotb.start_soon(b.send(frames[1]))
    assert await with_timeout(first, 1, "ms") == "sent"
    assert await second == "sent"
    await Timer(10000, "ns")
    assert a.lost == 1 and a.tec == 8 and rx.rec == 126
    assert rx.received == m.frames == frames[::-1]
    await stop(listener)
    await stop(task)
    m.report.clean()


@cocotb.test()
async def confinement(dut):
    await settle()
    (n,), m, task = await setup(dut, ppm=(0,))
    f = Frame(0x555)
    for _ in range(17):
        assert await n.attempt(f) == "ACK"
    assert n.state == "passive" and n.tec == 128
    assert n.flags == ["active"] * 16 + ["passive"]
    await stop(task)
    for _ in range(16):
        assert await n.attempt(f, "CRCDEL") == "CRCDEL"
    assert n.state == "bus-off"
    assert await n.attempt(f) == "bus-off"
    await n.recover()
    assert n.state == "active" and n.tec == 0
    m.report.expect("ACK")


@cocotb.test()
async def malformed_flags(dut):
    await settle()
    for rule in ("FLAG", "DELIM"):
        (n,), m, task = await setup(dut, ppm=(0,))
        wire, _ = encode(Frame(10))
        wire[-9] = 0
        flag = [0] * (4 if rule == "FLAG" else 6)
        delimiter = [1] * 8
        if rule == "DELIM":
            delimiter[4] = 0
        for bit in wire + flag + delimiter + [1]*5:
            n.bus.open_drain(bit)
            await Timer(2000, "ns")
        await stop(task)
        m.report.expect(rule)


@cocotb.test()
async def blind_spots(dut):
    """Injected CAN mistakes: recovery errors, stuck dominant, intermission, timeouts."""
    await settle()
    missed = []

    # 1. Long error flag (13 dominant bits > 12 max).
    (n,), m, task = await setup(dut, ppm=(0,))
    wire, _ = encode(Frame(10))
    wire[-9] = 0  # ACK slot dominant -> then corrupt ACKDEL
    wire[-8] = 0
    for bit in wire[:-7] + [0] * 13 + [1] * 12:
        n.bus.open_drain(bit)
        await Timer(2000, "ns")
    await stop(task)
    if "FLAG" not in {v.rule for v in m.report.violations}:
        missed.append("long_flag_13")

    # 2. Stuck-dominant bus fault (40 consecutive dominant bits during error recovery).
    (n,), m, task = await setup(dut, ppm=(0,))
    wire, _ = encode(Frame(10))
    wire[-8] = 0  # ACKDEL dominant -> triggers error recovery
    for bit in wire[:-7] + [0] * 40:
        n.bus.open_drain(bit)
        await Timer(2000, "ns")
    n.bus.release()
    await Timer(2000, "ns")
    await stop(task)
    if "FLAG" not in {v.rule for v in m.report.violations}:
        missed.append("stuck_dominant_never_reports_flag")

    # 3. Second error while bus recovers from the first (glitch in delimiter -> 2nd error flag -> valid frame).
    nodes, m, task = await setup(dut, ppm=(0, 0, 0))
    wire, _ = encode(Frame(10))
    good = Frame(0x123, b"ok")
    # Trigger CRCDEL error, let nodes send active flag (6 dom), then inject a dominant glitch
    # inside delimiter bit 3; nodes send a 2nd 6-bit error flag + 8-bit delimiter + intermission.
    async def inject_second_error():
        # Wait for CRCDEL error flag (6 dom) + first 3 recessive delimiter bits, then pull dom 1 bit.
        await Timer(2000 * (len(wire) - 10 + 6 + 3), "ns")
        nodes[2].bus.open_drain(0)
        await Timer(2000, "ns")
        nodes[2].bus.release()
    inj = cocotb.start_soon(inject_second_error())
    res = await exchange(nodes[:2], [Frame(10), None], fault="CRCDEL")
    await inj
    # Now send a valid frame right after recovery.
    res2 = await exchange(nodes[:2], [good, None])
    await stop(task)
    rules = {v.rule for v in m.report.violations}
    if res2 != ["sent", "received"] or m.frames != [good] or rules != {"CRCDEL", "DELIM"}:
        missed.append(f"second_error_recovery:{rules}:{m.frames}")

    # 4. Transmitter violates Intermission after an Error Frame (starts SOF on bit 1 of Intermission).
    (n,), m, task = await setup(dut, ppm=(0,))
    wire, _ = encode(Frame(10))
    wire[-8] = 0  # ACKDEL dominant
    good_wire, _ = encode(Frame(0x555, b"a"))
    # Error flag (6 dom) + Error delimiter (8 rec) + immediately SOF on bit 1 of Intermission!
    for bit in wire[:-7] + [0] * 6 + [1] * 8 + good_wire + [1] * 10:
        n.bus.open_drain(bit)
        await Timer(2000, "ns")
    await stop(task)
    if "FLAG" not in {v.rule for v in m.report.violations}:
        missed.append("sof_in_intermission_after_error")

    # 5. Missing trailing stuff bit right after CRC ending in 11111 (Frame 0x65, b'\x5a').
    (n,), m, task = await setup(dut, ppm=(0,))
    wire, _ = encode(Frame(0x65, b"\x5a"))
    assert wire[-16:-10] == [1, 1, 1, 1, 1, 0]  # trailing 0 stuff bit right before CRC delimiter
    bad_wire = wire[:-11] + wire[-10:]  # drop the trailing stuff bit!
    for bit in bad_wire + [1] * 10:
        n.bus.open_drain(bit)
        await Timer(2000, "ns")
    await stop(task)
    if "STUFF" not in {v.rule for v in m.report.violations}:
        missed.append("missing_trailing_crc_stuff_bit")

    # 6. Node.attempt() timeout when stranger stays silent.
    (n,), m, task = await setup(dut, ppm=(0,))
    try:
        await n.attempt(timeout_ns=20000)
        missed.append("attempt_no_timeout")
    except TypeError:
        missed.append("attempt_missing_timeout_param")
    except TimeoutError:
        pass
    await stop(task)

    # 7. Node.attempt(frame) called while bus is already busy (stranger started SOF earlier).
    nodes, m, task = await setup(dut, ppm=(0, 0))
    f_stranger = Frame(0x123, b"hi")
    f_local = Frame(0x456, b"no")
    t0 = cocotb.start_soon(nodes[0].attempt(f_stranger))
    await Timer(500, "ns")  # bus is already dominant (SOF in progress!)
    t1 = cocotb.start_soon(nodes[1].attempt(f_local))
    r0 = await with_timeout(t0, 3, "ms")
    r1 = await with_timeout(t1, 3, "ms")
    await Timer(20000, "ns")
    await stop(task)
    if (r0, r1) != ("sent", "received") or m.report.violations:
        missed.append(f"busy_bus_clobber:{(r0, r1)}:{[v.rule for v in m.report.violations[:3]]}")

    assert not missed, f"missed injected mistakes: {missed}"


@cocotb.test()
async def false_alarms(dut):
    """Legal but unusual CAN traffic: CRC-edge stuffing, last-bit arb at max ppm, overload after error, 3rd-bit SOF."""
    await settle()
    failures = []

    # 1. Stuffing immediately next to CRC delimiter (both 00000->1 and 11111->0) at max legal ppm.
    ppm = Timing(500000).ppm
    nodes, m, task = await setup(dut, 500000, (ppm, -ppm), .05)
    for f in (Frame(0x16, b"\x5a"), Frame(0x65, b"\x5a")):
        res = await exchange(nodes, [f, None])
        if res != ["sent", "received"] or m.frames[-1] != f:
            failures.append(("crc_edge_stuff", f, res))
    await stop(task)
    if m.report.violations:
        failures.append(("crc_edge_stuff_violations", [v.rule for v in m.report.violations[:5]]))

    # 2. Arbitration lost on the LAST bit of the identifier (standard bit 11 & extended bit 29),
    # including faster node (+6250 ppm) losing to slower node (-6250 ppm)!
    for rate in (500000, 1000000):
        ppm = Timing(rate).ppm
        for p0, p1 in ((-ppm, ppm), (ppm, -ppm)):
            for win, lose in [
                (Frame(0x554, b"\xaa\x55"), Frame(0x555, b"\x11\x22")),
                (Frame(0x000, b"\x00"), Frame(0x001, b"\xff")),
                (Frame(0x15555554, b"\xab", True), Frame(0x15555555, b"\xcd", True)),
            ]:
                nodes, m, task = await setup(dut, rate, (p0, p1), .05)
                res = await exchange(nodes, [win, lose])
                await stop(task)
                if res != ["sent", "received"] or m.frames != [win] or m.report.violations:
                    failures.append(("last_bit_arb", rate, p0 > 0, hex(win.identifier),
                                     res, [v.rule for v in m.report.violations[:3]]))

    # 3. Legal Overload Frame triggered on bit 8 of Error Delimiter (CAN 2.0B §3.2.4 Cond 3).
    nodes, m, task = await setup(dut, ppm=(0, 0, 0))
    wire, _ = encode(Frame(10))
    good = Frame(0x222, b"z")
    async def trigger_delim8_overload():
        # CRCDEL (1 bit) -> 6 dom flag -> 7 rec delim bits -> dominant on 8th delim bit!
        await Timer(2000 * (len(wire) - 10 + 1 + 6 + 7), "ns")
        nodes[2].bus.open_drain(0)
        await Timer(2000, "ns")
        nodes[2].bus.release()
    trig = cocotb.start_soon(trigger_delim8_overload())
    await exchange(nodes[:2], [Frame(10), None], fault="CRCDEL")
    await trig
    res_after = await exchange(nodes[:2], [good, None])
    await stop(task)
    rules = {v.rule for v in m.report.violations}
    if rules != {"CRCDEL"} or m.overloads != 1 or res_after != ["sent", "received"] or m.frames != [good]:
        failures.append(("overload_after_error_delim8", (rules, m.overloads, res_after, m.frames)))

    # 4. Legal SOF starting on the 3rd bit of Intermission (CAN 2.0B §3.2.4 p. 52).
    (n,), m, task = await setup(dut, ppm=(0,))
    f1 = Frame(0x111, b"\x01")
    f2 = Frame(0x222, b"\x02")
    w1, _ = encode(f1)
    w1[-9] = 0  # ACK slot dominant
    w2, _ = encode(f2)
    w2[-9] = 0  # ACK slot dominant
    # Only 2 recessive intermission bits between f1 EOF and f2 SOF (SOF IS the 3rd intermission bit!).
    for bit in w1 + [1, 1] + w2 + [1] * 10:
        n.bus.open_drain(bit)
        await Timer(2000, "ns")
    await stop(task)
    if m.frames != [f1, f2] or m.report.violations:
        failures.append(("sof_on_3rd_intermission_bit", (m.frames, [v.rule for v in m.report.violations[:5]])))

    assert not failures, f"false alarms / failures: {failures}"


@cocotb.test()
async def mixed_clocks(dut):
    await settle()
    # Both send the same ID. The faster remote requester loses at RTR.
    # Their accumulated skew stays below one time quantum (62.5 ns).
    for extended in (False, True):
        (slow, fast), m, task = await setup(dut, rate=1000000, ppm=(-800, 800))
        frame = Frame(0x155, b"winner", extended)
        wire, last = encode(frame)
        remote, _ = encode(Frame(frame.identifier, extended=extended, remote=True, dlc=frame.dlc))
        wire[-9] = 0  # ACK from the receiver
        rtr = last if extended else last - 1
        assert remote[:rtr] == wire[:rtr] and remote[rtr] == 1 and wire[rtr] == 0

        async def drive(node, seq):
            for b in seq:
                node.bus.open_drain(b)
                await node.clock.time.wait(1000)
            node.bus.release()

        other = cocotb.start_soon(drive(fast, remote[:rtr+1]))
        await drive(slow, wire + [1]*4)
        await other
        await stop(task)
        assert m.frames == [frame]
        m.report.clean()


@cocotb.test()
async def short_pulse(dut):
    """A pulse on the idle bus that is over before the sample point is no start of frame: nobody sends an error flag. A frame that waited
    at that moment is sent after it, and the others receive it."""
    for size in (.05, .3, .6):                                  # of a bit. The sample point is later
        nodes, _, task = await setup(dut)
        hand, frame = pin(dut, 0, 2), Frame(0x321, b"b")
        hand.open_drain(0)
        await Timer(1, "ns")
        tasks = [cocotb.start_soon(node.attempt(wish)) for node, wish in zip(nodes, (None, frame))]
        await Timer(round(2000 * size), "ns")
        hand.open_drain(1)
        results = [await with_timeout(wait, 3, "ms") for wait in tasks]
        assert results == ["received", "sent"] and nodes[0].received == [frame], (size, results)
        assert not any(node.errors or node.flags or node.tec or node.rec for node in nodes), size
        await stop(task)
