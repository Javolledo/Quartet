"""What the tests see of the Raspberry Pi, and it is only reading: no command here changes anything on it, and none has sudo.

The adapter whose cable goes to the Arty is another one than the port through which the Pi has its files. `ethtool NAME`
without options shows what its driver read from its own PHY: what it advertises and what its partner does. That is the
witness of the tests: nothing of ours is between the cable and that text."""
import glob
import os
import re
import signal
import subprocess
import time

ADAPTER = "eth-fpga"                            # the name that the site gives it
READS = {"ethtool", "ip", "who", "tmux", "ps", "findmnt"}
# Bits of registers 4 and 5: IEEE 802.3, and mii_adv_to_ethtool_adv_t() of Linux
MODES = {"10baseT/Half": 1 << 5, "10baseT/Full": 1 << 6, "100baseT/Half": 1 << 7, "100baseT/Full": 1 << 8}
PAUSE, ASYM = 1 << 10, 1 << 11
FRAMES = {"No": 0, "Symmetric": PAUSE, "Symmetric Receive-only": PAUSE | ASYM, "Transmit-only": ASYM}
ABILITIES = sum(MODES.values()) | PAUSE | ASYM


def abilities(text, whose):
    """The six bits that ethtool says of `whose`: "Advertised" or "Link partner advertised". None if it says nothing."""
    found = re.search(r"^\s*%s link modes:((?:\s+\d+base\S+)+|.*)$" % whose, text, re.M)
    pause = re.search(r"^\s*%s pause frame use: (.+?)\s*$" % whose, text, re.M)
    if not found or "Not reported" in found[1] or not pause or pause[1] not in FRAMES:
        return None
    return sum(MODES.get(word, 0) for word in found[1].split()) | FRAMES[pause[1]]


def bounded(argv, timeout, leave=5):
    """(exit status, text) of a program, in `timeout` + `leave` seconds at most: it is ended if it takes longer, and left alone
    if it does not end even so."""
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    try:
        text, _ = child.communicate(timeout=timeout)
    except BaseException:
        child.kill()
        try:
            child.communicate(timeout=leave)
        except subprocess.TimeoutExpired:
            pass
        raise
    return child.returncode, text


def way(text):
    """A line of `ip route` without what changes by itself."""
    return " ".join(re.sub(r"\b(uid|expires|cache)\b( \S+)?", "", text.strip().split("\n")[0]).split())


class Host:
    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)
    alarm = staticmethod(signal.alarm)              # seconds until run.py stops a step, 0 for never

    def __init__(self, adapter=ADAPTER):
        self.adapter = adapter
        os.environ["PATH"] += ":/usr/sbin:/sbin"

    def read(self, *argv):
        if argv[0] not in READS:
            raise ValueError("%s is not one of the commands that only read" % argv[0])
        return bounded(argv, 10)[1]

    def ethtool(self):
        """All that the driver says. "Link detected" has to be in it."""
        text = self.read("ethtool", self.adapter)
        if "Link detected:" not in text:
            raise RuntimeError("ethtool says nothing of %s: %s" % (self.adapter, text.strip()[-200:]))
        return text

    def carrier(self):
        """(how many times the link came up, how many times it went up or down) since the Pi started."""
        return tuple(int(self.text("/sys/class/net/%s/%s" % (self.adapter, name))) for name in ("carrier_up_count", "carrier_changes"))

    def text(self, path):
        with open(path) as handle:
            return handle.read()

    def serial_ports(self):
        return [name for name in ("/dev/ttyUSB0", "/dev/ttyUSB1") if os.path.exists(name)]

    def network(self):
        """What must not move during the run: the default routes, the way to the computer with the files of the Pi, and where its file
        systems come from. Other routes may come with a link and change nothing for it."""
        files = sorted({line.split()[0] for line in self.text("/proc/mounts").splitlines() if line.split()[2].startswith("nfs")})
        servers = sorted({name.split(":")[0] for name in files if ":" in name})
        ways = [way(self.read("ip", "-4", "route", "get", server)) for server in servers]
        return sorted(map(way, self.read("ip", "-4", "route", "show", "default").splitlines())), ways, files

    def wrong_adapter(self):
        """Reasons why this adapter could be the one that the Pi needs, or cannot be a witness. None of them may be there."""
        found = []
        base = "/sys/class/net/" + self.adapter
        if not os.path.isdir(base):
            return ["there is no %s" % self.adapter]
        routes, ways, files = self.network()
        if any("dev %s" % self.adapter in line for line in routes + ways):
            found.append("a route goes through it")
        if not files or not routes or not ways or not all(" dev " in line for line in routes + ways):
            found.append("no file system of the network or no way to it was seen: this check proves nothing")
        address = self.read("ip", "-o", "-4", "addr", "show", "dev", self.adapter)
        if re.search(r"inet (?!169\.254\.)", address):
            found.append("it has an address")
        if glob.glob(base + "/master") or glob.glob(base + "/upper_*"):
            found.append("it is part of another interface")
        if "/usb" not in os.path.realpath(base + "/device"):
            found.append("it is not on USB")
        if "UP" not in re.findall(r"<(.*?)>", self.read("ip", "-o", "link", "show", "dev", self.adapter))[0].split(","):
            found.append("it is not up, and we do not change that")
        if abilities(self.ethtool(), "Advertised") is None:
            found.append("its driver does not say what it advertises")
        return found
