"""The bounds of arty.Ocd, host.bounded and run.detach with real processes: small programs take the place of openocd and hang on
purpose, and the seconds are tenths. No board.

    .venv/bin/python -B fpga/arty/pi/test_ocd.py"""
import functools
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402 - the path above
from host import bounded  # noqa: E402

arty = run.arty
# An openocd for the way that acorn.OpenOcd calls it. MODE: what is wrong with it
STAND_IN = r'''
import os, signal, socket, sys, time
mode = os.environ["MODE"]
if mode == "ends":
    sys.exit(1)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
word = next(a for a in sys.argv if a.startswith("set quartet_word")).split()[2].encode()
port = int(next(a for a in sys.argv if a.startswith("tcl_port")).split()[1])
if mode == "no port":
    time.sleep(60)
server = socket.create_server(("127.0.0.1", port))
connection, _ = server.accept()
data, count = b"", 0
while True:
    while b"\x1a" not in data:
        data += connection.recv(4096)
    text, data = data.split(b"\x1a", 1)
    count += 1
    if mode == "silent" or mode == "silent later" and count > 2:
        time.sleep(60)
    if text == b"shutdown" and mode != "stays":
        sys.exit(0)
    answer = word if text == b"set quartet_word" else b"" if text.startswith(b"irscan") and mode != "irscan fails" else b"Error: IR" if text.startswith(b"irscan") else b"0362d093"
    connection.sendall(answer + b"\x1a")
'''


# The OpenOCD of a visitor, which answers all that it is asked as if our design were there, and says what it was told
VISITOR = r'''
import socket, sys
server = socket.create_server(("127.0.0.1", int(sys.argv[1])))
print("ready", flush=True)
while True:
    connection, _ = server.accept()
    data = b""
    while True:
        piece = connection.recv(4096)
        if not piece:
            break
        data += piece
        while b"\x1a" in data:
            text, data = data.split(b"\x1a", 1)
            print("GOT", text.decode(), flush=True)
            if text == b"shutdown":
                sys.exit(0)
            connection.sendall((b"" if text.startswith(b"irscan") else b"%x" % 0xAC07) + b"\x1a")
'''


class Quick(arty.Ocd):
    TIMEOUT, COMMAND, LEAVE = 1, 0.5, 0.5


def port():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def try_it(mode, folder):
    """(what happened, seconds, whether the child is still there)."""
    children = []
    real = subprocess.Popen

    def popen(*args, **options):
        children.append(real(*args, **options))
        return children[-1]

    start, ocd, said = time.monotonic(), None, "well"
    with mock.patch.dict(os.environ, MODE=mode), mock.patch.object(subprocess, "Popen", popen):
        try:
            ocd = Quick(port=port(), command=(sys.executable, str(folder / "stand_in.py")))
            assert ocd.scan(arty.IDCODE_IR, 0, 32) == arty.IDCODE
            arty.jprogram(ocd)
        except RuntimeError as error:
            said = str(error)
        if ocd:
            before = time.monotonic()
            for _ in range(5):                  # once it hangs, nobody waits again
                try:
                    ocd.command("x")
                except RuntimeError:
                    pass
            assert time.monotonic() - before < 1
            ocd.close()
    return said, time.monotonic() - start, alive(children[0].pid)


class Old(Quick):
    """As it was: whoever answers on the port is ours."""

    def _alive(self):
        pass

    def _connect(self, port):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=1)


