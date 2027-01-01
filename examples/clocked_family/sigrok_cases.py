"""The judge of clocked_family: cases in the form of verif/sigrok/cases.py, run by verif/sigrok/judge.py.

    verif/sigrok/sim_build/venv/bin/python -B examples/clocked_family/sigrok_cases.py --bad

The expected lists come from the standards and from vectors.py, not from a run. The planted error of each case is one
wrong bit on a wire of the capture."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "verif/sigrok")]

from cases import Case                                  # noqa: E402
import vectors                                          # noqa: E402

CASES = {}


def case(name, test, pins, decoders, annotations, expected, bad_bit, step_ns=10, **kw):
    CASES["clk_" + name] = Case(name="clk_" + name, folder="examples/clocked_family", test=r"protocol\.%s$" % test,
                                pins=pins, step_ns=step_ns, decoders=decoders, annotations=annotations, kind="i2s",
                                expected={"events": expected}, bad_bit=bad_bit, **kw)


def flip(pin, clock, edge, length=2):
    return {"pin": pin, "clk": clock, "edge_start": edge, "edge_end": edge + length}


# ---------------------------------------------------------------- Microwire 93C46
MW_PINS = {"cs": 0, "sk": 1, "di": 2, "do": 3}
MW_DECODERS = ["microwire:cs=cs:sk=sk:si=di:so=do", "eeprom93xx:addresssize=6:wordsize=16"]


def mw(name, address=None, *words):
    return ([name] + ([] if address is None else ["Address: 0x%04x" % address])
            + ["Data: 0x%04x" % word for word in words])


def mw_eeprom():
    words, (address, value), every = vectors.MW_WORDS, vectors.MW_WRITE, vectors.MW_ALL
    busy = ["Busy", "Ready"]
    out = []
    for a in vectors.MW_READS:
        out += mw("Read word", a, words[a])
    out += mw("Write word", address, value) + mw("Read word", address, words[address])     # not enabled
    out += mw("Write enable") + mw("Write word", address, value) + busy
    out += mw("Read word", address - 1, words[address - 1], value, words[address + 1])
    out += mw("Erase word", 7) + busy + mw("Read word", 7, 0xFFFF)
    out += mw("Write all memory", None, every) + busy + mw("Read word", 63, every, every)
    out += mw("Erase all memory") + busy
    out += mw("Write disable") + mw("Write word", 3, 0) + mw("Read word", 3, 0xFFFF)
    return out


def mw_controller():
    words, (address, value) = vectors.MW_WORDS, vectors.MW_WRITE
    out = []
    for a in vectors.MW_READS:
        out += mw("Read word", a, words[a])
    out += mw("Write enable") + mw("Write word", address, value) + mw("Read word", address, value)
    return out + mw("Erase word", 7) + mw("Read word", 7, 0xFFFF) + mw("Write disable")


for name, test in (("mw_eeprom", "mw_eeprom"), ("mw_eeprom_slow", "mw_eeprom_slow")):
    case(name, test, MW_PINS, MW_DECODERS,
         ["microwire=status-check-ready:status-check-busy:warning", "eeprom93xx"], mw_eeprom(), flip("do", "sk", 30))
case("mw_controller", "mw_controller", MW_PINS, MW_DECODERS, ["microwire=warning", "eeprom93xx"], mw_controller(),
     flip("do", "sk", 30))

# ---------------------------------------------------------------- SLE4442
def sle(text, start=True):
    return (["Start"] if start else []) + [text] + (["Stop"] if start else [])


def out(data):
    return ["Outgoing: " + " ".join("%02x" % byte for byte in data)]


def update(address, value):
    return sle("update main memory, addr %02x, data %02x" % (address, value))


def security(address, value):
    return sle("update security memory, addr %02x, data %02x" % (address, value))


def read(address, data):
    return sle("read main memory, addr %02x" % address) + out(data)


def present(code, counter):
    events = security(0, counter)
    for address, value in enumerate(code, 1):
        events += sle("compare verification data, addr %02x, data %02x" % (address, value))
    return events + security(0, 0xFF)


def sle_session(chip):
    """The sessions of sle_script and of sle_reader."""
    memory, code, (first, second) = vectors.SLE_MEMORY, vectors.SLE_CODE, vectors.SLE_UPDATE
    secret, shown = sle("read security memory"), out([7, *code])
    events = ["Reset", "Answer To Reset: " + " ".join("%02x" % byte for byte in memory[:4])]
    events += read(0x40, memory[0x40:0x48]) + ["Interrupt"] + secret + out([7, 0, 0, 0])
    if not chip:
        events += update(*first)
    events += secret + out([7, 0, 0, 0]) if chip else []                 # present() reads the counter first
    events += present(code, 6) + secret + shown + update(*first) + update(*second)
    events += read(0x3F, [memory[0x3F], first[1], second[1], memory[0x42]]) + ["Interrupt"]
    events += sle("write protection memory, addr 05, data %02x" % memory[5])
    if not chip:
        events += update(5, 0)
    events += sle("read protection memory, addr 00") + out([0xDF, 0xFF, 0xFF, 0xFF])
    events += read(0xFC, memory[0xFC:])
    if not chip:
        events += read(5, memory[5:6]) + ["Interrupt"]
    return events


for name, test, chip in (("sle_card", "sle_card", False), ("sle_reader", "sle_reader", True)):
    case(name, test, {"rst": 0, "clk": 1, "io": 2}, ["sle44xx:rst=rst:clk=clk:io=io"],
         ["sle44xx=reset_sym:intr_sym:start_sym:stop_sym:atr_data:cmd_data:out_data"], sle_session(chip),
         flip("io", "clk", 40), step_ns=100)

# ---------------------------------------------------------------- TLC5620
def tlc_session():
    latch, out, events = {}, [], []

    def volts(value, double):
        return "%.2fV" % (3.3 * value / 256 * (1 + double))

    def all_four():
        return "Updating voltages: " + " ".join(
            "DAC%s=%s" % (name, volts(*latch[i]) if i in latch else "?") for i, name in enumerate("ABCD"))

    def write(channel, value, double, ldac):
        name = "DAC" + "ABCD"[channel]
        latch[channel] = (value, double)
        kind = "register value to" if ldac else "voltage to"
        return ["DAC select: " + name, "Setting %s %s %s" % (name, kind, volts(value, double)),
                "Gain: x%d" % (1 + double), "DAC value: %d" % value, "Falling edge on LOAD"]

    for channel, value, double in vectors.TLC_HIGH:
        events += write(channel, value, double, 1)
    events.insert(2, all_four())        # the decoder puts the update where the first of its writes began
    events += ["Falling edge on LDAC"]
    # With LDAC low a write is on the output at once. The fall of LDAC itself has nothing new to show.
    events += ["Falling edge on LDAC"]
    for channel, value, double in vectors.TLC_LOW:
        events += write(channel, value, double, 0)
    return events


for name in ("tlc_dac", "tlc_writer"):
    case(name, name, {"load": 0, "clk": 1, "data": 2, "ldac": 3}, ["tlc5620:clk=clk:data=data:load=load:ldac=ldac"],
         ["tlc5620=dac-select:gain:value:data-latch:ldac-fall:reg-write:voltage-update:voltage-update-all:invalid-cmd"],
         tlc_session(), flip("data", "clk", 18))

# ---------------------------------------------------------------- ST7735
ST_NAMES = {0x11: "SLPOUT: Sleep out & booster on", 0x29: "DISPON: Display on", 0x2A: "CASET: Column address set",
            0x2B: "RASET: Row address set", 0x2C: "RAMWR: Memory write", 0x36: "MADCTL: Memory data address control",
            0x3A: "COLMOD: Interface pixel format"}


def st_session():
    """Command byte, its name, its data. The decoder names a command when the next one comes: not the last one."""
    events, session = [], vectors.st_session()
    for number, (command, data) in enumerate(session):
        events += ["%02X" % command] + ([ST_NAMES[command]] if number < len(session) - 1 else [])
        events += ["%02X" % byte for byte in data]
    return events


for name in ("st_display", "st_driver"):
    case(name, name, {"cs": 0, "scl": 1, "sda": 2, "dc": 3}, ["st7735:cs=cs:clk=scl:mosi=sda:dc=dc"],
         ["st7735=command:data:description"], st_session(), flip("sda", "scl", 70), step_ns=1)

# ---------------------------------------------------------------- TDM audio
def tdm(frames):
    return ["Channel %d: %04x" % (channel, value) for frame in frames for channel, value in enumerate(frame, 1)]


def tdm_case(name, test, channels, pins, data, frames):
    case(name, test, pins, ["tdm_audio:clock=bclk:frame=fsync:data=%s:bps=16:channels=%d" % (data, channels)],
         ["tdm_audio"], tdm(frames), flip(data, "bclk", 101), step_ns=1)


TDM_PINS = {"bclk": 0, "fsync": 1, "sdin": 2, "sdout": 3}
for name, test, channels in (("tdm_target", "tdm_target", 8), ("tdm_target_4", "tdm_target_4", 4)):
    zeros = [(0,) * channels] * (vectors.TDM_RUN - 6)
    tdm_case(name + "_in", test, channels, TDM_PINS, "sdin", vectors.tdm_frames(channels, vectors.TDM_RUN, 0x5A00))
    tdm_case(name + "_out", test, channels, TDM_PINS, "sdout", vectors.tdm_frames(channels, 6, 0x00C3) + zeros)
TDM_PINS = {"bclk": 0, "fsync": 1, "sdout": 2, "sdin": 3}
for name, test, channels in (("tdm_controller", "tdm_controller", 8), ("tdm_controller_4", "tdm_controller_4", 4)):
    zeros = [(0,) * channels] * (vectors.TDM_RUN - 6)
    tdm_case(name + "_out", test, channels, TDM_PINS, "sdout", vectors.tdm_frames(channels, 6, 0x00C3) + zeros)
    tdm_case(name + "_in", test, channels, TDM_PINS, "sdin", vectors.tdm_frames(channels, vectors.TDM_RUN, 0x5A00))


# ---------------------------------------------------------------- SDA2506
SDA_PINS = {"ce": 0, "clk": 1, "d": 2}


def sda():
    memory = bytearray(vectors.SDA_CONTENT)

    def read(address):
        a = "%02X" % address
        return ["addr: " + a, "read: " + a, "read", "CB: 00", "%02X" % memory[address]]

    out = []
    for address in vectors.SDA_READS:
        out += read(address)
    for address, value in vectors.SDA_WRITES:
        memory[address] = value
        out += ["data: %02X" % value, "addr: %02X" % address, "CB: 01", "Write to %02X: %02X" % (address, value)]
        out += read(address)
    address = vectors.SDA_ERASE
    memory[address] = 0xFF
    out += ["addr: %02X" % address, "CB: 01", "Erase: %02X" % address]
    return out + read(address)


for name, test in (("sda_memory", "sda_memory"), ("sda_controller", "sda_controller")):
    case(name, test, SDA_PINS, ["sda2506:ce=ce:clk=clk:d=d"], ["sda2506=cmd:databyte"], sda(),
         flip("d", "clk", 30), step_ns=1000)

# ---------------------------------------------------------------- AC'97
AC97_PINS = {"bit_clk": 0, "sdata_in": 1, "sdata_out": 2, "sync": 3}


def ac97():
    """Each slot of the eleven frames in the capture, out and in: the four of vectors.py, then zeros; the codec has
    four of its own."""
    def slots(frames, n):
        tag, values = frames[n] if n < len(frames) else (0, [])
        return ["%04x" % tag] + ["%05x" % value for value in values] + ["00000"] * (12 - len(values))

    return [value for n in range(11)
            for pair in zip(slots(vectors.AC97_WIRE, n), slots(vectors.AC97_IN, n)) for value in pair]


case("ac97_controller", "ac97_controller", AC97_PINS,
     ["ac97:sync=sync:clk=bit_clk:out=sdata_out:in=sdata_in"], ["ac97=slot-out-raw:slot-in-raw:error"], ac97(),
     flip("sdata_out", "bit_clk", 100), step_ns=1)

# ---------------------------------------------------------------- Maple bus
MAPLE_PINS = {"sdcka": 0, "sdckb": 1}
MAPLE_DECODERS = ["maple_bus:sdcka=sdcka:sdckb=sdckb"]
MAPLE_ANNOTATIONS = ["maple_bus=start:end:size:source:dest:command:data:checksum:frame-error:checksum-error:size-error"]


def maple(*frames):
    out = []
    for frame in frames:
        check = 0
        for byte in frame:
            check ^= byte
        names = ["Size", "SrcAP", "DstAP", "Cmd"] + ["Data"] * (len(frame) - 4)
        out += (["Start pattern"] + ["%s: %02X" % pair for pair in zip(names, frame)]
                + ["Cksum: %02X" % check, "End pattern"])
    return out


case("maple_peripheral", "maple_peripheral", MAPLE_PINS, MAPLE_DECODERS, MAPLE_ANNOTATIONS,
     maple(vectors.MAPLE_REQUEST, vectors.MAPLE_ANSWER), flip("sdckb", "sdcka", 12), step_ns=10)
case("maple_host", "maple_host", MAPLE_PINS, MAPLE_DECODERS, MAPLE_ANNOTATIONS,
     maple(vectors.MAPLE_REQUEST, vectors.MAPLE_ANSWER, vectors.MAPLE_REQUEST, vectors.MAPLE_LONG),
     flip("sdckb", "sdcka", 12), step_ns=10)

# ---------------------------------------------------------------- FlexRay
def crc(bits, poly, size, start):
    register = start
    for bit in bits:
        feed = (register >> size - 1) ^ bit
        register = (register << 1) & (1 << size) - 1
        if feed & 1:
            register ^= poly
    return register


def flexray(frame_id, cycle, payload, spoil=None):
    """What a decoder reads of a data frame: the CRC values of the standard are worked out here."""
    bits = lambda value, count: [value >> count - 1 - i & 1 for i in range(count)]
    covered = bits(0, 2) + bits(frame_id, 11) + bits(len(payload) // 2, 7)
    header_crc = crc(covered, 0x385, 11, 0x01A)
    frame = [0, 0, 1] + covered + bits(header_crc, 11) + bits(cycle, 6)
    frame += [bit for byte in payload for bit in bits(byte, 8)]
    frame_crc = crc(frame, 0x5D6DCB, 24, 0xFEDCBA)
    got = list(payload)
    if spoil is not None:
        got[spoil - 5] ^= 0x10                          # the byte of the frame with its 5 of header
    return (["Transmission start sequence", "FSS", "Reserved bit: 0",
             "Payload preamble indicator: 0", "Null frame indicator: data frame", "Sync frame indicator: 0",
             "Startup frame indicator: 0", "Frame ID: %d" % frame_id, "Payload length: %d" % (len(payload) // 2),
             "Header CRC: 0x%X (OK)" % header_crc, "Cycle: %d" % cycle]
            + ["Data byte %d: 0x%02x" % pair for pair in enumerate(got)]
            + ["Frame CRC: 0x%X (%s)" % (frame_crc, "OK" if spoil is None else "bad"), "Frame end sequence"])


FLEXRAY_ANNOTATIONS = ["flexray=tss:fss:reserved-bit:ppi:null-frame:sync-frame:startup-frame:id:length:header-crc"
                       ":cycle:data-byte:frame-crc:fes"]

for name, test, rate in (("flexray_10m", "flexray_10m", 10_000_000), ("flexray_2m5", "flexray_slower", 2_500_000)):
    # "busy" is a pin of a neighbour: it makes the capture go on after the last edge of the frame.
    decoder = "flexray:channel=%s:bitrate=%d"
    case(name + "_out", test, {"txd": 0, "busy": 2}, [decoder % ("txd", rate)], FLEXRAY_ANNOTATIONS,
         flexray(*vectors.FLEXRAY_OUT), flip("txd", "txd", 20), step_ns=1)
    # What the chip was given to hear: the good frame and the one with a wrong byte.
    case(name + "_in", test, {"rxd": 1, "busy": 2}, [decoder % ("rxd", rate)], FLEXRAY_ANNOTATIONS,
         flexray(*vectors.FLEXRAY_IN) + flexray(*vectors.FLEXRAY_IN, spoil=9), flip("rxd", "rxd", 20), step_ns=1)

# ---------------------------------------------------------------- AUD
AUD_PINS = {"d0": 0, "d1": 1, "d2": 2, "d3": 3, "ck": 4, "sync": 5}

for name, test in (("aud_source", "aud_source"), ("aud_probe", "aud_probe")):
    case(name, test, AUD_PINS, ["aud:audck=ck:naudsync=sync:audata3=d3:audata2=d2:audata1=d1:audata0=d0"],
         ["aud=dest"], ["0x%08X" % address for address in vectors.AUD_ADDRESSES], flip("d0", "ck", 6), step_ns=10)

if __name__ == "__main__":
    import judge

    judge.CASES.clear()
    judge.CASES.update(CASES)
    if all(argument.startswith("-") for argument in sys.argv[1:]):
        sys.argv.append("--all")
    raise SystemExit(judge.main())
