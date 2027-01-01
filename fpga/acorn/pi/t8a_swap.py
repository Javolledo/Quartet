"""T8a: DHT11 and infrared receiver replaced 10 times while Linux reads the other drivers.
Negative control (not in PLAN.md): with H5 released the infrared receiver gets nothing."""
import random
import threading

import board as lb
import linux_board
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
    rng = random.Random(8001)
    memory = rng.randbytes(256)
    setup.lm75(link).set_temp(26.5)
    setup.ds18b20(link).set_temp(21.75)
    eeprom, hwmon, _ = linux_board.i2c_drivers(rig)
    thermometer = linux_board.one_wire(rig)[0]
    rig.pi.write(eeprom, memory)
    rig.modprobe("gpio-ir-recv", "ir-nec-decoder")

    others = [Reader("memory", lambda: rig.pi.read(eeprom), memory),
              Reader("temperature", lambda: rig.number(hwmon + "/temp1_input"), 26500),
              Reader("thermometer", lambda: linux_board.read_w1(rig, thermometer), 21750)]
    for reader in others:
        rig.undo(reader.stop.set)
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
    for reader in others:
        rig.check(reader.count >= swaps and not reader.bad, "no read of the %s fails or is wrong" % reader.name,
                  "%d reads, bad %s" % (reader.count, reader.bad[:3]))

    rig.overlay_remove("dht11")
    other = lb.replace(setup, "ir")
    rig.load(("linux", "ir"), other.board, previous=setup.board, longest=16)
    fd = infrared(rig)
    rig.release("H5")
    got = scancode(rig, other, fd, 0x04, 0x08)
    if any(reader.is_alive() for reader in others):
        raise Failed("a reading loop did not stop")
    rig.control(got is None, "with H5 released no scancode arrives", got)
