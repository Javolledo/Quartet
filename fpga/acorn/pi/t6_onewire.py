"""T6: the 1-Wire thermometer alone, under w1-gpio and w1_therm. Negative control (not in PLAN.md): the wire
released."""
import random

import linux_board

LIMIT = 200                                     # w1_therm waits 750 ms for each read


def test(rig):
    rig.inputs(3)
    setup = linux_board.load(rig, ("ds18b20",))
    celsius = random.Random(6001).randrange(-440, 1000) / 8
    setup.ds18b20(rig.card.link).set_temp(celsius)
    devices = linux_board.one_wire(rig)
    rig.check(len(devices) == 1, "one device 28-* appears", [d.rsplit("/", 1)[1] for d in devices])
    count = rig.size(100, 5)
    values = [linux_board.read_w1(rig, devices[0]) for _ in range(count)]
    good = values.count(round(1000 * celsius))
    rig.check(good == count, "%d reads of w1_slave with CRC YES and %g degrees" % (count, celsius),
              "%d of %d" % (good, count))
    rig.release("J5")
    value = linux_board.read_w1(rig, devices[0])
    rig.control(value is None, "with the wire released the read fails", value)
