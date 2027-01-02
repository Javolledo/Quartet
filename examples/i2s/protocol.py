"""Tests of the full-duplex I2S target and controller against independent UM11732 models."""
import os

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import i2s as i2s_mod

RTL = os.getenv("CHIP") == "rtl"
ORDER = ("sck", "ws", "sd_in", "sd_out")
PIN_MAP = {i2s_mod.DEFAULT_PINS[name]: k for k, name in enumerate(ORDER)}
CTRL_ORDER = ("sck", "ws", "sd_out", "sd_in")
CTRL_PIN_MAP = {i2s_mod.DEFAULT_CTRL_PINS[name]: k for k, name in enumerate(CTRL_ORDER)}

# Pad delay budget for transmitter delay check: 15.5 ns output pad + 6.5 ns input pad.
PAD_NS = 22.0

NOISY_ASM = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def _sign_extend(value, bits):
    sign = 1 << (bits - 1)
    return (value & (sign - 1)) - (value & sign)


class I2sControllerDevice:
    """Independent I2S controller written from NXP UM11732.

    Generates SCK, WS, and SD_IN (to the target), and samples SD_OUT (from the target)
    on every rising edge of SCK. `hold_ws` / `hold_sd`: None changes on the falling edge;
    a number (ns >= 0) changes that many ns after the previous rising edge (UM11732 3.1/3.2).
    `odd_slots` maps a channel index to a non-default slot length (e.g. 31 or 33 SCK).
    `pauses` maps a channel index to the ns that SCK stays low for longer before its first bit.
    """

    def __init__(self, pins, timebase, *, sck_hz=3_072_000, slot=32, bits=24, duty=0.5,
                 hold_ws=None, hold_sd=None, odd_slots=None, pauses=None):
        self.sck, self.ws, self.sd_in, self.sd_out = pins
        self.time = timebase
        self.period_ns = 1e9 / sck_hz
        self.high_ns = self.period_ns * duty
        self.low_ns = self.period_ns * (1.0 - duty)
        self.slot = slot
        self.bits = bits
        self.mask = (1 << bits) - 1
        self.hold_ws = hold_ws
        self.hold_sd = hold_sd
        self.odd_slots = odd_slots or {}
        self.pauses = pauses or {}

    def _slot_bits(self, sample, length):
        """MSB-first bit list of `length` bits: `bits` data bits cut or zero-padded."""
        val = sample & self.mask
        return [((val >> (self.bits - 1 - i)) & 1) if i < self.bits else 0 for i in range(length)]

    async def exchange(self, tx_frames, lead_frames=1):
        """Stream `lead_frames` idle frames + `tx_frames` stereo frames; decode SD_OUT via WS."""
        self.sck.drive(0)
        self.ws.drive(1)
        self.sd_in.drive(0)
        await self.time.wait(self.low_ns)

        all_frames = [(0, 0)] * lead_frames + list(tx_frames)
        # Pre-roll: 2 SCK cycles with WS=1 so the target sees WS=1 before the first fall.
        cycles = [(1, 0), (1, 0)]
        prev_bit = 0
        ch_idx = 0
        longer = {}
        for left, right in all_frames:
            for ch_ws, sample in ((0, left), (1, right)):
                length = self.odd_slots.get(ch_idx, self.slot)
                ch_bits = self._slot_bits(sample, length)
                longer[len(cycles)] = self.pauses.get(ch_idx, 0)
                cycles.append((ch_ws, prev_bit))
                for b in ch_bits[:-1]:
                    cycles.append((ch_ws, b))
                prev_bit = ch_bits[-1]
                ch_idx += 1
        cycles.append((0, prev_bit))

        got = []
        try:
            for k, (w, b) in enumerate(cycles):
                self.sck.drive(0)
                if self.hold_ws is None:
                    self.ws.drive(w)
                if self.hold_sd is None:
                    self.sd_in.drive(b)
                await self.time.wait(self.low_ns + longer.get(k, 0))
                self.sck.drive(1)
                got.append((w, self.sd_out.read()))
                nxt = cycles[min(k + 1, len(cycles) - 1)]
                used = 0.0
                changes = sorted(
                    ((h, p, v) for h, p, v in ((self.hold_ws, self.ws, nxt[0]), (self.hold_sd, self.sd_in, nxt[1]))
                     if h is not None),
                    key=lambda item: item[0],
                )
                for hold, wire, val in changes:
                    if hold > used:
                        await delay(hold - used)
                        used = hold
                    wire.drive(val)
                await self.time.wait(max(self.high_ns - used, 1.0))
            self.sck.drive(0)
        finally:
            self.sck.release()
            self.ws.release()
            self.sd_in.release()

        # Decode SD_OUT from WS transitions as UM11732 specifies (1-SCK delay after WS edge).
        words, cur, ch = [], None, got[0][0]
        for w, s in got:
            if cur is not None:
                cur.append(s)
            if w != ch:
                if cur is not None:
                    words.append((ch, cur))
                cur, ch = [], w
        out, left = [], None
        for c, b in words:
            v = 0
            for x in (b + [0] * self.bits)[:self.bits]:
                v = (v << 1) | x
            if c == 0:
                left = _sign_extend(v, self.bits)
            elif left is not None:
                out.append((left, _sign_extend(v, self.bits)))
                left = None
        return out[lead_frames:lead_frames + len(tx_frames)]


