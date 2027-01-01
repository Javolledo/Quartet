"""quartet.usb against the real server under the MicroPython of Unix, behind pseudo-terminals, with the C++ model as the
chip. Needs pyserial, micropython, a C++ compiler and Yosys. macOS or Linux.

    python -B sw/demo_board/tests/usb_link.py                  # the tests, then the planted errors
    python -B sw/demo_board/tests/usb_link.py lost killed      # some tests
    python -B sw/demo_board/tests/usb_link.py times            # the two measured times
    python -B sw/demo_board/tests/usb_link.py --seed 7

cable.py is the chain from the client to the model: there the errors of the link go in. A planted error is a fault put into usb.py or server.py (PLANTED below);
the test beside it has to fail with it.
"""
import os
import random
import re
import signal
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "sw"))

from quartet import isa, usb as real_usb
from cable import FakeBoard, Once, Zeros
from quartet.link import LinkError

README = HERE.parent / "README.md"
DATA = isa.data_address(0)              # 1024 words of data memory from here

# name: (file, text, what it becomes, the test that has to notice)
PLANTED = {
    "server without check": ("server", "if binascii.crc32(raw[:-4])", "if 0 and binascii.crc32(raw[:-4])", "wrong"),
    "computer without check": ("frames", "if binascii.crc32(raw[:-4])", "if 0 and binascii.crc32(raw[:-4])", "wrong"),
    "server does a request twice": ("server", "if number != last:", "if True:", "lost"),
    "computer takes any number": ("usb", "answer[1] == self.number", "True", "old"),
    "computer takes an echo": ("usb", "(frames.DONE, frames.FAILED) and", "(frames.DONE, frames.TRANSFER) and",
                               "stopped"),
    "port not exclusive": ("usb", "exclusive=True", "exclusive=False", "second"),
    "no Ctrl-C at the start": ("usb", "INTERRUPT = b\"\\x03\"", "INTERRUPT = b\"\"", "killed"),
}


def load_usb(planted=None):
    """quartet.usb, with one of the errors of PLANTED in it: in its own text, in the server that it sends to the
    board, or in its own copy of the framing."""
    if not planted:
        return real_usb
    where, old, new, _ = PLANTED[planted]

    def module(name, path, text):
        result = types.ModuleType(name)
        result.__file__ = str(path)
        exec(compile(text, str(path), "exec"), result.__dict__)
        return result

    def changed(text):
        assert old in text, planted
        return text.replace(old, new)

    text = Path(real_usb.__file__).read_text()
    usb = module("planted_usb", real_usb.__file__, changed(text) if where == "usb" else text)
    if where == "server":
        honest = usb.program
        usb.program = lambda *args: changed(honest(*args))
    if where == "frames":
        path = usb.DEMO / "server.py"
        usb.frames = module("planted_frames", path, changed(path.read_text()))
    return usb


def expect_error(text, function, *args):
    try:
        result = function(*args)
    except LinkError as error:
        assert text in str(error), "the error says: %s" % error
        return str(error)
    raise AssertionError("no error, but %r" % (result,))


