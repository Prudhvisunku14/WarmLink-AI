"""Opt-in business verification of Phase 3 against AUTHORISED operational records.

    py -3.12 -X utf8 tools\\verify_authorised.py --records PATH [--only B,C,K]

PATH is a JSON list of commands the team has approved (count, request,
available, pickup ...), exactly as the dashboard sends them, without "id" and
"version" (added here). Each scenario replays the records into a NEW temporary
SQLite file and runs its steps on that copy only. Nothing is written anywhere
else, and no stock, request, volunteer or pickup is invented: a scenario whose
preconditions the records do not meet is reported PENDING, never PASS.

Deadlines in the records must still be in the future when this runs.
Exit codes: 0 every runnable scenario passed, 1 a scenario failed,
2 no scenario could run (records missing, stale or insufficient).
"""

import argparse
import json
import sys
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import plan  # noqa: E402
from invariants import check  # noqa: E402
from plan import remaining  # noqa: E402
from service import SQLiteStore, execute  # noqa: E402


class Pending(Exception):
    """The records do not support this scenario. Never counted as a pass."""


class Failed(AssertionError):
    pass


def expect(ok, message):
    if not ok:
        raise Failed(message)


class GateStore(SQLiteStore):
    """SQLite store whose first read in an armed thread waits at a barrier, so
    every competing writer reads the same board revision before any commits."""

    def __init__(self, path):
        super().__init__(path)
        self.gate = None
        self.local = threading.local()

    def get(self):
        doc = super().get()
        if self.gate and getattr(self.local, "armed", False):
            self.local.armed = False
            self.gate.wait(timeout=15)
        return doc


@contextmanager
def shifted(delta):
    """Move the application clock forward (temporary copy only) to reach a deadline."""
    real = plan.datetime

    class Shifted(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + delta

    plan.datetime = Shifted
    try:
        yield
    finally:
        plan.datetime = real


class Run:
    def __init__(self, records, folder):
        self.store = GateStore(Path(folder) / "verify.sqlite")
        for i, cmd in enumerate(records):
            out = self.send(cmd)
            if out["code"] != 200:
                raise Pending(f"record {i + 1} ({cmd.get('action')}) could not be replayed: {out['message']}")

    def send(self, cmd, **over):
        c = {"confirmed": True, **cmd, **over}
        c.setdefault("id", uuid.uuid4().hex)
        c.setdefault("version", self.store.get()["version"])
        return execute(self.store, c)

    def ok(self, cmd, **over):
        out = self.send(cmd, **over)
        expect(out["code"] == 200, f"{cmd.get('action')} rejected: {out['message']}")
        return out

    def state(self):
        return execute(self.store, {})["state"]

    def doc(self):
        return self.store.get()

    def race(self, commands):
        """Send commands at once from separate threads, all reading one revision."""
        self.store.gate = threading.Barrier(len(commands))
        results = [None] * len(commands)

        def worker(i):
            self.store.local.armed = True
            results[i] = self.send(commands[i])

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(commands))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.store.gate = None
        return results


def audit(run):
    """Scenario Q, applied after every scenario: invariants and conservation."""
    doc = run.doc()
    problems = check(plan.upgrade(doc))
    expect(not problems, "invariant violations: " + "; ".join(problems))
    for t in doc["trips"].values():
        expect(t["qty"] == t.get("delivered", 0) + remaining(t) + t.get("returned", 0), f"conservation broken on {t['id']}")
    for h in doc.get("history", []):
        if "delivered" in h and h.get("qty") is not None and h["state"] in ("delivered", "returned"):
            expect(h["qty"] == h["delivered"] + h["returned"], f"closed {h['id']} does not balance")
    for k, h in doc["hubs"].items():
        expect(h["quantity"] >= 0, f"negative on-hand at {k}")


def claimable(run, volunteers=1):
    st = run.state()
    for p in st["ops"]["pickups"]:
        if p["claimable"] and len(p["eligible"]) >= volunteers:
            return st, p
    raise Pending(f"no open, claimable pickup with {volunteers} eligible volunteer(s) in the records")


def claim(run, p, driver, by=None):
    return {"action": "claim", "pickup": p["id"], "pickup_rev": p["rev"], "driver": driver, "by": by or driver}


def claimed(run, volunteers=1):
    st, p = claimable(run, volunteers)
    driver = p["eligible"][0]
    out = run.ok(claim(run, p, driver))
    return out["state"], p, driver


def trip(run, driver):
    return run.doc()["trips"].get(driver)


def step(run, action, driver, **extra):
    t = trip(run, driver)
    expect(t is not None, f"no active delivery for {driver}")
    return {"action": action, "driver": driver, "delivery": t["id"], "delivery_rev": t["rev"], "by": driver, **extra}


