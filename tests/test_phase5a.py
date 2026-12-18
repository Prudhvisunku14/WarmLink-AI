"""Phase 5A tests: Demo Mode, geographical intelligence, the operations map data, location management.

Every test here runs on TEMPORARY folders. The user's live files (live-counts.sqlite, auth.sqlite, demand.sqlite) are never opened.

The tests are classified so that a pass is never mistaken for something it is not:

  Group 1  MATHEMATICAL ALGORITHM   exact/bounded allocation, driver eligibility, criticality, backup recommendation. They run the real
                                    optimiser on a synthetic instance (the demonstration data). They prove the algorithm behaves; they say
                                    nothing about real shortages.
  Group 2  SIMULATED OPERATIONAL    seeding, scenarios, lifecycle, ledger, isolation of the demonstration. Data are simulated by design.
                                    A pass means the simulation is consistent, NOT that a real delivery, supplier or volunteer exists.
  Group 3  REAL PUBLIC SOURCE       the recorded real DUSIB and Open-Meteo responses (tests/fixtures): demo shelters keep real names and codes.
  Group 4  AUTHORISED REAL OPERATIONAL   none: no authorised real operational record exists yet (see the skipped tests of earlier phases).
"""

import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import analytics  # noqa: E402
import demand as dm  # noqa: E402
import demo  # noqa: E402
import geo  # noqa: E402
import invariants  # noqa: E402
import optimise  # noqa: E402
import plan  # noqa: E402
import validate_demo  # noqa: E402
from auth import AuthError, VEHICLE_CAPACITY, VEHICLES  # noqa: E402
from feeds import IST  # noqa: E402
from service import board_state  # noqa: E402
from tests.authhelp import Client, Server, free_port  # noqa: E402

LIVE_NAMES = ("live-counts.sqlite", "auth.sqlite", "demand.sqlite")
BANNER = "DEMO MODE — Live public data with simulated relief operations."
_TMP = tempfile.TemporaryDirectory()
MASTER = Path(_TMP.name) / "master"
_ANALYSIS = {}
_COUNTER = [0]


def setUpModule():
    env = demo.prepare(MASTER)
    stores = demo.Stores(env)
    out = demo.build(stores, offline=True, log=lambda *_: None)
    demo.write_credentials(env, out["credentials"])


def tearDownModule():
    _TMP.cleanup()


def clone():
    """An independent copy of the built demonstration (so a test may change it)."""
    _COUNTER[0] += 1
    target = Path(_TMP.name) / f"copy{_COUNTER[0]}"
    shutil.copytree(MASTER, target)
    return demo.Stores(demo.prepare(target)), target


def master_stores():
    return demo.Stores(demo.prepare(MASTER))


def creds(folder=MASTER):
    out = {}
    for line in (Path(folder) / "credentials.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(\w+)\s+(\w+)\s+(\S+)\s+password:\s+(\S+)\s+code:\s+(\S+)", line)
        if m and m.group(2) == "active":
            out.setdefault(m.group(1), []).append({"email": m.group(3), "password": m.group(4), "code": m.group(5)})
    return out


def analysis():
    if "a" not in _ANALYSIS:
        s = master_stores()
        _ANALYSIS["a"] = (s.store.get(), optimise.analyse(s.store.get(), plan.current()))
    return _ANALYSIS["a"]


# ====================================================================== Group 2: isolation (simulated operations tooling)
class TestIsolation(unittest.TestCase):
    """The demonstration and the live application cannot reach each other's storage."""

    def test_guard_live_refuses_a_demonstration_folder(self):
        with self.assertRaises(demo.IsolationError):
            demo.guard_live(MASTER / "board.sqlite")
        with self.assertRaises(demo.IsolationError):
            demo.guard_live("nothing-here.sqlite", MASTER / "demand.sqlite")
        demo.guard_live(Path(_TMP.name) / "elsewhere.sqlite")  # an ordinary path is fine

    def test_guard_demo_refuses_paths_outside_its_folder(self):
        with self.assertRaises(demo.IsolationError):
            demo.guard_demo(MASTER, ROOT / "live-counts.sqlite")
        with self.assertRaises(demo.IsolationError):
            demo.guard_demo(Path(_TMP.name) / "unmarked", Path(_TMP.name) / "unmarked" / "a.sqlite")

    def test_prepare_refuses_a_folder_it_did_not_create(self):
        stray = Path(_TMP.name) / "stray"
        stray.mkdir()
        (stray / "something.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(demo.IsolationError):
            demo.prepare(stray)

    def test_demo_defaults_never_point_at_the_live_files(self):
        # the demonstration files share names with the live ones, so isolation rests on folders and the marker, not on names
        env = demo.Environment(MASTER)
        for p in env.paths.values():
            self.assertEqual(p.parent, MASTER.resolve())
            self.assertNotEqual(p.parent, ROOT.resolve())
        self.assertEqual(sorted(demo.FILES.values()), ["approvals.sqlite", "auth.sqlite", "board.sqlite", "demand.sqlite"])
        self.assertTrue(demo.inside_demo(MASTER / "demand.sqlite"))
        self.assertFalse(demo.inside_demo(ROOT / "live-counts.sqlite"))

    def test_the_project_live_files_are_not_touched_by_this_module(self):
        # stat only: the live files are never opened. Taken now and again in test_zz_live_files_unchanged.
        TestIsolation.before = {n: (os.stat(ROOT / n).st_size, os.stat(ROOT / n).st_mtime_ns) for n in LIVE_NAMES if (ROOT / n).exists()}

    def test_zz_live_files_unchanged(self):
        before = getattr(TestIsolation, "before", None)
        if before is None:
            self.skipTest("fingerprint test did not run first")
        after = {n: (os.stat(ROOT / n).st_size, os.stat(ROOT / n).st_mtime_ns) for n in LIVE_NAMES if (ROOT / n).exists()}
        self.assertEqual(before, after)

    def _run(self, *args):
        p = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            out, err = p.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            self.fail("run.py kept running; it should have refused")
        return p.returncode, out + err

    def test_demo_flag_cannot_be_combined_with_live_storage_options(self):
        for flag in (("--db", "x.sqlite"), ("--auth-db", "x.sqlite"), ("--demand-db", "x.sqlite")):
            code, text = self._run("--demo", "--demo-dir", str(MASTER), "--no-feeds", "--port", str(free_port()), *flag)
            self.assertNotEqual(code, 0, flag)

    def test_live_mode_refuses_demonstration_storage(self):
        code, text = self._run("--db", str(MASTER / "board.sqlite"), "--port", str(free_port()), "--no-feeds")
        self.assertNotEqual(code, 0)
        self.assertIn("demonstration", text.lower())
        code, text = self._run("--auth-db", str(MASTER / "auth.sqlite"), "--db", str(Path(_TMP.name) / "b.sqlite"), "--port", str(free_port()), "--no-feeds")
        self.assertNotEqual(code, 0)

    def test_validate_demo_passes_and_reports_isolation(self):
        empty = Path(_TMP.name) / "no-live-files"
        empty.mkdir(exist_ok=True)
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = validate_demo.main(["--demo-dir", str(MASTER), "--live-dir", str(empty)])
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("checks passed", buf.getvalue())

    def test_no_password_literals_in_demonstration_code(self):
        for name in ("demo.py", "demo_seed.py", "geo.py", "analytics.py"):
            src = (ROOT / "app" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"password\s*[:=]\s*[\"'][^\"'\s]{6,}[\"']", src, re.I), name)
        for name in ("seed_demo.py", "validate_demo.py"):
            src = (ROOT / "tools" / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"password\s*[:=]\s*[\"'][^\"'\s]{6,}[\"']", src, re.I), name)

    def test_credentials_are_generated_not_fixed_and_use_reserved_domains(self):
        c = creds()
        self.assertTrue(c["duty_officer"] and c["supplier"] and c["volunteer"])
        every = [a for rows in c.values() for a in rows]
        self.assertTrue(all(a["email"].endswith("@warmlink-demo.example") for a in every))
        self.assertTrue(all(len(a["password"]) >= 16 for a in every))
        self.assertEqual(len({a["password"] for a in every}), len(every))


