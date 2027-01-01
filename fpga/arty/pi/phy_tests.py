"""The tests of PLAN.md that use the Ethernet PHY. Each one is a function of a rig, as in fpga/acorn/pi. The simulation runs
them with a model of the PHY, unchanged.

Our chip writes and reads the registers of the PHY by MDIO. The Pi only looks at what its own adapter got over the cable."""
import random
import re
import secrets

from host import ABILITIES, MODES, abilities
from mdio import Station, add, read22
from quartet.board import Board
from rig import Failed


class NotMeasured(Exception):
    """A condition that says nothing about our chip, because something else was missing. It is not a pass and not a fail."""


PHY = 1                                         # address, from the straps of the board
BMCR, BMSR, ID1, ID2, ANAR, ANLPAR, PHYSTS, PHYCR = 0, 1, 2, 3, 4, 5, 16, 25
RESTART, AUTO = 1 << 9, 1 << 12
KEPT = 1 << 13 | AUTO | 1 << 8                  # the bits of BMCR that a restart writes back as they were
LINK, COMPLETE = 1 << 2, 1 << 5
MODELS = (0x5C9, 0x5CA)                         # of register 3: data sheet, and what Linux knows as the one of TI
SELECTOR = 1                                    # IEEE 802.3
DEFAULT = 0x01E1                                # of ANAR, data sheet, table 6-13
MDC_DIV = 10                                    # 2.5 MHz with the chip at 25 MHz
SETTLE = 3                                      # seconds from the link at the Pi until the PHY says it too
LINK_TIME = 15                                  # seconds. The data sheet: 1.5 of silence and 2 to 3 more
ROUNDS = 8


def station(rig):
    """The program, the wires, and a PHY that has just been reset. Everything is released at the end of the test. The first thing
    is a question that writes nothing: is the design ours? Somebody may have loaded another one since the last test."""
    rig.card.status()
    rig.fresh()
    board = Board()
    add(board, div=MDC_DIV)
    rig.load(("mdio",), board)
    rig.undo(rig.card.release_phy)
    rig.card.connect_phy()
    rig.card.phy_reset()
    rig.pi.sleep(0.2)
    return Station(rig.card.link)


def restart(mdio):
    """A new negotiation, with what ANAR has now."""
    mdio.write(PHY, BMCR, mdio.read(PHY, BMCR) & KEPT | RESTART)


def put_back(rig, mdio):
    """The PHY as after a reset."""
    mdio.write(PHY, ANAR, DEFAULT)
    restart(mdio)


def text_of(value):
    names = [name for name, bit in MODES.items() if value & bit]
    return "%03X: %s, pause %d, asymmetric %d" % (value, " ".join(names) or "no mode", value >> 10 & 1, value >> 11 & 1)


def linked(text):
    return "Link detected: yes" in text


def speed(common):
    """Megabits of the best mode that both have."""
    return 100 if common & (MODES["100baseT/Half"] | MODES["100baseT/Full"]) else 10


def same_network(rig, before):
    """The Pi may do by itself what it does when a cable comes up. Its own way to its files may not change."""
    if rig.pi.network() != before:
        rig.stop = True                         # no later test, whichever this one is
        rig.card.phy_hold(True)                 # the link goes down at once
        raise Failed("the routes of the Pi have changed: the PHY is held in reset")


