#!/usr/bin/env python3
"""Is the crossbar good, or only good for these functions? Exchanges at random the input signals of every function and places it again.
The result means nothing as a protocol, but it asks the crossbar for combinations of signals that nobody looked at when it was chosen.

Usage: shuffle.py structure [structure ...]
"""
import concurrent.futures
import random
import sys

import compile as compiler
import mapper
import placer
import structure

TIMES = 3


def job(name, turn, texts):
    rng = random.Random(f"{name}{turn}")
    inputs = dict(mapper.INPUTS)
    pins = [k for k in inputs if k[0] not in ("pin", "pin_q")]       # pins 0 and 1 stay with their delayed copies
    numbers = [inputs[k] for k in pins]
    rng.shuffle(numbers)
    mapper.INPUTS = inputs | dict(zip(pins, numbers))
    compiler._mapped.cache_clear()
    out = []
    for text in texts:
        try:
            compiler.compile_function(name, structure.parse(text), 4)
            out.append(True)
        except (mapper.NoFit, placer.Unplaceable, placer.TimedOut):
            out.append(False)
    mapper.INPUTS = inputs
    return out


def main():
    texts, names = sys.argv[1:], compiler.functions()
    with concurrent.futures.ProcessPoolExecutor(5) as pool:
        jobs = [pool.submit(job, n, t, texts) for n in names for t in range(TIMES)]
        rows = [j.result() for j in jobs]
    for text, column in zip(texts, zip(*rows)):
        print(f"{sum(column)} of {len(column)}  {text}")


if __name__ == "__main__":
    main()