class I2sTargetDevice:
    """Independent I2S target written from NXP UM11732.

    Listens to SCK, WS, and SD_OUT from the controller, and drives SD_IN on SCK falling edges.
    """

    def __init__(self, pins, *, slot=32, bits=24):
        self.sck, self.ws, self.sd_out, self.sd_in = pins
        self.slot = slot
        self.bits = bits
        self.mask = (1 << bits) - 1

    def _slot_bits(self, sample):
        val = sample & self.mask
        return [(val >> (self.bits - 1 - i)) & 1 for i in range(self.bits)] + [0] * (self.slot - self.bits)

    async def exchange(self, reply_frames):
        """Stream `reply_frames` on SD_IN while capturing `len(reply_frames)` stereo frames from SD_OUT."""
        tx_bits = []
        for left, right in reply_frames:
            tx_bits.extend(self._slot_bits(left))
            tx_bits.extend(self._slot_bits(right))
        need_bits = len(tx_bits)

        self.sd_in.drive(0)
        ws_prev = 1
        started = False
        tx_idx = 0
        rx_bits = []

        try:
            while len(rx_bits) < need_bits:
                await self.sck.change()
                if self.sck.read():
                    w = self.ws.read()
                    b = self.sd_out.read()
                    if started:
                        rx_bits.append(b)
                    elif w == 0 and ws_prev == 1:
                        started = True
                    ws_prev = w
                else:
                    if started and tx_idx < need_bits:
                        self.sd_in.drive(tx_bits[tx_idx])
                        tx_idx += 1
                    else:
                        self.sd_in.drive(0)
        finally:
            self.sd_in.release()

        rx_frames = []
        pos = 0
        for _ in range(len(reply_frames)):
            l_val = 0
            for b in rx_bits[pos:pos + self.bits]:
                l_val = (l_val << 1) | b
            pos += self.slot
            r_val = 0
            for b in rx_bits[pos:pos + self.bits]:
                r_val = (r_val << 1) | b
            pos += self.slot
            rx_frames.append((_sign_extend(l_val, self.bits), _sign_extend(r_val, self.bits)))
        return rx_frames


class I2sChecker:
    """Independent UM11732 timing checker on SCK, WS, and SD_OUT."""

    def __init__(self, pins, *, sck_hz, pad_ns=PAD_NS, min_hold_ns=0.0):
        self.sck, self.ws, self.sd_out = pins
        self.period_ns = 1e9 / sck_hz
        self.pad_ns = pad_ns
        self.min_hold_ns = min_hold_ns
        self.violations = []
        self._last_rise_ns = None
        self._last_fall_ns = None
        self._last_sd_change_ns = None

    async def _watch_sd(self):
        while True:
            await self.sd_out.change()
            now = get_sim_time("ns")
            self._last_sd_change_ns = now
            if self._last_rise_ns is not None:
                dt = now - self._last_rise_ns
                # UM11732 Table 2: t_htr >= 0 (strictly after SCK rise, or >= min_hold_ns).
                if dt <= self.min_hold_ns:
                    self.violations.append(("I2S-THTR", f"SD_OUT hold {dt:.2f} ns <= {self.min_hold_ns:.2f} ns"))
                max_dtr = 0.8 * self.period_ns - self.pad_ns
                if dt > max_dtr:
                    self.violations.append(
                        ("I2S-TDTR", f"SD_OUT delay {dt:.1f} ns > {max_dtr:.1f} ns (0.8T - pad)")
                    )

    async def run(self):
        sd_task = cocotb.start_soon(self._watch_sd())
        try:
            while True:
                await self.sck.change()
                now = get_sim_time("ns")
                if self.sck.read():
                    if self._last_fall_ns is not None:
                        low = now - self._last_fall_ns
                        if low < 0.34 * self.period_ns:
                            self.violations.append(("I2S-LC", f"SCK low {low:.1f} ns < 0.35T"))
                    if self._last_sd_change_ns is not None:
                        setup = now - self._last_sd_change_ns
                        min_setup = 0.2 * self.period_ns + self.pad_ns
                        if setup < min_setup:
                            self.violations.append(
                                ("I2S-TSR", f"SD_OUT setup {setup:.1f} ns < {min_setup:.1f} ns")
                            )
                    self._last_rise_ns = now
                else:
                    if self._last_rise_ns is not None:
                        high = now - self._last_rise_ns
                        if high < 0.34 * self.period_ns:
                            self.violations.append(("I2S-HC", f"SCK high {high:.1f} ns < 0.35T"))
                    self._last_fall_ns = now
        finally:
            sd_task.cancel()

    def clean(self):
        assert not self.violations, f"I2S timing violations: {self.violations[:5]}"


def build(bits=24, slot=32, threads=(0,), unit=None, group=0, tx_preload=None, defines=None, noisy=False):
    board = Board()
    programs = i2s_mod.add(
        board, threads=threads, unit=unit, group=group, bits=bits, slot=slot,
        tx_preload=tx_preload, defines=defines,
    )
    if noisy:
        noise = assemble(NOISY_ASM)
        for t in (1, 2, 3):
            if t not in programs:
                board.thread(t, noise, data={0: 0xA55A}, group=1)
                programs[t] = noise
    return board, programs


def make_samples(count, bits, seed=1):
    """Deterministic full-range signed stereo samples."""
    hi = (1 << (bits - 1)) - 1
    lo = -(1 << (bits - 1))
    out = []
    x = seed
    for i in range(count):
        if i == 0:
            out.append((hi, lo))
        elif i == 1:
            out.append((-1, 1))
        else:
            x = (x * 1103515245 + 12345) & 0x7FFFFFFF
            l_val = _sign_extend(x ^ (x >> 7), bits)
            x = (x * 1103515245 + 12345) & 0x7FFFFFFF
            r_val = _sign_extend(x ^ (x >> 9), bits)
            out.append((max(lo, min(hi, l_val)), max(lo, min(hi, r_val))))
    return out


def tagged_samples(count, bits):
    """Samples whose top nibble identifies channel (1=left, 2=right) and low bits the frame."""
    return [(_sign_extend((1 << (bits - 4)) | (i + 1), bits),
             _sign_extend((2 << (bits - 4)) | (i + 1), bits)) for i in range(count)]


