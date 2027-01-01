"""One chip as a whole board: every protocol of board.py with its own device, all at the same time.

All of them take some minutes in one process on the model. COCOTB_TEST_FILTER=<name> runs one, so they can run side by side."""
import json
import os
from pathlib import Path

import cocotb
from cocotb.triggers import Timer
from bench import Chip
from common import delay
from model import ps
from quartet import isa
from quartet.asm import assemble_file
from quartet.board import BoardError
from quartet.link import write_frame

import board as desk_of
from board import SLOT, STAY
from edges import differences
from ends import ENDS, US, WIRES, now, until

MODEL = os.environ.get("CHIP", "model") == "model"
MODEL_ONLY = dict(skip=not MODEL)
MS = 1e6
HOST_HZ = 8_000_000 if MODEL else 10_000_000
GRID = 50_000                       # ps: three clocks of the chip. Two runs that start on it see the same clock edges
# The pins of who stays, outputs and inputs
PINS = {"usb": ("uio0", "uio1", "uo5"), "i2c": ("uio2", "uio3"), "can": ("ui4", "uio7"), "ps2": ("uio4", "uio5"), "lin": ("uio6",)}
ALL = (*STAY, "uart")


class Edges:
    """Every change of a wire, in picoseconds since the start of the chip."""

    def __init__(self, chip):
        self.chip, self.seen = chip, {pin: [] for pin in WIRES}
        for pin in WIRES:
            chip.spawn(self._listen(pin))

    async def _listen(self, pin):
        wire, seen, start = self.chip.wire(pin), self.seen[pin], self.chip.start_ps
        while True:
            await wire.change()
            seen.append((ps() - start, wire.read()))

    def between(self, name, begin, end):
        return {pin: [edge for edge in self.seen[pin] if begin <= edge[0] < end] for pin in PINS[name]}


class Desk:
    """A chip with its protocols, loaded in the order of `steps`, and the other end of every wire."""
    origin = None                               # ps: start of the first chip of this process

    def __init__(self, dut, steps=(ALL,), full=MODEL, ppm=0, ends_ppm=0, more=()):
        """full: USB with its real reset and frames. more: protocols that come later."""
        self.dut, self.steps, self.full, self.ppm, self.ends_ppm = dut, steps, full, ppm, ends_ppm
        self.names = [name for step in steps for name in step]
        self.more, self.loads = more, []        # loads: when the slot changed, in ps

    async def __aenter__(self):
        await Timer(1, "ps")
        Desk.origin = Desk.origin or ps()
        await Timer(GRID - (ps() - Desk.origin) % GRID, "ps")
        self.chip = Chip(self.dut, {pin: i for i, pin in enumerate(WIRES)}, clusters=2, host_hz=HOST_HZ, ppm=self.ppm)
        names = dict.fromkeys((*self.names, *self.more))
        for name in names:
            for pin, (level, rise) in ENDS[name].PULLS.items():
                self.chip.pull(pin, level, rise)
        await self.chip.__aenter__()
        self.ends = {name: ENDS[name](self, self.ends_ppm) for name in names}
        self.edges = Edges(self.chip)
        self.now, self.drivers = desk_of.build(self.steps[0]), {}
        await self.chip.host(self.now.board.plan().apply)
        await self.attach(self.steps[0])
        for step in self.steps[1:]:
            for name in step:
                await self.load(desk_of.add(self.now, name))
                await self.attach([name])
        for name in self.names:
            await self.ends[name].start()
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)
        for pin in WIRES:                       # the next run finds every wire at rest
            for device in range(4):
                self.chip.wire(pin, device).release()
        await delay(5 * US)

    async def attach(self, names):
        for name in names:
            self.drivers[name] = await self.chip.host(lambda link: self.now.driver(name, link))

    async def load(self, new, pieces=None):
        """What the host does to change a protocol. pieces: the longest write, in words."""
        plan = new.board.plan(previous=self.now.board)
        await self.chip.host(plan.apply, pieces)
        self.now = new
        return plan

    async def change(self, name, pieces=None):
        """Another protocol in the slot."""
        begin = ps() - self.chip.start_ps
        plan = await self.load(desk_of.add(self.now, name), pieces)
        assert plan.replaced == [(desk_of.SLOT_CLUSTER, desk_of.SLOT_THREAD)], plan.replaced
        self.loads.append((begin, ps() - self.chip.start_ps))
        await self.attach([name])
        if name == "eth":
            await self.ends[name].start()
        return plan

    async def together(self, kind, end, names=None):
        """The same conversation of everybody, until `end`. An error of one stops the test."""
        tasks = [self.chip.spawn(getattr(self.ends[name], kind)(end)) for name in names or self.names]
        for task in tasks:
            await task

    async def finish(self, guilty=()):
        """Nobody has broken a rule, and the chip has no error flag. guilty: threads (cluster, thread) that do have one."""
        for name, end in self.ends.items():
            if name in self.drivers and name != "usb":
                await end.finish()
        if "usb" in self.ends:
            await self.ends["usb"].finish()
        for cluster in range(2):
            err, err2 = await self.chip.read(cluster, isa.sys_address("ERR"), 2)
            for thread in range(4):
                assert bool(err >> 4 * thread & 15) == ((cluster, thread) in guilty), f"cluster {cluster}: ERR {err:04x}"
            assert not err2, f"cluster {cluster}: ERR2 {err2:02x}"
        for end in self.ends.values():
            end.check()


