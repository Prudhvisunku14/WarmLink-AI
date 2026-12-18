"""Phase 5A: Demo Mode, kept completely apart from the live application.

LIVE MODE   real DUSIB occupancy and Open-Meteo weather, genuine suppliers, shelter requirements, volunteers, deliveries.
DEMO MODE   the same real public data, plus clearly labelled SIMULATED relief operations in separate storage.

Isolation rules enforced here (and tested):
  * Demo storage lives in one folder (default `demo/`) that carries a marker file. Live mode refuses any database path
    inside a marked folder; demo mode refuses any path outside it. The two modes cannot be pointed at each other's files.
  * `reset` and `scenarios` only ever receive the demo stores that `open_environment` built, never a path.
  * Demo sessions use their own cookie name, so signing in to the demonstration never ends a live session.
  * Nothing here sends e-mail, SMS or any notification.
"""

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import demand as dm
import geo
import plan
from auth import AuthError, LocalAuthProvider
from feeds import IST
from service import SQLiteStore, board_state, execute, public_view, sync

BANNER = "DEMO MODE — Live public data with simulated relief operations."
MARKER = ".warmlink-demo"
COOKIE = "wl_demo_session"
FILES = {"board": "board.sqlite", "auth": "auth.sqlite", "demand": "demand.sqlite", "approvals": "approvals.sqlite"}
LIVE_FILES = ("live-counts.sqlite",)  # the live board's default name; auth.sqlite/demand.sqlite are guarded by folder, not name


class IsolationError(RuntimeError):
    pass


def _resolve(path):
    return Path(path).expanduser().resolve()


def marked(folder):
    return (_resolve(folder) / MARKER).is_file()


def inside_demo(path):
    """True when `path` is, or is under, a folder carrying the demo marker."""
    p = _resolve(path)
    return any((q / MARKER).is_file() for q in (p, *p.parents))


def guard_live(*paths):
    """Live mode must never be given demonstration storage."""
    for p in paths:
        if p and inside_demo(p):
            raise IsolationError(f"{p} is inside a demonstration data folder. Live mode will not open it. Use --demo to run the demonstration.")


def guard_demo(root, *paths):
    """Demo mode may only touch files inside its own marked folder."""
    root = _resolve(root)
    if not marked(root):
        raise IsolationError(f"{root} is not a demonstration folder (marker missing).")
    for p in paths:
        q = _resolve(p)
        if root != q and root not in q.parents:
            raise IsolationError(f"{p} is outside the demonstration folder {root}.")


class Environment:
    def __init__(self, root):
        self.root = _resolve(root)
        self.paths = {k: self.root / v for k, v in FILES.items()}
        self.credentials = self.root / "credentials.txt"

    def seeded(self):
        return self.paths["demand"].is_file() and self.paths["board"].is_file()


def prepare(root):
    root = _resolve(root)
    if root.exists() and not root.is_dir():
        raise IsolationError(f"{root} exists and is not a folder.")
    root.mkdir(parents=True, exist_ok=True)
    marker = root / MARKER
    if not marker.exists():
        if any(root.iterdir()):
            raise IsolationError(f"{root} is not empty and was not created by the demonstration tooling. Choose another --demo-dir.")
        marker.write_text("WarmLink AI demonstration data. Simulated. Safe to delete this whole folder.\n", encoding="utf-8")
    env = Environment(root)
    guard_demo(root, *env.paths.values())
    return env


class Stores:
    """The three demonstration stores, opened only through the guarded environment."""

    def __init__(self, env):
        guard_demo(env.root, *env.paths.values())
        self.env = env
        self.store = SQLiteStore(env.paths["board"])
        self.auth = LocalAuthProvider(env.paths["auth"])
        self.demand = dm.DemandStore(env.paths["demand"], clock=plan.current)  # plan.current honours a replayed clock on this thread only
        from approvals import ApprovalStore
        self.approvals = ApprovalStore(env.paths["approvals"], clock=plan.current, simulated=True)  # every row it writes here is flagged simulated


def ensure_public(store, offline=False, log=print):
    """Real public data is required (shelter names and codes). Fetched live, or the recorded fixture with offline=True."""
    if dm.official_shelters(store):
        return "present"
    if offline:
        import gzip
        fix = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
        raw = {"shelter": gzip.open(fix / "dusib_2026-12-17_window.html.gz", "rt", encoding="utf-8").read(),
               "weather": (fix / "open_meteo_2026-12-17T1400.json").read_text(encoding="utf-8")}
        sync(store, lambda k, n: raw[k], datetime(2026, 12, 17, 14, 10, tzinfo=IST))
        return "fixture"
    log("Fetching the public DUSIB and Open-Meteo data once…")
    sync(store)
    if not dm.official_shelters(store):
        raise RuntimeError("The public DUSIB list could not be fetched. Check the connection, or run with --offline to use the recorded fixture.")
    return "live"


def build(stores, seed=None, now=None, offline=False, log=print, accounts=True):
    """(Re)build the whole demonstration world in place: board reset, demand tables wiped, everything regenerated. Accounts
    that already exist are kept (their passwords are unchanged). Never receives a path, only the guarded stores."""
    import demo_seed

    store, d = stores.store, stores.demand
    source = ensure_public(store, offline, log)
    cur = store.get()
    store.save({**plan.initial(), "version": cur["version"] + 1, "feeds": cur.get("feeds")} if False else {**plan.initial(), "version": cur["version"] + 1}, cur["version"])
    d.wipe()
    stores.approvals.wipe()
    t0 = time.perf_counter()
    out = demo_seed.seed(store, d, stores.auth if accounts else None, demo_seed.SEED if seed is None else seed, now, log)
    out["seconds"] = round(time.perf_counter() - t0, 1)
    out["public_data"] = source
    d.meta_set("demo_info", {"built": datetime.now(IST).isoformat(timespec="seconds"), "seed": out["world"]["seed"], "seconds": out["seconds"],
                             "public_data": source, "scenario": None})
    d.meta_set("demo_snapshots", [])
    d.meta_set("demo_blocked", [])
    out["credentials"] = list(out.get("credentials") or []) + showcase_accounts(stores, create=accounts)
    return out


SHOWCASE = (
    ("eligible", "Has eligible pickups to claim"),
    ("active", "Has a delivery in progress"),
    ("backup", "Free, and can cover a planned pickup as backup"),
    ("completed", "Has completed deliveries"),
    ("none", "Has no availability registered"),
)


def showcase(stores):
    """One simulated volunteer for each state a reviewer will want to sign in as. Chosen from the seeded records by
    computation, one different volunteer per state."""
    import route_api
    api = route_api.Routes(stores.store, stores.demand, stores.auth, demo=True, roster=lambda: roster_profile(stores.demand))
    import geo_optimise as go
    snap = api.snapshot()
    A = go.analyse(snap, api.provider, api.model)
    G, assign = A["problem"], A["plan"]["assign"]
    doc = stores.store.get()
    pairs = {}
    for pid, codes in G["pairs"].items():
        for code in codes:
            pairs.setdefault(code, set()).add(pid)
    planned = set(assign.values())
    finished = {h.get("driver") for h in doc.get("history", []) if h.get("status") == "DELIVERED"}
    roster = {v["code"].casefold(): v for v in world(stores.demand).get("volunteers", [])}
    pools = {
        "eligible": sorted(planned, key=lambda c: (-len(pairs.get(c, ())), c)),
        "active": sorted(c for c, t in doc["trips"].items() if t["state"] == "reserved") + sorted(doc["trips"]),
        # A volunteer the plan leaves free but who could take an assigned pickup. Whether one exists depends on the hour of the
        # day (collection windows and shifts are clock times), so when none does, a planned volunteer who is also eligible for a
        # different pickup stands in: they too can be asked to cover another volunteer's delivery.
        "backup": (sorted(c for c in pairs if c not in planned and pairs[c] & set(assign))
                   + sorted((c for c in pairs if c in planned and len(pairs[c]) > 1), key=lambda c: (-len(pairs[c]), c))),
        "completed": sorted(c for c in finished if c in roster and c not in doc["trips"]),
        "none": sorted(c for c in roster if c not in doc["volunteers"] and c not in doc["trips"]),
    }
    out, used = {}, set()
    for key, _ in SHOWCASE:
        pick = next((c for c in pools[key] if c not in used and c in roster), None)
        if pick:
            used.add(pick)
            out[key] = roster[pick]["code"]
    return out


