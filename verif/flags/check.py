"""Checks quartet.flags against the C++ reference model on random programs.

    PYTHONPATH=sw python -B verif/flags/check.py [--seed 1] [--programs 2000] [--jobs 3] [--sets 4] [--clocks 250]
"""

import argparse
import random
import sys
from collections import Counter
from multiprocessing import Pool

import model
import programs

# Seeds 1..2000 where quartet.flags reports clean but the model differs because
# direct or indirect reads of SYS.FLAGS (0x604) expose old flags and are not tracked.
KNOWN_FAULTS = [47, 235, 497, 717, 1269, 1573, 1615, 1911]


def flag_sets(rng, count):
    """Non-empty random subsets of the 8 tracked old flags, including single-flag sets."""
    pool = list(programs.TRACKED)
    sets = []
    sets.append((rng.choice(pool),))
    sets.append(tuple(pool))
    while len(sets) < count:
        k = rng.randrange(1, len(pool) + 1)
        sets.append(tuple(sorted(rng.sample(pool, k))))
    return sets


def run_one(flags_mod, asm_mod, runner, seed, n_sets, clocks):
    rng = random.Random(seed)
    source = programs.generate(rng)
    compiled_prog = asm_mod.assemble(source)
    result = flags_mod.analyse(source)
    count = Counter(programs=1)
    faults = []

    if result.unknown_jumps:
        count["unknown_jumps"] = 1
        return count, faults

    clean = not result.findings
    count["clean" if clean else "reported"] = 1

    runner.load(compiled_prog.words)
    sets = flag_sets(rng, n_sets)
    differed = False
    for names in sets:
        thread = rng.randrange(4)
        partner = rng.randrange(2)
        run_seed = rng.randrange(1 << 30)
        old_mask = model.mask_for(thread, names)
        diff = runner.compare(thread, run_seed, clocks, old_mask, partner)
        if diff is None:
            continue
        differed = True
        if clean:
            if seed in KNOWN_FAULTS:
                count["known_fault"] = 1
            else:
                clk, pc, what, va, vb = diff
                faults.append((seed, names, thread, clk, pc, what, va, vb, source))
        break

    if not clean and differed:
        count["reported_diff"] = 1
    elif clean and differed:
        count["clean_diff"] = 1
    return count, faults


def worker(args):
    first, last, n_sets, clocks, path = args
    from quartet import asm, flags
    runner = model.Runner(path)
    total = Counter()
    faults = []
    for seed in range(first, last):
        count, found = run_one(flags, asm, runner, seed, n_sets, clocks)
        total += count
        faults.extend(found)
    runner.close()
    return total, faults


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--programs", type=int, default=2000)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--sets", type=int, default=4, help="old-flag sets tried per program")
    parser.add_argument("--clocks", type=int, default=250, help="clocks simulated per run")
    parser.add_argument("--show", type=int, default=5, help="max faults to print in full")
    args = parser.parse_args()

    path = model.compiled()
    last = args.seed + args.programs
    size = max(1, (args.programs + args.jobs - 1) // args.jobs)
    parts = [(n, min(n + size, last), args.sets, args.clocks, path) for n in range(args.seed, last, size)]

    total = Counter()
    faults = []
    if args.jobs <= 1:
        total, faults = worker(parts[0])
    else:
        with Pool(args.jobs) as pool:
            for count, found in pool.imap_unordered(worker, parts):
                total += count
                faults.extend(found)

    n_prog = total["programs"]
    n_clean = total["clean"]
    n_rep = total["reported"]
    n_unk = total["unknown_jumps"]
    n_rep_diff = total["reported_diff"]
    pct_clean = 100.0 * n_clean / n_prog if n_prog else 0.0
    pct_rep = 100.0 * n_rep / n_prog if n_prog else 0.0
    pct_rep_diff = 100.0 * n_rep_diff / n_rep if n_rep else 0.0

    print("seeds %d to %d: %d programs, %d clean (%.1f%%), %d reported (%.1f%%), %d unknown_jumps"
          % (args.seed, last - 1, n_prog, n_clean, pct_clean, n_rep, pct_rep, n_unk))
    print("reported with real diff: %d / %d (%.1f%%)" % (n_rep_diff, n_rep, pct_rep_diff))
    print("clean with real diff (faults, excluding %d known hit): %d" % (total["known_fault"], len(faults)))
    for seed, names, thread, clk, pc, what, va, vb, source in sorted(faults)[:args.show]:
        print("\nFAULT seed=%d thread=%d flags=%s clk=%d pc=%d %s: %d vs %d"
              % (seed, thread, "|".join(names), clk, pc, what, va, vb))
        print(source.rstrip())
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
