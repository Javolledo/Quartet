"""The tests of fpga/arty/pi/phy_tests.py in simulation, unchanged. The Pi is a small fake: its ethtool says what the partner of
the model of the PHY got over the cable. A second lasts SECOND_NS."""
import contextlib
import os
import socket
import tempfile
import threading
from pathlib import Path

import cocotb
from cocotb.simtime import get_sim_time
from cocotb.task import bridge, resume
from cocotb.triggers import ValueChange

import arty
import phy_tests
import rig as common
from common import delay, settle
from host import FRAMES, MODES
from rig import Failed, Log, Rig
from test_top import Jtag, bitbang

common.no_interrupts = contextlib.nullcontext      # the tests run in a thread here, which cannot set signals
ROUTES = (["default via 192.0.2.1 dev eth0"], ["192.0.2.9 via 192.0.2.1 dev eth0"], ["192.0.2.9:/root"])


def modes(word):
    return " ".join(name for name, bit in MODES.items() if word & bit)


def frames(word):
    return next(name for name, bits in FRAMES.items() if bits == word & 0xC00)


class FakePi:
    """The methods of host.Host that the tests use, and a card whose JTAG is the one of the simulation."""

    def __init__(self, dut, card):
        self.dut, self.card, self.ups, self.changes = dut, card, 0, 0
        self.second = float(dut.SECOND_NS.value)
        self.routes = ROUTES

    def now(self):
        return get_sim_time("ns") / self.second

    def sleep(self, seconds):
        resume(delay)(seconds * self.second)

    async def count(self):
        """The carrier of the adapter follows the link."""
        link = self.dut.link
        while True:
            await ValueChange(link)
            self.changes += 1
            self.ups += int(link.value)

    def carrier(self):
        return self.ups, self.changes

    def network(self):
        return self.routes

    def ethtool(self):
        """With the lines that ethtool has for an AX88179, and in its order."""
        link, own = int(self.dut.link.value), int(self.dut.partner.value)
        lines = ["Settings for eth-fpga:", "\tAdvertised link modes:  %s\n\t                        1000baseT/Full" % modes(own),
                 "\tAdvertised pause frame use: %s" % frames(own), "\tAdvertised auto-negotiation: Yes"]
        if int(self.dut.sent_valid.value):
            sent = int(self.dut.sent.value)
            if sent & 0xDE0:
                lines += ["\tLink partner advertised link modes:  %s" % (modes(sent) or "Not reported"),
                          "\tLink partner advertised pause frame use: %s" % frames(sent)]
            both = sent & own
        lines.append("\tSpeed: %s" % (("100Mb/s" if both & 0x180 else "10Mb/s") if link else "Unknown!"))
        return "\n".join([*lines, "\tLink detected: %s" % ("yes" if link else "no")])

    def open_card(self):
        return self.card, lambda: None

    def load(self, card, kinds, board, previous=None):
        board.plan().apply(card.link)


async def start(dut, seed):
    """A rig with its log in a folder of its own."""
    await settle()
    jtag = await Jtag(dut, tck_ns=800, seed=seed).start()
    await delay(30_000)                         # the reset of the PHY
    pi = FakePi(dut, arty.Card(jtag.scan))
    cocotb.start_soon(pi.count())
    return pi, Rig(pi, Log(Path(tempfile.mkdtemp(prefix="arty-"))), small=True)


async def passes(dut, seed, test, name, *extra):
    """Runs a test of the Pi as run.py does. It has to pass, with its negative controls, and the model may not complain."""
    pi, rig = await start(dut, seed)
    rig.name = name

    def run():
        try:
            test(rig, *extra)
        finally:
            rig.unwind()

    await bridge(run)()
    wrong = [entry["text"] for entry in rig.log.entries if entry["ok"] is False]
    assert rig.passed and not wrong, wrong
    assert rig.controls, "no negative control ran"
    await delay(50_000)
    assert int(dut.errors.value) == 0, "the PHY saw %d broken rules" % int(dut.errors.value)


@cocotb.test()
async def test_identity(dut):
    """P2. Seed 9201 for the phase of JTAG."""
    await passes(dut, 9201, phy_tests.identity, "P2", ROUTES)


@cocotb.test()
async def test_write_read(dut):
    """P3. Seed 9202."""
    await passes(dut, 9202, phy_tests.write_read, "P3", ROUTES)


@cocotb.test()
async def test_rounds(dut):
    """P4. Seed 9203. The sets are not from a seed, as on the board: the log has them."""
    await passes(dut, 9203, phy_tests.rounds, "P4", ROUTES)


