"""Downloads the captures of catalogue.py, checks their hashes, cuts them and asks sigrok what is on their wires.

    python -B verif/captures/fetch.py                 # the subset that protocol.py runs by default
    python -B verif/captures/fetch.py all             # everything, or any piece of a name: can, hello_world, ...

The result is one JSON file per case in sim_build/cases: the edges of the wires and what sigrok reads there. The decoders
run in the container of verif/sigrok (docker build -t quartet-sigrok verif/sigrok/), so the expected result never
comes from code of ours. The captures are untrusted data: they are only read as a zip with a text and bytes.
"""
from argparse import ArgumentParser
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.parse
import urllib.request
import zipfile

import catalogue
import witness

HERE = Path(__file__).resolve().parent
BUILD = HERE / "sim_build"
RAW, CASES = BUILD / "raw", BUILD / "cases"
URL = "https://raw.githubusercontent.com/sigrokproject/sigrok-dumps/%s/%s"
FRAMES = int(os.getenv("CAPTURE_FRAMES", "300"))           # longer captures are cut after this many frames
MAX_CHUNK = 1 << 28                                        # bytes: a member of the zip that claims more is refused
MAX_EDGES = 2_000_000

# One or two small captures of each kind, and the ones that show a difference.
SUBSET = ("hello_world_8n1_115200", "hello_world_7e1_115200", "uart/errors/glitch_0x4f_0x4b_0x0a",
          "dmx4all_mini_usb_dmx/1mhz_all_85", "lin_generated/single_frame", "lin_generated/malformed2",
          "msg_222_5bytes", "extmsg_11223344_7bytes", "asdfgh_no_inhibit", "cpol0_cpha0_trigger_cs_falling_ok",
          "cpol1_cpha1_trigger_cs_falling_ok", "spi/adxl345/adxl345_registers",
          "spi/adf4351/set-4000mhz", "spi/max7219/max7219_4x",
          "at45db161e_basic:tap", "at25sf041:tap",
          "ad5258_read_32_write_63_read_63", "24aa025uid_seqrndread8_pagewrite8", "wii_nunchuk_init_reg_3xdata",
          "24aa025uid_bytewrite128_6ms_delay", "usb_led_eeprom_and_sensor_snippet",
          "ir/sirc/sirc-2", "caliper55.55mm", "am2302_1mhz_3samples", "am2301_24mhz", "lan8720a_read_write_read",
          "cmd55_r1_acmd51_r1", "flash_prog/sample1:entry", "maplin_l95ar_three_a", "em4100_01092ade55_keyfob",
          "0x02_32bytes:listen", "152bit_spi:listen", "2ch-32bit-8khz",
          "midi_idle:midi", "flexray_2s16_1d2_one_cycle", "sle4442_atr", "blaupunkt-enter-wrong-code2")


def select(wanted):
    """Cases whose name has one of the words. "all" is everything, "subset" or nothing is SUBSET."""
    words = wanted or ["subset"]
    if "subset" in words:
        words = [w for w in words if w != "subset"] + list(SUBSET)
    return [c for c in catalogue.cases() if "all" in words or any(w in c.name for w in words)]


def stem(case):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", case.name) + f"-{FRAMES}"


def prepared(case):
    path = CASES / (stem(case) + ".json")
    return json.loads(path.read_text()) if path.exists() else None


def download(path, digest):
    file = RAW / (digest + ".sr")
    if not file.exists():
        url = URL % (catalogue.COMMIT, urllib.parse.quote(path))
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"{path}: the download does not have the pinned hash")
        part = file.with_suffix(f".{os.getpid()}.{id(data)}")
        part.write_bytes(data)
        part.replace(file)
    elif hashlib.sha256(file.read_bytes()).hexdigest() != digest:
        raise ValueError(f"{file.name}: the cached file does not have the pinned hash")
    return file