def visitor(kind, ours):
    """A visitor's OpenOCD has the port that ours would take. ours: the program in the place of our openocd, which ends because it
    cannot have the port. Returns (what our class said, what the visitor was told, whether the visitor still runs)."""
    number = port()
    other = subprocess.Popen([sys.executable, "-c", VISITOR, str(number)], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "ready"
        said = "nothing"
        try:
            ocd = kind(port=number, command=(sys.executable, "-c", ours))
            time.sleep(0.3)
            if arty.is_ours(ocd.scan):
                arty.jprogram(ocd)
            ocd.close()
        except RuntimeError as error:
            said = str(error)
        time.sleep(0.2)
        runs = other.poll() is None
    finally:
        other.kill()
    return said, [line[4:].strip() for line in other.communicate()[0].splitlines()], runs


def visitors():
    """Nothing but one harmless question reaches the OpenOCD of somebody else, and it goes on."""
    for ours, words in (("import sys; sys.exit(1)", "ended with status 1"), ("import time; time.sleep(0.4)", "another program answers"),
                        ("import time; time.sleep(60)", "another program answers")):
        for kind in (Quick, functools.partial(arty.acorn.OpenOcd, adapter=["none"], group=0)):     # that of the Arty and that of the Acorn
            said, told, runs = visitor(kind, ours)
            assert words in said or "another program answers" in said, said
            assert runs and set(told) <= {"set quartet_word"}, (told, runs)
    said, told, runs = visitor(Old, "import sys; sys.exit(1)")      # planted: attack a2
    assert said == "nothing" and "irscan xc7.tap 0xb" in told and told[-1] == "shutdown" and not runs, (said, told, runs)
    # and our own process ends after the start: nothing more is sent
    with mock.patch.dict(os.environ, MODE="good"):
        ocd = Quick(command=(sys.executable, str(Path(tempfile.gettempdir()) / "stand_in.py")))
        ocd.process.kill()
        ocd.process.wait()
        try:
            ocd.command("shutdown")
        except RuntimeError as error:
            assert "ended with status" in str(error)
        else:
            raise AssertionError("a command went out without a process of ours")
        ocd.close()
    assert len({arty.acorn.free_port() for _ in range(5)}) > 1


def main():
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / "stand_in.py").write_text(STAND_IN)
        tempfile.tempdir = name
        cases = {"good": "well", "ends": "ended with status 1", "no port": "does not open its Tcl port", "silent": "does not answer",
                 "silent later": "gave no answer", "stays": "well", "irscan fails": "Error: IR"}
        for mode, text in cases.items():
            said, seconds, left = try_it(mode, folder)
            assert text in said and not left and seconds < 15, (mode, said, seconds, left)
        visitors()
        # As it was: an OpenOCD that stays is not ended
        old = mock.patch.object(Quick, "close", lambda ocd: (ocd.socket.close(), ocd.process.wait(timeout=0.5)))
        with old:
            try:
                try_it("stays", folder)
            except subprocess.TimeoutExpired:
                pass
            else:
                raise AssertionError("the old close() was not noticed")
        subprocess.run(["pkill", "-9", "-f", str(folder / "stand_in.py")], check=False)
        # A full disk: the log of OpenOCD goes nowhere, and it works
        with mock.patch.object(tempfile, "NamedTemporaryFile", side_effect=OSError(28, "No space left on device")):
            assert try_it("good", folder)[0] == "well"

        start = time.monotonic()
        try:
            bounded([sys.executable, "-c", "import signal, time; signal.signal(15, signal.SIG_IGN); time.sleep(60)"], 0.5, 1)
        except subprocess.TimeoutExpired:
            assert time.monotonic() - start < 5
        else:
            raise AssertionError("bounded() waited")

        # detach(): the first process ends, the other goes on in a session of its own, and a lost connection does not stop it
        out = folder / "run.out"
        program = ("import sys, os, signal, time; sys.path.insert(0, %r); import run; run.detach(%r); "
                   "signal.signal(signal.SIGHUP, signal.SIG_IGN); time.sleep(1); print('still here', os.getsid(0) == os.getpid())"
                   % (str(Path(__file__).resolve().parent), str(out)))
        start = time.monotonic()
        first = subprocess.Popen([sys.executable, "-B", "-c", program], stdout=subprocess.PIPE, text=True, start_new_session=True)
        said, _ = first.communicate(timeout=10)
        assert first.returncode == 0 and "goes on as process" in said
        try:
            os.killpg(first.pid, signal.SIGHUP)
        except ProcessLookupError:
            pass                                # the group of the first process is empty: the other one has left it
        for _ in range(50):
            if "still here True" in out.read_text():
                break
            time.sleep(0.1)
        else:
            raise AssertionError("the run did not go on: " + out.read_text())
        tempfile.tempdir = None
    print("7 ways of OpenOCD, each one ended in time and no child left; the old close() left it; detach() goes on alone")
    print("the OpenOCD of a visitor on our port gets one harmless question at most, and lives; before, it got JPROGRAM and shutdown")


if __name__ == "__main__":
    main()
