"""Random sessions of the two sides of PS/2. PLAN.md has the requirements (P1 to P6, H1 to H16, K1 to K15).

    QUARTET_RANDOM=7:20 .venv/bin/python -B verif/bench/run.py verif/random/ps2         # ROLE=host or ROLE=keyboard for one side"""
import os
from pathlib import Path
import sys

import cocotb

from bench import Chip
from common import Timebase, delay
from devices.ps2.device import Ps2Host
from quartet.asm import assemble
from quartet.board import Board

sys.path.append(str(Path(__file__).resolve().parents[1]))
from planted import clear_memory, driver, sessions     # noqa: E402
from host_role import HostRole, known    # noqa: E402
from keyboard_outside import Frame, Keyboard, Take, odd     # noqa: E402
from keyboard_role import KeyboardRole, known as known_keyboard     # noqa: E402

PLANTS = {
    "parity_taken": ("keyboard.s", "        cmpi r1, 1              ; odd parity\n        bnz bad\n", ""),
    "sent_too_early": ("keyboard.s", "        cmpi r2, 2\n", "        cmpi r2, 3\n"),
    "parity_not_told": ("ps2.py", "word >> 14 & 1 == odd_parity(data) and bool(word >> 15)\n            self.pending", "bool(word >> 15)\n            self.pending"),
}
ps2 = driver("ps2", PLANTS)
RTL = os.getenv("CHIP") == "rtl"
ROLES = {"host": HostRole, "keyboard": KeyboardRole}

SETTINGS = sessions.Group("ps2.set", {"role": ["host", "keyboard"], "hz": [12_000_000, 24_000_000, 60_000_000], "neighbours": [True, False],
                                      "reading": [True, False], "rise": {"fast": (0, 200), "1.5 us": (201, 1_500)}},
                          crosses=[("role", "hz"), ("role", "neighbours"), ("role", "reading"), ("role", "rise")])


async def session(dut, s):
    role = os.getenv("ROLE") or s.choice(list(ROLES))
    clusters = 1 if RTL else s.choice((1, 2))
    cluster, thread, group = s.rng.randrange(clusters), s.rng.randrange(4), s.rng.randrange(4)
    hz = s.choice((12_000_000, 12_000_000, 24_000_000, 60_000_000))     # a slow chip makes a fast simulation: a frame is 1 ms
    pins = s.rng.sample([f"uio{i}" for i in range(8)], 2)
    neighbours, reading, rise = s.chance(0.5), s.chance(0.5), s.choice((0, s.rng.randint(0, 1_500), 1_500))
    board = Board(clusters)
    # The program makes the high part 52 clocks longer than its times, and the low one 20. The pull-up moves the middle
    scale, times, more = s.choice((0.8, 1, min(49.6 - 52e6 / hz, 49.6 - rise / 1000 - 20e6 / hz) / 40)), None, []
    if role == "keyboard":                      # its clock at the two limits of 30 and 50 us, and in the middle
        times = {word: ps2.KEYBOARD_US[word] * scale for word in (ps2.KB_SETUP, ps2.LOW, ps2.LOOK, ps2.HIGH, ps2.SAMPLE, ps2.REST)}
        more = [scale]
    program = ps2.add(board, cluster=cluster, threads=(thread,), group=group, pins=pins, role=role, hz=hz, times=times)
    if neighbours:
        sessions.busy_neighbours(board, assemble, [t for t in range(4) if t != thread], cluster, (group + 1) % 4)
    s.note(f"{role}, cluster {cluster} thread {thread}, {pins}, {hz} Hz, neighbours {neighbours}, reading {reading}, rise {rise} ns")
    s.cover(SETTINGS, role=role, hz=hz, neighbours=neighbours, reading=reading, rise=rise)
    async with Chip(dut, {pins[0]: 0, pins[1]: 1}, hz=hz, clusters=clusters, ppm=s.choice((-100, 0, 100)), host_hz=hz / s.choice((8, 8, 30))) as chip:
        for name in pins:
            chip.pull(name, 1, rise)
        chip.spawn(s.watch(chip))
        await clear_memory(chip, clusters)
        await chip.load(board, {(cluster, thread): program})
        if reading:
            chip.spawn(sessions.host_reads(chip, s, cluster))
        side = ROLES[role](s, ps2, chip, pins, (cluster, thread), rise, *more)
        await side.start()
        await side.run(6 if RTL else 25)


@cocotb.test()
async def random_sessions(dut):
    await sessions.run(dut, "ps2", session, limit_ms=4_000)
    print(f"known faults seen: {dict(known + known_keyboard)}", flush=True)