def showcase_accounts(stores, create=True):
    """Sign-in accounts for the showcase volunteers, in the demonstration account store only. Existing links are reused."""
    import secrets
    from demo_seed import DEMO_DOMAIN
    a, d = stores.auth, stores.demand
    roster = {v["code"]: v for v in world(d).get("volunteers", [])}
    creds, rows = [], []
    labels = dict(SHOWCASE)
    for key, code in showcase(stores).items():
        owner = a.owner_of("volunteer", code.casefold())
        email = None
        if owner:
            ident = a.get(owner)
            email = next((x.get("email") for x in a.list_accounts() if x["id"] == owner), None) if ident else None
        elif create:
            email = f"volunteer-{key}@{DEMO_DOMAIN}"
            password = secrets.token_urlsafe(14)
            v = roster[code]
            try:
                aid = a.create_account(email, password, "volunteer", v["name"], code,
                                       {"service_area": v["area"].split(",")[0], "vehicle_type": v["vehicle"], "capacity": v["capacity"], "availability": "flexible"},
                                       "active", "demo-seed")
            except Exception:
                aid = None  # the address is already used by an earlier build
            if aid:
                a.claim("volunteer", code.casefold(), aid, "demo-seed")
                creds.append({"role": "volunteer", "status": "active", "email": email, "password": password, "code": code})
            else:
                email = None
        rows.append({"state": key, "label": labels[key], "code": code, "account": bool(owner or email)})
    d.meta_set("demo_showcase", rows)
    return creds


def world(d):
    return d.meta_get("demo_world", {}) or {}


def roster_profile(d):
    """profile_of(kind, key) for the operations map: simulated suppliers and volunteers that have no account."""
    w = world(d)
    sup = {s["key"]: s for s in w.get("suppliers", [])}
    vol = {v["code"].casefold(): v for v in w.get("volunteers", [])}

    def profile_of(kind, key):
        if kind == "hub":
            s = sup.get(key)
            return {"collection_area": s["area"], "collection_window": "Collection hours not recorded (simulated)"} if s else None
        v = vol.get(key)
        return {"vehicle_type": v["vehicle"], "service_area": v["area"]} if v else None
    return profile_of


