"""The chip as the C++ model (verif/model), for a script without a board: usb.link("model"). CPython.

The first use builds the model with c++ (or $CXX) and keeps it in verif/bench/sim_build. Time in the chip passes only
while the host sends a command, as long as the SPI port would take. The pins are as on the demo board with nothing
plugged in: a uio pin that the chip drives reads its own level, a released one reads 1, and ui3 to ui7 read 0.
"""
import importlib.util
from ctypes import CDLL, POINTER, Structure, c_char_p, c_int, c_uint, c_uint64, c_void_p, cast
from pathlib import Path

from quartet.link import LinkError, to_bytes, to_words

BENCH = Path(__file__).resolve().parents[2] / "verif/bench"
CLUSTERS = 2


class Ops(Structure):
    _fields_ = [(name, c_void_p) for name in ("clone_state", "copy_state", "drop")]


def _build():
    spec = importlib.util.spec_from_file_location("quartet_bench_build", BENCH / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    try:
        return build.native(), build.logic()
    except Exception as error:
        raise LinkError("the model did not build (%s): it needs a C++17 compiler, c++ or $CXX" % error) from None


def _bind(library, name, result, *args):
    function = getattr(library, name)
    function.restype, function.argtypes = result, args
    return function


class Chip:
    def __init__(self, hz=60000000, spi_hz=8000000, seed=1):
        model, logic = _build()
        lib, fabric = CDLL(str(model)), CDLL(str(logic))
        ptr, u = c_void_p, c_uint
        create = _bind(lib, "q_create", ptr, u, u, u)
        attach = _bind(lib, "q_attach_stateful", c_int, ptr, u, u, ptr, ptr, Ops)
        self._request = _bind(lib, "request", None, ptr, u, u)
        self._change = _bind(lib, "change", None, ptr, u, u, u)
        self._predict = _bind(lib, "predict", u, ptr, u, c_char_p, u, u)
        self._commit = _bind(lib, "commit_span", c_uint64, ptr, u)
        model_of = create(CLUSTERS, 16, 39)
        _bind(lib, "q_scramble", None, ptr, u)(model_of, seed)          # memories as at power-up
        _bind(fabric, "create", ptr)
        ops = Ops(*(cast(getattr(fabric, k), c_void_p) for k, _ in Ops._fields_))
        for cluster in range(CLUSTERS):
            for unit in range(2):
                if not attach(model_of, cluster, unit, fabric.tick, fabric.create(), ops):
                    raise LinkError("the model does not take the eFPGA %d of cluster %d" % (unit, cluster))
        self._engine = _bind(lib, "engine_new", ptr, ptr)(model_of)
        self.word_clocks = max(1, 16 * hz // spi_hz)
        self.clocks = 0
        self.pins = None
        self._see(0)

    def _see(self, out):
        """The inputs that follow from the outputs: level in bits 0-15, enable in bits 16-31; uio0-7 come first."""
        enable = out >> 16 & 0xFF
        pins = (out & enable) | (0xFF & ~enable)
        if pins != self.pins:
            self.pins = pins
            self._change(self._engine, pins, 0, 0)

    def _step(self, limit):
        """Runs up to `limit` clocks, up to a change of a pin or an answer. Returns the word of commit_span()."""
        count = self._predict(self._engine, limit, None, 0, 0)
        if not count:
            raise LinkError("the model stopped")
        out = self._commit(self._engine, count)
        self.clocks += count
        self._see(out)
        return out

    def run(self, clocks):
        end = self.clocks + clocks
        while self.clocks < end:
            self._step(end - self.clocks)

    def transfer(self, data):
        """One command of the host port (docs/spec.md, section 12). A read also reads the word after its last one."""
        command, *words = to_words(data)
        values = []
        self.run(self.word_clocks)
        for at, word in enumerate(words):
            end = self.clocks + self.word_clocks
            self._request(self._engine, command & 0xF000 | (command + at) & 0x0FFF, word)
            for _ in range(1000):
                out = self._step(self.word_clocks)
                if out >> 33 & 1:
                    break
            else:
                raise LinkError("the model does not grant the host")
            values.append(out >> 34 & 0xFFFF)
            self.run(max(0, end - self.clocks))
        if command & 0x8000:
            return bytes(len(data))
        return bytes(4) + to_bytes(values[:-1])
