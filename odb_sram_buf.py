# Used by librelane_plugin_sram_buf.py: a buffer between the net and each signal input of
# the SRAM macros, placed next to the pin.
#
# The Liberty tables of the macro end at an input slew of 0.38 / 0.476 / 0.595 ns (fast /
# typ / slow), and the standard cells accept 2.5 ns. repair_design compares a net with the
# limit of its driver and not with that of the macro pin, so a weak cell 300 um away stays
# as it is with any slew margin. Skipped: the clock and the pins with a constant.
import sys

from reader import OdbReader, click, click_odb, odb


@click.command()
@click.option("--buffer", "cell", required=True)
@click.option("--distance", type=float, required=True)
@click_odb
def cli(reader: OdbReader, cell, distance):
    block = reader.block
    master = reader.db.findMaster(cell)
    if master is None:
        sys.exit(f"[ERROR] no cell {cell}")
    ins = [t.getName() for t in master.getMTerms() if t.getIoType() == "INPUT" and t.getSigType() == "SIGNAL"]
    outs = [t.getName() for t in master.getMTerms() if t.getIoType() == "OUTPUT"]
    if len(ins) != 1 or len(outs) != 1:
        sys.exit(f"[ERROR] {cell} is not a buffer")
    core = block.getCoreArea()
    gap = block.micronsToDbu(distance)
    n = constant = 0
    for macro in [i for i in block.getInsts() if i.getMaster().getName().startswith("RM_IHPSG13_")]:
        box = macro.getBBox()
        for pin in macro.getITerms():
            net = pin.getNet()
            if pin.getIoType() != "INPUT" or net is None or net.getSigType() != "SIGNAL":
                continue
            if pin.getMTerm().getName().endswith("CLK"):
                continue
            driver = net.getFirstOutput()
            if driver is not None and "_tie" in driver.getInst().getMaster().getName():
                constant += 1
                continue
            _, x, y = pin.getAvgXY()
            up = box.yMax() - y < y - box.yMin()
            y = box.yMax() + gap if up else box.yMin() - gap - master.getHeight()
            x = min(max(int(x) - master.getWidth() // 2, core.xMin()), core.xMax() - master.getWidth())
            buf = odb.dbInst.create(block, master, f"sram_in_{n}")
            new = odb.dbNet.create(block, f"sram_in_{n}_net")
            pin.disconnect()
            buf.findITerm(ins[0]).connect(net)
            buf.findITerm(outs[0]).connect(new)
            pin.connect(new)
            buf.setOrient("R0")
            buf.setLocation(x, int(y))
            buf.setPlacementStatus("PLACED")
            n += 1
    block.globalConnect(False, False)
    bare = [i.getName() for i in block.getInsts() if i.getName().startswith("sram_in_")
            and any(t.getNet() is None for t in i.getITerms())]
    print(f"[INFO] {n} buffers {cell} at the inputs of the SRAM macros, {constant} constant inputs left as they are")
    if n == 0 or bare:
        sys.exit(f"[ERROR] buffers inserted: {n}, with an open pin: {bare[:5]}")


if __name__ == "__main__":
    cli()
