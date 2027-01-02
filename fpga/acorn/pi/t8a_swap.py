"""T8a: DHT11 and infrared receiver replaced 10 times while Linux reads the other drivers.
Negative control (not in PLAN.md): with H5 released the infrared receiver gets nothing.

The thermometer gets a new temperature before each read, and our own chip records the edges of its wire: they say whether Linux sent a good Convert T,
and whether the chip did what they say (w1_edges.py, w1_log.py)."""
import json
import random
import threading

import board as lb
import linux_board
import w1_edges
import w1_log
from rig import Failed

LIMIT = 240
MIDDLE_S = 0.3                                  # after the begin of a read: Convert T takes some 20 ms, and then Linux waits 750
RC, LIRC = "/sys/class/rc/rc*", "/dev/lirc*"


class Reader(threading.Thread):
    """One of the other drivers, read again and again until stop is set."""

    def __init__(self, name, read, want):
        super().__init__(daemon=True, name=name)
        self.read, self.want, self.stop, self.count, self.bad = read, want, threading.Event(), 0, []

    def run(self):
        while not self.stop.is_set():
            try:
                value = self.read()
            except Exception as error:          # noqa: BLE001 - a failed read is a result
                value = str(error)
            if value != self.want:
                self.bad.append(str(value)[:60])
            self.count += 1

    def end(self):
        """It uses the card, so nothing else is put back while it still runs."""
        self.stop.set()
        if self.is_alive():
            self.join(5)


def take_turns(card):
    """Lets several threads use the card: one scan at a time, and a write together with what SUM has to be after it. A load goes on between
    the reads of the others, so an order of Linux can come in the middle of one."""
    lock = threading.RLock()

    def alone(function):
        def turn(*args, **options):
            with lock:
                return function(*args, **options)
        return turn
    for thing, names in ((card, ("scan", "scans")), (card.link, ("write", "read", "read_sum"))):
        for name in names:
            setattr(thing, name, alone(getattr(thing, name)))


class Thermometer:
    """A read of Linux with a temperature that the chip did not have before, and everything that says what became of it."""

    def __init__(self, rig, host, folder, tap, rng):
        self.rig, self.host, self.folder, self.tap = rig, host, folder, tap
        self.quarters, self.rows = rng.sample(range(-80, 320), 400), []     # -20 to 80 degrees, all different
        self.start = rig.pi.now()

    def take(self, row):
        """Ends a recording, in a pause of the bus: the edges and how much the counters of the thermometer grew."""
        recording, now = self.tap.stop(), self.host.stats()
        row["halves"].append((recording, tuple(b - a & 0xFFFF for a, b in zip(row["counters"], now))))
        row["counters"] = now

    def middle(self, row):
        self.take(row)
        self.tap.start()

    def read(self):
        """Whether the chip could be asked. The value itself is judged at the end, with the recording."""
        want = self.quarters[len(self.rows) % len(self.quarters)]
        self.host.set_temp(want / 4)
        row = {"want": 250 * want, "counters": self.host.stats(), "halves": [], "start": self.rig.pi.now() - self.start}
        self.tap.start()
        middle = self.rig.pi.later(MIDDLE_S, lambda: self.middle(row))
        row["value"] = linux_board.read_w1(self.rig, self.folder)
        row["end"] = self.rig.pi.now() - self.start
        middle.join()
        self.rig.pi.sleep(0.01)                 # the bus has to be quiet at the end of a recording
        self.take(row)
        self.rows.append(row)
        return True


