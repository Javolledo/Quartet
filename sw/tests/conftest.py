import os
import sys

import pytest

SW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SW)

from quartet import isa  # noqa: E402


class FakeChip:
    """The host port as docs/spec.md describes it: memory map, SUM, HERR and write-one-to-clear registers."""

    def __init__(self, n_cluster=1):
        self.memory = {}
        self.sum = 0
        self.herr = 0
        self.n_cluster = n_cluster
        self.id = isa.ID_VALUE
        self.log = []               # (cluster, address, words) of every write
        self.drop = None            # (cluster, address): the next word for it is lost
        self.stuck_run = False      # RUN ignores a write that starts a thread
        self.on_mail = None

    def run(self, cluster=0):
        return self.memory.get((cluster, isa.sys_address("RUN")), 0)

    def __call__(self, data):
        words = [data[i] << 8 | data[i + 1] for i in range(0, len(data), 2)]
        command, words = words[0], words[1:]
        write, cluster, address = command >> 15, command >> 12 & 7, command & 0xFFF
        if not write:
            values = [self.read(cluster, address + i) for i in range(len(words) - 1)]
            reply = [0xDEAD, 0xBEEF] + values       # nothing during the command, one word without meaning
        else:
            self.log.append((cluster, address, list(words)))
            for i, word in enumerate(words):
                self.write(cluster, address + i, word)
            reply = [0] * (len(words) + 1)
        return b"".join(word.to_bytes(2, "big") for word in reply)

    def read(self, cluster, address):
        if cluster == isa.CHIP:
            return {isa.CHIP_ID: self.id, isa.CHIP_SIZE: self.n_cluster, isa.CHIP_SUM: self.sum,
                    isa.CHIP_HERR: self.herr}.get(address, 0)
        return self.memory.get((cluster, address), 0)

    def write(self, cluster, address, word):
        if self.drop == (cluster, address):
            self.drop, self.herr = None, 1
            return
        if cluster == isa.CHIP and address == isa.CHIP_SUM:
            self.sum = word
            return
        self.sum = (self.sum + word) & 0xFFFF
        if cluster == isa.CHIP and address == isa.CHIP_HERR:
            self.herr &= ~word
            return
        if cluster != isa.CHIP and isa.ADDR_PROG <= address < isa.ADDR_END:
            thread = (address - isa.ADDR_PROG) // isa.PAGE_WORDS
            assert not self.run(cluster) >> thread & 1, "program of a running thread written"
        if cluster != isa.CHIP and address in [isa.sys_address(name) for name in ("ERR", "ERR2", "HEV", "FLAGS")]:
            self.memory[cluster, address] = self.memory.get((cluster, address), 0) & ~word
            return
        if cluster != isa.CHIP and address == isa.sys_address("RUN") and self.stuck_run and word:
            return
        self.memory[cluster, address] = word
        if cluster != isa.CHIP and address == isa.sys_address("MAIL") and self.on_mail:
            self.on_mail(self, cluster, word)


@pytest.fixture
def chip():
    return FakeChip()