# ---------------------------------------------------------------------------------------------------------------------
# a. Every conversation is right, alone and together
# ---------------------------------------------------------------------------------------------------------------------
@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(name=(*STAY, *SLOT))
async def alone(dut, name):
    async with Desk(dut, [(name,)]) as desk:
        await desk.together("talk", now() + 12 * MS)
        await desk.finish()
        print(f"{name} alone: {desk.ends[name].done} exchanges", flush=True)


async def slot(desk, leave, back, end, pieces=None):
    """The UART talks, leaves its place to the Ethernet port, and comes back."""
    uart, eth = desk.ends["uart"], desk.ends["eth"]
    await uart.talk(leave)
    await desk.change("eth", pieces)
    await eth.talk(max(back, now() + MS))       # the last message of the UART and the load may take most of the time
    eth.leave()
    await desk.change("uart", pieces)
    await uart.talk(end)


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize((("leave", "pieces", "ppm", "ends_ppm"), [(3.0, None, 0, 0), (4.3, 16, 100, -100), (5.7, 16, -100, 100)]))
async def together(dut, leave, pieces, ppm, ends_ppm):
    """Everybody talks with the host in between, and the UART becomes an Ethernet port and a UART again."""
    async with Desk(dut, ppm=ppm, ends_ppm=ends_ppm, more=["eth"]) as desk:
        begin = now()
        end = begin + 16 * MS
        others = desk.chip.spawn(desk.together("talk", end, STAY))
        await slot(desk, begin + leave * MS, begin + (leave + 4) * MS, end, pieces)
        await others
        await desk.finish()
        print("exchanges: " + ", ".join(f"{name} {one.done}" for name, one in desk.ends.items()) + "; loads of the slot: "
              + ", ".join(f"{a / 1e9:.2f} to {b / 1e9:.2f} ms" for a, b in desk.loads), flush=True)


# ---------------------------------------------------------------------------------------------------------------------
# b. The neighbours do not notice
# ---------------------------------------------------------------------------------------------------------------------
WINDOW = 8 * MS if MODEL else 4.6 * MS
ORDERS = {"at_once": [ALL], "one_by_one": [(name,) for name in ALL],
          "slot_first": [("uart",), ("lin", "ps2"), ("can",), ("i2c",), ("usb",)]}
# us from the start of the conversation to the end of the UART, and the longest write of the load in words
PHASES = {"at_once": ((0, None), (333.337, 16)), "one_by_one": ((871.003, 32), (57.01, 64)),
          "slot_first": ((1410.019, None), (612.345, 16))}


async def busy_host(desk, end):
    """The host reads and writes all the time, without touching what goes out on a wire."""
    registers = isa.data_address(3, desk_of.i2c.REGISTERS)
    known = (registers, isa.data_address(0))            # 128 words of each cluster that the load has written: I2C, CAN

    def work(link, count):
        link.read(count & 1, known[count & 1] + (count * 8 & 0x7F), 8)
        link.write(0, registers + 100, count)           # a register that nobody asks for
    count = 0
    while now() < end:
        count += 1
        await desk.chip.host(work, count)


