"""Tests built on a frozen demonstration world must give the same answers whatever the date and time of day they are run.

Each case runs the privacy and journey tests that were once sensitive to the machine clock in a fresh process whose clock reads a different
moment (see tests/__init__.py, WARMLINK_TEST_WALLCLOCK): in the small hours, at midday, in the evening, on a day other than the frozen
one and in another year. Run with:  py -3.12 -X utf8 -B -m unittest tests.test_wallclock_independence
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MOMENTS = [
    "2026-12-18T00:20:00+05:30",   # just after midnight on the frozen day
    "2026-12-18T11:00:00+05:30",   # the frozen moment itself
    "2026-12-18T23:45:00+05:30",   # late evening (when the original failure showed)
    "2027-01-09T04:05:00+05:30",   # three weeks later, before dawn
    "2028-02-29T15:30:00+05:30",   # a leap day, two years later
]
TESTS = ["tests.test_multistop.TestVolunteerViewAndPrivacy", "tests.test_multistop.TestGateAndManualVerification"]
# the Phase 5B.2 world (one-time codes, concurrent approvals, dispatch, atomic claims) is heavier, so it runs at two machine times
HEAVY = ["tests.test_phase5b2.DemoWorld"]
HEAVY_MOMENTS = [MOMENTS[0], MOMENTS[2]]


class WallClockIndependence(unittest.TestCase):
    def run_at(self, moment, tests=None):
        env = {**os.environ, "WARMLINK_TEST_WALLCLOCK": moment, "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "unittest", *(tests or TESTS)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, f"machine clock {moment}\n{done.stderr[-3000:]}")
        self.assertIn("OK", done.stderr.splitlines()[-1])

    def test_the_machine_clock_really_is_shifted_in_the_child_process(self):
        env = {**os.environ, "WARMLINK_TEST_WALLCLOCK": MOMENTS[3]}
        code = "import tests, datetime; print(datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).isoformat()[:13])"
        out = subprocess.run([sys.executable, "-X", "utf8", "-B", "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "2027-01-09T04", out.stderr)

    def test_at_each_machine_time(self):
        for moment in MOMENTS:
            with self.subTest(clock=moment):
                self.run_at(moment)

    def test_the_approval_and_delivery_world_at_two_machine_times(self):
        for moment in HEAVY_MOMENTS:
            with self.subTest(clock=moment):
                self.run_at(moment, HEAVY)


if __name__ == "__main__":
    unittest.main()