def picked(run, volunteers=1):
    st, p, driver = claimed(run, volunteers)
    run.ok(step(run, "pick", driver))
    return p, driver


# ---------------------------------------------------------------- scenarios
def s_B(run):
    """Multiple simultaneous claims for one shared pickup (one per eligible volunteer, at least 2 requests)."""
    st, p = claimable(run)
    before = st["hubs"][p["hub"]]["committed"]
    drivers = p["eligible"] if len(p["eligible"]) > 1 else p["eligible"] * 3
    results = run.race([claim(run, p, d) for d in drivers])
    wins = [r for r in results if r["code"] == 200]
    expect(len(wins) == 1, f"{len(wins)} claims succeeded, expected exactly 1")
    for r in results:
        if r["code"] != 200:
            expect(r["code"] == 409 and r["reason"] in ("pickup_claimed", "already_yours", "request_id_reused"),
                   f"loser got {r['code']} {r['reason']}")
    after = run.state()
    expect(after["hubs"][p["hub"]]["committed"] - before == p["quantity"], "stock reserved more or less than once")
    expect(sum(1 for t in after["trips"].values() if t.get("pickup") == p["id"]) == 1, "duplicate assignment")


def s_C(run):
    """Two distinct volunteers compete for one pickup."""
    st, p = claimable(run, volunteers=2)
    a, b = p["eligible"][:2]
    results = run.race([claim(run, p, a), claim(run, p, b)])
    codes = sorted(r["code"] for r in results)
    expect(codes == [200, 409], f"codes {codes}")
    loser = next(r for r in results if r["code"] == 409)
    expect(loser["reason"] == "pickup_claimed", f"loser reason {loser['reason']}")
    expect("Another volunteer claimed" in loser["message"], "loser message is not actionable")
    # Both interfaces converge: the loser's reply already shows the winner's claim.
    winner = next(r for r in results if r["code"] == 200)
    holder = run.doc()["pickups"][p["id"]]["assigned"]
    expect(holder in (a, b), "no holder recorded")
    expect(loser["state"]["version"] >= winner["state"]["version"], "loser saw an older board than the winner")
    expect(loser["state"]["pickups"][p["id"]]["assigned"] == holder, "loser's view disagrees on the holder")


def s_G(run):
    """Insufficient inventory: posting or claiming more than is unreserved is rejected."""
    st = run.state()
    hub = next((k for k, h in st["hubs"].items() if h["free"] is not None), None)
    site = next((k for k, s in st["sites"].items() if s["free"]), None)
    if not hub or not site:
        raise Pending("needs one current collection count and one current shelter request")
    h, s = st["hubs"][hub], st["sites"][site]
    too_many = h["free"] - h["posted"] + 1
    until = min(h["until"], s["until"])
    pickup_by = (plan.datetime.fromisoformat(until) - timedelta(minutes=30)).isoformat(timespec="minutes")
    out = run.send({"action": "pickup", "hub": hub, "site": site, "quantity": too_many, "by": "verify",
                    "pickup_by": pickup_by, "deliver_by": until[:16]})
    expect(out["code"] == 409 and out["reason"] in ("insufficient_stock", "insufficient_demand", "window"),
           f"over-posting got {out['code']} {out['reason']}")
    expect(run.state()["hubs"][hub]["free"] == h["free"], "free stock changed after a rejected command")


def s_I(run):
    """Cancellation before pickup releases stock exactly once and reopens the pickup."""
    st, p = claimable(run)
    before = st["hubs"][p["hub"]]["committed"]
    driver = p["eligible"][0]
    run.ok(claim(run, p, driver))
    run.ok(step(run, "cancel", driver, reason="Volunteer withdrew"))
    after = run.state()
    expect(after["hubs"][p["hub"]]["committed"] == before, "reservation not released")
    expect(run.doc()["pickups"][p["id"]]["status"] == "open", "pickup did not reopen")
    again = run.send({"action": "cancel", "delivery": after["history"][0]["id"], "by": driver})
    expect(again["code"] == 409 and again["reason"] == "invalid_transition", "cancelling twice was accepted")


def s_J(run):
    """Reservation expiry: nothing is released by time alone; review decides."""
    st, p, driver = claimed(run)
    t = trip(run, driver)
    on_hand = run.doc()["hubs"][p["hub"]]["quantity"]
    late = plan.datetime.fromisoformat(t["expires"]) - plan.datetime.now(plan.IST) + timedelta(minutes=1)
    with shifted(late):
        expect(any(e.get("delivery") == t["id"] for e in plan.expiry_report(run.doc())), "not in expiry report")
        expect(trip(run, driver)["state"] == "reserved", "expiry changed custody")
        out = run.send(step(run, "pick", driver))
        expect(out["code"] == 409, "pickup accepted after expiry without review")
        run.ok(step(run, "review", driver, outcome="not_collected"))
    expect(trip(run, driver) is None, "expired reservation not closed after review")
    expect(run.doc()["hubs"][p["hub"]]["quantity"] == on_hand, "on-hand changed by a not-collected review")


