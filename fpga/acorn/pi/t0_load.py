"""T0: load the bitstream and try the host port. Negative control: `acorn.py id` before the load must fail."""
import hashlib
import random
import re

from quartet import isa
from rig import ROOT, Failed

LIMIT = 300                                     # seconds; the load of 10 MB takes about 100
PCIE = "/sys/bus/pci/devices/0001:01:00.0"
HZ = 30_000_000
PYTHONPATH = ":".join(str(ROOT / folder) for folder in ("sw", "sw/demo_board", "fpga/acorn"))


def planned_digest():
    """The SHA-256 that PLAN.md gives for the bitstream."""
    found = re.search(r"SHA-256:\s*`([0-9a-f]+)`", (ROOT / "fpga/acorn/PLAN.md").read_text())
    if not found:
        raise Failed("PLAN.md gives no SHA-256")
    return found[1]


def acorn_id(rig):
    return rig.pi.run(["python3", str(ROOT / "fpga/acorn/acorn.py"), "id"], timeout=30, env={"PYTHONPATH": PYTHONPATH})


def jtag_pins_to_inputs(rig):
    for gpio in (8, 9, 10, 11):
        rig.sh("pinctrl", "set", str(gpio), "ip", "pd")


def load(rig, bitstream):
    if rig.pi.exists(PCIE):                     # rule 2. It comes back with Reset on the board page (rule 5)
        rig.pi.write(PCIE + "/remove", "1")
        rig.pi.sleep(1)
    chip = re.search(r"^(gpiochip\d+) \[pinctrl-rp1\]", rig.sh("gpiodetect"), re.M)
    if not chip:
        raise Failed("no pinctrl-rp1 chip in gpiodetect")
    rig.undo(jtag_pins_to_inputs, rig)          # openFPGALoader leaves three of them driven
    status, text = rig.pi.run(["openFPGALoader", "--cable", "libgpiod", "--device", "/dev/" + chip[1], "--pins",
                               "10:9:11:8", str(bitstream)], timeout=LIMIT - 60)
    last = (text.strip().splitlines() or [""])[-1]
    done = re.findall(r"\bdone (\d)", text)
    rig.check(status == 0 and done[-1:] == ["1"], "the loader ends with done 1", last)


def test(rig, bitstream):
    status, text = acorn_id(rig)
    rig.control(status != 0 and "is the bitstream loaded" in text, "acorn.py id before the load fails",
                (text.strip().splitlines() or [""])[-1])
    if not rig.passed:
        raise Failed("the card answers already: press Reset on the board page, then start again")
    digest = hashlib.sha256(bitstream.read_bytes()).hexdigest()
    if not rig.check(digest == planned_digest(), "the SHA-256 of the file on the Pi is the one of PLAN.md", digest):
        raise Failed("this is not the bitstream of PLAN.md: nothing is loaded")
    start = rig.pi.now()
    load(rig, bitstream)
    rig.info("time of the load, s", round(rig.pi.now() - start, 1))
    rig.unwind()                                # the JTAG pins, before OpenOCD takes them

    card = rig.card
    hz = card.hz
    identity, size = (card.link.read_word(isa.CHIP, at) for at in (isa.CHIP_ID, isa.CHIP_SIZE))
    rig.check(hz == HZ, "id: the clock is %d Hz" % HZ, hz)
    rig.check(identity == 0x5112, "id: ID is 0x5112", hex(identity))
    rig.check(size == 0x0102, "id: SIZE is 0x0102", hex(size))

    def moment():
        before = rig.pi.now()
        ticks = card.link.time(0)
        return (before + rig.pi.now()) / 2, ticks

    (t0, c0), _, (t1, c1) = moment(), rig.pi.sleep(10), moment()
    rate = (c1 - c0 & 0xFFFFFFFF) / (t1 - t0)
    rig.check(abs(rate / HZ - 1) <= 0.005, "TIME advances at 30 MHz within 0.5 %, over 10 s of the Pi", round(rate))

    for cluster in (0, 1):
        rng = random.Random(100)
        words = [rng.randrange(0x10000) for _ in range(isa.MEM_WORDS)]
        if cluster:
            words = words[::-1]                 # a write to the wrong cluster cannot pass
        start = rig.pi.now()
        card.link.write(cluster, isa.data_address(0), words)
        middle = rig.pi.now()
        back = card.link.read(cluster, isa.data_address(0), len(words))
        end = rig.pi.now()
        wrong = sum(a != b for a, b in zip(words, back)) + abs(len(words) - len(back))
        rig.check(wrong == 0, "cluster %d: 1,024 words of seed 100 read back equal" % cluster, "%d wrong" % wrong)
        bits = 16 * (2 * isa.MEM_WORDS + 3)
        rig.info("cluster %d: write %.0f ms, read %.0f ms, so TCK is about kHz"
                 % (cluster, 1000 * (middle - start), 1000 * (end - middle)), round(bits / (end - start) / 1000))
    first = [random.Random(100).randrange(0x10000)]
    rig.check(card.link.read(0, isa.data_address(0), 1) == first,
              "cluster 0 keeps its first word after the write to 1 (not in PLAN.md)")
    herr = card.link.read_word(isa.CHIP, isa.CHIP_HERR)
    rig.check(herr == 0, "HERR stays 0", herr)
