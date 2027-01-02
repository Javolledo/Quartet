"""The eFPGA words of the examples, compiled where the pack is made: the Pi has no Yosys and no python-sat.

    python fpga/acorn/pi/words.py OUT.json      with the packages of sw/requirements.txt; pack.sh does it

install() makes the board description read the words from that file. Without the file it compiles, as anywhere else."""
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TABLE = Path(__file__).resolve().parent / "words.json"
EXAMPLES = ("uart", "i2c", "spi", "spi_flash", "linux_board", "mdio", "external_clock")


def key(source):
    return hashlib.sha256(Path(source).read_text().encode()).hexdigest()


def build(out):
    sys.path.insert(0, str(ROOT / "sw"))
    from quartet.fabric import cached_words
    sources = [path for name in EXAMPLES for path in sorted((ROOT / "examples" / name).glob("*.v"))]
    sources += sorted(Path(__file__).resolve().parent.glob("*.v"))
    Path(out).write_text(json.dumps({key(path): list(cached_words(path)) for path in sources}) + "\n")
    return len(sources)


def install():
    """True if the words come from the file: QUARTET_WORDS, or words.json beside this one."""
    path = Path(os.environ.get("QUARTET_WORDS") or TABLE)
    if not path.is_file():
        return False
    import quartet.fabric as fabric
    table = json.loads(path.read_text())

    def cached_words(source):
        if key(source) not in table:
            raise fabric.FabricError("%s:1: not in %s: make the pack again" % (source, path.name))
        return tuple(table[key(source)])

    fabric.cached_words = cached_words
    return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: words.py OUT.json")
    print("%d Verilog files compiled into %s" % (build(sys.argv[1]), sys.argv[1]))
