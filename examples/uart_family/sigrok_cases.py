"""Cases for the independent judge, in the form of verif/sigrok/cases.py, which does not change. From the root:

    verif/sigrok/sim_build/venv/bin/python examples/uart_family/sigrok_cases.py --bad            # all of them
    verif/sigrok/sim_build/venv/bin/python examples/uart_family/sigrok_cases.py sbus_out --raw   # one

A "_out" case reads what the chip sends. A "_in" case reads what the device of the test sends: the test asserts that the
chip gives its computer those same values."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.extend([str(HERE), str(HERE.parents[1] / "verif" / "sigrok"), str(HERE.parents[1] / "sw")])

from cases import Case                          # noqa: E402  the one of verif/sigrok
import samples                                  # noqa: E402
import uart_family as lib                       # noqa: E402

FOLDER = "examples/uart_family"


def names(case, test, pins, step_ns, decoders, annotations, events, bad_bit):
    # kind "i2s": judge.py compares the whole list of names with ==
    return Case(name="uartfam_" + case, folder=FOLDER, test=r"protocol\.%s$" % test, pins=pins, step_ns=step_ns,
                decoders=decoders, annotations=annotations, kind="i2s", expected={"events": events}, bad_bit=bad_bit)


def flip(pin, edge, offset_ns, duration_ns):
    return {"pin": pin, "ref": pin, "edge": edge, "offset_ns": offset_ns, "duration_ns": duration_ns}


# -- MIDI: the decoder keeps running status and reads real time bytes inside other messages --------------------------
def _real_time(name):
    return "System Realtime: %s" % name


def _note(channel, kind, note, name, velocity):
    return "Channel %d: %s (note = %d '%s', velocity = %d)" % (channel, kind, note, name, velocity)


# in the order of the byte in which each one starts
MIDI_EVENTS = [
    _note(1, "note on", 60, "C4", 100), _real_time("timing clock"), _real_time("start"),
    _note(1, "note on", 64, "E4", 101), _note(1, "note off", 60, "C4", 0),
    "Channel 2: control change 'channel volume MSB (formerly main volume)' (param = 0x63)", _real_time("timing clock"),
    "Channel 3: program change to instrument 6 (assuming Electric Piano 2)",
    "Channel 1: pitch bend change 0x10 0x4e (10000)",
    "system exclusive: for 'Roland' with payload 0x10 0x42", _real_time("stop"),
    _note(1, "note off", 64, "E4", 33), _note(10, "note on", 38, "assuming Acoustic Snare", 127)]


def midi(case, pin):
    return names(case, case, {pin: 0 if case == "midi_out" else 1}, 500,
                 ["uart:rx=%s:baudrate=31250" % pin, "midi"],
                 ["uart=rx-warning", "midi=text-verbose:text-sysreal-verbose:text-error"], MIDI_EVENTS,
                 flip(pin, 12, 40_000, 32_000))


# -- DMX512 ------------------------------------------------------------------------------------------------------------
def _dmx_events(packets):
    events = []
    for code, data in packets:
        events += ["BREAK", "STARTCODE %d" % code]
        events += ["DATABYTE %d: %d" % (slot, value) for slot, value in enumerate(data, 1)]
    return events


def dmx(case, pin, wire, packets):
    return names(case, case, {pin: wire}, 500,     # 500 ns: the judge then records 2 ms more
                 ["uart:rx=%s:baudrate=250000:stop_bits=2.0" % pin, "dmx512"],
                 ["dmx512=break:startcode:databyte:warning:error"], _dmx_events(packets), flip(pin, 60, 5_000, 4_000))


# -- SBUS --------------------------------------------------------------------------------------------------------------
def _sbus_events(frames):
    events = []
    for f in frames:
        events += ["0x0f", *map(str, f.channels), *("%d" % bool(flag) for flag in f[1:]), "0x00"]
    return events


def sbus(case, pin, wire):
    return names(case, case, {pin: wire}, 500,
                 ["uart:rx=%s:baudrate=100000:parity=even:stop_bits=2.0:invert_rx=yes" % pin, "sbus_futaba"],
                 ["uart=rx-warning:rx-parity-err",
                  "sbus_futaba=header:proportional:digital:framelost:failsafe:footer:warning"],
                 _sbus_events(samples.SBUS_FRAMES), flip(pin, 40, 22_000, 10_000))


# -- Modbus RTU: tx of the decoder is the client's wire, rx the server's ---------------------------------------------
def _registers(data):
    return ["0x{0:04X} / {0}".format(int.from_bytes(data[i:i + 2], "big")) for i in range(0, len(data), 2)]


def _modbus_events():
    """The annotations in order of time: the request, then the answer, of each transaction."""
    who = "Slave ID: %d" % samples.MODBUS_SERVER
    read = {1: "Function 1: Read Coils", 3: "Function 3: Read Holding Registers",
            4: "Function 4: Read Input Registers"}
    events = []
    for request, reply in samples.MODBUS_TRANSACTIONS:
        function = request[0]
        address, value = (int.from_bytes(request[i:i + 2], "big") for i in (1, 3))
        if function in read:
            start = "Start at address 0x{:X} / {:d}".format(address, 10000 * function + 1 + address)
            events += [who, read[function], start, "Read %d units of data" % value, "CRC correct", who]
            values = ["{:08b}".format(b) for b in reply[2:]] if function == 1 else _registers(reply[2:])
            events += [read[function], "Byte count: %d" % reply[1], *values]
        elif function == 6:
            one = [who, "Function 6: Write Single Register", "Address 0x{:X} / {:d}".format(address, address + 30000),
                   "Register Value 0x{0:X} / {0:d}".format(value)]
            events += one + ["CRC correct"] + one
        else:
            both = ["Function 16: Write Multiple Registers",
                    "Start at address 0x{:X} / {:d}".format(address, 30001 + address), "Write %d Registers" % value]
            # the decoder prints the data of a request byte by byte
            events += [who, *both, "Byte count: %d" % request[5], *("Value 0x%X" % b for b in request[6:]),
                       "CRC correct", who, *both]
        events.append("CRC correct")
    return events


def modbus(case, client_wire, server_wire, chip_pin):
    pins = {"client": client_wire, "server": server_wire}
    kinds = ["%s-%s" % (side, kind) for side in ("sc", "cs")
             for kind in ("server-id", "function", "crc", "address", "data", "length", "error")]
    return names(case, case, pins, 1000,
                 ["uart:tx=client:rx=server:baudrate=19200:parity=even", "modbus:scchannel=RX:cschannel=TX"],
                 ["modbus=" + ":".join(kinds)], _modbus_events(), flip(chip_pin, 10, 80_000, 52_000))


# -- NMEA 0183: the decoder reads the bytes, pynmea2 the sentences (protocol.py) -------------------------------------
NMEA_BYTES = b"".join(b"$%s*%02X\r\n" % (body.encode(), lib.nmea_checksum(body.encode()))
                      for body in samples.NMEA_BODIES)


def nmea(baud):
    return Case(name="uartfam_nmea_%d" % baud, folder=FOLDER, test=r"protocol\.nmea_talker/baud=%d$" % baud,
                pins={"tx": 0}, step_ns=1000, decoders=["uart:tx=tx:baudrate=%d" % baud],
                annotations=["uart=tx-data:tx-warning"], kind="uart", expected={"tx": list(NMEA_BYTES), "rx": []},
                bad_bit=flip("tx", 20, int(1.3e9 / baud), int(1e9 / baud)))


# -- SDI-12: sigrok has no decoder of it; its UART decoder reads the characters, the parity and the breaks -------------
def sdi12():
    events = []
    for command, reply in samples.SDI_EXCHANGES:
        events += ["Break condition", "00"] + ["%02X" % b for b in (command + reply + "\r\n").encode()]
    return names("sdi12", "sdi12_recorder", {"bus": 0}, 5000,
                 ["uart:rx=bus:baudrate=1200:data_bits=7:parity=even:invert_rx=yes"],
                 ["uart=rx-data:rx-break:rx-parity-err"], events, flip("bus", 20, 1_100_000, 833_000))


CASES = {case.name: case for case in [
    midi("midi_out", "tx"), midi("midi_in", "rx"),
    dmx("dmx_controller", "tx", 0, samples.DMX_PACKETS),
    dmx("dmx_lamp", "rx", 1, samples.DMX_PACKETS + [(0, samples.slots(512, 7))]),
    sbus("sbus_out", "tx", 0), sbus("sbus_in", "rx", 1),
    modbus("modbus_server", client_wire=1, server_wire=0, chip_pin="server"),
    modbus("modbus_client", client_wire=0, server_wire=1, chip_pin="client"),
    nmea(4_800), nmea(38_400), sdi12()]}


def main():
    import judge
    judge.CASES.update(CASES)
    asked = [a for a in sys.argv[1:] if not a.startswith("-")]
    sys.argv[1:] = [a for a in sys.argv[1:] if a.startswith("-")] + (
        ["uartfam_" + a for a in asked] if asked else list(CASES))
    return judge.main()


if __name__ == "__main__":
    raise SystemExit(main())