def s_K(run):
    """Full receipt closes the delivery and reduces demand by exactly the load."""
    st, p, driver = claimed(run)
    site_before = run.doc()["sites"][p["site"]]["quantity"]
    run.ok(step(run, "pick", driver))
    run.ok(step(run, "receive", driver))
    expect(trip(run, driver) is None, "delivery still active after full receipt")
    expect(run.doc()["history"][0]["status"] == "DELIVERED", "not DELIVERED")
    expect(run.doc()["sites"][p["site"]]["quantity"] == site_before - p["quantity"], "demand not reduced by the load")


def s_L(run):
    """Partial receipt keeps the rest in transit."""
    st, p = claimable(run)
    if p["quantity"] < 2:
        raise Pending("needs a pickup of at least 2 blankets")
    run.ok(claim(run, p, p["eligible"][0]))
    driver = p["eligible"][0]
    run.ok(step(run, "pick", driver))
    run.ok(step(run, "receive", driver, quantity=1))
    t = trip(run, driver)
    expect(t["status"] == "PARTIALLY_DELIVERED" and remaining(t) == p["quantity"] - 1, "partial receipt state wrong")
    run.ok(step(run, "receive", driver))
    expect(trip(run, driver) is None, "remainder receipt did not close the delivery")


def s_M(run):
    """Repeated partial receipt: same request applies once; a stale form is refused."""
    st, p = claimable(run)
    if p["quantity"] < 2:
        raise Pending("needs a pickup of at least 2 blankets")
    driver = p["eligible"][0]
    run.ok(claim(run, p, driver))
    run.ok(step(run, "pick", driver))
    cmd = step(run, "receive", driver, quantity=1)
    cmd["id"] = uuid.uuid4().hex
    cmd["version"] = run.doc()["version"]
    before = run.doc()["sites"][p["site"]]["quantity"]
    first = run.send(dict(cmd))
    expect(first["code"] == 200, first["message"])
    again = run.send(dict(cmd))
    expect(again["reason"] == "duplicate", "same request applied twice")
    stale = run.send({**cmd, "id": uuid.uuid4().hex})
    expect(stale["code"] == 409 and stale["reason"] == "delivery_changed", f"stale form got {stale['reason']}")
    expect(run.doc()["sites"][p["site"]]["quantity"] == before - 1, "receipt counted more than once")


def s_N(run):
    """Demand reduced before pickup: flagged, pickup blocked, adjustment releases stock."""
    st, p, driver = claimed(run)
    site = run.state()["sites"][p["site"]]
    if site["committed"] < 1:
        raise Pending("claimed load did not commit demand")
    reduced = site["committed"] - 1
    run.ok({"action": "request", "name": site["name"], "ref": (site.get("ref") or {}).get("code"),
            "quantity": reduced, "until": site["until"][:16], "by": "verify", "reason": "Shelter reduced need"})
    t = trip(run, driver)
    expect(t["status"] == "RECONCILIATION_REQUIRED" and t["state"] == "reserved", "not flagged or custody changed")
    expect(run.send(step(run, "pick", driver))["code"] == 409, "pickup allowed during reconciliation")
    if t["qty"] > 1:
        run.ok(step(run, "adjust", driver, quantity=t["qty"] - 1, reason="Match reduced request"))
        expect(trip(run, driver)["status"] == "RESERVED", "adjustment did not reconcile")
    else:
        run.ok(step(run, "cancel", driver, reason="Request reduced"))


def s_O(run):
    """Demand reduced after pickup: custody kept, never auto-delivered, coordinator redirects or returns."""
    p, driver = picked(run)
    site = run.state()["sites"][p["site"]]
    run.ok({"action": "request", "name": site["name"], "ref": (site.get("ref") or {}).get("code"),
            "quantity": 0, "until": site["until"][:16], "by": "verify", "reason": "Need met elsewhere"})
    t = trip(run, driver)
    expect(t["status"] == "RECONCILIATION_REQUIRED" and t["state"] == "moving", "custody not preserved")
    expect(run.send(step(run, "receive", driver))["code"] == 409, "receipt above the reduced request accepted")
    row = next(d for d in run.state()["ops"]["deliveries"] if d.get("id") == t["id"])
    fit = next((a for a in row.get("alternatives", []) if a["fits"]), None)
    if fit:
        arrival = plan.datetime.fromisoformat(fit["until"]) - timedelta(minutes=5)
        run.ok(step(run, "redirect", driver, site=fit["key"], arrival=arrival.isoformat(timespec="minutes"),
                    reason="Coordinator approved"))
        t = trip(run, driver)
        expect(t["site"] == fit["key"] and t["status"] in ("IN_TRANSIT", "PARTIALLY_DELIVERED"), "redirect wrong")
        expect(t.get("delivered", 0) == 0, "redirected goods marked delivered")
    else:
        run.ok(step(run, "return_start", driver, reason="No other verified request fits"))
        run.ok(step(run, "return", driver))
        expect(run.doc()["hubs"][p["hub"]].get("recount"), "return did not require a recount")


