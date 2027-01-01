"""T5: examples/spi_flash under spi-gpio and the stock spi-nor driver. Negative control: with the thread stopped no
flash is found."""
import random
import re
import tempfile

import spi_flash
from quartet import isa
from quartet.board import Board
from rig import ROOT

LIMIT = 150
SIZE = 1024
MTD = "/sys/class/mtd/mtd*"


def nodes(rig):
    return {path for path in rig.pi.glob(MTD) if re.search(r"/mtd\d+$", path)}


def test(rig):
    rig.uart_pins_free()
    rig.inputs(3, 4)
    rig.fresh()
    image = random.Random(5001).randbytes(SIZE)
    board = Board()
    spi_flash.add(board, threads=0, image=image, image_words=SIZE // 2)
    rig.load(("flash",), board)
    for wire, pin in (("J5", "ui3"), ("J2", "ui4"), ("H5", "ui5"), ("K2", "uio0")):
        rig.connect(wire, pin)
    work = tempfile.mkdtemp(prefix="quartet-")
    rig.sh("dtc", "-@", "-I", "dts", "-O", "dtb", "-o", work + "/quartet-spi.dtbo",
           str(ROOT / "fpga/acorn/quartet-spi-overlay.dts"))
    rig.modprobe("spi-gpio", "spi-nor")

    before, mark = nodes(rig), rig.mark()
    rig.overlay("quartet-spi", folder=work)
    path = rig.new("MTD device", MTD, before)
    node = path.rsplit("/", 1)[1]
    for line in rig.kernel_since(mark):
        if "spi" in line:
            rig.info("kernel: " + line)
    read = {name: rig.pi.read("%s/device/spi-nor/%s" % (path, name)).decode().strip()
            for name in ("jedec_id", "partname") if rig.pi.exists("%s/device/spi-nor/%s" % (path, name))}
    rig.check(read.get("jedec_id") == "ef4017", "spi-nor found the flash with ID ef4017", read)

    reads = rig.size(10, 2)
    good = sum(rig.pi.mtd_read(node, SIZE) == image for _ in range(reads))
    rig.check(good == reads, "the first 1,024 bytes of the MTD device equal the image of seed 5001",
              "%d of %d" % (good, reads))
    second = random.Random(5002).randbytes(SIZE)
    erase = rig.number(path + "/erasesize")
    rig.info("erase size", erase)
    rig.pi.mtd_erase(node, erase)
    blank = rig.pi.mtd_read(node, SIZE)
    rig.check(blank == b"\xff" * SIZE, "after the erase MTD reads 0xFF",
              "%d bytes are not" % sum(b != 255 for b in blank))
    rig.pi.mtd_write(node, second)
    rig.check(rig.pi.mtd_read(node, SIZE) == second, "after the write of seed 5002 MTD reads it back")
    rig.check(spi_flash.SpiFlash(rig.card.link, thread=0).read_bytes(0, SIZE) == second, "and so does the host")
    rig.overlay_remove("quartet-spi")

    rig.card.link.write(0, isa.sys_address("RUN"), 0)
    before = nodes(rig)
    rig.overlay("quartet-spi", folder=work)
    rig.pi.sleep(3)
    found = nodes(rig) - before
    rig.control(not found, "with the thread stopped the probe finds no flash", sorted(found))
