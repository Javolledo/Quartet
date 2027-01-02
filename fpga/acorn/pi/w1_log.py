"""What a recording of the 1-Wire bus shows: was there a good Convert T for our thermometer? It knows nothing of the chip or its
counters, only the times of the data sheet of the DS18B20. pi/t8a_swap.py uses it on the recording of the Pi, and
sim/onewire on the exact edges of the simulation.

A recording is a list of (before, after, level): the wire got this level between these two times, in ns. They are the last
look with the old level and the first one with the new. `blind` are the times (before, after) between two looks that are so far apart
that a whole pulse fits in between."""
US = 1000
BLIND = 5 * US                                  # the shortest pulse that Linux makes is 6 us
RESET = 480 * US
PRESENCE = 500 * US                             # Linux waits 70 us and 1 ms after a reset: a pulse before this is the presence
ONE = 15 * US                                   # a low of up to this is a 1 for every DS18B20
ZERO, ZERO_MAX = 55 * US, 120 * US              # and one between these two a 0. The data sheet says 60: 5 less, as Linux counts 60 with another clock
SLOT = 60 * US                                  # the shortest bit
ZERO_SEEN = 45 * US                             # two looks may take 15 us off a pulse that Linux never makes shorter than 60
CONVERT, READ, SCRATCHPAD = 0x44, 0xBE, 72   # and the bits of the answer to READ
SEARCH = "00001111"                             # 0xF0 on the wire
GOOD, SPOILED, UNKNOWN = "good", "spoiled", "unknown"


def bit(low):
    """'1', '0', '-' for a low that the data sheet does not allow, or '?' if the recording cannot tell. low: (least, most)."""
    least, most = low
    if most <= ONE:
        return "1"
    if least >= ZERO_SEEN and most >= ZERO and most <= ZERO_MAX:
        return "0"
    if least > ZERO_MAX or (least > ONE and most < ZERO):
        return "-"
    return "?"


def resets(edges):
    """The recording, cut at each reset: [(its start, [(start of the low, (least, most)), ...]), ...]. The presence is left out."""
    found, fall = [], None
    for before, after, level in edges:
        if not level:
            fall = before, after
        elif fall:
            low = max(0, before - fall[1]), after - fall[0]
            if low[1] >= RESET:
                found.append((fall[0], []))
                release = after
            elif found and (found[-1][1] or fall[0] - release > PRESENCE):
                found[-1][1].append((fall[0], low))
            fall = None
    return found


def order(rom, command):
    """The bits of Match ROM, the ROM and the command, in the order of the wire."""
    return "".join(str(byte >> n & 1) for byte in (0x55, *rom, command) for n in range(8))


def verdict(got, want):
    """One order with the bits `got`, against the right ones."""
    if "-" in got or any(a != b for a, b in zip(got, want) if a != "?"):
        return SPOILED
    return UNKNOWN if "?" in got else GOOD


def within(got, want):
    """Whether `got` can be `want` with some bits not seen."""
    rest = iter(want)
    return all(any(a in (b, "?") for b in rest) for a in got)


def converts(edges, blind, rom):
    """Each try of Linux to send Convert T: [(verdict, why), ...]. Searches and reads of the scratchpad are not tries. A
    low of more than 480 us in the middle of an order is a reset for every thermometer, and cuts the order in two: both are spoiled.

    A blind moment hides bits or joins two, and never makes one. So with all 80 bits nothing is missing, as Linux never sends more, and
    what is left of a good order still fits into it."""
    want, found = order(rom, CONVERT), []
    for start, slots in resets(edges):
        if not slots:
            continue
        unseen = [(a, b) for a, b in blind if start < b and a < slots[-1][0] + 2 * ZERO_MAX]
        bits = "".join(bit(low) for _, low in slots)
        if len(bits) != len(want):                              # a blind moment inside a low may have joined two
            bits = "".join("?" if any(at < a and b < at + low[1] for a, b in unseen) else one for one, (at, low) in zip(bits, slots))
        hidden = sum((b - a) // SLOT + 1 for a, b in unseen)
        if verdict(bits[:8], SEARCH) == GOOD or len(bits) > len(want) + SCRATCHPAD // 2:
            continue
        if len(bits) + hidden >= len(want) + SCRATCHPAD or any(b - a > RESET * 3 // 4 for a, b in unseen):    # a whole reset, too
            found.append((UNKNOWN, "%d bits, and %d may be hidden" % (len(bits), hidden)))
        elif len(bits) == len(want):
            what = verdict(bits, want)
            wrong = sorted((a == "?", n) for n, (a, b) in enumerate(zip(bits, want)) if a != b)
            found.append((what, "" if what == GOOD else "bit %d of %d, which is a %s, is low for %.0f to %.0f us" % (
                wrong[0][1], len(want), want[wrong[0][1]], *(t / US for t in slots[wrong[0][1]][1]))))
        elif hidden and within(bits, want):
            found.append((UNKNOWN, "%d bits, and %d may be hidden" % (len(bits), hidden)))
        else:
            bad = ["%.0f to %.0f us" % (low[0] / US, low[1] / US) for one, (_, low) in zip(bits, slots) if one == "-"]
            found.append((SPOILED, "%d bits instead of %d, and low for %s" % (len(bits), len(want), ", ".join(bad) or "as long as a bit")))
    return found
