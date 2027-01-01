"""A second thread takes over in the middle of a byte. uo4 is the TX of a UART whose words two threads run.

STANDBY_STEP   halt in every STEP-th clock of a slot (default 211, a prime; 1: every clock)
STANDBY_PART   i/n: only part i of n of those clocks, to run n processes
STANDBY_BIT    clocks of a bit (default 520 in the model, 128 on the RTL), a multiple of 4
STANDBY_SEED   seed of the bytes (default 1)"""
import os

import cocotb

from bench import Chip
from quartet import isa
from quartet.asm import assemble

from standby import FILL, HEAD, MODEL, RING, RUN, SLOT_BITS, Stream, source

STEP = int(os.getenv("STANDBY_STEP", "211"))
PART, PARTS = map(int, os.getenv("STANDBY_PART", "0/1").split("/"))
BIT = int(os.getenv("STANDBY_BIT", "520" if MODEL else "128"))
SEED = int(os.getenv("STANDBY_SEED", "1"))
JOIN = "        at r3\n        waitt r0\n        waitt r0"
SECOND = {"late": (JOIN, "        addi r3, 1\n" + JOIN), "constant": ("li r0, BIT", "li r0, BIT + 4")}
TRIAL = 4                                               # slots of one trial
LATE_IN_SLOT = 600 if BIT > 200 else 900                # when the halted thread is started again


def offsets():
    return list(range(0, SLOT_BITS * BIT, STEP))[PART::PARTS]


async def sweep(dut, halts, second=None, halt=True, update=False):
    """Trial k: thread 0 is halted in clock halts[k] of a slot and started again two slots later; it joins by itself.
    update=True: first, while thread 0 sends, thread 1 is stopped, gets uart_tx_v2.s and is started."""
    async with Chip(dut, {}) as chip:
        stream = Stream(chip, second, BIT, SEED)
        await stream.load()
        clock, slot = stream.clock, stream.slot
        print("seed %d, BIT %d, %d trials" % (SEED, BIT, len(halts)), flush=True)
        await clock.sleep(stream.at(1, 100))
        await stream.put(FILL)
        if update:
            await chip.write(0, RUN, 1)
            new = chip.board.copy()
            new.drop_thread(1)
            new.thread(1, assemble(source("uart_tx_v2.s"), "uart_tx_v2.s", {"BIT": BIT}))
            await chip.load(new)
            await stream.put(FILL)
        await clock.calibrate(1, 3)
        base = (clock.now() - stream.start) // slot + 5
        await clock.sleep(stream.at(base - 3, 200))
        await stream.put(FILL)
        seen = []
        for k, offset in enumerate(halts):
            j = base + TRIAL * k
            if halt:
                seen.append(await clock.run(2, stream.at(j, offset)) - stream.at(j))
            else:                                       # the same writes at the same times, and nobody stops
                await clock.sleep(stream.at(j, offset) - clock.lead)
                await chip.write(0, RUN, 3)
            await clock.sleep(stream.at(j + 1, 200))
            await stream.put(FILL)
            await clock.sleep(stream.at(j + 2, LATE_IN_SLOT))
            await chip.write(0, RUN, 3)
        end, sent = base + TRIAL * len(halts), len(stream.data)
        await clock.sleep(stream.at(sent + 2))
        old = [stream.edges_of(j) == stream.expected(j, stream.data[j]) for j in range(sent)]
        new = [update and stream.edges_of(j) == stream.expected(j, stream.data[j], True) for j in range(sent)]
        failed, switched = [], []
        for k, offset in enumerate(halts):
            j = base + TRIAL * k
            if not update:
                good = all(old[j:j + TRIAL])
            else:               # the slot of the halt is one format or the other, two are new, the fourth is old
                good = (old[j] or new[j]) and new[j + 1] and new[j + 2] and old[j + 3]
                if bin(stream.data[j]).count("1") % 2 == 0:     # else the two formats are the same
                    switched.append((offset, new[j]))
            if not good:
                failed.append(offset)
        outside = [j for j in range(sent) if not (base <= j < end) and not old[j]]
        errors = await chip.read(0, isa.sys_address("ERR"))
        if second is None:
            assert errors == 0, "ERR %04x" % errors
        return dict(failed=failed, outside=outside, trailing=stream.edges_of(sent, 2), seen=seen, sent=sent,
                    bytes_ok=[f.data for f in stream.frames] == stream.data, switched=switched,
                    framing=sum(not f.framing_ok for f in stream.frames), edges=stream.exact())


def passed(result):
    return not (result["failed"] or result["outside"] or result["trailing"]) and result["bytes_ok"]


@cocotb.test()
async def every_clock(dut):
    """Thread 0 halted in every STEP-th clock of a slot. Then the same run without a halt: the same edges."""
    halts = offsets()
    with_halts = await sweep(dut, halts)
    assert with_halts["seen"] == halts, "not halted in the clock that was meant"
    without = await sweep(dut, halts, halt=False)
    # The clock of the simulated RTL is rounded edge by edge: 1 ps there is the same edge of the clock.
    same = (len(with_halts["edges"]) == len(without["edges"]) and
            all(v == w and abs(a - b) <= (0 if MODEL else 1)
                for (a, v), (b, w) in zip(with_halts["edges"], without["edges"])))
    print("UART: halted in %d clocks of a slot of %d, failed %d; %d bytes, received in order: %s; %d edges, at the "
          "same picosecond as without a halt: %s" % (len(halts), SLOT_BITS * BIT, len(with_halts["failed"]),
                                                   with_halts["sent"], with_halts["bytes_ok"],
                                                   len(without["edges"]), same), flush=True)
    assert passed(with_halts) and passed(without) and same, with_halts["failed"][:20]


