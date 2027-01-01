"""Which captures of sigrok-dumps are played, on which pins and with which settings, and why the others are not.

The rules go by the path, and the settings by the README next to each capture. Where there is no README the rate was
measured on the wire and the case says so.

    python -B verif/captures/catalogue.py CLONE      # count a clone of sigrok-dumps at COMMIT, write manifest.tsv
"""
from collections import Counter, namedtuple
import hashlib
from pathlib import Path
import re
import sys

COMMIT = "0ad13477abc959d37fc9a5acbd23901c371c9c76"
MANIFEST = Path(__file__).with_name("manifest.tsv")

# name: unique, and what the run filter matches. channels: {role: probe name in the capture}
Case = namedtuple("Case", "name path protocol channels settings")

SLOW = "below 7,400 baud, the slowest of the UART program"
FEW = "under 4 samples per bit"
FAST = "SPI clock above the 5 MHz of the target"
OTHER = "no program of ours that only listens"


# Flash captures that examples/spi_tap can follow: one data line, 8.8 MHz at most, 4 samples per bit. They are played a
# second time with the tap in the wire of MISO. The mode is 0: the clock is low when the select falls
TAPPED = ("spi/spiflash/adesto_at25sf041/adesto_at25sf041.sr",
          "spi/spiflash/adesto_at45db161e/adesto_at45db161e_basic.sr")


def tapped(path):
    if path not in TAPPED:
        return []
    probes = ("CS", "CLK", "MOSI", "MISO") if "45db" in path else ("cs", "clk", "mosi", "miso")
    return [Case(path[:-3] + ":tap", path, "tap", dict(zip(("cs", "sck", "mosi", "miso"), probes)), dict(mode=0))]


def uart(path, baud, fmt, *probes, note=""):
    """One case per direction: the chip has one receiver."""
    stem = path[:-3]
    ends = [probe.split()[-1] for probe in probes]
    if len(set(ends)) < len(ends):                              # two boards, each with a TX and an RX
        ends = [probe.replace(" ", "_").replace("/", "-") for probe in probes]
    return [Case(f"{stem}:{end}" if len(probes) > 1 else stem, path, "uart", {"rx": probe},
                 dict(baud=baud, fmt=fmt, note=note)) for probe, end in zip(probes, ends)]


def spi(path, mode, cs, sck, mosi, note=""):
    return [Case(path[:-3], path, "spi", {"cs": cs, "sck": sck, "mosi": mosi}, dict(mode=mode, note=note))]


