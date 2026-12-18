"""Phase 5B.1: one routing engine per travel profile, and no route for the wrong traveller.

Run with:  py -3.12 -X utf8 -B -m unittest tests.test_osrm_profiles
The engine is a stub: no network, no Docker, nothing is started. tools/osrm_docker.py is only checked with --dry-run, which prints commands.
"""

import io
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("app", "tools"):
    sys.path.insert(0, str(ROOT / sub))

import route_provider as rp  # noqa: E402

A = {"lat": 28.63, "lon": 77.21, "state": "verified"}
B = {"lat": 28.66, "lon": 77.23, "state": "verified"}
ANSWER = {"routes": [{"distance": 5200.0, "duration": 780.0, "geometry": {"coordinates": [[77.21, 28.63], [77.23, 28.66]]}}]}


class Opener:
    def __init__(self):
        self.urls = []

    def open(self, url, timeout=None):
        self.urls.append(url)
        return io.BytesIO(json.dumps(ANSWER).encode())


class TestProfiles(unittest.TestCase):
    def test_a_single_url_is_the_car_engine_only(self):
        o = Opener()
        p = rp.OsrmProvider("http://127.0.0.1:5001", opener=o)
        self.assertEqual(p.describe()["profiles"], ["car"])
        self.assertTrue(p.supports("car"))
        for walker in ("none", "bicycle"):
            self.assertFalse(p.supports(walker))
            leg = p.route(A, B, walker)
            self.assertEqual((leg["status"], leg["km"], leg["minutes"]), ("unavailable", None, None), walker)
            self.assertIn("never substituted", leg["detail"])
        self.assertEqual(o.urls, [], "no request is sent to the car engine for a walker or a cyclist")

    def test_a_car_engine_answers_for_motor_vehicles_and_says_what_it_does_not_model(self):
        o = Opener()
        p = rp.OsrmProvider("http://127.0.0.1:5001", opener=o)
        car = p.route(A, B, "car")
        self.assertEqual((car["status"], car["km"], car["kind"]), ("ok", 5.2, "road"))
        self.assertNotIn("not modelled", car["detail"])
        for vehicle, words in (("van", "van"), ("truck", "goods vehicle"), ("two_wheeler", "motorcycle"), ("auto_rickshaw", "auto-rickshaw")):
            leg = p.route(A, B, vehicle)
            self.assertEqual(leg["status"], "ok", vehicle)
            self.assertIn("not modelled", leg["detail"], vehicle)
            self.assertIn(words, leg["detail"], vehicle)
        self.assertTrue(all(u.startswith("http://127.0.0.1:5001/") for u in o.urls))

    def test_each_profile_goes_to_its_own_engine(self):
        o = Opener()
        p = rp.OsrmProvider(urls={"car": "http://127.0.0.1:5001", "foot": "http://127.0.0.1:5002", "bike": "http://localhost:5003"}, opener=o)
        for vehicle in ("car", "none", "bicycle"):
            self.assertEqual(p.route(A, B, vehicle)["status"], "ok", vehicle)
        self.assertEqual([u.split("/route/")[0] for u in o.urls], ["http://127.0.0.1:5001", "http://127.0.0.1:5002", "http://localhost:5003"])
        self.assertIn("/route/v1/foot/", o.urls[1])
        self.assertIn("/route/v1/bike/", o.urls[2])

    def test_a_profile_without_an_engine_gives_no_route_even_when_others_exist(self):
        o = Opener()
        p = rp.OsrmProvider(urls={"car": "http://127.0.0.1:5001", "foot": "http://127.0.0.1:5002"}, opener=o)
        self.assertEqual(p.route(A, B, "bicycle")["status"], "unavailable")
        self.assertIn("bike", p.route(A, B, "bicycle")["detail"] or "")
        self.assertEqual(o.urls, [])

    def test_an_unknown_profile_a_remote_host_or_nothing_at_all_is_refused(self):
        with self.assertRaises(ValueError):
            rp.OsrmProvider(urls={"hovercraft": "http://127.0.0.1:5001"})
        with self.assertRaises(ValueError):
            rp.OsrmProvider(urls={"foot": "http://router.project-osrm.org"})
        with self.assertRaises(ValueError):
            rp.OsrmProvider(urls={})
        with self.assertRaises(ValueError):
            rp.OsrmProvider()

    def test_the_cache_identity_changes_with_the_engines(self):
        a = rp.OsrmProvider("http://127.0.0.1:5001")
        b = rp.OsrmProvider("http://127.0.0.1:5001", urls={"foot": "http://127.0.0.1:5002"})
        self.assertNotEqual(a.identity(), b.identity())
        self.assertEqual(a.identity(), rp.OsrmProvider("http://127.0.0.1:5001").identity())


class TestEnvironment(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(rp.parse_osrm_urls("car=http://127.0.0.1:5001, FOOT=http://127.0.0.1:5002"), {"car": "http://127.0.0.1:5001", "foot": "http://127.0.0.1:5002"})
        self.assertEqual(rp.parse_osrm_urls(""), {})
        for bad in ("car", "=http://127.0.0.1:5001", "car="):
            with self.assertRaises(ValueError, msg=bad):
                rp.parse_osrm_urls(bad)

    def test_choose_reads_both_variables(self):
        p = rp.choose(False, env={"WARMLINK_OSRM_URLS": "car=http://127.0.0.1:5001,foot=http://127.0.0.1:5002"})
        self.assertIsInstance(p, rp.OsrmProvider)
        self.assertEqual(p.describe()["profiles"], ["car", "foot"])
        q = rp.choose(False, env={"WARMLINK_OSRM_URL": "http://127.0.0.1:5001", "WARMLINK_OSRM_URLS": "bike=http://127.0.0.1:5003"})
        self.assertEqual(q.describe()["profiles"], ["bike", "car"])


class TestDockerHelper(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-X", "utf8", "-B", str(ROOT / "tools" / "osrm_docker.py"), *args, "--dry-run"], capture_output=True, text=True, timeout=60)

    def test_start_binds_to_loopback_only_and_names_its_container(self):
        r = self.run_tool("start", "foot")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("127.0.0.1:5002:5000", r.stdout)
        self.assertIn("warmlink-osrm-foot", r.stdout)
        self.assertNotIn("0.0.0.0", r.stdout)

    def test_prepare_uses_the_profile_of_the_traveller(self):
        out = self.run_tool("prepare", "bike").stdout
        self.assertIn("/opt/bicycle.lua", out)
        self.assertIn("osrm-extract", out)
        self.assertIn("osrm-customize", out)

    def test_stop_only_touches_warmlink_containers(self):
        out = self.run_tool("stop", "car").stdout
        self.assertIn("docker stop warmlink-osrm-car", out)


if __name__ == "__main__":
    unittest.main()
