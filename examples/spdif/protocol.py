"""Tests of the S/PDIF transmitter and receiver against models of the other end, written from IEC 60958."""
import os
import random

import cocotb
from cocotb.simtime import get_sim_time

from bench import Chip
from common import Report, Timebase, delay
from quartet import isa
from quartet.asm import assemble
from quartet.board import Board

import spdif

RTL = os.getenv("CHIP") == "rtl"

# ---------------------------------------------------------------- the other end of the wire, from the standard
# IEC 60958-1 (line code, frames) and 60958-3 (consumer channel status). Time is counted in UI, half a bit:
# a frame has two subframes of 32 bits, so 128 UI. Nothing here comes from the program of the chip.

# Preambles as levels of 8 UI, when the level before them is 0. After a 1 they are inverted.
PREAMBLE = {"B": "11101000", "M": "11100010", "W": "11100100"}
# Channel status byte 3, bits 24-27: sampling frequency
FS_CODE = {44100: 0x0, 48000: 0x2, 32000: 0x3, 88200: 0x8, 96000: 0xA}
BLOCK = 192                                     # frames in a block of channel status
LEVEL_II_PPM = 1000                             # clock accuracy of a normal consumer source


def channel_status(rate, *, copy=True, category=0, accuracy=0, word=0x0B):
    """The 24 bytes of consumer channel status. accuracy: 0 = level II, 1 = level I. word 0x0B: 24 bits."""
    return bytes([0x04 if copy else 0x00, category, 0x00, FS_CODE[rate] | accuracy << 4, word]) + bytes(19)