def write_credentials(env, creds):
    """Passwords are generated per build, shown once and kept only in this local, git-ignored file."""
    if not creds:
        return None
    lines = ["WarmLink AI demonstration accounts. Local file. Delete the demo folder to remove them.", "These sign in ONLY to the demonstration (run.py --demo).", ""]
    lines += [f"{c['role']:<12} {c['status']:<8} {c['email']}   password: {c['password']}   code: {c['code']}" for c in creds]
    mode = "a" if env.credentials.exists() else "w"
    with open(env.credentials, mode, encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n\n")
    try:
        os.chmod(env.credentials, 0o600)
    except OSError:
        pass
    return env.credentials


# ====================================================================== metrics, scenarios, recalculation
def metrics(stores, now=None):
    """The figures a scenario can change, all computed from the stored records by the live code (no stored totals)."""
    now = now or plan.current()
    state = board_state(stores.store.get())
    d = stores.demand
    reqs = d.requests()
    trips = state["trips"]
    iso = now.isoformat(timespec="seconds")
    vols = state["volunteers"]
    free = [h["free"] for h in state["hubs"].values() if h["free"] is not None]
    return {
        "available_blankets": state["supply"] or 0, "outstanding_demand": state["need"] or 0,
        "open_pickups": sum(1 for p in state["pickups"].values() if p["status"] == "open" and not p["lapsed"]),
        "active_deliveries": len(trips),
        "available_volunteers": sum(1 for c, v in vols.items() if c not in trips and v["from"] <= iso < v["until"]),
        "verified_requirements": sum(1 for r in reqs if r["status"] == "verified"),
        "awaiting_verification": sum(1 for r in reqs if r["status"] in dm.OPEN),
        "expired_requirements": sum(1 for r in reqs if r["status"] == "expired"),
        "collection_points_needing_attention": sum(1 for h in state["hubs"].values() if h["issue"]),
        "deliveries_needing_reconciliation": sum(1 for t in trips.values() if t["status"] == "RECONCILIATION_REQUIRED"),
        "citizen_reports_open": sum(1 for r in d.reports() if r["status"] in ("new", "follow_up")),
        "largest_free_stock": max(free) if free else 0,
        "blankets_in_transit": state["ops"]["totals"]["in_transit"], "blankets_delivered": state["ops"]["totals"]["delivered_qty"],
    }


class Ctx:
    def __init__(self, stores, now=None):
        from demo_seed import Board, OFFICER
        import secrets
        self.stores, self.store, self.d = stores, stores.store, stores.demand
        self.now = (now or datetime.now(IST)).replace(second=0, microsecond=0)
        self.board = Board(stores.store, "sc" + secrets.token_hex(3))
        self.officer = OFFICER
        self.actions = []
        self.extra = {}
        self.traffic = None   # a simulated traffic scenario the server should apply once this one has run (U and Z)
        self.traffic_pickup = None
        self.world = world(stores.demand)

    def run(self, action, by, note, **kw):
        res = self.board.run(action, by, **kw)
        self.actions.append(f"{action}: {res['message']}" if res.get("message") else action)
        return res

    def state(self):
        return board_state(self.store.get())

    def vc(self, key):
        """Display form of a volunteer code (board keys are case-folded)."""
        return next((v["code"] for v in self.world.get("volunteers", []) if v["code"].casefold() == str(key).casefold()), str(key))

    def numbers(self):
        return plan.numbers(self.store.get(), plan.current())

    def location(self, key):
        c = self.d.coords().get(key) or self.d.locations().get(key)
        return (c["lat"], c["lon"]) if c else None

    def spare_shelters(self, near=None, count=1):
        """Located shelters with no requirement yet, nearest to `near` (lat, lon) first."""
        used = {r["code"] for r in self.d.requests()} | {s["ref"]["code"] for s in self.state()["sites"].values() if s.get("ref")}
        locs = self.d.locations()
        rows = []
        for code in self.world.get("spare_shelters", []):
            l = locs.get(f"shelter:{code}")
            if code not in used and l:
                rows.append((geo.km(near, (l["lat"], l["lon"])) if near else 0, code))
        rows.sort()
        if count is None:  # every one, nearest first
            return [c for _, c in rows]
        out = [c for _, c in rows[:count]]
        if len(out) < count:
            raise RuntimeError("No unused located shelters are left. Reset the demonstration.")
        return out

    def requirement(self, code, qty, urgency="high", *, verify=True, days=5, ago=None, valid_until=None, reason="SIMULATED scenario shortage. Not submitted by the shelter."):
        import secrets
        from demo_seed import OFFICER, local
        official = dm.official_shelters(self.store)[code]
        now = plan.current()
        body = {"submission_id": "demo-scenario-" + secrets.token_hex(8), "org_type": "government_shelter", "code": code, "area": "Delhi", "city": "delhi",
                "people": max(10, qty // 2), "usable": 0, "requested": qty, "incoming": 0, "reason": reason, "needed_by": local(now + timedelta(days=3)),
                "urgency": urgency, "designation": "Demonstration data (simulated)", "contact_method": "official_channel", "accurate": True, "consent": True}
        res = dm.submit_request(self.d, self.store, body, "192.0.2." + str(secrets.randbelow(250) + 1), source="demo_seed")
        if verify:
            dm.act(self.d, self.store, "start", {"ref": res["reference"]}, OFFICER)
            dm.act(self.d, self.store, "verify", {"ref": res["reference"], "attested": True, "method": "telephone", "confirmed_qty": qty, "urgency": urgency,
                                                  "valid_until": local(valid_until or now + timedelta(days=days)), "note": "Simulated verification."}, OFFICER)
        self.actions.append(f"requirement {res['reference']}: {qty} blankets at {official['name']} ({urgency})" + (" verified" if verify else " awaiting verification"))
        return res["reference"], official["name"]

    def pickup(self, hub_key, code, qty, pickup_hours=3, deliver_hours=6):
        now = plan.current()
        before = set(self.store.get()["pickups"])
        self.run("pickup", self.officer.code, "post", hub=hub_key, site=f"ns-{code}", quantity=qty, pickup_by=(now + timedelta(hours=pickup_hours)).isoformat(timespec="seconds"),
                 deliver_by=(now + timedelta(hours=deliver_hours)).isoformat(timespec="seconds"))
        return (set(self.store.get()["pickups"]) - before).pop()

    def best_hub(self, qty, near=None):
        hubs, _ = self.numbers()
        rows = []
        for k, h in hubs.items():
            if h["issue"] or (h["free"] - h["posted"]) < qty:
                continue
            l = self.location("hub:" + k)
            rows.append((geo.km(near, (l["lat"], l["lon"])) if (near and l) else 0, k))
        if not rows:
            raise RuntimeError("No collection point has enough unreserved stock for this scenario.")
        return min(rows)[1]

    def eligible(self, pid):
        import optimise
        P, _, _ = optimise.build_problem(self.store.get(), plan.current())
        return P["elig"].get(pid, [])

    def baseline(self):
        """Exact-or-bounded baseline allocation of the current open pickups (one solve, default limits)."""
        import optimise
        P, v, _ = optimise.build_problem(self.store.get(), plan.current())
        r = optimise.solve(P)
        return P, r


def _solve_note(r):
    status = r.get("status")
    return {"value": r["value"], "upper": r["upper"], "proven": status in ("optimal", "proven") or (r["value"] is not None and r["value"] == r["upper"])}


def sc_a(c):
    qty = 40
    hub = c.best_hub(qty)
    code = c.spare_shelters(near=c.location("hub:" + hub))[0]
    ref, name = c.requirement(code, qty, "high")
    pid = c.pickup(hub, code, qty)
    n = len(c.eligible(pid))
    return f"{name} now has a verified requirement for {qty} blankets. {c.state()['hubs'][hub]['name']} has the stock and {n} volunteer(s) are eligible for pickup {pid}."


def sc_b(c):
    state = c.state()
    gap = (state["supply"] or 0) - (state["need"] or 0)
    added, codes = 0, c.spare_shelters(count=9)
    for code in codes:
        if added > gap:   # enough has been added for verified demand to exceed the blankets available
            break
        c.requirement(code, 150, "critical" if added % 300 == 0 else "high")
        added += 150
    after = c.state()
    return (f"Verified demand rose by {added} blankets to {after['need']}, above the {after['supply']} blankets available. "
            "No pickup was posted: the plan can only cover part of this, and the shortage is shown, not hidden.")


def sc_c(c):
    state = c.state()
    iso = c.now.isoformat(timespec="seconds")
    vols = [(code, v) for code, v in state["volunteers"].items() if code not in state["trips"] and v["from"] <= iso < v["until"]]
    hub = max((k for k, h in state["hubs"].items() if not h["issue"]), key=lambda k: state["hubs"][k]["free"])
    hl = c.location("hub:" + hub)
    near = sorted(((geo.km(hl, c.location("volunteer:" + code)), code, v["capacity"]) for code, v in vols if c.location("volunteer:" + code)))[:3]
    biggest_near = max(cap for _, _, cap in near)
    larger = sorted(v["capacity"] for code, v in vols if v["capacity"] > biggest_near and code not in {n[1] for n in near})
    qty = min(larger[0] if larger else biggest_near + 1, state["hubs"][hub]["free"])
    code = c.spare_shelters(near=hl)[0]
    c.requirement(code, qty, "high")
    pid = c.pickup(hub, code, qty)
    elig = c.eligible(pid)
    txt = ", ".join(f"{c.vc(code)} (capacity {cap}, {km:.1f} km)" for km, code, cap in near)
    return (f"Pickup {pid} needs {qty} blankets. The three volunteers nearest {state['hubs'][hub]['name']} can carry {txt}, so none of them is eligible. "
            f"{len(elig)} volunteer(s) with enough capacity are registered further away ({', '.join(c.vc(e) for e in elig) or 'none'}); distance is advisory and not part of the plan.")


def _critical_volunteer(c):
    """The assigned volunteer whose withdrawal costs the most planned blankets (one extra solve per assigned volunteer)."""
    import optimise
    P, r = c.baseline()
    if not r["assign"]:
        raise RuntimeError("Nothing is assigned at the moment. Load scenario A or reset the demonstration.")
    loads = {}
    for pid, vol in r["assign"].items():
        loads.setdefault(vol, []).append(pid)
    best = None
    for vol in sorted(loads):
        w = optimise.solve(P, remove=(vol,))
        loss = (r["value"] or 0) - (w["value"] or 0)
        key = (loss, max(P["pickups"][p]["qty"] for p in loads[vol]))
        if best is None or key > best[0]:
            best = (key, vol, loss)
    _, vol, loss = best
    return P, r, vol, loss, max(P["pickups"][p]["qty"] for p in loads[vol])


def sc_d(c):
    P, r, vol, loss, qty = _critical_volunteer(c)
    before = _solve_note(r)
    c.run("unavailable", vol, "withdraw", driver=vol)
    P2, r2 = c.baseline()
    after = _solve_note(r2)
    lost = sorted(set(r["assign"]) - set(r2["assign"]))
    c.extra = {"planned_before": before["value"], "planned_after": after["value"], "proven": before["proven"] and after["proven"]}
    return (f"{c.vc(vol)} (the most critical volunteer: withdrawing costs {loss} planned blankets) withdrew. Planned blankets moved from {before['value']} to {after['value']}"
            f"{'' if before['proven'] and after['proven'] else ' (at least one solve is bounded, not proven)'}; pickups no longer covered: {', '.join(lost) or 'none'}.")


def sc_e(c):
    P, r, vol, loss, qty = _critical_volunteer(c)
    before = _solve_note(r)
    st = c.state()
    reserve = [v for v in c.world.get("volunteers", []) if v["group"] == "unavailable" and v["code"].casefold() not in st["volunteers"] and v["capacity"] >= qty]
    if not reserve:
        return (f"{c.vc(vol)} carries {qty} blankets and no spare volunteer can carry that much, so there is no feasible backup. "
                "The plan shows the single point of failure (scenario F's situation).")
    b = min(reserve, key=lambda v: v["capacity"])
    until = (c.now + timedelta(hours=10)).isoformat(timespec="seconds")
    c.run("available", b["code"], "register backup", driver=b["code"], quantity=b["capacity"], until=until, **{"from": c.now.isoformat(timespec="seconds")})
    c.run("unavailable", vol, "withdraw", driver=vol)
    after = _solve_note(c.baseline()[1])
    keep = after["value"] is not None and before["value"] is not None and after["value"] >= before["value"]
    c.extra = {"planned_before": before["value"], "planned_after": after["value"], "proven": before["proven"] and after["proven"]}
    return (f"{b['code']} (capacity {b['capacity']}) registered as a backup, then {c.vc(vol)} (loss if withdrawn alone: {loss}) withdrew. Planned blankets: "
            f"{before['value']} before, {after['value']} after ({'capacity preserved' if keep else 'capacity reduced'})"
            f"{'' if before['proven'] and after['proven'] else '; at least one solve is bounded, not proven'}.")


def sc_f(c):
    st = c.state()
    iso = c.now.isoformat(timespec="seconds")
    vols = sorted(((v["capacity"], code) for code, v in st["volunteers"].items() if code not in st["trips"] and v["from"] <= iso < v["until"] and v["until"] > (c.now + timedelta(hours=7)).isoformat(timespec="seconds")), reverse=True)
    cap, vol = vols[0]
    hub = c.best_hub(min(cap, 40), near=None)
    free = c.numbers()[0][hub]
    hub = max((k for k, h in c.numbers()[0].items() if not h["issue"]), key=lambda k: c.numbers()[0][k]["free"] - c.numbers()[0][k]["posted"])
    qty = min(cap, c.numbers()[0][hub]["free"] - c.numbers()[0][hub]["posted"])
    code = c.spare_shelters(near=c.location("hub:" + hub))[0]
    c.requirement(code, qty, "critical")
    pid = c.pickup(hub, code, qty, 5, 9)
    elig = c.eligible(pid)
    return (f"Pickup {pid} needs {qty} blankets and only {', '.join(c.vc(e) for e in elig) or 'nobody'} can carry it. If {c.vc(vol)} withdraws there is no feasible backup: "
            "the plan shows it as a single point of failure and recommends recruiting a larger vehicle.")


def sc_g(c):
    trips = c.state()["trips"]
    pick = next(((k, t) for k, t in trips.items() if t["state"] == "moving" and not t.get("delivered") and not t.get("returned")), None)
    if not pick:
        raise RuntimeError("No delivery is in transit. Load scenario A or reset.")
    code, t = pick
    n = max(1, round(t["qty"] * 0.5))
    c.run("receive", code, "partial receipt", driver=code, quantity=n)
    site = c.state()["sites"].get(t["site"], {}).get("name", t["site"])
    return f"{site} confirmed only {n} of {t['qty']} blankets from {c.vc(code)}. The delivery is now partially delivered and {t['qty'] - n} remain in transit; the shelter's outstanding figure fell by {n}."


def sc_h(c):
    hubs, _ = c.numbers()
    cand = [(h["committed"], k) for k, h in hubs.items() if h["committed"] > 0 and not h["issue"]]
    if not cand:
        raise RuntimeError("No collection point has reserved stock. Reset the demonstration.")
    committed, key = max(cand)
    h = hubs[key]
    new = max(0, committed - max(3, committed // 4))
    code = next(w["code"] for w in [{"code": s["code"], "key": s["key"]} for s in c.world["suppliers"]] if w["key"] == key)
    until = (c.now + timedelta(days=3)).isoformat(timespec="seconds")
    c.run("count", code, "recount", name=h["name"], quantity=new, until=until, reason="Physical recount found fewer blankets (simulated).")
    st = c.state()
    flagged = [t["id"] for t in st["trips"].values() if t["status"] == "RECONCILIATION_REQUIRED"]
    return (f"{h['name']} reported {new} blankets on hand against {committed} reserved. Deliveries needing reconciliation: {', '.join(flagged) or 'none'}. "
            "Nothing is moved automatically: a Duty Officer decides.")


def sc_i(c):
    code = c.spare_shelters()[0]
    sim = c.now - timedelta(days=3)
    previous = plan.set_clock(lambda: sim)
    try:
        ref, name = c.requirement(code, 60, "high", valid_until=c.now - timedelta(days=1))
    finally:
        plan.set_clock(previous)
    c.d.sweep()
    return f"{name}: a requirement verified three days ago lapsed a day ago. It is shown as expired and is excluded from priority and recommendations until the shelter reconfirms."


def sc_j(c):
    import secrets
    from demo_seed import local
    areas = c.world.get("suppliers", [])
    area = areas[0]["area"] if areas else "Rohini"
    made = []
    for ago in (150, 40):
        sim = c.now - timedelta(minutes=ago)
        previous = plan.set_clock(lambda sim=sim: sim)
        try:
            res = dm.submit_report(c.d, {"submission_id": "demo-scenario-" + secrets.token_hex(8), "location_type": "bridge", "area": area, "landmark": "Footbridge steps near the market",
                                         "people": 6, "assistance": "blankets", "observed_at": local(sim - timedelta(minutes=20)),
                                         "notes": "SIMULATED overlapping citizen report.", "follow_up": False}, "198.51.100." + str(secrets.randbelow(250) + 1))
        finally:
            plan.set_clock(previous)
        made.append(res["reference"])
    pending = [r for r in c.d.requests(("pending", "under_verification"))]
    extra = ""
    if pending:
        base = pending[0]
        try:
            ref, _ = c.requirement(base["code"], base["requested"] + 5, "normal", verify=False)
            extra = f" A second request for {base['name']} ({ref}) duplicates {base['ref']}."
        except Exception:
            extra = ""
    flagged = [r for r in dm.list_reports(c.d, {})["items"] if r.get("related")]
    return f"Two overlapping citizen reports ({', '.join(made)}) were added. {len(flagged)} report(s) are now flagged as possible duplicates for an officer to compare.{extra}"


# ====================================================================== Phase 5B: geographical scenarios K to R
# Each one creates records through the ordinary command path and then ASKS the routing engine what it makes of them.
# The sentences are built from the engine's answer; no outcome is written in advance.
def _routes(c):
    import route_api
    return route_api.Routes(c.store, c.d, c.stores.auth, demo=True, roster=lambda: roster_profile(c.d))


def _offset(point, north_km, east_km):
    from math import cos, radians
    lat, lon = point[0] + north_km / 111.0, point[1] + east_km / (111.0 * cos(radians(point[0])))
    return geo.check_point(lat, lon)


def _volunteer(c, tag, vehicle, capacity, point, max_km, hours=12):
    """Register one simulated volunteer at a known starting point. Returns the display code."""
    w = world(c.d)
    taken = {v["code"].casefold() for v in w.get("volunteers", [])} | set(c.store.get()["volunteers"])
    n = 1
    while f"dv-{tag}{n:02d}".casefold() in taken:
        n += 1
    code = f"DV-{tag}{n:02d}"
    lat, lon = point
    now = plan.current()
    until = (now + timedelta(hours=hours)).isoformat(timespec="seconds")
    c.run("available", code, "register", driver=code, quantity=capacity, until=until, **{"from": now.isoformat(timespec="seconds")})
    c.d.loc_set(f"volunteer:{code.casefold()}", round(lat, 4), round(lon, 4), "simulated", "demo_scenario", "demo", "Simulated starting point for a demonstration scenario.",
                "scenario", {"area": "Scenario start", "max_km": float(max_km), "until": until, "how": "simulated"})
    w.setdefault("volunteers", []).append({"code": code, "name": f"Scenario volunteer {code}", "vehicle": vehicle, "capacity": capacity, "area": "Scenario start",
                                           "max_km": max_km, "lat": lat, "lon": lon, "group": "scenario", "has_location": True})
    c.d.meta_set("demo_world", w)
    c.world = w
    return code


def _place(c, qty):
    """A collection point with `qty` unposted blankets whose simulated position is known, open at any hour."""
    w = world(c.d)
    accounts = c.stores.auth.all_owned("hub") if hasattr(c.stores.auth, "all_owned") else {}
    hubs, _ = c.numbers()
    rows = sorted((-(h["free"] - h["posted"]), k) for k, h in hubs.items()
                  if not h["issue"] and h["free"] - h["posted"] >= qty and k not in accounts and c.location("hub:" + k)
                  and h["until"] > (plan.current() + timedelta(hours=12)).isoformat(timespec="seconds"))
    if not rows:
        raise RuntimeError("No collection point has enough unreserved stock for this scenario. Reset the demonstration.")
    key = rows[0][1]
    return key, c.location("hub:" + key), c.state()["hubs"][key]["name"]


def _shelter_at(c, near, min_km=0.0, max_km=999.0):
    for code in c.spare_shelters(near=near, count=None):
        km = geo.km(near, c.location(f"shelter:{code}"))
        if min_km <= km <= max_km:
            return code
    return c.spare_shelters(near=near)[0]


def _row(detail, code):
    return next(r for r in detail["candidates"] if r["code"] == code.casefold())


def _verdict(r):
    if r["status"] == "feasible":
        return f"feasible: {r['km_total']:.1f} km, about {r['minutes']} min"
    if r["status"] == "rejected":
        return "ruled out: " + " ".join(x["detail"] for x in r["reasons"]).rstrip(".")
    return "needs verification: " + " ".join(x["detail"] for x in r["verify"]).rstrip(".")


def sc_k(c):
    qty = 30
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 1, 12)
    c.requirement(code, qty, "high")
    pid = c.pickup(hub, code, qty, 6, 10)
    near = _volunteer(c, "K", "bicycle", 5, _offset(hp, 0.3, 0.2), 15)
    far = _volunteer(c, "K", "van", 60, _offset(hp, -4.0, 1.5), 60)
    d = _routes(c).pickup(pid)
    a, b = _row(d, near), _row(d, far)
    c.extra = {"pickup": pid, "near": near, "far": far, "near_status": a["status"], "far_status": b["status"]}
    return f"Pickup {pid} is {qty} blankets from {hname}. {near} starts {a['km_to_supplier']:.1f} km away and is {_verdict(a)}. {far} starts {b['km_to_supplier']:.1f} km away and is {_verdict(b)}."


def sc_l(c):
    qty = 3
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 5, 14)
    c.requirement(code, qty, "critical")
    pid = c.pickup(hub, code, qty, 1.0, 1.75)
    near = _volunteer(c, "L", "none", 3, _offset(hp, 0.6, 0.0), 40)
    far = _volunteer(c, "L", "two_wheeler", 8, _offset(hp, -3.5, 0.0), 60)
    d = _routes(c).pickup(pid)
    a, b = _row(d, near), _row(d, far)
    c.extra = {"pickup": pid, "near": near, "far": far, "near_status": a["status"], "far_status": b["status"]}
    return f"Pickup {pid} must be delivered within 1 h 45 min. {near}, on foot {a['km_to_supplier']:.1f} km from {hname}, is {_verdict(a)}. {far}, on a motorcycle {b['km_to_supplier']:.1f} km away, is {_verdict(b)}."


def sc_m(c):
    qty = 20
    hub, hp, hname = _place(c, 2 * qty)
    code = _shelter_at(c, hp, 1, 10)
    c.requirement(code, 2 * qty, "high")
    short = c.pickup(hub, code, qty, 6, 10)
    vol = _volunteer(c, "M", "car", 40, _offset(hp, 0.5, 0.5), 80)
    before = _row(_routes(c).pickup(short), vol)
    blocked = [x for x in (c.d.meta_get("demo_blocked", []) or [])] + [[short, 2]]
    c.d.meta_set("demo_blocked", blocked)
    c.actions.append(f"route closure (simulated): {short}, collection point to shelter")
    after = _row(_routes(c).pickup(short), vol)
    sl = c.location(f"shelter:{code}")
    hubs, _ = c.numbers()
    others = sorted((geo.km(sl, c.location("hub:" + k)), k) for k, h in hubs.items()
                    if k != hub and not h["issue"] and h["free"] - h["posted"] >= qty and c.location("hub:" + k))
    text = ""
    c.extra = {"pickup": short, "before": before["status"], "after": after["status"]}
    if others:
        other = others[0][1]
        alt = c.pickup(other, code, qty, 6, 10)
        r = _row(_routes(c).pickup(alt), vol)
        c.extra["alternative"] = alt
        text = f" A second pickup {alt} from {hubs[other]['name']} avoids the closure; for it, {vol} is {_verdict(r)}."
    return f"{vol} could take {short} from {hname} ({_verdict(before)}). After a simulated closure between the collection point and the shelter, the same delivery is {_verdict(after)}.{text}"


def sc_n(c):
    api = _routes(c)
    before = api.criticality()
    rows = [r for r in before["rows"] if r["criticality"]]
    if not rows:
        raise RuntimeError("No single volunteer is critical at the moment. Load scenario K or reset the demonstration.")
    top = rows[0]
    c.run("unavailable", top["code"], "withdraw", driver=top["code"])
    after = _routes(c).intelligence()
    tie = f" ({len(top['tied_with'])} other volunteer(s) are equally critical)" if top["tied_with"] else ""
    c.extra = {"volunteer": top["code"], "criticality": top["criticality"], "planned_before": before["F"], "planned_after": after["metrics"]["planned_blankets"],
               "proven": before["exact"] and after["solver"]["exact"]}
    return (f"{c.vc(top['code'])} was among the most critical volunteers{tie}: the calculation said withdrawing them would cost {top['criticality']} deliverable blankets. "
            f"They withdrew, and deliverable blankets moved from {before['F']} to {after['metrics']['planned_blankets']}.")


def sc_o(c):
    qty = 95
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 0.5, 6)
    c.requirement(code, qty, "critical")
    pid = c.pickup(hub, code, qty, 6, 10)
    # Both drivers set a short distance limit that fits this journey and little else, so neither is needed elsewhere.
    reach = geo.km(hp, c.location(f"shelter:{code}")) * 1.35 + 1.6
    first = _volunteer(c, "O", "van", qty, _offset(hp, 0.3, 0.2), round(reach, 1))
    second = _volunteer(c, "O", "truck", qty, _offset(hp, -0.5, 0.3), round(reach, 1))
    before = _routes(c).intelligence()
    planned = next((r["volunteer"] for r in before["pickups"] if r["id"] == pid), None)
    gone = planned or first.casefold()
    c.run("unavailable", gone, "withdraw", driver=gone)
    api = _routes(c)
    after = api.intelligence()
    now_ = next((r["volunteer"] for r in after["pickups"] if r["id"] == pid), None)
    b, a = before["metrics"]["planned_blankets"], after["metrics"]["planned_blankets"]
    c.extra = {"pickup": pid, "withdrawn": gone, "replacement": now_, "planned_before": b, "planned_after": a}
    tail = f"{c.vc(now_)} now carries it" if now_ else "no volunteer in the new plan carries it"
    return f"Pickup {pid} ({qty} blankets) was planned for {c.vc(gone)}, who then withdrew; {tail}. Deliverable blankets: {b} before, {a} after ({'capacity preserved' if a >= b else 'capacity reduced'})."


def sc_p(c):
    state = c.state()
    qty = min(200, max([v["capacity"] for v in state["volunteers"].values()] or [0]) + 1)
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 1, 12)
    c.requirement(code, qty, "high")
    pid = c.pickup(hub, code, qty, 8, 14)
    vol = _volunteer(c, "P", "truck", qty, _offset(hp, -16.0, 0.0), 8)
    api = _routes(c)
    d = api.pickup(pid)
    r = _row(d, vol)
    c.extra = {"pickup": pid, "volunteer": vol, "status": r["status"], "codes": [x["code"] for x in r["reasons"]], "eligible": d["counts"]["feasible"]}
    return (f"Pickup {pid} needs {qty} blankets in one load. {vol} has the capacity but is {_verdict(r)} "
            f"{d['counts']['feasible']} volunteer(s) can complete it, so it {'is left unassigned and shown for manual coordination' if not d['counts']['feasible'] else 'can still be planned'}.")