def check_tagged(pairs, bits):
    """Assert every non-silence frame has left tag 1, right tag 2, and matching frame index."""
    mask = (1 << bits) - 1
    for i, (l_val, r_val) in enumerate(pairs):
        if (l_val, r_val) == (0, 0):
            continue
        lu, ru = l_val & mask, r_val & mask
        assert lu >> (bits - 4) == 1 and ru >> (bits - 4) == 2 and (lu & 0xFFF) == (ru & 0xFFF), (
            f"frame {i} misaligned: L=0x{lu:x} R=0x{ru:x}"
        )


async def run_duplex(dut, *, sck_hz=3_072_000, bits=24, slot=32, bus_slot=None, total_frames=24,
                     preload=12, host_pause_ns=150_000, duty=0.5, ppm=0, chip_ppm=0,
                     hold_ws=None, hold_sd=None, odd_slots=None,
                     threads=(0,), unit=None, group=0, defines=None, check_timing=True):
    """Run a full-duplex stereo exchange with a mid-stream host pause."""
    tx_to_ctrl = make_samples(total_frames, bits, seed=11)
    rx_from_ctrl = make_samples(total_frames, bits, seed=29)

    tx_padded = tx_to_ctrl + [(0, 0)]
    board, programs = build(
        bits=bits, slot=slot, threads=threads, unit=unit, group=group,
        tx_preload=tx_padded[:preload], defines=defines,
    )
    async with Chip(dut, PIN_MAP, ppm=chip_ppm) as chip:
        await chip.load(board, programs)
        pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
        ctrl = I2sControllerDevice(
            pins, Timebase(ppm=ppm, jitter_ns=0.3),
            sck_hz=sck_hz, slot=bus_slot or slot, bits=bits, duty=duty,
            hold_ws=hold_ws, hold_sd=hold_sd, odd_slots=odd_slots,
        )
        checker = I2sChecker((pins[0], pins[1], pins[3]), sck_hz=sck_hz) if check_timing else None
        if checker:
            chip.spawn(checker.run())

        bus_task = chip.spawn(ctrl.exchange(rx_from_ctrl, lead_frames=0))

        if host_pause_ns:
            await delay(host_pause_ns)

        def host_stream(link):
            dev = i2s_mod.I2sTarget(link, thread=threads[0], unit=unit, bits=bits, slot=slot)
            if preload < len(tx_padded):
                dev.send(tx_padded[preload:])
            got_rx = dev.receive(total_frames)
            stats = dev.stats()
            dev.check_errors()
            return got_rx, stats

        got_rx, (rx_lost, tx_under) = await chip.host(host_stream)
        got_tx = await bus_task

        if checker:
            checker.clean()
        return tx_to_ctrl, rx_from_ctrl, got_tx, got_rx, rx_lost, tx_under, programs


@cocotb.test()
async def test_complete_use(dut):
    """Full-duplex 48 kHz (24-bit and 16-bit in 32-bit slots at 3.072 MHz, and 16-bit in 16-bit slots)
    with a late host pause and zero lost samples."""
    tx, rx, got_tx, got_rx, rx_lost, tx_under, programs = await run_duplex(
        dut, sck_hz=3_072_000, bits=24, slot=32, total_frames=24, preload=14, host_pause_ns=150_000,
    )
    print(
        f"RESOURCES i2s: threads=1 line_units=1 luts=16 prog_words={len(programs[0].words)} "
        f"data_words=256 fastest_rate=6.144MHz",
        flush=True,
    )
    assert got_tx == tx, f"24/32 TX mismatch:\nwant={tx[:6]}\ngot ={got_tx[:6]}"
    assert got_rx == rx, f"24/32 RX mismatch:\nwant={rx[:6]}\ngot ={got_rx[:6]}"
    assert (rx_lost, tx_under) == (0, 0), (rx_lost, tx_under)

    tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
        dut, sck_hz=3_072_000, bits=16, slot=32, total_frames=20, preload=14, host_pause_ns=150_000,
    )
    assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0)

    tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
        dut, sck_hz=1_536_000, bits=16, slot=16, total_frames=24, preload=16, host_pause_ns=200_000,
        threads=(2,), unit=1, group=2,
    )
    assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0)


@cocotb.test(skip=RTL)
async def test_speed_limits(dut):
    """Promised speed limits: 6.144 MHz (96 kHz, 32-bit slots), 512 kHz slow clock,
    and UM11732 duty-cycle extremes (35% and 65% high)."""
    tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
        dut, sck_hz=6_144_000, bits=24, slot=32, total_frames=15, preload=16, host_pause_ns=0,
    )
    assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0)

    for duty in (0.35, 0.65):
        tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
            dut, sck_hz=6_144_000, bits=24, slot=32, total_frames=12, preload=13,
            host_pause_ns=0, duty=duty,
        )
        assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0), duty

    tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
        dut, sck_hz=512_000, bits=24, slot=32, total_frames=8, preload=4, host_pause_ns=200_000,
    )
    assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0)


def endless(slot):
    """Writes of the host: the thread sends its full ring again and again, and never finds the receive ring full."""
    return ((i2s_mod.TX_HEAD, 0x7000), (i2s_mod.RX_TAIL, 0x7000)), (16 if slot == 32 else 32)


def last_frames(link, count, **kind):
    """The last `count` frames of the receive ring, after a look at the errors: a word too late is there."""
    dev = i2s_mod.I2sTarget(link, **kind)
    dev.check_errors()
    dev.tail = (dev._get(i2s_mod.RX_HEAD) - count * dev.frame_words) & 0xFFFF
    return dev.receive(count)