async def quiet_run(dut, during=None, steps=(ALL,), more=(), guilty=(), victim=None):
    """One run of the conversation that needs nothing from the host. during(desk, begin) happens at the same time.

    victim: a protocol whose conversation may fail, in the negative controls.
    Returns its edges by protocol, since the start of the chip, and the desk."""
    async with Desk(dut, steps, more=more) as desk:
        if victim:
            desk.ends[victim].victim = True
        await desk.ends["uart"].exchange()
        for name in STAY:
            await desk.ends[name].prepare()
        begin = now()
        if during:
            work = desk.chip.spawn(during(desk, begin))
        await desk.together("quiet", begin + WINDOW, STAY)
        if during:
            await work
        first, last = (round(t * 1000) - desk.chip.start_ps for t in (begin, begin + WINDOW))
        edges = {name: desk.edges.between(name, first, last) for name in STAY}
        if not victim:
            await desk.finish(guilty)
        return (first, edges), desk


def replacement(phase, pieces=None):
    """What happens in the run that is compared: a busy host, and UART, Ethernet, UART."""
    async def during(desk, begin):
        host = desk.chip.spawn(busy_host(desk, begin + WINDOW))
        uart, eth = desk.ends["uart"], desk.ends["eth"]
        await until(begin + phase * US)
        await uart.ask()
        for name, end in (("eth", eth), ("uart", uart)):
            await desk.change(name, pieces)
            assert now() < begin + WINDOW, "the replacement has to be inside the conversation that is compared"
            await end.exchange()
            if name == "eth":
                eth.leave()
        await host
    return during


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(order=list(ORDERS))
async def same_edges(dut, order):
    """Every edge of who stays is at the same picosecond with and without the replacement, whenever it comes."""
    alone, _ = await quiet_run(dut, steps=ORDERS[order])
    count = {name: sum(map(len, pins.values())) for name, pins in alone[1].items()}
    assert all(count.values()), count
    for phase, pieces in PHASES[order]:
        other, desk = await quiet_run(dut, replacement(phase, pieces), ORDERS[order], more=["eth"])
        found = differences(alone, other)
        assert not found, found
        assert desk.ends["eth"].done == 1 and desk.ends["uart"].done == 2
    print(f"{order}: {count} edges at the same picosecond in {len(PHASES[order])} replacements", flush=True)


@cocotb.test(**MODEL_ONLY)
async def swap_time(dut):
    """From the last edge of one protocol to the first bit of the next, with the host port for the replacement alone."""
    async with Desk(dut, more=["eth"]) as desk:
        uart, eth, seen = desk.ends["uart"], desk.ends["eth"], desk.edges.seen
        others = desk.chip.spawn(desk.together("quiet", now() + 5 * MS, ("i2c",)))
        clock = lambda: ps() - desk.chip.start_ps
        last_of = lambda *pins: max(edge[0] for pin in pins for edge in seen[pin])

        async def change(name, old, new):
            last, ready, before = last_of(*old), clock(), {pin: len(seen[pin]) for pin in new}
            plan = await desk.change(name)
            loaded = clock()
            assert all(len(seen[pin]) == before[pin] for pin in new), "the new pins move before the first bit"
            await desk.ends[name].exchange()
            first = min(seen[pin][before[pin]][0] for pin in new if len(seen[pin]) > before[pin])
            words = sum(len(write.words) for write in plan.writes([15, 15]))
            print(f"to {name}: last edge to first bit {(first - last) / 1e6:.0f} us = {(ready - last) / 1e6:.0f} until the host knows "
                  f"that the old one has ended + {(loaded - ready) / 1e6:.0f} of load ({words} words) + {(first - loaded) / 1e6:.0f} "
                  f"to give the first message", flush=True)

        await uart.exchange()
        await uart.ask()
        await change("eth", ("uo4", "ui3"), ("uo0", "uo1"))
        eth.leave()
        await change("uart", ("ui5", "uo0", "uo1"), ("uo4",))
        await others


