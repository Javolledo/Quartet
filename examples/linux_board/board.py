"""One Quartet chip playing a 6-device board for a Raspberry Pi 5 over four wires.

    setup = build()                         # I2C (LM75 + 24C02 + DS1307), 1-Wire (DS18B20), Slot (DHT11)
    setup.board.plan().apply(link)          # load and start

    other = replace(setup, "ir")            # swap DHT11 -> NEC IR remote (eFPGA included) while others keep running
    other.board.plan(previous=setup.board).apply(link, longest=16)

    back = replace(other, "dht11")          # swap back to DHT11
    back.board.plan(previous=other.board).apply(link, longest=16)
"""
from pathlib import Path

from quartet import isa
from quartet.asm import assemble_file
from quartet.board import Board

HERE = Path(__file__).resolve().parent
I2C_FABRIC = HERE.parent / "i2c" / "target_unit.v"

# Four wires to the Raspberry Pi 5 (all open-drain with pull-ups).
PINS = {"sda": "uio0", "scl": "uio1", "w1": "uio2", "slot": "uio3"}
I2C_CLUSTER, I2C_GROUP, I2C_THREAD, RTC_THREAD, I2C_UNIT = 0, 0, 0, 2, 0
W1_CLUSTER, W1_GROUP, W1_THREAD, W1_UNIT = 1, 0, 0, 0
SLOT_CLUSTER, SLOT_GROUP, SLOT_THREAD, SLOT_UNIT = 1, 1, 2, 1

# I2C addresses (7-bit)
ADDR_LM75, ADDR_AT24, ADDR_DS1307 = 0x48, 0x50, 0x68

# i2c_bus.s Page 0 offsets
I2C_ADDR_LM75, I2C_ADDR_AT24, I2C_ADDR_DS1307 = 0, 1, 2
I2C_CNT_LM75, I2C_CNT_AT24, I2C_CNT_DS1307 = 11, 12, 13
I2C_LM75_TEMP, I2C_LM75_CONF, I2C_LM75_THYST, I2C_LM75_TOS = 16, 17, 18, 19
AT24_BASE, AT24_SIZE = 0x100, 256

# rtc_ds1307.s Page 2 offsets
RTC_NVRAM_OFF, RTC_NVRAM_SIZE = 0x08, 56
RTC_STAGE_OFF, RTC_ACTIVE_OFF, RTC_DIRTY_OFF = 0x50, 0x60, 0x61
RTC_TICK_LO, RTC_TICK_HI, RTC_TICKS, RTC_MDAYS = 0x62, 0x63, 0x64, 0x78
MONTH_DAYS_BCD = (0x31, 0x28, 0x31, 0x30, 0x31, 0x30, 0x31, 0x31, 0x30, 0x31, 0x30, 0x31)

# ds18b20.s Page 0 (Cluster 1) offsets
W1_ROM, W1_PAD, W1_E2 = 0, 8, 17
W1_HOST_TEMP, W1_PRES_WAIT, W1_CONV_LO, W1_CONV_HI = 20, 21, 22, 23
W1_CNT_RESET, W1_CNT_CONV, W1_CNT_READ = 24, 25, 26
DEFAULT_DS18B20_SERIAL = bytes((0x01, 0x23, 0x45, 0x67, 0x89, 0xAB))

# dht11.s and nec_tx.s Page 2 (Cluster 1) offsets
DHT_HUM, DHT_TEMP, DHT_MIN_LO, DHT_MIN_HI, DHT_COUNT = 0, 1, 2, 3, 4
NEC_GO, NEC_DONE, NEC_ADDR, NEC_CMD, NEC_REPEAT, NEC_COUNT = 0, 1, 2, 3, 4, 5

SLOT_KINDS = ("dht11", "ir")
STAY = ("i2c", "ds18b20")


