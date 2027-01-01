"""Random programs: what the analysis of the time says, against the reference model (see README.md).

    python -B verif/timing/check.py [--seed 1] [--programs 300] [--jobs 3] [--stop]
"""

import argparse
import random
import sys
from collections import Counter
from multiprocessing import Pool

import model
import programs

LONGEST = 2048


def shortest(timing, text):
    """The lowest P with which everything is proved, or None."""
    def good(p):
        return timing.analyse(text, defines={"P": p}, examples=False).good()
    low, high = 0, 32
    while not good(high):               # small ones first: a long P makes long loops
        low, high = high, 2 * high
        if high > LONGEST:
            return None
    while high - low > 1:
        middle = (low + high) // 2
        if good(middle):
            high = middle
        else:
            low = middle
    return high


def one(timing, runner, seed, runs, clocks):
    """One random program. Returns what was counted, and the faults: empty if the analysis and the model agree."""
    rng = random.Random(seed)
    text, words, pins = programs.program(rng)
    count, faults = Counter(programs=1), []

    def look(p, many=timing.MANY):
        """many: with a low number the states are joined at once, and the limits are wider but have to hold."""
        kept, timing.MANY = timing.MANY, many
        analysis = timing.analyse(text, defines={"P": p}, examples=False)
        timing.MANY = kept
        runner.load(analysis)
        errors, seen = runner.random(analysis, seed, runs, clocks, words(p), pins)
        found = model.faults(analysis, errors, seen)
        faults.extend("seed %d, P = %d: %s" % (seed, p, fault) for fault in found)
        return analysis, errors, seen

    p = shortest(timing, text)
    if p is None:
        count["never proved"] = 1
        look(rng.randrange(1, LONGEST))
        look(rng.randrange(1, LONGEST), 1)
        return count, faults
    look(p, 1)
    look(rng.randrange(1, p + 1), 1)
    analysis, errors, _ = look(p)               # the last one: the runner keeps it for what follows
    count["proved"] = 1
    if errors & model.LATE_OR_LOST:
        faults.append("seed %d, P = %d: proved, and the model sets ERR to %d" % (seed, p, errors))

    # Is the bound reached? The analysis looks for inputs, and the model has to give the same number with them.
    for check in analysis.checks.values():
        if check.kind == "lost" or check.worst is None:
            continue
        count["bounds"] += 1
        example = analysis.example(check, check.state, check.worst, tries=40)
        if example:
            _, value = runner.replay(example, check)
            if value == check.worst:
                count["exact"] += 1
            else:
                faults.append("seed %d, P = %d: line %d: the example gives %s in the model and not %d"
                              % (seed, p, check.line, value, check.worst))
            continue
        example = analysis.example(check, check.state, check.worst - 3, tries=40)
        if example:
            count["at most 3 clocks loose"] += runner.replay(example, check)[1] >= check.worst - 3

    # One clock less: refused, and when there is an example, the model is late with it.
    if p > 1:
        analysis = timing.analyse(text, defines={"P": p - 1})
        count["one less"] += 1
        if analysis.good():
            faults.append("seed %d: P = %d is refused and then proved" % (seed, p - 1))
        runner.load(analysis)
        late = [check for check in analysis.checks.values() if check.status == timing.LATE]
        for check in late:
            errors, value = runner.replay(check.example, check)
            if check.kind == "lost":
                agree = value is not None and value < 0
            else:
                agree = value == check.example.value or value == model.STALE and check.example.value >= timing.NEVER
            if not agree:
                faults.append("seed %d, P = %d: line %d: the example is not late in the model (%s)"
                              % (seed, p - 1, check.line, value))
        count["one less, late in the model"] += bool(late)
    return count, faults


def part(arguments):
    first, last, runs, clocks, path = arguments
    from quartet import timing
    runner = model.Runner(path)
    total, faults = Counter(), []
    for seed in range(first, last):
        count, found = one(timing, runner, seed, runs, clocks)
        total += count
        faults += found
    runner.close()
    return total, faults


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=1, help="of the first program; the next ones follow")
    parser.add_argument("--programs", type=int, default=300)
    parser.add_argument("--runs", type=int, default=24, help="random runs of each program")
    parser.add_argument("--clocks", type=int, default=6000, help="length of a run")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--stop", action="store_true", help="end at the first part with a fault")
    args = parser.parse_args()
    path = model.compiled()
    size = max(1, min(25, args.programs // args.jobs))
    last = args.seed + args.programs
    parts = [(n, min(n + size, last), args.runs, args.clocks, path) for n in range(args.seed, last, size)]
    total, faults = Counter(), []
    with Pool(args.jobs) as pool:
        for count, found in pool.imap_unordered(part, parts):
            total += count
            faults += found
            if faults and args.stop:
                break
    print("seeds %d to %d: %s" % (args.seed, last - 1, ", ".join("%d %s" % (n, name) for name, n in total.items())))
    for fault in sorted(faults)[:20]:
        print("FAULT " + fault)
    print("%d faults" % len(faults))
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