def _uart(path):
    name = path.rsplit("/", 1)[1][:-3]
    inferred = "no README: rate measured on the wire"
    if "/hello_world/" in path:
        fmt, baud = name.split("_")[2], int(name.split("_")[3])
        return SLOW if baud < 7400 else uart(path, baud, fmt, "TX")
    if "/counter/" in path:
        fmt = name.split("_")[3]
        return uart(path, 19200, fmt, "tx") if fmt[0] in "78" else "5, 6 or 9 data bits"
    if "/errors/ampel64" in path:
        return SLOW
    if "/errors/glitch" in path:                                    # only the wire that moves is kept, see fetch.py
        return uart(path, 115200, "8n1", "RX", "TX", note=inferred)
    if "/flow_control/" in path:
        return uart(path, 115200, "8n1", "RX", note=inferred)
    if "/from_analog/" in path:
        return "analog samples, not a logic capture"
    if "/gps/" in path:
        return uart(path, 9600, "8n1", "TX")
    if "/kern_" in path:
        if "9600_8o2" not in name:
            return SLOW                                             # 1,200 baud, the default of the scale
        return uart(path, 9600, "8o2", "RX")
    if "/maxim_" in path:
        return uart(path, 57600, "8n1", "MAX3232E DIN1")           # DOUT1 is the inverted RS-232 side
    if "/midi/rockband" in path:
        return uart(path, 31250, "8n1", "RX")
    if "/midi/" in path:
        return FEW                                                  # 100 kHz for 31,250 baud
    if "/brainchild" in path:
        return uart(path, 19200, "8n1", "0", "1", note="rate not in the README: measured on the wire")
    if "/flowmeter/" in path:
        return uart(path, 9600, "8n1", "RXTX", note=inferred)
    if "/wizmodbus/" in path:
        return uart(path, 9600, "8n1", "RX", "TX", note=inferred)
    if "/nfc/" in path:
        return uart(path, 115200, "8n1", "RX", "TX", note="README says 106000: that is the radio, the wire has 115200")
    if "/sender_and_receiver/" in path:
        return uart(path, 115200, "8n1", "Recv PAN1321/FTDI TX", "Recv PAN1321/FTDI RX", "Sender PAN1321 TX",
                    "Sender PAN1321 RX")
    if "/panasonic_pan1321/" in path:
        return uart(path, 115200, "8n1", "TX") if "triggered" in name else uart(path, 115200, "8n1", "TX", "RX")
    if "/rxtx_overlapped/" in path:
        return uart(path, 115200, "8n1", "RX", "TX", note=inferred)
    if "/toim4243/" in path:
        return uart(path, 57600, "8n1", "TOIM4243 RD_232", "Receiver RX")
    if "/tondaj" in path:
        return uart(path, 9600, "8e1", "RX", "TX")
    if "/trekstor" in path:
        return uart(path, 115200, "8n1", "TX")
    if "/unitsize/" in path:
        return uart(path, 115200, "8n1", "A0" if "_a0_" in name else "B4", note="rate from the file name")
    if "/uni-t_ut61e/" in path:
        return uart(path, 19200, "7o1", "SDO", note=inferred)
    if "/amulet_lcd/" in path:
        return uart(path, 115200, "8n1", "Pin 1", "Pin 3")
    if re.search(r"/(cyrustek|uni-t_ut-d04|v_and_a|voltcraft)", path):
        return SLOW                                                 # 2,400 baud
    raise ValueError(f"no rule for {path}")


def _spi(path):
    name = path.rsplit("/", 1)[1][:-3]
    if "/adf4351/" in path:
        return spi(path, 0, "CS#", "CLK", "MOSI")
    if "/adns5020/" in path:
        return spi(path, 3, "NCS", "SCK", "SDIO")
    if "/adxl345/" in path:
        return spi(path, 3, "3", "0", "1")
    if "/allmodes/" in path:
        if "csactivehigh" in name:
            return "chip select active high"
        if "lsbfirst" in name:
            return "LSB first"
        if "cpol0_cpha0" in name:
            return spi(path, 0, "CS#", "CLK", "MOSI")
        if "cpol1_cpha1" in name:
            return spi(path, 3, "CS#", "CLK", "MOSI")
        return "SPI mode 1 or 2"
    if "/spi_atmega32/" in path:
        mode = {"00": 0, "11": 3}.get(name[-2:])
        return "SPI mode 1 or 2" if mode is None else spi(path, mode, "0", "2", "1")
    if "/max7219/" in path:
        return spi(path, 0, "CS#", "CLK", "MOSI", note="clock under the 50 kHz that the target states")
    if "/mrf24j40/ecg/" in path:
        return spi(path, 0, "CS#", "SCK", "SDI")
    if "at45db161e" in path:
        return spi(path, 0, "CS", "CLK", "MOSI")
    if "/ssi32_bananapi" in path:
        return spi(path, 0, "CS#", "CLK", "MOSI")
    if re.search(r"/(ad7920|ltc2422)/", path):
        return "the controller only reads: no data to take"
    if re.search(r"/(ade7758|nes_gamepad)/", path):
        return "no chip select"
    if "/x2444m/" in path:
        return "chip select active high"
    if re.search(r"/(sqi|spiflash_dualio|dualspi|quadspi)/|esp32_|0xbb_", path):
        return "two or four data lines"
    if re.search(r"/cc1101/|/max3420e_.xtouch|/max7301/|/ssi32_watchdog", path):
        return spi(path, 0, "CS#" if "xtouch" in path or "ssi32" in path else "CS", "CLK", "MOSI")
    if re.search(r"/(enc28j60|max3420e|wordwidths|adesto_at25sf041|fidelix_fm25q32)", path):
        return FAST
    if re.search(r"/(sensormote|macronix_mx25l1605d|mx25l1605d|winbond_w25q80d|nrf24l01)/", path):
        return FEW
    if re.search(r"spi-count|/(nrf905|rfm12)/", path):
        return "wiring not described"
    raise ValueError(f"no rule for {path}")


