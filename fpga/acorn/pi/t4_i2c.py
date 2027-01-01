"""T4: the I2C target of examples/i2c under the drivers lm75 (T4a) and at24 (T4b). Negative control: address 0x51."""
import random

from i2c import I2cSensor, add
from quartet.board import Board

LIMIT = 300                                     # T4a alone waits 64 times 2 s


def target(rig, address):
    board = Board()
    add(board, role="target", threads=(0,), address=address, pins=("uio2", "uio3"), hz=rig.card.hz)
    rig.load(("target:%d" % address,), board)
    return I2cSensor(rig.card.link, thread=0)


def test(rig):
    rig.inputs(3, 4)
    rig.fresh()
    sensor = target(rig, 0x48)
    rig.connect("H5", "uio2")                   # GPIO4, SDA
    rig.connect("J5", "uio3")                   # GPIO3, SCL
    rig.modprobe("lm75", "at24")
    rig.i2c_bus(sda=4, scl=3)

    # T4a: lm75 reads the temperature that the host sets.
    folder = rig.i2c_device("lm75", 0x48)
    hwmon = rig.wait("hwmon of the lm75", lambda: rig.pi.glob(folder + "/hwmon/hwmon*"))[0]
    rng = random.Random(4001)
    count, good, first_bad = rig.size(64, 3), 0, None
    for _ in range(count):
        halves = rng.randrange(-110, 251)       # -55 to 125 degrees in steps of 0.5
        sensor.set(0, halves << 7 & 0xFFFF)
        rig.pi.sleep(2.05)
        got = rig.number(hwmon + "/temp1_input")
        good += got == 500 * halves
        if got != 500 * halves and first_bad is None:
            first_bad = "%d instead of %d" % (got, 500 * halves)
    rig.check(good == count, "T4a, seed 4001: %d temperatures equal in temp1_input" % count,
              "%d equal %s" % (good, first_bad or ""))
    rig.i2c_delete(0x48)

    # T4b: at24 writes and reads the same registers as a 24C02.
    sensor = target(rig, 0x50)
    folder = rig.i2c_device("24c02", 0x50)
    rig.wait("eeprom file of the at24", lambda: rig.pi.exists(folder + "/eeprom"))
    rounds = rig.size(10, 2)
    good = 0
    for seed in range(4002, 4002 + rounds):
        data = random.Random(seed).randbytes(256)
        rig.pi.write(folder + "/eeprom", data)
        by_driver, by_host = rig.pi.read(folder + "/eeprom"), sensor.read(0, 256)
        if by_driver == data and by_host == data:
            good += 1
        else:
            rig.info("seed %d: driver equal %s, host equal %s" % (seed, by_driver == data, by_host == data))
    rig.check(good == rounds, "T4b, seeds 4002 on: 256 bytes equal by the driver and by the host, %d times" % rounds,
              "%d times" % good)
    try:
        answer = rig.pi.i2c_read(3, 0x51)
    except OSError as error:
        rig.control(True, "a read of address 0x51 fails", str(error))
    else:
        rig.control(False, "a read of address 0x51 fails", answer)
