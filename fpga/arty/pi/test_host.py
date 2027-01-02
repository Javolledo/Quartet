"""host.py without a board: the texts of ethtool, and when an adapter is refused. The first text is what ethtool 6 says of a port of
a Pi with a link; the others are made from it.

    .venv/bin/python -B fpga/arty/pi/test_host.py"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.append(str(Path(__file__).resolve().parents[2] / "acorn/pi"))

import look  # noqa: E402 - the path above
import pack  # noqa: E402
from host import ABILITIES, FRAMES, MODES, Host, abilities  # noqa: E402

LINKED = """Settings for eth0:
	Supported link modes:   10baseT/Half 10baseT/Full
	                        100baseT/Half 100baseT/Full
	Supported pause frame use: Symmetric Receive-only
	Advertised link modes:  10baseT/Half 10baseT/Full
	                        100baseT/Half 100baseT/Full
	Advertised pause frame use: Symmetric Receive-only
	Advertised auto-negotiation: Yes
	Link partner advertised link modes:  10baseT/Half 10baseT/Full
	                                     100baseT/Half 100baseT/Full
	Link partner advertised pause frame use: No
	Link partner advertised auto-negotiation: Yes
	Speed: 100Mb/s
	Link detected: yes
"""
NO_LINK = LINKED[:LINKED.index("\tLink partner")] + "\tSpeed: Unknown!\n\tLink detected: no\n"
SILENT = """Settings for eth1:
	Advertised link modes:  Not reported
	Advertised pause frame use: No
	Link detected: no
