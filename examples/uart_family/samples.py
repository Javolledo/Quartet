"""What the tests send, and so what an outside reader has to read: used by protocol.py and sigrok_cases.py."""
import random

import uart_family as lib

# MIDI: running status, a system exclusive, and real time bytes inside messages (keys of between: bytes before it)
MIDI_MESSAGES = [lib.note_on(1, 60, 100), lib.note_on(1, 64, 101), lib.note_on(1, 60, 0),
                 lib.control_change(2, 7, 99), lib.program_change(3, 5), lib.pitch_bend(1, 10_000),
                 lib.sysex([0x41, 0x10, 0x42]), lib.note_off(1, 64, 33), lib.note_on(10, 38, 127)]
MIDI_BETWEEN = {1: lib.CLOCK, 2: lib.START, 9: lib.CLOCK, 20: lib.STOP}


def midi_stream():
    """The bytes on the wire, written out here: running status leaves out the second and third 0x90."""
    stream = [0x90, 60, 100, 64, 101, 60, 0, 0xB1, 7, 99, 0xC2, 5, 0xE0, 16, 78, 0xF0, 0x41, 0x10, 0x42, 0xF7,
              0x80, 64, 33, 0x99, 38, 127]
    for at, byte in sorted(MIDI_BETWEEN.items(), reverse=True):
        stream.insert(at, byte)
    return bytes(stream)


def midi_in_order():
    """The messages as a receiver completes them: a real time byte comes out before the message that it is inside."""
    m = MIDI_MESSAGES
    clock, start, stop = (bytes((b,)) for b in (lib.CLOCK, lib.START, lib.STOP))
    return [clock, start, m[0], m[1], m[2], clock, m[3], m[4], m[5], m[6], stop, m[7], m[8]]


def slots(count, seed):
    rng = random.Random(seed)
    return bytes([0, 255] + [rng.randrange(256) for _ in range(count - 2)])


DMX_PACKETS = [(0, slots(24, 1)), (0, slots(40, 2)), (0xCC, bytes((1, 24, 3))), (0, slots(30, 3))]

SBUS_FRAMES = [lib.SbusFrame(tuple(range(172, 172 + 16 * 100, 100)), False, True, False, False),
               lib.SbusFrame((0, 2047, 1, 1024, 992, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1365, 682),
                             True, False, True, True),
               lib.SbusFrame((992,) * 16, False, False, False, False)]

# Modbus: (request, answer) without CRC, as the application protocol specification writes them
MODBUS_SERVER = 17
MODBUS_HOLDING = [0x1234, 0, 0xFFFF, 0x00AB, 5, 6, 7, 8]
MODBUS_INPUTS = [0x000A, 0x8000]
MODBUS_TRANSACTIONS = [
    (bytes((3, 0, 0, 0, 3)), bytes((3, 6, 0x12, 0x34, 0, 0, 0xFF, 0xFF))),
    (bytes((4, 0, 0, 0, 2)), bytes((4, 4, 0, 10, 0x80, 0))),
    (bytes((6, 0, 1, 0xBE, 0xEF)), bytes((6, 0, 1, 0xBE, 0xEF))),
    (bytes((16, 0, 4, 0, 2, 4, 1, 2, 3, 4)), bytes((16, 0, 4, 0, 2))),
    (bytes((1, 0, 0, 0, 10)), bytes((1, 2, 0x5A, 2))),
]
MODBUS_COILS = [bool(0x25A >> i & 1) for i in range(10)]
# a register that is not there. Apart: judge.py takes the word "Error" of the decoder for a failure
MODBUS_REFUSAL = (bytes((3, 0, 100, 0, 1)), bytes((0x83, 2)))

# NMEA 0183: sentences without $ and checksum
NMEA_BODIES = ["GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,",
               "GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W",
               "GPGLL,4916.45,N,12311.12,W,225444,A"]

# SDI-12: command of the recorder, answer of the sensor
SDI_EXCHANGES = [("0!", "0"), ("0M!", "00013"), ("0D0!", "0+23.5-1.2")]
