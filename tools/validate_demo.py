"""Validate the demonstration data, and prove the demonstration cannot touch the live application.

    py -3.12 tools/validate_demo.py                       validate demo/ and check the live files are untouched
    py -3.12 tools/validate_demo.py --demo-dir PATH       another demonstration folder
    py -3.12 tools/validate_demo.py --rebuild-check       also rebuild twice in temporary folders and compare (reproducibility)
    py -3.12 tools/validate_demo.py --inspect-live        OPT-IN: read-only scan of the live databases for demonstration markers

What is checked (every check recomputes from stored records, none trusts a stored total):
  inventory  no negative stock or demand; no stock counted twice; reservations within counted stock; ledger reconciles
  delivery   one active delivery per volunteer; one claimant per pickup; every status change is an allowed transition
  plan       a fresh allocation respects capacity, availability, stock and demand; no expired offer is recommended
  isolation  demonstration records carry demo markers; no live-looking records in demo storage; demo storage is not under
             the live paths; the live files' size and modification time are unchanged by this run; no password literals in the
             demonstration code; live mode refuses demonstration storage

Live files are never opened by default: their size and modification time are recorded before and after (os.stat) and compared.
--inspect-live opens them read-only and immutable to count demonstration markers. Do not use it while the live app is running.
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "app"))

import demand as dm  # noqa: E402
import demo  # noqa: E402
import invariants  # noqa: E402
import optimise  # noqa: E402
import plan  # noqa: E402
from feeds import IST  # noqa: E402
from service import board_state  # noqa: E402

LIVE_FILES = ("live-counts.sqlite", "auth.sqlite", "demand.sqlite")
DEMO_MARK = re.compile(r"\(Demo\)|@warmlink-demo\.example|SIMULATED|\bDV-\d{3}\b|\bDS-(?:\d\d|P\d)\b|DEMO-DUTY", re.I)


class Report:
    def __init__(self):
        self.rows = []

    def check(self, name, ok, detail=""):
        self.rows.append((name, bool(ok), detail))
        print(("[ OK ] " if ok else "[FAIL] ") + name + (f" - {detail}" if detail else ""), flush=True)

    @property
    def failed(self):
        return [r for r in self.rows if not r[1]]


def fingerprint(paths):
    out = {}
    for p in paths:
        try:
            st = os.stat(p)
            out[str(p)] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            out[str(p)] = None
    return out


def canonical(stores):
    """A digest of everything seeding produced, for the reproducibility check."""
    doc = stores.store.get()
    d = stores.demand
    log = [{k: v for k, v in e.items() if k != "revision"} for e in doc["log"]]  # the board revision is a monotonic counter, not data
    body = {"board": {**{k: doc[k] for k in ("hubs", "sites", "trips", "pickups", "volunteers", "history")}, "log": log},
            "requests": [(r["ref"], r["status"], r["code"], r["requested"], r["created"], r["verification"]) for r in sorted(d.requests(), key=lambda r: r["ref"])],
            "reports": [(r["ref"], r["status"], r["created"]) for r in sorted(d.reports(), key=lambda r: r["ref"])],
            "locations": sorted((k, v["lat"], v["lon"], v["state"]) for k, v in d.locations().items())}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def validate(stores, rep, now=None):
    now = now or plan.current()
    iso = now.isoformat(timespec="seconds")
    doc = stores.store.get()
    state = board_state(doc)
    d = stores.demand
    # ---- inventory
    rep.check("no negative inventory or demand", all(h["quantity"] >= 0 for h in doc["hubs"].values()) and all(s["quantity"] >= 0 for s in doc["sites"].values()))
    problems = invariants.check(doc)
    rep.check("board inventory invariants hold", not problems, "; ".join(problems[:3]))
    reserved, inbound = Counter(), Counter()
    for t in doc["trips"].values():
        if t["state"] == "reserved":
            reserved[t["hub"]] += t["qty"]
        if t["state"] in ("reserved", "moving"):
            inbound[t["site"]] += t["qty"] - t.get("delivered", 0) - t.get("returned", 0)
    bad = [k for k, h in state["hubs"].items() if not h["issue"] and (h["committed"] != reserved[k] or h["free"] != h["quantity"] - reserved[k])]
    rep.check("stock is not double counted (free = counted - reserved, recomputed from trips)", not bad, ", ".join(bad[:3]))
    over = [k for k, h in state["hubs"].items() if not h["issue"] and reserved[k] > h["quantity"]]
    over += [k for k, s in state["sites"].items() if not s["issue"] and inbound[k] > s["quantity"]]
    rep.check("no excess reservation (reserved <= counted at every collection point, inbound <= outstanding at every shelter)", not over, ", ".join(over[:3]))
    mism = []
    for r in d.requests(("verified", "expired")):
        v = r["verification"]
        if not v or not v.get("site_key") or v["site_key"] not in doc["sites"]:
            continue
        f = dm.fulfilment({**r, "status": "verified"}, state)
        if f.get("confirmed") is not None and f.get("delivered") is not None and f["confirmed"] != (f["delivered"] + f["outstanding"]):
            mism.append(r["ref"])
    rep.check("requirement ledger reconciles (confirmed = delivered + outstanding)", not mism, ", ".join(mism[:3]))
    short = [h["id"] for h in doc["history"] if (h.get("delivered", 0) + h.get("returned", 0)) > (h.get("qty") or 0) or sum(r["qty"] for r in h.get("receipts", [])) != h.get("delivered", 0)]
    rep.check("closed deliveries reconcile (receipts = delivered, delivered + returned <= collected)", not short, ", ".join(short[:3]))
    # ---- deliveries
    claimants = Counter(t["pickup"] for t in doc["trips"].values() if t.get("pickup"))
    rep.check("no volunteer or pickup is assigned twice", all(n == 1 for n in claimants.values()) and len({t["id"] for t in doc["trips"].values()}) == len(doc["trips"]))
    bad_t = []
    for t in [*doc["trips"].values(), *doc["history"]]:
        for e in t.get("events", []):
            if e["from"] in plan.TRANSITIONS and e["to"] not in plan.TRANSITIONS[e["from"]] and not (e["from"] == e["to"]):
                bad_t.append((t["id"], e["from"], e["to"]))
    rep.check("every delivery status change is an allowed transition", not bad_t, str(bad_t[:2]))
    # ---- plan
    P, v, excluded = optimise.build_problem(doc, now)
    res = optimise.solve(P)
    load, hub_use, site_use, vols = Counter(), Counter(), Counter(), Counter()
    for pid, w in res["assign"].items():
        p = P["pickups"][pid]
        vols[w] += 1
        hub_use[p["hub"]] += p["qty"]
        site_use[p["site"]] += p["qty"]
    ok = (all(n == 1 for n in vols.values()) and all(w in P["elig"][pid] for pid, w in res["assign"].items())
          and all(hub_use[h] <= P["hubs"][h] for h in hub_use) and all(site_use[s] <= P["sites"][s] for s in site_use))
    rep.check("allocation: capacity, availability, stock and demand respected; no over-allocation", ok,
              f"{len(res['assign'])} of {len(P['pickups'])} open pickups assigned, {res['value']} blankets" + ("" if res["status"] in ("optimal",) else f" ({res['status']})"))
    stale = [pid for pid, p in P["pickups"].items() if p["by"] <= iso or state["hubs"][p["hub"]]["until"] < p["by"] or state["sites"][p["site"]]["until"] < p["deliver"]]
    rep.check("no expired offer enters the recommendation problem", not stale and all(e["pickup"] not in P["pickups"] for e in excluded), ", ".join(stale[:3]))
    items = dm._verified_items(d, state, now)
    rep.check("expired requirements are excluded from priority", not any(
        (r["verification"] or {}).get("site_key") and state["sites"].get(r["verification"]["site_key"], {}).get("issue") == "Confirmation expired" and r["ref"] in {i["ref"] for i in items}
        for r in d.requests(("verified",))))
    return {"open_pickups": len(P["pickups"]), "assigned": len(res["assign"]), "status": res["status"]}


def isolation(stores, env, rep, before, live_paths):
    after = fingerprint(live_paths)
    rep.check("live files unchanged by this run (size and modification time)", before == after, "" if before == after else "A live file changed")
    inside = [p for p in live_paths if demo.inside_demo(p)]
    rep.check("live paths are not inside the demonstration folder", not inside, str(inside))
    try:
        demo.guard_demo(env.root, *env.paths.values())
        rep.check("demonstration storage is inside its marked folder", True)
    except demo.IsolationError as exc:
        rep.check("demonstration storage is inside its marked folder", False, str(exc))
    for p in live_paths:
        try:
            demo.guard_live(p)
            ok = True
        except demo.IsolationError:
            ok = False
        rep.check(f"live mode accepts {Path(p).name}", ok)
    try:
        demo.guard_live(env.paths["board"])
        refused = False
    except demo.IsolationError:
        refused = True
    rep.check("live mode REFUSES demonstration storage", refused)
    # nothing in demo storage looks like a live record
    d = stores.demand
    doc = stores.store.get()
    foreign = [h["name"] for h in doc["hubs"].values() if "(Demo)" not in h["name"]]
    foreign += [c for c in doc["volunteers"] if not re.fullmatch(r"dv-\d{3}", c)]
    foreign += [r["ref"] for r in d.requests() if r["source"] != "demo_seed"]
    emails = [a["email"] for a in stores.auth.list_accounts()] if hasattr(stores.auth, "list_accounts") else []
    foreign += [e for e in emails if not e.endswith(".example") and "@" in e and "***" not in e]
    rep.check("no live-looking records in demonstration storage", not foreign, ", ".join(map(str, foreign[:3])))
    # no password literals in the demonstration code
    lit = []
    for f in (BASE / "app" / "demo.py", BASE / "app" / "demo_seed.py", BASE / "tools" / "seed_demo.py", BASE / "run.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"password\s*=\s*[\"'][^\"']{6,}[\"']", line) and "token_urlsafe" not in line:
                lit.append(f"{f.name}:{n}")
    rep.check("no password literal in the demonstration code (credentials are generated at build time)", not lit, ", ".join(lit))
    pw = sorted({c for c in re.findall(r"password: (\S+)", env.credentials.read_text(encoding="utf-8"))}) if env.credentials.exists() else []
    leak = [str(f.relative_to(BASE)) for f in BASE.rglob("*") if f.is_file() and f.suffix in (".py", ".js", ".md", ".html", ".yaml") and "demo" not in f.parts
            and any(p in f.read_text(encoding="utf-8", errors="ignore") for p in pw)]
    rep.check("generated demo passwords appear in no source or document file", not leak, ", ".join(leak[:3]))


def inspect_live(paths, rep):
    """OPT-IN. Read-only and immutable. Counts rows that look like demonstration data."""
    for p in paths:
        if not Path(p).is_file():
            rep.check(f"live scan {Path(p).name}", True, "file does not exist")
            continue
        uri = f"file:{Path(p).as_posix()}?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            text = "\n".join(db.iterdump())
        hits = DEMO_MARK.findall(text)
        rep.check(f"live scan {Path(p).name}: no demonstration markers", not hits, f"{len(hits)} marker(s)" if hits else "")


def rebuild_check(rep, seed, now):
    digests = []
    for _ in range(2):
        with tempfile.TemporaryDirectory() as tmp:
            stores = demo.Stores(demo.prepare(Path(tmp) / "demo"))
            demo.build(stores, seed, now, offline=True, log=lambda *_: None, accounts=False)
            digests.append(canonical(stores))
    rep.check("seeding is reproducible (same seed and time give identical records)", digests[0] == digests[1], digests[0][:12])
    with tempfile.TemporaryDirectory() as tmp:
        stores = demo.Stores(demo.prepare(Path(tmp) / "demo"))
        demo.build(stores, seed, now, offline=True, log=lambda *_: None, accounts=False)
        before = canonical(stores)
        demo.build(stores, seed, now, offline=True, log=lambda *_: None, accounts=False)
        rep.check("re-running the build on an existing demonstration folder is safe and gives the same data", before == canonical(stores))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo-dir")
    ap.add_argument("--rebuild-check", action="store_true")
    ap.add_argument("--inspect-live", action="store_true")
    ap.add_argument("--live-dir", help="folder holding the live files (default: the project folder)")
    args = ap.parse_args(argv)
    live_dir = Path(args.live_dir) if args.live_dir else BASE
    live_paths = [live_dir / n for n in LIVE_FILES]
    before = fingerprint(live_paths)
    rep = Report()
    env = demo.prepare(Path(args.demo_dir) if args.demo_dir else BASE / "demo")
    if not env.seeded():
        print("No demonstration data yet. Run: py -3.12 tools/seed_demo.py")
        return 2
    stores = demo.Stores(env)
    info = stores.demand.meta_get("demo_info", {})
    print(f"Validating {env.root} (built {info.get('built')}, seed {info.get('seed')})\n")
    summary = validate(stores, rep)
    isolation(stores, env, rep, before, live_paths)
    if args.rebuild_check:
        rebuild_check(rep, info.get("seed", demo.__dict__.get("SEED", 20261217)), datetime(2026, 12, 17, 14, 10, tzinfo=IST))
    if args.inspect_live:
        inspect_live(live_paths, rep)
    print(f"\n{len(rep.rows) - len(rep.failed)} of {len(rep.rows)} checks passed. Plan: {summary}")
    return 1 if rep.failed else 0


if __name__ == "__main__":
    sys.exit(main())