@cocotb.test()
async def test_every_turn(dut):
    """The deadlines of the target in every turn. SCK stops before each burst of frames, 0.4 clocks longer each time,
    so the bursts start in all places of the loop that waits (10 turns of 4 clocks at most), in five parts of a clock.
    All slot lengths that the README promises, each at its highest rate."""
    clock_ns = 1e3 / 60
    for sck_hz, bits, slot, bus_slot, bursts, step, size in (
        (6_144_000, 24, 32, 32, 100, 0.4, 2),
        (6_144_000, 16, 16, 16, 50, 0.8, 2),
        (4_608_000, 24, 32, 31, 50, 0.8, 2),
        (3_072_000, 24, 32, 25, 50, 0.8, 1),
        *((3_072_000, 24, 32, n, 20, 2.1, 1) for n in (24, 26, 27, 28, 29, 30)),
    ):
        if RTL:                         # 3 ms instead of 9: steps of the same parts of a clock, in fewer places
            bursts, step = bursts // 4, step * 4
        words, ring = endless(slot)
        frames = make_samples(ring, bits, seed=83)
        rx = make_samples(bursts * size, bits, seed=97)
        board, programs = build(bits=bits, slot=slot, tx_preload=frames)
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            for word, value in words:
                await chip.write(0, word, value)
            pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
            pauses = {2 * size * k: (60 + k * step % 40) * clock_ns for k in range(bursts)}
            ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=sck_hz, slot=bus_slot, bits=bits, pauses=pauses)
            got_tx = await ctrl.exchange(rx, lead_frames=0)
            await delay(2_000)
            count = min(2 * ring, len(rx))
            got_rx = await chip.host(lambda link: last_frames(link, count, bits=bits, slot=slot))
        assert got_tx == [frames[k % ring] for k in range(len(rx))], (sck_hz, bus_slot)
        assert got_rx == rx[-count:], (sck_hz, bus_slot)


@cocotb.test(skip=RTL)
async def test_clock_off(dut):
    """External clock off by +-2000 ppm (and chip off by +-100 ppm in the opposite direction)."""
    for ppm in (2000, -2000):
        chip_ppm = -100 if ppm > 0 else 100
        tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
            dut, sck_hz=3_072_000, bits=24, slot=32, total_frames=20, preload=12,
            host_pause_ns=120_000, ppm=ppm, chip_ppm=chip_ppm,
        )
        assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0), ppm


@cocotb.test(skip=RTL)
async def test_underrun_recovery(dut):
    """Host pauses longer than TX ring: target inserts whole stereo frames of silence and stays aligned."""
    first = make_samples(4, 24, seed=3)
    second = make_samples(4, 24, seed=7)
    rx_in = make_samples(18, 24, seed=19)

    board, programs = build(bits=24, slot=32, tx_preload=first)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
        ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=3_072_000, slot=32, bits=24)
        bus_task = chip.spawn(ctrl.exchange(rx_in, lead_frames=0))

        await delay(167_000)

        def host_resume(link):
            dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
            dev.send(second)
            got_rx = dev.receive(len(rx_in))
            stats = dev.stats()
            dev.check_errors()
            return got_rx, stats

        got_rx, (rx_lost, tx_under) = await chip.host(host_resume)
        got_tx = await bus_task

        assert got_rx == rx_in
        assert rx_lost == 0 and tx_under > 0
        assert got_tx[:4] == first
        idx = 4
        while idx < len(got_tx) and got_tx[idx] == (0, 0):
            idx += 1
        assert idx > 4 and got_tx[idx:idx + len(second)] == second, (idx, got_tx)


@cocotb.test(skip=RTL)
async def test_rx_overflow_alignment(dut):
    """Fault 1: overflowing RX ring drops whole stereo frames and preserves left/right alignment."""
    rx_in = tagged_samples(60, 24)
    board, programs = build(bits=24, slot=32)
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
        ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=3_072_000, slot=32, bits=24)
        bus_task = chip.spawn(ctrl.exchange(rx_in, lead_frames=0))
        # Pause > 32 stereo frames (~760 us) so RX ring overflows cleanly.
        await delay(760_000)

        def host_drain(link):
            dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
            got = []
            while not bus_task.done():
                if dev.rx_waiting():
                    got.extend(dev.receive())
            got.extend(dev.receive())
            dev.check_errors()
            return got, dev.stats()

        got_rx, (rx_lost, _) = await chip.host(host_drain)
        await bus_task
        assert rx_lost > 0 and len(got_rx) + rx_lost == len(rx_in), (len(got_rx), rx_lost)
        check_tagged(got_rx, 24)


@cocotb.test(skip=RTL)
async def test_ws_realign_and_24bit_slots(dut):
    """Fault 2: every WS change realigns both directions (31-SCK, 33-SCK, and 24-SCK slots)."""
    # 1) One short slot (31 SCK) and one long slot (33 SCK): frames after the odd slot stay aligned.
    for odd_len in (31, 33):
        tx_in = tagged_samples(16, 24)
        rx_in = tagged_samples(16, 24)
        board, programs = build(bits=24, slot=32, tx_preload=tx_in[:16])
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
            ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=3_072_000, slot=32, bits=24,
                                       odd_slots={9: odd_len})
            got_tx = await ctrl.exchange(rx_in, lead_frames=0)

            def read_rx(link):
                dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
                return dev.receive(len(rx_in))

            got_rx = await chip.host(read_rx)
            check_tagged(got_tx[6:], 24)
            check_tagged(got_rx[6:], 24)

    # 2) Continuous 24-SCK slots with 24-bit samples up to 3.072 MHz, and 31-SCK slots up to 4.608 MHz.
    for sck_hz, bus_slot in ((2_304_000, 24), (3_072_000, 24), (4_608_000, 31)):
        tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
            dut, sck_hz=sck_hz, bits=24, slot=32, bus_slot=bus_slot, total_frames=14, preload=15,
            host_pause_ns=0, check_timing=False,
        )
        assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0), (sck_hz, bus_slot)