# ---- faults that were found, each as the smallest case. FOUND=1 runs them, and they fail until somebody corrects it -------
async def smallest(dut, role, body, **options):
    board = Board()
    program = ps2.add(board, role=role)
    async with Chip(dut, {"uio0": 0, "uio1": 1}, **options) as chip:
        await chip.load(board, {0: program})
        await delay(1_000)
        await body(chip, chip.wire("uio0", 0), chip.wire("uio1", 0))


@cocotb.test()
async def early_answer(dut):
    """The first answer of the keyboard to ED stops half way. The driver sends ED again, and takes the first answer, which now comes whole,
    for the one to the second ED. Then the second one counts for the value, and the third one is given as the code of a key."""
    async def body(chip, data, clk):
        keyboard = Keyboard(data, clk, Timebase(), 40_000, 40_000, 20_000, 55_000, 6_000, 100_000)
        ack = Frame(0xFA, kind="reply")
        keyboard.takes += [Take([ack._replace(stall=(5, "high", 1_000_000))]), Take([ack]), Take([ack])]
        chip.spawn(keyboard.run())
        host = await chip.host(ps2.Ps2Host)

        def leds(link):
            host.link = link
            host.set_leds(caps=True)
        await chip.host(leds)
        await delay(5_000_000)

        def receive(link):
            host.link = link
            return host.receive()
        got = await chip.host(receive)
        assert not got, f"no key was pressed, and the driver gives {got}. The keyboard has received {keyboard.received}"
    await smallest(dut, "host", body, host_hz=500_000)         # a slow link: 0.1 ms for each word, as through USB


@cocotb.test()
async def late_give_up(dut):
    """The computer sends F4 and takes the clock 15 us after the tenth one, before the keyboard has acknowledged. CH, "Host-to-Device": the
    device gives up the byte. Ours answers FA."""
    async def body(chip, data, clk):
        clk.open_drain(0)
        await delay(100_000)
        data.open_drain(0)
        await delay(5_000)
        clk.release()
        for bit in [0xF4 >> i & 1 for i in range(8)] + [odd(0xF4), 1]:
            await clk.falling()
            await delay(5_000)
            data.open_drain(bit)
            await clk.rising()
        await delay(15_000)
        clk.open_drain(0)
        data.release()
        await delay(150_000)
        clk.release()
        await delay(1_000)
        assert not await clk.wait_level(0, 20e6), "the keyboard answers a byte that it did not get"
    await smallest(dut, "keyboard", body)


@cocotb.test()
async def run_again(dut):
    """RUN 0 and 1 of the host program, with the bus idle. Nobody has asked for anything, so nothing may go to the keyboard."""
    async def body(chip, data, clk):
        keyboard = Keyboard(data, clk, Timebase(), 40_000, 40_000, 20_000, 55_000, 6_000, 100_000)
        chip.spawn(keyboard.run())
        host = await chip.host(ps2.Ps2Host)

        def call(link, name, *args):
            host.link = link
            return getattr(host, name)(*args)
        await chip.host(call, "send", 0xF4)
        await delay(3_000_000)
        keyboard.queue += [Frame(0x1C), Frame(0x32)]
        await delay(5_000_000)
        before = await chip.host(call, "receive")
        await chip.stop(0)
        await chip.start(0)
        await delay(5_000_000)
        keyboard.queue.append(Frame(0x21))
        await delay(3_000_000)
        assert len(before) == 3, before
        try:
            after = [tuple(code) for code in await chip.host(call, "receive")]
        except TypeError as error:                              # the numbers of the ring do not fit any more
            after = repr(error)
        text = f"the keyboard has received {keyboard.received}, and receive() gives {after}"
        assert keyboard.received == [(0xF4, True)] and after == [(0x21, True)], text
    await smallest(dut, "host", body)


@cocotb.test()
async def run_again_keyboard(dut):
    """RUN 0 and 1 of the keyboard program, with the bus idle. Nothing already sent may go again, and the next command stays."""
    async def body(chip, data, clk):
        host = Ps2Host(data, clk)
        host.idle()
        keyboard = await chip.host(ps2.Ps2Keyboard)

        def call(link, name, *args):
            keyboard.link = link
            return getattr(keyboard, name)(*args)
        first = chip.spawn(host.receive())
        await chip.host(call, "type", [0x1C])
        assert (await first).data == 0x1C
        assert await host.send(0xF4) and (await host.receive()).data == 0xFA
        assert await chip.host(call, "commands") == [ps2.Code(0xF4, True)]
        await chip.stop(0)
        await chip.start(0)
        assert not await clk.wait_level(0, 5_000_000), "the keyboard sent an old key again"
        nxt = chip.spawn(host.receive())
        await chip.host(call, "type", [0x21])
        assert (await nxt).data == 0x21
        assert await host.send(0xEE) and (await host.receive()).data == 0xEE
        got = await chip.host(call, "commands")
        assert got == [ps2.Code(0xEE, True)], f"commands() gives {got}"
    await smallest(dut, "keyboard", body)
