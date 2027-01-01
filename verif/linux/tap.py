"""Linux TAP interface helper (IFF_TAP | IFF_NO_PI) with background frame reader."""
import fcntl
import os
import queue
import struct
import subprocess
import threading

TUNSETIFF = 0x400454CA
IFF_TAP = 0x0002
IFF_NO_PI = 0x1000
MAC = "02:00:00:00:00:02"


class TapInterface:
    """Open a Linux TAP device, assign an IPv4 address, and queue Ethernet frames."""

    def __init__(self, name="qeth0", cidr="10.77.0.2/24", retrans_ms=None, mtu=None):
        self.name = name
        self.fd = os.open("/dev/net/tun", os.O_RDWR)
        ifr = struct.pack("16sH22s", name.encode(), IFF_TAP | IFF_NO_PI, bytes(22))
        res = fcntl.ioctl(self.fd, TUNSETIFF, ifr)
        self.name = res[:16].split(b"\0", 1)[0].decode()
        self.incoming = queue.Queue()
        self._closed = False

        v6 = f"/proc/sys/net/ipv6/conf/{self.name}/disable_ipv6"
        if os.path.exists(v6):
            with open(v6, "w") as f:
                f.write("1\n")
        if retrans_ms is not None:
            rt = f"/proc/sys/net/ipv4/neigh/{self.name}/retrans_time_ms"
            if os.path.exists(rt):
                with open(rt, "w") as f:
                    f.write(f"{retrans_ms}\n")
        # An address of its own. To an interface with a random one systemd gives another a moment later, and the answers get lost.
        subprocess.run(["ip", "link", "set", "dev", self.name, "address", MAC], check=True)
        subprocess.run(["ip", "addr", "add", cidr, "dev", self.name], check=True)
        subprocess.run(["ip", "link", "set", "dev", self.name, *(("mtu", str(mtu)) if mtu else ()), "up"], check=True)

        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        try:
            while not self._closed:
                frame = os.read(self.fd, 2048)
                if not frame:
                    break
                self.incoming.put(frame)
        except OSError:
            pass

    def write(self, frame):
        """Inject one raw Ethernet frame (without FCS) into the Linux network stack."""
        if not self._closed:
            os.write(self.fd, frame)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            os.close(self.fd)
        except OSError:
            pass