def judge(rows, rom):
    """Adds to each row what the edges say and what follows: "right", "lost" (Linux spoiled the order, and the chip did with it what the edges say),
    "missed" (the edges say that a counter had to grow, and it did not) or "wrong" (everything else, also if the edges cannot tell).

    A lost order is excused only if the recorder is right about the good ones: three reads at least with the right temperature whose Convert T
    the edges show whole, and more of them than lost ones."""
    for row in rows:
        row["says"] = [w1_log.judge(recording, grown, rom) for recording, grown in row["halves"]]
    good = sum(row["value"] == row["want"] and row["says"][:1] == [(w1_log.AGREES, [])] for row in rows)
    for row in rows:
        says = row["says"]
        if any(what == w1_log.DIFFERS for what, _ in says):
            row["verdict"] = "missed" if any(missing(half, rom) for half in row["halves"]) else "wrong"
        elif row["value"] == row["want"]:
            row["verdict"] = "right"
        else:
            # An old temperature comes from the first half, and no temperature from the second one.
            first, last = says[:1], says[1:2]
            guilty = first if first and not row["halves"][0][1][1] else last
            row["verdict"] = "lost" if guilty and guilty[0][0] == w1_log.AGREES and guilty[0][1] else "wrong"
    if good < 3 or good <= sum(row["verdict"] == "lost" for row in rows):
        for row in rows:
            row["verdict"] = "wrong" if row["verdict"] == "lost" else row["verdict"]


def missing(half, rom):
    """Whether a counter grew less than any way in which the edges can be read."""
    recording, grown = half
    lows = [low for part, _ in w1_log.orders(recording) for low in part]
    return any(now < min(way[n] for way in w1_log.predict(lows, rom)) for n, now in enumerate(grown))


def report(rig, rows):
    for number, row in enumerate(rows, 1):
        rig.info("thermometer, read %d, %.3f to %.3f s: %s, set %s, read %s" % (number, row["start"], row["end"], row.get("verdict", "not judged"), row["want"], row["value"]))
        for half, (recording, grown) in enumerate(row["halves"]):
            says = row["says"][half] if "says" in row else ("not judged", [])
            rig.info("  %s: CNT_RESET, CNT_CONV, CNT_READ grew %s, %s. %s" % (("before the pause", "after it")[half > 0], grown, says[0],
                     "; ".join(says[1] + [recording.problem] * bool(recording.problem)) or "No excuse"))
            rig.info("  its lows, [fall, rise] in clocks of %d Hz, and [n, how many were only counted before low n]" % recording.hz,
                     json.dumps([recording.lows, recording.left_out], separators=(",", ":")))
    del rows[:]


def infrared(rig):
    """The overlay of the receiver. Returns the open lirc device."""
    before_rc, before_lirc = set(rig.pi.glob(RC)), set(rig.pi.glob(LIRC))
    rig.overlay("gpio-ir", "gpio_pin=4")
    remote = rig.new("remote-control device", RC, before_rc)
    node = rig.new("lirc device", LIRC, before_lirc).rsplit("/", 1)[1]
    rig.pi.write(remote + "/protocols", "nec\n")
    fd = rig.pi.lirc_open(node)
    rig.undo(rig.pi.lirc_close, fd)
    return fd


def scancode(rig, setup, fd, address, command):
    """What the driver decodes of one frame that the host sends, or None."""
    setup.ir(rig.card.link).send(address, command, wait=False)
    return rig.pi.lirc_scancode(fd, 2.0)