def identity(rig, network):
    """P2: who is there. Negative control: with MDC and MDIO released nobody answers."""
    mdio = station(rig)
    same_network(rig, network)
    status = rig.card.status()
    rig.check(status["address_strap_ok"], "the straps of the address were 00001 during the reset")
    rig.info("the other straps are as in the schematic", bool(status["mode_straps_ok"]))
    times = rig.size(100, 5)
    ids = mdio.transfer([read22(PHY, ID1), read22(PHY, ID2)] * (times // 2)) + mdio.transfer(
        [read22(PHY, ID1), read22(PHY, ID2)] * (times - times // 2))
    first, second = ids[::2], ids[1::2]
    rig.check(first == [0x2000] * times, "register 2 is 2000, %d times" % times, "%04X" % (first[-1] or 0))
    steady = len(set(second)) == 1 and second[0] is not None
    rig.check(steady and second[0] >> 4 in MODELS, "register 3 has the OUI and a model of this PHY, %d times the same" % times,
              "%04X" % (second[-1] or 0))
    same_network(rig, network)
    rig.info("its revision, which is not judged", "%X" % ((second[-1] or 0) & 15))
    answers = mdio.scan()
    rig.check(answers == [PHY], "of the 32 addresses only %d answers" % PHY, answers)
    rig.check(mdio.read(PHY, PHYCR) & 31 == PHY, "the PHY says that its address is %d" % PHY)
    for register in (BMCR, BMSR, ANAR, ANLPAR, PHYSTS, PHYCR):
        rig.info("register %d" % register, "%04X" % mdio.read(PHY, register))
    rig.card.release_phy()
    rig.control(mdio.scan() == [], "with MDC and MDIO released nobody answers")


def write_read(rig, network):
    """P3: register 4 takes all 64 sets of abilities, in an order of seed 3101, and gives them back. Without a new negotiation the
    partner knows nothing of it. Negative control: the same write to address 2 changes nothing."""
    mdio = station(rig)
    first = mdio.read(PHY, ANAR)
    rig.check(first == DEFAULT, "after a reset register 4 is %04X" % DEFAULT, "%04X" % first)
    bits = [bit for bit in range(16) if ABILITIES >> bit & 1]
    sets = [sum((n >> i & 1) << bit for i, bit in enumerate(bits)) for n in range(64)]
    random.Random(3101).shuffle(sets)
    sets = sets[:rig.size(64, 6)]
    rig.undo(put_back, rig, mdio)
    wrong = []
    for number, value in enumerate(sets):
        if number % 16 == 0:
            same_network(rig, network)
        mdio.write(PHY, ANAR, value | SELECTOR)
        back = mdio.read(PHY, ANAR)
        if back != value | SELECTOR:
            wrong.append("%04X gave %04X" % (value | SELECTOR, back))
    rig.check(not wrong, "%d of %d sets come back" % (len(sets) - len(wrong), len(sets)), "; ".join(wrong[:3]) or None)
    mdio.write(PHY + 1, ANAR, sets[-1] ^ ABILITIES | SELECTOR)
    rig.control(mdio.read(PHY, ANAR) == sets[-1] | SELECTOR, "a write to address %d changes nothing" % (PHY + 1))


def watch(rig, what, condition, timeout=LINK_TIME):
    """The text of ethtool as soon as it meets the condition, or the last one after the timeout, and whether it did."""
    end = rig.pi.now() + timeout
    while True:
        text = rig.pi.ethtool()
        if condition(text):
            return text, True
        if rig.pi.now() > end:
            return text, False
        rig.pi.sleep(0.5)


def negotiate(rig, mdio, value, network):
    """Writes a set, starts a negotiation and waits for a new link, with a speed. Returns what ethtool says then. The link may be up
    or down before: what counts is that it has come up once more."""
    ups, _ = rig.pi.carrier()
    mdio.write(PHY, ANAR, value | SELECTOR)
    restart(mdio)
    text, up = watch(rig, "link", lambda text: linked(text) and rig.pi.carrier()[0] > ups and re.search(r"Speed: \d", text)
                     and abilities(text, "Link partner advertised") is not None)
    same_network(rig, network)
    return text, up


def settled(rig, mdio):
    """Register 1 with link and negotiation complete, or as it is after SETTLE seconds. It is read twice at least: its link bit
    remembers a loss until the first read, and the PHY may see the link later than the Pi."""
    end = rig.pi.now() + SETTLE
    mdio.read(PHY, BMSR)
    while True:
        status = mdio.read(PHY, BMSR)
        if status & LINK and status & COMPLETE or rig.pi.now() > end:
            return status
        rig.pi.sleep(0.1)


def one_round(rig, mdio, number, value, network):
    text, up = negotiate(rig, mdio, value, network)
    for line in text.splitlines():
        if re.search(r"artner|base|Advertised|Speed|Duplex|detected", line):
            rig.info("ethtool:", line.strip())
    seen = abilities(text, "Link partner advertised")
    own = abilities(text, "Advertised")
    status = settled(rig, mdio)
    kept, partner = mdio.read(PHY, ANAR), mdio.read(PHY, ANLPAR)
    what = "round %d: " % number
    rig.check(up, what + "the link comes")
    rig.check(seen == value, what + "the Pi sees the set that our chip wrote",
              "wrote %s; the Pi sees %s" % (text_of(value), "nothing" if seen is None else text_of(seen)))
    rig.check(kept == value | SELECTOR, what + "our chip reads back register 4", "%04X" % kept)
    rig.check(partner & ABILITIES == own, what + "register 5 is what the Pi says that it advertises", "%04X" % partner)
    rig.check(status & LINK and status & COMPLETE, what + "register 1: link, and negotiation complete", "%04X" % status)
    rate = re.search(r"Speed: (\d+)Mb/s", text)
    rig.check(rate and int(rate[1]) == speed(value & (own or 0)), what + "the speed is the best that both have",
              rate and rate[1])


def draw(last):
    """A set with one mode at least, not the last one: nobody knows it before. 59 or 60 possible ones each time."""
    while True:
        value = secrets.randbits(16) & ABILITIES
        if value & sum(MODES.values()) and value != last:
            return value


def rounds(rig, network, cable=True):
    """P4: what our chip writes by MDIO arrives in another Ethernet chip, and its Linux driver says it. Two negative controls: a
    write without a new negotiation is not seen, and with an empty set the link does not come. `network` is from before the load, and so is `cable`: whether
    this adapter has ever had a link."""
    mdio = station(rig)
    rig.undo(put_back, rig, mdio)
    text, up = watch(rig, "link", linked)
    same_network(rig, network)
    if not up and not cable:
        raise NotMeasured("no link, and this adapter has had none since the Pi started: the cable may not be there")
    if not rig.check(up, "after a reset of the PHY the link comes by itself"):
        raise Failed("no link: is the cable there, and is the adapter awake? No round is tried")
    last = DEFAULT & ABILITIES
    for number in range(1, rig.size(ROUNDS, 2) + 1):
        value = draw(last)
        one_round(rig, mdio, number, value, network)
        last = value
    other = draw(last)
    before = rig.pi.carrier()
    mdio.write(PHY, ANAR, other | SELECTOR)
    rig.pi.sleep(5)
    seen = abilities(rig.pi.ethtool(), "Link partner advertised")
    rig.control(seen == last and rig.pi.carrier() == before, "a write without a new negotiation is not seen",
                "wrote %s; the Pi still sees %s" % (text_of(other), "nothing" if seen is None else text_of(seen)))
    mdio.write(PHY, ANAR, SELECTOR)
    restart(mdio)
    down, gone = watch(rig, "loss of the link", lambda text: not linked(text), 5)
    text, back = watch(rig, "link", linked, 10)
    rig.control(gone and not back, "with an empty set there is no link for 10 s")
    text, up = negotiate(rig, mdio, DEFAULT & ABILITIES, network)
    rig.check(up and abilities(text, "Link partner advertised") == DEFAULT & ABILITIES and mdio.read(PHY, ANAR) == DEFAULT,
              "at the end register 4 is %04X again, and the Pi sees it" % DEFAULT)
