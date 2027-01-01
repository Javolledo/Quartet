"""The server that quartet/usb.py sends to the demo board through the raw REPL, after transport.py. MicroPython.

A request and its answer are one line each: "~", the base64 of {kind, number 2, length 2, data, CRC-32 4}, "\\n".
"~" starts a line whatever came before it, so what a dead script left half sent does no harm. A request with the
number of the one before it is not done again: its answer is sent again. Nothing is done with a damaged line. Ctrl-C
ends the server and is never part of a line.

pack() and unpack() also run in CPython: usb.py uses these same two.
"""
import binascii
import sys

TRANSFER, DONE, BAD, FAILED, READY = b"TDBFR"
LONGEST = 12000         # characters of a line; a burst of 4096 words needs 10,940


def pack(kind, number, data=b""):
    body = bytes((kind, number >> 8, number & 255, len(data) >> 8, len(data) & 255)) + bytes(data)
    return b"~" + binascii.b2a_base64(body + binascii.crc32(body).to_bytes(4, "big"))   # it adds the "\n"


def unpack(line):
    """(kind, number, data) of what follows the "~" of a line, or None if it is damaged."""
    try:
        raw = binascii.a2b_base64(line)
    except ValueError:
        return None
    if len(raw) < 9 or len(raw) != 9 + (raw[3] << 8 | raw[4]):
        return None
    if binascii.crc32(raw[:-4]) != int.from_bytes(raw[-4:], "big"):
        return None
    return raw[0], raw[1] << 8 | raw[2], raw[5:-4]


def serve(transfer):
    """Answers requests until Ctrl-C. transfer(bytes) -> bytes is one command of the chip."""
    import micropython

    micropython.kbd_intr(3)
    read, write = sys.stdin.buffer.read, sys.stdout.buffer.write
    line = last = answer = None
    write(pack(READY, 0))
    while True:
        char = read(1)
        if char == b"~":
            line = bytearray()
        elif not char:
            return                      # the port is closed
        elif char != b"\n":
            if line is not None:
                line.extend(char)
                if len(line) > LONGEST:
                    line = None
        else:
            request = None if line is None else unpack(line)
            line = None
            if request is None or request[0] != TRANSFER:
                write(pack(BAD, 0))     # the other end sends it again
                continue
            number = request[1]
            if number != last:
                try:
                    answer = pack(DONE, number, transfer(request[2]))
                except Exception as error:
                    answer = pack(FAILED, number, repr(error).encode())
                last = number
            write(answer)