"""
GOOD = {"routes": "default via 192.0.2.1 dev eth0", "addr": "", "link": "3: eth-fpga: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500",
        "ethtool": NO_LINK}


class Fake(Host):
    """A Pi whose commands answer from a table."""

    def __init__(self, **change):
        super().__init__()
        self.table = GOOD | change

    def read(self, *argv):
        if argv[0] == "ethtool":
            return self.table["ethtool"]
        return self.table["link" if "link" in argv else "addr" if "addr" in argv else "routes"]

    def network(self):
        return [self.table["routes"]], ["192.0.2.9 via 192.0.2.1 dev eth0"], ["192.0.2.9:/root"]


class Routes(Host):
    """A Pi whose `ip` and /proc/mounts answer from a table."""

    def __init__(self, default="default via 192.0.2.1 dev eth0 proto dhcp src 192.0.2.7 metric 100 ", more="", get="", source="192.0.2.9"):
        super().__init__()
        self.default, self.more, self.source = default, more, source
        self.get = get or "192.0.2.9 via 192.0.2.1 dev eth0 src 192.0.2.7 uid 1000 \n    cache expires 31sec mtu 1500 \n"

    def read(self, *argv):
        if "get" in argv:
            assert argv[4] == self.source
            return self.get
        return self.default + "\n" if "default" in argv else self.default + "\n" + self.more

    def text(self, path):
        return "%s:/root /media/root-ro nfs ro 0 0\nproc /proc proc rw 0 0\n" % self.source


def routes():
    """What counts as a change of the way of the Pi to its files. The old comparison, of all routes, fails the first two."""
    def old(pi):
        return sorted(line for line in pi.read("ip", "-4", "route").splitlines() if "169.254." not in line)

    good = Routes()
    harmless = (Routes(more="192.0.2.0/24 dev eth-fpga scope link linkdown\n"), Routes(more="198.51.100.0/24 dev eth0 scope link\n"),
                Routes(get="192.0.2.9 via 192.0.2.1 dev eth0 src 192.0.2.7 uid 1000 \n    cache \n"))
    assert all(pi.network() == good.network() for pi in harmless)
    assert [old(pi) != old(good) for pi in harmless] == [True, True, False]
    bad = (Routes(default="default via 192.0.2.1 dev eth-fpga"), Routes(default=""), Routes(source="192.0.2.10"),
           Routes(get="192.0.2.9 dev eth-fpga src 192.0.2.7 uid 1000 \n    cache \n"))
    assert all(pi.network() != good.network() for pi in bad)
    return len(harmless), len(bad)


def visitors():
    """Who is logged in, from lists of processes. We are process 50. Times in seconds; the last look was at 1000."""
    base = {1: (0, "/sbin/init", 0), 10: (1, "sshd: /usr/sbin/sshd -D [listener] 0 of 10-100 startups", 1),
            40: (10, "sshd-session: pi [priv]", 2000), 41: (40, "sshd-session: pi@notty", 2000), 42: (41, "bash -c python3 look.py", 2000),
            50: (42, "python3 look.py", 2001), 51: (50, "ps -eo pid=,ppid=,args=", 2002), 43: (41, "tail -f ours", 2001),
            20: (10, "sshd-session: pi [priv]", 500), 21: (20, "sshd-session: pi@notty", 500), 22: (21, "-bash", 501),
            30: (1, "tmux new-session -t default", 400), 31: (30, "-zsh", 400)}
    cases = {                                   # the attack a4 of the review: whether each one has to be seen
        "nobody new": ({}, False),
        "a visitor who works as we do": ({60: (10, "sshd-session: pi [priv]", 1500), 61: (60, "sshd-session: pi@notty", 1500)}, True),
        "with the old name of sshd": ({61: (10, "sshd: pi@notty", 1500)}, True),
        "a program in an old login": ({61: (22, "scp -t .", 1500)}, True), "a program in tmux": ({61: (31, "make", 1500)}, True),
        "a run like ours with --detach": ({70: (1, "python3 fpga/their/run.py --bit x.bit --detach out", 1500)}, True),
        "the same under systemd": ({5: (1, "/lib/systemd/systemd --user", 300), 70: (5, "python3 their_run.py", 1500)}, True),
        "a loop left by nohup": ({70: (1, "/bin/sh ./loop.sh", 1500), 71: (70, "sleep 30", 1990)}, True),
        "a shell of a terminal of the web": ({60: (1, "/usr/bin/ttyd -p 7681 bash", 5), 61: (60, "bash", 1500)}, True),
        "screen": ({60: (1, "SCREEN -dmS work", 1500), 61: (60, "/bin/bash", 1500)}, True),
        "another shell in our own login": ({61: (41, "tail -f ours", 2001)}, False), "a service of the system": ({61: (1, "/usr/sbin/cron", 1500)}, False)}
    for what, (more, seen) in cases.items():
        table = base | more
        users = {pid for pid, entry in table.items() if "priv" not in entry[1] and entry[1].split()[0] not in (
            "/sbin/init", "sshd:", "/usr/sbin/cron", "/usr/bin/ttyd") or entry[1] == "sshd: pi@notty"}
        found, notes = look.people({pid: entry[:2] for pid, entry in table.items()}, 1000, 50, lambda pid: table[pid][2], users)
        assert bool(found) == seen, (what, found)
        assert notes == ["1 older logins by ssh"] and not any(word in str(found) for word in ("pi", "scp", "make", "python")), notes
    assert look.PROGRAMS.search("SCREEN -dmS work") and look.PROGRAMS.search("sudo fpgas-arty load")
    return len(cases)


def acorn_pi():
    """A Pi with an Acorn as it is when nobody is there, read on 2 January 2027, and what a visitor adds to it."""
    help_ = "tmux new-session -d -s default -n h cat '/usr/share/fpgas-online-setup-pi/tmux-help'; exec tail -f /dev/null"
    free = {906: (1, "/usr/bin/python3 /usr/local/lib/fpgas-online/fleet/fleet_agent.py", 0), 1147: (1, "/bin/bash -x /usr/local/bin/fpgas-gst-libcam.sh", 0),
            6090: (1, "/lib/systemd/systemd --user", 7), 6091: (6090, "(sd-pam)", 7), 6172: (1, help_, 7), 6173: (6172, "tail -f /dev/null", 7),
            1143: (1, "/usr/bin/python3 -m fpgas_tt --device /dev/ttboard", 7)}
    more = {"nothing": (None, False), "a shell in that tmux": ((6172, "-bash", 7), True), "a tail of a visitor": ((1, "tail -f /dev/null", 7), True),
            "the flash tool": ((1, "/usr/bin/python3 /usr/bin/fpgas-acorn-flash dump x", 0), True), "another tmux": ((1, "tmux new-session -d -s mine", 7), True),
            "the command line of the bridge, started by a visitor": ((1, free[1143][1], 7), True), "a program in the group of the bridge": ((1143, "python3 run.py", 7), True),
            "a service of systemd --user": ((6090, "python3 run.py", 7), True), "a user who takes the name of a service": ((1, free[906][1], 7), True)}
    for what, (entry, seen) in more.items():
        table = free | ({9000: entry} if entry else {})
        site = look.of_the_site({pid: one[:2] for pid, one in table.items()}, {pid: one[2] for pid, one in table.items()},
                                lambda pid: look.BRIDGE_GROUP if pid == 1143 or what == "a program in the group of the bridge" else "0::/user.slice/user-1000.slice/session-3.scope")
        assert site == set(free) and (9000 in table) == seen, (what, site)
        left = {pid: one for pid, one in table.items() if pid not in site}
        found, _ = look.people({pid: one[:2] for pid, one in left.items()}, 1000, 50, lambda pid: 2000 if pid == 9000 else 5, set(left))
        programs = [pid for pid, one in left.items() if look.PROGRAMS.search(one[1])]
        assert bool(found or programs) == seen, (what, found, programs)
    window, person = "pi pts/1 1970-01-07 04:35 (tmux(6172).%0)", "pi pts/2 2027-01-02 01:00 (192.0.2.4)"
    assert look.terminals(window + "\n" + person, True) == [person] and look.terminals(window) == [window]
    return len(more)


def times():
    now = time.time()
    with mock.patch.dict("os.environ", TZ="Asia/Tokyo"):        # the zone of the computer changes nothing
        time.tzset()
        assert look.moment("2027-01-01 20:50") == 1798836600
        assert "UTC" in look.clock() and "JST" in look.clock()
        for ahead, good in ((-120, True), (120, False), (86400, False)):
            try:
                look.moment(time.strftime("%Y-%m-%d %H:%M", time.gmtime(now + ahead)))
                assert good, ahead
            except ValueError as error:
                assert not good and "in the future" in str(error)
    time.tzset()


def packed():
    """Only files that git tracks go into the archive."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        (root / "fpga/arty").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", name], check=True)
        for file in ("known.py", "new.py"):
            (root / "fpga/arty" / file).write_text("")
        subprocess.run(["git", "-C", name, "add", "fpga/arty/known.py"], check=True)
        with mock.patch.object(pack.words, "ROOT", root):
            assert pack.files() == ["fpga/arty/known.py"]


