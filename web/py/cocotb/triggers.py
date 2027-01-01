# SPDX-License-Identifier: Apache-2.0
from .kernel import kernel
from .simtime import UNITS


class Trigger:
    def __await__(self):
        return (yield self)                     # what has fired: itself, or the one of First


class Timer(Trigger):
    def __init__(self, time, unit="step"):
        self.ps = max(round(time * UNITS[unit]), 1)

    def arm(self, wait):
        kernel.at(kernel.now + self.ps, wait, self)


class _Edge(Trigger):
    level = None                                # None: both edges

    def __init__(self, wire):
        self.wire = wire

    def arm(self, wait):
        kernel.on_edge(self.wire.number, self.level, wait, self)


class ValueChange(_Edge):
    pass


class RisingEdge(_Edge):
    level = 1


class FallingEdge(_Edge):
    level = 0


class First(Trigger):
    def __init__(self, *triggers):
        self.triggers = triggers

    def arm(self, wait):
        for trigger in self.triggers:
            trigger.arm(wait)
