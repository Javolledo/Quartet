"""What the edges of the 1-Wire bus say: which counters of our thermometer they have to move, and whether Linux spoiled an order.
pi/t8a_swap.py uses it on the edges that our chip records, and sim/onewire on those of the simulation.

Two things are kept apart. **predict()** is what our program has to do with these lows, from the constants of its source (examples/linux_board:
ds18b20.s, ds18b20.v and board.py). **spoiled()** is what the data sheet of the DS18B20 lets a master send. A lost order is an excuse only if both
say so: see judge()."""
from collections import namedtuple

CONVERT, READ = 0x44, 0xBE
ORDER, SCRATCHPAD = 80, 72                      # bits of Match ROM, the ROM and a command; bits of the answer to READ
# Our program, in us. DIV: the time of a bit. MID: when it looks at the wire after a fall. Eight DIV of low are a reset. It answers after WAIT, for PRESENCE.
DIV, MID, WAIT, PRESENCE = 48, 30, 30, 3 * 48
RESET = 8 * DIV
NEAR = 1                                        # closer than this to a limit, both answers are right
# The data sheet, in us: a 1 may be low for 15, and a 0 for 120. Linux asks for 6 and 60. Only too long is an excuse, as nothing makes Linux shorter.
ONE_MAX, ZERO_MAX = 15, 120
PAUSE = 100_000                                 # us: what comes after more than this is another order. Linux waits 750 ms for the temperature

# lows: [(fall, rise), ...] in clocks. left_out: [(n, count)]: before low n, `count` ones were not kept. problem: why it proves nothing, or "".
Recording = namedtuple("Recording", "lows left_out problem hz")
State = namedtuple("State", "resets converts reads bits ready busy")        # bits None: deaf until a reset


def order(rom, command):
    """The bits of Match ROM, the ROM and the command, in the order of the wire."""
    return "".join(str(byte >> n & 1) for byte in (0x55, *rom, command) for n in range(8))


def _bit(state, bit, rom):
    """One more bit for the program."""
    bits = state.bits + bit
    if len(bits) < 8 or (len(bits) < ORDER and bits[:8] == order(rom, 0)[:8]):
        return state._replace(bits=bits)
    if len(bits) == 8:                          # another command than Match ROM. Linux sends none of them here
        return state._replace(bits=None)
    return state._replace(bits=None, converts=state.converts + (bits == order(rom, CONVERT)), reads=state.reads + (bits == order(rom, READ)))


def predict(lows, rom):
    """The ways in which (CNT_RESET, CNT_CONV, CNT_READ) may grow with these lows, in us. One way, unless a low is NEAR a limit."""
    states = {State(0, 0, 0, None, float("-inf"), float("-inf"))}
    for fall, rise in lows:
        low, after = rise - fall, set()
        for state in states:
            counted = fall >= state.ready and fall >= state.busy        # its timer began with this low. If not, it may be up to one DIV ahead
            if low >= RESET - (NEAR if counted else DIV + NEAR):
                last = _bit(state, "0", rom) if counted and state.bits is not None else state      # it was a bit before it was a reset
                after.add(last._replace(resets=last.resets + 1, bits="", ready=rise + WAIT + PRESENCE, busy=float("-inf")))
            if low >= RESET + NEAR:
                continue
            if not counted or state.bits is None:
                after.add(state)
                continue
            state = state._replace(busy=fall + DIV)
            if low < MID + NEAR:
                after.add(_bit(state, "1", rom))
            if low > MID - NEAR:
                after.add(_bit(state, "0", rom))
        states = after
    return {state[:3] for state in states}


def answered(lows):
    """Whether the thermometer answers each reset: the bus is low from WAIT to WAIT + PRESENCE after it. Linux may pull in that time too."""
    return all(any(fall <= rise + WAIT + 2 and end >= rise + WAIT + PRESENCE - 2 for fall, end in lows)
               for start, rise in lows if rise - start >= RESET + NEAR)


def orders(recording):
    """The recording in us, one part for each order: [(lows, lows that were only counted), ...]. A new one begins after a pause, or with a long low
    after an answer, when Linux repeats a read at once."""
    found, us = [], 1e6 / recording.hz
    left_out = dict(recording.left_out)
    for n, (fall, rise) in enumerate(recording.lows):
        more = left_out.get(n, 0) if found else 0
        if found:
            found[-1][1] += more
        if not found or fall * us - found[-1][0][-1][1] > PAUSE or more and (rise - fall) * us >= RESET:
            found.append([[], 0])
        found[-1][0].append((fall * us, rise * us))
    if found:
        found[-1][1] += left_out.get(len(recording.lows), 0)
    return [tuple(one) for one in found]


def spoiled(lows, more, rom):
    """(whether the order is good, the excuse or ""). It looks for the first low that the program takes for something else than what Linux had to
    send there. That one has to be longer than the data sheet allows: then Linux spoiled the order."""
    command = READ if len(lows) + more > 2 + ORDER + SCRATCHPAD // 2 else CONVERT
    if lows[0][1] - lows[0][0] < RESET:
        return False, ""
    bits = [(fall, rise - fall) for fall, rise in lows[1:] if fall > lows[0][1] + WAIT + 2]
    want = order(rom, command)
    for n, one in enumerate(want):
        if n == len(bits):
            return False, ""
        low = bits[n][1]
        if low < MID if one == "1" else MID <= low and (low < RESET or n == ORDER - 1):     # after the last bit a reset comes too late
            continue
        name = "bit %d of 0x%02X, a %s, is low for %.1f us" % (n, command, one, low)
        return False, name if low > (ONE_MAX if one == "1" else ZERO_MAX) else ""
    return True, ""


AGREES, DIFFERS, UNKNOWN = "as the edges say", "not as the edges say", "the edges cannot tell"


def judge(recording, counters, rom):
    """(AGREES, DIFFERS or UNKNOWN, the excuses). counters: how much the three grew while it was recorded. There are excuses only if the counters
    agree, and every order that the chip did not carry out was spoiled by Linux."""
    parts = orders(recording)
    if recording.problem or not parts or parts[0][0][0][1] - parts[0][0][0][0] < RESET:       # it began in the middle of something
        return UNKNOWN, []
    lows = [low for part, _ in parts for low in part]
    if tuple(counters) not in predict(lows, rom) or not answered(lows):
        return DIFFERS, []
    bad = [why for good, why in (spoiled(part, more, rom) for part, more in parts) if not good]
    return AGREES, bad if all(bad) else []
