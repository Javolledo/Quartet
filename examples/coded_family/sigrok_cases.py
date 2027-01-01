"""Cases for the independent judge, in the form of verif/sigrok/cases.py, which does not change. From the root:

    verif/sigrok/sim_build/venv/bin/python examples/coded_family/sigrok_cases.py --bad              # all of them
    verif/sigrok/sim_build/venv/bin/python examples/coded_family/sigrok_cases.py swim_device --raw  # one

The decoder reads the wire of a test of protocol.py. What it has to read comes from samples.py. The pin "rest" is a
neighbour's: it makes the recording go on, for a decoder that has to see the line rest after the last frame."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.extend([str(HERE), str(HERE.parents[1] / "verif" / "sigrok")])

from cases import Case                          # noqa: E402  the one of verif/sigrok
import samples as s                             # noqa: E402


def case(name, test, pins, step_ns, decoder, annotations, events, edge, offset_us, us, ref=None):
    """The bad case turns the first pin over, offset_us after edge number `edge` of it (or of pin `ref`), for `us`."""
    pin = next(iter(pins))
    flip = {"pin": pin, "ref": ref or pin, "edge": edge, "offset_ns": round(offset_us * 1000),
            "duration_ns": round(us * 1000)}
    # kind "i2s": judge.py compares the whole list of names with ==
    return Case(name="coded_" + name, folder="examples/coded_family", test=r"protocol\.%s$" % test, pins=pins,
                step_ns=step_ns, decoders=[decoder], annotations=["%s=%s" % (decoder.split(":")[0], annotations)],
                kind="i2s", expected={"events": events}, bad_bit=flip)


def dsi_events():
    return [text for level in s.DSI_LEVELS
            for text in ("Startbit: 0", "Data: %02X" % level, "Level: %d%%" % (level / 2.55))]


def qi_events():
    events = []
    for packet in s.QI_PACKETS:
        data = ["%02x" % byte for byte in s.qi_packet(*packet)]
        events += data[:-1] + ["Checksum OK", data[-1]]
    return events


def j1850_events():
    mine, theirs = s.J1850_FRAMES[:2], s.J1850_FRAMES[2:]
    events = []
    for frame in [*mine, *theirs, s.J1850_WINNER, mine[0]]:
        crc = "%02x" % s.crc_j1850(frame)
        events += ["1x SOF", *("%02x" % byte for byte in frame), crc, crc, "EOF"]
    return events


def t55_events():
    events = ["Start gap", "Write mode exit"]                   # the field that comes on looks like this
    for page, block, data, lock, password in s.T55_WRITES:
        events += ["Start gap", "Opcode: 1%d" % page]
        events += [] if password is None else ["Password: %X" % password]
        events += ["Lock: %d" % lock, "Data: %X" % data, "Addr: %d" % block, "Write mode exit"]
    return events + ["Start gap", "Opcode: 00", "Write mode exit"]


def swim_command(name, address, data):
    return [name, "byte count 0x%02x" % len(data), "address 0x%06x" % address, *("0x%02x" % byte for byte in data)]


SWIM_START = ["enter sequence", "synchronization frame", "system reset",
              *swim_command("write on-the-fly", s.SWIM_ADDRESS, s.SWIM_DATA),
              *swim_command("read on-the-fly", s.SWIM_ADDRESS, s.SWIM_DATA),
              "synchronization frame", "synchronization frame"]      # the programmer's low, and the answer


def sdq_events(reads, refused=()):
    events = []
    for data in [*([0xCC, 0xF0, address, 0, *s.sdq_answer(address, count)] for address, count in reads),
                 *([*command, 0xFF, 0xFF] for command in refused)]:
        events += ["Break", "Break", *("Byte: 0x%02x" % byte for byte in data)]      # reset, presence
    return events


def ev1527_events():
    """The decoder wants a code from the first edge on, and a real EV1527 begins with the synchronization. So it reads
    the first frame one place late, and has the synchronization of each next one as the end of the one before."""
    def frame(bits):
        keys = ", ".join("K%d = %s" % (i, bit) for i, bit in enumerate(bits[20:]))
        return [*bits[:21], keys, *bits[21:], "Sync"]
    first, last = (s.ev1527_bits(*key) for key in s.EV1527)
    return [*frame("U" + first[:23]), *frame(first), *frame(last), *last[:23]]          # no edge after the last bit


def pjdl(mode):
    events = [text for frame in s.PJDL_FRAMES for text in ("FRAME INIT", *("%02x" % byte for byte in frame))]
    return case("pjdl_mode%d" % mode, "pjdl_sender/mode=%d" % mode, {"data": 0}, 100, "pjdl:data=data:mode=%d" % mode,
                "byte:frame_init:sync_loss", events, 20, 10, 15)


CASES = {entry.name: entry for entry in [
    case("dsi_controller", "dsi_controller/rate=600", {"dsi": 0, "rest": 3}, 1_000, "dsi:dsi=dsi", "level:raw", dsi_events(),
         9, 200, 300),
    case("qi_phone", "qi_phone", {"qi": 0}, 1_000, "qi:qi=qi",
         "byte-data:packet-checksum-ok:packet-checksum-err:byte-error", qi_events(), 40, 100, 60),
    case("j1850_node", "j1850_node", {"data": 0}, 1_000, "sae_j1850_vpw:data=data", "sof:byte:ifs:csum:warn",
         j1850_events(), 12, 20, 20),
    # the decoder reads the carrier itself. The bad case makes a pulse of field inside a gap, which the envelope marks
    case("t55xx_writer", "t55xx_writer", {"data": 2, "env": 0}, 1_000, "t55xx:data=data:w_gap=8:start_gap=12",
         "start_gap:opcode:password:lock:data:address:write_mode_exit", t55_events(), 8, 35, 50, ref="env"),
    case("swim_programmer", "swim_programmer", {"swim": 0, "rest": 3}, 10, "swim:swim=swim",
         "enterseq:cmd:bytes:address:data-write:data-read:nack",
         SWIM_START + swim_command("write on-the-fly", 0x50C0, s.SWIM_LONG[:11])
         + swim_command("write on-the-fly", 0x50CB, s.SWIM_LONG[11:])
         + swim_command("read on-the-fly", 0x50C0, s.SWIM_LONG), 60, 0.5, 0.5),
    case("swim_device", "swim_device", {"swim": 0, "rest": 3}, 10, "swim:swim=swim",
         "enterseq:cmd:bytes:address:data-write:data-read:nack", SWIM_START + ["nack"], 60, 0.5, 0.5),
    case("sdq_host", "sdq_host", {"sdq": 0}, 100, "sdq:sdq=sdq:bitrate=14000", "byte:break", sdq_events(s.SDQ_READS),
         20, 5, 20),
    case("sdq_battery", "sdq_battery", {"sdq": 0}, 100, "sdq:sdq=sdq:bitrate=10000", "byte:break",
         sdq_events(s.SDQ_READS, s.SDQ_REFUSED), 20, 5, 20),
    case("garage_ev1527", "garage_remote/code=ev1527", {"data": 4, "rest": 3}, 1_000,
         "rc_encode:data=data:linecoding=xx1527",
         "bit-0:bit-1:bit-U:bit-sync:code-word-data", ev1527_events(), 60, 100, 100),
    case("garage_pt2262", "garage_remote/code=pt2262", {"data": 4, "rest": 3}, 1_000,
         "rc_encode:data=data:linecoding=SC52x2/HX22x2", "bit-0:bit-1:bit-f:bit-U:bit-sync",
         [*s.PT2262.replace("F", "f"), "Sync"] * 2, 10, 100, 100),
    pjdl(1), pjdl(2), pjdl(4),
]}


def main():
    import judge
    judge.CASES.update(CASES)
    asked = [a for a in sys.argv[1:] if not a.startswith("-")]
    sys.argv[1:] = [a for a in sys.argv[1:] if a.startswith("-")] + (
        ["coded_" + a for a in asked] if asked else list(CASES))
    return judge.main()


if __name__ == "__main__":
    raise SystemExit(main())