def sc_q(c):
    qty = 25
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 7, 25)
    sl = c.location(f"shelter:{code}")
    c.requirement(code, 2 * qty, "high")
    far = c.pickup(hub, code, qty, 8, 14)
    vol = _volunteer(c, "Q", "van", 60, _offset(sl, 0.8, 0.6), 120)
    a = _row(_routes(c).pickup(far), vol)
    now = plan.current()
    n = 1 + sum(1 for k in c.store.get()["hubs"] if k.startswith("nearby relief point"))
    name = f"Nearby Relief Point {n} (Demo)"
    c.run("count", c.officer.code, "new supplier", name=name, organisation="Simulated new supplier", area="Near the shelter", quantity=qty + 15,
          until=(now + timedelta(days=2)).isoformat(timespec="seconds"), reason="New collection point offered stock (simulated)")
    lat, lon = _offset(sl, -0.7, 0.4)
    c.d.loc_set(f"hub:{name.casefold()}", round(lat, 5), round(lon, 5), "simulated", "demo_scenario", "demo", "Simulated position for a demonstration scenario.", "scenario", {"area": "Near the shelter", "name": name})
    close = c.pickup(name.casefold(), code, qty, 8, 14)
    b = _row(_routes(c).pickup(close), vol)
    c.extra = {"far": far, "near": close, "volunteer": vol, "far_km": a["km_to_shelter"], "near_km": b["km_to_shelter"]}
    return (f"From {hname}, the collection-to-shelter leg of {far} is {a['km_to_shelter']:.1f} km. A newly available supplier near the shelter offers {close}, where that leg is {b['km_to_shelter']:.1f} km. "
            f"For {vol} the first delivery is {_verdict(a)}; the second is {_verdict(b)}.")