@cocotb.test()
async def test_released(dut):
    """After the load nobody drives MDC and MDIO, TX_EN is 0, the PHY runs, and its straps were seen right. A wrong strap is
    noticed. Seed 9204."""
    pi, rig = await start(dut, 9204)
    status = await bridge(pi.card.status)()
    assert str(dut.mdc.value) == "Z", dut.mdc.value
    assert int(dut.mdio.value) == 1 and int(dut.dut.pad_t.value) & 3 == 3
    assert int(dut.tx_en.value) == 0 and int(dut.phy_rst_n.value) == 1
    assert status["address_strap_ok"] and status["mode_straps_ok"] and status["phy_runs"] and not status["phy_held"]
    await bridge(pi.card.phy_hold)(True)
    assert int(dut.phy_rst_n.value) == 0
    dut.strap.value = 0b10000000                # COL low: the FPGA pulls it down, and the address is 0
    await delay(1000)
    await bridge(pi.card.phy_hold)(False)
    await delay(30_000)
    assert not (await bridge(pi.card.status)())["address_strap_ok"] and int(dut.phy_rst_n.value) == 1


@cocotb.test()
async def test_no_cable(dut):
    """Without a partner P4 stops before its first round. Seed 9205."""
    dut.partner_on.value = 0
    pi, rig = await start(dut, 9205)
    rig.name = "P4"
    try:
        await bridge(phy_tests.rounds)(rig, ROUTES)
    except Failed as error:
        assert "no link" in str(error)
    else:
        raise AssertionError("it did not stop")
    assert not any("round 1" in entry["text"] for entry in rig.log.entries)


@cocotb.test()
async def test_network_moves(dut):
    """If the way of the Pi to its files changes, the PHY goes into reset and the test stops. Seed 9206."""
    pi, rig = await start(dut, 9206)
    rig.name = "P4"
    pi.routes = (["default via 192.0.2.8 dev eth-fpga"], *ROUTES[1:])
    try:
        await bridge(phy_tests.rounds)(rig, ROUTES)
    except Failed as error:
        assert "routes" in str(error)
    else:
        raise AssertionError("it did not stop")
    await delay(1000)
    assert int(dut.phy_rst_n.value) == 0


@cocotb.test(skip=not os.getenv("OPENOCD"))
async def test_openocd(dut):
    """arty.Ocd with a real OpenOCD (image quartet-openocd:1) on the TAP of the simulation: the scans in one command, timed_drive(), and
    the IR scans of jprogram(), which the simulation does not obey: our design still answers, and that is seen. OPENOCD=1 runs it."""
    await settle()
    await delay(30_000)
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(60)
    failed, seen = [], []

    class Slow(arty.Ocd):
        TIMEOUT = COMMAND = LEAVE = 100

    def pi():                                   # an ordinary thread: it only talks to sockets
        try:
            adapter = ["bindto 0.0.0.0", "adapter driver remote_bitbang", "remote_bitbang host host.docker.internal",
                       "remote_bitbang port %d" % server.getsockname()[1]]
            port = arty.acorn.free_port()
            ocd = Slow(port=port, adapter=adapter,
                       command=("docker", "run", "--rm", "-p", "127.0.0.1:%d:%d" % (port, port), "quartet-openocd:1", "openocd"))
            try:
                card = arty.Card(ocd.scan, ocd.scans)
                card.clear()
                word = (arty.acorn.USER2, 0, arty.acorn.REG_W)
                assert ocd.scans([word, (arty.IDCODE_IR, 0, 32), word]) == [ocd.scan(*word), arty.IDCODE, ocd.scan(*word)]
                start = card.link.time(0)
                before, after = card.pins.timed_drive("ui3", 1)
                end = card.link.time(0)
                assert start < before < after < end, (start, before, after, end)
                assert card.status()["control"] >> arty.acorn.C_LEVEL + 8 & 1 == 1
                seen.append((before, after))
                arty.jprogram(ocd)
                assert arty.is_ours(ocd.scan)
                try:
                    ocd.scans([(0x1000000, 0, 8), (arty.acorn.USER2, 0, 0)])
                except RuntimeError:
                    seen.append("a scan that OpenOCD refuses is an error")
            finally:
                ocd.close()
        except BaseException as error:          # noqa: BLE001 - the test reports it
            failed.append(error)

    thread = threading.Thread(target=pi, daemon=True)
    thread.start()
    await bitbang(dut, server)
    thread.join(60)
    server.close()
    assert len(seen) == 2 and not failed, (seen, failed)
    dut._log.info("%d clocks between the two times", seen[0][1] - seen[0][0])
