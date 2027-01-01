#!/usr/bin/env python3
"""End-to-end verification script for a real Raspberry Pi 5 wired to Quartet on an FPGA.

Uses only the Python 3 standard library and stock Raspberry Pi OS tools (dtoverlay, modprobe,
hwclock, ir-keytable). Exercises all six Linux kernel drivers through their standard interfaces:
  - I2C (i2c-gpio):   at24 (eeprom/nvmem), lm75 (hwmon), rtc-ds1307 (/dev/rtcN + nvmem)
  - 1-Wire (w1-gpio): w1_therm (DS18B20 via /sys/bus/w1/devices/28-*/w1_slave)
  - Hot-swap slot:    dht11 (/sys/bus/iio/devices/iio:device*) <-> gpio-ir (ir-keytable / /dev/lircN)

Because the FPGA host bridge (JTAG/SPI) is provided separately, pass --link module:factory
returning a quartet.link.Link, or --kernel-only if the chip is already loaded from another host.
"""
import argparse
import glob
import importlib
import os
import random
import re
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOARD_DIR = HERE.parent
REPO_ROOT = BOARD_DIR.parent.parent
for path in (str(BOARD_DIR), str(REPO_ROOT / "sw")):
    if path not in sys.path:
        sys.path.insert(0, path)

import board as lb
from quartet import isa


def run_cmd(cmd, *, check=True, capture=False):
    return subprocess.run(cmd, check=check, text=True,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.PIPE if capture else subprocess.DEVNULL)


