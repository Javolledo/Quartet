"""host.py without a board: the texts of ethtool, and when an adapter is refused. The first text is what ethtool 6 says of a port of
a Pi with a link; the others are made from it.

    .venv/bin/python -B fpga/arty/pi/test_host.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from host import ABILITIES, FRAMES, MODES, Host, abilities  # noqa: E402 - the path above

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
        return [self.table["routes"]], ["192.0.2.1:/root"]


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


if __name__ == "__main__":
    main()
