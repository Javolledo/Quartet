"""The words of the SPI port of section 12."""

import pytest

from quartet import isa, link
from quartet.link import Link, LinkError, Sent


def test_command_word():
    assert link.command(False, 0, 0x000) == 0x0000
    assert link.command(True, 0, 0x800) == 0x8800
    assert link.command(True, 7, 0x010) == 0xF010
    assert link.command(False, 1, 0x600) == 0x1600
    assert link.command(False, 7, 0xFFF) == 0x7FFF


def test_write_frame():
    assert link.write_frame(0, 0x801, [0xBEEF, 0x0102]) == bytes([0x88, 0x01, 0xBE, 0xEF, 0x01, 0x02])


def test_read_frame_has_the_extra_word():
    assert link.read_frame(7, 0x000, 2) == bytes([0x70, 0x00]) + bytes(6)


class Recorder:
    def __init__(self, reply=None):
        self.sent, self.reply = [], reply

    def __call__(self, data):
        self.sent.append(bytes(data))
        return self.reply if self.reply is not None else bytes(len(data))


def test_one_transaction_for_a_burst():
    transport = Recorder()
    Link(transport).write(0, 0x600, 3)
    Link(transport).write(0, 0x000, [1, 2, 3])
    assert transport.sent == [bytes([0x86, 0x00, 0x00, 0x03]), bytes([0x80, 0x00, 0, 1, 0, 2, 0, 3])]


def test_read_skips_the_command_and_the_word_without_meaning():
    transport = Recorder(bytes([0x11, 0x11, 0x22, 0x22, 0xAB, 0xCD, 0x00, 0x07]))
    assert Link(transport).read(0, 0x609, 2) == [0xABCD, 0x0007]
    assert transport.sent == [bytes([0x06, 0x09, 0, 0, 0, 0, 0, 0])]


def test_through_the_fake_chip(chip):
    port = Link(chip)
    port.write(0, 0x3FE, [5, 6])
    assert port.read(0, 0x3FE, 2) == [5, 6]
    assert port.read_word(7, 0) == 0x5112


def test_two_links_of_one_chip_share_the_count(chip):
    sent = Sent()
    one, two = Link(chip, sent), Link(chip, sent)
    one.write(7, 0x002, 0)
    one.write(0, 0x100, [0xFFFF, 5])
    two.write(0, 0x200, 7)
    assert one.read_sum() == two.read_sum() == (11, 11)
    two.write(7, 0x002, 0x1234)                 # a write of SUM sets it, for both
    one.write(0, 0x100, 1)
    assert one.read_sum() == two.read_sum() == (0x1235, 0x1235)
    chip.drop = (0, 0x101)
    two.write(0, 0x100, [1, 2])
    assert one.read_sum() == (0x1236, 0x1238)


def test_links_with_a_count_of_their_own_do_not_agree_with_the_chip(chip):
    one, two = Link(chip), Link(chip)
    one.write(7, 0x002, 0)
    two.write(0, 0x200, 7)
    assert one.read_sum() == (7, 0)


def test_the_count_of_a_write_that_goes_over_sum(chip):
    port = Link(chip)
    port.write(0, 0x100, 9)
    port.write(7, 0x000, [1, 2, 3, 4])          # ID, SIZE, SUM = 3, HERR
    assert port.read_sum() == (7, 7)


def test_a_write_that_fails_does_not_count(chip):
    port = Link(chip)
    with pytest.raises(LinkError):
        port.write(0, 0, [1, 0x10000])
    assert port.read_sum() == (0, 0)


@pytest.mark.parametrize("call", [
    lambda p: p.write(8, 0, 1),
    lambda p: p.write(0, 0x1000, 1),
    lambda p: p.write(0, 0, [0x10000]),
    lambda p: p.write(0, 0, -1),
    lambda p: p.write(0, 0, []),
    lambda p: p.write(0, 0xFFF, [1, 2]),
    lambda p: p.read(0, 0, 0),
])
def test_what_the_port_cannot_do(call):
    with pytest.raises(LinkError):
        call(Link(Recorder()))


def test_a_transport_that_returns_too_little():
    with pytest.raises(LinkError):
        Link(Recorder(b"")).read(0, 0)


@pytest.mark.parametrize("step", [120, 5_000, 70_000])
@pytest.mark.parametrize("wrap", [0x10000, 0x7FFF0000, 1 << 32])
def test_time_is_right_wherever_the_carry_falls(step, wrap):
    """step: clocks between two words of the port. The last one is a host so slow that the low half wraps between any two."""
    for start in range(wrap - 12 * step, wrap + step, max(step // 7, 1)):
        clock = start

        def transfer(frame):
            nonlocal clock
            address, answer = (frame[0] << 8 | frame[1]) & 0xFFF, bytes(4)
            clock += 2 * step
            for offset in range(len(frame) // 2 - 2):
                value = {isa.sys_address("TIMEL"): clock, isa.sys_address("TIMEH"): clock >> 16}[address + offset]
                answer += (value & 0xFFFF).to_bytes(2, "big")
                clock += step
            return answer

        value = Link(transfer).time(0)
        assert (value - start) % (1 << 32) <= clock - start, (start, value, clock)