def wait_for_glob(pattern, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[0]
        time.sleep(0.1)
    raise TimeoutError(f"timed out waiting for {pattern}")


def load_link(spec):
    """Loads a quartet.link.Link from 'module.path:callable'."""
    mod_name, fn_name = spec.split(":", 1)
    return getattr(importlib.import_module(mod_name), fn_name)()


class OverlayManager:
    """Loads and removes Raspberry Pi runtime Device Tree overlays."""

    def __init__(self, bus, sda, scl, w1_pin, slot_pin):
        self.bus, self.sda, self.scl, self.w1_pin, self.slot_pin = bus, sda, scl, w1_pin, slot_pin
        self.loaded = []

    def add(self, name, *params):
        run_cmd(["dtoverlay", name, *params])
        self.loaded.append(name)

    def remove(self, name):
        for loaded in re.findall(r"^\s*\d+:\s+([\w-]+)", run_cmd(["dtoverlay", "-l"], capture=True).stdout, re.M):
            if loaded in (name, name + "-pi5"):     # a Pi 5 loads w1-gpio under the name w1-gpio-pi5
                run_cmd(["dtoverlay", "-r", loaded], check=False)
        if name in self.loaded:
            self.loaded.remove(name)

    def setup_base(self):
        for mod in ("i2c-gpio", "at24", "lm75", "rtc-ds1307", "w1-gpio", "w1_therm", "dht11",
                    "gpio-ir-recv", "ir-nec-decoder"):
            run_cmd(["modprobe", mod], check=False)
        self.add("i2c-gpio", f"i2c_gpio_sda={self.sda}", f"i2c_gpio_scl={self.scl}",
                 "i2c_gpio_delay_us=10", f"bus={self.bus}")
        bus_dir = Path(wait_for_glob(f"/sys/bus/i2c/devices/i2c-{self.bus}"))
        for name, addr in (("24c02", lb.ADDR_AT24), ("lm75", lb.ADDR_LM75), ("ds1307", lb.ADDR_DS1307)):
            (bus_dir / "new_device").write_text(f"{name} 0x{addr:02x}\n")
        self.add("w1-gpio", f"gpiopin={self.w1_pin}")
        self.add("dht11", f"gpiopin={self.slot_pin}")

    def cleanup(self):
        bus_dir = Path(f"/sys/bus/i2c/devices/i2c-{self.bus}")
        if (bus_dir / "delete_device").exists():
            for addr in (lb.ADDR_AT24, lb.ADDR_LM75, lb.ADDR_DS1307):
                try:
                    (bus_dir / "delete_device").write_text(f"0x{addr:02x}\n")
                except OSError:
                    pass
        for name in list(reversed(self.loaded)):
            self.remove(name)


def read_w1_temp_mc(w1_slave_path):
    text = Path(w1_slave_path).read_text()
    lines = text.strip().splitlines()
    if len(lines) < 2 or not lines[0].endswith("YES"):
        raise RuntimeError(f"bad w1_slave CRC: {text!r}")
    m = re.search(r"t=(-?\d+)", lines[1])
    if not m:
        raise RuntimeError(f"no temperature in w1_slave: {text!r}")
    return int(m.group(1))


def read_iio_dht11(iio_dir):
    """Reads humidity (milli-%) and temperature (milli-C), retrying transient -EIO/-ETIMEDOUT once."""
    for attempt in range(3):
        try:
            hum = int((Path(iio_dir) / "in_humidityrelative_input").read_text().strip())
            temp = int((Path(iio_dir) / "in_temp_input").read_text().strip())
            return hum, temp
        except OSError:
            if attempt == 2:
                raise
            time.sleep(0.5)


def capture_nec_scancode(rc_dev, trigger_fn, timeout=3.0):
    """Captures one NEC scancode via ir-keytable -t while trigger_fn() fires the IR frame."""
    run_cmd(["ir-keytable", "-s", rc_dev, "-p", "nec"], check=False)
    proc = subprocess.Popen(["ir-keytable", "-s", rc_dev, "-t"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(0.2)
        trigger_fn()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            ready, _, _ = select.select([proc.stdout], [], [], max(0.05, end - time.monotonic()))
            if not ready:
                continue
            line = proc.stdout.readline()
            if not line:
                break
            m = re.search(r"scancode\s*=\s*0x([0-9a-fA-F]+)", line)
            if m:
                return int(m.group(1), 16)
        raise TimeoutError("no NEC scancode received by ir-keytable")
    finally:
        proc.terminate()
        proc.wait(timeout=2)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bus", type=int, default=3, help="i2c-gpio bus number (default 3)")
    ap.add_argument("--i2c-sda", type=int, default=14, help="BCM GPIO for I2C SDA (default 14)")
    ap.add_argument("--i2c-scl", type=int, default=15, help="BCM GPIO for I2C SCL (default 15)")
    ap.add_argument("--w1", type=int, default=3, help="BCM GPIO for 1-Wire DQ (default 3, 1.8k pull-up)")
    ap.add_argument("--slot", type=int, default=4, help="BCM GPIO for DHT11/IR slot (default 4)")
    ap.add_argument("--link", default=None, help="Python 'module:factory' returning quartet.link.Link")
    ap.add_argument("--kernel-only", action="store_true", help="skip host SPI loading (chip pre-loaded)")
    ap.add_argument("--seed", type=int, default=2027, help="PRNG seed for EEPROM/NVRAM patterns")
    args = ap.parse_args()

    if not args.kernel_only and not args.link:
        ap.error("provide --link module:factory or --kernel-only")
    if os.geteuid() != 0:
        ap.error("run as root (sudo) so dtoverlay, sysfs new_device, and hwclock work")

    rng = random.Random(args.seed)
    print(f"seed={args.seed} bus=i2c-{args.bus} sda=GPIO{args.i2c_sda} scl=GPIO{args.i2c_scl} "
          f"w1=GPIO{args.w1} slot=GPIO{args.slot}")

    link = None if args.kernel_only else load_link(args.link)
    setup = lb.build(("i2c", "ds18b20", "dht11"))
    if link:
        setup.board.plan().apply(link)

    ov = OverlayManager(args.bus, args.i2c_sda, args.i2c_scl, args.w1, args.slot)
    failures = 0

    def record(name, fn):
        nonlocal failures
        try:
            detail = fn()
            print(f"PASS  {name}: {detail}")
        except Exception as exc:
            failures += 1
            print(f"FAIL  {name}: {exc}")

    try:
        ov.setup_base()
        bus = args.bus
        eeprom_path = wait_for_glob(f"/sys/bus/i2c/devices/{bus}-0050/eeprom")
        hwmon_dir = wait_for_glob(f"/sys/bus/i2c/devices/{bus}-0048/hwmon/hwmon*")
        rtc_sys = wait_for_glob(f"/sys/bus/i2c/devices/{bus}-0068/rtc/rtc*")
        rtc_dev = f"/dev/{Path(rtc_sys).name}"
        rom_hex = lb.ds18b20_rom()
        w1_id = f"{rom_hex[0]:02x}-{rom_hex[6:0:-1].hex()}"
        w1_dir = wait_for_glob(f"/sys/bus/w1/devices/{w1_id}", 25.0)     # Linux searches every 10 s
        w1_slave = f"{w1_dir}/w1_slave"
        iio_dir = wait_for_glob("/sys/bus/iio/devices/iio:device*")

        # 1. AT24 24C02 EEPROM
        def chk_at24():
            pat = bytes(rng.randrange(256) for _ in range(64))
            with open(eeprom_path, "r+b", buffering=0) as f:
                f.seek(0x20)
                f.write(pat)
                f.seek(0x20)
                got = f.read(64)
            assert got == pat, "kernel readback mismatch"
            if link:
                assert setup.at24(link).read(0x20, 64) == pat, "chip memory mismatch"
            return "64 B write/read matched"

        # 2. LM75 thermometer
        def chk_lm75():
            temps = (24.5, -10.5) if link else (24.5,)
            for t in temps:
                if link:
                    setup.lm75(link).set_temp(t)
                got = int((Path(hwmon_dir) / "temp1_input").read_text().strip())
                assert got == round(t * 1000), f"expected {round(t*1000)}, got {got}"
            (Path(hwmon_dir) / "temp1_max").write_text("35000\n")
            (Path(hwmon_dir) / "temp1_max_hyst").write_text("30500\n")
            assert int((Path(hwmon_dir) / "temp1_max").read_text().strip()) == 35000
            assert int((Path(hwmon_dir) / "temp1_max_hyst").read_text().strip()) == 30500
            return f"temp={temps} C, max/hyst verified"

        # 3. DS1307 RTC + 56-byte NVRAM
        def chk_ds1307():
            run_cmd(["hwclock", "-f", rtc_dev, "--set", "--date=2027-01-01 12:00:00"])
            t0 = int((Path(rtc_sys) / "since_epoch").read_text().strip())
            time.sleep(3.1)
            t1 = int((Path(rtc_sys) / "since_epoch").read_text().strip())
            dt = t1 - t0
            assert 2 <= dt <= 4, f"RTC ticked {dt} s in 3.1 s"
            nv_hits = glob.glob(f"/sys/bus/i2c/devices/{bus}-0068/*nvmem*/nvmem")
            if nv_hits:
                nv = bytes(rng.randrange(256) for _ in range(56))
                Path(nv_hits[0]).write_bytes(nv)
                assert Path(nv_hits[0]).read_bytes()[:56] == nv, "DS1307 NVRAM mismatch"
            return f"{rtc_dev} ticked +{dt} s in 3.1 s"

        # 4. DS18B20 1-Wire thermometer
        def chk_ds18b20():
            ext_p = Path(w1_dir) / "ext_power"
            if ext_p.exists():
                assert ext_p.read_text().strip() == "1", "expected ext_power=1"
            temps = (23.25, -10.125) if link else (23.25,)
            for t in temps:
                if link:
                    setup.ds18b20(link).set_temp(t)
                got = read_w1_temp_mc(w1_slave)
                assert got == round(t * 1000), f"expected {round(t*1000)}, got {got}"
            return f"{w1_id} temp={temps} C, CRC YES"

        # 5. DHT11 sensor
        def chk_dht11():
            if link:
                setup.dht11(link).set(55, 23)
            hum, temp = read_iio_dht11(iio_dir)
            assert (hum, temp) == (55000, 23000), f"got {(hum, temp)}"
            if link:
                time.sleep(2.2)             # past DHT11_DATA_VALID_TIME (2 s)
                setup.dht11(link).set(48, 27)
                hum2, temp2 = read_iio_dht11(iio_dir)
                assert (hum2, temp2) == (48000, 27000), f"got {(hum2, temp2)}"
            return "55%/23C and 48%/27C matched"

        # 6. Live replacement DHT11 -> NEC IR -> DHT11 while I2C and 1-Wire stay busy
        def chk_live_swap():
            if not link:
                return "skipped (needs --link to reprogram chip slot)"
            nonlocal setup
            stop = threading.Event()
            bg_errors = []
            bg_counts = {"i2c": 0, "w1": 0}
            setup.lm75(link).set_temp(26.5)
            setup.ds18b20(link).set_temp(21.75)

            def i2c_worker():
                while not stop.is_set():
                    try:
                        t = int((Path(hwmon_dir) / "temp1_input").read_text().strip())
                        if t != 26500:
                            bg_errors.append(f"lm75={t}")
                        _ = int((Path(rtc_sys) / "since_epoch").read_text().strip())
                        bg_counts["i2c"] += 1
                    except Exception as exc:
                        bg_errors.append(f"i2c:{exc}")

            def w1_worker():
                while not stop.is_set():
                    try:
                        t = read_w1_temp_mc(w1_slave)
                        if t != 21750:
                            bg_errors.append(f"w1={t}")
                        bg_counts["w1"] += 1
                    except Exception as exc:
                        bg_errors.append(f"w1:{exc}")

            threads = [threading.Thread(target=fn, daemon=True) for fn in (i2c_worker, w1_worker)]
            for th in threads:
                th.start()
            try:
                # Swap DHT11 -> NEC IR
                ov.remove("dht11")
                t0 = time.monotonic()
                ir_setup = lb.replace(setup, "ir")
                ir_setup.board.plan(previous=setup.board).apply(link, longest=16)
                dt_to_ir = (time.monotonic() - t0) * 1000.0
                setup = ir_setup
                ov.add("gpio-ir", f"gpio_pin={args.slot}")
                rc_dev = Path(wait_for_glob("/sys/class/rc/rc*")).name
                for addr, cmd in ((0x04, 0x08), (0x12, 0x34)):
                    got = capture_nec_scancode(rc_dev, lambda a=addr, c=cmd: setup.ir(link).send(a, c))
                    assert got == ((addr << 8) | cmd), f"IR got 0x{got:04x}, expected 0x{(addr<<8)|cmd:04x}"

                # Swap NEC IR -> DHT11
                ov.remove("gpio-ir")
                t1 = time.monotonic()
                dht_setup = lb.replace(setup, "dht11", humidity=42, temp=29)
                dht_setup.board.plan(previous=setup.board).apply(link, longest=16)
                dt_to_dht = (time.monotonic() - t1) * 1000.0
                setup = dht_setup
                ov.add("dht11", f"gpiopin={args.slot}")
                iio2 = wait_for_glob("/sys/bus/iio/devices/iio:device*")
                hum, temp = read_iio_dht11(iio2)
                assert (hum, temp) == (42000, 29000), f"after swap-back got {(hum, temp)}"
            finally:
                stop.set()
                for th in threads:
                    th.join(timeout=5)

            assert not bg_errors, f"background errors during swap: {bg_errors[:5]}"
            assert bg_counts["i2c"] > 0 and bg_counts["w1"] > 0, f"no background traffic: {bg_counts}"
            for c in range(2):
                err, err2 = link.read(c, isa.sys_address("ERR"), 2)
                assert err == 0 and err2 == 0, f"cluster {c} ERR={err:04x} ERR2={err2:04x}"
            assert link.read_word(isa.CHIP, isa.CHIP_HERR) == 0, "HERR non-zero"
            return (f"to_ir={dt_to_ir:.1f} ms, to_dht11={dt_to_dht:.1f} ms, "
                    f"bg_i2c={bg_counts['i2c']}, bg_w1={bg_counts['w1']}, 0 errors")

        for name, fn in (("at24", chk_at24), ("lm75", chk_lm75), ("rtc-ds1307", chk_ds1307),
                         ("w1_therm", chk_ds18b20), ("dht11", chk_dht11), ("live-swap", chk_live_swap)):
            record(name, fn)
    finally:
        ov.cleanup()

    print(f"SUMMARY: {6 - failures}/6 passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
