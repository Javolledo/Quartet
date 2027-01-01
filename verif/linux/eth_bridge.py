"""Bridge between a Linux TAP interface and examples/eth10 over 10BASE-T wires."""
import queue
import struct

from common import Report, delay
from devices.eth10 import device

CHIP_MAC = bytes.fromhex("020000000001")
CHIP_IP = bytes((10, 77, 0, 1))
LINUX_CIDR = "10.77.0.2/24"


def host_answer(frame, our_mac=CHIP_MAC, our_ip=CHIP_IP):
    """Host-side L2/L3 responder for ARP requests and ICMPv4 echo requests.

    The Quartet chip does 10BASE-T Manchester RX/TX, preamble/SFD, link pulses,
    and CRC-32 checking; this host program answers ARP, ICMP echo and UDP echo over SPI.
    """
    if len(frame) < 14:
        return None, None
    dst, src, kind = frame[0:6], frame[6:12], frame[12:14]
    if dst not in (our_mac, b"\xff" * 6):
        return None, None
    data = frame[14:]

    if kind == b"\x08\x06" and len(data) >= 28 and data[:6] == bytes.fromhex("000108000604"):
        if data[6:8] == b"\x00\x01" and data[24:28] == our_ip:
            sha, spa = data[8:14], data[14:18]
            return "arp", sha + our_mac + b"\x08\x06" + device.arp(2, our_mac, our_ip, sha, spa)
        return None, None

    if kind != b"\x08\x00" or len(data) < 20 or (data[0] >> 4) != 4 or data[16:20] != our_ip:
        return None, None
    ihl = (data[0] & 15) * 4
    total = int.from_bytes(data[2:4], "big")
    if ihl < 20 or not ihl + 8 <= total <= len(data):
        return None, None
    if int.from_bytes(data[6:8], "big") & 0x3FFF:
        return None, None
    if device.checksum(data[:ihl]) != bytes(2):
        return None, None
    src_ip = data[12:16]
    if data[9] == 17 and data[ihl + 2:ihl + 4] == b"\x00\x07":                 # the echo port of UDP
        sport, _, length = struct.unpack("!HHH", data[ihl:ihl + 6])
        if length != total - ihl:
            return None, None
        return "udp", src + our_mac + b"\x08\x00" + device.udp(our_ip, src_ip, 7, sport, data[ihl + 8:total])
    if data[9] != 1:
        return None, None
    icmp = data[ihl:total]
    if icmp[:2] != b"\x08\x00" or device.checksum(icmp) != bytes(2):
        return None, None
    return "icmp", src + our_mac + b"\x08\x00" + device.echo(our_ip, src_ip, icmp[4:], request=False)


class EthTapBridge:
    """Drive 10BASE-T wires from Linux TAP frames and inject decoded chip frames back."""

    def __init__(self, station, tap, bad_fcs=False):
        self.station = station
        self.tap = tap
        self.bad_fcs = bad_fcs
        self.stats = {"tx_frames": 0, "tx_bytes": 0, "rx_frames": 0, "rx_bytes": 0}

    async def tx_loop(self, stop_event):
        """Linux TAP -> 10BASE-T Manchester wire -> Quartet chip RX."""
        while not stop_event.is_set():
            try:
                frame = self.tap.incoming.get_nowait()
            except queue.Empty:
                await delay(20_000)
                continue
            padded = frame.ljust(60, b"\x00")
            raw = padded + device.fcs(padded)
            fault = "FCS" if self.bad_fcs else None
            await self.station.send(raw, fault=fault)
            self.stats["tx_frames"] += 1
            self.stats["tx_bytes"] += len(raw)

    async def rx_loop(self, stop_event):
        """Quartet chip TX -> 10BASE-T Manchester wire -> Linux TAP."""
        while not stop_event.is_set():
            burst = await device.capture(self.station.rx)
            if len(burst.edges) == 1:
                continue
            errors = Report()
            raw = device.decode(burst, errors, 50 * self.station.time.scale, self.station.profile, None)
            if raw and not errors.violations:
                self.tap.write(raw[:-4])
                self.stats["rx_frames"] += 1
                self.stats["rx_bytes"] += len(raw)
