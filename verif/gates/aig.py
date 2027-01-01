"""And-inverter graph: the logic of both sides of equal.py in one place, its simulation with random values, and ABC to prove."""
import random
import subprocess
import tempfile
from pathlib import Path

WIDTH = 1024                                     # random values in one simulation
ALL = (1 << WIDTH) - 1
EXAMPLES = 8                                     # counterexamples of one call


class Aig:
    """A literal is 2 * node, plus 1 if it is inverted. Node 0 is the constant 0, so the literals 0 and 1 are the constants.
    The same gate with the same inputs is made once: two literals that are the same number are the same logic."""

    def __init__(self):
        self.left, self.right, self.made, self.variables = [0], [0], {}, []

    def variable(self):
        self.left.append(-1)
        self.right.append(-1)
        self.variables.append(len(self.left) - 1)
        return 2 * self.variables[-1]

    def both(self, a, b):
        if a > b:
            a, b = b, a
        if a == 0 or a == b ^ 1:
            return 0
        if a == 1 or a == b:
            return b
        if (a, b) not in self.made:
            self.left.append(a)
            self.right.append(b)
            self.made[a, b] = 2 * (len(self.left) - 1)
        return self.made[a, b]

    def either(self, a, b):
        return self.both(a ^ 1, b ^ 1) ^ 1

    def choose(self, select, one, zero):
        return one if one == zero else self.either(self.both(select, one), self.both(select ^ 1, zero))

    def differ(self, a, b):
        odd, a, b = (a ^ b) & 1, a & ~1, b & ~1
        return (self.either(self.both(a, b ^ 1), self.both(a ^ 1, b)) if a != b else 0) ^ odd

    def values(self, seed):
        """Random values for every variable. Some are nearly always 0 or 1, so that a wide condition also happens."""
        draw, chosen = random.Random(seed), {}
        for node in self.variables:
            word = draw.getrandbits(WIDTH)
            for _ in range(draw.choice((0, 0, 1, 3))):
                word &= draw.getrandbits(WIDTH)
            chosen[node] = word ^ (ALL if draw.random() < 0.5 else 0)
        return chosen

    def simulate(self, values):
        """Function that gives the WIDTH values of a literal."""
        word, left, right = [0] * len(self.left), self.left, self.right
        for node in range(1, len(left)):
            a, b = left[node], right[node]
            if a < 0:
                word[node] = values[node]
            else:
                x, y = word[a >> 1], word[b >> 1]
                word[node] = (x ^ ALL if a & 1 else x) & (y ^ ALL if b & 1 else y)
        return lambda literal: word[literal >> 1] ^ (ALL if literal & 1 else 0)

    def cone(self, literals):
        found, todo = set(), [a >> 1 for a in literals]
        while todo:
            node = todo.pop()
            if node not in found:
                found.add(node)
                if self.left[node] >= 0 and node:
                    todo += [self.left[node] >> 1, self.right[node] >> 1]
        return found - {0}

    def write(self, literals, path):
        """AIGER file with these outputs. Returns its variables, in order."""
        nodes = sorted(self.cone(literals))
        inputs = [n for n in nodes if self.left[n] < 0]
        gates = [n for n in nodes if self.left[n] >= 0]
        number = {0: 0} | {n: i for i, n in enumerate(inputs + gates, 1)}
        out = bytearray(f"aig {len(nodes)} {len(inputs)} 0 {len(literals)} {len(gates)}\n".encode())
        out += "".join(f"{2 * number[a >> 1] | a & 1}\n" for a in literals).encode()
        for node in gates:
            low, high = sorted(2 * number[a >> 1] | a & 1 for a in (self.left[node], self.right[node]))
            for step in (2 * number[node] - high, high - low):
                while step > 127:
                    out.append(step & 127 | 128)
                    step >>= 7
                out.append(step)
        path.write_bytes(out)
        return inputs


def abc(commands, cwd):
    return subprocess.run(["yosys-abc", "-q", commands], cwd=cwd, capture_output=True, text=True, errors="replace").stdout


def never(aig, literals):
    """What is known of each literal: "0" if it is 0 for every value of the variables, a counterexample {variable: 0 or 1} if
    it is not, None if ABC gives up or if there were already enough examples."""
    if not literals:
        return []
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        aig.write(literals, work / "all.aig")
        abc("&r all.aig; &fraig -y -C 100000; &w left.aig", work)
        header, *lines = (work / "left.aig").read_bytes().split(b"\n")
        if int(header.split()[4]) != len(literals):
            raise SystemExit("ABC lost outputs")
        answers = ["0" if line == b"0" else None for line in lines[:len(literals)]]
        for i in [i for i, answer in enumerate(answers) if answer is None][:EXAMPLES]:
            inputs = aig.write([literals[i]], work / "one.aig")
            said = abc("read_aiger one.aig; sat -C 1000000; write_cex one.cex", work)
            if "UNSATISFIABLE" in said:
                answers[i] = "0"
            elif (work / "one.cex").exists():
                answers[i] = dict(zip(inputs, map(int, (work / "one.cex").read_text().split()[0])))
                (work / "one.cex").unlink()
    return answers


def also_never(aig, literals):
    """The same proof by another program of ABC, with another solver, for all of them at once."""
    some = 0
    for literal in literals:
        some = aig.either(some, literal)
    if some == 0:
        return True
    with tempfile.TemporaryDirectory() as work:
        aig.write([some], Path(work) / "some.aig")
        return "UNSATISFIABLE" in abc("read_aiger some.aig; iprove", work)
