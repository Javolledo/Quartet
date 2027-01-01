"""The decoder dcf77 of sigrok reads the minutes that the chip sends and the ones that it receives, with the seconds of the real thing."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from drawn import Case, main                            # noqa: E402
from traffic import MINUTES                             # noqa: E402


def read(names):
    """What belongs to whole minutes: from the first start of a minute on, without the numbers of the days and months in words."""
    return [name.split(" (")[0] if name[:3] in ("Day", "Mon") else name for name in names]


WANT = []
for when, civil, call in MINUTES:
    WANT += ["Start of minute (always 0)", f"Special bits: {civil:014b}", "Call bit: " + ("set" if call else "not set"),
             "Summer time announcement: not active", "CEST: not in effect", "CET: in effect", "Leap second announcement: not active",
             "Start of encoded time (always 1)", f"Minutes: {when.minute}", "Minute parity: OK", f"Hours: {when.hour}",
             "Hour parity: OK", f"Day: {when.day}", f"Day of week: {when.isoweekday()}", f"Month: {when.month}",
             f"Year: {when.year % 100}", "Date parity: OK"]

SHOW = ("dcf77=start-of-minute:special-bit:call-bit:summer-time:cest:cet:leap-second:start-of-time:minute:minute-parity:hour:hour-parity"
        ":day:day-of-week:month:year:date-parity:warning")
BAD = {"pin": "data", "ref": "data", "edge": 2 * 30, "offset_ns": 100_000_000, "duration_ns": 90_000_000}

if __name__ == "__main__":
    main(HERE, [Case("chip_sends", {"data": 0}, "dcf77:data=data", SHOW, read, WANT, BAD, 100_000, complaints=("invalid", "!=")),
                Case("chip_receives", {"data": 0}, "dcf77:data=data", SHOW, read, WANT, BAD, 100_000, complaints=("invalid", "!="))])
