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


# Captures that are played a second time, with another program: {the protocol of those cases: its name in the table}
AGAIN = dict(tap="SPI tap", midi="MIDI", dmx_lamp="DMX512 lamp", nmea="NMEA 0183", modbus="Modbus RTU", max72xx="MAX7219",
             em4305="EM4305", listen="SPI listen")

# Flash captures that examples/spi_tap can follow: one data line, 8.8 MHz at most, 4 samples per bit. The tap is in the
# wire of MISO. The mode is 0: the clock is low when the select falls
TAPPED = ("spi/spiflash/adesto_at25sf041/adesto_at25sf041.sr",
          "spi/spiflash/adesto_at45db161e/adesto_at45db161e_basic.sr")

# Probes of the captures with a clock that is too fast for the target, and that examples/external_clock can follow:
# {part of the path: (select, clock, MOSI, MISO)}
LISTENED = {"/enc28j60/": ("CS", "CLK", "MOSI", "MISO"), "/max3420e/": ("CS#", "CLK", "MOSI", "MISO"),
            "/wordwidths/": ("CS#", "CLK", "MOSI", "MISO"),
            "/adesto_at25sf041/": ("cs", "clk", "mosi", "miso"), "/fidelix_fm25q32/cmd/": ("CS#", "CLK", "MOSI", "MISO")}


def again(path):
    """The cases of a capture with a second program."""
    first = classify(path)[1]
    if first == FAST and "/9bit_spi" not in path:               # there the select never moves
        probes = next(probes for part, probes in LISTENED.items() if part in path)
        extra = [Case(f"{path[:-3]}:listen", path, "listen", dict(zip(("cs", "sck", "mosi", "miso"), probes)),
                      dict(mode=0, frames=5000))]
        return extra + more(path)
    return more(path)


def more(path):
    def case(protocol, channels, **settings):
        return [Case(f"{path[:-3]}:{protocol}", path, protocol, channels, settings)]
    if path in TAPPED:
        probes = ("CS", "CLK", "MOSI", "MISO") if "45db" in path else ("cs", "clk", "mosi", "miso")
        return case("tap", dict(zip(("cs", "sck", "mosi", "miso"), probes)), mode=0)
    if "/midi/rockband" in path:
        return case("midi", {"rx": "RX"}, baud=31250, fmt="8n1")
    if path.startswith("dmx512/") and "/500khz_" not in path:
        return case("dmx_lamp", {"rx": "DMX" if "dmx4all" in path else "DMX+"}, baud=250000, fmt="8n2", frames=1700)
    if "/mtk3339/" in path:
        return case("nmea", {"rx": "TX"}, baud=9600, fmt="8n1", frames=1000)
    if "/wizmodbus/" in path:
        return case("modbus", {"rx": "RX", "tx": "TX"}, baud=9600, fmt="8n1")
    if "/flowmeter/" in path:
        return case("modbus", {"rx": "RXTX"}, baud=9600, fmt="8n1")
    if "/max7219/" in path:
        return case("max72xx", {"cs": "CS#", "sck": "CLK", "mosi": "MOSI"}, chips=4 if "4x" in path else 1)
    if path.endswith("em4305_write.sr"):
        return case("em4305", {"coil": "0"})
    return []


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


# ---- the other protocols: pulse_family, coded_family, clocked_family and the folders of one protocol

# Lamps that the chip takes the place of, pictures to play, and the order of the colours on the wire
LED_STRIPS = {"ws281x_rgbw": ("D0", 4, 300, "GRBW"), "ws281x_4ch": ("UNI1", 200, 8, "GRB"),
              "neopixel24": ("DATA_IN", 24, 300, "GRB")}


def one(path, protocol, wires, /, **settings):
    return [Case(path[:-3], path, protocol, wires, settings)]


def _ir(path):
    if "/sirc/" in path:
        return "SIRC", one(path, "sirc", {"ir": "IR"})
    if "/rc-6/" in path:
        return "RC-6", one(path, "rc6", {"ir": "IR"})
    if "/rc-5/" in path:
        toy = "IRToy " if "bogus" in path else "IR Toy "
        plain = one(path, "rc5", {"ir": toy + "IRRX"})
        light = Case(path[:-3] + ":carrier", path, "rc5", {"raw": toy + "IRDETECT", "ir": toy + "IRRX"}, {})
        return "RC-5", [*plain, light]                          # the program also takes the light with its carrier
    return "other protocols", OTHER


