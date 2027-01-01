"""Is somebody using this board? It reads and changes nothing. Right before the load:

    python3 fpga/arty/pi/look.py --since "2027-01-01 20:50"

--since: the last time that we looked, in UTC. Exit 0 only if no terminal is open, no session of tmux is attached, no program uses
the board or the adapter, and nothing of others is newer than that: no login by ssh, no program in an older login or in tmux,
and nothing in the home folder. It gives no names of files, programs or persons: only how many, and process numbers.
Our own files are called quartet*. Older logins without a terminal are counted and printed, and are no reason to leave: they
were there at the last look too."""
import argparse
import calendar
import os
import re
import sys
import time
from pathlib import Path

from host import ADAPTER, Host

PROGRAMS = re.compile(r"openocd|openFPGALoader|picocom|minicom|screen|litex|ttyUSB|tcpdump|wireshark|tshark|dumpcap|ethtool|"
                      r"\btio\b|%s" % ADAPTER)
LOGIN = re.compile(r"sshd(-session)?: \w+@")    # the process of a login, which runs as its user
HOME = Path("/home/pi")
TREES = (HOME, HOME / "Uploads")


def moment(text):
    """Seconds since 1970 of a date and time in UTC. One that is still to come would hide everybody."""
    since = calendar.timegm(time.strptime(text, "%Y-%m-%d %H:%M"))
    if since > time.time():
        raise ValueError("%s UTC is in the future: here it is %s" % (text, clock()))
    return since


def clock():
    """The time of this computer, as its user sees it and in UTC."""
    return time.strftime("%Y-%m-%d %H:%M:%S %Z") + ", " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())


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


def started(pid):
    """When a process began, in seconds since 1970, or None if it has ended."""
    try:
        ticks = int(Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[19])
    except OSError:
        return None
    boot = int(re.search(r"^btime (\d+)", Path("/proc/stat").read_text(), re.M)[1])
    return boot + ticks / os.sysconf("SC_CLK_TCK")


def line_of(pid, parents):
    """The process and all those above it."""
    line = [pid]
    while parents.get(line[-1], 0) > 1:
        line.append(parents[line[-1]])
    return line


def people(processes, since, me, started):
    """(reasons to leave, notes) from {pid: (parent, command line)}: who is logged in by ssh, and what is new in old logins."""
    parents = {pid: parent for pid, (parent, _) in processes.items()}
    mine = set(line_of(me, parents))
    roots = {pid for pid, (_, text) in processes.items() if (LOGIN.match(text) or text.startswith("tmux")) and pid not in mine}
    logins = {pid for pid in roots if LOGIN.match(processes[pid][1])}
    new = set()
    for pid in processes:
        line = line_of(pid, parents)
        if pid not in mine and me not in line and roots & set(line):
            when = started(pid)
            if when is not None and when > since:
                new.add(pid)
    found = []
    if new & logins:
        found.append("%d logins by ssh are newer than the last look" % len(new & logins))
    if new - logins:
        found.append("%d programs in the logins of others or in tmux are newer than the last look" % len(new - logins))
    return found, ["%d older logins by ssh without anything new" % len(logins - new)]


def look(host, since):
    """(reasons to leave, notes)."""
    found = ["a terminal is open: " + " ".join(line.split()[1:4]) for line in host.read("who").splitlines() if "pts/" in line]
    attached = [line for line in host.read("tmux", "list-sessions", "-F", "#{session_attached}").splitlines()
                if line.strip().isdigit() and int(line)]
    if attached:
        found.append("%d sessions of tmux are attached" % len(attached))
    processes = {}
    for line in host.read("ps", "-eo", "pid=,ppid=,args=").splitlines():
        pid, parent, text = (line.split(None, 2) + [""])[:3]
        processes[int(pid)] = int(parent), text
    mine = set(line_of(os.getpid(), {pid: parent for pid, (parent, _) in processes.items()}))
    found += ["a program uses the board or the adapter: process %d" % pid for pid, (_, text) in processes.items()
              if pid not in mine and PROGRAMS.search(text) and "ps -eo" not in text and not text.startswith("[")]
    found += ["process %d has a port of the board open" % pid for pid in holders() - mine]
    reasons, notes = people(processes, since, os.getpid(), started)
    new = []
    for tree in TREES:
        for path in tree.iterdir():
            dotted = path.name.startswith(".") and path.name != ".bash_history"
            if not path.name.startswith("quartet") and path != TREES[1] and not dotted and path.lstat().st_mtime > since:
                new.append(path)
    if new:
        reasons.append("%d files or folders of others are newer than the last look" % len(new))
    return found + reasons, notes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", required=True, help="date and time in UTC")
    args = parser.parse_args()
    print("here it is " + clock())
    try:
        since = moment(args.since)
    except ValueError as error:
        parser.error(str(error))
    host = Host()
    reasons, notes = look(host, since)
    reasons += ["the adapter: " + reason for reason in host.wrong_adapter()]
    print("\n".join(notes))
    print("\n".join("LEAVE: " + reason for reason in reasons) or "nobody is here, and the adapter is the right one")
    return int(bool(reasons))


if __name__ == "__main__":
    sys.exit(main())