# (SDA, SCL) of the captures that do not call them so. Where no README says which probe is which, the clock is the one
# that moves most
I2C_PROBES = {"edid/samsung": ("sda", "scl"), "attiny13_i2c": ("PB1/SDA", "PB2/SCL"), "atsha204a_snippet": ("D0", "D1"),
              "microsoft-wireless": ("1", "0"), "gigabyte_6vle": ("3", "0"), "hdcp/": ("D1", "D0"),
              "ltc2607": ("1", "0"), "melexis_mlx90614": ("7", "5"), "ds1307_500khz": ("DATA", "CLK")}


def _i2c(path):
    if "no_samplerate" in path:
        return "no sample rate in the file"
    if "scl_sda_analog" in path:
        return "analog samples, not a logic capture"
    if "ds1307_200khz" in path or "glasgow-firmware-flash" in path:
        return FEW
    if "trekstor_ebr30_a_i2c_120s" in path or "melexis_mlx90614_3600s" in path:
        return "over the size limit of the reader"
    sda, scl = next((pair for word, pair in I2C_PROBES.items() if word in path), ("SDA", "SCL"))
    # ltc2607 says 1 Hz in its file, and 500 kHz in its README
    settings = dict(samplerate=500_000) if "ltc2607" in path else {}
    return [Case(path[:-3], path, "i2c", {"sda": sda, "scl": scl}, settings)]


def classify(path):
    """(protocol of the table, cases or the reason to skip)"""
    top = path.split("/")[0]
    if path.startswith("uart/lin/"):
        return "LIN", [Case(path[:-3], path, "lin", {"bus": "LIN-Bus"}, dict(baud=19200))]
    if top == "uart":
        return "UART", _uart(path)
    if top == "dmx512":
        if "/500khz_" in path:
            return "UART (DMX512)", FEW
        return "UART (DMX512)", uart(path, 250000, "8n2", "DMX" if "dmx4all" in path else "DMX+")
    if top == "can":
        if "/can_fd/" in path:
            return "CAN", "CAN FD, which the controller does not speak"
        if "/nmea2000/" in path:
            return "CAN", FEW                                       # 500 kHz for 250 kbit/s
        return "CAN", [Case(path[:-3], path, "can", {"rx": "CAN_RX"}, dict(rate=125000))]
    if top == "ps2":
        probes = dict(data="Data", clk="Clock")
        return "PS/2", [Case(path[:-3], path, "ps2", probes, {})]
    if top == "spi":
        return "SPI target", _spi(path)
    if top == "i2c":
        return "I2C", _i2c(path)
    if top == "onewire":
        return "1-Wire", "the chip is the controller, it does not listen"
    if top == "usb":
        return "USB", "the chip is a device that has to answer"
    return "other protocols", OTHER


def manifest():
    """{path: sha256} of the captures that are played."""
    return dict(line.split("\t") for line in MANIFEST.read_text().splitlines())


def cases():
    result = []
    for path in manifest():
        one = classify(path)[1]
        result += ([] if isinstance(one, str) else one) + tapped(path)
    return result


def survey(clone):
    found, played, skipped, hashes = Counter(), Counter(), Counter(), {}
    for file in sorted(clone.rglob("*.sr")):
        path = file.relative_to(clone).as_posix()
        protocol, result = classify(path)
        found[protocol] += 1
        if isinstance(result, str):
            skipped[protocol, result] += 1
        else:
            played[protocol] += 1
        if not isinstance(result, str) or path in TAPPED:
            hashes[path] = hashlib.sha256(file.read_bytes()).hexdigest()
    MANIFEST.write_text("".join(f"{path}\t{digest}\n" for path, digest in sorted(hashes.items())))
    for protocol, count in found.most_common():
        why = ", ".join(f"{n} {reason}" for (p, reason), n in skipped.most_common() if p == protocol)
        print(f"{protocol}: {count} found, {played[protocol]} played. Skipped: {why or 'none'}")
    print(f"total {sum(found.values())} found, {sum(played.values())} played")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    survey(Path(sys.argv[1]))
