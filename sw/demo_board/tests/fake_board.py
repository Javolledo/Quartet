"""Stand-in for the demo board, run by the Unix port of MicroPython on a pseudo-terminal: its raw REPL, and stand-ins
for the hardware modules that transport.py uses. The SPI port goes through two pipes to the chip of usb_link.py.

    micropython fake_board.py PIPE_OUT PIPE_IN [nosdk|noproject]

The Unix port has no raw REPL of its own, so this is one. Ctrl-C is a signal of the terminal, as in usb_link.py.
"""
import io
import micropython
import sys

BANNER = b"raw REPL; CTRL-B to exit\r\n>"
out, back = open(int(sys.argv[1]), "wb"), open(int(sys.argv[2]), "rb")
mode = sys.argv[3] if len(sys.argv) > 3 else ""
count = [0]
waiting = bytearray()               # from the chip; it outlives a Ctrl-C in the middle of an answer


class Stand:
    IN, OUT, PULL_UP, PULL_DOWN = 0, 1, 1, 2

    def __init__(self, *args, **options):
        self.hz = options.get("freq")

    def value(self, level=None):
        return 0

    def freq(self):
        return self.hz


class SPI(Stand):
    def write_readinto(self, data, answer):
        count[0] += 1
        head = count[0].to_bytes(4, "big") + len(data).to_bytes(2, "big")
        out.write(head + bytes(data))
        while True:                     # an answer that a Ctrl-C left behind has another number, and its own length
            self.arrive(6)
            found, length = bytes(waiting[:6]), waiting[4] << 8 | waiting[5]
            self.arrive(6 + length)
            got = bytes(waiting[6:6 + length])
            waiting[:] = waiting[6 + length:]
            if found == head:
                break
        answer[:] = got

    @staticmethod
    def arrive(size):
        while len(waiting) < size:
            waiting.extend(back.read(size - len(waiting)))


machine = Stand()
machine.Pin, machine.PWM, machine.SPI, machine.SoftSPI, machine.UART = Stand, Stand, SPI, SPI, Stand
machine.freq = lambda hz: None
sys.modules["machine"] = machine


def enable():
    print("ttboard.demoboard: Resetting system clock to default 1.25e+08Hz")     # the SDK talks like this


if mode != "nosdk":
    design, board, sdk, demoboard = Stand(), Stand(), Stand(), Stand()
    design.enable = enable
    board.shuttle, board.clock_project_stop, board.apply_configs = Stand(), lambda: None, True
    if mode != "noproject":
        board.shuttle.tt_um_javolledo_quartet = design
    demoboard.DemoBoard = Stand()
    demoboard.DemoBoard.get = lambda: board
    sdk.demoboard = demoboard
    sys.modules["ttboard"], sys.modules["ttboard.demoboard"] = sdk, demoboard


def run():
    read, write = sys.stdin.buffer.read, sys.stdout.buffer.write
    raw, code = False, bytearray()
    write(b"MicroPython stand-in\r\n>>> ")
    while True:
        try:
            micropython.kbd_intr(3)
            char = read(1)
            if not char:
                return
            if char == b"\x01":
                raw, code = True, bytearray()
                write(BANNER)
            elif not raw:
                write(b"\r\n>>> " if char == b"\r" else char)       # the prompt echoes
            elif char == b"\x02":
                raw = False
                write(b"\r\n>>> ")
            elif char != b"\x04":
                code.extend(char)
            elif not code:
                write(b"OK\r\nMPY: soft reboot\r\n" + BANNER)
            else:
                write(b"OK")
                source, code = bytes(code), bytearray()
                try:
                    exec(source, {"__name__": "__main__"})
                    write(b"\x04\x04>")
                except BaseException as error:
                    text = io.StringIO()
                    sys.print_exception(error, text)
                    write(b"\x04" + text.getvalue().encode() + b"\x04>")
        except KeyboardInterrupt:
            code = bytearray()


run()
