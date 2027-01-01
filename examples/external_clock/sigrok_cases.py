"""The judge of external_clock: cases in the form of verif/sigrok/cases.py, run by verif/sigrok/judge.py.

    verif/sigrok/sim_build/venv/bin/python -B examples/external_clock/sigrok_cases.py --bad

sigrok reads the wires of the board, before the pads, and has to give the lists of vectors.py. The test passes only if the chip
received the same lists. The planted error of each case is one wrong bit on a wire of the capture."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "verif/sigrok")]

from cases import Case                                  # noqa: E402
import vectors                                          # noqa: E402

CASES = {}


def case(name, test, pins, decoder, annotations, kind, expected, bad_bit, **kw):
    CASES["ext_" + name] = Case(name="ext_" + name, folder="examples/external_clock", test=r"\.%s$" % test, pins=pins, step_ns=1,
                                decoders=[decoder], annotations=[annotations], kind=kind, expected=expected, bad_bit=bad_bit, **kw)


def flip(pin, edge):
    """From a falling edge of the clock to the next one."""
    return {"pin": pin, "clk": "sck", "edge_start": edge, "edge_end": edge + 2}


for number, name in enumerate(vectors.I2S_CLOCKS):
    samples = ["%s channel: %08x" % (side, sample) for frame in vectors.I2S_FRAMES for side, sample in zip(("Left", "Right"), frame)]
    samples.append("Left channel: 00000000")
    case("i2s_" + name, "test_judge_i2s/clock=%d" % number, {"sck": 3, "ws": 4, "sd": 5}, "i2s:sck=sck:ws=ws:sd=sd",
         "i2s=left:right:warnings", "i2s", {"events": samples}, flip("sd", 1001), error_tids=("Warnings",))

for number, (name, (_, mode, _, _)) in enumerate(vectors.SPI_CLOCKS.items()):
    half = mode & 1
    case("spi_" + name, "test_judge_spi/clock=%d" % number, {"cs": 6, "sck": 4, "mosi": 5, "miso": 7},
         "spi:cs=cs:clk=sck:mosi=mosi:miso=miso:cpol=%d:cpha=%d" % (half, half), "spi=mosi-data:miso-data:warning", "spi",
         {"mosi": sum(vectors.SPI_MOSI, []), "miso": sum(vectors.SPI_MISO, [])}, flip("miso", 301 - half), allow_z=("miso",),
         error_tids=("Other",))

words = [word for size in vectors.STREAM_SIZES for word in (vectors.STREAM * 2)[:size]]
case("spi_stream", "test_judge_stream", {"cs": 4, "sck": 3, "miso": 5}, "spi:cs=cs:clk=sck:miso=miso", "spi=miso-data:warning",
     "i2s", {"events": ["%02X" % byte for word in words for byte in divmod(word, 256)]}, flip("miso", 101), allow_z=("miso",))

if __name__ == "__main__":
    import judge

    judge.CASES.clear()
    judge.CASES.update(CASES)
    if all(argument.startswith("-") for argument in sys.argv[1:]):
        sys.argv.append("--all")
    raise SystemExit(judge.main())