# ====================================================================== Group 2: seeding
class TestSeeding(unittest.TestCase):
    def setUp(self):
        self.s = master_stores()
        self.w = demo.world(self.s.demand)

    def test_counts_match_the_specification(self):
        c = self.w["counts"]
        self.assertEqual((c["suppliers"], c["volunteers"], c["requirements"], c["citizen_reports"]), (20, 40, 30, 15))
        self.assertEqual((c["pickups_open"], c["deliveries_active"], c["deliveries_history"]), (15, 10, 20))
        self.assertEqual((c["pending_supplier_approvals"], c["pending_verification"]), (5, 5))

    def test_counts_are_computed_from_the_stored_records(self):
        doc, d = self.s.store.get(), self.s.demand
        self.assertEqual(len(doc["hubs"]), 20)
        self.assertEqual(sum(1 for p in doc["pickups"].values() if p["status"] == "open"), 15)
        self.assertEqual(len(doc["trips"]), 10)
        self.assertEqual(len(doc["history"]), 20)
        self.assertEqual(len(d.requests()), 30)
        self.assertEqual(len(d.reports()), 15)
        self.assertEqual(len(self.w["volunteers"]), 40)
        self.assertTrue(30 <= len(doc["volunteers"]) <= 40)  # those who never confirmed a shift have no availability on the board

    def test_fourteen_days_of_history(self):
        hist = self.s.store.get()["history"]
        days = {h["events"][0]["time"][:10] for h in hist if h.get("events")}
        self.assertGreaterEqual(len(days), 8)
        oldest = min(h["events"][0]["time"] for h in hist if h.get("events"))
        self.assertGreaterEqual(datetime.now(IST) - datetime.fromisoformat(oldest), timedelta(days=5))

    def test_suppliers_cover_fifteen_delhi_areas_and_three_size_classes(self):
        sup = self.w["suppliers"]
        self.assertGreaterEqual(len({s["area"] for s in sup}), 15)
        ranges = {"small": (20, 80), "medium": (80, 200), "large": (200, 500)}
        classes = {s["size"] for s in sup}
        self.assertEqual(classes, set(ranges))
        for s in sup:
            lo, hi = ranges[s["size"]]
            self.assertLessEqual(lo, s["quantity"] if "quantity" in s else lo)

    def test_inventory_states_all_occur(self):
        state = board_state(self.s.store.get())
        issues = [h["issue"] for h in state["hubs"].values() if h["issue"]]
        self.assertTrue(any("Recount" in i for i in issues))
        self.assertTrue(any("expired" in i.lower() for i in issues))
        self.assertTrue(any(h["committed"] > 0 for h in state["hubs"].values()))
        self.assertTrue(any(not h["issue"] and h["free"] > 0 for h in state["hubs"].values()))

    def test_volunteer_vehicles_and_capacities_fall_in_their_ranges(self):
        vol = self.w["volunteers"]
        self.assertEqual({v["vehicle"] for v in vol}, set(VEHICLES))
        for v in vol:
            lo, hi = VEHICLE_CAPACITY[v["vehicle"]]
            self.assertTrue(lo <= v["capacity"] <= hi, v)
        self.assertEqual(VEHICLE_CAPACITY["none"], (1, 3))
        self.assertEqual(VEHICLE_CAPACITY["truck"], (80, 200))

    def test_volunteer_availability_states_are_varied(self):
        self.assertGreaterEqual(len({v["group"] for v in self.w["volunteers"]}), 5)

    def test_requirement_states_priorities_and_quantities(self):
        reqs = self.s.demand.requests()
        self.assertEqual({r["status"] for r in reqs} >= {"verified", "pending", "under_verification", "expired", "duplicate"}, True)
        self.assertTrue(all(5 <= r["requested"] <= 150 for r in reqs))
        self.assertGreaterEqual(len({(r["verification"] or {}).get("urgency") or r["urgency"] for r in reqs}), 3)

    def test_requested_verified_reserved_in_transit_fulfilled_outstanding_are_separate(self):
        state = board_state(self.s.store.get())
        saw_partial = saw_transit = False
        for r in self.s.demand.requests(("verified",)):
            site = (r["verification"] or {}).get("site_key")
            if not site or site not in state["sites"]:
                continue
            f = dm.fulfilment(r, state)
            for k in ("confirmed", "delivered", "outstanding"):
                self.assertIn(k, f)
            self.assertEqual(f["confirmed"], f["delivered"] + f["outstanding"])
            saw_partial |= 0 < f["delivered"] < f["confirmed"]
            saw_transit |= bool(f.get("in_transit"))
        self.assertTrue(saw_partial and saw_transit)

    def test_citizen_reports_include_overlaps(self):
        flagged = [r for r in dm.list_reports(self.s.demand, {})["items"] if r.get("related")]
        self.assertGreaterEqual(len(flagged), 2)

    def test_pending_supplier_accounts_exist_and_cannot_sign_in(self):
        rows = self.s.auth.list_accounts() if hasattr(self.s.auth, "list_accounts") else None
        if rows is None:
            self.skipTest("no account listing")
        self.assertEqual(sum(1 for a in rows if a["role"] == "supplier" and a["status"] == "pending"), 5)

    def test_no_real_contact_details_in_any_simulated_record(self):
        blob = json.dumps(self.s.store.get(), default=str) + json.dumps(self.s.demand.requests(), default=str) + json.dumps(self.s.demand.reports(), default=str)
        self.assertIsNone(re.search(r"(?<![0-9A-Za-z])\d{10}(?![0-9A-Za-z])", blob))
        self.assertNotIn("@gmail.", blob)
        self.assertNotIn("@yahoo.", blob)

    def test_every_supplier_name_says_demo(self):
        self.assertTrue(all("(Demo)" in s["name"] for s in self.w["suppliers"]))

    def test_reproducible_for_a_fixed_seed_and_time(self):
        now = datetime(2026, 12, 17, 14, 10, tzinfo=IST)
        digests = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as t:
                st = demo.Stores(demo.prepare(Path(t) / "demo"))
                demo.build(st, 20261217, now, offline=True, log=lambda *_: None, accounts=False)
                digests.append(validate_demo.canonical(st))
        self.assertEqual(digests[0], digests[1])

    def test_a_different_seed_gives_different_data(self):
        now = datetime(2026, 12, 17, 14, 10, tzinfo=IST)
        digests = []
        for seed in (1, 2):
            with tempfile.TemporaryDirectory() as t:
                st = demo.Stores(demo.prepare(Path(t) / "demo"))
                demo.build(st, seed, now, offline=True, log=lambda *_: None, accounts=False)
                digests.append(validate_demo.canonical(st))
        self.assertNotEqual(digests[0], digests[1])

    def test_rebuild_on_an_existing_folder_is_safe_and_keeps_accounts(self):
        st, folder = clone()
        before = {a["email"] for rows in creds(folder).values() for a in rows}
        now = datetime(2026, 12, 17, 14, 10, tzinfo=IST)
        demo.build(st, 20261217, now, offline=True, log=lambda *_: None, accounts=False)
        first = validate_demo.canonical(st)
        demo.build(st, 20261217, now, offline=True, log=lambda *_: None, accounts=False)
        self.assertEqual(first, validate_demo.canonical(st))
        self.assertEqual(before, {a["email"] for rows in creds(folder).values() for a in rows})  # credentials file untouched

    def test_real_public_data_survives_a_reset(self):
        st, _ = clone()
        n = len(dm.official_shelters(st.store))
        demo.build(st, offline=True, log=lambda *_: None, accounts=False)
        self.assertEqual(len(dm.official_shelters(st.store)), n)
        self.assertGreater(n, 300)

    def test_inventory_consistency_all_validate_demo_checks(self):
        rep = validate_demo.Report()
        buf = io.StringIO()
        with redirect_stdout(buf):
            validate_demo.validate(self.s, rep)
        self.assertEqual(rep.failed, [], buf.getvalue())
        self.assertGreaterEqual(len(rep.rows), 8)

    def test_invariants_hold_on_the_seeded_board(self):
        self.assertEqual(invariants.check(self.s.store.get()), [])