def status_bit(status, frame):
    return status[frame // 8] >> (frame % 8) & 1


def subframe_bits(sample, v, u, c):
    """Time slots 4 to 31: 24 bits of audio, least first, validity, user, channel status and even parity."""
    bits = [sample >> i & 1 for i in range(24)] + [v, u, c]
    return bits + [sum(bits) & 1]


def encode(frames, status, *, start=0, level=0, validity=0, user=0, spoil=()):
    """[(left, right), ...] as the level of the line in each UI. Frame 0 of the list is frame `start` of a block.
    spoil: {subframe: "parity", "preamble", "order", "block", "no block", "status", "code", or the levels of another
    preamble}, errors on purpose."""
    levels = []
    for n, pair in enumerate(frames):
        at = (start + n) % BLOCK
        for channel, sample in enumerate(pair):
            wrong = dict(spoil).get(2 * n + channel)
            name = "W" if channel else "B" if at == 0 else "M"
            name = {"order": "W", "block": "B", "no block": "M"}.get(wrong, name)
            pattern = "11100110" if wrong == "preamble" else PREAMBLE[name]
            pattern = wrong if wrong and wrong[0] == "1" else pattern
            levels += [int(x) ^ level for x in pattern]
            level = levels[-1]
            bits = subframe_bits(sample & 0xFFFFFF, validity, user, status_bit(status, at) ^ (wrong == "status"))
            bits[-1] ^= wrong == "parity"
            for k, bit in enumerate(bits):
                level ^= not (wrong == "code" and k == 12)          # a change at the start of every bit
                levels.append(level)
                level ^= bit                    # and another in the middle of a one
                levels.append(level)
    return levels


class Source:
    """A consumer transmitter with its own oscillator, off by ppm, with jitter on every edge."""

    def __init__(self, wire, rate, *, ppm=0.0, jitter_ui=0.0, invert=False, skew_ns=0.0, seed=1, worst=0):
        """jitter_ui: peak to peak. Each edge is moved by a random amount, or with worst=1 or -1 by half of it, early and
        late in turn, so that every interval is wrong by the whole of it: with 1 the high ones are longer, with -1 they
        are shorter. With a skew of the same sign the two add up."""
        self.wire, self.rate, self.invert, self.skew_ns = wire, rate, invert, skew_ns
        self.ui_ns = 1e9 / (128 * rate)
        self.swing_ns = worst * jitter_ui * self.ui_ns
        self.time = Timebase(ppm=ppm, jitter_ns=0.0 if worst else jitter_ui * self.ui_ns / 2, seed=seed)

    async def play(self, levels, *, part=1):
        """Drives one level every 1/part of a UI. skew_ns makes every high pulse that much longer."""
        unit = self.ui_ns / part
        now, run = None, 0
        for level in levels:
            if level != now:
                if now is not None:
                    await self.time.wait(run * unit + self._stretch(now))
                self.wire.drive(level ^ self.invert)
                now, run = level, 0
            run += 1
        await self.time.wait(run * unit)

    def _stretch(self, level):
        self.swing_ns = -self.swing_ns
        return (self.skew_ns if level else -self.skew_ns) + self.swing_ns


class Sink:
    """A consumer receiver that only listens. It records the edges and judges them afterwards.

    Rules: S-UI an interval is not 1, 2 or 3 UI; S-PRE a bad preamble; S-CODE a bad biphase mark bit; S-PAR
    parity; S-ORDER channels out of turn; S-BLOCK blocks of another length than 192 frames; S-POL a preamble
    with the other polarity; S-RATE the sampling rate is out of tolerance; S-JIT jitter; S-STAT channel status."""

    def __init__(self, wire, rate, report, *, ppm=LEVEL_II_PPM, jitter_ui=0.25):
        self.wire, self.rate, self.report = wire, rate, report
        self.ppm, self.jitter_ui = ppm, jitter_ui
        self.ui_ns = 1e9 / (128 * rate)
        self.edges = []                         # (time in ns, level after it)

    async def run(self):
        while True:
            await self.wire.change()
            self.edges.append((get_sim_time("ns"), self.wire.read()))

    def judge(self, *, status=None):
        """Reads the recorded edges. Returns subframes (preamble, sample, v, u, c), from the first preamble on."""
        runs, odd = [], []                      # (UI between two edges, start, level), and those that are none
        for (t0, level), (t1, _) in zip(self.edges, self.edges[1:]):
            n = round((t1 - t0) / self.ui_ns)
            if n not in (1, 2, 3) or abs(t1 - t0 - n * self.ui_ns) > 0.4 * self.ui_ns:
                odd.append((len(runs), f"{t1 - t0:.1f} ns at {t0:.0f} is not 1, 2 or 3 UI of {self.ui_ns:.1f}"))
                n = min(3, max(1, n))
            runs.append((n, t0, level))
        patterns = {(3, 1, 1, 3): "B", (3, 3, 1, 1): "M", (3, 2, 1, 2): "W"}
        i, bad = 0, {at for at, _ in odd}
        while i < len(runs) and (tuple(r[0] for r in runs[i:i + 4]) not in patterns or bad & set(range(i, i + 4))):
            i += 1
        for at, text in odd:                    # what comes before the first preamble is not judged
            if at >= i:
                self.report.add("S-UI", text)
        out, starts, polarity, grid = [], [], None, []
        ui = 0
        while i + 4 <= len(runs):
            name = patterns.get(tuple(r[0] for r in runs[i:i + 4]))
            if name is None:
                self.report.add("S-PRE", f"no preamble at {runs[i][1]:.0f} ns: {[r[0] for r in runs[i:i + 4]]}")
                while True:                     # the clock goes on over what cannot be read
                    ui, i = ui + runs[i][0], i + 1
                    if i >= len(runs) or tuple(r[0] for r in runs[i:i + 4]) in patterns:
                        break
                continue
            if polarity is None:
                polarity = runs[i][2]
            elif runs[i][2] != polarity:
                self.report.add("S-POL", f"preamble {name} at {runs[i][1]:.0f} ns starts the other way")
            starts.append((ui, runs[i][1]))
            for r in runs[i:i + 4]:
                grid.append((ui, r[1]))
                ui += r[0]
            i += 4
            bits = []
            while len(bits) < 28 and i < len(runs):
                if runs[i][0] == 2:
                    bits.append(0)
                    grid.append((ui, runs[i][1]))
                    ui, i = ui + 2, i + 1
                elif runs[i][0] == 1 and i + 1 == len(runs):
                    break                       # the record ends in the middle of a one
                elif runs[i][0] == 1 and runs[i + 1][0] == 1:
                    bits.append(1)
                    grid += [(ui, runs[i][1]), (ui + 1, runs[i + 1][1])]
                    ui, i = ui + 2, i + 2
                else:
                    self.report.add("S-CODE", f"bit {len(bits)} after preamble {name} at {runs[i][1]:.0f} ns")
                    break
            if len(bits) < 28:
                break                           # cut by the end of the record, or reported above
            if sum(bits) & 1:
                self.report.add("S-PAR", f"odd parity in the subframe at {starts[-1][1]:.0f} ns")
            sample = sum(b << k for k, b in enumerate(bits[:24]))
            out.append((name, sample, bits[24], bits[25], bits[26]))
        self._order(out, status)
        self._timing(grid, starts)
        return out

    def _order(self, out, status):
        last_b = None
        for n, sub in enumerate(out):
            if last_b is None and n == 2 * BLOCK and sub[0] != "B":
                self.report.add("S-BLOCK", "no B preamble in the first %d frames" % BLOCK)
            if n and (sub[0] == "W") == (out[n - 1][0] == "W"):
                self.report.add("S-ORDER", f"subframe {n} is {sub[0]} after {out[n - 1][0]}")
            if sub[0] == "B":
                if last_b is not None and n - last_b != 2 * BLOCK:
                    self.report.add("S-BLOCK", f"B preambles {(n - last_b) / 2} frames apart")
                last_b = n
            elif last_b is not None and n - last_b >= 2 * BLOCK and (n - last_b) % (2 * BLOCK) == 0:
                self.report.add("S-BLOCK", f"no B preamble {(n - last_b) // 2} frames after the last one")
        first = next((n for n, sub in enumerate(out) if sub[0] == "B"), None)
        if first is None or status is None:
            return
        for channel in (0, 1):
            bits = [out[k][4] for k in range(first + channel, len(out), 2)]
            for k, bit in enumerate(bits):
                if bit != status_bit(status, k % BLOCK):
                    self.report.add("S-STAT", f"channel {channel}: status bit {k % BLOCK} is {bit}")
                    return

    def _timing(self, grid, starts):
        if len(starts) < 8:
            self.report.add("S-PRE", f"only {len(starts)} subframes")
            return
        (ui0, t0), (ui1, t1) = starts[0], starts[-1]
        self.measured_hz = (ui1 - ui0) / 128 / (t1 - t0) * 1e9
        off = (self.measured_hz / self.rate - 1) * 1e6
        if abs(off) > self.ppm:
            self.report.add("S-RATE", f"{self.measured_hz:.1f} Hz is {off:+.0f} ppm from {self.rate}")
        # Jitter: distance of each edge from the best steady clock through all of them, peak to peak
        n = len(grid)
        mean_u = sum(u for u, _ in grid) / n
        mean_t = sum(t for _, t in grid) / n
        slope = sum((u - mean_u) * (t - mean_t) for u, t in grid) / sum((u - mean_u) ** 2 for u, _ in grid)
        error = [t - mean_t - slope * (u - mean_u) for u, t in grid]
        self.jitter_ns = max(error) - min(error)
        if self.jitter_ns > self.jitter_ui * self.ui_ns:
            self.report.add("S-JIT", f"{self.jitter_ns:.1f} ns peak to peak, {self.jitter_ns / self.ui_ns:.2f} UI")


# ---------------------------------------------------------------- the tests
PINS = {"uo0": 0, "ui3": 1}
# The last word of a subframe ends with the first edge of the next one, so a run has two frames more than it counts
FILL = [(0x111111, 0x222222), (0x333333, 0x444444)]
NOISY = """
loop:   ld    r0, [0]
        st    r0, [0]
        jmp   loop
"""


def samples(count, seed=1):
    """Different full-range pairs, so that a received frame tells which one was sent."""
    rng = random.Random(seed)
    edge = [(0x7FFFFF, -0x800000), (0, -1), (-1, 0), (0x555555, -0x555556)]
    return (edge + [(rng.randrange(-0x800000, 0x800000), rng.randrange(-0x800000, 0x800000))
                    for _ in range(count)])[:count]


def build(*, tx=None, rx=True, noisy=False, defines=None, rx_defines=None, **options):
    """tx: sampling rate of the transmitter, or None. rx: add the receiver. defines: constants of a program."""
    board, programs = Board(), {}
    if tx:
        programs.update(spdif.add_transmitter(board, rate=tx, defines=defines, **options))
    if rx:
        programs.update(spdif.add_receiver(board, defines=rx_defines))
    if noisy:
        noise = assemble(NOISY)
        for t in (1, 3):
            board.thread(t, noise, data={0: 0xA55A}, group=1)
            programs[t] = noise
    return board, programs


def find_run(got, sent):
    """got has to be sent[i:i + len(got)]. Returns i."""
    assert got and got[0] in sent, "first frame %s was never sent" % (got[:1],)
    i = sent.index(got[0])
    wrong = next((k for k, (a, b) in enumerate(zip(got, sent[i:])) if a != b), None)
    assert wrong is None and i + len(got) <= len(sent), "frame %s of the run differs: %s" % (wrong, got[wrong or 0:][:2])
    return i


async def listen(dut, rate, *, frames=300, ppm=0.0, chip_ppm=0.0, jitter_ui=0.0, invert=False, skew_ns=0.0,
                 worst=0, noisy=False, rx_defines=None):
    """The model sends `frames` frames, the host reads all the time. Returns what was sent, what came, and the chip's
    own counts."""
    sent, status = samples(frames), channel_status(rate)
    board, programs = build(noisy=noisy, rx_defines=rx_defines)
    async with Chip(dut, PINS, ppm=chip_ppm) as chip:
        await chip.load(board, programs)
        source = Source(chip.wire("ui3", 0), rate, ppm=ppm, jitter_ui=jitter_ui, invert=invert, skew_ns=skew_ns,
                        worst=worst)
        task = chip.spawn(source.play(encode(sent + FILL, status)))

        def host(link):
            rx, got, cleared = spdif.Receiver(link), [], False
            while not task.done():
                got += rx.frames()
                if got and not cleared:         # what happened while it looked for the setting does not count
                    link.write(0, isa.sys_address("ERR2"), 0xFFFF)
                    cleared = True
            got += rx.frames()
            return got, rx.stats(), rx.lock(), link.read(0, isa.sys_address("ERR"), 2)

        got, stats, lock, errors = await chip.host(host)
    # no word lost in the line unit (with a constant changed on purpose, anything goes)
    assert rx_defines or errors == [0, 0], "ERR, ERR2 = %s at %d Hz" % (errors, rate)
    return sent, got, stats, lock


def check_listen(sent, got, stats, rate, *, lock_ms=1.6, spare=0):
    """Every frame that came is right and in order, and only those before the lock are missing, and `spare` more."""
    index = {pair: n for n, pair in enumerate(sent)}
    came = [f for f in got if (f.left, f.right) in index]
    assert len(got) - len(came) <= 2, "%d frames that were not sent" % (len(got) - len(came))
    places = [index[f.left, f.right] for f in came]
    if not spare:
        find_run([(f.left, f.right) for f in came], sent)
    first = places[0]
    assert places == sorted(set(places)), places
    assert first <= int(lock_ms * rate / 1000) + 1, "locked only at frame %d" % first
    assert first + len(came) >= len(sent) - spare, "%d frames came after frame %d, of %d; lost, bad %s" % (
        len(came), first, len(sent), stats)
    assert stats[0] == 0, "the ring was full %d times" % stats[0]
    status = channel_status(rate)
    for n, f in zip(places, came):
        assert f.valid and f.block == (n % BLOCK == 0) and f.status == status_bit(status, n % BLOCK), (n, f)
    return first


async def speak(dut, rate, *, frames=420, chip_ppm=0.0, defines=None, noisy=False):
    """The host sends `frames` frames through the transmitter, the model judges the wire. Returns the sink, what was
    sent, what the sink read and the underruns."""
    sent, status = samples(frames), channel_status(rate)
    board, programs = build(tx=rate, rx=False, noisy=noisy, defines=defines, tx_preload=sent[:32])
    async with Chip(dut, PINS, ppm=chip_ppm) as chip:
        sink = Sink(chip.wire("uo0"), rate, chip.report)
        listener = chip.spawn(sink.run())
        await chip.load(board, programs)

        def host(link):
            tx = spdif.Transmitter(link)
            tx.send(sent[32:])
            before = tx.underruns()
            while tx.free() < spdif.RING_FRAMES:
                pass
            return before, link.read(0, isa.sys_address("ERR"), 2)

        under, errors = await chip.host(host)
        await delay(8 * 1e9 / rate)
        listener.cancel()
        out = sink.judge(status=status)
    assert errors == [0, 0], "ERR, ERR2 = %s" % errors
    return sink, sent, out, under


def frames_of(out):
    """Subframes of the sink to frames (left, right, v), from the first left one."""
    k = 0 if out[0][0] != "W" else 1

    def signed(x):
        return x - (x >> 23 << 24)

    return [(signed(a[1]), signed(b[1]), a[2] | b[2]) for a, b in zip(out[k::2], out[k + 1::2])]


def check_speak(sent, out, under, report):
    report.clean()
    got = frames_of(out)
    at = next((n for n, f in enumerate(got) if not f[2]), 0)
    audio = [(left, right) for left, right, v in got[at:at + len(sent)] if not v]
    assert audio == sent, "sent %d frames, the wire had %d without a hole; %d underruns" % (len(sent), len(audio), under)
    assert all(f[2] and f[:2] == (0, 0) for f in got[at + len(sent):])


@cocotb.test()
async def test_complete_use(dut):
    """48 kHz in both directions at once: the model sends to the receiver and judges what the transmitter sends."""
    # the RTL is 30 times slower than the model, so it streams a third as long
    out_frames, in_frames = samples(80 if RTL else 230, seed=2), samples(100 if RTL else 300, seed=3)
    status = channel_status(48000, copy=False, category=0x22)
    board, programs = build(tx=48000, tx_preload=out_frames[:32], status=status)
    async with Chip(dut, PINS) as chip:
        sink = Sink(chip.wire("uo0"), 48000, chip.report)
        listener = chip.spawn(sink.run())
        await chip.load(board, programs)
        source = Source(chip.wire("ui3", 0), 48000, ppm=50, jitter_ui=0.05)
        task = chip.spawn(source.play(encode(in_frames + FILL, status)))

        def host(link):
            tx, rx = spdif.Transmitter(link), spdif.Receiver(link)
            todo, got = out_frames[32:], []
            while not task.done():
                room = min(tx.free(), len(todo), 16)
                if room:
                    tx.send(todo[:room])
                    del todo[:room]
                got += rx.frames(min(rx.waiting(), 16))
            got += rx.frames()
            tx.send(todo)
            while tx.free() < spdif.RING_FRAMES:
                pass
            return got, rx.stats(), rx.lock(), link.read(0, isa.sys_address("ERR"), 2)

        got, (lost, bad), lock, errors = await chip.host(host)
        await delay(100_000)
        listener.cancel()
        out = sink.judge(status=status)
        chip.report.clean()
    came = [(f.left, f.right) for f in got if (f.left, f.right) in in_frames]
    first = find_run(came, in_frames)
    print("RESULT both at once: rx from frame %d, %d frames, lost %d, bad %d, errors %s, tx %.0f Hz jitter %.1f ns"
          % (first, len(came), lost, bad, errors, sink.measured_hz, sink.jitter_ns), flush=True)
    assert first <= 8 and first + len(came) == len(in_frames) and lost == 0 and errors == [0, 0]
    assert lock == (44100, 48000)
    check_speak(out_frames, out, 0, chip.report)


@cocotb.test(skip=RTL)
async def test_receiver_rates(dut):
    """32, 44.1, 48 and 96 kHz, found without being told, streamed without a lost frame."""
    for rate in (44100, 48000, 96000, 32000):
        sent, got, stats, lock = await listen(dut, rate, frames=260)
        first = check_listen(sent, got, stats, rate)
        print("RESULT rx %6d Hz: from frame %d (%.2f ms), lost %d, bad %d, setting %s"
              % (rate, first, first / rate * 1e3, *stats, lock), flush=True)
        assert rate in lock


async def limits(dut, rate):
    """The limits of the receiver. A source off by the 1000 ppm of level II (the chip by 100 the other way), the two
    wires swapped or not, every high pulse longer and every low one shorter (or the other way round) by `skew` UI, and
    jitter, random or the worst of its size. The edges move over more than 100 clocks of the chip in a run, so each place
    against its clock comes many times. And a clean source that is off by 10 % (level III allows 12.5).
    An interval can be 0.3 UI wrong, as the README promises. In the last four signals it can be 0.35. That is too much
    for 48 and 96 kHz, but an edge is seldom so wrong: up to two frames may be missing there, and none may be wrong."""
    ui = 1e9 / (128 * rate)
    seldom = 2 if rate in (48000, 96000) else 0
    for ppm, jitter, skew, worst, spare in (
            (1000, 0.2, 0.1, 1, 0), (-1000, 0.2, 0.1, 1, 0), (1000, 0.2, -0.1, -1, 0), (-1000, 0.2, -0.1, -1, 0),
            (1000, 0.25, 0.0, 1, 0), (-1000, 0.25, 0.0, 1, 0), (1000, 0.25, 0.0, -1, 0), (-1000, 0.25, 0.0, -1, 0),
            (100000, 0.0, 0.0, 0, 0), (-100000, 0.0, 0.0, 0, 0),
            (1000, 0.25, 0.1, 0, seldom), (-1000, 0.25, -0.1, 0, seldom),
            (1000, 0.2, -0.15, 0, seldom), (-1000, 0.2, 0.15, 0, seldom)):
        # long enough to lock and then some; 10 % over 96 kHz is more than the host port can take away for long
        frames = 100 if rate == 96000 and ppm == 100000 else {32000: 90, 44100: 80, 48000: 80, 96000: 130}[rate]
        sent, got, stats, _ = await listen(dut, rate, frames=frames, ppm=ppm, chip_ppm=-100 if ppm > 0 else 100,
                                           jitter_ui=jitter, skew_ns=skew * ui, invert=ppm < 0, worst=worst,
                                           noisy=worst != 0)
        check_listen(sent, got, stats, rate, lock_ms=3.5, spare=spare)


@cocotb.test(skip=RTL)
async def test_limits_32k(dut):
    await limits(dut, 32000)


@cocotb.test(skip=RTL)
async def test_limits_44k1(dut):
    await limits(dut, 44100)


@cocotb.test(skip=RTL)
async def test_limits_48k(dut):
    await limits(dut, 48000)


@cocotb.test(skip=RTL)
async def test_limits_96k(dut):
    await limits(dut, 96000)


@cocotb.test(skip=RTL)
async def test_transmitter_rates(dut):
    """The three rates of the transmitter, with the clock of the chip off by 100 ppm."""
    for rate in (44100, 48000, 96000):
        for chip_ppm in (100, -100):
            sink, sent, out, under = await speak(dut, rate, chip_ppm=chip_ppm, frames=230)
            check_speak(sent, out, under, sink.report)
            print("RESULT tx %6d Hz, chip %+d ppm: %.1f Hz (%+.0f ppm), jitter %.1f ns = %.2f UI"
                  % (rate, chip_ppm, sink.measured_hz, (sink.measured_hz / rate - 1) * 1e6, sink.jitter_ns,
                     sink.jitter_ns / sink.ui_ns), flush=True)
            assert sink.jitter_ns <= 18, "more jitter than the README says"


@cocotb.test(skip=RTL)
async def test_host_too_slow(dut):
    """The host stops: the transmitter goes on with silence that says it is not valid, and the audio comes back. The
    receiver drops whole frames, and left stays left."""
    first, second = samples(20, seed=5), samples(20, seed=6)
    board, programs = build(tx=48000, rx=False, tx_preload=first)
    async with Chip(dut, PINS) as chip:
        sink = Sink(chip.wire("uo0"), 48000, chip.report)
        listener = chip.spawn(sink.run())
        await chip.load(board, programs)
        await delay(1_500_000)
        await chip.host(lambda link: spdif.Transmitter(link).send(second))
        await delay(800_000)
        listener.cancel()
        out = frames_of(sink.judge(status=channel_status(48000)))
        chip.report.clean()
    assert [(a, b) for a, b, v in out if not v] == first + second
    assert all((a, b) == (0, 0) for a, b, v in out if v)

    sent = [(0x100000 + n, 0x200000 + n) for n in range(300)]
    board, programs = build()
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        task = chip.spawn(Source(chip.wire("ui3", 0), 48000).play(encode(sent, channel_status(48000))))
        await delay(3_000_000)

        def host(link):
            rx = spdif.Receiver(link)
            got = []
            while not task.done():
                got += rx.receive()
            got += rx.receive()
            return got, rx.stats()

        got, (lost, _) = await chip.host(host)
    assert lost > 0 and all(a - 0x100000 == b - 0x200000 for a, b in got), got[:4]
    assert [a for a, _ in got] == sorted(a for a, _ in got) and got[-1] in sent[-2:]


@cocotb.test(skip=RTL)
async def test_stop_and_start(dut):
    """Both threads are stopped and started in the middle of everything, and both come back."""
    sent = samples(500, seed=8)
    board, programs = build(tx=48000)
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        task = chip.spawn(Source(chip.wire("ui3", 0), 48000).play(encode(sent, channel_status(48000))))
        for stop_us in (700, 13, 1):
            await delay(1_000_000)
            await chip.stop(0)
            await chip.stop(2)
            await delay(stop_us * 1000)
            await chip.start(0)
            await chip.start(2)
        await delay(500_000)

        def host(link):
            rx = spdif.Receiver(link)
            rx.flush()
            return rx.receive(100)

        got = await chip.host(host)
        sink = Sink(chip.wire("uo0"), 48000, Report())
        listener = chip.spawn(sink.run())
        await delay(1_000_000)
        listener.cancel()
        sink.judge(status=channel_status(48000))
        assert not [v for v in sink.report.violations if v.rule != "S-BLOCK"], sink.report.violations[:5]
    find_run(got, sent)

    # a restart while the source is silent: no lock is left from before
    board, programs = build()
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        await Source(chip.wire("ui3", 0), 48000).play(encode(samples(100, seed=9), channel_status(48000)))
        await chip.stop(2)
        await chip.start(2)
        await delay(100_000)
        assert await chip.host(lambda link: spdif.Receiver(link).lock()) is None


DISTURBANCES = ("glitch", "burst", "stuck", "cut", "extra", "noise", "unplugged")
# These join pieces or change two places at once, and then the subframe can have even parity by chance
SPLICES = ("burst", "cut", "extra", "noise", "stuck")


def disturb(levels, at, kind, rng, rate):
    """levels has 4 entries per UI. Damages them at entry `at`."""
    if kind == "glitch":                        # a quarter of a UI, 20 to 40 ns
        levels[at] ^= 1
    elif kind == "burst":                       # some UI inverted
        n = rng.randrange(8, 160)
        levels[at:at + n] = [x ^ 1 for x in levels[at:at + n]]
    elif kind == "stuck":                       # the line holds still, up to 2 frames
        n = rng.randrange(80, 1000)
        levels[at:at + n] = [levels[at]] * n
    elif kind == "cut":                         # a piece is missing
        del levels[at:at + rng.randrange(1, 1200)]
    elif kind == "extra":                       # a piece comes twice
        n = rng.randrange(1, 1200)
        levels[at:at] = levels[at - n:at]
    elif kind == "noise":
        levels[at:at] = [x for x in [rng.randrange(2) for _ in range(rng.randrange(8, 600))] for _ in range(2)]
    else:                                       # unplugged: longer than the time-out of 500 us
        levels[at:at] = [levels[at]] * (512 * int(rng.uniform(6e-4, 9e-4) * rate))


async def recover(dut, rate, kinds, seed, space):
    """One disturbance every `space` frames. Returns the worst number of frames lost after each kind, and the frames
    that came and were never sent."""
    rng = random.Random(seed)
    lead = 48 if rate == 96000 else 0           # the search for the setting ends before the first damage
    sent = samples(lead + space * (len(kinds) + 1), seed=seed)
    levels = [x for x in encode(sent, channel_status(rate)) for _ in range(4)]
    events, moved = [], 0
    for k, kind in enumerate(kinds):
        frame = lead + space * (k + 1) - space // 2
        before = len(levels)
        disturb(levels, frame * 512 + rng.randrange(512) + moved, kind, rng, rate)
        moved += len(levels) - before
        events.append((kind, frame))
    board, programs = build()
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        task = chip.spawn(Source(chip.wire("ui3", 0), rate).play(levels, part=4))

        def host(link):
            rx = spdif.Receiver(link)
            got = []
            while not task.done():
                got += rx.receive()
            got += rx.receive()
            return got

        got = await chip.host(host)
    index = {pair: n for n, pair in enumerate(sent)}
    wrong = [pair for pair in got if pair not in index]
    for i, pair in enumerate(got):              # parity cannot see two wrong bits: only damage of this kind may do it
        if pair not in index:
            n = next((index[p] for p in got[i - 1::-1] if p in index), -1) + 1
            assert any(kind in SPLICES and f - 4 <= n < f + 8 for kind, f in events), (i, n, pair)
    came = [index[pair] for pair in got if pair in index]
    extra = sum(k == "extra" for k in kinds)    # a piece that comes twice repeats up to 3 frames
    assert sum(b <= a for a, b in zip(came, came[1:])) <= extra, "frames out of order"
    have, worst = set(came), {}
    for (kind, frame), end in zip(events, [f for _, f in events[1:]] + [len(sent) - 2]):
        missing = [n for n in range(frame - 4, end - 4) if n not in have]
        last = missing[-1] - frame + 1 if missing else 0    # frames from the disturbance until all are right
        most = 2 if kind == "unplugged" else 4              # what the README promises
        assert last <= most, "%s at frame %d: still wrong %d frames later" % (kind, frame, last)
        worst[kind] = max(worst.get(kind, 0), last)
    return worst, wrong


async def alone(dut, rate, kinds, space=24):
    worst, wrong = await recover(dut, rate, kinds, 11, space)
    print("RESULT recovery %d Hz: worst number of frames until all are right again %s; wrong frames %d"
          % (rate, worst, len(wrong)), flush=True)
    assert len(wrong) <= 2


# One disturbance at a time, every kind, and afterwards the sound is right again with no help
@cocotb.test(skip=RTL)
async def test_right_again_alone_44k1(dut):
    await alone(dut, 44100, DISTURBANCES * 3)


@cocotb.test(skip=RTL)
async def test_right_again_alone_48k(dut):
    await alone(dut, 48000, DISTURBANCES * 3)


@cocotb.test(skip=RTL)
async def test_right_again_alone_96k(dut):
    await alone(dut, 96000, DISTURBANCES * 3)


@cocotb.test(skip=not RTL)
async def test_right_again_alone_rtl_a(dut):
    await alone(dut, 48000, DISTURBANCES[:3], 16)


@cocotb.test(skip=not RTL)
async def test_right_again_alone_rtl_b(dut):
    await alone(dut, 48000, DISTURBANCES[3:6], 16)


async def heard(dut, rate, levels, part=1, ppm=0.0):
    """The source sends `levels` and the host reads all the time. Returns the frames and the chip's counts."""
    board, programs = build()
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        task = chip.spawn(Source(chip.wire("ui3", 0), rate, ppm=ppm).play(levels, part=part))

        def host(link):
            rx, got = spdif.Receiver(link), []
            while not task.done():
                got += rx.frames()
            return got + rx.frames(), rx.stats()

        return await chip.host(host)


async def glitches(dut, rate):
    """One pulse of a quarter of a UI every second frame, each time at another place of the frame. The subframe that it
    hits is dropped or read right: never a wrong sample."""
    sent = samples(520, seed=40)
    levels = [x for x in encode(sent, channel_status(rate)) for _ in range(4)]
    hits = range(8 if rate == 48000 else 60, 520 - 8, 2)
    for k, frame in enumerate(hits):
        levels[frame * 512 + k * 131 % 512] ^= 1          # 131 has no factor in common with 512
    got, stats = await heard(dut, rate, levels, part=4)
    good = set(sent)
    wrong = [(f.left, f.right) for f in got if (f.left, f.right) not in good]
    print("RESULT %d Hz, %d glitches: %d wrong frames, %d of %d frames read, bad %d"
          % (rate, len(hits), len(wrong), len(got), len(sent), stats[1]), flush=True)
    assert not wrong, wrong[:3]
    assert len(got) >= len(sent) - len(hits) - 64


@cocotb.test(skip=RTL)
async def test_one_glitch_gives_no_wrong_sample_48k(dut):
    await glitches(dut, 48000)


@cocotb.test(skip=RTL)
async def test_one_glitch_gives_no_wrong_sample_96k(dut):
    await glitches(dut, 96000)


@cocotb.test()
async def test_pulse_in_every_preamble(dut):
    """A pulse of a quarter of a UI in each place of a preamble, in each of the four turns of the thread and in all
    parts of a clock. It adds two edges, so the preamble ends up to 4 UI early, 19 clocks after the word before it at 96 kHz.
    That word is a second one, and the thread has to know it by then. Its low bits look like a preamble here, and half
    of them fit the parity of what follows: taken for a first word, it gives a wrong sample."""
    rate, lead, pulses = 96000, 60, 41 if RTL else 164
    rng = random.Random(7)

    def sample(nibble):                     # bits 12 to 15 are the low ones of the second word
        value = rng.randrange(1 << 24) & 0xFF0FFF | nibble << 12
        return value - (value >> 23 << 24)

    sent = [(sample(7), sample(5)) for _ in range(lead + 3 * pulses + 4)]
    levels = [x for x in encode(sent, channel_status(rate)) for _ in range(4)]
    places = [*range(12, 33), *range(256 + 12, 256 + 32)]           # quarters of a UI in a frame: from 3 to 8 UI
    for k in range(pulses):                 # three frames are 1875 clocks: one turn less each time. And 41 places
        levels[(lead + 3 * k) * 512 + places[k % len(places)]] ^= 1
    got, stats = await heard(dut, rate, levels, part=4, ppm=107)    # 0.2 clocks in three frames
    good = set(sent)
    wrong = [(f.left, f.right) for f in got if (f.left, f.right) not in good]
    print("RESULT %d pulses in preambles at %d Hz: %d wrong frames, %d of %d frames read, bad %d"
          % (pulses, rate, len(wrong), len(got), len(sent), stats[1]), flush=True)
    assert not wrong, (len(wrong), wrong[:3])
    assert len(got) >= len(sent) - lead - pulses


@cocotb.test(skip=RTL)
async def test_preambles_that_do_not_exist(dut):
    """Every preamble of 3 UI and three intervals of 1 to 3 UI that is not B, M or W, in left and in right
    subframes. None of these subframes is taken, and the block does not start at one of them."""
    wrong = [(a, b, c) for a in (1, 2, 3) for b in (1, 2, 3) for c in (1, 2, 3)
             if (a, b, c) not in ((1, 1, 3), (3, 1, 1), (2, 1, 2))]
    spoiled = {8 + 2 * k: "111" + "0" * a + "1" * b + "0" * c for k, (a, b, c) in enumerate(wrong)}
    sent = samples(8 + 2 * len(wrong) + 8, seed=41)
    spoil = {2 * frame + k % 2: pattern for k, (frame, pattern) in enumerate(spoiled.items())}
    got, stats = await heard(dut, 48000, encode(sent + FILL, channel_status(48000), spoil=spoil))
    came = [(f.left, f.right) for f in got if (f.left, f.right) not in FILL]
    taken = [(frame, spoiled[frame]) for frame in spoiled if sent[frame] in came]
    assert not taken, "taken with a preamble that does not exist: %s" % taken
    assert set(came) <= set(sent) and not any(f.block for f in got if (f.left, f.right) != sent[0])
    print("RESULT %d preambles that do not exist: none taken, %d of %d frames read, bad %d"
          % (len(wrong), len(came), len(sent), stats[1]), flush=True)
    assert len(came) >= len(sent) - len(wrong) - 12


@cocotb.test(skip=RTL)
async def test_pause_around_the_timeout(dut):
    """The line holds still for about the 500 us of the time-out, which is where the receiver decides between a signal
    that is gone and one that it reads with the wrong setting. The sound is back at once."""
    rate, pauses = 48000, (470, 490, 500, 505, 510, 520, 540, 580, 620)       # us
    sent = samples(30 * (len(pauses) + 1), seed=42)
    levels = encode(sent + FILL, channel_status(rate))
    for k in reversed(range(len(pauses))):
        at = 128 * 30 * (k + 1)
        levels[at:at] = [levels[at - 1]] * round(pauses[k] * 1e-6 * 128 * rate)
    got, stats = await heard(dut, rate, levels)
    came = {(f.left, f.right) for f in got}
    for k, pause in enumerate(pauses):
        missing = [n for n in range(30 * (k + 1), 30 * (k + 2)) if sent[n] not in came]
        assert len(missing) <= 2, "after a pause of %d us frames %s are missing" % (pause, missing)
    assert came <= set(sent + FILL)


@cocotb.test(skip=RTL)
async def test_status_after_a_lost_b(dut):
    """A lost frame and a lost B must not join two blocks of channel status into one."""
    sent, status = samples(620, seed=43), channel_status(48000, copy=False, category=0x22)
    levels = encode(sent, status, spoil={2 * 10: "preamble", 2 * BLOCK: "preamble"})
    board, programs = build()
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        task = chip.spawn(Source(chip.wire("ui3", 0), 48000).play(levels))
        read = await chip.host(lambda link: spdif.Receiver(link).status())
        task.cancel()
    assert read == spdif.decode_status(status), read


@cocotb.test()
async def test_both_at_96(dut):
    """Transmitter and receiver at 96 kHz at once, joined by a wire, and the host away while they work."""
    sent = samples(30, seed=4)
    board, programs = build(tx=96000)
    async with Chip(dut, {"uo0": 0, "ui3": 0}) as chip:
        await chip.load(board, programs)
        await delay(700_000)                    # the receiver finds the silence of the transmitter
        await chip.stop(0)
        await chip.host(lambda link: (spdif.Receiver(link).flush(), spdif.Transmitter(link).send(sent)))
        await chip.start(0)
        await chip.write(0, isa.sys_address("ERR2"), 0xFFFF)    # the stop itself cut a word
        await delay(600_000)

        def host(link):
            rx = spdif.Receiver(link)
            return (rx.frames(32), link.read(0, isa.sys_address("ERR"), 2),
                    link.read_word(0, isa.data_address(2, spdif.RX_BAD)))

        got, errors, bad = await chip.host(host)
    # the ring holds the first 32 frames after the transmitter started again: its audio, then silence
    came = [(f.left, f.right) for f in got]
    first = came.index(sent[-1]) + 1 - len(sent)
    print("RESULT both at 96 kHz: %d frames of audio from frame %d, then silence marked not valid, ERR %s, bad %d"
          % (len(sent) - max(0, -first), max(0, -first), errors, bad), flush=True)
    audio = came[:came.index((0, 0))]
    assert len(audio) >= len(sent) - 2 and audio == sent[-len(audio):], (len(audio), audio[:2])
    assert errors == [0, 0] and all(f.valid == (pair != (0, 0)) for f, pair in zip(got, came))


@cocotb.test(skip=RTL)
async def test_wrong_constant(dut):
    """The tests notice a wrong constant: a block of 190 frames, and a receiver that gives a setting too little time."""
    sink, sent, out, under = await speak(dut, 48000, frames=230, defines={"FRAMES": 190})
    rules = {v.rule for v in sink.report.violations}       # the channel status is then out of step too
    assert "S-BLOCK" in rules and rules <= {"S-BLOCK", "S-STAT"}, rules
    sent, got, stats, _ = await listen(dut, 96000, frames=150, rx_defines={"TIMEOUT": 300})
    try:
        check_listen(sent, got, stats, 96000)
    except AssertionError:
        pass
    else:
        raise AssertionError("TIMEOUT = 300 was not noticed")


@cocotb.test(skip=RTL)
async def test_neighbours(dut):
    """Two busy threads next to both programs: not one edge moves, and the same frames arrive."""
    runs = []
    for noisy in (False, True):
        sent = samples(200, seed=12)
        board, programs = build(tx=96000, noisy=noisy, tx_preload=sent[:32])
        async with Chip(dut, PINS) as chip:
            sink = Sink(chip.wire("uo0"), 96000, chip.report)
            listener = chip.spawn(sink.run())
            await chip.load(board, programs)
            await delay(800_000)
            listener.cancel()
        t0 = sink.edges[0][0]
        edges = [(round(t - t0), level) for t, level in sink.edges[:3000]]
        _, got, stats, _ = await listen(dut, 96000, frames=150, noisy=noisy)
        runs.append((edges, [(f.left, f.right) for f in got], stats[0]))
    assert len(runs[0][0]) == 3000 and runs[0][0] == runs[1][0], "an edge moved"
    assert runs[0][1] and runs[0][1][-50:] == runs[1][1][-50:] and runs[1][2] == 0


@cocotb.test(skip=RTL)
async def test_model(dut):
    """The model of the receiver finds each rule that is broken on purpose, and nothing in a good stream."""
    sent, status = samples(200, seed=13), channel_status(48000)
    # what is spoiled in the stream, in the source or in the limits; the rule it is for; what follows from it
    cases = [({}, {}, {}, None, set()),
             ({7: "parity"}, {}, {}, "S-PAR", {"S-POL"}),
             ({7: "preamble"}, {}, {}, "S-PRE", {"S-ORDER", "S-BLOCK", "S-STAT"}),
             ({8: "order"}, {}, {}, "S-ORDER", set()),
             ({20: "block"}, {}, {}, "S-BLOCK", {"S-STAT"}),
             ({20: "status"}, {}, {}, "S-STAT", {"S-PAR", "S-POL"}),
             ({9: "code"}, {}, {}, "S-CODE", {"S-PRE", "S-UI", "S-ORDER", "S-BLOCK", "S-STAT", "S-POL"}),
             ({}, {"ppm": 2000}, {}, "S-RATE", set()),
             ({}, {"jitter_ui": 0.2}, {"jitter_ui": 0.1}, "S-JIT", set()),
             ("glitch", {}, {}, "S-UI", {"S-PRE", "S-CODE", "S-ORDER", "S-BLOCK", "S-STAT", "S-POL", "S-JIT"}),
             ({7: "parity"}, {}, {}, "S-POL", {"S-PAR"}),
             ({0: "no block", 2 * BLOCK: "no block"}, {}, {}, "S-BLOCK", {"S-STAT"})]
    for spoil, source, limits, rule, follows in cases:
        async with Chip(dut, PINS) as chip:
            report = Report()
            sink = Sink(chip.wire("ui3"), 48000, report, **limits)
            listener = chip.spawn(sink.run())
            wire = chip.wire("ui3", 0)
            wire.drive(0)                       # so that the first preamble starts with an edge
            await delay(5_000)
            if spoil == "glitch":               # 40 ns, a quarter of a UI
                levels, part = [x for x in encode(sent[:64], status) for _ in range(4)], 4
                levels[30 * 512 + 2] ^= 1
            else:
                blocks = not spoil and not source or "no block" in (spoil or {}).values()
                levels, part = encode(sent if blocks else sent[:64], status, spoil=spoil), 1
            await Source(wire, 48000, **source).play(levels, part=part)
            listener.cancel()
            sink.judge(status=status)
        rules = {v.rule for v in report.violations}
        assert rules <= follows | {rule} and (rule is None or rule in rules), (spoil, source, rule, rules)


@cocotb.test(skip=RTL)
async def test_driver(dut):
    """The rest of the host side: channel status, the bits V and U, the count of silent frames, refused arguments."""
    status = channel_status(44100, copy=False, category=0x22)
    board, programs = build(tx=44100)
    async with Chip(dut, PINS) as chip:
        sink = Sink(chip.wire("uo0"), 44100, chip.report)
        listener = chip.spawn(sink.run())
        await chip.load(board, programs)
        task = chip.spawn(Source(chip.wire("ui3", 0), 44100).play(encode(samples(500, seed=20), status)))

        def host(link):
            tx, rx = spdif.Transmitter(link), spdif.Receiver(link)
            tx.send([(1, -1)] * 4, valid=False, user=1)
            return rx.status(), tx.underruns()

        read, silent = await chip.host(host)
        listener.cancel()
        out = sink.judge()
        chip.report.clean()
    assert read == spdif.decode_status(status) and (read.rate, read.copy, read.pcm, read.category) == (
        44100, False, True, 0x22), read
    assert [(s[1], s[2], s[3]) for s in out if s[3]] == [(1, 1, 1), (0xFFFFFF, 1, 1)] * 4 and silent > 0
    assert spdif.channel_status(96000)[:5] == channel_status(96000)[:5]
    for call, options in ((spdif.add_transmitter, {"rate": 192000}), (spdif.add_transmitter, {"pin": "ui3"}),
                          (spdif.add_transmitter, {"status": bytes(3)}), (spdif.add_receiver, {"pin": "uo0"}),
                          (spdif.add_receiver, {"threads": (2,), "unit": 0}), (spdif.add_transmitter,
                          {"tx_preload": [(0, 0)] * 33})):
        try:
            call(Board(), **options)
        except ValueError:
            pass
        else:
            raise AssertionError("not refused: %s" % options)


@cocotb.test(skip=RTL)
async def test_source_changes(dut):
    """The source changes its rate while it stays plugged in, as a player does between two discs."""
    rates = (48000, 96000, 32000, 44100, 96000, 48000)
    board, programs = build()
    async with Chip(dut, PINS) as chip:
        await chip.load(board, programs)
        wire = chip.wire("ui3", 0)

        async def play():
            for k, rate in enumerate(rates):
                await Source(wire, rate).play(encode(samples(100, seed=30 + k), channel_status(rate)))

        task = chip.spawn(play())

        def host(link):
            rx, got = spdif.Receiver(link), []
            while not task.done():
                got += rx.receive()
            return got + rx.receive()

        got = await chip.host(host)
    late = []
    for k, rate in enumerate(rates):
        sent = samples(100, seed=30 + k)[4:]                # samples() starts every list with the same four
        came = [sent.index(p) + 4 for p in got if p in sent]
        assert came and came == list(range(came[0], came[-1] + 1)) and came[-1] >= 98, (rate, came[:3], came[-3:])
        late.append(came[0] / rate * 1000)
    print("RESULT source changes %s: sound after %s ms" % (rates, [round(t, 2) for t in late]), flush=True)
    assert max(late) <= 2.1, late
