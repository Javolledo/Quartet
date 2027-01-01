"""What the judges of the eight drawn protocols share: the bytes, and the comparison with the decoder of sigrok.

    .venv/bin/python -B verif/bench/run.py verif/draw/real/mdio                                # the program meets the device
    verif/sigrok/sim_build/venv/bin/python -B verif/draw/real/mdio/judge.py --bad              # sigrok reads the same wires

`protocol.py` of each folder joins the program of examples/ with the device of verif/devices/. Three sessions wrote the three.
The bytes are those of `named.py SEED NAME`."""
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "verif" / "draw"))

from named import payload                           # noqa: E402

SEED = "d81d3778b4d0c4d2531d14c99aa8f6f16fdec983810d272e7458aacee8173221"


class Fields:
    """Takes the fields of a protocol from the bytes of the draw, in order, the highest bit first."""

    def __init__(self, name, count=32):
        self.bytes = payload(SEED, name, count)
        self.bits = "".join(f"{byte:08b}" for byte in self.bytes)

    def take(self, count):
        assert count <= len(self.bits), "no bytes left"
        bits, self.bits = self.bits[:count], self.bits[count:]
        return int(bits, 2)


@dataclass
class Case:
    test: str                   # of protocol.py: the run whose wires are read
    pins: dict                  # name of the decoder: wire
    decoder: str                # with its options
    annotations: str            # the classes that are asked for
    read: object                # function: names of the annotations, in order -> what was read
    expected: list
    bad_bit: dict               # as in verif/sigrok/judge.py
    step_ns: int = 10
    allow_z: tuple = ()
    complaints: tuple = ("error", "warning", "invalid", "illegal", "short")     # words that no annotation may have
    stop_ns: int = None


def main(folder, cases):
    sys.path.insert(0, str(ROOT / "verif" / "sigrok"))
    import judge
    import cases as table
    wanted = [a for a in sys.argv[1:] if not a.startswith("-")]
    failed = False
    for case in cases:
        if wanted and case.test not in wanted:
            continue
        name = f"{Path(folder).name}_{case.test}"
        where = str(Path(folder).resolve().relative_to(ROOT))
        fst = judge.run_bench(table.Case(name, where, rf"protocol\.{case.test}$", case.pins, case.step_ns, [], [], "", {}, {}))
        results = []
        for bad in (None, case.bad_bit) if "--bad" in sys.argv else (None,):
            vcd = judge.SIM_BUILD / f"{name}{'_bad' if bad else ''}.vcd"
            wires = judge.fst_to_vcd(fst, vcd, case.pins, case.step_ns, allow_z=case.allow_z, bad_bit=bad)
            events = judge.parse_events(judge.run_sigrok(vcd, [case.decoder], [case.annotations]))
            names = [event["name"].strip() for event in events]
            if "--raw" in sys.argv:
                print("\n".join(names))
            try:
                got, trouble = case.read(names), wires
            except (ValueError, IndexError, KeyError, AttributeError) as error:
                got, trouble = None, [f"{type(error).__name__}: {error}"]
            trouble = trouble + [n for n in names if any(word in n.lower() for word in case.complaints)]
            results.append((got == case.expected and not trouble, got, trouble))
        ok, got, trouble = results[0]
        line = f"{name:28s} {len(case.expected):4d} items  {'PASS' if ok else 'FAIL'}"
        if len(results) > 1:
            line += f"   wrong bit {'MISSED' if results[1][0] else 'noticed'}"
        print(line, flush=True)
        if not ok:
            print(f"  expected {case.expected}\n  read     {got}\n  trouble  {trouble[:4]}")
        failed = failed or not ok or len(results) > 1 and results[1][0]
    raise SystemExit(int(failed))
