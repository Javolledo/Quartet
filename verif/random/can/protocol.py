"""Random sessions of the CAN controller. One seed gives a whole session: see PLAN.md for the requirements (C-xx) and README.md for how to run it.

The chip is compared in every bit with `reference.py`, which was written from the standard. So every session checks at once when it
drives the bus, each error flag and its length, the delimiters, the error counters, and the frames of both directions.
"""
import os
import random
import sys
from ctypes import byref, c_uint
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.triggers import Event, First, Lock, Timer, ValueChange

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "examples/can"))

from bench import Chip
from common import Timebase, delay
from devices.can import device
from quartet import isa
from quartet.asm import assemble, assemble_file
from quartet.board import Board

import can
from reference import KNOWN, Message, Parser, Reference, wire_of

NOISE = "top: " + "ld r0, [1]\n st r0, [2]\n" * 120 + " jmp top\n"
ERR = isa.sys_address("ERR")
COVER = {}                              # {point: {bin: hits}}


def cover(point, value):
    bins = COVER.setdefault(point, {})
    bins[value] = bins.get(value, 0) + 1


def ns():
    return get_sim_time("ps") / 1000


# ---- the other nodes. The model of verif/devices/can only knows DLC up to 8 and the usual reserved bits. So a frame is a Message here.

def odd_encode(frame, fault=None, plain=device.encode):
    if not isinstance(frame, Message):
        return plain(frame, fault)
    wire = wire_of(frame)
    return wire, arbitration_end(wire)


def arbitration_end(wire):
    """Place in `wire` of the last bit of the arbitration, as the device counts it: with the IDE bit."""
    p = Parser()
    for i, bit in enumerate(wire):
        p.feed(bit)
        if not p.stuffed and len(p.raw) == (33 if len(p.raw) > 13 and p.raw[13] else 14):
            return i
    raise ValueError(wire)


device.encode = odd_encode


class Monitor:
    """Samples both sides of the chip once for each bit and asks the reference. Its clock is that of the chip."""

    def __init__(self, rig, reference):
        self.rig, self.ref, self.bits = rig, reference, 0
        self.trace, self.wrong = [], []
        self.resting = True

    async def run(self):
        rig, ref = self.rig, self.ref
        bit, last, due = rig.chip_bit, 1, None
        while True:
            if ref.state == "idle" and due is None:
                if rig.rx.read() and rig.tx():
                    await First(rig.rx.falling(), *rig.tx_moves())
                    if rig.rx.read() and rig.tx():
                        continue
                due = ns() + .75 * bit
            timer = Timer(max(1, round((due - ns()) * 1000)), "ps")
            was_rx, was_tx, at = rig.rx.read(), rig.tx(), ns()
            if await First(timer, rig.rx.change(), *rig.tx_moves()) is not timer:
                await Timer(1, "ps")
                rx, tx = rig.rx.read(), rig.tx()
                edge = (was_tx and not tx) or (was_rx and not rx and last and tx)
                if edge:
                    phase = ns() - (due - .75 * bit)            # from the start of this bit
                    if was_tx and not tx and ref.state in ("flag", "frame"):
                        # Our own edge. In the middle of a bit it is a flag that starts late
                        late = (phase + .3 * bit) % bit - .3 * bit
                        if ref.state == "flag" and late > .2 * bit:
                            cover("flag that starts late: kind, role, state, tenths of a bit", (ref.was, ref.role, ref.mode, round(late / bit * 10)))
                        elif late < .26 * bit:
                            due = ns() + .75 * bit
                    elif -.26 * bit < phase < .26 * bit:
                        due = ns() + .75 * bit
                    elif phase > .74 * bit:
                        due = ns() + .75 * bit                  # an early one belongs to the next bit
                continue
            rx, tx = rig.rx.read(), rig.tx()
            self.step(rx, tx)
            last, due = rx, due + bit
            if ref.state in ("idle", "off") and rx and tx:
                due = None if ref.state == "idle" else due
            # The next bit is known now. What somebody does to it starts a quarter of a bit later
            if rig.saboteur:
                rig.saboteur.plan(due if due else ns() + bit)

    def step(self, rx, tx):
        ref = self.ref
        before = ref.place(), ref.count, ref.mode
        wrong = ref.step(rx, tx)
        self.bits += 1
        self.trace.append((before, rx, tx, ref.tec, ref.rec))
        if len(self.trace) > 60:
            del self.trace[:20]
        if wrong:
            self.fail(wrong)
        # The chip counts the frame before in the first bits of the next one, and later when it is passive. The model of the chip runs ahead
        # of the time until something changes, so it has to take small steps before somebody looks at its memory.
        if ref.state == "frame" and not self.rig.chip.hardware:
            if ref.at == 10:
                self.rig.chip.transport.limit = 4
            elif ref.at == 20:
                mine, chip = (ref.tec, min(ref.rec, 128)), (self.rig.peek(can.TEC), self.rig.peek(can.REC))
                if mine != chip:
                    self.fail(f"the chip has counted TEC, REC = {chip}, and it is {mine}")
            elif ref.at > 20:
                self.rig.chip.transport.limit = 512
        for event in ref.events:
            self.rig.event(event)
        ref.events.clear()

    def fail(self, text):
        tail = " ".join(f"{p[0][:5]}{p[1]}:{rx}{tx}" for p, rx, tx, *_ in self.trace[-24:])
        raise AssertionError(f"at {ns():.0f} ns, bit {self.bits}: {text}\n  place:seen,driven  {tail}")


