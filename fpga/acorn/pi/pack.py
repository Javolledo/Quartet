"""What the Pi needs, in one archive with the folder quartet-acorn/ on top.

    .venv/bin/python -B fpga/acorn/pi/pack.py [OUT.tar.gz]     with the packages of sw/requirements.txt

The files are those that git knows: a new one that nobody has added stays out, and so do caches and build output. commit.txt says from which commit,
and words.json has the eFPGA words, which the Pi cannot compile."""
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import words  # noqa: E402 - the path above

FOLDERS = ("sw/quartet", "sw/demo_board", "fpga/acorn", "fpga/arty",
           *("examples/" + name for name in words.EXAMPLES))
TOP = "quartet-acorn"


def git(*arguments):
    return subprocess.run(["git", "-C", str(words.ROOT), *arguments], capture_output=True, text=True, check=True,
                          timeout=30).stdout


def anonymous(info):
    """No name of a user or of a group of the machine that packs."""
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    return info


def files():
    names = git("ls-files", "-z", "--cached", "--", *FOLDERS).split("\0")
    return [name for name in names if name and (words.ROOT / name).is_file()
            and not name.startswith(("fpga/acorn/sim/", "fpga/arty/sim/"))]


def main(arguments):
    out = arguments[0] if arguments else "quartet-acorn.tar.gz"
    names = files()
    commit = git("rev-parse", "HEAD").strip()
    if git("status", "--porcelain", "--", *FOLDERS).strip():
        commit += ", with changes that are not committed"
    with tempfile.TemporaryDirectory() as folder, tarfile.open(out, "w:gz") as archive:
        table, note = Path(folder, "words.json"), Path(folder, "commit.txt")
        words.build(table)
        note.write_text(commit + "\n")
        for name in names:
            archive.add(words.ROOT / name, "%s/%s" % (TOP, name), filter=anonymous)
        archive.add(table, TOP + "/fpga/acorn/pi/words.json", filter=anonymous)
        archive.add(note, TOP + "/commit.txt", filter=anonymous)
    print("%s: %d files and words.json, commit %s" % (out, len(names), commit))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
