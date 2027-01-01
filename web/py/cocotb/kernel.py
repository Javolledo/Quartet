# SPDX-License-Identifier: Apache-2.0
"""Time, wires and tasks. Time is in picoseconds, and the clock of the chip has edges every 50000/3 of them."""
from collections import deque
import heapq

WIRES = ("uio0", "uio1", "uio2", "uio3", "uio4", "uio5", "uio6", "uio7", "ui3", "ui4", "ui5", "ui6", "ui7",
         "uo0", "uo1", "uo4", "uo5", "uo6", "uo7")          # as in chip.cpp
TIDY = 64                                       # waits that lost a First stay in the list of a wire, up to this many


def time_of(clock):
    return (clock * 50000 + 1) // 3


class _Wait:
    """One task that waits for one of several things. Only the first one counts."""
    __slots__ = ("task",)

    def __init__(self, task):
        self.task = task

    def fire(self, trigger):
        task, self.task = self.task, None
        if task:
            kernel.ready.append((task, trigger))


class Task:
    def __init__(self, coroutine):
        self.coroutine, self.finished, self.value, self.error = coroutine, False, None, None
        self.wait, self.joined = None, []

    def done(self):
        return self.finished

    def cancel(self):
        if not self.finished:
            if self.wait:
                self.wait.task = None
            self.coroutine.close()
            self._end()

    def _end(self, value=None, error=None):
        self.finished, self.value, self.error = True, value, error
        for wait in self.joined:
            wait.fire(self)
        if error and not self.joined:
            kernel.failures.append(error)

    def step(self, trigger):
        if self.finished:
            return
        try:
            wanted = self.coroutine.send(trigger)
        except StopIteration as stop:
            self._end(stop.value)
        except Exception as error:              # of a device: the page shows it and the rest goes on
            self._end(error=error)
        else:
            self.wait = _Wait(self)
            wanted.arm(self.wait)

    def arm(self, wait):
        if self.finished:
            wait.fire(self)
        else:
            self.joined.append(wait)

    def __await__(self):
        yield self
        if self.error:
            raise self.error
        return self.value


class Kernel:
    def connect(self, chip):
        """chip: the functions of worker.js. Called at each power-up."""
        self.chip = chip
        self.now = self.clock = self.order = self.levels = self.watched = 0
        self.ready, self.timers = deque(), []
        self.waits = [[] for _ in WIRES]
        self.failures = []
        self._take(chip.run(0, 0))

    def start_soon(self, coroutine):
        task = Task(coroutine)
        self.ready.append((task, None))
        return task

    def at(self, ps, wait, trigger):
        self.order += 1
        heapq.heappush(self.timers, (ps, self.order, wait, trigger))

    def on_edge(self, wire, level, wait, trigger):
        waits = self.waits[wire]
        if len(waits) > TIDY:
            waits[:] = [entry for entry in waits if entry[1].task]
        waits.append((level, wait, trigger))
        self.watched |= 1 << wire

    def drive(self, device, wire, level, on):
        self._take(self.chip.drive(device, wire, level, on))

    def _take(self, packed):
        """New levels of the wires, and the clock above them. Wakes who waits for an edge."""
        self.clock, levels = divmod(int(packed), 1 << len(WIRES))
        moved, self.levels = (self.levels ^ levels) & self.watched, levels
        while moved:
            bit = moved & -moved
            moved ^= bit
            wire = bit.bit_length() - 1
            level = levels >> wire & 1
            waits, self.waits[wire] = self.waits[wire], []
            self.watched &= ~bit
            for entry in waits:
                if entry[0] is None or entry[0] == level:
                    entry[1].fire(entry[2])
                elif entry[1].task:
                    self.waits[wire].append(entry)
                    self.watched |= bit

    def run(self, until):
        """Goes on to this time."""
        ready, timers = self.ready, self.timers
        while True:
            while ready:
                task, trigger = ready.popleft()
                task.step(trigger)
            while timers and not timers[0][2].task:
                heapq.heappop(timers)
            ps = min(timers[0][0], until) if timers else until
            clock = (3 * ps + 1) // 50000               # the last edge of the clock that is not after ps
            if clock > self.clock:
                self._take(self.chip.run(clock, self.watched))
                if ready:
                    self.now = max(self.now, time_of(self.clock))
                    continue
                if self.clock < clock:
                    continue
            self.now = ps
            if not (timers and timers[0][0] <= ps):
                return
            while timers and timers[0][0] <= ps:
                _, _, wait, trigger = heapq.heappop(timers)
                wait.fire(trigger)


kernel = Kernel()


class Level(int):
    is_resolvable = True


LEVELS = Level(0), Level(1)


class Wire:
    """What common.Pin calls a wire: it has a value."""

    def __init__(self, name):
        self._path, self.number = name, WIRES.index(name)

    @property
    def value(self):
        return LEVELS[kernel.levels >> self.number & 1]


class _Field:
    def __init__(self, driver, value):
        self.driver, self._value = driver, value

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        if value != self._value:
            self._value = value
            self.driver.update()


class Driver:
    """And this is its driver: a level and an enable."""

    def __init__(self, device, wire):
        self.device, self.number = device, wire.number
        self.out, self.en = _Field(self, 1), _Field(self, 0)

    def update(self):
        kernel.drive(self.device, self.number, self.out._value, self.en._value)