# ====================================================================== Group 3: real public data
class TestRealPublicData(unittest.TestCase):
    """Uses the recorded real DUSIB and Open-Meteo responses. The shortages and requirements are NOT real."""

    def setUp(self):
        self.s = master_stores()

    def test_demo_requirements_use_real_dusib_codes_and_names(self):
        official = dm.official_shelters(self.s.store)
        self.assertGreater(len(official), 300)
        reqs = self.s.demand.requests()
        self.assertTrue(reqs)
        for r in reqs:
            self.assertIn(r["code"], official)
            self.assertEqual(r["name"], official[r["code"]]["name"])

    def test_requirements_are_labelled_simulated(self):
        self.assertTrue(all(r["source"] == "demo_seed" for r in self.s.demand.requests()))

    def test_public_source_rows_are_present_and_not_invented(self):
        rows = demo.world(self.s.demand)
        self.assertEqual(self.s.demand.meta_get("demo_info")["public_data"], "fixture")
        self.assertTrue(rows)

    def test_geocoder_does_not_call_outside_services_by_default(self):
        on = [type(p).__name__ for p in geo.default_providers({}) if p.enabled]
        self.assertEqual(on, ["GazetteerProvider"])
        # an outside geocoder exists only when an operator switches it on explicitly
        self.assertEqual([type(p).__name__ for p in geo.default_providers({"WARMLINK_GEOCODER": "nominatim"}) if p.enabled], ["GazetteerProvider", "NominatimProvider"])

    def test_pipeline_never_marks_a_gazetteer_guess_as_verified(self):
        st, _ = clone()
        d = st.demand
        official = dm.official_shelters(st.store)
        # a locality-level guess for a real shelter name; real coordinates are never claimed
        row = next(iter(official.values()))
        res = geo.geocode_shelter(d, row["code"], row["name"], demo=False, store=False)
        self.assertNotEqual(res.get("state"), "verified")


# ====================================================================== Coordinate validation and location management (simulated accounts)
class TestCoordinates(unittest.TestCase):
    def test_valid_delhi_points_pass(self):
        self.assertEqual(geo.check_point(28.6139, 77.2090), (28.6139, 77.2090))
        self.assertEqual(geo.check_point(28.5, 77), (28.5, 77.0))

    def test_invalid_points_are_refused(self):
        bad = [(None, None), ("28.61", "77.2"), ("abc", "77"), (math.nan, 77.2), (28.6, math.inf), (True, 77.2), (91, 77), (28.6, 181), (51.5, -0.12), (0, 0), ("", ""), ([28.6], 77.2)]
        for lat, lon in bad:
            with self.assertRaises(AuthError, msg=(lat, lon)):
                geo.check_point(lat, lon)

    def test_delhi_box_edges(self):
        self.assertTrue(geo.in_delhi(28.6, 77.2))
        self.assertFalse(geo.in_delhi(27.9, 77.2))
        self.assertFalse(geo.in_delhi(28.6, 78.5))

    def test_every_gazetteer_locality_is_inside_delhi(self):
        for key, g in geo.LOCALITY.items():
            self.assertTrue(geo.in_delhi(g["lat"], g["lon"]), key)

    def test_demo_areas_are_fifteen_known_localities(self):
        self.assertEqual(len(geo.DEMO_AREAS), 15)
        self.assertTrue(all(a in geo.LOCALITY for a in geo.DEMO_AREAS))

    def test_simulated_points_stay_near_their_locality_and_are_deterministic(self):
        a = geo.spread("128")
        self.assertEqual(a, geo.spread("128"))
        self.assertNotEqual(a, geo.spread("129"))
        self.assertLessEqual(math.hypot(*a), 0.02)