class Saboteur:
    """Disturbs chosen bits: a dominant level for everybody, or the opposite level for the chip alone."""

    def __init__(self, rig):
        self.rig, self.orders, self.left, self.how, self.fired = rig, [], 0, None, 0
        self.driving = False

    def order(self, place, skip, how, size, role=None):
        """After `skip` bits in that place of a frame or flag, `size` bits are disturbed."""
        self.orders.append([place, skip, how, size, role])

    def plan(self, due):
        ref, rig = self.rig.ref, self.rig
        if not self.left and self.orders:
            place, skip, how, size, role = self.orders[0]
            if ref.place() == place and role in (None, ref.role):
                if skip:
                    self.orders[0][1] -= 1
                else:
                    self.orders.pop(0)
                    self.left, self.how = size, how
                    self.fired += 1
                    cover("disturbed: place, how, role", (place, how, ref.role))
        now = self.how if self.left else None
        self.left = max(0, self.left - 1)
        if now or self.driving:
            self.driving = bool(now)
            rig.chip.spawn(self.act(due - .75 * rig.chip_bit, now))

    async def act(self, when, how):
        await delay(max(.001, when - ns()))
        self.rig.pull_down(how == "bus")
        self.rig.flip(how == "chip")


class Rig:
    """The chip, its transceiver or its one wire, and the other nodes."""

    def __init__(self, dut, rng, c):
        self.rng, self.c = rng, c
        self.two = c["pins"] == "two"
        routes = {"ui3": 0, "uio5": 1, "uio6": 2} if self.two else {"uio0": 0}
        os.environ["QUARTET_PHASE"] = str(c["phase"])
        os.environ["QUARTET_SEED"] = str(c["memory"])
        self.chip = Chip(dut, routes, ppm=c["chip_ppm"])
        self.board = Board()
        self.port = can.add(self.board, threads=(c["thread"],), rate=c["rate"], pins=("ui3", "uio5") if self.two else ("uio0",))
        self.board.interrupts(events=3 << 2 * c["thread"])
        if c["noise"]:
            for thread in set(range(4)) - {c["thread"]}:
                self.board.thread(thread, assemble(NOISE), group=1)
        self.bit = 1e9 / c["rate"]
        self.chip_bit = self.bit / (1 + c["chip_ppm"] * 1e-6)
        self.saboteur = None
        self.flipped = self.held = False
        self.expected, self.given, self.sent, self.known, self.errors = [], None, 0, set(), 0
        self.lost, self.taken, self.log = 0, 0, []
        self.hold = self.off = False
        self.one = Lock()                     # one call of `receive` at a time
        self.failure, self.failed, self.stop, self.using = None, Event(), False, 0
        self.all = set()                    # every message that anybody wanted to send

    async def __aenter__(self):
        chip, c = self.chip, self.c
        for name in ("ui3", "uio5", "uio6") if self.two else ("uio0",):
            chip.pull(name, rise_ns=20)
        await chip.__aenter__()
        bus = "uio6" if self.two else "uio0"
        self.bus = chip.wire(bus)
        self.rx = chip.wire("ui3" if self.two else "uio0")
        self.hand = chip.wire(bus, 3)
        timing = device.Timing(rate=c["rate"])
        self.nodes = [device.Node(chip.wire(bus, i), Timebase(c["node_ppm"][i], c["jitter"], seed=i + 1), timing) for i in range(c["nodes"])]
        if self.two:
            self.out, self.near, self.view = chip.wire("uio5"), chip.wire(bus, 2), chip.wire("ui3", 0)
            chip.spawn(self.transceiver())
            chip.spawn(self.receiver())
        await chip.load(self.board, {c["thread"]: assemble_file(can.HERE / "can.s")})
        await delay(40 * self.bit)
        await chip.write(0, self.page + can.TEC, [c["tec"], c["rec"]])
        # The program reads the level for the first time about 100 clocks after the flag began. At 250 kbit/s that still is its first bit.
        self.ref = Reference(KNOWN, c["tec"], c["rec"], passive_from=2 if c["rate"] > 500_000 else 1 if c["rate"] > 250_000 else 0)
        self.monitor = Monitor(self, self.ref)
        self.saboteur = Saboteur(self)
        self.watch = self.spawn(self.monitor.run())
        return self

    async def __aexit__(self, *error):
        await self.chip.__aexit__(*error)

    @property
    def page(self):
        return isa.data_address(self.c["thread"])

    def peek(self, word):
        """A word of the page of the program without using the bus. Only on the model."""
        value, model = c_uint(), self.chip.transport
        assert model.lib.q_read(model.handle, f"c0.data{self.page + word}".encode(), byref(value))
        return value.value

    # ---- wires
    def tx(self):
        """What the chip sends, also when others drive the same wire."""
        return self.out.read() if self.two else int(not int(self.rx.used.value) >> 4)

    def tx_moves(self):
        return [self.out.change() if self.two else ValueChange(self.rx.used)]

    async def transceiver(self):
        last = self.out.read()
        while True:
            if last == self.out.read():
                await self.out.change()
            last = self.out.read()
            self.chip.spawn(self.later(self.c["delay"] / 2, self.near.open_drain, last))

    async def receiver(self):
        while True:
            await self.bus.change()
            self.chip.spawn(self.later(self.c["delay"] / 2, self.show))

    async def later(self, pause, function, *args):
        await delay(max(pause, .001))
        function(*args)

    def show(self):
        self.view.drive(self.bus.read() ^ self.flipped)

    def flip(self, on):
        if self.two and on != self.flipped:
            self.flipped = on
            self.show()

    def pull_down(self, on):
        self.hand.open_drain(0 if on else 1)

    # ---- what the reference tells
    def event(self, e):
        i, kind = e.info, e.kind
        self.log.append((round(ns()), kind, self.ref.tec, self.ref.rec, {k: v for k, v in i.items() if k not in ("message", "stuff", "bit")}))
        turn = (self.chip.clock - self.c["thread"]) % 4
        if kind == "start":
            cover("start: role, bits after the intermission", (i["role"], i["quiet"]))
            if i["role"] == "sender":
                cover("turn of our start", turn)
        elif kind == "error":
            self.errors += 1
            where = i["name"] + (f" {i['eof']}" if i["name"] == "eof" else "")
            cover("error: kind, field, role", (i["kind"], where, i["role"]))
            cover("error: kind, role, state", (i["kind"], i["role"], i["mode"]))
            cover("error: kind, turn", (i["kind"], turn))
            if i["exempt"]:
                cover("stuff bit lost in the arbitration", 1)
        elif kind == "lost":
            cover("arbitration lost: format, bit", ("extended" if i["extended"] else "standard", i["bit"]))
        elif kind == "overload":
            cover("overload: why, role, state", (i["why"], i["role"], i["mode"]))
        elif kind == "flag over":
            cover("dominant bits after the flag: kind, role, bits", (i["was"], i["role"], min(i["extra"], 25)))
        elif kind == "passive flag":
            cover("passive flag: role, others, bits", (i["role"], i["others"], i["size"]))
        elif kind == "third":
            cover("start in the third bit: waiting", i["waiting"])
        elif kind == "suspend cut":
            cover("suspend cut in bit", i["bit"])
        elif kind == "received":
            m = i["message"]
            cover("received: extended, remote, dlc", (m.extended, m.remote, m.dlc))
            cover("received: srr, reserved", (m.extended, m.srr, m.reserved))
            if m.plain() not in self.all and not self.forged:
                raise AssertionError(f"a frame that nobody sent: {m}")
            self.expected.append((m.plain(), len(self.expected)))
        elif kind == "sent":
            m = i["message"]
            cover("sent: extended, remote, dlc", (m.extended, m.remote, m.dlc))
            self.sent += 1
        elif kind == "invented":
            raise AssertionError(f"at {ns():.0f} ns the chip starts a frame that nobody gave it")
        elif kind == "bus-off":
            cover("bus-off", 1)
            self.off = True

    forged = False

    # ---- tasks. The first error of any of them ends the session, when the others have finished what they do with the port of the host
    def spawn(self, coro):
        async def guarded():
            try:
                return await coro
            except Exception as error:
                self.failure = self.failure or error
                self.failed.set()
        return self.chip.spawn(guarded())

    async def finish(self):
        self.stop = True
        for _ in range(1000):
            if not self.using:
                break
            await delay(5000)

    # ---- the computer of the user
    async def host(self, name, *args, **settings):
        if self.stop:
            await Event().wait()
        self.using += 1
        try:
            return await self.chip.host(lambda link: getattr(can.Can(link, self.port), name)(*args, **settings))
        finally:
            self.using -= 1

    def message(self, ours):
        rng = self.rng
        extended, remote = rng.random() < .5, rng.random() < .15
        width = 29 if extended else 11

        def piece(bits):
            runs = (1 << rng.randrange(bits + 1)) - 1
            return rng.choice((rng.getrandbits(bits), runs, runs ^ (1 << bits) - 1))
        if self.last is not None and rng.random() < .5:         # near to another one, so that the arbitration takes long
            base, ext = self.last
            base = base if ext == extended else base << 18 | piece(18) if extended else base >> 18
            ident = base ^ (1 << rng.randrange(width) if rng.random() < .8 else 0)
        else:
            ident = piece(width)
        self.last = ident, extended
        dlc = rng.choice((0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 8))
        if rng.random() < (.1 if ours else .2):
            dlc = rng.randrange(9, 16)
        data = b"" if remote else bytes(piece(8) for _ in range(min(dlc, 8)))
        odd = {} if ours or rng.random() < .7 else dict(srr=rng.getrandbits(1) if extended else 1, reserved=rng.getrandbits(2 if extended else 1))
        m = Message(ident, data, extended, remote, dlc, **odd)
        self.all.add(m.plain())
        return m

    last = None

    async def sending(self, count):
        """The user gives frames to the chip, and takes some of them back."""
        rng = self.rng
        for _ in range(count):
            await delay(rng.choice((.01, rng.random() * 20, rng.random() * 200)) * self.bit)
            while self.hold or self.off:
                await delay(10 * self.bit)
            m = self.message(True)
            before, self.given = self.sent, m
            self.ref.pending = m
            await self.host("start", m.identifier, m.data, m.extended, m.remote, m.dlc)
            quiet, patience = 0, rng.randrange(300, 4000)
            while self.sent == before and not self.off:
                await delay(5 * self.bit)
                quiet = quiet + 5 if self.ref.state == "idle" and self.bus.read() else 0
                if quiet > 40:
                    self.monitor.fail("a frame waits and the bus is free, but it does not start")
                patience -= 5
                if patience < 0:
                    cover("frame taken back", 1)
                    await self.host("cancel")
                    await delay(3 * self.bit)
                    while self.ref.state not in ("idle", "off") and self.ref.sender:
                        await delay(self.bit)
                    await delay(3 * self.bit)
                    if not (self.ref.sender and self.ref.state == "frame"):
                        self.ref.pending = None
                        break
            if self.off:
                break
            if self.sent != before:
                await delay(15 * self.bit)
                if await self.host("waiting"):
                    self.monitor.fail("the frame went out and the driver says that it still waits")
            self.given = None
        self.given = None

    async def reading(self):
        while True:
            await delay(self.rng.choice((1, 50, 300, self.c["slow_host"])) * self.rng.random() * self.bit)
            for _ in range(self.rng.randrange(1, 5)):
                if not await self.take():
                    break

    async def take(self):
        async with self.one:
            return await self.take_one()

    async def take_one(self):
        got = await self.host("receive")
        if got is None:
            return False
        got = (got.identifier, got.data, got.extended, got.remote, got.dlc)
        self.taken += 1
        while self.expected:
            message, waiting = self.expected.pop(0)
            if message == got:
                return True
            if waiting < 13:
                self.monitor.fail(f"lost {message}, {waiting} waited. The next one is {got}")
            self.lost += 1
        self.monitor.fail(f"the driver gives a frame that was not received: {got}")

    async def node(self, n, count):
        """Another node. It repeats each frame until it is sent."""
        node, rng, mine = self.nodes[n], self.rng, None
        while True:
            if mine is None and count and not self.hold and rng.random() < self.c["load"]:
                mine, count = self.message(False), count - 1
            node.ack = self.acks
            if node.state == "bus-off":
                node.tec = node.rec = 0
            if rng.random() < .05:
                node.overloads = rng.randrange(1, 3)
            try:
                result = await node.attempt(mine if not self.hold else None, timeout_ns=rng.choice((3, 30, 100)) * self.bit)
            except TimeoutError:
                continue
            if result == "sent":
                mine = None

    acks = True

    async def check(self):
        """Nobody starts anything new. The counters have to be those of the reference, and all frames are there."""
        self.hold = True
        for _ in range(3000):
            await delay(5 * self.bit)
            if self.given is None and self.ref.state == "idle" and self.bus.read():
                break
            if self.off:
                break
        else:
            self.monitor.fail("the bus does not come to rest")
        if self.off:
            return
        await delay(30 * self.bit)
        status = await self.host("status")
        mine = (self.ref.mode, self.ref.tec, min(self.ref.rec, 128), self.errors & 0xFFFF)
        if status[:4] != mine:
            self.monitor.fail(f"the driver says {status}, and it is {mine}")
        while await self.take():
            pass
        if any(waiting < 13 for _, waiting in self.expected):
            self.monitor.fail(f"lost: {self.expected}")
        self.lost += len(self.expected)
        self.expected.clear()
        if bool(self.lost) != status.dropped:
            self.monitor.fail(f"{self.lost} frames were lost, and the driver says {status.dropped}")
        cover("frames lost in a full ring", bool(self.lost))
        errors = await self.chip.read(0, ERR, 2)
        if errors != [0, 0]:
            self.monitor.fail(f"error flags of the chip {errors}")
        self.hold = False


