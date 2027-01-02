"""Is somebody using this board? It reads and changes nothing. Right before the load:

    python3 fpga/arty/pi/look.py --since "2027-01-01 20:50"

--since: the last time that we looked, in UTC. Exit 0 only if no terminal is open, no session of tmux is attached, no program uses
the board or the adapter, and nothing of others is newer than that: no process of this user, wherever it hangs, and nothing in
the home folder. It gives no names of files, programs or persons: only how many, and process numbers.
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

PROGRAMS = re.compile(r"openocd|openFPGALoader|picocom|minicom|screen|SCREEN|fpgas-|litex|ttyUSB|tcpdump|wireshark|tshark|dumpcap|ethtool|"
                      r"\btio\b|%s" % ADAPTER)
# What the site itself runs on every Pi with an Acorn: two services of root, and what the first login of anybody starts, which stays.
# A program that a visitor starts from there has its own line, and is seen.
SERVICES = re.compile(r"/usr/bin/python3 /usr/local/lib/fpgas-online/fleet/fleet_agent\.py$|/bin/bash -x /usr/local/bin/fpgas-gst-libcam\.sh$")
WELCOME = re.compile(r"(/usr)?/lib/systemd/systemd --user$|\(sd-pam\)$|tail -f /dev/null$|"
                     r"tmux new-session -d -s default -n h cat '/usr/share/fpgas-online-setup-pi/tmux-help'; exec tail -f /dev/null$")
# One more service of the site runs as the user of everybody, so its command line proves nothing. Its group does: only root starts a system service.
BRIDGE = re.compile(r"/usr/bin/python3 -m fpgas_tt --device /dev/ttboard$")
BRIDGE_GROUP = "0::/system.slice/fpgas-tt.service"
LOGIN = re.compile(r"sshd(-session)?: \S+@")    # the process of a login, which runs as its user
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


def people(processes, since, me, started, users=None):
    """(reasons to leave, notes) from {pid: (parent, command line)}: what has begun since the last look and is not of our own line,
    which is this process, those above it, and all that our own login has started. A visitor may work in a terminal of the web, in
    screen or with a program that has left its login, so it does not matter what a process hangs from. users: the processes of this
    user, or None for all."""
    parents = {pid: parent for pid, (parent, _) in processes.items()}
    line = line_of(me, parents)
    ours = {pid for pid in line if LOGIN.match(processes.get(pid, (0, ""))[1])} | {me}
    new, logins = [], 0
    for pid, (_, text) in processes.items():
        if pid in line or ours & set(line_of(pid, parents)) or users is not None and pid not in users:
            continue
        when = started(pid)
        if when is not None and when > since:
            new.append(pid)
        elif when is not None and LOGIN.match(text):
            logins += 1
    found = ["%d processes of this user are newer than the last look, and not ours: %s" % (len(new), " ".join(map(str, sorted(new)[:10])))]
    return found * bool(new), ["%d older logins by ssh" % logins]


def group(pid):
    """The control group of a process, or nothing if it has ended."""
    try:
        return Path("/proc/%d/cgroup" % pid).read_text().strip()
    except OSError:
        return ""


def of_the_site(processes, owners, group=group):
    """Numbers of the processes that the site starts by itself, from {pid: (parent, command line)} and {pid: user}."""
    found = {pid for pid, (_, text) in processes.items() if (SERVICES if owners[pid] == 0 else WELCOME).match(text.strip())}
    found |= {pid for pid, (parent, text) in processes.items() if parent == 1 and BRIDGE.match(text.strip()) and group(pid) == BRIDGE_GROUP}
    return {pid for pid in found if not processes[pid][1].startswith("tail") or processes[pid][0] in found}     # the tail of that tmux only


def terminals(text, site=False):
    """Lines of `who` with somebody at a terminal. site: not the window of a tmux, which is there also if nobody looks at it: whether
    a session is attached is asked apart."""
    return [line for line in text.splitlines() if "pts/" in line and not (site and re.search(r"\(tmux\(\d+\)\.%\d+\)$", line.strip()))]


def look(host, since, acorn=False):
    """(reasons to leave, notes)."""
    found = ["a terminal is open: " + " ".join(line.split()[1:4]) for line in terminals(host.read("who"), acorn)]
    attached = [line for line in host.read("tmux", "list-sessions", "-F", "#{session_attached}").splitlines()
                if line.strip().isdigit() and int(line)]
    if attached:
        found.append("%d sessions of tmux are attached" % len(attached))
    processes, owners = {}, {}
    for line in host.read("ps", "-eo", "pid=,ppid=,uid=,args=").splitlines():
        pid, parent, user, text = (line.split(None, 3) + [""])[:4]
        processes[int(pid)], owners[int(pid)] = (int(parent), text), int(user)
    site = of_the_site(processes, owners) if acorn else set()
    users = {pid for pid, user in owners.items() if user == os.getuid()} - site
    mine = set(line_of(os.getpid(), {pid: parent for pid, (parent, _) in processes.items()}))
    found += ["a program uses the board or the adapter: process %d" % pid for pid, (_, text) in processes.items()
              if pid not in mine | site and PROGRAMS.search(text) and "ps -eo" not in text and not text.startswith("[")]
    found += ["process %d has a port of the board open" % pid for pid in holders() - mine]
    reasons, notes = people(processes, since, os.getpid(), started, users)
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
    parser.add_argument("--acorn", action="store_true", help="on a Pi with an Acorn: without the question about the network adapter, and "
                        "what the site itself runs there is nobody")
    args = parser.parse_args()
    print("here it is " + clock())
    try:
        since = moment(args.since)
    except ValueError as error:
        parser.error(str(error))
    host = Host()
    reasons, notes = look(host, since, args.acorn)
    if not args.acorn:
        reasons += ["the adapter: " + reason for reason in host.wrong_adapter()]
    print("\n".join(notes))
    print("\n".join("LEAVE: " + reason for reason in reasons) or "nobody is here" + ", and the adapter is the right one" * (not args.acorn))
    return int(bool(reasons))


if __name__ == "__main__":
    sys.exit(main())
