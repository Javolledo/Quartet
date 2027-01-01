"""Run the pinned sigrok decoder on the two-pin VCD files made by test_device."""
import sys
from pathlib import Path
from types import SimpleNamespace


def samples(path):
    with path.open() as trace:
        for line in trace:
            if line.startswith("#"):
                yield int(line[1:]), (int(next(trace)[0]), int(next(trace)[0]))


def replay(decoder, path):
    trace = samples(path)
    packets = []

    class Adapter(decoder):
        def register(self, output):
            return output

        def put(self, start, end, output, data):
            if output == "python" and data[0] != "NEW STATE":
                packets.append((data[0], data[1][0]))

        def wait(self, conditions):
            if isinstance(conditions, dict):
                conditions = [conditions]
            for self.samplenum, pins in trace:
                old, self.pins = self.pins, pins
                for cond in conditions:
                    channel, edge = next(iter(cond.items()))
                    if old[channel] != pins[channel] and edge in ("e", "fr"[pins[channel]]):
                        return pins
            raise EOFError

    pd = Adapter()
    pd.samplenum, pd.pins = next(trace)
    pd.start()
    try:
        pd.decode()
    except EOFError:
        pass
    expected = []
    for reg, width, tdi, tdo in [
        ("DR", 32, 0x87654321, 0x12345001), ("IR", 4, 2, 1),
        ("DR", 8, 0xa6, 0), ("DR", 8, 0x31, 0xa6), ("IR", 4, 15, 1), ("DR", 6, 0x2d, 0x1a),
    ]:
        expected.extend([(reg + " TDI", f"{tdi:0{width}b}"), (reg + " TDO", f"{tdo:0{width}b}")])
    assert packets == expected, packets
    print(path.name, "all 6 IR/DR scans matched in both directions")


if __name__ == "__main__":
    sys.path.insert(0, sys.argv[1])
    sys.modules["sigrokdecode"] = SimpleNamespace(Decoder=object, OUTPUT_ANN="ann", OUTPUT_PYTHON="python")
    from cjtag.pd import Decoder

    for period in (100, 101, 1000):
        replay(Decoder, Path(__file__).parent / "sim_build" / f"scan-{period}.vcd")
