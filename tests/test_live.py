"""Exercise the empty ledger and the write boundary without generating any stock."""

from pathlib import Path
import unittest
import sys
import uuid
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from service import SQLiteStore, DynamoStore, execute, public_view
from plan import initial, view


def collision(store):
    # Two simultaneous writes of the current snapshot. Only the revision changes.
    old = store.get()
    assert not old["hubs"] and not old["trips"]
    gate = Barrier(2)

    def commit(_):
        copy = {**old, "version": old["version"] + 1}
        gate.wait(timeout=8)
        return store.save(copy, old["version"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(commit, range(2)))
    assert results == [False, True] and store.get()["version"] == old["version"] + 1
    assert view(store.get())["supply"] is None
    return results


class Guardrails(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SQLiteStore(Path(folder.name) / "check.sqlite")

    def test_no_prefill(self):
        doc = self.store.get()
        self.assertEqual(doc, initial())
        for k in ("hubs", "sites", "rides", "trips"):
            self.assertEqual(doc[k], {})
        # Public context is stored apart from the operational board.
        self.assertNotIn("feeds", doc)
        self.assertEqual(self.store.get_public("delhi:shelter"), {})

    def test_missing_is_unknown(self):
        state = execute(self.store, {})["state"]
        self.assertIsNone(state["supply"])
        self.assertIsNone(state["need"])
        self.assertIsNone(state["suggested"])
        public = public_view(self.store)
        self.assertIsNone(public["shelters"])
        self.assertIsNone(public["weather"])
        self.assertTrue(all(s["freshness"]["level"] == "unavailable" for s in public["sources"].values()))

    def test_no_reset_or_anonymous_entries(self):
        for action in (
            "reset",
            "stock",
            "count",
            "request",
            "ride",
            "reserve",
            "pick",
            "receive",
        ):
            msg = {
                "action": action,
                "id": uuid.uuid4().hex,
                "version": self.store.get()["version"],
            }
            self.assertGreaterEqual(execute(self.store, msg)["code"], 400)
        self.assertEqual(self.store.get(), initial())

    def test_conditional_write(self):
        collision(self.store)


if __name__ == "__main__":
    if "--ddb" in sys.argv:
        # An ephemeral table in DynamoDB Local, never the team's production board.
        endpoint = sys.argv[sys.argv.index("--ddb") + 1]
        name = "WarmLinkCheck" + uuid.uuid4().hex[:16]
        store = DynamoStore(name, endpoint)
        try:
            print("Conditional writes", collision(store))
        finally:
            store.ddb.delete_table(TableName=name)
    else:
        unittest.main()