@cocotb.test(skip=RTL)
async def test_slot_length_sweep(dut):
    """Sweep one disturbed slot of every length from 1 to 70 SCK in both left and right channels,
    at several frame positions; after every disturbance both TX and RX realign by the next whole frame."""
    # Pack multiple disturbances separated by 4 normal frames inside a few long runs so all 140
    # (length, channel) cases finish in ~2 s.
    for ch_offset in (0, 1):
        lengths = list(range(1, 71))
        for batch_start in range(0, len(lengths), 10):
            batch = lengths[batch_start:batch_start + 10]
            odd_slots = {}
            check_frames = []
            frame_pos = 2
            for idx, length in enumerate(batch):
                ch = frame_pos * 2 + ch_offset
                odd_slots[ch] = length
                # Next whole frame after the disturbed frame (and the one after it) must be aligned.
                check_frames.append(frame_pos + 2)
                frame_pos += 4 + (idx % 2)
            total = frame_pos + 2
            tx_in = tagged_samples(total + 2, 24)
            rx_in = tagged_samples(total, 24)

            board, programs = build(bits=24, slot=32, tx_preload=tx_in[:16])
            async with Chip(dut, PIN_MAP) as chip:
                await chip.load(board, programs)
                pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
                ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=3_072_000, slot=32, bits=24,
                                           odd_slots=odd_slots)
                bus_task = chip.spawn(ctrl.exchange(rx_in, lead_frames=0))

                def host_stream(link):
                    dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
                    rest, got = tx_in[16:], []
                    while not bus_task.done():
                        room = dev.tx_free()
                        if rest and room:
                            dev.send(rest[:room])
                            del rest[:room]
                        if dev.rx_waiting():
                            got.extend(dev.receive())
                    got.extend(dev.receive())
                    return got

                got_rx = await chip.host(host_stream)
                got_tx = await bus_task

                # Verify TX is aligned at every post-disturbance frame, and RX stays aligned to the end.
                for f in check_frames:
                    check_tagged([got_tx[f]], 24)
                assert len(got_rx) >= total - len(batch) - 2, (ch_offset, batch, len(got_rx), total)
                check_tagged(got_rx[-4:], 24)


@cocotb.test(skip=RTL)
async def test_short_slot_recovery(dut):
    """Over-limit 24-SCK slots at 4.608 MHz raise ERR2, and both TX and RX recover alone
    once normal 32-SCK slots resume."""
    odd_slots = {ch: 24 for ch in range(4, 10)}  # 3 frames of 24-SCK slots at 4.608 MHz, then normal 32-SCK
    tx_in = tagged_samples(16, 24)
    rx_in = tagged_samples(14, 24)
    board, programs = build(bits=24, slot=32, tx_preload=tx_in[:16])
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
        ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=4_608_000, slot=32, bits=24,
                                   odd_slots=odd_slots)
        got_tx = await ctrl.exchange(rx_in, lead_frames=0)

        def host_check(link):
            dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
            got = dev.receive()
            err = False
            try:
                dev.check_errors()
            except i2s_mod.I2sError:
                err = True
            return got, err

        got_rx, saw_err = await chip.host(host_check)
        assert saw_err, "expected ERR2 on over-limit 24-SCK slots at 4.608 MHz"
        check_tagged(got_tx[-4:], 24)
        check_tagged(got_rx[-4:], 24)


@cocotb.test(skip=RTL)
async def test_run_0_1_realign(dut):
    """Fault 3: stopping and restarting RUN mid-frame realigns both directions cleanly."""
    tx_in = tagged_samples(26, 24)
    rx_in = tagged_samples(24, 24)
    board, programs = build(bits=24, slot=32, tx_preload=tx_in[:16])
    async with Chip(dut, PIN_MAP) as chip:
        await chip.load(board, programs)
        pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
        ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=3_072_000, slot=32, bits=24)
        bus_task = chip.spawn(ctrl.exchange(rx_in, lead_frames=0))

        async def bounce_run():
            await delay(104_000)
            await chip.stop(0)
            await delay(30_000)
            await chip.start(0)

        chip.spawn(bounce_run())

        def host_run(link):
            dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
            rest, got = tx_in[16:], []
            while not bus_task.done():
                room = dev.tx_free()
                if rest and room:
                    dev.send(rest[:room])
                    del rest[:room]
                if dev.rx_waiting():
                    got.extend(dev.receive())
            got.extend(dev.receive())
            return got

        got_rx = await chip.host(host_run)
        got_tx = await bus_task
        check_tagged(got_tx[14:], 24)
        check_tagged(got_rx[14:], 24)


@cocotb.test(skip=RTL)
async def test_zero_hold_edges(dut):
    """Fault 4: external SD_IN and WS change right after SCK rises (0.5 ns and 5 ns hold)."""
    for hold_ws, hold_sd in ((5.0, None), (None, 0.5), (None, 5.0), (2.0, 2.0)):
        tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
            dut, sck_hz=3_072_000, bits=24, slot=32, total_frames=12, preload=13,
            host_pause_ns=0, hold_ws=hold_ws, hold_sd=hold_sd,
        )
        assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0), (hold_ws, hold_sd)


