"""Runs the decoder `cjtag` of sigrok, the file pd.py as it is, on two lists of edges. Only what that decoder needs of sigrok."""
import importlib.util
import sys
import types
from enum import Enum


class _Ended(Exception):
    pass


class _Decoder:
    def register(self, kind):
        return kind

    def put(self, start, end, kind, data):
        if kind == "python":
            self.found.append(data)

    def wait(self, conditions):
        conditions = [conditions] if isinstance(conditions, dict) else conditions
        while True:
            self.at += 1
            if self.at >= len(self.samples):
                raise _Ended
            old, new = self.samples[self.at - 1][1:], self.samples[self.at][1:]
            for condition in conditions:
                if all(old[pin] != new[pin] and (kind == "e" or new[pin] == (kind == "r")) for pin, kind in condition.items()):
                    self.samplenum = self.samples[self.at][0]
                    return new


class _Names(Enum):
    @classmethod
    def from_list(cls, name, items):
        return _Names(name, [(item.replace("-", "_").replace("/", "_"), item) for item in items])

    @classmethod
    def from_str(cls, name, text):
        return cls.from_list(name, text.split())


def decode(pd, samples):
    """samples: [(time, TCKC, TMSC)], one for each change. Returns [["DR TDI", "0101"], ...]: the right bit came first."""
    srd = types.ModuleType("sigrokdecode")
    srd.Decoder, srd.OUTPUT_PYTHON, srd.OUTPUT_ANN = _Decoder, "python", "ann"
    helper = types.ModuleType("common.srdhelper")
    helper.SrdStrEnum = _Names
    kept = {name: sys.modules.get(name) for name in ("sigrokdecode", "common.srdhelper")}
    sys.modules.update({"sigrokdecode": srd, "common.srdhelper": helper})
    try:
        spec = importlib.util.spec_from_file_location("sigrok_cjtag", pd)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, old in kept.items():
            sys.modules.pop(name) if old is None else sys.modules.update({name: old})
    decoder = module.Decoder()
    decoder.samples, decoder.at, decoder.found = samples, 0, []
    decoder.start()
    try:
        decoder.decode()
    except _Ended:
        pass
    return [[kind, data[0]] for kind, data in decoder.found if kind != "NEW STATE"]
