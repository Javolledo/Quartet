"""T7: six stock drivers at once. First examples/linux_board/pi/check.py, then the counts of PLAN.md.
Negative control: with H5 released, only the DHT11 fails."""
import random
import re
import threading

import linux_board
from rig import ROOT
from t0_load import PYTHONPATH

LIMIT = 420
WIRES = "J2=uio0,K2=uio1,J5=uio2,H5=uio3"
KERNEL_ERROR = re.compile(r"(?i)(i2c|w1[_ -]|onewire|at24|lm75|ds1307).*(error|fail|timeout|timed out|crc)")


def example(rig):
    """check.py as PLAN.md runs it, except that its programs are built for the clock of the card (check_at_hz.py)."""
    hz, before = rig.card.hz, rig.overlays()
    rig.close_card()
    rig.undo(rig.close_card)
    env = {"PYTHONPATH": PYTHONPATH, "QUARTET_WIRES": WIRES, "QUARTET_HZ": str(hz)}
    status, text = rig.pi.run(["python3", str(ROOT / "fpga/acorn/pi/check_at_hz.py"), "--link", "acorn:link", "--seed",
                               "6001"], timeout=rig.size(150, 60), env=env)
    for line in text.strip().splitlines():
        rig.info("check.py: " + line)
    rig.check(status == 0, "examples/linux_board/pi/check.py exits 0", "exit %d" % status)
    rig.check(rig.overlays() == before, "and it leaves the overlays as they were (not in PLAN.md)", rig.overlays())
    rig.release_all()                           # it leaves them connected


class Reads(threading.Thread):
    """One driver read again and again beside the others. .good of .count were right."""

    def __init__(self, count, read, want, pause=None):
        super().__init__(daemon=True)
        self.count, self.read, self.want, self.pause = count, read, want, pause
        self.good, self.failed, self.wrong = 0, 0, []

    def run(self):
        for _ in range(self.count):
            try:
                value = self.read()
            except Exception as error:          # noqa: BLE001 - a failed read is a result
                value = None
                if not self.pause:                  # a driver with retries of its own: an error is already too much
                    self.wrong.append(str(error))
            if value == self.want:
                self.good += 1
            elif value is None:
                self.failed += 1
            else:
                self.wrong.append(value)
            if self.pause:
                self.pause()


def test(rig):
    rig.uart_pins_free()
    rig.inputs(3, 4)
    example(rig)

    setup = linux_board.load(rig, ("i2c", "ds18b20", "dht11"))
    link = rig.card.link
    rng = random.Random(6001)
    memory = rng.randbytes(256)
    celsius, deep = rng.randrange(-100, 250) / 2, rng.randrange(-440, 1000) / 8
    humidity, warm = rng.randrange(20, 91), rng.randrange(0, 51)
    setup.lm75(link).set_temp(celsius)
    setup.ds18b20(link).set_temp(deep)
    setup.dht11(link).set(humidity, warm)
    mark = rig.mark()
    eeprom, hwmon, rtc = linux_board.i2c_drivers(rig)
    thermometer = linux_board.one_wire(rig)[0]
    iio = linux_board.dht11(rig)
    rig.pi.write(eeprom, memory)
    rig.sh("hwclock", "-f", "/dev/" + rtc.rsplit("/", 1)[1], "--set", "--date=2027-01-01 12:00:00")

    reads, sensor_reads = rig.size(100, 3), rig.size(20, 3)
    threads = [Reads(reads, lambda: rig.pi.read(eeprom), memory),
               Reads(reads, lambda: rig.number(hwmon + "/temp1_input"), round(1000 * celsius)),
               Reads(reads, lambda: linux_board.read_w1(rig, thermometer), round(1000 * deep)),
               Reads(sensor_reads, lambda: linux_board.read_dht(rig, iio), (1000 * humidity, 1000 * warm),
                     pause=lambda: rig.pi.sleep(2.1))]                  # the driver keeps a value for 2 s
    start, clock = rig.pi.now(), rig.number(rtc + "/since_epoch")
    for thread in threads:
        thread.start()
    rig.pi.sleep(rig.size(60, 5))
    advance, passed = rig.number(rtc + "/since_epoch") - clock, rig.pi.now() - start
    for thread in threads:
        thread.join(240)
    rig.check(abs(advance - passed) <= 2, "the DS1307 advances %d s within 2 s" % round(passed), advance)
    for name, thread in zip(("memory", "temperature", "1-Wire thermometer"), threads):
        rig.check(thread.good == reads, "%d of %d reads of the %s are correct" % (reads, reads, name), thread.good)
    sensor = threads[3]
    least = sensor_reads * 9 // 10
    rig.check(sensor.good >= least and not sensor.wrong,
              "of %d reads of the DHT11 at least %d succeed and none is wrong" % (sensor_reads, least),
              "%d good, %d failed, wrong %s" % (sensor.good, sensor.failed, sensor.wrong[:3]))
    errors = [line for line in rig.kernel_since(mark) if KERNEL_ERROR.search(line)]
    rig.check(not errors, "no I2C or 1-Wire error in the kernel log", errors[:3])

    rig.release("H5")
    rig.pi.sleep(2.1)
    seen = {"memory": rig.pi.read(eeprom) == memory,
            "temperature": rig.number(hwmon + "/temp1_input") == round(1000 * celsius),
            "1-Wire": linux_board.read_w1(rig, thermometer) == round(1000 * deep),
            "DHT11": linux_board.read_dht(rig, iio) is not None}
    rig.control(seen == {"memory": True, "temperature": True, "1-Wire": True, "DHT11": False},
                "with H5 released the reads fail for the DHT11 only", seen)