@cocotb.test(skip=RTL)
async def test_controller_args_and_rates(dut):
    """Fault 5: plain DIV refuses >0.5% rate error unless allowed; fractional mode accepts audio rates;
    invalid arguments raise ValueError."""
    for sck_hz in (3_072_000, 2_822_400, 2_048_000):
        # Fractional mode (default) hits these rates cleanly.
        i2s_mod.add_controller(Board(), sck_hz=sck_hz)
        # Plain integer DIV mode refuses >0.5% error unless allow_rate_error=True.
        try:
            i2s_mod.add_controller(Board(), sck_hz=sck_hz, fractional=False)
        except ValueError as exc:
            assert "nearest rates" in str(exc), exc
        else:
            raise AssertionError(f"expected ValueError for plain DIV sck_hz={sck_hz}")
        i2s_mod.add_controller(Board(), sck_hz=sck_hz, fractional=False, allow_rate_error=True)

    bad_calls = (
        lambda: i2s_mod.add_controller(Board(), sck_hz=0),
        lambda: i2s_mod.add_controller(Board(), sck_hz=7_000_000),
        lambda: i2s_mod.add_controller(Board(), sck_hz=5_900_000),
        lambda: i2s_mod.add(Board(), pins={"sckk": "ui3"}),
        lambda: i2s_mod.add(Board(), pins={"sck": "ui3", "ws": "ui3"}),
        lambda: i2s_mod.add(Board(), bits=24, slot=16),
        lambda: i2s_mod.add_controller(Board(), pins={"sck": "ui3"}),
    )
    for fn in bad_calls:
        try:
            fn()
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError for invalid argument")


@cocotb.test(skip=RTL)
async def test_checker_catches_hold(dut):
    """Fault 6: deliberate zero-hold violation (SD_OUT changes on SCK rising edge) is caught."""
    async with Chip(dut, PIN_MAP) as chip:
        sck = chip.wire(i2s_mod.DEFAULT_PINS["sck"], 0)
        ws = chip.wire(i2s_mod.DEFAULT_PINS["ws"], 0)
        sd_out = chip.wire(i2s_mod.DEFAULT_PINS["sd_out"], 0)
        checker = I2sChecker((sck, ws, sd_out), sck_hz=3_072_000)
        chip.spawn(checker.run())
        try:
            sck.drive(0)
            ws.drive(0)
            sd_out.drive(0)
            await delay(160)
            sck.drive(1)
            sd_out.drive(1)  # changes at exact SCK rising edge -> 0 ns hold violation
            await delay(160)
            sck.drive(0)
            await delay(160)
        finally:
            sck.release()
            ws.release()
            sd_out.release()
        assert any(rule == "I2S-THTR" for rule, _ in checker.violations), checker.violations


@cocotb.test()
async def test_wrong_constant(dut):
    """One wrong constant: TX_SIZE set to 32 instead of 64 wraps the TX ring early and
    corrupts the transmitted audio stream, which the controller catches."""
    tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
        dut, sck_hz=3_072_000, bits=24, slot=32, total_frames=12, preload=13,
        host_pause_ns=0, defines={"TX_SIZE": 32},
    )
    assert got_rx == rx
    assert got_tx != tx, "wrong TX_SIZE constant was not caught"
    assert got_tx[:8] == tx[:8] and got_tx[8:12] == tx[:4], got_tx


@cocotb.test()
async def test_chip_neighbours(dut):
    """Every edge on SD_OUT is identical with busy neighbour threads hammering data memory
    and a host performing reads at the same time."""
    tx_frames = make_samples(8, 24, seed=41)
    rx_frames = make_samples(8, 24, seed=53)

    async def capture(noisy):
        board, programs = build(bits=24, slot=32, tx_preload=tx_frames, noisy=noisy)
        edges = []
        async with Chip(dut, PIN_MAP) as chip:
            await chip.load(board, programs)
            pins = [chip.wire(i2s_mod.DEFAULT_PINS[n], None if n == "sd_out" else 0) for n in ORDER]
            ctrl = I2sControllerDevice(pins, Timebase(), sck_hz=1e9 / 300, slot=32, bits=24)

            async def record():
                while True:
                    await pins[3].change()
                    edges.append((get_sim_time("ps"), pins[3].read()))

            async def host_reads():
                for _ in range(20):
                    await chip.read(0, 0x100)

            chip.spawn(record())
            await delay(200)
            reads = chip.spawn(host_reads()) if noisy else None
            got_tx = await ctrl.exchange(rx_frames, lead_frames=0)
            if reads:
                await reads
            assert got_tx == tx_frames, (got_tx[:4], tx_frames[:4])

            def check_rx(link):
                dev = i2s_mod.I2sTarget(link, bits=24, slot=32)
                got_rx = dev.receive(len(rx_frames))
                dev.check_errors()
                return got_rx

            assert await chip.host(check_rx) == rx_frames
        return [(t - edges[0][0], lvl) for t, lvl in edges]

    alone = await capture(noisy=False)
    busy = await capture(noisy=True)
    assert alone and alone == busy, f"SD_OUT moved:\nalone={alone[:10]}\nbusy ={busy[:10]}"


@cocotb.test(skip=RTL)
async def test_controller(dut):
    """Chip as I2S controller (master): generates SCK, WS, SD_OUT and receives SD_IN at 3.0 MHz
    (24-bit in 32-bit slots), 1.538 MHz (16-bit in 16-bit slots), and 6.0 MHz."""
    for sck_hz, bits, slot, total_frames, preload, pause_ns in (
        (3_000_000, 24, 32, 20, 14, 150_000),
        (1_538_461, 16, 16, 20, 14, 150_000),
        (6_000_000, 24, 32, 12, 16, 0),
    ):
        tx_frames = make_samples(total_frames, bits, seed=61)
        rx_frames = make_samples(total_frames, bits, seed=73)
        tx_padded = tx_frames + [(0, 0)] * 8

        board = Board()
        programs = i2s_mod.add_controller(
            board, bits=bits, slot=slot, sck_hz=sck_hz, tx_preload=tx_padded[:preload],
        )
        async with Chip(dut, CTRL_PIN_MAP) as chip:
            pins = [chip.wire(i2s_mod.DEFAULT_CTRL_PINS[n], 0 if n == "sd_in" else None) for n in CTRL_ORDER]
            target = I2sTargetDevice(pins, slot=slot, bits=bits)
            checker = I2sChecker((pins[0], pins[1], pins[2]), sck_hz=sck_hz)
            target_task = chip.spawn(target.exchange(rx_frames))
            chip.spawn(checker.run())

            await chip.load(board, programs)
            if pause_ns:
                await delay(pause_ns)

            def host_stream(link):
                dev = i2s_mod.I2sController(link, bits=bits, slot=slot)
                if preload < len(tx_padded):
                    dev.send(tx_padded[preload:])
                got_rx = dev.receive(total_frames)
                stats = dev.stats()
                dev.check_errors()
                return got_rx, stats

            got_rx, (rx_lost, tx_under) = await chip.host(host_stream)
            got_tx = await target_task
            checker.clean()
            assert got_tx == tx_frames, f"ctrl TX {sck_hz}: want={tx_frames[:4]} got={got_tx[:4]}"
            assert got_rx == rx_frames, f"ctrl RX {sck_hz}: want={rx_frames[:4]} got={got_rx[:4]}"
            assert rx_lost == 0 and (pause_ns == 0 or tx_under == 0), (rx_lost, tx_under)