@cocotb.test()
async def update(dut):
    """Thread 1 gets the new version while thread 0 sends, and takes over where thread 0 is halted."""
    # The version is chosen a few clocks into the slot, and only a byte with an even number of ones shows which.
    halts = sorted(set(offsets()) | set(range(0, 96, 4))) if PART == 0 else offsets()
    result = await sweep(dut, halts, update=True)
    assert result["seen"] == halts
    new = [o for o, is_new in result["switched"] if is_new]
    old = [o for o, is_new in result["switched"] if not is_new]
    print("update: halted in %d clocks, failed %d; %d bytes, received in order: %s; the frame of the halted slot is "
          "8E1 if the halt is at offset %s or before, 8N2 from %s"
          % (len(halts), len(result["failed"]), result["sent"], result["bytes_ok"], max(new, default=None),
             min(old, default=None)), flush=True)
    assert not result["failed"] and not result["outside"] and not result["trailing"], result["failed"][:20]
    assert result["bytes_ok"] and result["framing"], "an 8N1 receiver has to see parity bits of 0"
    assert old and (new or PART) and (not new or max(new) < min(old)), "one change of format, in one place"


@cocotb.test()
@cocotb.parametrize(error=["late", "constant"])
async def wrong_second(dut, error):
    """Errors on purpose in thread 1: one clock late, and a bit of 4 clocks more. The test has to notice."""
    halts = offsets()[::max(1, len(offsets()) // 6)][:6]
    result = await sweep(dut, halts, second=source("uart_tx.s", SECOND[error]))
    print("error on purpose, second thread %s: %d of %d halting clocks failed"
          % (error, len(result["failed"]), len(halts)), flush=True)
    assert result["failed"], "the error was not noticed"


async def race(dut, second=None, phase=0, shifts=range(-12, 40)):
    """The host gives one byte about clock S + d, around the clock in which the threads read HEAD; then thread 0 is
    halted in the middle of the slot. The byte has to go out once and whole. Returns the d that failed and the clocks,
    from the start of the slot, in which the memory was first seen to have the new count."""
    async with Chip(dut, {}) as chip:
        stream = Stream(chip, second, BIT, SEED, phase)
        await stream.load(ring=2)
        clock = stream.clock
        await clock.sleep(stream.at(3, 100))
        await clock.calibrate(1, 3)
        base = (clock.now() - stream.start) // stream.slot + 4
        failed, landed = [], []
        for k, d in enumerate(shifts):
            j = base + 5 * k
            await clock.sleep(stream.at(j - 2, 200))
            byte, index = stream.random.randrange(256), len(stream.data)
            await chip.write(0, RING + index % 32, 0x600 | byte << 1)
            stream.data.append(byte)
            await clock.sleep(stream.at(j, d) - clock.lead)
            watch = chip.spawn(clock._change("c0.data%d" % HEAD, index + 1)) if MODEL else None
            await chip.write(0, HEAD, index + 1)
            if watch:
                landed.append(await watch - stream.at(j))
            await clock.run(2, stream.at(j, 3 * BIT))
            await clock.sleep(stream.at(j + 2, LATE_IN_SLOT))
            await chip.write(0, RUN, 3)
            await clock.sleep(stream.at(j + 2, LATE_IN_SLOT + 700))
            here = [stream.edges_of(j), stream.edges_of(j + 1)]
            if here not in ([stream.expected(j, byte), []], [[], stream.expected(j + 1, byte)]):
                failed.append(d)
        return failed, landed


@cocotb.test()
async def host_race(dut):
    """Both threads decide the same, whenever the host writes. Then two errors on purpose: a second thread that reads
    HEAD one instruction later, and a first slot that is not on a multiple of 4."""
    failed, landed = await race(dut)
    seen = ("; seen in the memory in %d different clocks, from S%+d to S%+d"
            % (len(set(landed)), min(landed), max(landed))) if landed else ""
    print("host race: HEAD written at 52 clocks%s; failed %d" % (seen, len(failed)), flush=True)
    assert not failed, failed
    later = source("uart_tx.s", ("        ld r1, [r2+HEAD]", "        nop\n        ld r1, [r2+HEAD]"))
    failed_later, _ = await race(dut, later)
    failed_phase, _ = await race(dut, phase=1)
    print("error on purpose, second thread reads one instruction later: %d of 52 failed; first slot at 4n+1: %d of 52 "
          "failed" % (len(failed_later), len(failed_phase)), flush=True)
    assert failed_later and failed_phase, "the race does not see what it has to"


from left import *          # noqa: E402, F401, F403   what a stopped thread leaves, and who can have no second one
from sensor import *        # noqa: E402, F401, F403   the I2C sensor
