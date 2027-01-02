"""examples/linux_board on the four wires with the stock drivers: what T6, T7 and T8a share."""
import re

import board as lb
from rig import Failed

W1 = "/sys/bus/w1/devices/28-*"
MASTER = "/sys/bus/w1/devices/w1_bus_master*/w1_master_search"
IIO = "/sys/bus/iio/devices/iio:device*"
BUS = 3


def load(rig, names, more=None):
    """The programs built for the clock of the card, and their wires. more(board, hz) adds to them."""
    rig.fresh()
    setup = lb.build(names, hz=rig.card.hz)
    if more:
        more(setup.board, rig.card.hz)
    rig.load(("linux",) + tuple(names), setup.board)
    if "i2c" in names:
        rig.connect("J2", "uio0")               # GPIO14, SDA
        rig.connect("K2", "uio1")               # GPIO15, SCL
    rig.connect("J5", "uio2")                   # GPIO3, 1-Wire
    if "dht11" in names:
        rig.connect("H5", "uio3")               # GPIO4, DHT11 or infrared
    return setup


def one_wire(rig, count=1):
    """Folder of the thermometer; exactly one has to appear."""
    rig.modprobe("w1-gpio", "w1_therm")
    rig.overlay("w1-gpio", "gpiopin=3")
    rig.wait("1-Wire thermometer", lambda: len(rig.pi.glob(W1)) >= count, 30)
    return rig.pi.glob(W1)


def no_search(rig):
    """Linux looks for new thermometers every 10 s. Not any more, until the overlay goes: a search between two orders fills the recording."""
    for path in rig.pi.glob(MASTER):
        rig.pi.write(path, "0\n")


def read_w1(rig, folder):
    """Millidegrees, or None if the read fails or its CRC is wrong."""
    try:
        text = rig.pi.read(folder + "/w1_slave").decode()
    except OSError:
        return None
    found = re.search(r"crc=\w\w YES\n.*t=(-?\d+)", text)
    return int(found[1]) if found else None


def i2c_drivers(rig):
    """at24, lm75 and rtc-ds1307 on GPIO14 and 15. Returns the eeprom file, the hwmon folder and the rtc folder."""
    rig.modprobe("at24", "lm75", "rtc-ds1307")
    rig.i2c_bus(sda=14, scl=15, bus=BUS)
    folders = [rig.i2c_device(kind, address) for kind, address in
               (("24c02", lb.ADDR_AT24), ("lm75", lb.ADDR_LM75), ("ds1307", lb.ADDR_DS1307))]
    rig.wait("eeprom file", lambda: rig.pi.exists(folders[0] + "/eeprom"))
    hwmon = rig.wait("hwmon of the lm75", lambda: rig.pi.glob(folders[1] + "/hwmon/hwmon*"))[0]
    rtc = rig.wait("rtc of the ds1307", lambda: rig.pi.glob(folders[2] + "/rtc/rtc*"))[0]
    return folders[0] + "/eeprom", hwmon, rtc


def dht11(rig):
    """Loads the overlay and returns the folder of the new IIO device."""
    rig.modprobe("dht11")
    before = set(rig.pi.glob(IIO))              # a Pi 5 may have other IIO devices
    rig.overlay("dht11", "gpiopin=4")
    return rig.new("IIO device of the dht11", IIO, before)


def read_dht(rig, folder):
    """(milli-percent, millidegrees), or None if the driver reports an error."""
    try:
        return (rig.number(folder + "/in_humidityrelative_input"), rig.number(folder + "/in_temp_input"))
    except OSError:
        return None
