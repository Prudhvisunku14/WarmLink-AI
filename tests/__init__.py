"""Tests run with the estimate provider unless a test asks for the road network: results must not depend on whether a
road graph file happens to exist on the machine.

Setting WARMLINK_TEST_WALLCLOCK to an ISO date and time (for example 2027-03-02T03:15:00+05:30) makes the machine clock of the
whole test process read that moment, running on from it. tests/test_wallclock_independence.py uses this to prove that tests built on a
frozen demonstration world do not depend on the date or time of day they are run."""

import os

os.environ.setdefault("WARMLINK_ROUTING", "estimate")

_SHIFT = os.environ.get("WARMLINK_TEST_WALLCLOCK")
if _SHIFT:
    import datetime as _dt
    import time as _time

    _real = _dt.datetime
    _target = _real.fromisoformat(_SHIFT)
    _offset = _target - _real.now(_target.tzinfo)

    class _ShiftedDatetime(_real):
        @classmethod
        def now(cls, tz=None):
            moment = _real.now(_dt.timezone.utc) + _offset
            return moment.astimezone(tz) if tz else moment.astimezone().replace(tzinfo=None)

        @classmethod
        def today(cls):
            return cls.now()

    _dt.datetime = _ShiftedDatetime
    _real_time = _time.time
    _time.time = lambda: _real_time() + _offset.total_seconds()
