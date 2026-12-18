"""Phase 4.5 tests: solver scalability, data readiness, real-data import.

Nothing here creates operational records. Solver tests use ABSTRACT instances
(see tests/test_phase4.py). Import tests only submit INVALID or empty files to
prove rejection, and check that no write happened. Tests that would commit real
rows need authorised files and are PENDING (skipped) until
WARMLINK_AUTHORISED_IMPORT_DIR points at a folder of them.
"""

import hashlib
import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

import importer  # noqa: E402
import optimise  # noqa: E402
import service  # noqa: E402
from plan import initial  # noqa: E402
from service import SQLiteStore, execute  # noqa: E402
from tests.test_phase4 import brute, check_solution, iso, problem, random_problem  # noqa: E402


def multi(rng, k):
    """k independent random components merged into one problem (disjoint ids)."""
    P = {"hubs": {}, "sites": {}, "pickups": {}, "elig": {}, "rides": {}}
    for i in range(k):
        q = random_problem(rng)
        ren = lambda s, i=i: f"c{i}{s}"
        P["hubs"].update({ren(a): b for a, b in q["hubs"].items()})
        P["sites"].update({ren(a): b for a, b in q["sites"].items()})
        for a, b in q["pickups"].items():
            P["pickups"][ren(a)] = {**b, "hub": ren(b["hub"]), "site": ren(b["site"])}
            P["elig"][ren(a)] = [ren(c) for c in q["elig"][a]]
        for a, b in q["rides"].items():
            P["rides"][ren(a)] = {**b, "hub": ren(b["hub"]), "site": ren(b["site"])}
    return P


class SolverScaling(unittest.TestCase):
    def setUp(self):
        optimise.clear_memo()
        optimise.clear_cache()

    def test_decomposed_solve_matches_brute_force(self):
        rng = random.Random(11)
        for n in range(40):
            P = multi(rng, 2)
            if len(P["pickups"]) > 8:
                continue
            sol = optimise.solve(P)
            self.assertEqual(sol["status"], "optimal", n)
            self.assertEqual(sol["value"], brute(P), n)
            check_solution(self, P, sol)

    def test_memo_does_not_change_results(self):
        rng = random.Random(12)
        for n in range(40):
            P = random_problem(rng)
            optimise.clear_memo()
            cold = optimise.solve(P)
            warm = optimise.solve(P)
            self.assertEqual(cold["value"], warm["value"], n)
            self.assertEqual(warm["status"], cold["status"])

    def test_warm_start_does_not_change_the_optimum(self):
        rng = random.Random(13)
        for n in range(60):
            P = random_problem(rng)
            optimise.clear_memo()
            base = optimise.solve(P)
            for c in sorted({c for v in P["elig"].values() for c in v}):
                optimise.clear_memo()
                cold = optimise.solve(P, remove=(c,))
                optimise.clear_memo()
                warm = optimise.solve(P, remove=(c,), warm={"assign": {p: w for p, w in base["assign"].items() if w != c}})
                self.assertEqual(cold["value"], warm["value"], (n, c))
                self.assertEqual(cold["value"], brute(P, remove=(c,)), (n, c))

    def test_valid_upper_bound_when_stopped_early(self):
        rng = random.Random(14)
        for n in range(40):
            P = random_problem(rng)
            exact = brute(P)
            sol = optimise.solve(P, node_limit=3)
            if exact is None:
                continue
            if sol["value"] is not None:
                self.assertLessEqual(sol["value"], exact, n)
                self.assertGreaterEqual(sol["upper"], exact, f"upper bound must never be below the true optimum ({n})")

    def test_criticality_exact_only_when_proven_and_equals_brute_force(self):
        rng = random.Random(15)
        for n in range(60):
            P = random_problem(rng)
            core, _ = optimise._core(P, {**optimise.DEFAULTS})
            F = brute(P)
            self.assertTrue(core["exact"])
            for c, cr in core["crit"].items():
                self.assertTrue(cr["exact"])
                self.assertEqual(cr["value"], F - brute(P, remove=(c,)), (n, c))
                self.assertEqual(cr["lower"], cr["upper"])
            optimise.clear_cache()

    def test_inexact_criticality_has_no_exact_value_but_a_valid_range(self):
        rng = random.Random(16)
        seen = 0
        for n in range(60):
            P = random_problem(rng)
            optimise.clear_cache()
            optimise.clear_memo()
            core, _ = optimise._core(P, {**optimise.DEFAULTS, "node_limit": 2})
            F = brute(P)
            for c, cr in core["crit"].items():
                true = F - brute(P, remove=(c,))
                if cr["value"] is None:
                    seen += 1
                    self.assertLessEqual(cr["lower"], true, (n, c))
                    if cr["upper"] is not None:
                        self.assertGreaterEqual(cr["upper"], true, (n, c))
                else:
                    self.assertEqual(cr["value"], true)
        self.assertGreater(seen, 0, "the tiny node limit should leave some criticality unproven")

    def test_unused_volunteer_removal_is_inferred_not_solved(self):
        P = problem({"h0": 100}, {"s0": 100}, {"p1": ("h0", "s0", 10, 2)}, {"p1": ["A", "B"]})
        core, _ = optimise._core(P, {**optimise.DEFAULTS})
        self.assertEqual(core["F"], 10)
        used = core["base"]["assign"]["p1"]
        other = "B" if used == "A" else "A"
        self.assertTrue(core["crit"][other]["inferred"])
        self.assertEqual(core["crit"][other]["value"], 0)
        self.assertGreaterEqual(core["saved"]["inferred_unused"], 1)

    def test_independent_components_are_detected(self):
        rng = random.Random(17)
        P = multi(rng, 3)
        comps = optimise._components(P, (), None)
        self.assertGreaterEqual(len(comps), 1)
        total = sum(len(c["pickups"]) + len(c["rides"]) for c in comps)
        self.assertLessEqual(total, len(P["pickups"]) + len(P["rides"]))


