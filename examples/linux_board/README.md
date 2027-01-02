# One chip as a whole board for Linux

One Quartet chip acts as six standard peripherals on four wires to a Raspberry Pi 5, each driven by its stock Linux kernel driver. Five devices run at once across three groups and two clusters; the fourth wire swaps between a DHT11 sensor and a NEC infrared remote (program and eFPGA) in under 0.4 ms while Linux keeps using the other four devices without a single error or shifted clock edge.

## Devices and resources

| Device | Linux driver | Wire (Chip / Pi) | Cluster | Group | Threads | Line unit | eFPGA LUTs | Program words |
|---|---|---|---|---|---|---|---|---|
| LM75 thermometer (`0x48`) | `lm75` (`i2c-gpio`) | `uio0` SDA / GPIO14, `uio1` SCL / GPIO15 | 0 | 0 | 0 | 0 (`target_unit.v`) | 15/16 | 281 (shared I2C bus) |
| 24C02 EEPROM (`0x50`) | `at24` (`i2c-gpio`) | `uio0`, `uio1` | 0 | 0 | 0 | 0 (shared) | — | (shared, 256 B at `0x100`) |
| DS1307 RTC + NVRAM (`0x68`) | `rtc-ds1307` (`i2c-gpio`) | `uio0`, `uio1` | 0 | 0 | 0 + 2 | 0 (shared) | — | 248 (real-time calendar) |
| DS18B20 thermometer | `w1_therm` (`w1-gpio`) | `uio2` / GPIO3 | 1 | 0 | 0 | 0 (`ds18b20.v`) | 8/16 | 273 |
| DHT11 humidity/temp *(slot)* | `dht11` (IIO) | `uio3` / GPIO4 | 1 | 1 | 2 | 1 (`dht11.v`) | 5/16 | 80 |
| NEC IR remote *(slot)* | `gpio-ir-recv` + `ir-nec-decoder` | `uio3` / GPIO4 | 1 | 1 | 2 | 1 (`nec_tx.v`) | 7/16 | 55 |

All four wires are open-drain with pull-ups. Putting 1-Wire on GPIO3 uses the Raspberry Pi's onboard 1.8 kOhm pull-up (1-Wire `w1_read_bit` samples 9 us after release); `i2c-gpio` runs with `i2c_gpio_delay_us=10` (~50 kHz) so internal pull-ups on GPIO14/15 rise cleanly; GPIO4 is the default `dht11` pin and stays released high during hot-swap (the idle level of both DHT11 and active-low `gpio-ir-recv`).

## Live replacement

Replacing the slot swaps thread `(1, 2)` and line unit `(1, 1)` (including its 39 eFPGA words) with `longest=16` host bursts at 8 MHz SPI:

- **DHT11 -> NEC IR**: 122 host words, **0.342 ms**, 0 low glitches on `uio3`.
- **NEC IR -> DHT11**: 146 host words, **0.392 ms**, 0 low glitches on `uio3`.
- **Isolation (model)**: 9,394 I2C edges and 1,860 1-Wire edges — **0 ps difference** with and without both swaps, across `0`, `+100`, and `-100` ppm clock offsets.
- **Isolation (2-cluster RTL)**: 1,998 I2C edges and 68 1-Wire edges — **0 ps difference** with and without both swaps.

## How to verify

Prove the three new eFPGA line codes against the chip RTL (with spoiled-image negative tests):

```sh
PYTHONPATH=sw .venv/bin/python -B -m quartet.fabric examples/linux_board/ds18b20.v --prove --report --spoil
PYTHONPATH=sw .venv/bin/python -B -m quartet.fabric examples/linux_board/dht11.v --prove --report --spoil
PYTHONPATH=sw .venv/bin/python -B -m quartet.fabric examples/linux_board/nec_tx.v --prove --report --spoil
```

Check the board plan and hot-swap write counts:

```sh
PYTHONPATH=sw .venv/bin/python -B examples/linux_board/board.py
```

Run all 11 protocol tests on the C++ chip model (each device alone, all together with jitter and +/-100 ppm, live swaps in both directions, picosecond edge comparison, and 6 planted-fault negative controls):

```sh
.venv/bin/python -B verif/bench/run.py examples/linux_board
```

Compare every staying wire edge in two parallel simulators (model, or full 2-cluster RTL):

```sh
.venv/bin/python -B examples/linux_board/edges.py
CHIP=rtl CLUSTERS=2 .venv/bin/python -B examples/linux_board/edges.py
```

## Pre-registered pass conditions for the real Raspberry Pi 5 run

Run on a Raspberry Pi 5 wired to Quartet on the FPGA (passing the host SPI/JTAG bridge via `--link module:factory`):

```sh
sudo python3 examples/linux_board/pi/check.py --link my_fpga_bridge:make_link --seed 2027
```

The real hardware run passes if and only if **all 6 checks print `PASS` (`SUMMARY: 6/6 passed, 0 failed`)**:

1. `at24`: 64 seeded random bytes written via `/sys/bus/i2c/devices/3-0050/eeprom` read back identically through Linux and through `At24Host.read`.
2. `lm75`: `temp1_input` reads `24500` (+24.5 C) and `-10500` (-10.5 C) after host updates; `temp1_max` (`35000`) and `temp1_max_hyst` (`30500`) round-trip.
3. `rtc-ds1307`: `hwclock -f /dev/rtcN --set` succeeds, `since_epoch` advances by `3 +/- 1` s over a 3.1 s sleep, and 56 NVRAM bytes round-trip.
4. `w1_therm`: kernel discovers `28-ab8967452301` (it writes the serial number backwards), reports `ext_power=1`, and `w1_slave` reports `YES` CRC with `t=23250` (+23.25 C) and `t=-10125` (-10.125 C).
5. `dht11`: IIO reads `(55000, 23000)` and, after >2 s cache expiry, `(48000, 27000)`.
6. `live-swap`: while background threads continuously read `lm75`, `rtc-ds1307`, and `w1_therm` through the kernel, swapping `dht11` -> `gpio-ir` decodes NEC scancodes `0x0408` and `0x1234` via `ir-keytable`, swapping back to `dht11` reads `(42000, 29000)`, background kernel errors = 0, and chip `ERR = ERR2 = HERR = 0`.

## Result on real boards

On 1 January 2027, with the chip in an FPGA at 30 MHz and a Raspberry Pi 5 (kernel 6.12), on two boards: **6/6 passed** on both. Then 100 reads of each device, ten live swaps and a minute of the clock, without an error.
The conditions, the runs and what went wrong before are in [`fpga/acorn/PLAN.md`](../../fpga/acorn/PLAN.md) (T6, T7 and T8a).

The first search of the 1-Wire thermometer fails about 3 times in 1,000, because `w1-gpio` counts the time of each bit in software and an interrupt makes a bit longer. Linux searches again 10 s later, and `check.py` waits for that.
`modprobe wire disable_irqs=1` before the overlay avoids it.

## Not checked here

- Gate-level netlist (`CHIP=gates`) was not run for this folder.