def sc_r(c):
    qty = 20
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 8, 30)
    c.requirement(code, qty, "critical")
    pid = c.pickup(hub, code, qty, 0.2, 0.4)
    d = _routes(c).pickup(pid)
    late = sum(1 for r in d["candidates"] if any(x["code"] in ("collection_deadline", "delivery_deadline") for x in r["reasons"]))
    c.extra = {"pickup": pid, "eligible": d["counts"]["feasible"], "late": late}
    return (f"Pickup {pid} must be collected within 12 minutes and delivered within 24. {d['counts']['feasible']} volunteer(s) can do it; "
            f"{late} are ruled out because a deadline cannot be met. The pickup is flagged rather than assigned to someone who would arrive late.")


# ====================================================================== Phase 5B.1: scenarios S to Z
# Same rule as K to R: records are created through the ordinary commands, then the real planners are asked what they make of them, and the
# sentence is built from their answers. When a planner finds nothing (no trip worth combining, no detour), the sentence says so.
def _api_snapshot(c):
    api = _routes(c)
    doc = c.store.get()
    snap = api.snapshot(doc)
    return api, doc, snap, api._analyse(snap)[1]


def _probe(c, api, snap, hub, code, qty, vol):
    """What the router says about a delivery that has not been posted yet: the evaluation of `vol` for a pickup added to a copy of the snapshot."""
    import routing
    now = plan.current()
    probe = {"hub": hub, "site": f"ns-{code}", "qty": qty, "by": (now + timedelta(hours=8)).isoformat(timespec="seconds"),
             "deliver": (now + timedelta(hours=14)).isoformat(timespec="seconds"), "status": "open", "rev": 0}
    snap2 = {**snap, "pickups": {**snap["pickups"], "PROBE": probe}}
    return routing.evaluate(snap2, "PROBE", vol.casefold(), api.provider, api.model)


