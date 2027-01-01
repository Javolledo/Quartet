"""Real Linux kernel integration tests for Quartet USB (vhci_hcd) and Ethernet (tap)."""
import os
from pathlib import Path
import random
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import termios
import threading
import time

import cocotb
from common import Timebase, delay
from bench import Chip
from devices.eth10 import device as eth_dev
from devices.usb import device as usb_dev
from quartet import isa
from quartet.asm import assemble_file
from quartet.board import Board

import eth_bridge
import tap
import usb_bridge
import vhci

ROOT = Path(__file__).resolve().parents[2]
RTL = os.environ.get("CHIP", "model") != "model"
BAD = bool(int(os.environ.get("BAD", "0")))
LONG = bool(int(os.environ.get("LINUX_LONG", "0")))
PINGS, MESSAGES, SERIAL_BYTES = (int(n) for n in os.environ.get("LINUX_COUNTS", "300,300,65536").split(","))      # of the long runs
USB_SOURCE = os.environ.get("USB_SOURCE", "head")
SEED = int(os.environ.get("LINUX_SEED", "42"))

# Linux input-event-codes.h (EV_KEY = 1)
LINUX_KEYS = {
    "a": 30, "b": 48, "h": 35, "i": 23, "x": 45,
    "2": 3, "4": 5, " ": 57, "\n": 28,
}


def dmesg_tail():
    """Return recent kernel log lines (best-effort)."""
    res = subprocess.run(["dmesg"], capture_output=True, text=True, check=False)
    return res.stdout.splitlines() if res.returncode == 0 else []


def new_dmesg(before):
    after = dmesg_tail()
    return after[len(before):] if len(after) >= len(before) else after[-20:]


def _open_raw_tty(path):
    fd = os.open(str(path), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    # Raw 115200 8N1 without echo or CR/LF translation.
    attrs[0] &= ~(termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP
                  | termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IXON)
    attrs[1] &= ~termios.OPOST
    attrs[2] = (attrs[2] & ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)) | termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd


def _tty_exchange(fd, payload, timeout=15.0, size=lambda: 1 << 20):
    sent = 0
    got = bytearray()
    deadline = time.monotonic() + timeout
    while sent < len(payload) or len(got) < len(payload):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"ttyACM timeout: sent {sent}/{len(payload)}, got {len(got)}/{len(payload)}")
        wlist = [fd] if sent < len(payload) else []
        r, w, _ = select.select([fd], wlist, [], min(0.1, left))
        if w:
            n = os.write(fd, payload[sent:sent + size()])
            sent += n
        if r:
            chunk = os.read(fd, max(64, len(payload) - len(got)))
            if chunk:
                got.extend(chunk)
    return bytes(got)


