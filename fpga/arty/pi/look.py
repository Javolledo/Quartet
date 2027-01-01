"""Is somebody using this board? It reads and changes nothing. Right before the load:

    python3 fpga/arty/pi/look.py --since "2027-01-01 20:50"

--since: the last time that we looked. Exit 0 only if no terminal is open, no session of tmux is attached, no program uses the
board or the adapter, and nothing of others in the home folder is newer than that. It gives no names of files: only how
many. Our own files are called quartet*."""
import argparse
import os
import re
import sys
import time
from pathlib import Path

from host import ADAPTER, Host

PROGRAMS = re.compile(r"openocd|openFPGALoader|picocom|minicom|screen|litex|ttyUSB|tcpdump|wireshark|tshark|dumpcap|ethtool|"
                      r"\btio\b|%s" % ADAPTER)
HOME = Path("/home/pi")
TREES = (HOME, HOME / "Uploads")


def ancestors():
    mine = [os.getpid()]
    while mine[-1] > 1:
        mine.append(int(Path("/proc/%d/stat" % mine[-1]).read_text().rsplit(")", 1)[1].split()[1]))
    return set(mine)


def holders():
    """Programs of this user that have a port of the board open."""
    found = set()
    for folder in Path("/proc").glob("[0-9]*/fd"):
        try:
            for link in folder.iterdir():
                if re.match(r"/dev/(ttyUSB|bus/usb)", os.readlink(link)):
                    found.add(int(folder.parent.name))
        except OSError:
            continue
    return found


def look(host, since):
    """Reasons to leave."""
    found, mine = [], ancestors()
    found += ["a terminal is open: " + " ".join(line.split()[1:4]) for line in host.read("who").splitlines() if "pts/" in line]
    attached = [line for line in host.read("tmux", "list-sessions", "-F", "#{session_attached}").splitlines()
                if line.strip().isdigit() and int(line)]
    if attached:
        found.append("%d sessions of tmux are attached" % len(attached))
    for line in host.read("ps", "-eo", "pid=,args=").splitlines():
        pid, text = line.split(None, 1)
        if int(pid) not in mine and PROGRAMS.search(text) and "ps -eo" not in text and not text.startswith("["):
            found.append("a program uses the board or the adapter: process %s, %s" % (pid, text.split()[0]))
    found += ["process %d has a port of the board open" % pid for pid in holders() - mine]
    new = []
    for tree in TREES:
        for path in tree.iterdir():
            dotted = path.name.startswith(".") and path.name != ".bash_history"
            if not path.name.startswith("quartet") and path != TREES[1] and not dotted and path.lstat().st_mtime > since:
                new.append(path)
    if new:
        found.append("%d files or folders of others are newer than the last look" % len(new))
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", required=True, help="date and time of this computer")
    args = parser.parse_args()
    host = Host()
    reasons = look(host, time.mktime(time.strptime(args.since, "%Y-%m-%d %H:%M")))
    reasons += ["the adapter: " + reason for reason in host.wrong_adapter()]
    print("\n".join("LEAVE: " + reason for reason in reasons) or "nobody is here, and the adapter is the right one")
    return int(bool(reasons))


if __name__ == "__main__":
    sys.exit(main())
