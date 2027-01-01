"""Cases for the independent judge, in the form of verif/sigrok/cases.py, which does not change. From the root:

    verif/sigrok/sim_build/venv/bin/python examples/pulse_family/sigrok_cases.py --bad              # all of them
    verif/sigrok/sim_build/venv/bin/python examples/pulse_family/sigrok_cases.py sony_remote --raw  # one

The decoder reads the wire of a test of protocol.py. What it has to read comes from samples.py, in the order in which
each item starts, as judge.py sorts them."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.extend([str(HERE), str(HERE.parents[1] / "verif" / "sigrok")])

from cases import Case                          # noqa: E402  the one of verif/sigrok
import samples                                  # noqa: E402


def case(name, test, pins, step_ns, decoder, annotations, events, edge, offset_us, us):
    """The bad case turns the first pin over, offset_us after its edge number `edge`, for `us`."""
    pin = next(iter(pins))
    flip = {"pin": pin, "ref": pin, "edge": edge, "offset_ns": round(offset_us * 1000), "duration_ns": round(us * 1000)}
    # kind "i2s": judge.py compares the whole list of names with ==
    return Case(name="pulsefam_" + name, folder="examples/pulse_family", test=r"protocol\.%s$" % test, pins=pins,
                step_ns=step_ns, decoders=[decoder], annotations=["%s=%s" % (decoder.split(":")[0], annotations)],
                kind="i2s", expected={"events": events}, bad_bit=flip)


def sony_events(keys):
    events = []
    for command, address, extended, bits in keys:
        events += ["Start", "Command: 0x%02X" % command, "Address: 0x%02X" % address]
        events += ["Extended: 0x%02X" % extended] if bits == 20 else []
    return events


def rc6_events(keys):
    """The decoder writes the beginning of a key twice, unless the first bit of the address is not the toggle bit and
    there is no edge between them. The last key has no edge behind it: the decoder
    gives only its beginning."""
    events = []
    for address, command, toggle, mode, _ in keys:
        beginning = ["Synchronisation", "Startbit", "Field: %d" % mode, "Toggle: %d" % toggle]
        first = address >> (15 if address > 255 else 7)
        events += [text for text in beginning for _ in range(2 if first == toggle else 1)]
        events += ["Address: %02X" % address, ("Data: %02X" if mode == 0 else "Data: %X") % command]
    return events[:-2]


def led_events(pictures, order):
    """In the order of the wire. The last bit of the last picture has no end, and so its last lamp is not read."""
    events = []
    for picture in pictures:
        for colour in picture:
            events.append("#" + "".join("%02x" % colour["RGBW".index(name)] for name in order))
        events.append("RESET")
    return events[:-2]


def leds(name, test, pin, wire, pictures, order, edge):
    wide = "RGBW" if len(order) == 4 else "GRB"          # sigrok has no GRBW. The name of a place changes nothing here
    return case(name, test, {pin: wire}, 10, "rgb_led_ws281x:din=%s:wireorder=%s:textorder=wire" % (pin, wide),
                "rgb:reset", led_events(pictures, order), edge, 0.45, 0.3)


CEC_NAMES = {0: "TV", 4: "Playback_1", 5: "AudioSystem", 15: "Broadcast"}
CEC_OPCODES = {0x04: "IMAGE_VIEW_ON", 0x82: "ACTIVE_SOURCE", 0x8C: "GIVE_DEVICE_VENDOR_ID", 0x36: "STANDBY",
               0x71: "GIVE_AUDIO_STATUS", 0x46: "GIVE_OSD_NAME", 0x83: "GIVE_PHYSICAL_ADDRESS",
               0x8F: "GIVE_DEVICE_POWER_STATUS"}


def cec_events(messages):
    """messages: [(bytes, taken)], with None for a first byte that nobody takes. Without the last one of the recording,
    which has no edge behind it."""
    events = []
    for data, taken in messages:
        text = "HDR: %s, %s" % (CEC_NAMES[data[0] >> 4], CEC_NAMES[data[0] & 15])
        text += " | OPC: " + (CEC_OPCODES[data[1]] if len(data) > 1 else "PING" if taken is not None else
                              "NONE. Aborted cmd")
        if len(data) > 2:
            text += " | OPS: " + ", ".join("0x%02x" % byte for byte in data[2:])
        events += [":".join("%02x" % byte for byte in data), text + " | R: " + ("ACK" if taken else "NACK")]
    return events


def cec(name, test, messages, edge):
    return case(name, test, {"cec": 0}, 10_000, "cec:cec=cec", "frame:section:warning", cec_events(messages), edge,
                1_000, 800)


def wiegand(name, test, cards):
    bits = [samples.card_bits(*card) for card in cards]
    return case(name, test, {"d0": 0, "d1": 1}, 1_000, "wiegand:d0=d0:d1=d1:bitwidth_ms=2", "state",
                ["%d bits %s" % (len(b), "".join(map(str, b))) for b in bits], 9, 300, 50)


def em4100(numbers):
    events = []
    for number in numbers:
        digits = "%010X" % number
        events += ["Header", "Tag: " + digits]
        for place, digit in enumerate(digits):
            events += ["%s: %s" % ("Version/customer" if place < 2 else "Data", digit), "Row parity: OK"]
        events += ["Column parity %d: OK" % n for n in (1, 2, 3, 4)] + ["Stop bit"]
    return events


def rfid(name, tag):
    """The tag sends its number three times. The decoder takes the silence before the first one for a bit, and so it
    reads the second and the third."""
    return case(name, "rfid_tag/coding=manchester/tag=%d" % tag, {"data": 0}, 1_000, "em4100:data=data",
                "header:version-customer:data:rowparity-ok:rowparity-err:colparity-ok:colparity-err:stopbit:tag",
                em4100([samples.TAGS[tag]] * 2), 130, 50, 200)


def caliper_events(readings):
    return ["%s%s" % (value, unit) for value, unit in readings]


def climate_events(climates):
    events = []
    for climate in climates:
        data = samples.climate_bytes(*climate)
        bytes_read = ["Byte: 0x%02x" % byte for byte in data]
        events += ["Start", "Response", bytes_read[0], "Humidity: %.1f %%" % climate[0], bytes_read[1],
                   bytes_read[2], "Temperature: %.1f °C" % climate[1], bytes_read[3], bytes_read[4], "Checksum: OK"]
    return events


SONY, RC6 = samples.SIRC_KEYS, samples.RC6_KEYS
CASES = {entry.name: entry for entry in [
    case("sony_remote", "sony_remote", {"ir": 0}, 10_000, "ir_sirc:ir=ir",
         "start:command:address:extended:warning", sony_events(SONY[:1] + SONY), 7, 100, 700),
    case("rc6_remote", "rc6_remote", {"ir": 0}, 10_000, "ir_rc6:ir=ir", "sync:startbit:field:togglebit:address:command",
         rc6_events([*RC6, RC6[0]]), 20, 100, 440),
    leds("led_strip_rgb", "led_strip/kind=ws2812b_v5", "din", 0, [samples.LEDS, samples.LEDS[:1]], "GRB", 17),
    leds("led_strip_rgbw", "led_strip/kind=sk6812", "din", 0, [samples.LEDS_W, samples.LEDS_W[:1]], "GRBW", 17),
    cec("cec_initiator", "cec_initiator",
        [(d, True) for d in samples.CEC_SENT] + [(b"\x40\x83", False), (b"\x45", False)], 9),
    cec("cec_follower", "cec_follower/off=-0.15",
        [(d, True) if d[0] & 15 in (4, 15) else (d[:1], None) for d in samples.CEC_HEARD], 9),
    wiegand("card_reader", "card_reader/elsewhere=False", samples.CARDS), rfid("rfid_tag_0", 0), rfid("rfid_tag_1", 1),
    case("caliper", "caliper", {"clk": 0, "data": 1}, 1_000, "caliper:clk=clk:data=data", "measurement:warning",
         caliper_events(samples.READINGS[:3]), 9, 50, 50),
    case("climate_sensor", "climate_sensor/silent=False", {"sda": 0}, 1_000, "am230x:sda=sda",
         "start:response:byte:humidity:temperature:checksum",
         climate_events(samples.CLIMATES + 2 * samples.CLIMATES[-1:]), 30, 10, 10),
    case("climate_controller", "climate_controller/spoilt=False", {"sda": 0}, 1_000, "am230x:sda=sda",
         "start:response:byte:humidity:temperature:checksum", climate_events(4 * samples.CLIMATES), 30, 10, 10),
]}


def main():
    import judge
    judge.CASES.update(CASES)
    asked = [a for a in sys.argv[1:] if not a.startswith("-")]
    sys.argv[1:] = [a for a in sys.argv[1:] if a.startswith("-")] + (
        ["pulsefam_" + a for a in asked] if asked else list(CASES))
    return judge.main()


if __name__ == "__main__":
    raise SystemExit(main())