@cocotb.test()
async def usb_full_cdc(dut):
    """Linux cdc_acm + /dev/ttyACM0 over vhci_hcd and D+/D- against examples/usb_full."""
    usb_mod, tmp = usb_bridge.load_example("usb_full", USB_SOURCE)
    before_dmesg = dmesg_tail()
    rng = random.Random(SEED)
    payloads = [b"hello rtl 12345\n"] if RTL else [b"hello linux\n", bytes(range(64)), rng.randbytes(200)]
    if LONG:
        payloads = [rng.randbytes(SERIAL_BYTES // 2) for _ in range(2)]
    print(f"LINUX_CASE usb_full source={USB_SOURCE} chip={'rtl' if RTL else 'model'} seed={SEED} bad={int(BAD)}", flush=True)

    board = Board()
    device = usb_mod.add(board, threads=(0, 1, 2), pins=("uio0", "uio1"))
    try:
        chip = Chip(dut, {"uio0": 0, "uio1": 1}, hz=60_000_000)
        chip.pull("uio0", 1)
        chip.pull("uio1", 0)
        async with chip:
            await chip.host(board.plan().apply)
            pair = [chip.wire("uio0", 0), chip.wire("uio1", 0)]
            obs = [chip.wire("uio0"), chip.wire("uio1")]
            frame_ms = 300_000 if RTL else 1_000_000
            host = usb_bridge.BridgeHost(
                pair, Timebase(0, 0, seed=1), ms=frame_ms, speed="full",
                reset_ms=0.01 if RTL else 51, recovery_ms=0.05 if RTL else 2.0,
            )
            checker = usb_dev.Checker(obs, chip.report, ms=frame_ms, speed="full", reset_ms=0.02 if RTL else 50)
            checking = chip.spawn(checker.run())
            await delay(20_000)
            await host.reset()

            serial = usb_mod.Serial(None, device)
            stop = threading.Event()
            worker_err = []
            worker_info = {}
            tty_ready = threading.Event()

            def linux_worker():
                fd = None
                try:
                    tty = usb_bridge.find_tty_acm(timeout=120.0)
                    worker_info["tty"] = str(tty)
                    fd = _open_raw_tty(tty)
                    tty_ready.set()
                    total = 0
                    for idx, data in enumerate(payloads):
                        if LONG and idx:            # a program that closes the port, and another one that opens it
                            os.close(fd)
                            fd = _open_raw_tty(tty)
                        start = usb_dev.now()
                        echoed = _tty_exchange(fd, data, timeout=1500.0 if LONG else 25.0, size=lambda: rng.randint(1, 3000))
                        if echoed != data:
                            at = next((i for i, (a, b) in enumerate(zip(echoed, data)) if a != b), min(len(echoed), len(data)))
                            raise AssertionError(f"payload {idx} mismatch from byte {at} on: {echoed[at:at + 16]!r} != {data[at:at + 16]!r}")
                        total += len(data)
                        worker_info.setdefault("kB/s each way", []).append(round(len(data) * 1e6 / (usb_dev.now() - start)))
                    worker_info["bytes"] = total
                except BaseException as exc:
                    worker_err.append(exc)
                finally:
                    if fd is not None:
                        os.close(fd)
                    stop.set()

            async def chip_host_echo():
                def poll_once(link):
                    serial.link = link
                    if not serial.ready():
                        return None
                    return serial.read_packet()

                def write_back(link, pkt):
                    serial.link = link
                    serial.write(pkt)

                corrupted = False
                while not stop.is_set() and not tty_ready.is_set():
                    await delay(200_000)
                while not stop.is_set():
                    pkt = await chip.host(poll_once)
                    if pkt:
                        if BAD and not corrupted:
                            pkt = bytes([pkt[0] ^ 1]) + pkt[1:]
                            corrupted = True
                        await chip.host(write_back, pkt)
                    else:
                        await delay(40_000)

            t0_wall = time.monotonic()
            t0_sim = usb_dev.now()
            port = vhci.VhciPort(vhci.SPEED_FULL, devid=(1 << 16) | 2)
            bridge = usb_bridge.UsbIpBridge(host, port, ep_max_pkt={(1, True): 64, (1, False): 64, (2, True): 8})
            thread = threading.Thread(target=linux_worker, daemon=True)
            thread.start()
            host_task = chip.spawn(chip_host_echo())
            try:
                await bridge.run(stop, idle_us=25 if RTL else 40)
            finally:
                stop.set()
                thread.join(timeout=5.0)
                host_task.cancel()
                port.close()
                # From here on nobody sends the start of a frame, and the last reads of the host can take longer than one.
                checking.cancel()
                checker.timer.cancel()

            wall_s = time.monotonic() - t0_wall
            sim_ms = (usb_dev.now() - t0_sim) / 1e6
            lines = await chip.host(lambda l: (setattr(serial, "link", l), serial.lines())[1])
            coding = await chip.host(lambda l: (setattr(serial, "link", l), serial.coding())[1])
            errs = await chip.host(lambda l: (setattr(serial, "link", l), serial.errors())[1])
            slowdown = (wall_s * 1000.0 / sim_ms) if sim_ms > 0 else 0.0
            print(f"RESULT usb_full wall={wall_s:.2f}s sim={sim_ms:.2f}ms slowdown={slowdown:.0f}x "
                  f"stats={bridge.stats} lines={lines} coding={coding} errs={errs} info={worker_info}", flush=True)
            for ln in new_dmesg(before_dmesg):
                print(f"DMESG: {ln}", flush=True)
            for tr in bridge.trace[:20]:
                print(f"TRACE: {tr}", flush=True)

            if worker_err:
                raise worker_err[0]
            assert errs["bad packets"] == 0 and errs["threads"] == 0 and errs["line units"] == 0, errs
            chip.report.clean()
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


@cocotb.test()
async def usb_keyboard(dut):
    """Linux usbhid + /dev/input/event* over vhci_hcd and D+/D- against examples/usb."""
    usb_mod, tmp = usb_bridge.load_example("usb", USB_SOURCE)
    before_dmesg = dmesg_tail()
    text = "a" if RTL else "hi 42\n"
    expected_codes = [LINUX_KEYS[ch] for ch in text]
    print(f"LINUX_CASE usb_keyboard source={USB_SOURCE} chip={'rtl' if RTL else 'model'} bad={int(BAD)}", flush=True)

    board = Board()
    device = usb_mod.add(board, threads=(0,), pins=("uio0", "uio1"))
    try:
        chip = Chip(dut, {"uio0": 0, "uio1": 1}, hz=60_000_000)
        chip.pull("uio0", 0)
        chip.pull("uio1", 1)
        async with chip:
            await chip.host(board.plan().apply)
            pair = [chip.wire("uio0", 0), chip.wire("uio1", 0)]
            obs = [chip.wire("uio0"), chip.wire("uio1")]
            frame_ms = 1_000_000
            host = usb_bridge.BridgeHost(
                pair, Timebase(0, 0, seed=2), ms=frame_ms, speed="low",
                reset_ms=0.01 if RTL else 51, recovery_ms=0.05 if RTL else 2.0,
            )
            checker = usb_dev.Checker(obs, chip.report, ms=frame_ms, speed="low", reset_ms=0.009 if RTL else 50)
            checking = chip.spawn(checker.run())
            await delay(20_000)
            await host.reset()

            kbd = usb_mod.Keyboard(None, device)
            stop = threading.Event()
            evdev_open = threading.Event()
            worker_err = []
            worker_info = {}

            def linux_worker():
                fd = None
                try:
                    ev_path = usb_bridge.find_hid_event("1209", "0001", timeout=120.0)
                    worker_info["evdev"] = str(ev_path)
                    fd = os.open(str(ev_path), os.O_RDONLY | os.O_NONBLOCK)
                    evdev_open.set()
                    ev_struct = struct.Struct("llHHi")
                    pressed, released = [], []
                    deadline = time.monotonic() + 25.0
                    while len(released) < len(expected_codes):
                        left = deadline - time.monotonic()
                        if left <= 0:
                            raise TimeoutError(f"evdev timeout: pressed={pressed} released={released}")
                        r, _, _ = select.select([fd], [], [], min(0.1, left))
                        if not r:
                            continue
                        raw = os.read(fd, ev_struct.size * 32)
                        for off in range(0, len(raw) - ev_struct.size + 1, ev_struct.size):
                            _sec, _usec, typ, code, val = ev_struct.unpack_from(raw, off)
                            if typ == 1 and val == 1:
                                pressed.append(code)
                            elif typ == 1 and val == 0:
                                released.append(code)
                    worker_info["pressed"] = pressed
                    worker_info["released"] = released
                    if pressed != expected_codes or released != expected_codes:
                        raise AssertionError(f"keys mismatch: pressed={pressed} released={released} != {expected_codes}")
                except BaseException as exc:
                    worker_err.append(exc)
                finally:
                    if fd is not None:
                        os.close(fd)
                    stop.set()

            async def chip_host_type():
                def is_ready(link):
                    kbd.link = link
                    return kbd.ready()

                def queue_report(link, report):
                    kbd.link = link
                    present = kbd._read("REPORT")
                    first, second = device.reports
                    nxt = second if present == first else first
                    addr = isa.data_address(device.thread, nxt & 0xFF)
                    link.write(device.cluster, addr, struct.unpack("<4H", report))
                    link.write(device.cluster, kbd._word("REPORT"), nxt)
                    return nxt

                def is_taken(link, target):
                    kbd.link = link
                    return kbd._read("TAKEN") == target

                while not stop.is_set() and not evdev_open.is_set():
                    await delay(200_000)
                while not stop.is_set() and not await chip.host(is_ready):
                    await delay(50_000)
                if stop.is_set():
                    return
                to_type = ("b" if RTL else "xi 42\n") if BAD else text
                for ch in to_type:
                    mod, key = kbd.KEYS[ch]
                    for rep in (bytes((mod, 0, key, 0, 0, 0, 0, 0)), bytes(8)):
                        target = await chip.host(queue_report, rep)
                        while not stop.is_set() and not await chip.host(is_taken, target):
                            await delay(50_000)

            t0_wall = time.monotonic()
            t0_sim = usb_dev.now()
            port = vhci.VhciPort(vhci.SPEED_LOW, devid=(1 << 16) | 3)
            bridge = usb_bridge.UsbIpBridge(host, port, ep_max_pkt={(1, True): 8})
            thread = threading.Thread(target=linux_worker, daemon=True)
            thread.start()
            host_task = chip.spawn(chip_host_type())
            try:
                await bridge.run(stop, idle_us=50)
            finally:
                stop.set()
                thread.join(timeout=5.0)
                host_task.cancel()
                port.close()
                # From here on nobody sends the start of a frame, and the last reads of the host can take longer than one.
                checking.cancel()
                checker.timer.cancel()

            wall_s = time.monotonic() - t0_wall
            sim_ms = (usb_dev.now() - t0_sim) / 1e6
            errs = await chip.host(lambda l: (setattr(kbd, "link", l), kbd.errors())[1])
            slowdown = (wall_s * 1000.0 / sim_ms) if sim_ms > 0 else 0.0
            print(f"RESULT usb_keyboard wall={wall_s:.2f}s sim={sim_ms:.2f}ms slowdown={slowdown:.0f}x "
                  f"stats={bridge.stats} errs={errs} info={worker_info}", flush=True)
            for ln in new_dmesg(before_dmesg):
                print(f"DMESG: {ln}", flush=True)
            for tr in bridge.trace[:20]:
                print(f"TRACE: {tr}", flush=True)

            if worker_err:
                raise worker_err[0]
            assert errs["bad packets"] == 0 and errs["thread"] == 0 and errs["line unit"] == 0, errs
            chip.report.clean()
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def _many_pings(longest):
    """Ten sizes, one ping after the other. `ping` itself sends by the clock on the wall, which runs far ahead of a simulation."""
    rng, back = random.Random(SEED), 0
    with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP) as sock:
        sock.connect(("10.77.0.1", 0))
        sock.settimeout(60)
        for size in [0, longest] + [rng.randint(1, longest) for _ in range(8)]:
            for _ in range(PINGS // 10):
                back += 1
                rest = struct.pack("!HH", 0x5150, back) + rng.randbytes(size)
                sock.send(b"\x08\x00" + eth_dev.checksum(b"\x08\x00\x00\x00" + rest) + rest)
                answer = sock.recv(2048)[20:]           # behind the header of IP. A lost one ends here
                if answer != bytes(2) + eth_dev.checksum(bytes(4) + rest) + rest:
                    raise AssertionError(f"ping {back} of {size} bytes: {answer.hex()}")
    return f"{back} of {PINGS} pings, 0 to {longest} bytes"


def _many_messages(longest):
    """UDP to the echo port, two on the way: as many as the chip has buffers."""
    rng, waiting, back = random.Random(SEED), set(), 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("10.77.0.1", 7))
        sock.settimeout(60)
        for n in range(MESSAGES):
            message = struct.pack(">H", n) + rng.randbytes(rng.randint(0, longest - 2))
            sock.send(message)
            waiting.add(message)
            while len(waiting) == 2 or waiting and n == MESSAGES - 1:
                waiting.remove(sock.recv(2048))         # KeyError: one that is not equal, or comes twice
                back += 1
    return f"{back} of {MESSAGES} messages, 2 to {longest} bytes"


@cocotb.test()
async def eth10_linux(dut):
    """Linux TAP + arping/ping over 10BASE-T Manchester wires against examples/eth10."""
    sys.path.insert(0, str(ROOT / "examples/eth10"))
    import eth10

    print(f"LINUX_CASE eth10 chip={'rtl' if RTL else 'model'} bad={int(BAD)}", flush=True)
    pins = {"ui3": 0, "ui4": 1, "uio0": 2, "uio1": 3}
    board = Board()
    biggest = dict(pages=3, longest_send=600, longest_receive=600) if LONG else {}      # two buffers of 600 fill the cluster
    port = eth10.add(board, threads=(0,), **biggest)
    net = eth10.Ethernet(None, port)

    chip = Chip(dut, pins, hz=eth10.HZ)
    for name in pins:
        chip.pull(name, 0)
    async with chip:
        wires = [
            tuple(chip.wire(p, 0) for p in ("ui3", "ui4")),
            tuple(chip.wire(p) for p in ("uio0", "uio1")),
        ]
        station = eth_dev.Endpoint(wires[0], wires[1], Timebase(0, 0, seed=3),
                                   bytes.fromhex("020000000002"), bytes((10, 77, 0, 2)))
        checker = eth_dev.Checker(wires, chip.report)
        await chip.load(board, {0: assemble_file(eth10.HERE / "eth10.s")})
        chip.spawn(checker.run())
        chip.spawn(station.link(interval=16))
        await delay(20_000)

        iface = tap.TapInterface(name="qeth0", cidr=eth_bridge.LINUX_CIDR, retrans_ms=60_000,
                                 mtu=port.longest - 18 if LONG else None)
        bridge = eth_bridge.EthTapBridge(station, iface, bad_fcs=BAD)
        stop = threading.Event()
        worker_err = []
        outputs = {}
        host_stats = {"arp": 0, "icmp": 0, "udp": 0}

        def run(command):
            """Like subprocess.run, and it ends when the test does."""
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                while process.poll() is None:
                    if stop.wait(0.05):
                        process.terminate()
                return subprocess.CompletedProcess(command, process.returncode, *process.communicate())

        def linux_worker():
            try:
                # A slow computer simulates an answer in many seconds of the clock on the wall, so each limit here is two minutes.
                # -f ends with the first answer. With a count, arping ends one second after the last question.
                outputs["arping"] = ""
                for _ in range(1 if RTL or BAD else 2):
                    arp_res = run(["arping", "-f", "-I", iface.name, "-i", "60", "-w", "120", "10.77.0.1"])
                    outputs["arping"] += arp_res.stdout.strip() + "\n"
                    if arp_res.returncode != 0 or "02:00:00:00:00:01" not in arp_res.stdout.lower():
                        raise AssertionError(f"arping failed ({arp_res.returncode}): {arp_res.stdout} {arp_res.stderr}")

                if LONG:
                    outputs["ping"] = _many_pings(port.longest - 46)
                    # The chip has two buffers, and here two messages are on the way. A question of ARP would be a third frame.
                    subprocess.run(["ip", "neigh", "replace", "10.77.0.1", "lladdr", "02:00:00:00:00:01", "dev", iface.name,
                                    "nud", "permanent"], check=True)
                    time.sleep(2)           # for a question that is already out
                    outputs["udp"] = _many_messages(port.longest - 46)
                    return
                if RTL:
                    while not iface.incoming.empty():
                        time.sleep(0.1)
                # One after the other: with a count, `ping` sends the next one by the clock on the wall, before the answer.
                outputs["ping"] = ""
                for size in ("16",) if RTL else ("56", "56", "56"):
                    ping_res = run(["ping", "-c", "1", "-s", size, "-W", "120", "10.77.0.1"])
                    outputs["ping"] += ping_res.stdout.strip() + "\n"
                    if ping_res.returncode != 0 or " 0% packet loss" not in ping_res.stdout:
                        raise AssertionError(f"ping failed ({ping_res.returncode}): {ping_res.stdout} {ping_res.stderr}")
            except BaseException as exc:
                worker_err.append(exc)
            finally:
                stop.set()

        async def chip_host_responder():
            def step_host(link):
                net.link = link
                if BAD and net.status().damaged:        # the chip noticed the planted error: no need to wait for Linux
                    stop.set()
                    return False
                if not net.ready():
                    return False
                frame = net.receive()
                if frame is None:
                    return False
                kind, reply = eth_bridge.host_answer(frame)
                if reply is not None:
                    net.send(reply)
                    host_stats[kind] += 1
                return True

            while not stop.is_set():
                if not await chip.host(step_host):
                    await delay(30_000)

        t0_wall = time.monotonic()
        t0_sim = eth_dev.now()
        tx_task = chip.spawn(bridge.tx_loop(stop))
        rx_task = chip.spawn(bridge.rx_loop(stop))
        host_task = chip.spawn(chip_host_responder())
        thread = threading.Thread(target=linux_worker, daemon=True)
        thread.start()
        try:
            while not stop.is_set():
                await delay(100_000)
        finally:
            stop.set()
            thread.join(timeout=5.0)
            for task in (tx_task, rx_task, host_task):
                task.cancel()
            iface.close()

        wall_s = time.monotonic() - t0_wall
        sim_ms = (eth_dev.now() - t0_sim) / 1e6
        status = await chip.host(lambda l: (setattr(net, "link", l), net.status())[1])
        err, err2 = await chip.read(0, isa.sys_address("ERR")), await chip.read(0, isa.sys_address("ERR2"))
        slowdown = (wall_s * 1000.0 / sim_ms) if sim_ms > 0 else 0.0
        print(f"RESULT eth10 wall={wall_s:.2f}s sim={sim_ms:.2f}ms slowdown={slowdown:.0f}x "
              f"bridge={bridge.stats} host={host_stats} status={status} err=({err},{err2})", flush=True)
        for name, out in outputs.items():
            for ln in out.splitlines():
                print(f"{name.upper()}: {ln}", flush=True)

        if worker_err and not (BAD and status.damaged):
            raise worker_err[0]
        assert status.link and status.damaged == 0 and (err, err2) == (0, 0), (status, err, err2)
        chip.report.clean()