def _trip_text(trip, timed=True):
    stops = " → ".join(f"{s['site_name']} ({s['qty']})" for s in trip["stops"])
    when = f", about {trip['minutes']} min" if timed and trip.get("minutes") is not None else ""
    return f"{stops}: {trip['load']} of {trip['capacity']} blankets, {trip['km']} km{when}"


def _reach(c, hp, codes, slack=3.0):
    """A distance limit that fits the scenario's own neighbourhood and little else, so the planner's trip for the scenario's volunteer is made of the scenario's pickups."""
    return round(max(geo.km(hp, c.location(f"shelter:{code}")) for code in codes) * 1.4 + slack, 1)


def sc_s(c):
    each = 12
    hub, hp, hname = _place(c, 3 * each)
    pids = []
    codes = c.spare_shelters(near=hp, count=3)
    for code in codes:
        c.requirement(code, each, "high")
        pids.append(c.pickup(hub, code, each, 6, 10))
    vol = _volunteer(c, "S", "van", 60, _offset(hp, 0.4, 0.3), _reach(c, hp, codes))
    out = _routes(c).journeys()
    P = out["proposal"]
    trip = next((r for r in P["multi"] if r["volunteer"] == vol.casefold() and set(r["order"]) <= set(pids)), None) or next((r for r in P["multi"] if len(set(r["order"]) & set(pids)) >= 2), None)
    T = P["totals"]
    c.extra = {"pickups": pids, "volunteer": vol, "multi_stop": trip is not None, "trip": trip["order"] if trip else [], "trips_before": T["single"]["trips"], "trips_after": T["with_multi_stop"]["trips"]}
    if trip is None:
        return (f"{len(pids)} pickups of {each} blankets from {hname} were posted for three shelters, and {vol} (a van that carries 60) registered next to the collection point. "
                "The trip planner found no way to combine them without breaking a deadline or a capacity, so each stays a single delivery.")
    older = [p for p in trip["order"] if p not in pids]
    note = f" (it also takes {', '.join(older)}, a pickup that was already open)" if older else ""
    return (f"{len(pids)} pickups of {each} blankets from {hname} go to {len(codes)} different shelters. The planner offers one trip for {c.vc(trip['volunteer'])}: collect once, then deliver "
            f"{_trip_text(trip, out['provider']['has_duration'])}{note}. Across the whole plan, trips go from {T['single']['trips']} to {T['with_multi_stop']['trips']} and distance from "
            f"{T['single']['km']} to {T['with_multi_stop']['km']} km (estimates). The officer assigns the trip, or the volunteer claims it; nothing was reserved.")


def sc_t(c):
    api, doc, snap, A = _api_snapshot(c)
    if not A["plan"]["assign"]:
        raise RuntimeError("Nothing is planned at the moment. Load scenario A or reset the demonstration.")
    import reallocation
    pid = max(A["plan"]["assign"], key=lambda p: (snap["pickups"][p]["qty"], p))
    vol = A["plan"]["assign"][pid]
    site = (snap["sites"].get(snap["pickups"][pid]["site"]) or {}).get("name", "")
    qty = snap["pickups"][pid]["qty"]
    ref = reallocation.summarise(snap, A, doc)                       # the plan as the officer last reviewed it
    c.run("assign", c.officer.code, "confirm the planned volunteer", pickup=pid, driver=vol, reason="Duty Officer confirmed the recommended volunteer (simulated).")
    c.run("unavailable", vol, "withdraw", driver=vol)
    api2, doc2, snap2, A2 = _api_snapshot(c)
    cur = reallocation.summarise(snap2, A2, doc2)
    prop = reallocation.propose(ref, cur, snap2, A2, doc2)
    alerts = [a for a in reallocation.commitment_alerts(doc2, snap2, api2.provider, api2.model) if a["pickup"] == pid]
    T = prop["totals"]
    c.extra = {"pickup": pid, "withdrawn": vol, "events": sorted({e["kind"] for e in prop["events"]}), "changes": len(prop["changes"]), "lost": T["lost_blankets"],
               "recovered": T["recovered_blankets"], "locked": bool(alerts), "candidates": [x["volunteer"] for x in (alerts[0]["candidates"] if alerts else [])]}
    cand = alerts[0]["candidates"] if alerts else []
    best = f" {c.vc(cand[0]['volunteer'])} could take it over ({cand[0]['km']:.1f} km, about {cand[0]['minutes']} min); {len(cand)} volunteer(s) are possible in all." if cand else " No other volunteer can take it as things stand."
    return (f"{c.vc(vol)} was planned for {pid} ({qty} blankets to {site}); the officer confirmed it and then {c.vc(vol)} withdrew. The reservation stays locked to {c.vc(vol)} until an officer decides.{best} "
            f"The recalculated plan differs for {len(prop['changes'])} other pickup(s): {T['lost_blankets']} planned blankets lost, {T['recovered_blankets']} recovered. Nothing was reassigned automatically.")


def sc_u(c):
    import route_provider
    import traffic
    qty = 20
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 6, 18)
    c.requirement(code, qty, "high")
    vol = _volunteer(c, "U", "car", 40, _offset(hp, 0.5, 0.4), 60)
    api, doc, snap, A = _api_snapshot(c)
    e = _probe(c, api, snap, hub, code, qty, vol)
    if e["minutes_total"] is None or e["legs"][0]["minutes"] is None:
        raise RuntimeError("The routing provider gives no travel times, so a traffic scenario cannot change them. Load scenario K or reset.")
    total, first = e["minutes_total"], e["legs"][0]["minutes"]
    pid = c.pickup(hub, code, qty, (first + 25) / 60.0, (total * 1.2 + 10) / 60.0)   # fits normal conditions with a small margin
    d1 = api.pickup(pid)
    r1 = _row(d1, vol)
    base = api.provider
    heavy = traffic.SCENARIOS["heavy_congestion"]
    api2 = _routes(c)
    api2.provider = base.with_traffic(heavy) if hasattr(base, "with_traffic") else route_provider.TrafficProvider(base, heavy)
    d2 = api2.pickup(pid)
    r2 = _row(d2, vol)
    c.traffic = "heavy_congestion"
    c.extra = {"pickup": pid, "volunteer": vol, "normal": r1["status"], "congested": r2["status"], "normal_minutes": r1["minutes"], "congested_minutes": r2["minutes"],
               "eligible_normal": d1["counts"]["feasible"], "eligible_congested": d2["counts"]["feasible"]}
    return (f"Pickup {pid} ({qty} blankets from {hname}) was posted with a deadline that fits normal conditions. For {vol} it is {_verdict(r1)}. Under simulated heavy congestion "
            f"(arterial roads 2.4x, collectors 2x, local streets 1.4x; not live traffic) it is {_verdict(r2)}. {d2['counts']['feasible']} volunteer(s) can still complete it "
            f"(before: {d1['counts']['feasible']}); {'it is left unassigned and shown for manual coordination' if not d2['counts']['feasible'] else 'it is planned with the volunteers who still can'}. The scenario stays in force until cleared in the Traffic card.")