def main():
    assert abilities(LINKED, "Link partner advertised") == 0x1E0 and abilities(LINKED, "Advertised") == 0xDE0
    assert abilities(NO_LINK, "Link partner advertised") is None and abilities(SILENT, "Advertised") is None
    bits = [bit for bit in range(16) if ABILITIES >> bit & 1]
    tail = LINKED.index("\tLink partner")
    for n in range(1, 64):                      # every set, written as ethtool does, comes back
        value = sum((n >> i & 1) << bit for i, bit in enumerate(bits))
        names = [name for name, bit in MODES.items() if value & bit]
        if names:
            pause = next(name for name, frames in FRAMES.items() if frames == value & 0xC00)
            text = LINKED[:tail] + "\tLink partner advertised link modes:  %s\n\tLink partner advertised pause frame use: %s\n" % (
                "\n\t      ".join(" ".join(names[i:i + 2]) for i in range(0, len(names), 2)), pause)
            assert abilities(text, "Link partner advertised") == value, hex(value)
    try:
        Host().read("sudo", "true")
        raise AssertionError("a command that does not only read was run")
    except ValueError:
        pass
    import host
    isdir, realpath = host.os.path.isdir, host.os.path.realpath
    host.os.path.isdir, host.os.path.realpath = lambda path: True, lambda path: "/sys/devices/usb1/1-1" + path
    try:
        assert Fake().wrong_adapter() == []
        for change, words in (({"routes": "default via 192.0.2.1 dev eth-fpga"}, "a route"),
                              ({"addr": "3: eth-fpga inet 192.0.2.7/24"}, "an address"),
                              ({"link": "3: eth-fpga: <BROADCAST,MULTICAST> mtu 1500"}, "not up"),
                              ({"ethtool": SILENT}, "does not say")):
            reasons = Fake(**change).wrong_adapter()
            assert any(words in reason for reason in reasons), (change, reasons)
    finally:
        host.os.path.isdir, host.os.path.realpath = isdir, realpath
    print("the texts of ethtool are read right, and 4 wrong adapters are refused")
    print("routes: %d harmless changes pass, %d others are noticed" % routes())
    print("%d lists of processes: a new login is seen, an old one is counted, and nothing of it is printed" % visitors())
    print("%d lists of a Pi with an Acorn: what the site runs is nobody, and a visitor beside it is seen" % acorn_pi())
    times()
    print("--since is in UTC whatever the zone is, and not in the future")
    packed()
    print("the pack has only files that git tracks")


if __name__ == "__main__":
    main()
