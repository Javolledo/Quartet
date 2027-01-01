"""Protocol test table for the sigrok independent judge."""
from dataclasses import dataclass
import random


@dataclass(frozen=True)
class Case:
    name: str
    folder: str
    test: str
    pins: dict[str, int]
    step_ns: int
    decoders: list[str]
    annotations: list[str]
    kind: str
    expected: dict
    bad_bit: dict
    allow_z: tuple[str, ...] = ()
    error_tids: tuple[str, ...] = ()
    enabled: bool = True
    note: str = ""


SPI_BYTES = [(i * 37 + 0x5A) & 0xFF for i in range(64)]


def _spdif_events(frames=310):
    """What is on the wire in test_complete_use of examples/spdif: 230 frames of its samples(seed=2) at 48 kHz, then
    silence marked not valid; `frames` whole frames and the preamble of the next. The first subframe is not in the
    list: the decoder takes it to find the widths of the pulses."""
    rng = random.Random(2)
    sent = [(0x7FFFFF, -0x800000), (0, -1), (-1, 0), (0x555555, -0x555556)]
    sent += [(rng.randrange(-0x800000, 0x800000), rng.randrange(-0x800000, 0x800000)) for _ in range(226)]
    status = bytes([0x00, 0x22, 0x00, 0x02, 0x0B]) + bytes(19)
    out = []
    for n in range(frames):
        pair, valid = (sent[n], True) if n < len(sent) else ((0, 0), False)
        c = status[n % 192 // 8] >> (n % 8) & 1
        for channel, sample in enumerate(pair):
            word = sample & 0xFFFFFF
            ones = bin(word).count("1") + (not valid) + c
            out += ["Preamble %s" % ("W" if channel else "B" if n % 192 == 0 else "M"), "Audio 0x%x" % word,
                    "V" if valid else "E", "C: %d" % c, "P: %d" % (ones & 1)]
    return out[5:] + ["Preamble M"]

CASES: dict[str, Case] = {
    "spi": Case(
        name="spi",
        folder="examples/spi",
        test=r"protocol\.test_chip_neighbours$",
        pins={"cs": 0, "sck": 1, "mosi": 2, "miso": 3},
        step_ns=10,
        decoders=["spi:cs=cs:clk=sck:mosi=mosi:miso=miso:cpol=0:cpha=0:wordsize=8:bitorder=msb-first"],
        annotations=["spi=mosi-data:miso-data:warning"],
        kind="spi",
        expected={
            # test_chip_neighbours sends the same 64 bytes twice (alone, noisy), and the device answers with the byte before
            "mosi": SPI_BYTES * 2,
            "miso": [0x5A, *SPI_BYTES[:-1]] * 2,
        },
        bad_bit={"pin": "mosi", "clk": "sck", "edge_start": 6, "edge_end": 8},
        error_tids=("Other",),
    ),
    "spi_target": Case(
        name="spi_target",
        folder="examples/spi_target",
        test=r"protocol\.test_chip_neighbours$",
        pins={"cs": 0, "sck": 1, "mosi": 2, "miso": 3},
        step_ns=10,
        decoders=["spi:cs=cs:clk=sck:mosi=mosi:miso=miso:cpol=1:cpha=1:wordsize=8:bitorder=msb-first"],
        annotations=["spi=mosi-data:miso-data:warning"],
        kind="spi",
        expected={
            # test_chip_neighbours reads WHO_AM_I (0x0F -> 0x33, reg 0x10 -> 0x00) twice
            "mosi": [0xCF, 0x00, 0x00] * 2,
            "miso": [0x00, 0x33, 0x00] * 2,
        },
        bad_bit={"pin": "miso", "clk": "sck", "edge_start": 22, "edge_end": 24},
        error_tids=("Other",),
    ),
    "jtag": Case(
        name="jtag",
        folder="examples/jtag",
        test=r"protocol\.test_complete_use$",
        pins={"tck": 0, "tms": 1, "tdi": 2, "tdo": 3},
        step_ns=10,
        decoders=["jtag:tck=tck:tms=tms:tdi=tdi:tdo=tdo"],
        annotations=["jtag=bitstring-tdi:bitstring-tdo"],
        kind="jtag",
        expected={
            # Complete ordered list of (reg, dir, bits, value) for single TAP + 2-TAP chain
            "scans": [
                ("DR", "TDI", 32, 0x0),
                ("DR", "TDO", 32, 0x12345001),
                ("IR", "TDI", 4, 0x2),
                ("IR", "TDO", 4, 0x1),
                ("DR", "TDI", 8, 0xA5),
                ("DR", "TDO", 8, 0x0),
                ("DR", "TDI", 8, 0x3C),
                ("DR", "TDO", 8, 0xA5),
                ("IR", "TDI", 4, 0xF),
                ("IR", "TDO", 4, 0x1),
                ("DR", "TDI", 1, 0x1),
                ("DR", "TDO", 1, 0x0),
                ("DR", "TDI", 64, 0x0),
                ("DR", "TDO", 64, 0x8765400312345001),
                ("IR", "TDI", 9, 0x22),
                ("IR", "TDO", 9, 0x11),
                ("DR", "TDI", 20, 0xBA123),
                ("DR", "TDO", 20, 0x0),
                ("DR", "TDI", 20, 0x0),
                ("DR", "TDO", 20, 0xBA123),
                ("IR", "TDI", 9, 0x1F),
                ("IR", "TDO", 9, 0x11),
                ("DR", "TDI", 33, 0x0),
                ("DR", "TDO", 33, 0x10ECA8006),
            ],
        },
        bad_bit={"pin": "tdo", "clk": "tck", "edge_start": 30, "edge_end": 32},
    ),
    "swd": Case(
        name="swd",
        folder="examples/swd",
        test=r"protocol\.test_complete_use$",
        pins={"swclk": 0, "swdio": 1},
        step_ns=10,
        decoders=["swd:swclk=swclk:swdio=swdio"],
        annotations=["swd=reset:enable:read:write:ack:data:parity"],
        kind="swd",
        expected={
            # Complete ordered list of every SWD annotation in test_complete_use
            "events": [
                "LINERESET", "JTAG->SWD", "LINERESET",
                "IDCODE", "OK", "0x2ba01477",
                "W ABORT", "OK", "0x0000001e",
                "W SELECT", "OK", "0x00000000",
                "R CTRL/STAT", "OK", "0x00000000",
                "W ABORT", "OK", "0x0000001e",
                "W CTRL/STAT", "OK", "0x50000000",
                "R CTRL/STAT", "OK", "0xf0000000",
                "W SELECT", "OK", "0x000000f0",
                "R APc", "OK", "0x00000000",
                "RDBUFF", "OK", "0x24770011",
                "W SELECT", "OK", "0x00000000",
                "W AP4", "OK", "0x00000010",
                "W APc", "OK", "0xdeadbeef",
                "W AP4", "OK", "0x00000010",
                "R APc", "OK", "0x24770011",
                "RDBUFF", "OK", "0xdeadbeef",
                "RDBUFF", "WAIT",
                "RDBUFF", "WAIT",
                "RDBUFF", "OK", "0xdeadbeef",
                "RDBUFF", "FAULT",
                "R CTRL/STAT", "OK", "0xf0000020",
                "W ABORT", "OK", "0x00000004",
                "RDBUFF", "OK", "0xdeadbeef",
            ],
        },
        bad_bit={"pin": "swdio", "clk": "swclk", "edge_start": 300, "edge_end": 302},
    ),
    "i2c": Case(
        name="i2c",
        folder="verif/bench/examples/i2c",
        test=r"protocol\.i2c$",
        pins={"sda": 0, "scl": 1},
        step_ns=50,
        decoders=["i2c:sda=sda:scl=scl"],
        annotations=["i2c=start:repeat-start:stop:address-write:address-read:data-write:data-read:ack:nack:warning"],
        kind="i2c",
        expected={
            # Complete ordered list of bus events for 2 write/read pairs at addr 0x48, reg 0x12
            "events": [
                "Start", "Address write: 48", "Write", "ACK",
                "Data write: 12", "ACK", "Data write: A6", "ACK", "Stop",
                "Start", "Address write: 48", "Write", "ACK", "Data write: 12", "ACK",
                "Start repeat", "Address read: 48", "Read", "ACK", "Data read: A6", "NACK", "Stop",
                "Start", "Address write: 48", "Write", "ACK",
                "Data write: 12", "ACK", "Data write: A7", "ACK", "Stop",
                "Start", "Address write: 48", "Write", "ACK", "Data write: 12", "ACK",
                "Start repeat", "Address read: 48", "Read", "ACK", "Data read: A7", "NACK", "Stop",
            ],
        },
        bad_bit={"pin": "sda", "clk": "scl", "edge_start": 26, "edge_end": 28},
        error_tids=("Warnings",),
    ),
    "uart": Case(
        name="uart",
        folder="examples/uart",
        test=r"protocol\.elsewhere$",
        pins={"tx": 0, "rx": 1},
        step_ns=500,
        decoders=["uart:tx=tx:rx=rx:baudrate=115200:data_bits=8:parity=none:stop_bits=1"],
        annotations=["uart=tx-data:rx-data:tx-parity-err:rx-parity-err:tx-warning:rx-warning"],
        kind="uart",
        expected={
            "tx": list(b"abc"),
            "rx": list(b"xyz"),
        },
        bad_bit={"pin": "tx", "ref": "tx", "edge": 1, "offset_ns": 35_000, "duration_ns": 8_680},
        error_tids=("TX warnings", "RX warnings"),
    ),
    "onewire": Case(
        name="onewire",
        folder="examples/onewire",
        test=r"protocol\.read_rom$",
        pins={"owr": 0},
        step_ns=500,
        decoders=["onewire_link:owr=owr", "onewire_network"],
        annotations=["onewire_link=reset:presence:warning", "onewire_network=text"],
        kind="onewire",
        expected={
            "events": [
                "Reset",
                "Presence: true",
                "Reset/presence: true",
                "ROM command: 0x33 'Read ROM'",
                "ROM: 0x5b01020304050628",
            ],
        },
        bad_bit={"pin": "owr", "ref": "owr", "edge": 5, "offset_ns": 2_000, "duration_ns": 30_000},
        error_tids=("Warnings",),
    ),
    "ps2": Case(
        name="ps2",
        folder="examples/ps2",
        test=r"protocol\.be_the_keyboard$",
        pins={"data": 0, "clk": 1},
        step_ns=1000,
        decoders=["ps2:clk=clk:data=data"],
        annotations=["ps2=word:parity-ok:parity-err"],
        kind="ps2",
        expected={
            # All 7 frames (3 scancodes + 2 host commands + 2 keyboard ACKs) with parity OK
            "events": [
                "Data: 1c", "Parity OK",
                "Data: f0", "Parity OK",
                "Data: 1c", "Parity OK",
                "Data: ed", "Parity OK",
                "Data: fa", "Parity OK",
                "Data: 04", "Parity OK",
                "Data: fa", "Parity OK",
            ],
        },
        bad_bit={"pin": "data", "clk": "clk", "edge_start": 8, "edge_end": 10},
    ),
    "lin": Case(
        name="lin",
        folder="examples/lin",
        test=r"protocol\.commander_(publishes|requests)$",
        pins={"bus": 0},
        step_ns=1000,
        decoders=["uart:rx=bus:baudrate=19200:data_bits=8:parity=none:stop_bits=1", "lin:version=2"],
        annotations=["lin=data:control:error:inline_error"],
        kind="lin",
        expected={
            "events": [
                "Break condition", "Sync", "ID: 10 Parity: 1 (ok)",
                "Data: 0x01", "Data: 0x02", "Checksum: 0xAC",
                "Break condition", "Sync", "ID: 11 Parity: 0 (ok)",
                "Data: 0x12", "Data: 0x34", "Data: 0x56", "Data: 0x78", "Checksum: 0xD9",
            ],
        },
        bad_bit={"pin": "bus", "ref": "bus", "edge": 10, "offset_ns": 200_000, "duration_ns": 52_000},
        error_tids=("Error",),
    ),
    "can": Case(
        name="can",
        folder="examples/can",
        test=r"protocol\.unread_frames$",
        pins={"can_rx": 0},
        step_ns=50,
        decoders=["can:can_rx=can_rx:nominal_bitrate=1000000:sample_point=75"],
        annotations=["can=id:ext-id:full-id:data:warning"],
        kind="can",
        expected={
            # 17 standard frames (0..16), then 0x123 "hello", then extended 0x1ABCDE0 "xyz"
            "frames": (
                [(i, False, [i]) for i in range(17)]
                + [(0x123, False, list(b"hello"))]
                + [(0x1ABCDE0, True, [0x78, 0x79, 0x7A])]
            ),
        },
        bad_bit={"pin": "can_rx", "ref": "can_rx", "edge": 10, "offset_ns": 2_000, "duration_ns": 1_000},
        error_tids=("Warnings",),
    ),
    "usb": Case(
        name="usb",
        folder="examples/usb",
        test=r"protocol\.complete$",
        pins={"dp": 0, "dm": 1},
        step_ns=50,
        decoders=["usb_signalling:dp=dp:dm=dm:signalling=low-speed", "usb_packet"],
        annotations=[
            "usb_signalling=error:reset",
            "usb_packet=packet-setup:packet-in:packet-out:packet-data0:packet-data1:packet-ack:packet-nak:packet-stall:sync-err:crc5-err:crc16-err:packet-invalid",
        ],
        kind="usb",
        expected={
            # Complete ordered list of all 122 reset + packet events in complete()
            "events": [
                "Reset",
                "SETUP ADDR 0 EP 0", "DATA0 [ 80 06 00 01 00 00 08 00 ]", "ACK",
                "IN ADDR 0 EP 0", "DATA1 [ 12 01 00 02 00 00 00 08 ]", "ACK",
                "OUT ADDR 0 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 0 EP 0", "DATA0 [ 80 06 00 01 00 00 12 00 ]", "ACK",
                "IN ADDR 0 EP 0", "DATA1 [ 12 01 00 02 00 00 00 08 ]", "ACK",
                "IN ADDR 0 EP 0", "DATA0 [ 09 12 01 00 00 01 00 01 ]", "ACK",
                "IN ADDR 0 EP 0", "DATA1 [ 00 01 ]", "ACK",
                "OUT ADDR 0 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 0 EP 0", "DATA0 [ 00 05 05 00 00 00 00 00 ]", "ACK",
                "IN ADDR 0 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 5 EP 0", "DATA0 [ 80 06 00 02 00 00 09 00 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 09 02 22 00 01 01 00 C0 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 32 ]", "ACK",
                "OUT ADDR 5 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 5 EP 0", "DATA0 [ 80 06 00 02 00 00 22 00 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 09 02 22 00 01 01 00 C0 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 32 09 04 00 00 01 03 01 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 01 00 09 21 11 01 00 01 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 22 3B 00 07 05 81 03 08 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 00 0A ]", "ACK",
                "OUT ADDR 5 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 5 EP 0", "DATA0 [ 00 09 01 00 00 00 00 00 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 5 EP 0", "DATA0 [ 81 06 00 22 00 00 C8 00 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 05 01 09 06 A1 01 05 07 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 19 E0 29 E7 15 00 25 01 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 75 01 95 08 81 02 75 08 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 95 01 81 01 95 06 25 65 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 19 00 29 65 81 00 05 08 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 19 01 29 05 25 01 75 01 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ 95 05 91 02 75 03 95 01 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA0 [ 91 01 C0 ]", "ACK",
                "OUT ADDR 5 EP 0", "DATA1 [ ]", "ACK",
                "IN ADDR 5 EP 1", "NAK",
                "IN ADDR 5 EP 1", "DATA0 [ 00 00 04 00 00 00 00 00 ]", "ACK",
                "IN ADDR 5 EP 1", "DATA1 [ 00 00 00 00 00 00 00 00 ]", "ACK",
                "SETUP ADDR 5 EP 0", "DATA0 [ 21 09 00 02 00 00 01 00 ]", "ACK",
                "OUT ADDR 5 EP 0", "DATA1 [ 02 ]", "ACK",
                "IN ADDR 5 EP 0", "DATA1 [ ]", "ACK",
                "SETUP ADDR 5 EP 0", "DATA0 [ 00 06 00 01 00 00 00 00 ]", "ACK",
                "IN ADDR 5 EP 0", "STALL",
            ],
        },
        bad_bit={"pin": "dp", "ref": "dp", "edge": 20, "offset_ns": 2_000, "duration_ns": 667},
    ),
    "eth10": Case(
        name="eth10",
        folder="examples/eth10",
        test="",
        pins={},
        step_ns=10,
        decoders=[],
        annotations=[],
        kind="none",
        expected={},
        bad_bit={},
        enabled=False,
        note="libsigrokdecode has no decoder of 10BASE-T",
    ),
    "i2s": Case(
        name="i2s",
        folder="examples/i2s",
        test=r"protocol\.test_stereo_24bit$",
        pins={"sck": 0, "ws": 1, "sd": 3},
        step_ns=10,
        decoders=["i2s:sck=sck:ws=ws:sd=sd"],
        annotations=["i2s=left:right:warnings"],
        kind="i2s",
        expected={
            # The first 15 samples of the test, left and right: 24 bits at the top of a slot of 32
            "events": [
                "Left channel: 7fffff00",
                "Right channel: 80000000",
                "Left channel: ffffff00",
                "Right channel: 00000100",
                "Left channel: 2285f500",
                "Right channel: c0d55d00",
                "Left channel: 33952100",
                "Right channel: a4c7af00",
                "Left channel: c380f700",
                "Right channel: b8af4f00",
                "Left channel: 241bda00",
                "Right channel: bbb6b100",
                "Left channel: a761a600",
                "Right channel: 210e7a00",
                "Left channel: 037b3c00",
            ],
        },
        bad_bit={"pin": "sd", "clk": "sck", "edge_start": 10, "edge_end": 12},
        error_tids=("Warnings",),
    ),
    "spdif": Case(
        name="spdif",
        folder="examples/spdif",
        test=r"protocol\.test_complete_use$",
        pins={"tx": 0},
        step_ns=1,
        decoders=["spdif:data=tx"],
        annotations=["spdif=preamble:sample:validity:chan_stat:parity"],
        kind="i2s",                     # judge.py compares the whole list of names with == for this kind
        expected={"events": _spdif_events()},
        bad_bit={"pin": "tx", "ref": "tx", "edge": 2001, "offset_ns": 40, "duration_ns": 80},
    ),
}