PLACES = ["sof", "id", "rtr/srr", "ide", "id ext", "rtr ext", "control", "data", "crc", "crc delimiter", "ack", "ack delimiter", "eof",
          "intermission", "flag", "passive_flag", "after", "delimiter", "suspend"]
LONG = {"id": 11, "id ext": 18, "control": 6, "data": 40, "crc": 15, "eof": 7, "intermission": 3, "flag": 6, "passive_flag": 8, "delimiter": 7,
        "suspend": 8}


def settings(rng):
    rate = rng.choice((1_000_000, 1_000_000, 800_000, 500_000, 250_000))
    two = rng.random() < .6
    sign = rng.choice((-1, 1))
    return dict(rate=rate, pins="two" if two else "one", thread=rng.randrange(4), phase=rng.random() * 64, memory=rng.randrange(1, 1000),
                chip_ppm=rng.choice((0, 100, -100)), nodes=rng.choice((1, 2, 2) if two else (1, 2, 2, 3)),           # a wire has four drivers
               
                node_ppm=[rng.choice((0, 0, sign * 500, sign * 5000 * rng.random())) for _ in range(3)], jitter=rng.choice((0, .05)),
                delay=rng.choice((0, rng.random() * .2)) * 1e9 / rate if two else 0, noise=rng.random() < .3,
                tec=rng.choice((0, 0, rng.randrange(100, 128))), rec=rng.choice((0, 0, rng.randrange(100, 128))),
                errors=rng.choice((0, .3, 1, 3)), load=rng.choice((.05, .3, 1)), slow_host=rng.choice((500, 500, 5000)),
                lonely=rng.random() < .1)