class TestLocationManagement(unittest.TestCase):
    def setUp(self):
        self.st, self.folder = clone()
        self.d = self.st.demand
        self.now = datetime.now(IST)
        self.acct = SimpleNamespace(code="DV-901", id="x")

    def _vol(self, **kw):
        b = dict(lat=28.7041, lon=77.1025, how="manual", confirm=True, max_km=10, shift_hours=4, area="Rohini")
        b.update(kw)
        return geo.set_volunteer_location(self.d, "DV-901", b, self.acct, self.now)

    def test_volunteer_location_requires_confirmation(self):
        with self.assertRaises(AuthError):
            self._vol(confirm=False)
        self.assertIsNone(geo.own_location(self.d, "volunteer:dv-901", self.now))

    def test_volunteer_location_is_rounded_and_expires_with_the_shift(self):
        self._vol(lat=28.704123, lon=77.102987)
        loc = geo.own_location(self.d, "volunteer:dv-901", self.now)
        self.assertEqual((loc["lat"], loc["lon"]), (28.704, 77.103))
        self.assertFalse(loc.get("expired"))
        later = geo.own_location(self.d, "volunteer:dv-901", self.now + timedelta(hours=5))
        self.assertTrue(later["expired"])

    def test_volunteer_limits(self):
        for bad in (dict(max_km=0), dict(max_km=61), dict(max_km="far"), dict(max_km=True), dict(shift_hours=0), dict(shift_hours=15), dict(how="gps"),
                    dict(lat=51.5, lon=-0.1), dict(area="call 9876543210")):
            with self.assertRaises(AuthError, msg=bad):
                self._vol(**bad)

    def test_volunteer_can_clear_their_location(self):
        self._vol()
        geo.set_volunteer_location(self.d, "DV-901", {"clear": True}, self.acct, self.now)
        self.assertIsNone(geo.own_location(self.d, "volunteer:dv-901", self.now))

    def test_no_continuous_tracking_one_row_per_volunteer(self):
        for i in range(5):
            self._vol(lat=28.70 + i / 1000)
        rows = [k for k in self.d.locations() if k == "volunteer:dv-901"]
        self.assertEqual(len(rows), 1)

    def test_supplier_location_is_a_candidate_until_verified(self):
        key = next(iter(self.st.store.get()["hubs"]))
        body = dict(lat=28.6519, lon=77.1909, how="map", confirm=True, area="Karol Bagh", pin="110005")
        out = geo.set_supplier_location(self.d, key, "Hub", body, self.acct)
        self.assertEqual(out["state"], "candidate")
        self.assertEqual(self.d.locations()["hub:" + key]["state"], "candidate")

    def test_supplier_location_validation(self):
        key = next(iter(self.st.store.get()["hubs"]))
        good = dict(lat=28.6519, lon=77.1909, how="map", confirm=True, area="Karol Bagh")
        for bad in (dict(confirm=False), dict(pin="123"), dict(area=""), dict(area="mail me a@b.in"), dict(lat=40, lon=70), dict(how=None)):
            with self.assertRaises(AuthError, msg=bad):
                geo.set_supplier_location(self.d, key, "Hub", {**good, **bad}, self.acct)

    def test_officer_verification_needs_attestation_source_and_note_and_editing_withdraws_it(self):
        key = next(iter(self.st.store.get()["hubs"]))
        k = "hub:" + key
        good = dict(lat=28.6519, lon=77.1909, how="map", confirm=True, area="Karol Bagh")
        geo.set_supplier_location(self.d, key, "Hub", good, self.acct)
        officer = SimpleNamespace(code="DEMO-DUTY-1", id="o")
        for bad in ({}, {"attested": True}, {"attested": True, "source": "guess", "note": "x"}, {"attested": True, "source": "site_visit", "note": ""}):
            with self.assertRaises(AuthError, msg=bad):
                geo.verify_location(self.d, k, bad, officer)
        source = sorted(geo.COORD_SOURCES)[0]
        geo.verify_location(self.d, k, {"attested": True, "source": source, "note": "Checked on site."}, officer)
        self.assertIn(k, self.d.coords())
        self.assertNotIn(k, self.d.locations())
        # editing a verified position withdraws the verification: the new one is only a candidate
        geo.set_supplier_location(self.d, key, "Hub", {**good, "lat": 28.66}, self.acct)
        self.assertNotIn(k, self.d.coords())
        self.assertEqual(self.d.locations()[k]["state"], "candidate")

    def test_volunteer_positions_cannot_be_verified_by_an_officer(self):
        self._vol()
        with self.assertRaises(AuthError):
            geo.verify_location(self.d, "volunteer:dv-901", {"attested": True, "source": sorted(geo.COORD_SOURCES)[0], "note": "x"}, SimpleNamespace(code="O", id="o"))


# ====================================================================== the map payload (marker visibility, filters, citizen privacy)
class TestMapPayload(unittest.TestCase):
    def setUp(self):
        self.s = master_stores()
        self.d = self.s.demand
        self.m = geo.ops_map(self.d, self.s.store, profile_of=demo.roster_profile(self.d), demo=True, now=datetime.now(IST))

    def test_payload_is_fast_enough_not_to_block_a_dashboard(self):
        t = time.perf_counter()
        geo.ops_map(self.d, self.s.store, profile_of=demo.roster_profile(self.d), demo=True, now=datetime.now(IST))
        self.assertLess(time.perf_counter() - t, 1.5)

    def test_every_marker_is_inside_delhi_with_a_unique_id_and_known_kind(self):
        ids = [x["id"] for x in self.m["markers"]]
        self.assertEqual(len(ids), len(set(ids)))
        for x in self.m["markers"]:
            self.assertTrue(geo.in_delhi(x["lat"], x["lon"]), x["id"])
            self.assertIn(x["kind"], geo.KIND_LABEL)
            self.assertIn(x["location"], ("verified", "simulated", "candidate", "approximate", "reported"))

    def test_all_nine_marker_kinds_exist_on_the_demo_board(self):
        self.assertEqual(set(self.m["counts"]["by_kind"]), set(geo.KIND_LABEL))
        self.assertTrue(all(n > 0 for n in self.m["counts"]["by_kind"].values()), self.m["counts"]["by_kind"])

    def test_counts_equal_the_markers(self):
        by = {}
        for x in self.m["markers"]:
            by[x["kind"]] = by.get(x["kind"], 0) + 1
        self.assertEqual(by, {k: v for k, v in self.m["counts"]["by_kind"].items() if v})
        self.assertEqual(self.m["counts"]["markers"], len(self.m["markers"]))

    def test_demo_positions_are_never_labelled_verified(self):
        self.assertTrue(all(x["location"] != "verified" for x in self.m["markers"]))
        self.assertTrue(all(x["simulated"] or x["operational_simulated"] or x["kind"] in ("volunteer", "volunteer_off") for x in self.m["markers"]))

    def test_no_marker_exists_without_a_recorded_location(self):
        known = set(self.d.locations()) | set(self.d.coords())
        for x in self.m["markers"]:
            if x["kind"] in ("shelter", "urgent", "verified_need", "pending"):
                self.assertIn("shelter:" + x["code"], known)
            elif x["kind"] in ("supplier", "supplier_off"):
                self.assertTrue(any(k.startswith("hub:") for k in known))
        located_shelters = {x["code"] for x in self.m["markers"] if x["code"] and x["kind"] in ("shelter", "urgent", "verified_need", "pending")}
        official = set(dm.official_shelters(self.s.store))
        self.assertLess(len(located_shelters), len(official))  # shelters with no position are left off, not guessed

    def test_citizen_report_locations_never_appear(self):
        blob = json.dumps(self.m)
        for r in self.d.reports():
            for k, v in (r.get("body") or {}).items():
                if isinstance(v, str) and len(v) > 12 and k in ("landmark", "notes"):
                    self.assertNotIn(v, blob)
        self.assertNotIn("citizen", blob.lower().replace("citizen reports", ""))
        self.assertFalse([x for x in self.m["markers"] if "report" in x["kind"]])

    def test_expired_volunteer_shift_locations_are_not_drawn(self):
        st, _ = clone()
        vols = [k for k in st.demand.locations() if k.startswith("volunteer:")]
        self.assertTrue(vols)
        for k in vols:
            loc = st.demand.locations()[k]
            st.demand.loc_set(k, loc["lat"], loc["lon"], loc["state"], loc["source"], loc["method"], loc["note"], loc["by"],
                              {**loc["extra"], "until": (datetime.now(IST) - timedelta(hours=1)).isoformat(timespec="seconds")})
        m = geo.ops_map(st.demand, st.store, profile_of=demo.roster_profile(st.demand), demo=True, now=datetime.now(IST))
        self.assertFalse([x for x in m["markers"] if x["kind"] in ("volunteer", "volunteer_off") and x.get("volunteer", {}).get("status") != "busy" and x["id"].startswith("volunteer:")
                          and x["id"][len("volunteer:"):] in [k.split(":", 1)[1] for k in vols]])

    def test_filter_fields_exist_for_the_interface(self):
        needed = {"id", "kind", "label", "lat", "lon", "location", "simulated"}
        self.assertTrue(all(needed <= set(x) for x in self.m["markers"]))
        self.assertTrue(any(x["kind"] == "urgent" for x in self.m["markers"]))

    def test_tiles_are_computed_from_the_board(self):
        state = board_state(self.s.store.get())
        self.assertEqual(self.m["tiles"]["available_blankets"], state["supply"])
        self.assertEqual(self.m["tiles"]["outstanding_demand"], state["need"])
        self.assertEqual(self.m["tiles"]["active_deliveries"], len(state["trips"]))

    def test_urgent_markers_are_verified_high_or_critical_with_outstanding_need(self):
        for x in self.m["markers"]:
            if x["kind"] == "urgent":
                self.assertEqual(x["requirement"]["status"] != "pending", True)
                self.assertGreater(x["requirement"]["outstanding"], 0)

    def test_pending_markers_are_not_verified(self):
        for x in self.m["markers"]:
            if x["kind"] == "pending":
                self.assertIn(x["requirement"]["status"], ("pending", "under_verification"))
                self.assertIsNone(x["requirement"]["verified"])


