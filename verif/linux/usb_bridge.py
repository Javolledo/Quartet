"""Bridge between Linux vhci_hcd (USB/IP) and verif/devices/usb over chip D+/D-."""
import errno
import importlib.util
import os
from pathlib import Path
import queue
import shutil
import struct
import subprocess
import tempfile
import threading
import time

from common import Timebase, delay
from devices.usb import device as dev

import vhci

ROOT = Path(__file__).resolve().parents[2]


def load_example(name, source="head"):
    """Load examples/<name> from committed HEAD (via git show) or working tree."""
    tmp = None
    if source == "work":
        folder = ROOT / "examples" / name
    else:
        tmp = Path(tempfile.mkdtemp(prefix=f"q-{name}-"))
        files = subprocess.check_output(
            ["git", "-c", "safe.directory=*", "-C", str(ROOT), "ls-tree", "-r", "--name-only", "HEAD", f"examples/{name}"],
            text=True,
        ).splitlines()
        for rel in files:
            data = subprocess.check_output(["git", "-c", "safe.directory=*", "-C", str(ROOT), "show", f"HEAD:{rel}"])
            dest = tmp / Path(rel).relative_to(f"examples/{name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        folder = tmp
    mod_path = folder / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"linux_{name}_{source}", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, tmp


class BridgeHost(dev.Host):
    """Host controller built on devices.usb.Host with same-frame EP0 NAK retries."""

    def __init__(self, pair, timebase, ms=1e6, speed="full", reset_ms=None, recovery_ms=2.0):
        super().__init__(pair, timebase, ms=ms, speed=speed)
        self.reset_ms = reset_ms
        self.recovery_ms = recovery_ms
        self.toggles = {}

    async def reset(self):
        if self.reset_ms is None:
            return await super().reset()
        dev.drive(self.pair, dev.SE0)
        await self.time.wait(self.reset_ms * 1e6)
        dev.release(self.pair)
        self.address = self.toggle = self.frame = 0
        self.toggles.clear()
        self.due = dev.now() + 10 * self.sp.bit
        await self.sleep_ms(11)

    async def _ensure_frame(self, margin):
        if self.due is not None and dev.now() + margin >= self.due:
            if self.due < dev.now():
                period = self.ms * min(self.time.scale, 1.0005)
                missed = int((dev.now() - self.due) // period) + 1
                self.due += missed * period
                self.frame = (self.frame + missed) & 0x7ff
            await self.sleep_ms(1)

    async def step_idle(self, wait_ns):
        """Advance simulated time while maintaining SOF/keep-alive schedule."""
        end = dev.now() + wait_ns
        while dev.now() < end:
            if self.due is not None and self.due <= end:
                await self.sleep_ms(1)
            else:
                await delay(max(100, end - dev.now()))

    async def single(self, op, ep, toggle, payload=b"", attempts=4):
        """One USB transaction. Returns bytes on success, None on NAK, raises Stalled."""
        bt = self.sp.bit
        margin = self.transaction_time(op, payload)
        while attempts > 0:
            await self._ensure_frame(margin)
            await self.send(dev.token(op, self.address, ep))
            if op != dev.IN:
                await self.time.wait(2 * bt)
                await self.send(dev.data(toggle, payload))
            ev = await self.read(18)
            if ev is not None:
                await self.time.wait((3 if ev.raw else 19) * bt)
            pid = ev.raw[0] if ev and ev.raw else None
            if pid == dev.STALL:
                raise dev.Stalled("endpoint stalled")
            if pid == dev.NAK:
                self.naks += 1
                if op == dev.SETUP:
                    raise ValueError("SETUP cannot be NAKed")
                return None
            if op != dev.IN and pid == dev.ACK:
                return b""
            if op == dev.IN and pid in dev.DATA:
                await self.send(bytes([dev.ACK]))
                await self.time.wait(2 * bt)
                if pid == dev.DATA[toggle]:
                    return ev.raw[1:-2]
                # Duplicate toggle after lost ACK: resend ACK, retry without burning budget.
                continue
            attempts -= 1
            if attempts:
                self.retries += 1
        raise TimeoutError(f"USB retry budget exhausted on ep={ep} op={op:#x}")

    async def ep0_txn(self, op, toggle, payload=b"", max_naks=1000):
        for _ in range(max_naks):
            res = await self.single(op, 0, toggle, payload)
            if res is not None:
                return res
            await self.step_idle(20 * self.sp.bit)
        raise TimeoutError("EP0 NAK budget exhausted")

    async def ep0_transfer(self, setup, out_data=b""):
        bm_req, b_req, w_val, w_idx, w_len = struct.unpack("<BBHHH", setup)
        reading = bool(bm_req & 0x80) and w_len > 0
        await self.ep0_txn(dev.SETUP, 0, setup)
        result = b""
        toggle = 1
        if reading:
            while len(result) < w_len:
                chunk = await self.ep0_txn(dev.IN, toggle)
                result += chunk
                toggle ^= 1
                if len(chunk) < 8:
                    break
            await self.ep0_txn(dev.OUT, 1, b"")
        elif w_len > 0:
            for off in range(0, w_len, 8):
                await self.ep0_txn(dev.OUT, toggle, out_data[off:off + 8])
                toggle ^= 1
            if await self.ep0_txn(dev.IN, 1) != b"":
                raise ValueError("nonempty status stage")
        else:
            if await self.ep0_txn(dev.IN, 1) != b"":
                raise ValueError("nonempty status stage")

        if (bm_req, b_req) == (0x00, 0x05):
            self.address = w_val & 0x7F
            await self.step_idle(self.recovery_ms * 1e6)
        elif (bm_req, b_req) in ((0x00, 0x09), (0x01, 0x0B)):
            self.toggles.clear()
        elif (bm_req, b_req, w_val) == (0x02, 0x01, 0):
            self.toggles.pop((w_idx & 0x0F, bool(w_idx & 0x80)), None)
        return result


class UsbIpBridge:
    """Concurrent URB scheduler connecting Linux vhci_hcd to BridgeHost."""

    def __init__(self, host, port, ep_max_pkt):
        self.host = host
        self.port = port
        self.ep_max_pkt = ep_max_pkt
        self.ep0 = []
        self.pending_out = []
        self.pending_in = []
        self.stats = {"ep0": 0, "in_urbs": 0, "out_urbs": 0, "in_bytes": 0, "out_bytes": 0, "stalls": 0, "unlinks": 0}
        self.trace = []

    def _drain_incoming(self):
        while True:
            try:
                item = self.port.incoming.get_nowait()
            except queue.Empty:
                return True
            if item is None:
                return False
            if isinstance(item, vhci.Unlink):
                self.stats["unlinks"] += 1
                cancelled = self._cancel(item.target)
                self.port.reply_unlink(item, -errno.ECONNRESET if cancelled else 0)
            elif item.ep == 0:
                self.ep0.append(item)
            elif item.direction == vhci.DIR_OUT:
                self.pending_out.append([item, 0, False])
            else:
                self.pending_in.append([item, bytearray()])

    def _cancel(self, seqnum):
        for lst in (self.ep0,):
            for i, req in enumerate(lst):
                if req.seqnum == seqnum:
                    lst.pop(i)
                    return True
        for lst in (self.pending_out, self.pending_in):
            for i, entry in enumerate(lst):
                if entry[0].seqnum == seqnum:
                    lst.pop(i)
                    return True
        return False

    async def _run_ep0(self, req):
        self.stats["ep0"] += 1
        bm_req, b_req, w_val, w_idx, w_len = struct.unpack("<BBHHH", req.setup)
        try:
            data = await self.host.ep0_transfer(req.setup, req.data)
            self.trace.append(f"EP0 {bm_req:02x}/{b_req:02x} v={w_val:04x} i={w_idx:04x} l={w_len} -> OK({len(data)})")
            if req.direction == vhci.DIR_IN:
                self.port.reply_submit(req, 0, data)
            else:
                self.port.reply_submit(req, 0, actual_length=len(req.data))
            # Linux vhci_hcd intercepts SET_ADDRESS locally right after the first
            # device-descriptor probe; mirror it on D+/D- after replying so it
            # does not consume the next URB's 5 s timeout window.
            if (bm_req, b_req, w_val) == (0x80, 0x06, 0x0100) and self.host.address == 0:
                addr = (self.port.devid & 0x7F) or 2
                await self.host.ep0_transfer(struct.pack("<BBHHH", 0x00, 0x05, addr, 0, 0))
                self.trace.append(f"WIRE SET_ADDRESS({addr}) -> OK")
        except dev.Stalled:
            self.stats["stalls"] += 1
            self.trace.append(f"EP0 {bm_req:02x}/{b_req:02x} v={w_val:04x} i={w_idx:04x} l={w_len} -> STALL")
            self.port.reply_submit(req, -errno.EPIPE, actual_length=0)
        except (TimeoutError, ValueError) as exc:
            self.trace.append(f"EP0 {bm_req:02x}/{b_req:02x} v={w_val:04x} -> ERR({exc})")
            self.port.reply_submit(req, -errno.EPROTO, actual_length=0)

    async def _step_out(self):
        did_work = False
        seen = set()
        i = 0
        while i < len(self.pending_out):
            entry = self.pending_out[i]
            req, off, need_zlp = entry
            if req.ep in seen:
                i += 1
                continue
            seen.add(req.ep)
            max_pkt = self.ep_max_pkt.get((req.ep, False), self.host.sp.max_payload)
            if off < len(req.data):
                chunk = req.data[off:off + max_pkt]
            else:
                chunk = b""
            key = (req.ep, False)
            toggle = self.host.toggles.get(key, 0)
            try:
                res = await self.host.single(dev.OUT, req.ep, toggle, chunk)
            except dev.Stalled:
                self.stats["stalls"] += 1
                self.pending_out.pop(i)
                self.port.reply_submit(req, -errno.EPIPE, actual_length=off)
                did_work = True
                continue
            if res is None:
                i += 1
                continue
            did_work = True
            self.host.toggles[key] = toggle ^ 1
            if off < len(req.data):
                off += len(chunk)
                entry[1] = off
                if off == len(req.data) and (req.flags & vhci.URB_ZERO_PACKET) and len(chunk) == max_pkt:
                    entry[2] = True
                    continue
            else:
                entry[2] = False
            if off >= len(req.data) and not entry[2]:
                self.pending_out.pop(i)
                self.stats["out_urbs"] += 1
                self.stats["out_bytes"] += len(req.data)
                self.port.reply_submit(req, 0, actual_length=len(req.data))
            else:
                i += 1
        return did_work

    async def _step_in(self):
        did_work = False
        seen = set()
        i = 0
        while i < len(self.pending_in):
            entry = self.pending_in[i]
            req, buf = entry
            if req.ep in seen:
                i += 1
                continue
            seen.add(req.ep)
            max_pkt = self.ep_max_pkt.get((req.ep, True), self.host.sp.max_payload)
            key = (req.ep, True)
            toggle = self.host.toggles.get(key, 0)
            try:
                chunk = await self.host.single(dev.IN, req.ep, toggle)
            except dev.Stalled:
                self.stats["stalls"] += 1
                self.pending_in.pop(i)
                self.port.reply_submit(req, -errno.EPIPE, data=bytes(buf), actual_length=len(buf))
                did_work = True
                continue
            if chunk is None:
                i += 1
                continue
            did_work = True
            self.host.toggles[key] = toggle ^ 1
            buf.extend(chunk)
            if len(chunk) < max_pkt or len(buf) >= req.length:
                self.pending_in.pop(i)
                self.stats["in_urbs"] += 1
                self.stats["in_bytes"] += len(buf)
                self.port.reply_submit(req, 0, bytes(buf[:req.length]))
            else:
                i += 1
        return did_work

    async def run(self, stop_event, idle_us=40):
        while not stop_event.is_set():
            if not self._drain_incoming():
                break
            worked = False
            while self.ep0:
                await self._run_ep0(self.ep0.pop(0))
                worked = True
                if not self._drain_incoming():
                    return
            if await self._step_out():
                worked = True
            if await self._step_in():
                worked = True
            if not worked:
                await self.host.step_idle(idle_us * 1000)


def find_tty_acm(timeout=120.0):
    """Wait for Linux cdc_acm to register ttyACM* and return its /dev path."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for entry in sorted(Path("/sys/class/tty").glob("ttyACM*")):
            return vhci.ensure_char_node(entry / "dev", Path("/dev") / entry.name)
        time.sleep(0.05)
    raise TimeoutError("Linux cdc_acm did not create ttyACM*")


def find_hid_event(vendor="1209", product="0001", timeout=120.0):
    """Wait for Linux usbhid to create /dev/input/event* for vendor:product."""
    deadline = time.monotonic() + timeout
    v_hex = vendor.lower().zfill(4)
    p_hex = product.lower().zfill(4)
    while time.monotonic() < deadline:
        for ev in sorted(Path("/sys/class/input").glob("event*")):
            dev_dir = ev / "device"
            vid = (dev_dir / "id/vendor").read_text().strip().lower() if (dev_dir / "id/vendor").exists() else ""
            pid = (dev_dir / "id/product").read_text().strip().lower() if (dev_dir / "id/product").exists() else ""
            if vid == v_hex and pid == p_hex:
                return vhci.ensure_char_node(ev / "dev", Path("/dev/input") / ev.name)
        time.sleep(0.05)
    raise TimeoutError(f"Linux usbhid did not create /dev/input/event* for {vendor}:{product}")