def crc8_maxim(data):
    """Maxim/Dallas 1-Wire CRC-8 (x^8 + x^5 + x^4 + 1, poly 0x8C reflected)."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1 ^ 0x8C) if crc & 1 else crc >> 1
    return crc


def ds18b20_rom(serial=DEFAULT_DS18B20_SERIAL):
    """8-byte DS18B20 ROM: family 0x28, 6-byte serial, CRC-8."""
    serial = bytes(serial)
    if len(serial) != 6:
        raise ValueError("DS18B20 serial must be 6 bytes")
    body = bytes((0x28,)) + serial
    return body + bytes((crc8_maxim(body),))


def to_bcd(value):
    return ((value // 10) << 4) | (value % 10)


def from_bcd(value):
    return ((value >> 4) & 0xF) * 10 + (value & 0xF)


def lm75_encode(celsius):
    """9-bit signed LM75 format (0.5 C/LSB, left-aligned in 16 bits)."""
    half = round(celsius * 2)
    return (half << 7) & 0xFFFF


def lm75_decode(word):
    signed = word - 0x10000 if word & 0x8000 else word
    return (signed >> 7) * 0.5


def ds18b20_encode(celsius):
    """12-bit signed DS18B20 raw temperature (0.0625 C/LSB)."""
    return round(celsius * 16) & 0xFFFF


def ds18b20_decode(word):
    signed = word - 0x10000 if word & 0x8000 else word
    return signed / 16.0


def add_i2c(board, *, hz=60_000_000, lm75_temp=24.5, at24_init=b"",
            rtc_time=(0, 30, 14, 5, 1, 1, 27), rtc_tick_clocks=None, rtc_halt=False, rtc_nvram=b""):
    """Adds the 3-device I2C bus (LM75, 24C02, DS1307) on Cluster 0, Group 0."""
    sda, scl = PINS["sda"], PINS["scl"]
    bus_prog = assemble_file(str(HERE / "i2c_bus.s"), pins={"SCL": scl})
    rtc_prog = assemble_file(str(HERE / "rtc_ds1307.s"))

    bus_data = {
        I2C_ADDR_LM75: ADDR_LM75,
        I2C_ADDR_AT24: ADDR_AT24,
        I2C_ADDR_DS1307: ADDR_DS1307,
        I2C_CNT_LM75: 0, I2C_CNT_AT24: 0, I2C_CNT_DS1307: 0,
        I2C_LM75_TEMP: lm75_encode(lm75_temp),
        I2C_LM75_CONF: 0x00,
        I2C_LM75_THYST: lm75_encode(75.0),
        I2C_LM75_TOS: lm75_encode(80.0),
    }
    board.thread(I2C_THREAD, bus_prog, data=bus_data, group=I2C_GROUP, cluster=I2C_CLUSTER)

    eeprom = bytes(at24_init).ljust(AT24_SIZE, b"\xff")[:AT24_SIZE]
    board.memory(AT24_BASE, words=list(eeprom), size=AT24_SIZE, group=I2C_GROUP, cluster=I2C_CLUSTER)

    sec, minute, hour, wday, mday, month, year = rtc_time
    tick = hz if rtc_tick_clocks is None else rtc_tick_clocks
    rtc_data = {
        0: to_bcd(sec) | (0x80 if rtc_halt else 0),
        1: to_bcd(minute),
        2: to_bcd(hour),
        3: wday & 7,
        4: to_bcd(mday),
        5: to_bcd(month),
        6: to_bcd(year),
        7: 0x00,
        RTC_ACTIVE_OFF: 0,
        RTC_DIRTY_OFF: 0,
        RTC_TICK_LO: tick & 0xFFFF,
        RTC_TICK_HI: (tick >> 16) & 0xFFFF,
        RTC_TICKS: 0,
    }
    nvram = bytes(rtc_nvram).ljust(RTC_NVRAM_SIZE, b"\x00")[:RTC_NVRAM_SIZE]
    for i, b in enumerate(nvram):
        rtc_data[RTC_NVRAM_OFF + i] = b
    for i, days in enumerate(MONTH_DAYS_BCD):
        rtc_data[RTC_MDAYS + i] = days
    board.thread(RTC_THREAD, rtc_prog, data=rtc_data, group=I2C_GROUP, cluster=I2C_CLUSTER)

    psel = isa.READ_PINS.index(scl) | (isa.READ_PINS.index(sda) << 4) | 0xFF00
    board.line_unit(I2C_UNIT, group=I2C_GROUP, cluster=I2C_CLUSTER,
                    ctrl=0x07C5, div=1, psel=psel, fabric=str(I2C_FABRIC))
    board.pin(sda, group=I2C_GROUP, cluster=I2C_CLUSTER, line=(I2C_UNIT, 0), enable="opendrain")
    board.pin(scl, group=I2C_GROUP, cluster=I2C_CLUSTER, enable="opendrain", idle="z")
    return {"i2c_bus": bus_prog, "rtc_ds1307": rtc_prog}


def add_ds18b20(board, *, hz=60_000_000, temp=23.25, serial=DEFAULT_DS18B20_SERIAL,
                th=75, tl=10, config=0x7F, conv_us=0):
    """Adds the DS18B20 1-Wire thermometer on Cluster 1, Group 0."""
    dq = PINS["w1"]
    prog = assemble_file(str(HERE / "ds18b20.s"), pins={"DQ": dq})
    rom = ds18b20_rom(serial)
    raw = ds18b20_encode(temp)
    pad = [raw & 0xFF, (raw >> 8) & 0xFF, th & 0xFF, tl & 0xFF, (config & 0x60) | 0x1F, 0xFF, 0x0C, 0x10]
    pad.append(crc8_maxim(pad))
    conv_clks = round(conv_us * hz / 1e6)
    data = {i: rom[i] for i in range(8)}
    data.update({W1_PAD + i: pad[i] for i in range(9)})
    data.update({W1_E2: pad[2], W1_E2 + 1: pad[3], W1_E2 + 2: pad[4]})
    data.update({
        W1_HOST_TEMP: raw,
        W1_PRES_WAIT: round(30.0 * hz / 1e6),
        W1_CONV_LO: conv_clks & 0xFFFF,
        W1_CONV_HI: (conv_clks >> 16) & 0xFFFF,
        W1_CNT_RESET: 0, W1_CNT_CONV: 0, W1_CNT_READ: 0,
    })
    div = round(48.0 * hz / 1e6)
    mid = round(30.0 * hz / 1e6)
    psel = isa.READ_PINS.index(dq) | 0xFFF0
    board.thread(W1_THREAD, prog, data=data, group=W1_GROUP, cluster=W1_CLUSTER)
    board.line_unit(W1_UNIT, group=W1_GROUP, cluster=W1_CLUSTER,
                    ctrl=0x1783, txc=7, div=div, mid=mid, psel=psel, fabric=str(HERE / "ds18b20.v"))
    board.pin(dq, group=W1_GROUP, cluster=W1_CLUSTER, line=(W1_UNIT, 0), enable="opendrain")
    return {"ds18b20": prog}


def add_dht11(board, *, hz=60_000_000, humidity=55, temp=23, min_start_us=15_000):
    """Adds the DHT11 sensor in the hot-swap slot (Cluster 1, Group 1, Thread 2 + LU1)."""
    dq = PINS["slot"]
    prog = assemble_file(str(HERE / "dht11.s"), pins={"DQ": dq})
    min_clks = round(min_start_us * hz / 1e6)
    data = {
        DHT_HUM: (humidity & 0xFF) << 8,
        DHT_TEMP: (temp & 0xFF) << 8,
        DHT_MIN_LO: min_clks & 0xFFFF,
        DHT_MIN_HI: (min_clks >> 16) & 0xFFFF,
        DHT_COUNT: 0,
    }
    div = round(9.0 * hz / 1e6)
    board.thread(SLOT_THREAD, prog, data=data, group=SLOT_GROUP, cluster=SLOT_CLUSTER)
    board.line_unit(SLOT_UNIT, group=SLOT_GROUP, cluster=SLOT_CLUSTER,
                    ctrl=0x0085, div=div, mid=div // 2, psel=0xFFFF, fabric=str(HERE / "dht11.v"))
    board.pin(dq, group=SLOT_GROUP, cluster=SLOT_CLUSTER, line=(SLOT_UNIT, 0), enable="opendrain")
    return {"dht11": prog}


def add_ir(board, *, hz=60_000_000):
    """Adds the NEC IR remote transmitter in the hot-swap slot (Cluster 1, Group 1, Thread 2 + LU1)."""
    dq = PINS["slot"]
    prog = assemble_file(str(HERE / "nec_tx.s"))
    data = {NEC_GO: 0, NEC_DONE: 0, NEC_ADDR: 0, NEC_CMD: 0, NEC_REPEAT: 0, NEC_COUNT: 0}
    div = round(37.5 * hz / 1e6)            # 37.5 us * 15 = 562.5 us exact NEC unit
    board.thread(SLOT_THREAD, prog, data=data, group=SLOT_GROUP, cluster=SLOT_CLUSTER)
    board.line_unit(SLOT_UNIT, group=SLOT_GROUP, cluster=SLOT_CLUSTER,
                    ctrl=0x0081, div=div, mid=div // 2, psel=0xFFFF, fabric=str(HERE / "nec_tx.v"))
    board.pin(dq, group=SLOT_GROUP, cluster=SLOT_CLUSTER, line=(SLOT_UNIT, 0), enable="opendrain")
    return {"ir": prog}


class Setup:
    """A configured 2-cluster Board and its assembled programs."""

    def __init__(self, board, programs, slot=None, hz=60_000_000):
        self.board, self.programs, self.slot, self.hz = board, programs, slot, hz

    def lm75(self, link):
        return Lm75Host(link)

    def at24(self, link):
        return At24Host(link)

    def ds1307(self, link):
        return Ds1307Host(link)

    def ds18b20(self, link):
        return Ds18b20Host(link)

    def dht11(self, link):
        return Dht11Host(link)

    def ir(self, link):
        return NecIrHost(link)


def build(names=("i2c", "ds18b20", "dht11"), *, hz=60_000_000, i2c_kw=None, w1_kw=None, slot_kw=None):
    """Builds a Board(2) with the requested protocols (at most one of 'dht11' or 'ir')."""
    board = Board(2)
    programs = {}
    slot = None
    if "i2c" in names:
        programs.update(add_i2c(board, hz=hz, **(i2c_kw or {})))
    if "ds18b20" in names:
        programs.update(add_ds18b20(board, hz=hz, **(w1_kw or {})))
    if "dht11" in names and "ir" in names:
        raise ValueError("choose one slot device: dht11 or ir")
    if "dht11" in names:
        programs.update(add_dht11(board, hz=hz, **(slot_kw or {})))
        slot = "dht11"
    elif "ir" in names:
        programs.update(add_ir(board, hz=hz, **(slot_kw or {})))
        slot = "ir"
    else:
        board.pin(PINS["slot"], group=SLOT_GROUP, cluster=SLOT_CLUSTER, enable="opendrain", idle=1)
    return Setup(board, programs, slot, hz)


def replace(setup, kind, **slot_kw):
    """Returns a copy of `setup` with the hot-swap slot replaced by `kind` ('dht11' or 'ir')."""
    if kind not in SLOT_KINDS:
        raise ValueError(f"slot kind must be one of {SLOT_KINDS}")
    board = setup.board.copy()
    board.drop_thread(SLOT_THREAD, cluster=SLOT_CLUSTER)
    board.drop_line_unit(SLOT_UNIT, cluster=SLOT_CLUSTER)
    board.drop_pin(PINS["slot"])
    programs = {k: v for k, v in setup.programs.items() if k not in SLOT_KINDS}
    if kind == "dht11":
        programs.update(add_dht11(board, hz=setup.hz, **slot_kw))
    else:
        programs.update(add_ir(board, hz=setup.hz, **slot_kw))
    return Setup(board, programs, kind, setup.hz)


# ---------------------------------------------------------------------------
# Host-side device drivers (used both in simulation and on the Raspberry Pi)
# ---------------------------------------------------------------------------
class Lm75Host:
    def __init__(self, link):
        self.link = link
        self.page = isa.data_address(I2C_THREAD)

    def set_temp(self, celsius):
        self.link.write(I2C_CLUSTER, self.page + I2C_LM75_TEMP, lm75_encode(celsius))

    def get_temp(self):
        return lm75_decode(self.link.read_word(I2C_CLUSTER, self.page + I2C_LM75_TEMP))

    def get_conf(self):
        return self.link.read_word(I2C_CLUSTER, self.page + I2C_LM75_CONF) & 0xFF

    def get_thyst(self):
        return lm75_decode(self.link.read_word(I2C_CLUSTER, self.page + I2C_LM75_THYST))

    def get_tos(self):
        return lm75_decode(self.link.read_word(I2C_CLUSTER, self.page + I2C_LM75_TOS))

    def writes(self):
        return self.link.read_word(I2C_CLUSTER, self.page + I2C_CNT_LM75)


class At24Host:
    def __init__(self, link):
        self.link = link

    def read(self, offset, count):
        if not (0 <= offset and 0 <= count and offset + count <= AT24_SIZE):
            raise ValueError("24C02 range is 0..255")
        if not count:
            return b""
        words = self.link.read(I2C_CLUSTER, AT24_BASE + offset, count)
        return bytes(w & 0xFF for w in words)

    def write(self, offset, data):
        data = bytes(data)
        if not (0 <= offset and offset + len(data) <= AT24_SIZE):
            raise ValueError("24C02 range is 0..255")
        if data:
            self.link.write(I2C_CLUSTER, AT24_BASE + offset, list(data))

    def writes(self):
        return self.link.read_word(I2C_CLUSTER, isa.data_address(I2C_THREAD, I2C_CNT_AT24))


class Ds1307Host:
    def __init__(self, link):
        self.link = link
        self.page = isa.data_address(RTC_THREAD)

    def read_raw(self):
        active = self.link.read_word(I2C_CLUSTER, self.page + RTC_ACTIVE_OFF) & 0x40
        return bytes(w & 0xFF for w in self.link.read(I2C_CLUSTER, self.page + active, 8))

    def read_time(self):
        raw = self.read_raw()
        ch = bool(raw[0] & 0x80)
        return (from_bcd(raw[0] & 0x7F), from_bcd(raw[1] & 0x7F), from_bcd(raw[2] & 0x3F),
                raw[3] & 7, from_bcd(raw[4] & 0x3F), from_bcd(raw[5] & 0x1F), from_bcd(raw[6]), ch)

    def set_time(self, sec, minute, hour, wday, mday, month, year, *, halt=False, ctrl=None):
        vals = [to_bcd(sec) | (0x80 if halt else 0), to_bcd(minute), to_bcd(hour),
                wday & 7, to_bcd(mday), to_bcd(month), to_bcd(year)]
        mask = 0x7F
        if ctrl is not None:
            vals.append(ctrl & 0xFF)
            mask = 0xFF
        self.link.write(I2C_CLUSTER, self.page + RTC_STAGE_OFF, vals)
        self.link.write(I2C_CLUSTER, self.page + RTC_DIRTY_OFF, mask)
        self.link.write(I2C_CLUSTER, isa.sys_address("MAIL"), 1 << (2 * RTC_THREAD))
        while self.link.read_word(I2C_CLUSTER, self.page + RTC_DIRTY_OFF):
            pass

    def read_nvram(self, offset, count):
        if not (0 <= offset and 0 <= count and offset + count <= RTC_NVRAM_SIZE):
            raise ValueError("DS1307 NVRAM is 56 bytes")
        if not count:
            return b""
        words = self.link.read(I2C_CLUSTER, self.page + RTC_NVRAM_OFF + offset, count)
        return bytes(w & 0xFF for w in words)

    def write_nvram(self, offset, data):
        data = bytes(data)
        if not (0 <= offset and offset + len(data) <= RTC_NVRAM_SIZE):
            raise ValueError("DS1307 NVRAM is 56 bytes")
        if data:
            self.link.write(I2C_CLUSTER, self.page + RTC_NVRAM_OFF + offset, list(data))

    def ticks(self):
        return self.link.read_word(I2C_CLUSTER, self.page + RTC_TICKS)


class Ds18b20Host:
    def __init__(self, link):
        self.link = link
        self.page = isa.data_address(W1_THREAD)

    def set_temp(self, celsius):
        self.link.write(W1_CLUSTER, self.page + W1_HOST_TEMP, ds18b20_encode(celsius))

    def rom(self):
        return bytes(w & 0xFF for w in self.link.read(W1_CLUSTER, self.page + W1_ROM, 8))

    def scratchpad(self):
        return bytes(w & 0xFF for w in self.link.read(W1_CLUSTER, self.page + W1_PAD, 9))

    def stats(self):
        return tuple(self.link.read(W1_CLUSTER, self.page + W1_CNT_RESET, 3))


class Dht11Host:
    def __init__(self, link):
        self.link = link
        self.page = isa.data_address(SLOT_THREAD)

    def set(self, humidity, temp):
        self.link.write(SLOT_CLUSTER, self.page + DHT_HUM, [(humidity & 0xFF) << 8, (temp & 0xFF) << 8])

    def count(self):
        return self.link.read_word(SLOT_CLUSTER, self.page + DHT_COUNT)


class NecIrHost:
    def __init__(self, link):
        self.link = link
        self.page = isa.data_address(SLOT_THREAD)
        self.seq = self.link.read_word(SLOT_CLUSTER, self.page + NEC_DONE)

    def send(self, address, command, *, repeat=False, extended=False, wait=True):
        if extended:
            addr_w = address & 0xFFFF
        else:
            a = address & 0xFF
            addr_w = ((~a & 0xFF) << 8) | a
        c = command & 0xFF
        cmd_w = ((~c & 0xFF) << 8) | c
        self.seq = (self.seq + 1) & 0xFFFF
        self.link.write(SLOT_CLUSTER, self.page + NEC_ADDR, [addr_w, cmd_w, int(bool(repeat))])
        self.link.write(SLOT_CLUSTER, self.page + NEC_GO, self.seq)
        if wait:
            while self.link.read_word(SLOT_CLUSTER, self.page + NEC_DONE) != self.seq:
                pass

    def count(self):
        return self.link.read_word(SLOT_CLUSTER, self.page + NEC_COUNT)


def summary():
    """Prints resource usage and hot-swap write counts."""
    s_dht = build(("i2c", "ds18b20", "dht11"))
    s_ir = replace(s_dht, "ir")
    p_to_ir = s_ir.board.plan(previous=s_dht.board)
    p_to_dht = s_dht.board.plan(previous=s_ir.board)
    w_ir = sum(len(w.words) for w in p_to_ir.writes())
    w_dht = sum(len(w.words) for w in p_to_dht.writes())
    print("Warnings (dht11):", s_dht.board.check())
    print("Warnings (ir):   ", s_ir.board.check())
    print("Replaced (dht11 -> ir):", p_to_ir.replaced, f"({w_ir} host words)")
    print("Replaced (ir -> dht11):", p_to_dht.replaced, f"({w_dht} host words)")


if __name__ == "__main__":
    summary()