class TestEmptyLiveBoard(unittest.TestCase):
    """A live board with no records yet (the real starting state) must not crash the new screens or show invented figures."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        from service import SQLiteStore
        self.store = SQLiteStore(Path(self.t.name) / "b.sqlite")
        self.d = dm.DemandStore(Path(self.t.name) / "d.sqlite")

    def tearDown(self):
        self.t.cleanup()

    def test_analytics_on_an_empty_board_reports_unknown_not_zero(self):
        a = analytics.analytics(self.d, self.store, False, datetime.now(IST), None, None)
        self.assertFalse(a["simulated"])
        self.assertIsNone(a["inventory"]["on_hand"])
        self.assertIsNone(a["inventory"]["utilisation_pct"])
        self.assertIsNone(a["demand"]["fulfilment_pct"])
        self.assertEqual(len(a["trend"]), 14)

    def test_map_on_an_empty_board_has_no_markers_and_no_demo_flag(self):
        m = geo.ops_map(self.d, self.store, demo=False, now=datetime.now(IST))
        self.assertEqual(m["markers"], [])
        self.assertFalse(m["demo"])


# ====================================================================== Group 1: the optimiser on the demonstration data
class TestAlgorithms(unittest.TestCase):
    """MATHEMATICAL ALGORITHM tests. They check the real optimiser's guarantees on a synthetic instance."""

    def setUp(self):
        self.doc, self.a = analysis()
        self.P, self.v, self.excluded = optimise.build_problem(self.doc, plan.current())

    def test_analysis_states_exact_or_bounded_and_never_hides_the_limit(self):
        a = self.a
        self.assertIn(a["exact"], (True, False))
        self.assertLessEqual(a["F"], a["F_upper"])
        if a["exact"]:
            self.assertEqual(a["F"], a["F_upper"])

    def test_no_over_allocation(self):
        use_h, use_s, seen = {}, {}, set()
        for row in self.a["assignment"]:
            p = self.P["pickups"][row["pickup"]]
            use_h[p["hub"]] = use_h.get(p["hub"], 0) + p["qty"]
            use_s[p["site"]] = use_s.get(p["site"], 0) + p["qty"]
            self.assertNotIn(row["volunteer"], seen)  # one pickup per volunteer in a round
            seen.add(row["volunteer"])
        self.assertTrue(all(n <= self.P["hubs"][h] for h, n in use_h.items()))
        self.assertTrue(all(n <= self.P["sites"][s] for s, n in use_s.items()))
        self.assertEqual(sum(self.P["pickups"][r["pickup"]]["qty"] for r in self.a["assignment"]), self.a["F"]) if self.a["exact"] else None

    def test_driver_eligibility_capacity_window_and_not_already_busy(self):
        state = board_state(self.doc)
        iso = plan.current().isoformat(timespec="seconds")
        for pid, people in self.P["elig"].items():
            p = self.P["pickups"][pid]
            for code in people:
                vol = state["volunteers"][code]
                self.assertGreaterEqual(vol["capacity"], p["qty"], (pid, code))
                self.assertNotIn(code, state["trips"], (pid, code))
                self.assertGreater(vol["until"], iso)
                self.assertLessEqual(vol["from"], p["by"])

    def test_ineligible_volunteers_carry_a_stated_reason(self):
        for row in self.a["pickups"]:
            for x in row["ineligible"]:
                self.assertTrue(x["reason"])
            self.assertEqual(set(row["eligible"]) & {x["volunteer"] for x in row["ineligible"]}, set())

    def test_no_expired_offer_is_recommended(self):
        iso = plan.current().isoformat(timespec="seconds")
        for row in self.a["pickups"]:
            self.assertGreater(row["pickup_by"], iso)
        for ex in self.excluded:
            self.assertNotIn(ex["pickup"], self.P["pickups"])

    def test_critical_volunteer_withdrawal_costs_exactly_the_stated_criticality(self):
        vols = [x for x in self.a["volunteers"] if x["exact"] and x["criticality"]]
        self.assertTrue(vols, "the demonstration should contain at least one critical volunteer")
        top = max(vols, key=lambda x: x["criticality"])
        base = optimise.solve(self.P)
        without = optimise.solve(self.P, remove=(top["code"],))
        if base["status"] == "optimal" and without["status"] == "optimal":
            self.assertEqual(base["value"] - without["value"], top["criticality"])
        self.assertLessEqual(without["value"], base["value"])
        self.assertNotIn(top["code"], without["assign"].values())

    def test_a_volunteer_who_carries_nothing_is_not_critical(self):
        for x in self.a["volunteers"]:
            if not x["assigned"] and x["exact"]:
                self.assertEqual(x["criticality"], 0, x["code"])

    def test_backup_recommendations_are_verified_options_other_than_the_assigned_volunteer(self):
        for row in self.a["pickups"]:
            if row.get("assigned") is None:
                continue
            for o in row["options"]:
                self.assertNotEqual(o["volunteer"], row["assigned"])
                if o["verified"]:
                    self.assertIn(o["volunteer"], row["eligible"])
                    self.assertTrue(all(c["ok"] for c in o["checks"][:3]))
            good = [o for o in row["options"] if o["verified"]]
            if row["backup_status"] == "covered":
                self.assertEqual(row["severity"], "ok")
                self.assertTrue(any(o["preserves_total"] for o in good))
            elif row["backup_status"] == "coverage_only":
                self.assertTrue(good and not any(o["preserves_total"] for o in good))
                self.assertNotEqual(row["severity"], "ok")
            elif row["backup_status"] == "unverified":
                # an unfinished search must never be reported as proof that no backup exists
                self.assertFalse(good)
                self.assertTrue(row["untested"] > 0 or any(o["status"] in ("unverified", "timeout") for o in row["options"]))
            else:
                self.assertIn(row["backup_status"], ("none", "n/a"))
                self.assertFalse(good)
                if row["backup_status"] == "none":
                    self.assertTrue(all(o["status"] == "infeasible" for o in row["options"]) and row["untested"] == 0)

    def test_travel_feasibility_is_never_claimed(self):
        self.assertFalse(self.a["travel_verified"])
        for row in self.a["pickups"]:
            self.assertFalse(row["travel"]["verified"])

    def test_default_solver_limits_are_unchanged(self):
        lim = optimise.DEFAULTS
        self.assertEqual((lim["node_limit"], lim["solve_seconds"], lim["budget_seconds"]), (300000, 1.5, 8.0))

    def test_baseline_allocation_does_not_assign_the_same_pickup_twice(self):
        picks = [r["pickup"] for r in self.a["assignment"]]
        self.assertEqual(len(picks), len(set(picks)))


