"""The words of the SPI port of section 12."""

import pytest

from quartet import link
from quartet.link import Link, LinkError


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
    assert port.read_word(7, 0) == 0x5101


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