class Readiness(unittest.TestCase):
    def test_empty_board_is_missing_not_zero(self):
        rows = service.board_state(initial())["ops"]["readiness"]
        self.assertEqual([r["key"] for r in rows],
                         ["inventory", "requests", "volunteers", "routes", "pickups", "deliveries"])
        for r in rows:
            self.assertEqual(r["status"], "missing", r["key"])
            self.assertEqual(r["count"], 0)
            self.assertIsNone(r["verified_at"])
            self.assertTrue(r["next"])
            self.assertTrue(r["form"])
            self.assertIn("origin", r)


class ImportFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "t.sqlite"
        self.store = SQLiteStore(self.path)

    def tearDown(self):
        self.dir.cleanup()

    def test_templates_are_headers_only(self):
        for kind in importer.KINDS:
            text = importer.template_csv(kind)
            self.assertEqual(len(text.strip().splitlines()), 1, kind)
            self.assertEqual(text.strip().split(","), importer.TEMPLATES[kind])

    def test_templates_have_no_personal_columns(self):
        for kind, cols in importer.TEMPLATES.items():
            for c in cols:
                self.assertNotIn(c, ("phone", "mobile", "email", "contact", "address"))

    def run_preview(self, kind, text, fmt="csv", codes=frozenset({"1", "2"}), by="Desk1"):
        return importer.preview(self.store.get(), kind, text, fmt, by, set(codes), self.store.imports())

    def test_header_must_match_exactly(self):
        pv = self.run_preview("inventory", "name,qty\r\n")
        self.assertFalse(pv["can_commit"])
        self.assertTrue(pv["file_errors"])

    def test_extra_phone_column_is_rejected(self):
        text = ",".join(importer.TEMPLATES["volunteers"] + ["phone"]) + "\r\nV1,5,,2099-01-01T10:00,x\r\n"
        pv = self.run_preview("volunteers", text)
        self.assertFalse(pv["can_commit"])

    def test_json_extra_field_is_rejected(self):
        pv = self.run_preview("volunteers", json.dumps({"rows": [{"volunteer_code": "V1", "capacity": 5,
                                                                  "available_until": "2099-01-01T10:00", "phone": "x"}]}), "json")
        self.assertFalse(pv["can_commit"])
        self.assertTrue(any("unexpected column" in e for e in pv["file_errors"]))

    def test_header_only_file_is_refused(self):
        pv = self.run_preview("inventory", importer.template_csv("inventory"))
        self.assertFalse(pv["can_commit"])

    def test_invalid_values_are_reported_per_row(self):
        head = ",".join(importer.TEMPLATES["inventory"])
        rows = ["",                                         # blank name
                "Depot A,,,0,2099-01-01T10:00",             # zero quantity
                "Depot B,,,-4,2099-01-01T10:00",
                "Depot C,,,2.5,2099-01-01T10:00",
                "Depot D,,,5,not-a-time",
                "Depot E,,,5,2000-01-01T10:00",            # expiry in the past
                "Call 9876543210,,,5,2099-01-01T10:00"]    # looks like a phone number
        text = head + "\r\n" + "\r\n".join(r if r else ",,,5,2099-01-01T10:00" for r in rows) + "\r\n"
        pv = self.run_preview("inventory", text)
        self.assertEqual(pv["counts"]["valid"], 0)
        self.assertEqual(pv["counts"]["invalid"], len(rows))
        self.assertFalse(pv["can_commit"])

    def test_unknown_shelter_code_is_rejected(self):
        head = ",".join(importer.TEMPLATES["requests"])
        pv = self.run_preview("requests", f"{head}\r\n999,Some Shelter,5,2099-01-01T10:00\r\n")
        self.assertEqual(pv["counts"]["valid"], 0)

    def test_request_import_needs_the_official_list(self):
        head = ",".join(importer.TEMPLATES["requests"])
        pv = self.run_preview("requests", f"{head}\r\n1,Some Shelter,5,2099-01-01T10:00\r\n", codes=())
        self.assertFalse(pv["can_commit"])
        self.assertTrue(any("unavailable" in e for e in pv["file_errors"]))

    def test_route_for_unregistered_volunteer_is_rejected(self):
        head = ",".join(importer.TEMPLATES["routes"])
        pv = self.run_preview("routes", f"{head}\r\nV1,Depot,1,5,2099-01-01T10:00,2099-01-01T12:00\r\n")
        self.assertEqual(pv["counts"]["valid"], 0)

    def test_duplicate_rows_in_one_file(self):
        head = ",".join(importer.TEMPLATES["volunteers"])
        pv = self.run_preview("volunteers", f"{head}\r\nV1,0,,2099-01-01T10:00\r\nV1,0,,2099-01-01T10:00\r\n")
        self.assertTrue(any("Duplicate" in e for r in pv["rows"] for e in r["errors"]))

    def test_too_many_rows(self):
        head = ",".join(importer.TEMPLATES["volunteers"])
        body = "".join(f"V{i},0,,2099-01-01T10:00\r\n" for i in range(importer.MAX_ROWS + 1))
        pv = self.run_preview("volunteers", head + "\r\n" + body)
        self.assertFalse(pv["can_commit"])

    def test_bom_is_tolerated(self):
        head = "﻿" + ",".join(importer.TEMPLATES["volunteers"])
        pv = self.run_preview("volunteers", head + "\r\nV1,0,,2099-01-01T10:00\r\n")
        self.assertEqual(pv["file_errors"], [])  # row itself is invalid (capacity 0), the header is fine

    def test_preview_and_commit_of_invalid_files_never_write(self):
        before_bytes = hashlib.sha256(self.path.read_bytes()).hexdigest()
        ver = self.store.get()["version"]
        head = ",".join(importer.TEMPLATES["inventory"])
        text = head + "\r\nDepot A,,,0,2099-01-01T10:00\r\n"
        body = {"kind": "inventory", "format": "csv", "text": text, "by": "Desk1"}
        service.import_preview(self.store, body)
        out = service.import_commit(self.store, body)
        self.assertEqual(out["result"]["committed"], 0)
        self.assertEqual(self.store.get()["version"], ver)
        self.assertEqual(self.store.get()["hubs"], {})
        self.assertEqual(self.store.imports(), [])
        # sqlite file may be touched by schema creation only on open, not by preview/commit
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before_bytes)

    def test_already_imported_file_is_refused(self):
        head = ",".join(importer.TEMPLATES["inventory"])
        text = head + "\r\nDepot A,,,0,2099-01-01T10:00\r\n"
        rows, _ = importer.parse("inventory", text, "csv")
        self.store.note_import({"time": "2026-12-17T10:00:00+05:30", "kind": "inventory",
                                "digest": importer.digest_of("inventory", rows), "rows": 1, "committed": 1,
                                "by": "Desk1", "status": "complete"})
        pv = self.run_preview("inventory", text)
        self.assertIsNotNone(pv["duplicate"])
        self.assertFalse(pv["can_commit"])

    def test_partial_import_does_not_block_a_retry(self):
        head = ",".join(importer.TEMPLATES["inventory"])
        text = head + "\r\nDepot A,,,0,2099-01-01T10:00\r\n"
        rows, _ = importer.parse("inventory", text, "csv")
        self.store.note_import({"time": "t", "kind": "inventory", "digest": importer.digest_of("inventory", rows),
                                "rows": 1, "committed": 0, "by": "Desk1", "status": "partial"})
        self.assertIsNone(self.run_preview("inventory", text)["duplicate"])

    def test_import_is_not_available_in_cloud_mode(self):
        src = (ROOT / "run.py").read_text(encoding="utf-8")
        self.assertIn("importer_api = None", src)


@unittest.skipUnless(os.environ.get("WARMLINK_AUTHORISED_IMPORT_DIR"),
                     "PENDING: needs authorised import files (WARMLINK_AUTHORISED_IMPORT_DIR)")
class ImportAuthorised(unittest.TestCase):
    def test_authorised_files_preview_and_commit_on_isolated_storage(self):
        folder = Path(os.environ["WARMLINK_AUTHORISED_IMPORT_DIR"])
        with tempfile.TemporaryDirectory() as d:
            store = SQLiteStore(Path(d) / "iso.sqlite")
            for kind in ("inventory", "requests", "volunteers", "routes"):
                f = folder / f"{kind}.csv"
                if not f.exists():
                    continue
                body = {"kind": kind, "format": "csv", "text": f.read_text(encoding="utf-8-sig"), "by": "Import1"}
                pv = service.import_preview(store, body)["preview"]
                self.assertTrue(pv["can_commit"], pv)
                out = service.import_commit(store, body)["result"]
                self.assertEqual(out["committed"], pv["counts"]["rows"])
                again = service.import_commit(store, body)["result"]
                self.assertEqual(again["committed"], 0)  # duplicate import refused


if __name__ == "__main__":
    unittest.main()
