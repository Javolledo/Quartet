"""A TAP as the standard describes it, one bit at a time. It shares nothing with the program of the chip."""
COLUMN = {"capture": ("shift", "exit1"), "shift": ("shift", "exit1"), "exit1": ("pause", "update"),
          "pause": ("pause", "exit2"), "exit2": ("shift", "update"), "update": ("idle", "select dr")}
NEXT = {"reset": ("idle", "reset"), "idle": ("idle", "select dr"), "select dr": ("capture dr", "select ir"),
        "select ir": ("capture ir", "reset")}
for _column in ("dr", "ir"):
    for _state, _targets in COLUMN.items():
        NEXT[f"{_state} {_column}"] = tuple(t if " " in t or t == "idle" else f"{t} {_column}" for t in _targets)
STATES = tuple(NEXT)


def bits(value, width):
    return [value >> i & 1 for i in range(width)]


def number(cells):
    return sum(bit << i for i, bit in enumerate(cells))


class SoftTap:
    """registers: {name: (code, width)}. value: what Capture gives. updates: [(name, {value})], one for each Update-DR.

    While the host changes a value, `coming` has the new one, and a Capture may give either. TDO then tells which one it
    was. An Update before that leaves two values that are right."""

    def __init__(self, ir_width, idcode, idcode_code, registers, keep=()):
        self.ir_width, self.registers, self.keep = ir_width, dict(registers), set(keep)
        self.names = {code: name for name, (code, _) in registers.items()}
        self.value = {name: 0 for name in registers}
        self.home = "BYPASS"
        if idcode is not None:
            self.home = "IDCODE"
            self.registers["IDCODE"] = (idcode_code, 32)
            self.names[idcode_code], self.value["IDCODE"] = "IDCODE", idcode
        self.registers["BYPASS"], self.value["BYPASS"] = (None, 1), 0
        self.coming, self.other = {}, None
        self.updates = []
        self.reset()

    def reset(self):
        self.state, self.selected, self.cells, self.out = "reset", self.home, [0], None
        self.other = None

    def rise(self, tms, tdi):
        state, self.state = self.state, NEXT[self.state][tms]
        if state == "capture ir":
            self.cells, self.other = [1] + [0] * (self.ir_width - 1), None
        elif state == "capture dr":
            width = self.registers[self.selected][1]
            self.cells = bits(self.value[self.selected], width)
            self.other = bits(self.coming[self.selected], width) if self.selected in self.coming else None
        elif state.startswith("shift"):
            self.cells = self.cells[1:] + [tdi]
            self.other = self.other and self.other[1:] + [tdi]
        if self.state == "reset":
            self.selected = self.home
        return state

    def fall(self):
        """Returns what TDO shows from here on, None if it is released."""
        if self.state == "update ir":
            self.selected = self.names.get(number(self.cells), "BYPASS")
        elif self.state == "update dr" and self.selected not in ("IDCODE", "BYPASS"):
            self.updates.append((self.selected, {number(self.cells), number(self.other or self.cells)}))
            if self.selected in self.keep:
                self.value[self.selected] = number(self.cells)
        self.out = self.cells[0] if self.state.startswith("shift") else None
        return self.out

    def seen(self, bit):
        """The bit that TDO had. False if it cannot be."""
        if self.other and self.other[0] != self.cells[0]:
            if bit == self.other[0]:
                self.cells = self.other
            self.other = None
        return bit == self.cells[0]
