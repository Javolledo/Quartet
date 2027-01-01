"""What the tests see of the Raspberry Pi, and it is only reading: no command here changes anything on it, and none has sudo.

The adapter whose cable goes to the Arty is another one than the port through which the Pi has its files. `ethtool NAME`
without options shows what its driver read from its own PHY: what it advertises and what its partner does. That is the
witness of the tests: nothing of ours is between the cable and that text."""
import glob
import os
import re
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


class Host:
    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def __init__(self, adapter=ADAPTER):
        self.adapter = adapter
        os.environ["PATH"] += ":/usr/sbin:/sbin"

    def read(self, *argv):
        if argv[0] not in READS:
            raise ValueError("%s is not one of the commands that only read" % argv[0])
        return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                              timeout=20, check=False).stdout

    def ethtool(self):
        """All that the driver says. "Link detected" has to be in it."""
        text = self.read("ethtool", self.adapter)
        if "Link detected:" not in text:
            raise RuntimeError("ethtool says nothing of %s: %s" % (self.adapter, text.strip()[-200:]))
        return text

    def carrier_changes(self):
        with open("/sys/class/net/%s/carrier_changes" % self.adapter) as handle:
            return int(handle.read())

    def network(self):
        """What must not move during the run: the routes, and where the root file system comes from."""
        routes = sorted(line for line in self.read("ip", "-4", "route").splitlines() if "169.254." not in line)
        with open("/proc/mounts") as handle:
            files = [line.split()[0] for line in handle if line.split()[2].startswith("nfs")]
        return routes, files

    def wrong_adapter(self):
        """Reasons why this adapter could be the one that the Pi needs, or cannot be a witness. None of them may be there."""
        found = []
        base = "/sys/class/net/" + self.adapter
        if not os.path.isdir(base):
            return ["there is no %s" % self.adapter]
        routes, files = self.network()
        servers = {name.split(":")[0] for name in files if ":" in name}
        ways = routes + [self.read("ip", "-4", "route", "get", server) for server in servers]
        if any("dev %s" % self.adapter in way for way in ways):
            found.append("a route goes through it")
        if not files or not routes:
            found.append("no file system of the network or no route was seen: this check proves nothing")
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