@cocotb.test(**MODEL_ONLY)
@cocotb.parametrize(longest=("never", "whole", "w64", "w16"))
async def host_delay(dut, longest):
    """What the replacement costs to who needs the host: a line over USB that the host sends back."""
    async with Desk(dut, [("usb", "uart")], more=["eth"]) as desk:
        usb, begin = desk.ends["usb"], now()
        talk = desk.chip.spawn(usb.talk(begin + 8 * MS))
        spans = []
        if longest != "never":
            await delay(3 * MS)
            for name in ("eth", "uart"):
                start = now()
                await desk.change(name, {"whole": None, "w64": 64, "w16": 16}[longest])
                spans.append((start, now()))
                await delay(1 * MS)
        await talk
        inside = [trip for at, trip in usb.trips if any(at < b and at + trip > a for a, b in spans)]
        outside = [trip for at, trip in usb.trips if not any(at < b and at + trip > a for a, b in spans)]
        text = (f"round trip of a line over USB, {longest}: {sum(outside) / len(outside) / US:.0f} us, "
                f"longest {max(outside) / US:.0f}")
        if inside:
            text += (f"; during the load {sum(inside) / len(inside) / US:.0f} us, longest {max(inside) / US:.0f}, and the load takes "
                     f"{' and '.join(f'{(b - a) / US:.0f}' for a, b in spans)} us")
        print(text, flush=True)


# ---------------------------------------------------------------------------------------------------------------------
# c. And the test would notice
# ---------------------------------------------------------------------------------------------------------------------
def with_program(name, group):
    """A program of this folder in the slot, in any group."""
    def change(desk):
        new = desk_of._without_slot(desk.now)
        new.board.thread(desk_of.SLOT_THREAD, assemble_file(Path(__file__).with_name(name)),
                         cluster=desk_of.SLOT_CLUSTER, group=group)
        desk_of._rest(new.board)
        return new

    async def during(desk, begin):
        await until(begin + 1 * MS)
        await desk.load(change(desk))
    return during


@cocotb.test(**MODEL_ONLY)
async def intruder(dut):
    """The same attack from a group of its own, where nothing happens, and from the group of a neighbour."""
    slot_thread = (desk_of.SLOT_CLUSTER, desk_of.SLOT_THREAD)
    alone, _ = await quiet_run(dut)
    own, _ = await quiet_run(dut, with_program("intruder.s", desk_of.SLOT_GROUP), guilty=[slot_thread])
    assert not differences(alone, own), differences(alone, own)
    print("the intruder in its own group: nobody notices, and its error flag `deny` is up", flush=True)
    shared, desk = await quiet_run(dut, with_program("intruder.s", desk_of.PLACES["ps2"][1]["group"]), victim="ps2")
    found = differences(alone, shared)
    assert list(found) == ["ps2"], found
    print(f"the intruder in the group of PS/2 is noticed {found['ps2'] / 1e9:.3f} ms after the start, "
          f"and by the device: {desk.ends['ps2'].failure!r}", flush=True)
    assert desk.ends["ps2"].failure


@cocotb.test(**MODEL_ONLY)
async def thief(dut):
    """One clock of the chip more in a time of a neighbour. Its device and its checker see nothing wrong. The comparison does."""
    alone, _ = await quiet_run(dut)
    other, desk = await quiet_run(dut, with_program("thief.s", desk_of.PLACES["ps2"][1]["group"]))
    found = differences(alone, other)
    assert list(found) == ["ps2"], found
    print(f"one clock more in PS/2 is noticed {found['ps2'] / 1e9:.3f} ms after the start, and nobody else moves", flush=True)


@cocotb.test(**MODEL_ONLY)
async def refused(dut):
    """The board does not even make the plan for a program that openly takes the pin or the thread of a neighbour."""
    from quartet.asm import assemble
    for text, key in (("x: lo uio4\n jmp x", "pin_two_programs"), ("x: signal FARPAIR0\n jmp x", "signal_denied"),
                      ("x: st r0, PAIR.0\n jmp x", "pair_rights")):
        new = desk_of._without_slot(desk_of.build())
        new.board.thread(desk_of.SLOT_THREAD, assemble(text), cluster=desk_of.SLOT_CLUSTER, group=desk_of.SLOT_GROUP)
        try:
            new.board.plan()
        except BoardError as error:
            assert error.keys == [key], error.keys
        else:
            raise AssertionError(f"accepted: {text}")
    await delay(1)