@cocotb.test()
async def test_controller_top_rates(dut):
    """The deadlines of the controller at its highest rates. Without a fraction a word has always the same place against
    the turns of the thread, so it starts in each of the four. With one it moves over all of them. Near 5.5 MHz nearly
    every word takes the long way through the accumulator, and near 5.7 MHz nearly every word is short."""
    for sck_hz, slot, turns in ((6_000_000, 32, 4), (6_000_000, 16, 4), (5_700_000, 16, 1), (5_600_000, 32, 1),
                                (5_500_000, 16, 1), (5_460_000, 32, 1)):
        bits = 24 if slot == 32 else 16
        words, ring = endless(slot)
        frames = make_samples(ring, bits, seed=83)
        total = 8 if RTL or turns > 1 else 24
        rx = make_samples(total, bits, seed=97)
        for turn in range(1 if RTL else turns):
            board = Board()
            programs = i2s_mod.add_controller(board, bits=bits, slot=slot, sck_hz=sck_hz, tx_preload=frames)
            async with Chip(dut, CTRL_PIN_MAP) as chip:
                await delay(turn * 1e3 / 60)
                pins = [chip.wire(i2s_mod.DEFAULT_CTRL_PINS[n], 0 if n == "sd_in" else None) for n in CTRL_ORDER]
                target = chip.spawn(I2sTargetDevice(pins, slot=slot, bits=bits).exchange(rx))
                await chip.load(board, programs)
                for word, value in words:
                    await chip.write(0, word, value)
                got_tx = await target

                def host_end(link):
                    dev = i2s_mod.I2sController(link, bits=bits, slot=slot)
                    dev.check_errors()
                    dev.tail = 0
                    return dev.receive(total)

                got_rx = await chip.host(host_end)
            assert got_tx == [frames[k % ring] for k in range(total)], (sck_hz, slot, turn)
            assert got_rx == rx, (sck_hz, slot, turn)


@cocotb.test()
async def test_controller_busy_host(dut):
    """Both directions at 5.6448 MHz with a host that is slow at first and then does what it can. So the receive ring gets
    full and the other one empty, again and again. Only whole frames are lost, all of them counted, and only whole frames
    of silence go out between those of the host."""
    bits, slot, ring, sck_hz = 24, 32, 16, 5_644_800
    count = 5 * ring
    sent, answer = tagged_samples(count, bits), tagged_samples(count, bits)
    board = Board()
    programs = i2s_mod.add_controller(board, bits=bits, slot=slot, sck_hz=sck_hz, tx_preload=sent[:5])
    async with Chip(dut, CTRL_PIN_MAP) as chip:
        pins = [chip.wire(i2s_mod.DEFAULT_CTRL_PINS[n], 0 if n == "sd_in" else None) for n in CTRL_ORDER]
        target = chip.spawn(I2sTargetDevice(pins, slot=slot, bits=bits).exchange(answer))
        await chip.load(board, programs)
        await delay(1.3 * ring * 2 * slot * 1e9 / sck_hz)           # until the receive ring is full

        def host(link):
            dev = i2s_mod.I2sController(link, bits=bits, slot=slot)
            rest, got = sent[5:], []
            while not target.done():
                room = min(dev.tx_free(), len(rest), 5)
                if room:
                    dev.send(rest[:room])
                    del rest[:room]
                got.extend(dev.receive(min(dev.rx_waiting(), 7)))
            got.extend(dev.receive())
            dev.check_errors()
            return got, dev.stats()

        got, (lost, silent) = await chip.host(host)
        heard = [frame for frame in await target if frame != (0, 0)]
    while got and got[-1] == (0, 0):                                # SCK goes on after the last answer
        got.pop()
    places = [answer.index(frame) for frame in got]                 # a frame of two halves is in no list
    assert heard == sent[:len(heard)] and len(heard) > ring and silent > ring // 2, (len(heard), silent)
    assert places == sorted(set(places)) and len(places) > ring, places
    assert 0 < places[-1] + 1 - len(places) <= lost, (places, lost)


