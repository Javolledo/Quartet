"""The programs of examples/mdio meet the PHY and the station of verif/devices/mdio."""
import sys
from pathlib import Path

import cocotb

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / "examples" / "mdio")]

import mdio                                                                                 # noqa: E402
from bench import Chip                                                                      # noqa: E402
from common import Timebase, delay                                                          # noqa: E402
from devices.mdio.device import MdioChecker, MdioController, MdioPhy                        # noqa: E402
from quartet.board import Board                                                             # noqa: E402
from traffic import C22, C45, DEVICE, PHY, PORT                                             # noqa: E402

WIRES = {"uio0": 0, "uio1": 1, "ui3": 0, "uio2": 1}     # the station of the chip, and its PHY, on the same two wires


def bench(dut, **options):
    chip = Chip(dut, WIRES, **options)
    chip.pull("uio0", 0)
    return chip


def watch(chip, clauses):
    checker = MdioChecker(chip.wire("uio0"), chip.wire("uio1"), chip.report, clauses=clauses)
    chip.spawn(checker.run())
    return checker


async def station(dut, clause, traffic, delay_ns, spoil=False):
    """Writes and reads. The PHY has the values to read before, and then it has to have the ones that were written."""
    board = Board()
    mdio.add(board)
    async with bench(dut) as chip:
        held = {key: value for op, key, value in traffic if op == "read"}
        if spoil:
            held[next(iter(held))] ^= 0x0100
        phy = MdioPhy(chip.wire("uio0"), chip.wire("uio1", 0), address=PHY if clause == 22 else PORT, registers=held,
                      clause=clause, devices=(DEVICE,), delay_ns=delay_ns)
        checker = watch(chip, (clause,))
        chip.spawn(phy.run())
        await chip.load(board)
        frames = []
        for op, key, value in traffic:
            if clause == 22:
                frames.append(mdio.write22(PHY, key, value) if op == "write" else mdio.read22(PHY, key))
            else:
                frames += [mdio.address45(PORT, DEVICE, key[1]),
                           mdio.write45(PORT, DEVICE, value) if op == "write" else mdio.read45(PORT, DEVICE)]
        answers = await chip.host(lambda link: mdio.Station(link).transfer(frames))
        await delay(2_000)
        checker.finish()
        got = answers if clause == 22 else answers[1::2]
        read = [value for (op, _, _), value in zip(traffic, got) if op == "read"]
        if not spoil:
            last = {key: value for op, key, value in traffic if op == "write"}
            assert {key: phy.registers[key] for key in last} == last
            assert [f.data for f in phy.frames if f.op == 1] == [value for op, _, value in traffic if op == "write"]
            assert not phy.ignored and len(checker.frames) == len(frames)
        chip.report.clean()
        return read


def reads(traffic):
    return [value for op, _, value in traffic if op == "read"]


@cocotb.test()
async def station_22(dut):
    assert await station(dut, 22, C22, 150) == reads(C22)


@cocotb.test()
async def station_45(dut):
    assert await station(dut, 45, C45, 150) == reads(C45)


@cocotb.test()
async def station_slowest_answer(dut):
    """The PHY answers after 300 ns, the most that the standard allows."""
    assert await station(dut, 22, C22, 300) == reads(C22)


@cocotb.test()
async def station_wrong_bit(dut):
    """One bit of one answer is wrong, and the comparison notices."""
    assert await station(dut, 22, C22, 150, spoil=True) != reads(C22)


async def phy(dut, clause, traffic, **wires):
    """The chip has the values to read, and gives the host the ones that were written."""
    board = Board()
    held = {key: value for op, key, value in traffic if op == "read"}
    if clause == 22:
        mdio.add_phy(board, phy=PHY, registers=held)
    else:
        mdio.add_phy(board, phy=PORT, clause22=False, device=DEVICE, base=0,
                     registers45={address: value for (_, address), value in held.items()})
    async with bench(dut) as chip:
        station = MdioController(chip.wire("uio0", 0), chip.wire("uio1", 0), **wires)
        checker = watch(chip, (clause,))
        await chip.load(board)
        read = []
        for op, key, value in traffic:
            if op == "write":
                await (station.write(PHY, key, value) if clause == 22 else station.c45_write(PORT, DEVICE, key[1], value))
            else:
                frame = await (station.read(PHY, key) if clause == 22 else station.c45_read(PORT, DEVICE, key[1]))
                assert frame.answered, frame
                read.append(frame.data)
        await delay(3_000)
        written = [(w.register, w.value) for w in await chip.host(lambda link: mdio.Phy(link).received())]
        checker.finish()
        chip.report.clean()
        assert written == [(key if clause == 22 else key[1], value) for op, key, value in traffic if op == "write"]
        assert read == reads(traffic)


@cocotb.test()
async def phy_22(dut):
    """MDC of 2.5 MHz, the fastest of the standard."""
    await phy(dut, 22, C22)


@cocotb.test()
async def phy_45(dut):
    """The clock of the station is off by 100 ppm."""
    await phy(dut, 45, C45, period_ns=401, timebase=Timebase(ppm=-100))


@cocotb.test()
async def phy_limits(dut):
    """MDC high for 160 ns, and MDIO right only from 10 ns before its rise."""
    await phy(dut, 22, C22, high_ns=160, setup_ns=10)
