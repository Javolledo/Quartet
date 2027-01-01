"""Minimal Linux USB/IP VHCI attachment and wire codec (no external usbipd)."""
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import queue
import socket
import struct
import threading

VHCI = Path("/sys/devices/platform/vhci_hcd.0")

CMD_SUBMIT, CMD_UNLINK, RET_SUBMIT, RET_UNLINK = 1, 2, 3, 4
DIR_OUT, DIR_IN = 0, 1
SPEED_LOW, SPEED_FULL = 1, 2
URB_SHORT_NOT_OK = 0x0001
URB_ZERO_PACKET = 0x0040

BASE = struct.Struct(">IIIII")
SUBMIT_IN = struct.Struct(">Iiiii8s")
SUBMIT_OUT = struct.Struct(">iiiii8s")
UNLINK_IN = struct.Struct(">I24s")
UNLINK_OUT = struct.Struct(">i24s")


@dataclass
class Submit:
    seqnum: int
    devid: int
    direction: int
    ep: int
    flags: int
    length: int
    interval: int
    setup: bytes
    data: bytes


@dataclass
class Unlink:
    seqnum: int
    target: int


def _recv_exact(sock, count):
    chunks = []
    left = count
    while left:
        part = sock.recv(left)
        if not part:
            return None
        chunks.append(part)
        left -= len(part)
    return b"".join(chunks)


def free_port():
    """Return the first free high/full/low-speed VHCI root-hub port."""
    for line in (VHCI / "status").read_text().splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "hs" and parts[2] == "004":
            return int(parts[1])
    raise RuntimeError("no free hs port in vhci_hcd.0/status")


class VhciPort:
    """Attach one virtual USB device to Linux vhci_hcd over a local TCP socket."""

    def __init__(self, speed, devid=(1 << 16) | 2):
        self.speed = speed
        self.devid = devid
        self.port = free_port()
        self.incoming = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False
        self.attached = False

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        tcp_port = listener.getsockname()[1]

        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        client.connect(("127.0.0.1", tcp_port))
        self.sock, _ = listener.accept()
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        listener.close()

        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

        try:
            (VHCI / "attach").write_text(f"{self.port} {client.fileno()} {self.devid} {self.speed}\n")
            self.attached = True
        finally:
            client.close()

    def _read_loop(self):
        try:
            while not self._closed:
                hdr = _recv_exact(self.sock, 48)
                if hdr is None:
                    break
                cmd, seqnum, devid, direction, ep = BASE.unpack_from(hdr, 0)
                if cmd == CMD_SUBMIT:
                    flags, length, _start, _npack, interval, setup = SUBMIT_IN.unpack_from(hdr, 20)
                    data = b""
                    if direction == DIR_OUT and length > 0:
                        data = _recv_exact(self.sock, length)
                        if data is None:
                            break
                    self.incoming.put(Submit(seqnum, devid, direction, ep, flags, length, interval, setup, data))
                elif cmd == CMD_UNLINK:
                    target, _ = UNLINK_IN.unpack_from(hdr, 20)
                    self.incoming.put(Unlink(seqnum, target))
        except OSError:
            pass
        finally:
            self.incoming.put(None)

    def reply_submit(self, req, status=0, data=b"", actual_length=None):
        if self._closed:
            return
        if actual_length is None:
            actual_length = len(data) if req.direction == DIR_IN else req.length
        if status == 0 and req.direction == DIR_IN and (req.flags & URB_SHORT_NOT_OK) and actual_length < req.length:
            status = -errno.EREMOTEIO
        pkt = BASE.pack(RET_SUBMIT, req.seqnum, 0, 0, 0) + SUBMIT_OUT.pack(status, actual_length, 0, 0, 0, bytes(8))
        if req.direction == DIR_IN and actual_length > 0:
            pkt += data[:actual_length]
        with self._lock:
            if not self._closed:
                self.sock.sendall(pkt)

    def reply_unlink(self, req, status=-errno.ECONNRESET):
        if self._closed:
            return
        pkt = BASE.pack(RET_UNLINK, req.seqnum, 0, 0, 0) + UNLINK_OUT.pack(status, bytes(24))
        with self._lock:
            if not self._closed:
                self.sock.sendall(pkt)

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.attached:
            try:
                (VHCI / "detach").write_text(f"{self.port}\n")
            except OSError:
                pass
            self.attached = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def ensure_char_node(sys_dev_path, dev_path):
    """Ensure a character device node exists in /dev from sysfs major:minor."""
    target = Path(dev_path)
    if target.exists():
        return target
    major, minor = map(int, Path(sys_dev_path).read_text().strip().split(":"))
    target.parent.mkdir(parents=True, exist_ok=True)
    os.mknod(target, 0o600 | 0o020000, os.makedev(major, minor))
    return target