class Capture:
    """A .sr file of sigrok: a zip with the text `metadata` and the samples in logic-1, or logic-1-1, -2, ..."""

    def __init__(self, path):
        self.zip = zipfile.ZipFile(path)
        meta = configparser.ConfigParser()
        meta.read_string(self.zip.read("metadata").decode())
        device = meta[next(s for s in meta.sections() if s.startswith("device"))]
        number, unit = device["samplerate"].split()
        # libsigrok reads "m" as mega too, and one capture of the ADXL345 says mHz
        self.rate = round(float(number) * {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "mHz": 1e6, "GHz": 1e9}[unit])
        self.unit = int(device.get("unitsize", "1"))
        # Some captures have a second line in a name, with the trigger
        self.probes = {v.splitlines()[0].strip(): int(k[5:]) - 1 for k, v in device.items() if re.fullmatch(r"probe\d+", k)}
        chunks = [n for n in self.zip.namelist() if re.fullmatch(r"logic-1(-\d+)?", n)]
        self.chunks = sorted(chunks, key=lambda n: int(n.split("-")[2]) if n.count("-") > 1 else 0)

    def parts(self, every):
        """The bytes of the samples, chunk by chunk. every: only one sample of so many, for hours of a slow signal."""
        for chunk in self.chunks:
            if every == 1:
                if self.zip.getinfo(chunk).file_size > MAX_CHUNK:
                    raise ValueError("chunk too large")
                yield self.zip.read(chunk)
                continue
            with self.zip.open(chunk) as file:
                while data := file.read(every * self.unit << 16):
                    yield b"".join(data[i:i + self.unit] for i in range(0, len(data), every * self.unit))

    def samples(self, names, every=1):
        """Bytes per part of the file, with the wire names[i] in bit i."""
        bits = [self.probes[name] for name in names]
        for data in self.parts(every):
            count = len(data) // self.unit
            word = 0
            for i, bit in enumerate(bits):
                table = bytes((value >> bit % 8 & 1) << i for value in range(256))
                word |= int.from_bytes(data[bit // 8:count * self.unit:self.unit].translate(table), "little")
            yield word.to_bytes(count, "little")


def frame_counter(case, names, rate):
    """Function of (sample, levels before, levels after) that says when a frame begins. To cut long captures."""
    if "fmt" in case.settings:
        data, parity = int(case.settings["fmt"][0]), case.settings["fmt"][1] != "n"
        busy = (0.9 + data + parity) * rate / case.settings["baud"]
        until = [0]

        def starts(at, old, new):
            if old & 1 and not new & 1 and at >= until[0]:
                until[0] = at + busy
                return True
        return starts
    if case.protocol in ("spi", "tap", "listen"):
        cs = 1 << names.index(case.channels["cs"])
        return lambda at, old, new: bool(old & cs and not new & cs)
    if case.protocol == "i2c":                              # a START: SDA falls while SCL stays high
        return lambda at, old, new: bool(old & 1 and not new & 1 and old & 2 and new & 2)
    if case.protocol == "can":
        since = [None]                                      # when the line last went up
        gap = 8 * rate / case.settings["rate"]              # inside a frame it is never recessive that long

        def starts(at, old, new):
            if new & 1:
                since[0] = at
            elif old & 1:
                return since[0] is None or at - since[0] >= gap
        return starts
    if case.protocol == "led":                              # a picture: the line goes up after 50 us or more
        fell = [None]

        def starts(at, old, new):
            if not new & 1:
                fell[0] = at
            elif fell[0] is None or at - fell[0] > 50e-6 * rate:
                return True
        return starts
    return None


def read(case, path):
    """(rate, samples as one byte each, first levels, [(sample, levels)]) of the wires of the case, cut."""
    capture = Capture(path)
    every = case.settings.get("every", 1)
    capture.rate = case.settings.get("samplerate", capture.rate) // every
    names = list(case.channels.values())
    starts = frame_counter(case, names, capture.rate)
    limit, last_sample = case.settings.get("frames", FRAMES), round(case.settings.get("seconds", 1e9) * capture.rate)
    begin = round(case.settings.get("begin", 0) * capture.rate)     # before it the wires rest, so the times stay right
    data, edges, frames = bytearray(), [], 0
    first = last = None
    for chunk in capture.samples(names, every):
        offset = len(data)
        chunk = chunk[:max(0, last_sample + 1 - offset)]
        if not chunk:
            continue
        if offset < begin:
            rest = min(begin - offset, len(chunk))
            chunk = chunk[rest - 1:rest] * rest + chunk[rest:]
            first = last = chunk[0]
            data[:] = chunk[:1] * offset
            edges.clear()
        if first is None:
            first = last = chunk[0]
        before = int.from_bytes(bytes((last,)) + chunk[:-1], "little")
        changed = (int.from_bytes(chunk, "little") ^ before).to_bytes(len(chunk), "little")
        data += chunk
        for match in re.finditer(rb"[^\x00]", changed):
            at, value = offset + match.start(), chunk[match.start()]
            if starts and starts(at, last, value):
                frames += 1
                if frames > limit:
                    return capture.rate, data[:at], first, edges, True
            edges.append((at, value))
            last = value
            if len(edges) > MAX_EDGES:
                raise ValueError("too many edges")
        if len(data) > last_sample:
            return capture.rate, data[:last_sample], first, edges[:bisect_left(edges, (last_sample, 0))], True
    return capture.rate, data, first, edges, False


def sigrok(binary, rate, channels, decoders, annotations):
    """[(first sample, last sample, text)] of sigrok-cli over a file of one byte per sample."""
    command = ["docker", "run", "--rm", "--network", "none", "-v", f"{binary.parent}:/w:ro", "quartet-sigrok",
               "-i", f"/w/{binary.name}", *(() if binary.suffix == ".sr" else
                                            ("-I", f"binary:numchannels={channels}:samplerate={rate}")),
               "-P", decoders, "-A", annotations, "--protocol-decoder-samplenum"]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode or "Error" in result.stderr:
        raise RuntimeError(f"sigrok-cli: {result.stderr.strip()[-400:]}")
    rows = []
    for line in result.stdout.splitlines():
        span, _, rest = line.partition(" ")
        start, end = map(int, span.split("-"))
        rows.append((start, end, rest.split(": ", 1)[1]))
    return sorted(rows, key=lambda row: row[0])


def expect_uart(case, run, rate):
    baud, fmt = case.settings["baud"], case.settings["fmt"]
    parity = {"n": "none", "e": "even", "o": "odd"}[fmt[1]]
    rows = run(f"uart:rx=0:baudrate={baud}:data_bits={fmt[0]}:parity={parity}:stop_bits={fmt[2]}.0",
               "uart=rx-data:rx-parity-err:rx-warning:rx-break")
    bit = rate / baud
    frames, spans, false_starts, breaks = [], [], [], 0
    stops = (parity != "none") + int(fmt[2]) - 0.5        # bits after the data in which a stop or parity error lies
    for start, end, text in rows:
        if text == "Parity error":
            frames[-1][2] = True
        elif text == "Frame error":
            if frames and start - spans[-1][1] < stops * bit:
                frames[-1][1] = True
            else:
                false_starts.append(start)                  # a glitch: no byte
        elif text.startswith("Break"):
            breaks += 1
        else:
            frames.append([int(text, 16), False, False])
            spans.append((start, end))
    return dict(frames=frames, at=[s for s, _ in spans], false_starts=false_starts, breaks=breaks)


def expect_can(case, run, rate):
    rows = run(f"can:can_rx=0:nominal_bitrate={case.settings['rate']}", "can=fields:warnings")
    frames, frame = [], None
    for start, end, text in rows:
        if text == "Start of frame":
            frame = dict(at=start, data=[], remote=False, extended=False, ack=None, eof=False, warnings=[])
            frames.append(frame)
        elif frame is None:
            continue
        elif text.startswith("Identifier: ") or text.startswith("Full Identifier: "):
            frame["id"] = int(text.split(": ")[1].split()[0])
        elif text.startswith("Identifier extension bit"):
            frame["extended"] = "extended" in text
        elif text.startswith("Remote transmission request"):
            frame["remote"] = "remote" in text
        elif text.startswith("Data length code"):
            frame["dlc"] = int(text.split(": ")[1])
        elif text.startswith("Data byte"):
            frame["data"].append(int(text.split(": ")[1], 16))
        elif text.startswith("ACK slot"):
            frame["ack"] = [start, end, text.endswith(" ACK")]
        elif text == "End of frame":
            frame["eof"] = True
        elif "invalid" in text or "must" in text or "not" in text:
            frame["warnings"].append(text)
    return dict(frames=frames)


def expect_ps2(case, run, rate):
    rows = run("ps2:data=0:clk=1", "ps2=start-bit:word:parity-ok:parity-err:stop-bit")
    codes, at = [], []
    for start, _, text in rows:
        if text.startswith("Data: "):
            codes.append([int(text[6:], 16), True])
            at.append(start)
        elif text == "Parity error":
            codes[-1][1] = False
    return dict(codes=codes, at=at)


def expect_lin(case, run, rate):
    rows = run(f"uart:rx=0:baudrate={case.settings['baud']},lin:version=2", "lin")
    frames, frame = [], None
    for start, _, text in rows:
        if text.startswith("Break"):
            frame = dict(at=start, id=None, parity_ok=False, data=[], checksum=None, checksum_ok=True)
            frames.append(frame)
        elif frame is None:
            continue
        elif text.startswith("ID: "):
            frame["id"], frame["parity_ok"] = int(text.split()[1], 16), text.endswith("(ok)")
        elif text.startswith("Data: "):
            frame["data"].append(int(text.split()[1], 16))
        elif text.startswith("Checksum: "):
            frame["checksum"] = int(text.split()[1], 16)
        elif text == "Checksum invalid":
            frame["checksum_ok"] = False
    return dict(frames=frames)


def expect_spi(case, run, rate):
    names = list(case.channels)                             # bit i of a sample
    wires = ":".join(f"{'clk' if n == 'sck' else n}={names.index(n)}" for n in ("sck", "mosi", "miso", "cs") if n in names)
    mode = case.settings["mode"]
    rows = run(f"spi:{wires}:cpol={mode >> 1}:cpha={mode & 1}", "spi=mosi-transfer")
    rows = [(start, [int(b, 16) for b in text.split()]) for start, _, text in rows]
    rows = [row for row in rows if row[1]]                # a select without a clock carries nothing
    result = dict(transfers=[b for _, b in rows], at=[s for s, _ in rows])
    if "miso" in names:
        replies = run(f"spi:{wires}:cpol={mode >> 1}:cpha={mode & 1}", "spi=miso-transfer")
        result["replies"] = [[int(b, 16) for b in text.split()] for _, _, text in replies if text.strip()]
    return result


def expect_i2s(case, run, rate):
    rows = run("i2s:sck=0:ws=1:sd=2", "i2s=left:right")
    return dict(items=[[text.split()[0], int(text.split()[-1], 16)] for _, _, text in rows], at=[start for start, _, _ in rows])


def expect_i2c(case, run, rate):
    names = list(case.channels)
    rows = run(f"i2c:sda={names.index('sda')}:scl={names.index('scl')}",
               "i2c=start:repeat-start:stop:ack:nack:address-read:address-write:data-read:data-write")
    transfers, one = [], None                               # a transfer goes from a START to the next START or STOP
    for start, _, text in rows:
        if text.startswith("Start"):
            if one:
                one["end"] = start
            one = dict(at=start, end=None, address=None, read=False, ack=None, bytes=[])
            transfers.append(one)
        elif one is None:
            continue
        elif text == "Stop":
            one["end"], one = start, None
        elif text.startswith("Address"):
            one["address"], one["read"] = int(text.split()[-1], 16), " read" in text
        elif text.startswith("Data"):
            one["bytes"].append([int(text.split()[-1], 16), None])
        elif text in ("ACK", "NACK"):
            if one["bytes"]:
                one["bytes"][-1][1] = text == "ACK"
            else:
                one["ack"] = text == "ACK"
    return dict(transfers=transfers)


EXPECT = dict(uart=expect_uart, can=expect_can, ps2=expect_ps2, lin=expect_lin, spi=expect_spi, tap=expect_spi, listen=expect_spi,
              i2s=expect_i2s, i2c=expect_i2c, **witness.EXPECT)


def prepare(case, digests):
    rate, data, first, edges, cut = read(case, download(case.path, digests[case.path]))
    if "after" in case.settings:                            # another capture of the same wires goes before
        _, start, level, before, _ = read(case, download(case.settings["after"], digests[case.settings["after"]]))
        edges = [*before, (len(start), first), *((len(start) + at, value) for at, value in edges)]
        data, first = start + data, level
    name = stem(case)
    binary = CASES / (name + (".sr" if case.protocol == "swim" else ".bin"))
    try:
        def run(decoders, annotations, begin=0, end=None):
            """What sigrok reads in the capture, or only from one sample to another."""
            if binary.suffix == ".sr":                      # this decoder wants the rate before the first sample
                probes = "".join(f"probe{i + 1}={i}\n" for i in range(len(case.channels)))
                with zipfile.ZipFile(binary, "w", zipfile.ZIP_DEFLATED) as file:
                    file.writestr("version", "2")
                    file.writestr("metadata", "[device 1]\ncapturefile=logic-1\nunitsize=1\n"
                                  f"total probes={len(case.channels)}\nsamplerate={rate} Hz\n{probes}")
                    file.writestr("logic-1-1", bytes(data[begin:end]))
            else:
                binary.write_bytes(data[begin:end])
            rows = sigrok(binary, rate, len(case.channels), decoders, annotations)
            return [(begin + start, begin + stop, text) for start, stop, text in rows]
        run.edges = edges
        expected = EXPECT[case.protocol](case, run, rate)
    finally:
        binary.unlink(missing_ok=True)
    result = dict(rate=rate, samples=len(data), cut=cut, first=first, edges=edges, expected=expected)
    if case.protocol == "i2c":                              # the speed that a user would set, from the faster periods
        scl = 1 << list(case.channels).index("scl")
        rises = [at for (at, new), (_, old) in zip(edges[1:], edges) if new & scl and not old & scl]
        periods = sorted(b - a for a, b in zip(rises, rises[1:]))
        result["scl_hz"] = round(rate / periods[len(periods) // 10]) if periods else 0
    (CASES / (name + ".json")).write_text(json.dumps(result, separators=(",", ":")))
    return result


def main():
    parser = ArgumentParser(description=__doc__, usage="fetch.py [-j N] [-f] [subset | all | piece of a name ...]")
    parser.add_argument("wanted", nargs="*")
    parser.add_argument("-j", type=int, default=2, help="captures at a time")
    parser.add_argument("-f", "--force", action="store_true", help="also what is already prepared")
    args = parser.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    CASES.mkdir(exist_ok=True)
    digests = catalogue.manifest()
    todo = [c for c in select(args.wanted) if args.force or prepared(c) is None]

    def one(case):
        try:
            result = prepare(case, digests)
        except Exception as error:                          # one bad download must not stop the rest
            print(f"FAILED {case.name}: {error}", flush=True)
            return False
        expected = result["expected"]
        count = len(next(v for k, v in expected.items() if k in ("frames", "codes", "transfers", "items")))
        print(f"{case.name}: {len(result['edges'])} edges, sigrok reads {count}" + (", cut" if result["cut"] else ""),
              flush=True)
        return True

    with ThreadPoolExecutor(max_workers=max(1, min(args.j, 4))) as pool:
        ok = list(pool.map(one, todo))
    print(f"{len(select(args.wanted))} cases, {len(todo)} prepared now, {ok.count(False)} failed")
    return int(not all(ok))


if __name__ == "__main__":
    raise SystemExit(main())
