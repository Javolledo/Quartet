"""A chain of TAPs as IEEE 1149.1 describes it, one clock of TCK at a time. The sessions compare the wires and the driver with it.

Written from the standard alone. It shares nothing with the models in verif/devices or with the examples."""

# state: (next with TMS 0, next with TMS 1)
ARCS = {
    "reset": ("idle", "reset"), "idle": ("idle", "select_dr"),
    "select_dr": ("capture_dr", "select_ir"), "capture_dr": ("shift_dr", "exit1_dr"), "shift_dr": ("shift_dr", "exit1_dr"),
    "exit1_dr": ("pause_dr", "update_dr"), "pause_dr": ("pause_dr", "exit2_dr"), "exit2_dr": ("shift_dr", "update_dr"),
    "update_dr": ("idle", "select_dr"),
    "select_ir": ("capture_ir", "reset"), "capture_ir": ("shift_ir", "exit1_ir"), "shift_ir": ("shift_ir", "exit1_ir"),
    "exit1_ir": ("pause_ir", "update_ir"), "pause_ir": ("pause_ir", "exit2_ir"), "exit2_ir": ("shift_ir", "update_ir"),
    "update_ir": ("idle", "select_dr")}
STATES = tuple(ARCS)


def path(start, goal):
    """The shortest list of TMS levels from one state to another."""
    ways = {start: []}
    queue = [start]
    while goal not in ways:
        state = queue.pop(0)
        for tms, target in enumerate(ARCS[state]):
            if target not in ways:
                ways[target] = ways[state] + [tms]
                queue.append(target)
    return ways[goal]


class Device:
    """registers: {instruction: [width, value, writable]}. Every other instruction is BYPASS. home: the one after a reset."""

    def __init__(self, ir_width, registers, home):
        self.ir_width, self.registers, self.home = ir_width, registers, home
        self.ir = home

    def selected(self):
        return self.registers.get(self.ir, [1, 0, False])

    def capture(self):
        """The bits that Capture-DR loads, from bit 0."""
        width, value = self.selected()[:2]
        return [value >> i & 1 for i in range(width)]

    def update(self, cells):
        """Update-DR."""
        if self.selected()[2]:
            self.selected()[1] = sum(b << i for i, b in enumerate(cells))


class Chain:
    """devices: the one next to TDO first. TDO is what comes out first."""

    def __init__(self, devices, state="reset"):
        self.devices, self.state = devices, state
        self.cells = [[] for _ in devices]
        self.scans, self._scan = [], [state[-2:], 0, 0, 0]       # (ir or dr, bits, in, out), one for each Update
        self.seen = []                          # (state, TMS) of each clock, for the coverage
        self.stuck = None                       # level of TDO if nobody drives it at the end of the chain

    def out(self):
        """What TDO shows before the next rising edge, or None if it is released."""
        if not self.state.startswith("shift"):
            return None
        return self.cells[0][0] if self.stuck is None else self.stuck

    def step(self, tms, tdi=0):
        """One clock. Returns the bit that the controller samples, None outside of Shift."""
        state, column, bit = self.state, self.state[-2:], self.out()
        if state.startswith("capture"):
            self._scan = [column, 0, 0, 0]
            for k, device in enumerate(self.devices):
                self.cells[k] = [int(not i) for i in range(device.ir_width)] if column == "ir" else device.capture()
        elif state.startswith("shift"):
            scan = self._scan
            scan[2] |= tdi << scan[1]
            scan[3] |= (bit or 0) << scan[1]        # a bit that nobody can know is None: see jtag_target
            scan[1] += 1
            for k in range(len(self.devices)):
                enters = self.cells[k + 1][0] if k + 1 < len(self.devices) else tdi
                self.cells[k] = self.cells[k][1:] + [enters]
        self.seen.append((state, tms))
        self.state = ARCS[state][tms]
        if self.state.startswith("update"):
            self.scans.append(tuple(self._scan))
            for cells, device in zip(self.cells, self.devices):
                if column == "ir":
                    device.ir = sum(b << i for i, b in enumerate(cells))
                else:
                    device.update(cells)
        elif self.state == "reset":
            for device in self.devices:
                device.ir = device.home
        return bit

    def walk(self, levels):
        for tms in levels:
            self.step(tms)

    def scan(self, value, width, ir=False):
        """From Run-Test/Idle to Run-Test/Idle. Returns what comes out."""
        out = 0
        self.walk((1, 1, 0) if ir else (1, 0))
        self.step(0 if width else 1)
        for i in range(width):
            out |= self.step(int(i == width - 1), value >> i & 1) << i
        self.walk((1, 0))
        return out
