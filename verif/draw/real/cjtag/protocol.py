"""The programs of examples/cjtag meet the device and the controller of verif/devices/cjtag."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "cjtag")]

from bench import Chip                                                                      # noqa: E402
from cjtag import Cjtag, CjtagTarget, Register, Tap, add, add_target                        # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.cjtag.device import Checker, Controller, Target                                # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from traffic import DATA, HELD, SENT, WORDS                                                 # noqa: E402

KEEPER = 1e9                                            # ns: a pull so slow that the wire stays as it was


async def controller(dut, spoil=False):
    """The chip activates OScan1, selects the register and sends the words. Returns what it read."""
    board = Board()
    add(board)
    chip = Chip(dut, {"uio0": 0, "uio1": 1})
    chip.pull("uio0", 0)
    chip.pull("uio1", 1, KEEPER)
    async with chip:
        pins = [chip.wire("uio0"), chip.wire("uio1", 0)]
        target = Target(pins, Timebase(ppm=-100), data_width=32)
        target.data = HELD ^ (0x0800 if spoil else 0)
        checker = Checker([chip.wire("uio0"), chip.wire("uio1")], chip.report)
        await chip.load(board)
        chip.spawn(target.run())
        chip.spawn(checker.run())

        def talk(link):
            port = Cjtag(link)
            port.activate()
            port.scan_ir(DATA, 4)
            return [int.from_bytes(port.exchange(word.to_bytes(4, "little")), "little") for word in SENT]
        read = await chip.host(talk)
        await delay(2_000)
        assert target.data == SENT[-1]
        checker.finish()
        chip.report.clean()
        return read


@cocotb.test()
async def chip_controller(dut):
    """TCKC of 5 MHz."""
    assert await controller(dut) == WORDS[:-1]


@cocotb.test()
async def controller_wrong_bit(dut):
    """One bit of the register is wrong, and the comparison notices."""
    assert await controller(dut, spoil=True) != WORDS[:-1]


@cocotb.test()
async def chip_device(dut):
    """The chip is the device. The host sees each word. TCKC of 5 MHz, 100 ppm fast, with jitter."""
    board = Board()
    tap = Tap(ir_width=4, registers={"data": Register(DATA, 32, value=HELD, keep=True)})
    add_target(board, tap)
    chip = Chip(dut, {"ui3": 0, "uio0": 1})
    chip.pull("uio0", 1, KEEPER)
    async with chip:
        host = Controller([chip.wire("ui3", 0), chip.wire("uio0", 0)], Timebase(ppm=100, jitter_ns=2), period=200)
        checker = Checker([chip.wire("ui3"), chip.wire("uio0")], chip.report)
        await chip.load(board)
        chip.spawn(checker.run())
        await delay(20_000)                             # the program starts to listen 13 us after the load
        await host.activate()
        await host.scan(DATA, 4, ir=True)
        read, seen = [], []
        for word in SENT:
            read.append(await host.scan(word, 32))
            seen.append(await chip.host(lambda link: CjtagTarget(link, tap).read("data")))
        assert read == WORDS[:-1]
        assert [value for _, value in seen] == SENT
        await chip.host(lambda link: CjtagTarget(link, tap).check_errors())
        checker.finish()
        # The text of IEEE 1149.7 is not free, so the checker has the times of a device of TI: TDO 6 to 20 ns after the falling
        # edge, and the wire free 20 ns after the rising one. The chip needs 33 to 50 ns, of the 100 that the low half has here.
        rules = {v.rule for v in chip.report.violations}
        assert rules <= {"VALID", "DISABLE"}, rules
        print("slower than the device of TI in:", sorted(rules))