def losing(link, command):
    """The same link, but the first write with this command loses its last word on the way, and HERR cannot know."""
    transfer, left = link.transfer, [command]

    def shorter(data):
        if left and data[:2] == left[0]:
            left.clear()
            return transfer(data[:-2]) + bytes(2)
        return transfer(data)
    link.transfer = shorter
    return link


@cocotb.test(**MODEL_ONLY)
async def shared_host_port(dut):
    """Other tasks write during a load. It works, and a word that is lost meanwhile is still noticed."""
    async with Desk(dut, [("i2c", "uart")]) as desk:
        chip, register = desk.chip, isa.data_address(3, desk_of.i2c.REGISTERS + 100)
        slot = 1 << desk_of.SLOT_THREAD
        count, stop = [0, 0], []

        async def writer(number, write):
            while not stop:
                await write(0, register + number, count[number] * 0x0123 + 1)
                count[number] += 1

        # One task with a link of its own in each call, and one through the port of the bench
        writers = [chip.spawn(writer(0, lambda *write: chip.host(lambda link: link.write(*write)))),
                   chip.spawn(writer(1, chip.write))]

        async def running():
            return bool(await chip.read(desk_of.SLOT_CLUSTER, isa.sys_address("RUN")) & slot)

        new = desk_of.add(desk.now, "eth")
        plan, before = new.board.plan(previous=desk.now.board), list(count)
        program = (desk_of.SLOT_CLUSTER, isa.ADDR_PROG + desk_of.SLOT_THREAD * isa.PAGE_WORDS)
        try:
            await chip.host(lambda link: plan.apply(losing(link, write_frame(*program, [0])[:2]), 16))
        except BoardError as error:
            assert error.keys == ["load_failed"], error.keys
        else:
            raise AssertionError("nobody has noticed the lost word")
        assert not await running(), "the thread starts with a program that lacks a word"
        assert all(b - a > 5 for a, b in zip(before, count)), "the others have to write during the load"
        await chip.host(plan.apply, 16)
        assert await running()
        chip.board = new.board                          # and the load of the bench, back to the UART
        await chip.load(desk_of.add(new, "uart").board, longest=16)
        assert await running()
        stop.append(True)
        for task in writers:
            await task
        print(f"{sum(count)} words of other tasks during three loads, and the lost word is noticed", flush=True)


# ---------------------------------------------------------------------------------------------------------------------
# The short one, for the RTL and the netlist
# ---------------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def short(dut):
    """Everybody talks once or more, with one replacement in the middle."""
    async with Desk(dut, full=False, more=["eth"]) as desk:
        end, ends = now() + 0.1 * MS, desk.ends
        others = desk.chip.spawn(desk.together("talk", end, STAY))
        await ends["uart"].ask()
        ends["uart"].done += 1
        await desk.change("eth", 64)
        await ends["eth"].exchange()
        ends["eth"].leave()
        await others
        await desk.finish()
        print("exchanges: " + ", ".join(f"{name} {one.done}" for name, one in ends.items()), flush=True)


@cocotb.test(skip="BOARD_EDGES" not in os.environ)
async def record(dut):
    """For edges.py: the edges of one run, in a file."""
    file = Path(os.environ["BOARD_EDGES"])
    edges, _ = await quiet_run(dut, replacement(0) if file.name == "with" else None, more=["eth"] if file.name == "with" else ())
    file.write_text(json.dumps(edges))


@cocotb.test(skip="BOARD_PICTURE" not in os.environ)
async def picture(dut):
    """For picture.py: the run of same_edges, as a drawing."""
    from picture import draw
    (begin, _), desk = await quiet_run(dut, replacement(0), more=["eth"])
    text = draw(desk.edges.seen, desk.loads, begin, begin + round(WINDOW * 1000))
    Path(os.environ["BOARD_PICTURE"]).write_text(text)
