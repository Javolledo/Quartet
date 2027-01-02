"""10BASE-T regressions with the same traffic as the preamble sweep."""
import importlib.util
from pathlib import Path

import cocotb

LIMITS = Path(__file__).resolve().parents[2] / "limits/eth10/protocol.py"
spec = importlib.util.spec_from_file_location("limits_eth10", LIMITS)
limits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(limits)


@cocotb.test()
async def short_preamble_while_sending(dut):
    """The next start pattern must be seen while the transmit list is busy."""
    came, total = await limits.bursts(dut, 96, True, 32, -100, count=2)
    assert came == total, (came, total)