class Case:
    def __init__(self, planted, seed):
        self.planted, self.seed, self.usb = planted, seed, load_usb(planted)
        self.usb.ANSWER_S = 0.2         # the tests lose many answers
        self.random = random.Random(seed)
        self.open, self.links = [], []

    def board(self, **options):
        board = FakeBoard(**options)
        self.open.append(board)
        return board

    def link(self, board):
        link = self.usb.link(board.port)
        self.links.append(link)
        return link

    def child(self, code, *args):
        """A script in a process of its own, with the same planted error."""
        head = ("import sys, os\nsys.path.insert(0, %r)\nimport usb_link\nfrom usb_link import *\n"
                "usb = usb_link.load_usb(%r)\n" % (str(HERE), self.planted))
        return subprocess.Popen([sys.executable, "-B", "-c", head + code, *args], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

    def close(self):
        for link in self.links:
            link.close()
        for board in self.open:
            board.close()


# The tests

def script_of_the_readme():
    return re.search(r"<!-- file: my_protocol.py -->\n```python\n(.*?)```", README.read_text(), re.S)[1]


def test_readme(case):
    """The script of sw/demo_board/README.md, on the model and on the board."""
    assert not case.planted
    script = script_of_the_readme()
    board = case.board()
    said = []
    for args, env in (([], {"QUARTET_PORT": board.port}), (["--model"], {}), ([], {"QUARTET_PORT": "model"})):
        run = subprocess.run([sys.executable, "-B", "-", *args], input=script, capture_output=True, text=True,
                             cwd=ROOT, env={**os.environ, **env}, timeout=90)
        assert run.returncode == 0, run.stderr
        said.append(run.stdout)
    assert said == ["Hello from the chip\n"] * 3 and board.commands, said
    said = said[0].strip()
    print("  board and model say %r, %d commands reached the chip of the board" % (said, len(board.commands)))


def test_data(case):
    """Random writes and reads, then all of the data memory in one burst."""
    board = case.board()
    link = case.link(board)
    shadow = [case.random.randrange(0x10000) for _ in range(1024)]
    link.write(0, DATA, shadow)
    for _ in range(200):
        at = case.random.randrange(1024)
        count = case.random.randint(1, min(32, 1024 - at))
        if case.random.random() < 0.4:
            shadow[at:at + count] = [case.random.randrange(0x10000) for _ in range(count)]
            link.write(0, DATA + at, shadow[at:at + count])
        else:
            assert link.read(0, DATA + at, count) == shadow[at:at + count], at
    assert link.read(0, DATA, 1024) == shadow
    assert link.read_sum()[0] == link.sent.sum
    assert link.read(0, 0, isa.ADDR_END)[DATA:DATA + 1024] == shadow       # the longest command there is
    expect_error("too long", link.transfer, bytes(9000))


def faulted(case, direction, new):
    """One fault in each byte of a request or of an answer, at every position, for a write and for a read."""
    board = case.board()
    link = case.link(board)
    rounds, position = 0, 0
    kinds = ("write", "read")
    for kind in kinds:
        position = 0
        while True:
            word = case.random.randrange(0x10000)
            at = case.random.randrange(1024)
            link.write(0, DATA + at, word)
            before = len(board.commands)
            fault = Once(position, new)
            setattr(board, direction, fault)
            if kind == "write":
                word ^= 0x5A5A
                link.write(0, DATA + at, word)
            else:
                assert link.read_word(0, DATA + at) == word, "%s, byte %d" % (direction, position)
            time.sleep(0.02)            # a second answer of the same request may still come
            setattr(board, direction, None)
            done = len(board.commands) - before
            assert done == 1, "%s, byte %d of %s: the chip got the command %d times" % (direction, position, kind, done)
            assert link.read_word(0, DATA + at) == word, "%s, byte %d of %s" % (direction, position, kind)
            if not fault.done:
                break                   # past the end of the line
            rounds, position = rounds + 1, position + 1
    return rounds


def test_lost(case):
    """A byte lost in either direction."""
    rounds = faulted(case, "to_board", None) + faulted(case, "from_board", None)
    assert rounds > 60
    print("  %d lost bytes, each command done once and right" % rounds)


def test_wrong(case):
    """A byte changed in either direction: the check or the framing notices it."""
    rounds = 0
    for new in (ord("A"), ord("~"), ord("\n")):
        rounds += faulted(case, "to_board", new) + faulted(case, "from_board", new)
    assert rounds > 180
    print("  %d changed bytes, each command done once and right" % rounds)


def test_noise(case):
    """Bytes lost, changed and added at random in both directions. An error is allowed, wrong data is not."""
    board = case.board()
    link = case.link(board)
    shadow = [case.random.randrange(0x10000) for _ in range(64)]
    link.write(0, DATA, shadow)

    def noise(data):
        out = bytearray()
        for byte in data:
            dice = case.random.random()
            if dice < 0.004:
                continue
            if dice < 0.008:
                byte = case.random.choice(b"~\nAbz9+/=>")
            elif dice < 0.01:
                out.append(case.random.choice(b"~\nAbz9+/=>"))
            out.append(byte)
        return bytes(out)

    board.to_board = board.from_board = noise
    refused = 0
    for _ in range(300):
        at = case.random.randrange(60)
        try:
            assert link.read(0, DATA + at, 4) == shadow[at:at + 4], "wrong data, seed %d" % case.seed
        except LinkError:
            refused += 1
    assert refused < 30, refused
    print("  300 reads through noise: %d refused with an error, none wrong" % refused)


def test_old(case):
    """Every answer arrives twice: the old one is not taken for the next request."""
    board = case.board()
    link = case.link(board)
    link.write(0, DATA, list(range(100, 150)))
    board.from_board = lambda data: data + data if data.startswith(b"~") and data.endswith(b"\n") else data
    for at in range(50):
        assert link.read_word(0, DATA + at) == 100 + at, at
        time.sleep(0.005)


def test_killed(case):
    """The script killed, at random moments and in the middle of a line, then started again."""
    board = case.board()
    link = case.link(board)
    link.write(0, DATA, list(range(200)))
    link.close()
    hammer = ("link = usb.link(sys.argv[1])\nprint('go', flush=True)\n"
              "while True:\n    assert link.read(0, %d, 200) == list(range(200))\n" % DATA)
    middle = {
        "half a request": "link = usb.link(sys.argv[1])\nlink.transfer.__self__.serial.write(b'~VAAB')\nos._exit(0)\n",
        "half the program": "u = usb.Usb(sys.argv[1])\nu._raw_repl()\nu._write(b'while True:')\nos._exit(0)\n",
        "a program that does not end": "u = usb.Usb(sys.argv[1])\nu._raw_repl()\nu._write(b'while True: pass\\x04')\n"
                                       "os._exit(0)\n",
    }
    for name, code in [*middle.items(), *[("at a random moment", hammer)] * 4]:
        child = case.child(code, board.port)
        if code == hammer:
            assert child.stdout.readline() == "go\n", child.stderr.read()
            time.sleep(case.random.random() * 0.5)
            child.send_signal(signal.SIGKILL)
        error = child.communicate(timeout=60)[1]
        assert child.returncode in (0, -signal.SIGKILL), error
        again = case.link(board)
        assert again.read(0, DATA, 200) == list(range(200)), name
        again.close()
        print("  killed with %s: the next script runs" % name if code != hammer else "  killed %s: runs again" % name)


def test_unplugged(case):
    board = case.board()
    link = case.link(board)
    link.write(0, DATA, 7)
    threading.Timer(0.3, board.unplug).start()

    def until_it_fails():
        while True:
            assert link.read_word(0, DATA) == 7

    start = time.monotonic()
    said = expect_error("the board is gone", until_it_fails)
    assert time.monotonic() - start < 8
    expect_error("is closed", link.read_word, 0, DATA)
    expect_error("cannot open", case.usb.link, board.port)
    print("  %s" % said[:90])


def test_silent(case):
    """The board hangs: an error after a few seconds, not a wait without end."""
    board = case.board()
    link = case.link(board)
    board.from_board = lambda data: b""
    start = time.monotonic()
    expect_error("no good answer", link.read_word, 0, DATA)
    assert time.monotonic() - start < 8


def test_stopped(case):
    """The server ends (another program, a button): the prompt echoes the request, and that is not an answer."""
    board = case.board()
    link = case.link(board)
    link.write(0, DATA, 0x1234)
    os.write(board.master, b"\x03")
    time.sleep(0.2)
    os.write(board.master, b"\x02")     # the friendly prompt, which echoes
    time.sleep(0.2)
    expect_error("no good answer", link.read_word, 0, DATA)


def test_second(case):
    """A second script on the same port."""
    board = case.board()
    link = case.link(board)
    link.write(0, DATA, 99)
    child = case.child("try:\n    usb.link(sys.argv[1])\nexcept LinkError as error:\n    print(error)\n", board.port)
    said = child.communicate(timeout=60)[0]
    assert "another program" in said, "the second script got the port: %r" % said
    assert link.read_word(0, DATA) == 99
    print("  %s" % said.strip()[:100])


def test_messages(case):
    """Errors say what to do."""
    from serial.tools import list_ports
    honest = list_ports.comports
    try:
        for ports, text in ((0, "no demo board found"), (2, "2 boards")):
            list_ports.comports = lambda: [types.SimpleNamespace(device="/dev/x%d" % n, vid=0x2E8A, pid=5)
                                           for n in range(ports)]
            expect_error(text, case.usb.find_port)
        list_ports.comports = lambda: [types.SimpleNamespace(device="/dev/one", vid=0x2E8A, pid=5),
                                       types.SimpleNamespace(device="/dev/other", vid=0x0403, pid=0x6001)]
        assert case.usb.find_port() == "/dev/one"
    finally:
        list_ports.comports = honest
    for mode, text in (("nosdk", "no Tiny Tapeout SDK"), ("noproject", "Is the project on the chip")):
        expect_error(text, case.usb.link, case.board(mode=mode).port)
    run = subprocess.run([sys.executable, "-B", "-S", "-c", "from quartet import usb\nusb.link('/dev/x')"],
                         capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "sw")})
    assert "pip install pyserial" in run.stderr, run.stderr