def s_P(run):
    """Return and recount."""
    p, driver = picked(run)
    run.ok(step(run, "return_start", driver, reason="Shelter closed"))
    run.ok(step(run, "return", driver))
    hub = run.doc()["hubs"][p["hub"]]
    expect(hub.get("recount") and hub.get("returned_pending") == p["quantity"], "returned quantity not tracked")
    expect(run.state()["hubs"][p["hub"]]["free"] is None, "returned goods counted before a recount")


def s_S(run):
    """Phase 4: the backup analysis on authorised records is read-only and obeys every constraint."""
    import optimise
    before = json.dumps(run.doc(), sort_keys=True)
    a = optimise.analyse(run.doc())
    expect(json.dumps(run.doc(), sort_keys=True) == before, "analysis changed the board")
    if a["status"] != "ok":
        missing = "; ".join(c["label"] for c in a["checklist"] if not c["have"])
        raise Pending("analysis needs: " + missing)
    F = a["F"]
    expect(F is not None and F >= 0, "no maximum")
    doc = run.doc()
    st = run.state()
    pk = {x["id"]: x for x in a["pickups"]}
    vols = [x["volunteer"] for x in a["assignment"]]
    expect(len(vols) == len(set(vols)), "a volunteer is assigned twice")
    expect(len({x["pickup"] for x in a["assignment"]}) == len(a["assignment"]), "a pickup is assigned twice")
    hub, site = {}, {}
    for x in a["assignment"]:
        p = pk[x["pickup"]]
        expect(x["qty"] == doc["pickups"][x["pickup"]]["quantity"], "a pickup was split")
        hub[p["hub"]] = hub.get(p["hub"], 0) + x["qty"]
        site[p["site"]] = site.get(p["site"], 0) + x["qty"]
    for r in a["ride_loads"]:
        ride = doc["rides"][r["volunteer"]]
        hub[ride["hub"]] = hub.get(ride["hub"], 0) + r["qty"]
        site[ride["site"]] = site.get(ride["site"], 0) + r["qty"]
    for k, n in hub.items():
        expect(n <= st["hubs"][k]["free"], f"inventory over-allocated at {k}")
    for k, n in site.items():
        expect(n <= st["sites"][k]["free"], f"demand over-allocated at {k}")
    expect(F == sum(hub.values()), "F does not equal the allocated blankets")
    for v in a["volunteers"]:
        expect(v["criticality"] is None or 0 <= v["criticality"] <= F, f"criticality out of range for {v['code']}")
        if a["exact"]:
            expect(v["without"] <= F, f"withdrawing {v['code']} raised the optimum")
    for t in doc["trips"].values():
        expect(t["id"] in a["records"]["active_deliveries_preserved"], "an active delivery was dropped")
    print(f"  S: F={F} exact={a['exact']} volunteers={len(a['volunteers'])} solves={a['solves']['count']} in {a['solves']['seconds']}s")


SCENARIOS = {"B": s_B, "C": s_C, "G": s_G, "I": s_I, "J": s_J, "K": s_K, "L": s_L, "M": s_M, "N": s_N,
             "O": s_O, "P": s_P, "S": s_S}


def load(path):
    """utf-8-sig: Windows PowerShell writes JSON with a byte-order mark."""
    records = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(records, list) or not all(isinstance(r, dict) and isinstance(r.get("action"), str) for r in records):
        raise SystemExit("Records must be a JSON list of command objects, each with an action.")
    return records


def run_one(records, key):
    with tempfile.TemporaryDirectory() as folder:
        r = Run(records, folder)
        SCENARIOS[key](r)
        audit(r)  # Q


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--records", required=True)
    ap.add_argument("--only", default=",".join(SCENARIOS))
    args = ap.parse_args(argv)
    records = load(args.records)
    results = {}
    for key in args.only.split(","):
        try:
            run_one(records, key)
            results[key] = ("PASS", "")
        except Pending as e:
            results[key] = ("PENDING", str(e))
        except Failed as e:
            results[key] = ("FAIL", str(e))
        print(f"[{results[key][0]:>7}] {key} {SCENARIOS[key].__doc__.strip().splitlines()[0]} {results[key][1]}")
    states = [v[0] for v in results.values()]
    print("Q (conservation and invariants) was audited after every scenario that ran.")
    return 1 if "FAIL" in states else 0 if "PASS" in states else 2


if __name__ == "__main__":
    sys.exit(main())