def sc_v(c):
    import reallocation
    qty = 20
    hub, hp, hname = _place(c, 2 * qty)
    codes = c.spare_shelters(near=hp, count=2)
    pids = []
    for code in codes:
        c.requirement(code, qty, "high")
        pids.append(c.pickup(hub, code, qty, 6, 10))
    for i in range(2):
        _volunteer(c, "V", "car", 30, _offset(hp, 0.3, 0.2 + 0.2 * i), 60)
    api, doc, snap, A = _api_snapshot(c)
    ref = reallocation.summarise(snap, A, doc)
    on_hand = doc["hubs"][hub]["quantity"]
    nums = c.numbers()[0][hub]
    posted = sum(p["qty"] for p in snap["pickups"].values() if p["hub"] == hub)
    target = nums["committed"] + max(0, posted - qty)    # one pickup's worth short of what is posted against this collection point
    c.run("count", c.officer.code, "recount", name=c.state()["hubs"][hub]["name"], quantity=target,
          until=(plan.current() + timedelta(days=2)).isoformat(timespec="seconds"), reason="A physical recount found fewer blankets (simulated).")
    api2, doc2, snap2, A2 = _api_snapshot(c)
    cur = reallocation.summarise(snap2, A2, doc2)
    prop = reallocation.propose(ref, cur, snap2, A2, doc2)
    T = prop["totals"]
    c.extra = {"hub": hub, "pickups": pids, "on_hand_before": on_hand, "on_hand_after": target, "planned_before": ref["blankets"], "planned_after": cur["blankets"],
               "events": sorted({e["kind"] for e in prop["events"]}), "lost": T["lost_blankets"]}
    kept = [p for p in pids if p in cur["assign"]]
    return (f"{hname} was counted again and found {on_hand - target} fewer blankets than recorded ({on_hand} → {target}), {posted} of them now posted for collection; two of those pickups are {qty} each. "
            f"The plan recalculated from the new stock: planned blankets {ref['blankets']} → {cur['blankets']}; {len(kept)} of the two pickups can still be covered"
            f"{' (' + ', '.join(kept) + ')' if kept else ''}, {T['lost_blankets']} blankets are no longer deliverable. The reallocation panel lists the stock change as the event.")


def sc_w(c):
    qtys = [24, 20, 18, 22]
    hub, hp, hname = _place(c, sum(qtys))
    pids = []
    shelters = c.spare_shelters(near=hp, count=4)
    for code, q in zip(shelters, qtys):
        c.requirement(code, q, "high")
        pids.append(c.pickup(hub, code, q, 6, 11))
    cap = 66
    vol = _volunteer(c, "W", "van", cap, _offset(hp, 0.4, 0.3), _reach(c, hp, shelters))
    api = _routes(c)
    out = api.journeys()
    P = out["proposal"]
    trip = next((r for r in P["multi"] if r["volunteer"] == vol.casefold() and set(r["order"]) <= set(pids)), None)
    snap = api.snapshot()
    plan_assign = api._analyse(snap)[1]["plan"]["assign"]
    left = [p for p in pids if not trip or p not in trip["order"]]
    c.extra = {"pickups": pids, "capacity": cap, "total": sum(qtys), "trip": trip["order"] if trip else [], "load": trip["load"] if trip else 0, "left": left,
               "left_planned": {p: plan_assign.get(p) for p in left}}
    over = f"All four loads total {sum(qtys)} blankets and {vol} carries {cap}, so they cannot ride together. "
    if trip is None:
        return over + "The planner found no trip worth combining for this vehicle; each load stays a single delivery."
    who = "; ".join(f"{p} → {c.vc(plan_assign[p])}" if plan_assign.get(p) else f"{p} has no volunteer in the plan yet" for p in left) or "none"
    return (over + f"The planner's trip for {c.vc(trip['volunteer'])} takes {_trip_text(trip, out['provider']['has_duration'])} and stops there (spare {trip['spare']}). "
            f"The load left out ({', '.join(left) or 'none'}) is planned separately: {who}. Capacity is checked for every stage of the trip, never exceeded.")


def sc_x(c):
    qty = 5
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 10, 25)
    c.requirement(code, qty, "critical")
    near = _volunteer(c, "X", "bicycle", 5, _offset(hp, 0.2, 0.2), 40)
    far = _volunteer(c, "X", "car", 40, _offset(hp, -3.0, 1.0), round(geo.km(hp, c.location(f"shelter:{code}")) * 1.4 + 6.0, 1))   # a journey limit that fits this delivery
    api, doc, snap, A = _api_snapshot(c)
    e = _probe(c, api, snap, hub, code, qty, far)
    if e["minutes_total"] is None:
        raise RuntimeError("The routing provider gives no travel times, so arrival cannot be compared with a deadline. Load scenario K or reset.")
    pid = c.pickup(hub, code, qty, (e["legs"][0]["minutes"] + 25) / 60.0, (e["minutes_total"] * 1.12 + 3) / 60.0)
    d = _routes(c).pickup(pid)
    a, b = _row(d, near), _row(d, far)
    ranked = sorted((r for r in d["candidates"] if r["km_to_supplier"] is not None), key=lambda r: r["km_to_supplier"])
    c.extra = {"pickup": pid, "nearest": ranked[0]["code"] if ranked else None, "near": near, "far": far, "near_status": a["status"], "far_status": b["status"],
               "recommended": next((r["code"] for r in d["candidates"] if r["recommended"]), None)}
    rec = c.extra["recommended"]
    who = f"The plan assigns it to {c.vc(rec)}." if rec else "The plan assigns it to no one yet: every volunteer who could complete it is more useful on another pickup."
    return (f"Pickup {pid} ({qty} blankets, {hname} to a shelter about {b['km_to_shelter']:.0f} km away). The volunteer nearest the collection point is {near}, on a bicycle {a['km_to_supplier']:.1f} km away: {_verdict(a)}. "
            f"{far}, in a car {b['km_to_supplier']:.1f} km away: {_verdict(b)}. Distance alone would pick the cyclist; eligibility is decided by whether the delivery deadline can be met. {who}")


def sc_y(c):
    qty = 95
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 0.5, 8)
    c.requirement(code, qty, "critical")
    pid = c.pickup(hub, code, qty, 6, 11)
    reach = geo.km(hp, c.location(f"shelter:{code}")) * 1.35 + 1.6
    _volunteer(c, "Y", "van", qty, _offset(hp, 0.3, 0.2), round(reach, 1))
    _volunteer(c, "Y", "truck", qty, _offset(hp, -0.5, 0.3), round(reach, 1))
    api, doc, snap, A = _api_snapshot(c)
    planned = A["plan"]["assign"].get(pid)
    if not planned:
        raise RuntimeError("No volunteer could carry the scenario's pickup. Reset the demonstration.")
    detail = api.pickup(pid)
    backup = detail["backup"]
    before = A["plan"]["value"]
    c.run("unavailable", planned, "withdraw", driver=planned)
    api2, doc2, snap2, A2 = _api_snapshot(c)
    after = A2["plan"]["value"]
    now_ = A2["plan"]["assign"].get(pid)
    best = next((o for o in backup.get("options", []) if o["status"] in ("feasible", "feasible_capacity_loss")), None)
    c.extra = {"pickup": pid, "planned": planned, "backup_status": backup.get("status"), "backup": best["volunteer"] if best else None, "replacement": now_,
               "planned_before": before, "planned_after": after, "proven": bool(A["plan"]["exact"] and A2["plan"]["exact"])}
    tail = f"{c.vc(now_)} carries it" if now_ else "nobody carries it"
    return (f"Pickup {pid} ({qty} blankets) was planned for {c.vc(planned)}. The backup analysis, run before anything went wrong, said: {backup.get('summary')} "
            f"Then {c.vc(planned)} withdrew and {tail}: deliverable blankets {before} before, {after} after "
            f"({'no allocation lost' if (after or 0) >= (before or 0) else 'capacity reduced'}{'' if c.extra['proven'] else '; at least one solve is bounded, not proven'}).")