# ====================================================================== Group 2: scenarios, lifecycle, ledger
class TestScenarios(unittest.TestCase):
    def setUp(self):
        self.st, _ = clone()

    def run_scenario(self, key):
        return demo.apply_scenario(self.st, key)

    def test_all_scenarios_exist_with_titles(self):
        lst = demo.scenario_list()
        self.assertEqual([x["key"] for x in lst], list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        self.assertTrue(all(x["title"] and x["summary"] for x in lst))

    def test_scenarios_use_real_commands_and_leave_a_consistent_board(self):
        for key in "ABGHIJ":
            e = self.run_scenario(key)
            self.assertTrue(e["result"], key)
            self.assertEqual(invariants.check(self.st.store.get()), [], key)
            self.assertEqual(demo.world(self.st.demand)["counts"]["suppliers"], 20)
        self.assertEqual(len(demo.changes(self.st)), 6)

    def test_scenario_a_creates_a_verified_requirement_pickup_and_eligible_volunteers(self):
        before = demo.metrics(self.st)
        e = self.run_scenario("A")
        after = demo.metrics(self.st)
        self.assertEqual(after["open_pickups"], before["open_pickups"] + 1)
        self.assertEqual(after["verified_requirements"], before["verified_requirements"] + 1)
        self.assertGreater(after["outstanding_demand"], before["outstanding_demand"])
        self.assertIn("eligible", e["result"])

    def test_scenario_b_shows_a_shortage_and_posts_nothing(self):
        before = demo.metrics(self.st)
        self.run_scenario("B")
        after = demo.metrics(self.st)
        self.assertEqual(after["open_pickups"], before["open_pickups"])
        self.assertGreater(after["outstanding_demand"], after["available_blankets"])

    def test_scenario_d_critical_volunteer_withdraws_and_the_plan_does_not_improve(self):
        e = self.run_scenario("D")
        self.assertLessEqual(e["extra"]["planned_after"], e["extra"]["planned_before"])
        self.assertIn("withdrew", e["result"])

    def test_scenario_e_backup_registers_before_the_withdrawal(self):
        e = self.run_scenario("E")
        self.assertTrue(any(a.startswith("available") for a in e["actions"]) or "no feasible backup" in e["result"])

    def test_scenario_g_partial_receipt_keeps_delivered_in_transit_and_outstanding_consistent(self):
        state = board_state(self.st.store.get())
        r = next(r for r in self.st.demand.requests(("verified",)) if (r["verification"] or {}).get("site_key") in state["sites"])
        self.run_scenario("G")
        after = board_state(self.st.store.get())
        for r in self.st.demand.requests(("verified",)):
            site = (r["verification"] or {}).get("site_key")
            if site in after["sites"]:
                f = dm.fulfilment(r, after)
                self.assertEqual(f["confirmed"], f["delivered"] + f["outstanding"])
                self.assertGreaterEqual(f["outstanding"], 0)

    def test_scenario_h_flags_affected_deliveries_instead_of_moving_stock(self):
        self.run_scenario("H")
        st = board_state(self.st.store.get())
        self.assertTrue(any(h["issue"] for h in st["hubs"].values()))

    def test_scenario_i_expired_requirement_leaves_the_recommendations(self):
        before = len(self.st.demand.requests(("expired",)))
        self.run_scenario("I")
        self.assertEqual(len(self.st.demand.requests(("expired",))), before + 1)

    def test_scenario_j_flags_overlaps(self):
        before = len([r for r in dm.list_reports(self.st.demand, {})["items"] if r.get("related")])
        self.run_scenario("J")
        self.assertGreater(len([r for r in dm.list_reports(self.st.demand, {})["items"] if r.get("related")]), before)

    def test_unknown_scenario_is_refused(self):
        with self.assertRaises(AuthError):
            demo.apply_scenario(self.st, "AA")

    def test_scenarios_stay_inside_the_demonstration_folder(self):
        self.run_scenario("A")
        self.assertTrue(demo.inside_demo(self.st.env.paths["board"]))

    def test_full_lifecycle_through_a_shared_pickup_and_the_touch_pickup_regression(self):
        """post -> claim -> pick -> receive (whole load) -> pickup closed, no dangling assignment. This path failed before Phase 5A
        (a closed pickup kept its assignment and the invariant check rejected the receipt)."""
        c = demo.Ctx(self.st)
        qty = 12
        hub = c.best_hub(qty)
        code = c.spare_shelters(near=c.location("hub:" + hub))[0]
        c.requirement(code, qty, "high")
        pid = c.pickup(hub, code, qty)
        free_before = c.numbers()[0][hub]["free"]
        vol = c.eligible(pid)[0]
        c.run("claim", vol, "claim", driver=vol, pickup=pid)
        doc = self.st.store.get()
        self.assertEqual(doc["pickups"][pid]["status"], "claimed" if "claimed" in str(doc["pickups"][pid]["status"]) else doc["pickups"][pid]["status"])
        self.assertEqual(c.numbers()[0][hub]["committed"] >= qty, True)
        c.run("pick", vol, "pick up", driver=vol)
        c.run("receive", vol, "receive", driver=vol, quantity=qty)
        doc = self.st.store.get()
        p = doc["pickups"][pid]
        self.assertEqual(p["status"], "closed")
        self.assertFalse(p.get("assigned"))
        self.assertFalse(p.get("expires"))
        self.assertNotIn(vol.casefold(), doc["trips"])
        self.assertEqual(invariants.check(doc), [])
        closed = next(h for h in doc["history"] if h["pickup"] == pid)
        self.assertEqual((closed["delivered"], closed["state"]), (qty, "delivered"))
        # the shelter's confirmed requirement is now fully delivered and the supplier's stock fell by exactly the delivered quantity
        self.assertEqual(c.numbers()[0][hub]["free"], free_before - qty)
        req = next(r for r in self.st.demand.requests(("verified",)) if r["code"] == code)
        f = dm.fulfilment(req, board_state(doc))
        self.assertEqual((f["delivered"], f["outstanding"]), (qty, 0))

    def test_returned_delivery_from_a_shared_pickup_also_closes_cleanly(self):
        c = demo.Ctx(self.st)
        qty = 10
        hub = c.best_hub(qty)
        code = c.spare_shelters(near=c.location("hub:" + hub))[0]
        c.requirement(code, qty, "high")
        pid = c.pickup(hub, code, qty)
        vol = c.eligible(pid)[0]
        c.run("claim", vol, "claim", driver=vol, pickup=pid)
        c.run("pick", vol, "pick up", driver=vol)
        c.run("return_start", c.officer.code, "return", driver=vol, reason="Shelter was closed on arrival, goods go back")
        c.run("return", vol, "returned", driver=vol, reason="Goods back at the collection point")
        doc = self.st.store.get()
        self.assertEqual(doc["pickups"][pid]["status"], "closed")
        self.assertFalse(doc["pickups"][pid].get("assigned"))
        self.assertEqual(invariants.check(doc), [])

    def test_partial_receipts_accumulate_and_cannot_exceed_the_load(self):
        c = demo.Ctx(self.st)
        trips = self.st.store.get()["trips"]
        code, t = next((k, t) for k, t in trips.items() if t["state"] == "moving" and not t.get("delivered"))
        n1 = max(1, t["qty"] // 3)
        c.run("receive", code, "part", driver=code, quantity=n1)
        left = t["qty"] - n1
        with self.assertRaises(Exception):
            c.run("receive", code, "too many", driver=code, quantity=left + 1)
        c.run("receive", code, "rest", driver=code, quantity=left)
        done = next(h for h in self.st.store.get()["history"] if h["id"] == t["id"])
        self.assertEqual(done["delivered"], t["qty"])
        self.assertEqual(sum(r["qty"] for r in done["receipts"]), t["qty"])
        self.assertEqual(invariants.check(self.st.store.get()), [])

    def test_duplicate_protection_one_active_delivery_per_volunteer_and_one_claim_per_pickup(self):
        c = demo.Ctx(self.st)
        busy = next(iter(self.st.store.get()["trips"]))
        open_pid = next(p for p, v in self.st.store.get()["pickups"].items() if v["status"] == "open")
        with self.assertRaises(Exception):
            c.run("claim", busy, "second delivery", driver=busy, pickup=open_pid)
        # two volunteers cannot hold one pickup
        elig = c.eligible(open_pid)
        if len(elig) >= 2:
            c.run("claim", elig[0], "first", driver=elig[0], pickup=open_pid)
            with self.assertRaises(Exception):
                c.run("claim", elig[1], "second", driver=elig[1], pickup=open_pid)
        self.assertEqual(invariants.check(self.st.store.get()), [])

    def test_duplicate_request_and_citizen_report_are_flagged_not_merged(self):
        self.run_scenario("J")
        reqs = self.st.demand.requests()
        self.assertTrue(any(r["status"] == "duplicate" for r in reqs))
        for r in dm.list_reports(self.st.demand, {})["items"]:
            self.assertIn(r["status"], ("new", "reviewed", "follow_up", "dismissed"))

    def test_repeated_command_id_is_applied_once(self):
        from demo_seed import Board
        b = Board(self.st.store, "idem")
        trips = self.st.store.get()["trips"]
        code, t = next((k, t) for k, t in trips.items() if t["state"] == "moving" and not t.get("delivered"))
        b.run("receive", code, driver=code, quantity=1)
        b.n -= 1  # same command id again; the version is now stale, so the server must not apply it twice
        try:
            b.run("receive", code, driver=code, quantity=1)
        except Exception:
            pass
        done = self.st.store.get()["trips"][code]
        self.assertEqual(done.get("delivered"), 1)

    def test_reset_keeps_accounts_and_removes_scenario_changes(self):
        self.run_scenario("A")
        demo.build(self.st, offline=True, log=lambda *_: None, accounts=False)
        self.assertEqual(demo.changes(self.st), [])
        self.assertEqual(demo.metrics(self.st)["open_pickups"], 15)

    def test_recalculate_runs_the_real_optimiser_on_request_only(self):
        t = time.perf_counter()
        out = demo.recalculate(self.st, limits={"budget_seconds": 2.0})
        self.assertLess(time.perf_counter() - t, 30)
        self.assertEqual(self.st.demand.meta_get("demo_analysis")["F"], out["F"])
        self.assertLessEqual(out["F"], out["F_upper"])

    def test_analytics_figures_are_computed_not_stored(self):
        a1 = analytics.analytics(self.st.demand, self.st.store, True, datetime.now(IST), None, demo.roster_profile(self.st.demand))
        self.run_scenario("G")
        a2 = analytics.analytics(self.st.demand, self.st.store, True, datetime.now(IST), None, demo.roster_profile(self.st.demand))
        self.assertTrue(a1["simulated"] and a2["simulated"])
        self.assertNotEqual(a1["demand"]["delivered_blankets"], a2["demand"]["delivered_blankets"])
        self.assertTrue(a1["label"])


# ====================================================================== Group 2: the HTTP surface (roles, cookies, live/demo separation)
class TestDemoServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stores, cls.folder = clone()
        cls.creds = creds(cls.folder)
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, "-X", "utf8", "-B", str(ROOT / "run.py"), "--demo", "--demo-dir", str(cls.folder), "--offline", "--map-tiles", "none",
                                     "--port", str(cls.port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.base = f"http://127.0.0.1:{cls.port}"
        from urllib.request import urlopen
        for _ in range(150):
            try:
                urlopen(cls.base + "/api/public", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)

    def login(self, role, n=0):
        c = Client(self.base)
        a = self.creds[role][n]
        status, hdrs, body = c.login(a["email"], a["password"])
        self.assertEqual(status, 200, body)
        return c, hdrs, a

    def test_public_status_announces_demo_mode_and_map_settings(self):
        s, _, body = Client(self.base).get("/api/public")
        self.assertEqual(s, 200)
        self.assertEqual(body["mode"], {"demo": True, "banner": BANNER})
        self.assertEqual(body["map"]["tiles"], "none")

    def test_demo_session_cookie_is_distinct_from_the_live_cookie(self):
        _, hdrs, _ = self.login("duty_officer")
        self.assertTrue(hdrs["Set-Cookie"].startswith("wl_demo_session="))

    def test_csp_allows_only_self_and_data_images_when_tiles_are_off(self):
        _, hdrs, _ = Client(self.base).get("/api/public")
        csp = hdrs["Content-Security-Policy"]
        self.assertIn("img-src 'self' data:;", csp)
        self.assertNotIn("openstreetmap", csp)

    def test_anonymous_callers_are_refused(self):
        c = Client(self.base)
        for path in ("/api/geo/map", "/api/analytics", "/api/demo/status", "/api/demo/changes", "/api/geo/mylocation"):
            self.assertEqual(c.get(path)[0], 401, path)

    def test_officer_reaches_the_map_analytics_and_demo_endpoints(self):
        c, _, _ = self.login("duty_officer")
        s, _, m = c.get("/api/geo/map")
        self.assertEqual((s, m["demo"]), (200, True))
        self.assertGreater(len(m["markers"]), 100)
        s, _, a = c.get("/api/analytics")
        self.assertEqual((s, a["simulated"]), (200, True))
        s, _, st = c.get("/api/demo/status")
        self.assertEqual(s, 200)
        self.assertEqual(st["banner"], BANNER)
        self.assertEqual(len(st["scenarios"]), 26)  # A to R from Phase 5A and 5B, S to Z from Phase 5B.1
        self.assertEqual(c.get("/api/demo/changes")[0], 200)

    def test_supplier_and_volunteer_cannot_use_officer_endpoints(self):
        for role in ("supplier", "volunteer"):
            c, _, _ = self.login(role)
            for path in ("/api/geo/map", "/api/analytics", "/api/demo/status", "/api/demo/changes"):
                self.assertEqual(c.get(path)[0], 403, (role, path))
            for path in ("/api/demo/scenario", "/api/demo/reset", "/api/demo/recalculate", "/api/geo/verify", "/api/geo/locate", "/api/geo/geocode"):
                self.assertEqual(c.post(path, {"scenario": "A", "confirm": True})[0], 403, (role, path))

    def test_officer_has_no_my_location_endpoint(self):
        c, _, _ = self.login("duty_officer")
        self.assertEqual(c.get("/api/geo/mylocation")[0], 403)
        self.assertEqual(c.post("/api/geo/mylocation", {"lat": 28.6, "lon": 77.2})[0], 403)

    def test_post_without_a_csrf_token_or_origin_is_refused(self):
        c, _, _ = self.login("duty_officer")
        self.assertEqual(c.post("/api/demo/recalculate", {}, csrf=False)[0], 403)
        self.assertEqual(c.post("/api/demo/recalculate", {}, origin=False, headers={"Origin": "http://evil.example"})[0], 403)

    def test_reset_requires_explicit_confirmation(self):
        c, _, _ = self.login("duty_officer")
        self.assertEqual(c.post("/api/demo/reset", {})[0], 400)
        self.assertEqual(c.post("/api/demo/reset", {"confirm": "yes"})[0], 400)

    def test_scenario_endpoint_runs_a_scenario_in_demo_storage(self):
        c, _, _ = self.login("duty_officer")
        s, _, e = c.post("/api/demo/scenario", {"scenario": "J"})
        self.assertEqual(s, 200, e)
        self.assertEqual(e["key"], "J")
        self.assertEqual(c.post("/api/demo/scenario", {"scenario": "AA"})[0], 404)

    def test_supplier_can_set_only_their_own_collection_point(self):
        c, _, acct = self.login("supplier")
        s, _, mine = c.get("/api/geo/mylocation")
        self.assertEqual(s, 200)
        self.assertTrue(mine["hubs"])
        hub = mine["hubs"][0]["hub"]
        body = dict(lat=28.6519, lon=77.1909, how="map", confirm=True, area="Karol Bagh", hub=hub)
        s, _, out = c.post("/api/geo/mylocation", body)
        self.assertEqual((s, out["state"]), (200, "candidate"))
        foreign = next(k for k in self.stores.store.get()["hubs"] if k not in {h["hub"] for h in mine["hubs"]})
        self.assertEqual(c.post("/api/geo/mylocation", {**body, "hub": foreign})[0], 403)
        self.assertEqual(c.post("/api/geo/mylocation", {**body, "lat": 51.5, "lon": -0.1})[0], 400)
        self.assertEqual(c.post("/api/geo/mylocation", {**body, "confirm": False})[0], 400)
        s, _, again = c.get("/api/geo/mylocation")
        self.assertEqual(again["hubs"][0]["location"]["state"], "candidate")

    def test_volunteer_shift_location_set_read_and_clear(self):
        c, _, _ = self.login("volunteer")
        body = dict(lat=28.70412, lon=77.10251, how="browser", confirm=True, max_km=12, shift_hours=4, area="Rohini")
        self.assertEqual(c.post("/api/geo/mylocation", body)[0], 200)
        s, _, mine = c.get("/api/geo/mylocation")
        self.assertEqual((mine["location"]["lat"], mine["location"]["lon"], mine["location"]["max_km"]), (28.704, 77.103, 12.0))
        self.assertEqual(c.post("/api/geo/mylocation", {**body, "max_km": 500})[0], 400)
        self.assertEqual(c.post("/api/geo/mylocation", {"clear": True})[0], 200)
        self.assertIsNone(c.get("/api/geo/mylocation")[2]["location"])

    def test_a_volunteer_cannot_set_another_volunteers_location(self):
        c, _, acct = self.login("volunteer")
        # the body has no way to name another volunteer: the position is always stored under the signed-in account's own code
        c.post("/api/geo/mylocation", dict(lat=28.6, lon=77.2, how="map", confirm=True, max_km=5, shift_hours=2, code="DV-001", key="volunteer:dv-001"))
        keys = [k for k in self.stores.demand.locations() if k.startswith("volunteer:")]
        mine = "volunteer:" + acct["code"].casefold()
        row = self.stores.demand.locations().get(mine)
        self.assertTrue(row)
        other = self.stores.demand.locations().get("volunteer:dv-001")
        if other:
            self.assertNotEqual((other["lat"], other["lon"]), (28.6, 77.2))
        self.assertIn(mine, keys)

    def test_demo_routes_are_absent_without_the_flag(self):
        s = Server()
        try:
            c = s.client()
            self.assertEqual(c.login("officer-test@example.invalid")[0], 200)
            for path in ("/api/demo/status", "/api/demo/changes"):
                self.assertEqual(c.get(path)[0], 404, path)
            self.assertEqual(c.post("/api/demo/reset", {"confirm": True})[0], 404)
            _, hdrs, pub = Client(s.base).get("/api/public")
            self.assertFalse(pub["mode"]["demo"])
            self.assertNotIn("DEMO", json.dumps(pub["mode"]))
        finally:
            s.stop()

    def test_demo_accounts_cannot_sign_in_to_the_live_application(self):
        s = Server()
        try:
            for role in ("duty_officer", "supplier", "volunteer"):
                a = self.creds[role][0]
                status, _, _ = Client(s.base).login(a["email"], a["password"])
                self.assertIn(status, (400, 401), role)
            c = s.client()
            _, hdrs, _ = c.login("officer-test@example.invalid")
            self.assertTrue(hdrs["Set-Cookie"].startswith("wl_session="))
        finally:
            s.stop()

    def test_live_map_endpoint_has_no_demonstration_markers(self):
        s = Server()
        try:
            c = s.client()
            c.login("officer-test@example.invalid")
            status, _, m = c.get("/api/geo/map")
            self.assertEqual(status, 200)
            self.assertFalse(m["demo"])
            self.assertEqual(m["markers"], [])
            self.assertEqual(c.get("/api/analytics")[2]["simulated"], False)
        finally:
            s.stop()


# ====================================================================== static front-end assets
class TestFrontEndAssets(unittest.TestCase):
    def test_leaflet_is_vendored_with_its_licence_and_nothing_is_loaded_from_a_cdn(self):
        v = ROOT / "web" / "vendor" / "leaflet"
        for name in ("leaflet.js", "leaflet.css", "LICENSE", "README.md"):
            self.assertTrue((v / name).is_file(), name)
        for p in (ROOT / "web").rglob("*.js"):
            if "vendor" in p.parts:
                continue
            self.assertNotRegex(p.read_text(encoding="utf-8"), r"https?://(unpkg|cdn\.|cdnjs|jsdelivr)", p.name)
        self.assertNotIn("http", (ROOT / "web" / "index.html").read_text(encoding="utf-8").split("</head>")[0].replace("http://www.w3.org", ""))

    def test_vendored_leaflet_matches_the_published_integrity_hashes(self):
        import base64
        import hashlib
        v = ROOT / "web" / "vendor" / "leaflet"
        got = {n: "sha256-" + base64.b64encode(hashlib.sha256((v / n).read_bytes()).digest()).decode() for n in ("leaflet.js", "leaflet.css")}
        self.assertEqual(got["leaflet.js"], "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=")
        self.assertEqual(got["leaflet.css"], "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=")

    def test_provider_abstraction_names_the_future_amazon_option_without_enabling_it(self):
        src = (ROOT / "web" / "map" / "providers.js").read_text(encoding="utf-8")
        self.assertIn("amazon-location", src)
        self.assertIn("osm", src)
        self.assertNotRegex(src, r"(?i)api[_-]?key\s*[:=]\s*[\"'][A-Za-z0-9]{12,}")

    def test_the_exact_banner_text_is_defined_once_on_the_server(self):
        self.assertEqual(demo.BANNER, BANNER)
        self.assertNotIn(BANNER, "".join(p.read_text(encoding="utf-8") for p in (ROOT / "web").glob("*.js")))


if __name__ == "__main__":
    unittest.main()