async def session(dut, seed, frames=12, rounds=3):
    rng = random.Random(seed)
    c = settings(rng)
    async with Rig(dut, rng, c) as rig:
        for k in ("rate", "pins", "thread", "nodes", "noise", "chip_ppm"):
            cover(k, c[k])
        cover("phase, sixteenths of a turn", int(c["phase"] % 4 * 4))
        cover("delay of the bus, % of a bit", round(c["delay"] / rig.bit * 20) * 5)
        body = rig.spawn(traffic(rig, frames, rounds))
        await First(body.complete, rig.failed.wait())
        await rig.finish()
        if rig.failure:
            print("SETTINGS", c)
            print("   the chip has now TEC, REC, errors", await rig.chip.read(0, rig.page + can.TEC, 2), await rig.chip.read(0, rig.page + can.ERRORS))
            for line in rig.log[-int(os.getenv("RANDOM_LOG", "12")):]:
                print("  ", line)
            raise rig.failure
    return rig


async def traffic(rig, frames, rounds):
    rng, c = rig.rng, rig.c
    for i in range(c["nodes"]):
        rig.spawn(rig.node(i, 10 ** 6))
    rig.spawn(rig.reading())
    for part in range(rounds):
        rig.acks = not (c["lonely"] and part == 1)
        sender = rig.spawn(rig.sending(frames))
        while not sender.done():
            await delay(rng.random() * 100 * rig.bit)
            orders = rig.saboteur.orders
            if c["errors"] and not orders and rng.random() < c["errors"] / 3:
                for _ in range(rng.choice((1, 1, 2, 3))):
                    place = rng.choice(PLACES)
                    how = rng.choice(("bus", "chip")) if rig.two else "bus"
                    size = rng.choice((1, 1, 2, 3)) if how == "chip" else rng.choice((1, 1, 1, 2, 5, 6, 7, 8, rng.randrange(1, 40)))
                    rig.saboteur.order(place, rng.randrange(LONG.get(place, 1)), how, size, rng.choice(("sender", "receiver")))
            elif orders and rng.random() < .1:
                orders.clear()                                  # it waits for something that does not come
        rig.saboteur.orders.clear()
        await rig.check()
        if rig.off:
            await bus_off(rig)
        elif rig.ref.mode == "passive" and rig.ref.tec > 127 and rng.random() < .5:
            rig.ref.tec = rng.randrange(128, 252)               # nearer to bus-off
            await rig.chip.write(0, rig.page + can.TEC, rig.ref.tec)


