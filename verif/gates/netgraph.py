"""The connections of a flat netlist of standard cells, read from its text."""
import re

OUTPUTS = {"X", "Y", "Q", "Q_N", "L_HI", "L_LO", "A_DOUT"}
CELL = re.compile(r"^\s*(sg13cmos5l_\w+|RM_IHPSG13_\w+)\s+(\\\S+|\w+)\s*\((.*?)\);", re.M | re.S)
PIN = re.compile(r"\.(\w+)\(\s*([^()]*?)\s*\)")
NET = re.compile(r"\\\S+(?:\s*\[\d+\])?|\w+(?:\[\d+\])?|\d+'[bh]\w+")


class Netlist:
    def __init__(self, path):
        text = path.read_text()
        self.cells, self.driver, self.loads = {}, {}, {}
        for kind, name, body in CELL.findall(text):
            pins = {pin: [" ".join(n.split()) for n in NET.findall(net)] for pin, net in PIN.findall(body)}
            self.cells[name] = (kind, pins)
            for pin, nets in pins.items():
                for net in nets:
                    if pin in OUTPUTS:
                        self.driver[net] = name
                    else:
                        self.loads.setdefault(net, []).append((name, pin))
        self.inputs = set()
        for msb, lsb, name in re.findall(r"^\s*input\s+(?:\[(\d+):(\d+)\]\s*)?(\w+)\s*;", text, re.M):
            self.inputs |= {f"{name}[{i}]" for i in range(int(lsb), int(msb) + 1)} if msb else {name}

    def of_kind(self, pattern):
        return [n for n, (kind, _) in self.cells.items() if re.search(pattern, kind)]

    def pin(self, name, pin):
        return self.cells[name][1][pin][0]

    def source(self, net):
        """Back through buffers, inverters and delays: ("port", bit), ("tie", 0 or 1), ("cell", instance)."""
        while True:
            if net in self.inputs:
                return "port", net
            name = self.driver[net]
            kind, pins = self.cells[name]
            if "tiehi" in kind or "tielo" in kind:
                return "tie", int("tiehi" in kind)
            signals = [p for p in pins if p not in OUTPUTS]
            if signals != ["A"]:
                return "cell", name
            net = pins["A"][0]

    def reached(self, net):
        """Every cell pin that a net drives, through buffers, inverters and delays. Antenna diodes do not count."""
        found = []
        for name, pin in self.loads.get(net, []):
            kind, pins = self.cells[name]
            outputs = [p for p in pins if p in OUTPUTS]
            if "antenna" in kind:
                continue
            if pin == "A" and outputs and len(pins) - len(outputs) == 1:
                found += self.reached(pins[outputs[0]][0])
            else:
                found.append((name, pin))
        return found

    def port_cone(self, net, memo):
        """Input ports that reach a net through combinational cells."""
        if net in self.inputs:
            return {net}
        if net not in memo:
            memo[net] = set()
            name = self.driver.get(net)
            if name:
                kind, pins = self.cells[name]
                if not re.search(r"_df|_dl[hl]|RM_IHPSG", kind):
                    for pin, nets in pins.items():
                        if pin not in OUTPUTS:
                            for n in nets:
                                memo[net] |= self.port_cone(n, memo)
        return memo[net]