def _led(path):
    for word, (probe, lamps, frames, order) in LED_STRIPS.items():
        if word in path:
            cases = [Case(f"{path[:-3]}:{p}" if word == "ws281x_4ch" else path[:-3], path, "led", {"din": p},
                          dict(lamps=lamps, frames=frames, order=order))
                     for p in (("UNI1", "UNI2", "UNI3", "UNI4") if word == "ws281x_4ch" else (probe,))]
            return "WS2812, SK6812", cases
    return "other protocols", OTHER


def _rfid(path):
    if "/t55xx/" in path:
        if "t5557" in path:                                     # in three parts. The rest is the tag that is read
            return "T55xx", [Case(f"{path[:-3]}:{i}", path, "t55xx", {"coil": "1"}, dict(begin=begin, seconds=end))
                             for i, (begin, end) in enumerate(((1.3, 1.7), (1.7, 2.3), (2.3, 3.25)))]
        return "T55xx", one(path, "t55xx", {"coil": "0"})
    return "EM4100", one(path, "em4100", {"data": "1" if "copier" in path else "RFID"})


def _am230x(path):
    probe = "RHT_IO" if "rht03" in path else "SDA"
    if re.search(r"delay0us_50ms_low|delay2000us_[1235]00us_low|_triggered", path):
        return "AM2302, DHT11", "the sensor does not answer"
    return "AM2302, DHT11", one(path, "am230x", {"sda": probe}, device="dht11" if "dht11" in path else "am2302")


def _cec(path):
    """Once as the television and once as the amplifier, which are the two ends of every capture."""
    return "HDMI CEC", [Case(f"{path[:-3]}:{name}", path, "cec", {"cec": "CEC"}, dict(address=address))
                        for name, address in (("tv", 0), ("amplifier", 5))]


# The first register of clause 45 that the chip has in the place of the recorded module, which shows 292 of them
WINDOWS_45 = dict(identity=0x8000, vendor=0x8080, control=0xA000)


def _mdio(path):
    if "dp83848cvv" in path:
        return "MDIO", "MDC of 4 MHz, above the 2.5 MHz of the standard"
    wires = {"mdc": "MDC", "mdio": "MDIO"}
    if "pluggable" in path:
        return "MDIO", [Case(f"{path[:-3]}:{name}", path, "mdio", wires, dict(base=base))
                        for name, base in WINDOWS_45.items()]
    return "MDIO", one(path, "mdio", wires, base=0)


def _avr_pdi(path):
    """The window of the chip is over the registers with the identity, and once over the flash."""
    return "AVR PDI", [Case(path[:-3] + name, path, "pdi", {"clk": "reset", "data": "data"}, dict(base=base))
                       for name, base in (("", 0x0100_0000), (":flash", 0x0080_0000)) if not name or "verify" in path]


# The parts of the long captures where the clock is under 3 MHz, in seconds. Faster, it has under 2 samples per period. From
# 1.4283 s on the card is in High Speed
SD_PARTS = (("imx6_quad/working.sr", ":loader", 0, 1.122), ("imx6_quad/working.sr", ":kernel", 1.417, 1.4283),
            ("imx6_quad/failing.sr", "", 0, 0.4622))


def _sdcard(path):
    if "/spi_mode/" in path:
        wires = {"cs": "CS", "sck": "CLK", "mosi": "MOSI", "miso": "MISO"}
        return "SD card, SPI mode", ("old card: CMD1, CMD9 and addresses in bytes" if "/xmore" in path else
                                     "ends inside the block" if "start_snippet" in path else
                                     "block 15: our card has two" if "simulated" not in path else
                                     [Case(path[:-3] + name, path, "sd_spi", wires, dict(crc=bool(name)))
                                      for name in ("", ":crc")])
    if "cmd23_cmd18" in path:
        return "SD card", FEW
    if "cmd13_r1_2" in path:
        return "SD card", "25 MHz, above the 3 MHz of our card"
    wires = {"cmd": "CMD", "clk": "CLK"}
    return "SD card", [Case(path[:-3] + name, path, "sd", wires, dict(begin=begin, seconds=end))
                       for word, name, begin, end in SD_PARTS if word in path] or one(path, "sd", wires)


def _swim(path):
    """Also with the entry sequence at 3/4 of its length, which is the speed that the manual gives."""
    if path.endswith("tests/sample2.sr"):
        return "SWIM", "the recorded device was already awake"
    # the first ones until the third block, the others until the programmer asks for the high speed
    end = 0.0125 if "flash" in path else 0.0131 if "4" in path else 0.03
    return "SWIM", [Case(path[:-3] + name, path, "swim", {"swim": "SWIM"}, dict(seconds=end, entry=entry))
                    for name, entry in (("", 1), (":entry", 0.75))]


