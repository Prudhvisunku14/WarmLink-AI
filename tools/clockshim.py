"""Run run.py with the process clock reading a chosen moment (and running on from it).

    py -3.12 -X utf8 tools/clockshim.py 2026-12-18T11:00:00+05:30 run.py --demo --port 8099 ...

Only for tests and checks. The demonstration world is built for the moment "now", and pickup windows, shift hours and deadlines follow it,
so which volunteers have a trip and which pickups are open depends on the time of day the world is built. A browser check that must give
the same answer at any hour starts its server through this, so the server always builds and serves the world as it is at 11:00 IST.
Nothing in the application imports this file, and the real clock is untouched outside the process it starts."""

import datetime as _dt
import runpy
import sys
import time as _time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def install(moment):
    real = _dt.datetime
    target = real.fromisoformat(moment)
    offset = target - real.now(target.tzinfo)

    class Shifted(real):
        @classmethod
        def now(cls, tz=None):
            at = real.now(_dt.timezone.utc) + offset
            return at.astimezone(tz) if tz else at.astimezone().replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.now()

    _dt.datetime = Shifted
    clock = _time.time
    _time.time = lambda: clock() + offset.total_seconds()


def today_at_eleven():
    """11:00 IST on the machine's current date in India."""
    ist = _dt.timezone(_dt.timedelta(hours=5, minutes=30))
    return _dt.datetime.now(ist).replace(hour=11, minute=0, second=0, microsecond=0).isoformat()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: clockshim.py ISO-MOMENT SCRIPT [ARGS...]")
    install(sys.argv[1])
    script = Path(sys.argv[2])
    script = script if script.is_absolute() else HERE.parent / script
    sys.argv = [str(script), *sys.argv[3:]]
    sys.path.insert(0, str(script.parent))
    runpy.run_path(str(script), run_name="__main__")
