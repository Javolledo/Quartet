"""Smallest possible device, as an example of the style: a square wave generator and the meter that checks it."""
from cocotb.simtime import get_sim_time


async def generate(pin, time, half_ns, edges):
    level = 0
    for _ in range(edges):
        pin.drive(level)
        level ^= 1
        await time.wait(half_ns)


async def check(pin, report, half_ns, tolerance, edges):
    """Rule EX-1: every half period is half_ns within the tolerance, a fraction of one."""
    await pin.change()
    last = get_sim_time("ns")
    for _ in range(edges):
        await pin.change()
        now = get_sim_time("ns")
        if abs(now - last - half_ns) > half_ns * tolerance:
            report.add("EX-1", f"half period of {now - last:.1f} ns")
        last = now
