"""The bitstreams that the tests may meet: the one place that has their SHA-256 and their clock. T0 loads nothing that is
not here, and nothing that is held."""
from typing import NamedTuple


class Bitstream(NamedTuple):
    name: str
    sha256: str
    hz: int                                     # clock of the chip
    held: str = ""                              # why it must not be loaded yet. Empty: it may


TABLE = (
    Bitstream("quartet-acorn-d40-s3.bit", "f34b41ecb4ba4e00380b6462fbbe83bde203ea21e5d4f7cd655a4c35cb06bc02", 30_000_000),
    Bitstream("quartet-acorn-flash-d40-s1.bit", "cb5ace2b942b26ebd218bbe423412d938a183583ae90a5eba7396003d4528058",
              30_000_000),
    Bitstream("quartet-acorn-vivado-d20-base.bit", "1ea74a464bb140de956c2439738b19a2d9aa977fe1dfd095dd87a468c575d76f",
              60_000_000),                      # its guard was read by a second reader, with three conditions: 60MHZ.md
)


def find(digest):
    """The bitstream with this SHA-256, or None."""
    return next((one for one in TABLE if one.sha256 == digest), None)