def test_times(case):
    """The time of one read and the rate of a long write. Zeros: the link alone. Model: with the C++ model behind."""
    case.usb.ANSWER_S = 2
    for name, chip in (("zeros", Zeros()), ("model", None)):
        link = case.link(case.board(chip=chip))
        start = time.perf_counter()
        for _ in range(500):
            link.read(0, DATA)
        one = (time.perf_counter() - start) / 500
        start = time.perf_counter()
        for _ in range(10):
            link.write(0, DATA, [0x55AA] * 1024)
        rate = 20480 / (time.perf_counter() - start)
        print("  %s: one register read %.0f us, a long write %.0f kB/s" % (name, one * 1e6, rate / 1000))


TESTS = {name[5:]: value for name, value in globals().items() if name.startswith("test_")}


def run(name, planted, seed):
    case = Case(planted, seed)
    try:
        TESTS[name](case)
        return None
    except Exception as error:
        return "%s: %s" % (type(error).__name__, str(error)[:150])
    finally:
        case.close()


def main(arguments):
    seed = random.randrange(10000)
    if arguments[:1] == ["--seed"]:
        seed, arguments = int(arguments[1]), arguments[2:]
    print("seed %d" % seed, flush=True)
    names = arguments or [name for name in TESTS if name != "times"]
    bad = 0
    for name in names:
        print("%s ..." % name, flush=True)
        error = run(name, None, seed)
        bad += bool(error)
        print("%s %s" % ("FAIL" if error else "PASS", error or name), flush=True)
    for planted, entry in PLANTED.items():
        if arguments:
            break
        error = run(entry[3], planted, seed)
        bad += not error
        print("%s planted \"%s\": %s" % ("PASS" if error else "FAIL", planted,
                                        "%s fails with %s" % (entry[3], error) if error else "not noticed"), flush=True)
    print("%d failed" % bad)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
