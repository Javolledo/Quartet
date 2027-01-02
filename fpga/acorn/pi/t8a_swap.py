"""T8a: DHT11 and infrared receiver replaced 10 times while Linux reads the other drivers.
Negative control (not in PLAN.md): with H5 released the infrared receiver gets nothing.

The thermometer gets a new temperature before each read, and a recording of its wire says whether Linux sent a good Convert T."""
import bisect
import random
import threading

import board as lb
import linux_board
import w1_log
from rig import Failed

LIMIT = 240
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

    def __init__(self, rig, host, folder, recorder, rng):
        self.rig, self.host, self.folder, self.recorder = rig, host, folder, recorder
        self.quarters, self.rows = rng.sample(range(-80, 320), 400), []     # -20 to 80 degrees, all different
        self.start = rig.pi.now()

    def read(self):
        """Whether the chip could be asked. The value itself is judged at the end, with the recording."""
        want = self.quarters[len(self.rows) % len(self.quarters)]
        self.host.set_temp(want / 4)
        row = {"want": 250 * want, "from": self.recorder.now(), "before": self.host.stats(), "start": self.rig.pi.now() - self.start}
        row["value"] = linux_board.read_w1(self.rig, self.folder)
        row.update({"end": self.rig.pi.now() - self.start, "after": self.host.stats(), "to": self.recorder.now()})
        self.rows.append(row)
        return True


def judge(rows, edges, blind, rom):
    """Adds to each row what the wire shows and what follows: "right", "lost" (Linux spoiled the order, and the chip did not carry it out),
    "missed" (the chip did not carry out a good order) or "wrong" (everything else, also if the recording cannot tell).

    The recording is an excuse only if it is right about the other reads: of those with the right temperature it has to show three good orders at
    least, and more good than spoiled ones. One that sees every order spoiled would excuse a deaf chip."""
    begins, ends = [edge[0] for edge in edges], [edge[1] for edge in edges]
    for row in rows:
        part = edges[bisect.bisect_left(ends, row["from"]):bisect.bisect_right(begins, row["to"])]
        row["wire"] = w1_log.converts(part, [b for b in blind if b[1] >= row["from"] and b[0] <= row["to"]], rom)
    good, spoiled = (sum(row["value"] == row["want"] and what in dict(row["wire"]) for row in rows) for what in (w1_log.GOOD, w1_log.SPOILED))
    works = good >= 3 and good > spoiled
    for row in rows:
        seen = [what for what, _ in row["wire"]]
        carried = row["after"][1] - row["before"][1] & 0xFFFF
        if seen.count(w1_log.GOOD) > carried:
            row["verdict"] = "missed"
        elif row["value"] == row["want"]:
            row["verdict"] = "right"
        else:
            row["verdict"] = "lost" if works and not carried and seen and set(seen) == {w1_log.SPOILED} else "wrong"


def report(rig, rows):
    for row in rows:
        rig.info("thermometer, %.3f to %.3f s: %s, set %s, read %s; CNT_RESET, CNT_CONV, CNT_READ %s, then %s; Convert T on the wire: %s" % (
            row["start"], row["end"], row.get("verdict", "not judged"), row["want"], row["value"], row["before"], row["after"],
            ", ".join(" ".join(filter(None, one)) for one in row.get("wire", ())) or "none seen"))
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
    setup = linux_board.load(rig, ("i2c", "ds18b20", "dht11"))
    link = rig.card.link
    rng, rng_w1 = random.Random(8001), random.Random(8004)
    memory = rng.randbytes(256)
    setup.lm75(link).set_temp(26.5)
    setup.ds18b20(link).set_temp(21.75)
    eeprom, hwmon, _ = linux_board.i2c_drivers(rig)
    folder = linux_board.one_wire(rig)[0]
    rig.pi.write(eeprom, memory)
    rig.modprobe("gpio-ir-recv", "ir-nec-decoder")

    take_turns(rig.card)
    recorder = rig.pi.w1_recorder(3, LIMIT)
    rig.undo(recorder.close)
    thermometer = Thermometer(rig, setup.ds18b20(link), folder, recorder, rng_w1)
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
    edges, blind = recorder.stop()
    rows = list(thermometer.rows)
    judge(rows, edges, blind, lb.ds18b20_rom())
    rig.info("the recording of the 1-Wire bus", recorder.problem or "%d edges, %d moments without a look" % (len(edges), len(blind)))
    report(rig, thermometer.rows)
    counts = {what: sum(row["verdict"] == what for row in rows) for what in ("right", "lost", "missed", "wrong")}
    rig.check(len(rows) >= swaps and not others[2].bad and not counts["missed"] and not counts["wrong"],
              "every read of the thermometer has the temperature set before it, or the wire shows that Linux spoiled the order and CNT_CONV is the same",
              "%d reads: %s %s" % (len(rows), counts, others[2].bad[:3]))
    rig.check(not counts["missed"], "the chip carried out every good Convert T on the wire", "%d missed" % counts["missed"])

    rig.overlay_remove("dht11")
    other = lb.replace(setup, "ir")
    rig.load(("linux", "ir"), other.board, previous=setup.board, longest=16)
    fd = infrared(rig)
    rig.release("H5")
    got = scancode(rig, other, fd, 0x04, 0x08)
    if any(reader.is_alive() for reader in others):
        raise Failed("a reading loop did not stop")
    rig.control(got is None, "with H5 released no scancode arrives", got)
