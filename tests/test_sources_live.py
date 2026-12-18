"""Opt-in checks against the real public sources. Skipped unless WARMLINK_LIVE=1.

PowerShell:  $env:WARMLINK_LIVE="1"; py -3.12 -m unittest tests.test_sources_live -v
Nothing is stored; the operational board is not opened.
"""

import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from feeds import IST, expected_latest_night, fetch, parse  # noqa: E402
from monitoring import analyse  # noqa: E402


@unittest.skipUnless(os.environ.get("WARMLINK_LIVE") == "1", "set WARMLINK_LIVE=1 to contact the real sources")
class LiveSources(unittest.TestCase):
    def test_dusib(self):
        now = datetime.now(IST)
        snap = parse("shelter", fetch("shelter", now), now)
        self.assertGreaterEqual(len(snap["shelters"]), 10)
        self.assertGreaterEqual(len(snap["nights"]), 8)
        latest = datetime.fromisoformat(snap["latest_night"]).date()
        self.assertLessEqual(latest, now.date())
        self.assertGreaterEqual(latest, expected_latest_night(now) - timedelta(days=3), "report looks stale")
        failed = [c for c in snap["checks"] if c["ok"] is False]
        self.assertEqual(failed, [], failed)
        a = analyse(snap)
        print(f"\n  DUSIB: {len(snap['shelters'])} shelters, latest night {snap['latest_night']}, "
              f"{a['counts']['reported']} reported, {a['counts']['tier1']} contact first")

    def test_open_meteo(self):
        now = datetime.now(IST)
        w = parse("weather", fetch("weather", now), now)
        self.assertEqual(len(w["night"]["hours"]), 12)
        print(f"\n  Open-Meteo: night {w['night']['start']} to {w['night']['end']}, "
              f"apparent low {w['night']['min_apparent_c']} C")


if __name__ == "__main__":
    unittest.main()