def test(rig):
    rig.uart_pins_free()
    rig.inputs(3, 4)
    setup = linux_board.load(rig, ("i2c", "ds18b20", "dht11"), w1_edges.add)
    link = rig.card.link
    rng, rng_w1 = random.Random(8001), random.Random(8004)
    memory = rng.randbytes(256)
    setup.lm75(link).set_temp(26.5)
    setup.ds18b20(link).set_temp(21.75)
    eeprom, hwmon, _ = linux_board.i2c_drivers(rig)
    folder = linux_board.one_wire(rig)[0]
    rig.pi.write(eeprom, memory)
    rig.modprobe("gpio-ir-recv", "ir-nec-decoder")

    linux_board.no_search(rig)

    take_turns(rig.card)
    thermometer = Thermometer(rig, setup.ds18b20(link), folder, w1_edges.Tap(link, rig.card.hz), rng_w1)
    rig.undo(report, rig, thermometer.rows)     # if the test stops before the end
    others = [Reader("memory", lambda: rig.pi.read(eeprom), memory),
              Reader("temperature", lambda: rig.number(hwmon + "/temp1_input"), 26500),
              Reader("thermometer", thermometer.read, True)]
    for reader in others:
        rig.undo(reader.end)
        reader.start()
    swaps, good_ir, good_dht = rig.size(10, 2), 0, 0

    def set_dht():
        humidity, warm = rng.randrange(20, 91), rng.randrange(0, 51)
        setup.dht11(link).set(humidity, warm)
        return 1000 * humidity, 1000 * warm

    set_dht()
    linux_board.dht11(rig)
    for _ in range(swaps):
        counts = [reader.count for reader in others]
        rig.overlay_remove("dht11")
        rig.not_driven("H5", "uio3")            # the DHT11 was open drain, the infrared receiver drives all the time
        other = lb.replace(setup, "ir")
        rig.load(("linux", "ir"), other.board, previous=setup.board, longest=16)
        setup = other
        fd = infrared(rig)
        address, command = rng.randrange(256), rng.randrange(256)
        got = scancode(rig, setup, fd, address, command)
        good_ir += got == address << 8 | command
        if got != address << 8 | command:
            rig.info("infrared: %s instead of 0x%02X%02X" % (got if got is None else hex(got), address, command))
        rig.pi.lirc_close(fd)
        rig.undos.remove((rig.pi.lirc_close, (fd,)))
        rig.overlay_remove("gpio-ir")

        other = lb.replace(setup, "dht11")
        rig.load(("linux", "dht11"), other.board, previous=setup.board, longest=16)
        setup = other
        want = set_dht()
        iio = linux_board.dht11(rig)
        got = linux_board.read_dht(rig, iio)
        good_dht += got == want
        if got != want:
            rig.info("DHT11: %s instead of %s" % (got, want))
        # The thermometer needs 0.75 s for a read: each driver ends one that began before the swap did.
        rig.wait("read of every driver", lambda: all(r.count > count for r, count in zip(others, counts)))
    for reader in others:
        reader.stop.set()
    for reader in others:
        reader.join(60)
    rig.check(good_ir == swaps, "after each swap the infrared driver gets the value of the host",
              "%d of %d" % (good_ir, swaps))
    rig.check(good_dht == swaps, "after each swap the DHT11 driver gets the value of the host",
              "%d of %d" % (good_dht, swaps))
    for reader in others[:2]:
        rig.check(reader.count >= swaps and not reader.bad, "no read of the %s fails or is wrong" % reader.name,
                  "%d reads, bad %s" % (reader.count, reader.bad[:3]))
    rows = list(thermometer.rows)
    judge(rows, lb.ds18b20_rom())
    report(rig, thermometer.rows)
    counts = {what: sum(row["verdict"] == what for row in rows) for what in ("right", "lost", "missed", "wrong")}
    rig.check(len(rows) >= swaps and not others[2].bad and not counts["missed"] and not counts["wrong"],
              "every read of the thermometer has the temperature set before it, or the edges show the bit that Linux spoiled",
              "%d reads: %s %s" % (len(rows), counts, others[2].bad[:3]))
    halves = [what for row in rows for what, _ in row["says"]]
    rig.check(w1_log.DIFFERS not in halves, "the chip did with every order what its edges say",
              "%d of %d recordings agree with the counters, %d cannot tell" % (halves.count(w1_log.AGREES), len(halves), halves.count(w1_log.UNKNOWN)))

    rig.overlay_remove("dht11")
    other = lb.replace(setup, "ir")
    rig.load(("linux", "ir"), other.board, previous=setup.board, longest=16)
    fd = infrared(rig)
    rig.release("H5")
    got = scancode(rig, other, fd, 0x04, 0x08)
    if any(reader.is_alive() for reader in others):
        raise Failed("a reading loop did not stop")
    rig.control(got is None, "with H5 released no scancode arrives", got)
