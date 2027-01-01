"""T1: the self-test of the chip, through the virtual pins. Negative control: told that the clock is 60 MHz, the
stage deadline must fail."""
import re

from rig import ROOT
from t0_load import PYTHONPATH

LIMIT = 420


def test(rig):
    rig.close_card()
    status, text = rig.pi.run(["python3", str(ROOT / "fpga/acorn/acorn.py"), "selftest"], timeout=LIMIT - 90,
                              env={"PYTHONPATH": PYTHONPATH})
    for line in text.strip().splitlines():
        rig.info(line)
    passed = re.findall(r"(\d+) of (\d+) stages passed", text)
    rig.check(status == 0 and passed[-1:] == [("12", "12")], "all 12 stages of the self-test pass",
              "%s of %s, exit %d" % (*(passed[-1] if passed else ("?", "?")), status))
    results = rig.pi.selftest(rig.card, 60_000_000, ("host", "deadline"), rig.info)
    rig.control(results["host"]["ok"] and not results["deadline"]["ok"], "chip_hz=60 MHz fails in deadline",
                "; ".join(results["deadline"]["errors"][:1]))