def sc_z(c):
    import route_provider
    qty = 20
    hub, hp, hname = _place(c, qty)
    code = _shelter_at(c, hp, 3, 14)
    c.requirement(code, qty, "high")
    pid = c.pickup(hub, code, qty, 6, 10)
    vol = _volunteer(c, "Z", "car", 40, _offset(hp, 0.5, 0.5), 80)
    api = _routes(c)
    base = api.provider
    a = {**c.d.coords().get("hub:" + hub), "state": "simulated"} if c.d.coords().get("hub:" + hub) else {"lat": hp[0], "lon": hp[1], "state": "simulated"}
    sl = c.location(f"shelter:{code}")
    b = {"lat": sl[0], "lon": sl[1], "state": "simulated"}
    if hasattr(base, "closure_on_route"):
        before = base.route(a, b, "car")
        t, note = base.closure_on_route(a, b, "car", key="road_closure")
        if t is None or before["status"] != "ok":
            raise RuntimeError("There is no road route between the collection point and the shelter to close. Reset the demonstration.")
        after = base.with_traffic(t).route(a, b, "car")
        c.traffic, c.traffic_pickup = "road_closure", pid
        different = after["status"] == "ok" and after.get("seg_ids") != before.get("seg_ids")
        c.extra = {"pickup": pid, "provider": "road_network", "closed_segments": len(t.closed), "before_km": before["km"], "after_km": after["km"] if after["status"] == "ok" else None,
                   "different_route": bool(different)}
        if after["status"] != "ok":
            return f"{note} With those roads closed the road network finds no route between {hname} and the shelter: {after['detail']} The delivery is ruled out rather than shown as a straight line."
        return (f"{note} The route from {hname} to the shelter was {before['km']:.1f} km, about {before['minutes']} min. With the closure the planner searched the road network again and found a "
                f"{'genuinely different' if different else 'similar'} route of {after['km']:.1f} km, about {after['minutes']} min ({after['km'] - before['km']:+.1f} km, {after['minutes'] - before['minutes']:+d} min). "
                "The closure is simulated: it is not a report of a real closure.")
    blocked = [x for x in (c.d.meta_get("demo_blocked", []) or [])] + [[pid, 2]]
    c.d.meta_set("demo_blocked", blocked)
    c.actions.append(f"route closure (simulated): {pid}, collection point to shelter")
    r = _row(_routes(c).pickup(pid), vol)
    c.extra = {"pickup": pid, "provider": base.kind, "different_route": False, "alternative_calculated": False, "status": r["status"]}
    return (f"This installation has no road network loaded (routing: {base.describe()['label']}), so no alternative path can be calculated and none is claimed. The closure is recorded as the delivery's "
            f"route being unavailable: for {vol} it is now {_verdict(r)}. Run tools/setup_road_network.py to download the road network and WarmLink will route around closures on real roads.")


SCENARIOS = {
    "A": ("Enough inventory and eligible volunteers", "A new verified requirement, a collection point with the stock and several volunteers who can carry it.", sc_a),
    "B": ("Demand exceeds supply", "Verified demand rises above the blankets available. The shortage is shown, not hidden.", sc_b),
    "C": ("Nearby volunteer has insufficient capacity", "The closest volunteers cannot carry the load; farther, larger vehicles can. Distance is advisory.", sc_c),
    "D": ("A volunteer becomes unavailable", "The volunteer carrying the largest planned load withdraws; the plan is recomputed.", sc_d),
    "E": ("Backup volunteer preserves capacity", "A backup registers, then the planned volunteer withdraws; total capacity is preserved.", sc_e),
    "F": ("Pickup with no feasible backup", "A pickup only one volunteer can carry. If they withdraw, nobody can.", sc_f),
    "G": ("Partial delivery", "A shelter accepts only part of a delivery. Delivered, in transit and outstanding stay consistent.", sc_g),
    "H": ("Supplier reports reduced physical stock", "A recount finds fewer blankets than are reserved. Affected deliveries need reconciliation.", sc_h),
    "I": ("Expired requirement", "A verified requirement passes its validity time and drops out of recommendations.", sc_i),
    "J": ("Overlapping or duplicate citizen report", "Two reports about the same place and a duplicate request are flagged for officer review.", sc_j),
    "K": ("Nearest volunteer lacks capacity", "A cyclist is next to the collection point but cannot carry the load; a van farther away can.", sc_k),
    "L": ("Farther volunteer meets the deadline", "A walker is closest but would arrive too late; a motorcycle farther away arrives in time.", sc_l),
    "M": ("Shorter route unavailable", "The road from a collection point to a shelter is closed (simulated); another collection point is offered.", sc_m),
    "N": ("Withdrawal reduces deliverable blankets", "A geographically critical volunteer withdraws and the plan is recomputed.", sc_n),
    "O": ("Another volunteer prevents the loss", "The planned volunteer for a large pickup withdraws and another nearby vehicle takes over.", sc_o),
    "P": ("Geography leaves a pickup unassigned", "The only vehicle large enough starts too far away for its driver's distance limit.", sc_p),
    "Q": ("New supplier shortens the journey", "A collection point opens next to a shelter; the same delivery becomes much shorter.", sc_q),
    "R": ("Deadline cannot be met", "A pickup is posted with less time than any journey takes. It is flagged, not assigned.", sc_r),
    "S": ("One volunteer delivers to several shelters", "Three small loads from one collection point go to three shelters in one trip.", sc_s),
    "T": ("Dynamic reallocation after a withdrawal", "A volunteer with a confirmed assignment withdraws. The reservation stays locked; the revised plan and replacements are shown.", sc_t),
    "U": ("Route infeasible due to congestion", "A delivery that fits normal conditions cannot meet its deadline under simulated heavy congestion.", sc_u),
    "V": ("Supplier stock reduction changes the plan", "A recount finds fewer blankets; the plan is recalculated and the lost deliveries are shown.", sc_v),
    "W": ("Vehicle completes several deliveries within capacity", "Four loads, one vehicle: the trip takes as many as fit and stops at the vehicle's capacity.", sc_w),
    "X": ("Nearest volunteer misses the deadline", "The closest volunteer cannot reach the shelter in time; a farther one can.", sc_x),
    "Y": ("Backup volunteer prevents allocation loss", "The planned volunteer for a large pickup withdraws; the backup analysis said nothing would be lost, and the new plan confirms it.", sc_y),
    "Z": ("Road closure needs an alternative route", "Roads on a delivery's route close. A road network finds the genuinely different route; with estimates nothing is invented.", sc_z),
}


def scenario_list():
    return [{"key": k, "title": t, "summary": s} for k, (t, s, _) in SCENARIOS.items()]


def apply_scenario(stores, key, now=None):
    if key not in SCENARIOS:
        raise AuthError("Unknown scenario.", 404, "not_found")
    title, _, fn = SCENARIOS[key]
    c = Ctx(stores, now)
    before = metrics(stores, c.now)
    try:
        result = fn(c)
    except RuntimeError as exc:
        raise AuthError(str(exc), 409, "scenario_unavailable")
    after = metrics(stores, c.now)
    entry = {"key": key, "title": title, "time": datetime.now(IST).isoformat(timespec="seconds"), "result": result, "actions": c.actions[:12],
             "before": before, "after": after, "extra": c.extra}
    if c.traffic:  # the server applies this to its own routing provider once the scenario has run
        entry["traffic"] = {"scenario": c.traffic, **({"pickup": c.traffic_pickup} if c.traffic_pickup else {})}
    snaps = (stores.demand.meta_get("demo_snapshots", []) or []) + [entry]
    stores.demand.meta_set("demo_snapshots", snaps[-12:])
    info = stores.demand.meta_get("demo_info", {}) or {}
    stores.demand.meta_set("demo_info", {**info, "scenario": key})
    return entry


def changes(stores):
    out = []
    for e in reversed(stores.demand.meta_get("demo_snapshots", []) or []):
        diff = {k: e["after"][k] - e["before"][k] for k in e["after"] if isinstance(e["after"][k], (int, float)) and e["after"][k] != e["before"].get(k)}
        out.append({**e, "diff": diff})
    return out


def recalculate(stores, limits=None):
    """Run the real analysis on the current demonstration board. Read-only: nothing on the board changes."""
    import optimise
    t = time.perf_counter()
    a = optimise.analyse(stores.store.get(), plan.current(), limits)
    took = round(time.perf_counter() - t, 2)
    sev = {k: sum(1 for p in a.get("pickups", []) if p["severity"] == k) for k in ("ok", "watch", "high", "critical")}
    out = {"seconds": took, "exact": a["exact"], "F": a["F"], "F_upper": a["F_upper"], "pickups": len(a.get("pickups", [])), "severity": sev,
           "solves": a["solves"]["count"], "budget_exhausted": a["solves"]["budget_exhausted"], "message": a["message"], "time": datetime.now(IST).isoformat(timespec="seconds"),
           "assigned": len(a.get("assignment", [])), "limiting": a["limiting"],
           "volunteers_critical": sum(1 for v in a.get("volunteers", []) if (v.get("criticality") or 0) > 0)}
    stores.demand.meta_set("demo_analysis", out)
    return out