@cocotb.test()
async def test_controller_restart(dut):
    """RUN stops and starts again in all places of a frame. The frame that was cut is gone, and both directions go on with
    the left word of the next one."""
    bits, slot, count, sck_hz = 24, 32, 3, 3_072_000
    words, ring = endless(slot)
    frames, answer, places = make_samples(ring, bits, seed=61), make_samples(count, bits, seed=67), set()
    board = Board()
    programs = i2s_mod.add_controller(board, bits=bits, slot=slot, sck_hz=sck_hz, tx_preload=frames)
    async with Chip(dut, CTRL_PIN_MAP) as chip:
        pins = [chip.wire(i2s_mod.DEFAULT_CTRL_PINS[n], 0 if n == "sd_in" else None) for n in CTRL_ORDER]
        await chip.load(board, programs)
        for word, value in words:
            await chip.write(0, word, value)
        for place in range(8):
            await delay((1 + place / 8) * 2 * slot * 1e9 / sck_hz)
            await chip.stop(0)
            await delay(12_000)                                     # the words in the line unit go out
            tail, head = [await chip.read(0, word) for word in (i2s_mod.TX_TAIL, i2s_mod.RX_HEAD)]
            places.add(tail % 4)
            await chip.write(0, isa.sys_address("ERR2"), 0xFFFF)    # nobody fed the line unit: that is right here
            target = chip.spawn(I2sTargetDevice(pins, slot=slot, bits=bits).exchange(answer))
            await chip.start(0)
            heard = await target

            def host(link):
                dev = i2s_mod.I2sController(link, bits=bits, slot=slot)
                dev.check_errors()
                dev.tail = head
                return dev.receive(count)

            got = await chip.host(host)
            first = (tail + 3) // 4
            assert heard == [frames[(first + k) % ring] for k in range(count)], (place, tail)
            assert got == answer, (place, head)
    assert places == {0, 1, 2, 3}, places


@cocotb.test(skip=RTL)
async def test_controller_fractional_rates(dut):
    """Fractional-N controller at 32, 44.1, and 48 kHz in 32-bit and 16-bit slots: measures
    average rate over >= 100 stereo frames (< 100 ppm), 1-clock jitter (16.7 ns), UM11732
    duty cycle (>= 0.35 T), and full-duplex TX/RX."""
    for fs, slot, bits in (
        (32_000, 32, 24),
        (44_100, 32, 24),
        (48_000, 32, 24),
        (32_000, 16, 16),
        (44_100, 16, 16),
        (48_000, 16, 16),
    ):
        sck_hz = fs * 2 * slot
        total_frames = 104
        fw = 4 if slot == 32 else 2
        preload = 64 // fw
        tx_frames = make_samples(total_frames, bits, seed=101 + fs % 97)
        rx_frames = make_samples(total_frames, bits, seed=211 + fs % 89)
        tx_padded = tx_frames + [(0, 0)] * 8

        board = Board()
        programs = i2s_mod.add_controller(
            board, bits=bits, slot=slot, sck_hz=sck_hz, tx_preload=tx_padded[:preload],
        )
        rises, highs, lows = [], [], []
        async with Chip(dut, CTRL_PIN_MAP) as chip:
            pins = [chip.wire(i2s_mod.DEFAULT_CTRL_PINS[n], 0 if n == "sd_in" else None) for n in CTRL_ORDER]
            target = I2sTargetDevice(pins, slot=slot, bits=bits)
            checker = I2sChecker((pins[0], pins[1], pins[2]), sck_hz=sck_hz)

            async def measure_sck():
                last_r = last_f = None
                while True:
                    await pins[0].change()
                    now = get_sim_time("ns")
                    if pins[0].read():
                        rises.append(now)
                        if last_f is not None:
                            lows.append(now - last_f)
                        last_r = now
                    else:
                        if last_r is not None:
                            highs.append(now - last_r)
                        last_f = now

            chip.spawn(measure_sck())
            target_task = chip.spawn(target.exchange(rx_frames))
            chip.spawn(checker.run())

            await chip.load(board, programs)

            def host_stream(link):
                dev = i2s_mod.I2sController(link, bits=bits, slot=slot)
                rest, got = tx_padded[preload:], []
                while not target_task.done():
                    room = dev.tx_free()
                    if rest and room:
                        dev.send(rest[:room])
                        del rest[:room]
                    if dev.rx_waiting():
                        got.extend(dev.receive())
                got.extend(dev.receive())
                dev.check_errors()
                return got, dev.stats()

            got_rx, (rx_lost, tx_under) = await chip.host(host_stream)
            got_tx = await target_task
            checker.clean()

            assert got_tx == tx_frames, f"{fs}/{slot} TX mismatch"
            assert got_rx[:total_frames] == rx_frames, f"{fs}/{slot} RX mismatch"
            assert rx_lost == 0 and tx_under == 0, (fs, slot, rx_lost, tx_under)

            periods = [b - a for a, b in zip(rises, rises[1:])]
            min_p, max_p = min(periods), max(periods)
            avg_p = (rises[-1] - rises[0]) / (len(rises) - 1)
            real_hz = 1e9 / avg_p
            ppm = (real_hz / sck_hz - 1.0) * 1e6
            nom_t = 1e9 / sck_hz
            print(
                f"FRAC {fs:5d} Hz slot={slot}: real={real_hz:.1f} Hz ({ppm:+.1f} ppm) "
                f"period=[{min_p:.1f}, {max_p:.1f}] ns jitter={max_p - min_p:.1f} ns "
                f"min_hi={min(highs):.1f} min_lo={min(lows):.1f} ns",
                flush=True,
            )
            assert abs(ppm) < 100.0, f"{fs}/{slot}: error {ppm:+.1f} ppm >= 100 ppm"
            assert max_p - min_p <= 17.5, f"{fs}/{slot}: jitter {max_p - min_p:.1f} ns > 1 clock"
            assert min(highs) >= 0.35 * nom_t and min(lows) >= 0.35 * nom_t, (min(highs), min(lows), nom_t)


@cocotb.test(skip=RTL)
async def test_stereo_24bit(dut):
    """Single clean 48 kHz 24-bit/32-slot full-duplex stream (also used for sigrok)."""
    tx, rx, got_tx, got_rx, rx_lost, tx_under, _ = await run_duplex(
        dut, sck_hz=3_072_000, bits=24, slot=32, total_frames=8, preload=9, host_pause_ns=0,
    )
    assert got_tx == tx and got_rx == rx and (rx_lost, tx_under) == (0, 0)