def _flexray(path):
    probes = {":a": ("A", "A"), ":b": ("B", "B")} if "_ab_" in path else {"": ("A", "A")}
    return "FlexRay", [Case(path[:-3] + name, path, "flexray", {"rx": probe}, dict(channel=channel))
                       for name, (probe, channel) in probes.items()]


# Seven frames of each codec, because the ring of the chip holds eight and its host is not faster: where they begin, in s
AC97_PARTS = {"powerup_snippet2": 0.000106, "powerup_snippet": 0.00098, "ac97_powerup": 0.1000, "powerup1": 0.0100,
              "powerup2_100mhz": 0.00052, "powerup2": 0.00096}


def _ac97(path):
    dash = "-" if "alc655" in path else "_"
    begin = next(begin for word, begin in AC97_PARTS.items() if word in path)
    return "AC'97", one(path, "ac97", {"clk": f"BIT{dash}CLK", "sdata": f"SDATA{dash}IN", "sync": "SYNC"}, begin=begin,
                        seconds=begin + 0.000175)


def _sle4442(path):
    """The card that is written had got its code before the capture starts, so the capture of the code goes before."""
    wires = {"rst": "RST", "clk": "CLK", "io": "I/O"}
    return "SLE4442", one(path, "sle4442", wires, **({"after": path.rsplit("/", 1)[0] + "/sle4442_psc_correct.sr"}
                                                    if "write" in path else {}))


def _microwire(path):
    if "93lc46b" not in path:
        return "Microwire", "93C56 and 93C66: two address bits more than our 93C46"
    return "Microwire", one(path, "microwire", {"cs": "CS", "sk": "CLK", "di": "DI", "do": "DO"})


def _display(path):
    if "/st7735/" in path:
        return "ST7735", FEW                                        # 24 MHz for an SCL of 8 MHz
    return "other protocols", OTHER


NEW = {"swim": _swim, "ir": _ir, "mdio": _mdio, "avr_pdi": _avr_pdi, "sdcard": _sdcard, "led": _led, "rfid": _rfid,
       "am230x": _am230x, "cec": _cec, "flexray": _flexray, "ac97": _ac97, "sle44xx": _sle4442, "microwire": _microwire,
       "display": _display,
       "aud": lambda path: ("AUD", "CK of 100 MHz, above the 500 kHz of our probe"),
       "sdq": lambda path: ("SDQ", "another kind: bits of 10 us, ours last 100 us"),
       "maple_bus": lambda path: ("Maple", one(path, "maple", {"a": "1", "b": "5"})),
       "tdm_audio": lambda path: ("TDM", one(path, "tdm", {"clk": "Bitclk", "sync": "Framesync", "data": "Data"},
                                             channels=4 if "4ch" in path else 8)),
       "nonstandard_eeproms": lambda path: ("SDA2506", one(path, "sda2506", {"ce": "CE#", "clk": "CLK", "d": "D"})),
       "dsi": lambda path: ("DSI", one(path, "dsi", {"dsi": "D0"})),
       "qi": lambda path: ("Qi", one(path, "qi", {"qi": "0"})),
       "sae-j1850": lambda path: ("J1850 VPW", one(path, "j1850", {"bus": "D0"})),
       "rc": lambda path: ("PT2262", one(path, "pt2262", {"data": "D0"})),
       "dcf77": lambda path: ("DCF77", "sigrok reads no whole minute" if re.search("_20s|_120s|_pon_", path) else
                              one(path, "dcf77", {"data": "DATA"}, every=100)),
       "xy2-100": lambda path: ("XY2-100", FEW if "4MHz" in path else
                                one(path, "xy2_100", dict(clk="CLK", sync="SYNC", data="DATA"))),
       "caliper": lambda path: ("Calipers", one(path, "caliper", {"clk": "CLK", "data": "DATA"})),
       "wiegand": lambda path: ("Wiegand", one(path, "wiegand", {"d0": "0", "d1": "1"}))}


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
    if path == "i2s/2ch-32bit-8khz/2ch-32bit-8khz.sr":
        probes = dict(sck="CLOCK", ws="FRAME", sd="DATA")
        return "I2S", [Case(path[:-3], path, "i2s", probes, dict(seconds=0.03))]
    if top == "i2s":
        return "I2S", "no sample rate in the file"
    if top == "usb":
        return "USB", "the chip is a device that has to answer"
    if top in NEW:
        return NEW[top](path)
    return "other protocols", OTHER


def manifest():
    """{path: sha256} of the captures that are played."""
    return dict(line.split("\t") for line in MANIFEST.read_text().splitlines())


def cases():
    result = []
    for path in manifest():
        one = classify(path)[1]
        result += ([] if isinstance(one, str) else one) + again(path)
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
        if not isinstance(result, str) or again(path):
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