async def bus_off(rig):
    """The chip is silent while the others talk. Then the user asks it to come back, and it does after 128 times 11 free bits."""
    rig.hold = False
    await delay(rig.rng.random() * 600 * rig.bit)
    if (await rig.host("status")).state != "bus-off":
        rig.monitor.fail("the driver does not say bus-off")
    await rig.host("recover")
    await delay(rig.rng.random() * 800 * rig.bit)
    rig.hold = True
    start, free = ns(), 0
    while free < 129 * 11 + 30:                                 # all in one piece, so the last group cannot be cut
        await delay(rig.bit)
        free = free + 1 if rig.bus.read() else 0
        if ns() - start > 20000 * rig.bit:
            raise AssertionError("the bus does not come to rest")
    while await rig.take():
        pass
    rig.watch.cancel()
    rig.ref.__init__(KNOWN, passive_from=rig.ref.passive_from)
    rig.monitor = Monitor(rig, rig.ref)
    rig.watch = rig.spawn(rig.monitor.run())
    rig.off = rig.hold = False
    cover("back from bus-off", 1)


FIRST, COUNT = int(os.getenv("RANDOM_SEED", "1")), int(os.getenv("RANDOM_COUNT", "20"))


@cocotb.test()
async def sessions(dut):
    failed = []
    for seed in range(FIRST, FIRST + COUNT):
        try:
            await session(dut, seed)
        except Exception as error:
            failed.append(seed)
            print(f"FAILED seed {seed}: {type(error).__name__} {error}", flush=True)
            if len(failed) >= int(os.getenv("RANDOM_FAILURES", "3")):
                break
    for point in sorted(COVER):
        print(point, dict(sorted(COVER[point].items(), key=str)))
    assert not failed, failed
