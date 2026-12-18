"""Phase 5A: the simulated relief operations used by Demo Mode. NEVER imported by the live application's request path.

What is real and what is simulated
  REAL       DUSIB shelter names and codes, DUSIB occupancy history, Open-Meteo weather (fetched or fixture).
  SIMULATED  suppliers, stock, volunteers, shelter requirements, citizen reports, deliveries and the 14-day history.

How it is made
  Nothing is written into a table directly. Every operational fact goes through the same command path the live
  application uses (`service.execute` for the board, `demand.submit_request / act / submit_report` for requirements and
  reports), with the clock replayed to the moment each event "happened". The board's own inventory invariants therefore
  decide what is possible, and every derived figure (free stock, committed, outstanding, in transit, fulfilled) is computed
  by the live code, never typed in.

Reproducible: the same `seed` and `now` give the same suppliers, volunteers, requirements, quantities and timestamps.
Coordinates are demonstration points near gazetteer locality centres (state `simulated`), never real addresses.
Names are fictional and carry "(Demo)" or a demo code; e-mail addresses use the reserved `.example` top-level domain.
"""

import hashlib
import json
import random
import secrets
from datetime import datetime, timedelta
from types import SimpleNamespace

import demand as dm
import geo
import plan
from auth import VEHICLE_CAPACITY, VEHICLE_LABEL
from feeds import IST
from geo import DEMO_AREAS
from service import execute

SEED = 20261217
HISTORY_DAYS = 14
DEMO_DOMAIN = "warmlink-demo.example"
OFFICER = SimpleNamespace(code="DEMO-DUTY-1", id="demo-officer-seed")
OFFICER_CODE = OFFICER.code

AREA_SHORT = {"hauz-khas": "Hauz Khas", "connaught-place": "Connaught Place"}
# (area id, organisation kind, size class)  - 20 fictional collection points over 15 areas.
SUPPLIER_PLAN = [
    ("rohini", "Textile Mart", "large"), ("dwarka", "Community Kitchen Trust", "medium"), ("karol-bagh", "Traders Association", "large"),
    ("saket", "Residents Welfare Society", "medium"), ("lajpat-nagar", "Relief Collective", "small"),
    ("nehru-place", "Corporate CSR Desk", "large"), ("janakpuri", "Youth Club", "small"), ("civil-lines", "College NSS Unit", "medium"),
    ("shahdara", "Mohalla Seva Samiti", "medium"), ("mayur-vihar", "Apartment Welfare Society", "small"),
    ("pitampura", "Gurdwara Seva Group", "medium"), ("vasant-kunj", "Women Self Help Group", "small"),
    ("connaught-place", "Business Chamber Desk", "medium"), ("rajouri-garden", "Market Traders Group", "small"),
    ("hauz-khas", "Alumni Relief Network", "small"), ("rohini", "Temple Trust Store", "small"),
    ("dwarka", "School Parents Forum", "small"), ("saket", "Hospital Volunteers Wing", "medium"),
    ("shahdara", "Weavers Cooperative", "small"), ("hauz-khas", "Hostel Donation Drive", "medium"),
]
SIZE_RANGE = {"small": (20, 80), "medium": (80, 200), "large": (200, 500)}  # blankets on hand: the specification's size classes
SIZE_FINAL = {"small": (22, 78), "medium": (85, 195), "large": (210, 490)}
VEHICLE_MIX = ["none"] * 3 + ["bicycle"] * 4 + ["two_wheeler"] * 8 + ["auto_rickshaw"] * 5 + ["car"] * 9 + ["van"] * 7 + ["truck"] * 4
MAX_KM = {"none": 3, "bicycle": 6, "two_wheeler": 15, "auto_rickshaw": 20, "car": 25, "van": 35, "truck": 40}
FIRST = ["Asha", "Bharat", "Chitra", "Deepak", "Esha", "Farid", "Gauri", "Harsh", "Indu", "Jatin", "Kavya", "Lalit", "Meera", "Naveen",
         "Omkar", "Pooja", "Qadir", "Rekha", "Sameer", "Tara", "Uma", "Vikram", "Wasim", "Yash", "Zoya", "Anil", "Bina", "Chetan", "Dolly", "Imran"]
LANDMARKS = ["Metro station exit gate", "Flyover pillar", "Market corner", "Bus stand shelter", "Footbridge steps", "Park boundary wall",
             "Temple road crossing", "Hospital outer gate"]
NEEDS = ["a cold-wave week with few spare blankets", "worn blankets that need replacing", "new arrivals after a cold night",
         "a drop in donations this week", "extra beds opened for the cold spell"]


class SeedError(RuntimeError):
    pass


class SimClock:
    """The moment being replayed. Installed as the board's clock (this thread only) and the demand store's clock."""

    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def iso(t):
    return t.isoformat(timespec="seconds")


def local(t):
    """The minute-resolution local form the verification and request forms use."""
    return t.astimezone(IST).strftime("%Y-%m-%dT%H:%M")


class Board:
    """Issue board commands through `execute` with unique, ordered command ids."""

    def __init__(self, store, tag, start=0):
        self.store, self.tag, self.n = store, tag, start

    def run(self, action, by, **kw):
        self.n += 1
        req = {"action": action, "id": f"{self.n:05d}-{self.tag}", "version": self.store.get()["version"], "by": by,
               "confirmed": True, **kw}
        res = execute(self.store, req)
        if res["code"] != 200:
            raise SeedError(f"{action} by {by}: {res['message']} [{res['reason']}]")
        return res


class Seeder:
    # 15 open + the 10 claimed by active deliveries = 25 pickup records in play. `--open-pickups 25` makes the stress profile
    # (25 OPEN pickups), which the exact solver cannot always prove within its time budget (docs/optimisation-performance.md).
    OPEN_PICKUPS = 15
    PICKUP_SIZES = [5, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60]

    def __init__(self, store, d, auth=None, seed=SEED, now=None, log=None):
        self.store, self.d, self.auth, self.seed, self.log = store, d, auth, int(seed), log or (lambda *_: None)
        self.rng = random.Random(self.seed)
        self.now = (now or datetime.now(IST)).astimezone(IST).replace(second=0, microsecond=0)
        self.clock = SimClock(self.now - timedelta(days=HISTORY_DAYS))
        self.board = Board(store, f"sd{self.seed % 100000}")
        self.events = []
        self.official = dm.official_shelters(store)
        self.credentials = []
        self.skipped = []

    # ------------------------------------------------------------------ helpers
    def at(self, **delta):
        return self.now - timedelta(**delta)

    def ev(self, t, fn, label=""):
        self.events.append((t, len(self.events), fn, label))

    def nums(self):
        return plan.numbers(self.store.get(), plan.current())

    def pick_one(self, items):
        return items[self.rng.randrange(len(items))]

    def km_between(self, a, b):
        return geo.km((a["lat"], a["lon"]), (b["lat"], b["lon"]))

    # ------------------------------------------------------------------ the people and places
    def make_suppliers(self):
        self.sup = []
        sizes = {"small": 0, "medium": 0, "large": 0}
        for i, (aid, kind, size) in enumerate(SUPPLIER_PLAN):
            g = geo.LOCALITY[aid]
            short = AREA_SHORT.get(aid, g["name"].split(",")[0])
            name = f"{short} {kind} (Demo)"
            dlat, dlon = geo.spread(f"hub-{i}", 1200)
            lat, lon = geo.check_point(g["lat"] + dlat, g["lon"] + dlon)
            low, high = SIZE_FINAL[size]
            sizes[size] += 1
            self.sup.append({"i": i, "key": name.casefold(), "name": name, "organisation": f"{kind} (Demo)", "area_id": aid, "area": short,
                             "size": size, "code": f"DS-{i + 1:02d}", "lat": lat, "lon": lon, "target": self.rng.randint(low, high),
                             "role": "live", "free_budget": 0, "picks": 0})
        # two hubs awaiting a recount after returned goods, two whose count has expired
        smalls = [s for s in self.sup if s["size"] == "small"]
        mediums = [s for s in self.sup if s["size"] == "medium"]
        for s in (smalls[3], smalls[7]):
            s["role"] = "recount"
        smalls[5]["role"] = mediums[2]["role"] = "expired"
        self.live = [s for s in self.sup if s["role"] == "live"]
        return sizes

    def make_volunteers(self):
        mix = VEHICLE_MIX[:]
        self.rng.shuffle(mix)
        self.vol = []
        for i, vehicle in enumerate(mix):
            code = f"DV-{i + 1:03d}"
            low, high = VEHICLE_CAPACITY[vehicle]
            aid = DEMO_AREAS[self.rng.randrange(len(DEMO_AREAS))]
            g = geo.LOCALITY[aid]
            dlat, dlon = geo.spread(f"vol-{i}", 1500)
            lat, lon = geo.check_point(g["lat"] + dlat, g["lon"] + dlon)
            self.vol.append({"i": i, "code": code, "name": f"{FIRST[i % len(FIRST)]} {chr(65 + (i * 7) % 26)}.", "vehicle": vehicle,
                             "vehicle_label": VEHICLE_LABEL[vehicle], "capacity": self.rng.randint(low, high), "area_id": aid,
                             "area": geo.LOCALITY[aid]["name"], "lat": lat, "lon": lon, "max_km": MAX_KM[vehicle], "group": "available",
                             "has_location": True, "busy_until": self.clock.t})
        return len(self.vol)

    def assign_volunteer_groups(self, n_active=10):
        able = [v for v in self.vol if v["capacity"] >= 8]
        self.rng.shuffle(able)
        self.active_vols = able[:n_active]
        for v in self.active_vols:
            v["group"] = "busy"
        rest = [v for v in self.vol if v["group"] == "available"]
        self.rng.shuffle(rest)
        for group, n in (("expiring", 3), ("late", 3), ("unavailable", 2)):
            for v in rest[:n]:
                v["group"] = group
            rest = rest[n:]
        for v in self.rng.sample([v for v in self.vol if v["group"] in ("available", "unavailable")], 4):
            v["has_location"] = False  # never pressed "use my location": no marker, no distance
        big = next((v for v in sorted(self.vol, key=lambda x: -x["capacity"]) if v["group"] in ("available", "late", "expiring") and v["capacity"] >= 60), None)
        if big and not any(v["group"] == "unavailable" and v["capacity"] >= 60 for v in self.vol):
            old = next(v for v in self.vol if v["group"] == "unavailable")
            old["group"], big["group"] = "available", "unavailable"
        for v in self.vol:
            if v["group"] == "unavailable":
                v["has_location"] = False

    # ------------------------------------------------------------------ shelter requirements
    def choose_shelters(self):
        by_loc = {}
        for code, row in sorted(self.official.items()):
            hits = geo.locality_matches(row["name"])
            if len(hits) == 1:
                by_loc.setdefault(hits[0]["id"], []).append(code)
        order = list(DEMO_AREAS) + [g for g in by_loc if g not in DEMO_AREAS]
        for g in by_loc:
            by_loc[g].sort(key=lambda c: hashlib.sha256(f"{self.seed}:{c}".encode()).hexdigest())
        queue = []
        while any(by_loc.get(g) for g in order):
            for g in order:
                if by_loc.get(g):
                    queue.append((g, by_loc[g].pop(0)))
        self.shelter_queue = queue
        return queue

    def take_shelter(self, prefer=()):
        for i, (g, code) in enumerate(self.shelter_queue):
            if not prefer or g in prefer:
                return self.shelter_queue.pop(i)
        return self.shelter_queue.pop(0)

    def plan_requirements(self):
        roles = (["F"] * 2 + ["P"] * 4 + ["A"] * 8 + ["O"] * 6 + ["X"] + ["PEND"] * 3 + ["UV"] * 2 + ["E"] * 2)
        rng = self.rng
        urg_open = ["critical", "critical", "critical", "high", "high", "normal"]
        self.reqs = []
        for k, role in enumerate(roles):
            gid, code = self.take_shelter(("vasant-kunj", "badarpur", "okhla", "hauz-khas") if role == "X" else ())
            row = self.official[code]
            r = {"k": k, "role": role, "code": code, "name": row["name"], "gid": gid, "area": geo.LOCALITY[gid]["name"]}
            if role == "F":
                r.update(confirmed=40 + 8 * (k % 2), urgency="normal", created=self.at(days=12 - 2 * k, hours=3))
            elif role == "P":
                r.update(confirmed=rng.choice([100, 110, 120, 130]), urgency=["high", "normal", "high", "normal"][k - 2],
                         created=self.at(days=9 - (k - 2), hours=5))
            elif role == "A":
                r.update(confirmed=rng.choice([90, 100, 110, 120]), urgency=rng.choice(["high", "normal", "critical", "normal"]),
                         created=self.at(days=7 - (k - 6) * 0.5, hours=2))
            elif role == "O":
                i = k - 14
                r.update(confirmed=rng.choice([30, 45, 60, 80, 110]), urgency=urg_open[i], created=self.at(days=3 - i * 0.4, hours=1))
            elif role == "X":
                r.update(confirmed=150, urgency="critical", created=self.at(days=2, hours=2))
            elif role in ("PEND", "UV"):
                r.update(confirmed=None, urgency=rng.choice(["critical", "high", "normal", "high", "low"]),
                         created=self.at(hours=[20, 9, 3, 30, 14][len([x for x in self.reqs if x["role"] in ("PEND", "UV")])]))
            else:  # E: verified then expired
                r.update(confirmed=rng.choice([35, 55]), urgency="high", created=self.at(days=6 - (k - 28)))
            r["requested"] = (r["confirmed"] or rng.choice([20, 35, 50, 65, 90]))
            r["people"] = max(10, r["requested"] // 3 + rng.randint(0, 10))
            r["left"] = r["confirmed"] or 0  # planning budget of blankets still to place
            self.reqs.append(r)
        self.by_role = {}
        for r in self.reqs:
            self.by_role.setdefault(r["role"], []).append(r)

    def submit(self, r, now):
        n = len(self.reqs_done) + 1
        body = {"submission_id": f"demo-request-{n:03d}-{self.seed % 100000:05d}", "org_type": "government_shelter", "code": r["code"],
                "area": r["area"][:80], "city": "delhi", "people": r["people"], "usable": max(0, r["people"] - r["requested"] // 2),
                "requested": r["requested"], "incoming": 0, "reason": "SIMULATED demonstration shortage: " + self.pick_one(NEEDS) + ". "
                "Not submitted by the shelter.",
                "needed_by": local(now + timedelta(days=r.get("needed_days", 4))), "urgency": r["urgency"],
                "designation": "Demonstration data (simulated)", "contact_method": "official_channel", "accurate": True, "consent": True}
        self.reqs_done.append(r)
        res = dm.submit_request(self.d, self.store, body, f"192.0.2.{n % 250 + 1}", source="demo_seed")
        r["ref"] = res["reference"]
        return res

    def verify(self, r, valid_until, note=""):
        dm.act(self.d, self.store, "start", {"ref": r["ref"]}, OFFICER)
        body = {"ref": r["ref"], "attested": True, "method": "telephone", "confirmed_qty": r["confirmed"], "valid_until": local(valid_until),
                "urgency": r["urgency"], "note": note or "Simulated verification for the demonstration."}
        if r["confirmed"] != r["requested"]:
            body["note"] = "Adjusted to the figure confirmed on the simulated call."
        dm.act(self.d, self.store, "verify", body, OFFICER)

    # ------------------------------------------------------------------ the event plan
    def hub_options(self, r, exclude=()):
        a = self.loc_of_shelter(r)
        return sorted((h for h in self.live if h["key"] not in exclude), key=lambda h: self.km_between(h, a))

    def loc_of_shelter(self, r):
        g = geo.LOCALITY[r["gid"]]
        dlat, dlon = geo.spread(f"shelter:{r['code']}")
        return {"lat": g["lat"] + dlat, "lon": g["lon"] + dlon}

    def driver(self, t0, min_cap, busy_hours=6):
        pool = [v for v in self.vol if v["capacity"] >= min_cap and v["busy_until"] <= t0 and v["group"] not in ("unavailable",)
                and v not in self.active_vols]
        if not pool:
            pool = [v for v in self.vol if v["capacity"] >= min_cap and v["busy_until"] <= t0]
        v = self.pick_one(sorted(pool, key=lambda x: x["code"]))
        v["busy_until"] = t0 + timedelta(hours=busy_hours)
        return v

    def story(self, kind, r, t0, target, driver, hub, tag):
        """One delivery from `hub` to requirement `r`, as a list of dated board commands. Quantities are the plan; the board
        re-checks every one of them, and a command the board refuses stops the seeding with a clear message."""
        board, st = self.board, {"q": 0, "skip": False}
        cap = driver["capacity"]
        q = max(1, min(target, cap, r["left"], hub["free_budget"] if hub["free_budget"] > 0 else target))
        if r["left"] <= 0 or q < 1:
            self.skipped.append((tag, kind, "no demand or stock left in the plan"))
            return None
        q = min(q, r["left"])
        r["left"] -= q if kind not in ("returned", "cancelled") else 0
        hub["free_budget"] -= q if hub["free_budget"] > 0 else 0
        st["q"] = q
        site = f"ns-{r['code']}"
        code, hkey, hname = driver["code"], hub["key"], hub["name"]
        t_pickup = t0 + timedelta(hours=3)
        t_deliver = t0 + timedelta(hours=6)

        def count():
            cur = (self.store.get()["hubs"].get(hkey) or {}).get("quantity", 0)
            board.run("count", hub["code"], name=hname, organisation=hub["organisation"], area=hub["area"], quantity=max(cur, q + self.rng.randint(10, 60)),
                      until=iso(t0 + timedelta(days=4)), reason="Recount after new donations (simulated)")

        def available():
            board.run("available", code, driver=code, quantity=cap, **{"from": iso(t0 - timedelta(hours=1))}, until=iso(t0 + timedelta(hours=10)))

        def post():
            before = set(self.store.get()["pickups"])
            board.run("pickup", OFFICER_CODE, hub=hkey, site=site, quantity=st["q"], pickup_by=iso(t_pickup), deliver_by=iso(t_deliver))
            st["pickup"] = (set(self.store.get()["pickups"]) - before).pop()

        def claim():
            board.run("claim", code, driver=code, pickup=st["pickup"])

        def pick():
            board.run("pick", code, driver=code)

        def receive(frac=None):
            def fn():
                trip = self.store.get()["trips"][code.casefold()]
                left = trip["qty"] - trip.get("delivered", 0) - trip.get("returned", 0)
                n = left if frac is None else max(1, min(left - 1, round(left * frac)))
                board.run("receive", code, driver=code, quantity=n)
            return fn

        m = lambda minutes: t0 + timedelta(minutes=minutes)  # noqa: E731
        self.ev(m(-15), count, f"{tag} count")
        self.ev(m(-10), available, f"{tag} available")
        self.ev(t0, post, f"{tag} post")
        self.ev(m(12), claim, f"{tag} claim")
        if kind == "cancelled":
            self.ev(m(40), lambda: board.run("cancel", code, driver=code, reason="Shelter asked to wait for a bigger delivery (simulated)."), f"{tag} cancel")
            self.ev(m(45), lambda: board.run("pickup_cancel", OFFICER_CODE, pickup=st["pickup"], reason="Withdrawn with the shelter (simulated)."), f"{tag} withdraw pickup")
        else:
            self.ev(m(55), pick, f"{tag} pick")
            if kind == "delivered":
                self.ev(m(120), receive(), f"{tag} receive")
            elif kind == "delivered_in_two":
                self.ev(m(110), receive(0.6), f"{tag} receive 1")
                self.ev(m(150), receive(), f"{tag} receive 2")
            elif kind == "returned":
                self.ev(m(100), lambda: board.run("return_start", OFFICER_CODE, driver=code, reason="Shelter could not take the delivery on the night (simulated)."), f"{tag} return start")
                self.ev(m(160), lambda: board.run("return", code, driver=code, reason="Goods back at the collection point (simulated)."), f"{tag} return")
        driver["busy_until"] = t0 + timedelta(hours=4)
        return st

    def plan_history(self):
        """20 closed deliveries: 14 delivered, 2 delivered over two receipts, 2 returned, 2 cancelled."""
        rng, jobs = self.rng, []
        F, P, A, O = (self.by_role[x] for x in ("F", "P", "A", "O"))
        for r in F:
            jobs += [(r, "delivered", 25), (r, "delivered", 999)]
        for i, r in enumerate(P):
            jobs += [(r, "delivered_in_two" if i == 1 else "delivered", rng.randint(25, 40)), (r, "delivered", rng.randint(20, 30))]
        for i, r in enumerate(A[:4]):
            jobs += [(r, "delivered_in_two" if i == 2 else "delivered", rng.randint(15, 30))]
        for r in O[:2]:
            jobs += [(r, "returned", rng.randint(10, 25))]
        for r in O[2:4]:
            jobs += [(r, "cancelled", rng.randint(10, 25))]
        per_site = {}
        counter = 0
        for r, kind, target in jobs:
            n = per_site.get(r["code"], 0)
            per_site[r["code"]] = n + 1
            earliest = r["created"] + timedelta(hours=3) + timedelta(hours=30 * n)
            latest = self.now - timedelta(hours=10)
            span = max(2.0, (latest - earliest).total_seconds() / 3600)
            t0 = earliest + timedelta(hours=rng.uniform(1, min(30.0, span - 1)))
            t0 = min(t0, latest - timedelta(hours=1)).replace(second=0, microsecond=0)
            if kind == "returned":
                hub = [h for h in self.sup if h["role"] == "recount"][counter % 2]
                t0 = self.at(hours=7 - 3 * (counter % 2))
                hub["free_budget"] = 400
                counter += 1
            else:
                near = self.hub_options(r)[:4]
                hub = self.pick_one(near)
                hub["free_budget"] = max(hub["free_budget"], 400)
            drv = self.driver(t0, 40 if target == 999 or r["role"] == "F" else 8)
            if target == 999:
                target = r["left"]
            self.story(kind, r, t0, target if kind != "delivered_in_two" else max(target, 12), drv, hub, f"H{len(self.events)}")
        for h in self.live:
            h["free_budget"] = 0

    def plan_requirements_events(self):
        """Submission and verification of every requirement, dated before its first delivery."""
        self.reqs_done = []
        for r in self.reqs:
            role, t = r["role"], r["created"]
            if role in ("PEND", "UV"):
                r["needed_days"] = 3
            elif role == "E":
                r["needed_days"] = 1
            else:
                r["needed_days"] = 30

            valid = (self.now - timedelta(days=1 if r["k"] % 2 else 2)) if role == "E" else self.now + timedelta(days=self.rng.randint(3, 9), hours=3)
            self.ev(t, lambda r=r, t=t: self.submit(r, t), f"requirement {r['k']} submitted")
            if role == "UV":
                self.ev(t + timedelta(minutes=45), lambda r=r: dm.act(self.d, self.store, "start", {"ref": r["ref"]}, OFFICER), f"requirement {r['k']} started")
            elif role != "PEND":
                self.ev(t + timedelta(minutes=45), lambda r=r, valid=valid: self.verify(r, valid), f"requirement {r['k']} verified")
        # a public duplicate of an open requirement (different figures, so it is a separate record), then marked by an officer
        for i, base in enumerate(self.by_role["O"][4:6]):
            twin = {**base, "k": 900 + i, "role": "DUP", "requested": base["requested"] + 5, "confirmed": None, "urgency": "normal",
                    "created": self.now - timedelta(hours=26 - 10 * i), "people": base["people"] + 2, "needed_days": 3}
            self.by_role.setdefault("DUP", []).append(twin)

            def dup(twin=twin, base=base):
                self.submit(twin, twin["created"])
                self.clock.t = twin["created"] + timedelta(minutes=20)
                dm.act(self.d, self.store, "duplicate", {"ref": twin["ref"], "other": base["ref"],
                                                          "note": "Same shelter, same need, sent twice (simulated)."}, OFFICER)
            self.ev(twin["created"], dup, f"duplicate {i}")

    def plan_current(self):
        """Final counts, availability, ten active deliveries and twenty-five open pickups at 'now'."""
        rng, now = self.rng, self.now
        board = self.board
        A, O, P, X = (self.by_role[x] for x in ("A", "O", "P", "X"))
        # --- active deliveries: which site, which stage
        active = [("reserved", A[0]), ("reserved", A[1]), ("reserved", A[2]), ("reserved", A[3]), ("moving", A[4]), ("moving", A[5]),
                  ("moving", A[6]), ("partial", A[7]), ("partial", A[1]), ("return", A[5])]
        trips = []
        for i, (stage, r) in enumerate(active):
            drv = self.active_vols[i]
            hub = self.hub_options(r)[i % 3]
            est = max(3, min(drv["capacity"], rng.randint(12, 45), r["left"]))
            r["left"] -= est
            trips.append((stage, r, drv, hub, est))
            hub["picks"] += est if stage != "reserved" else 0
            hub["reserved_est"] = hub.get("reserved_est", 0) + (est if stage == "reserved" else 0)
        # --- stock at each live hub just before the active deliveries leave
        for h in self.live:
            quantity = h["target"] + h["picks"]
            h["final"] = quantity
            h["free_budget"] = h["target"] - h.get("reserved_est", 0)

            def final_count(h=h, quantity=quantity):
                board.run("count", h["code"], name=h["name"], organisation=h["organisation"], area=h["area"], quantity=quantity,
                          until=iso(now + timedelta(days=rng_days[h["i"]], hours=2)), reason="Weekly recount (simulated)")
            self.ev(now - timedelta(minutes=250 - 3 * h["i"]), final_count, f"final count {h['code']}")
        for h in self.sup:
            if h["role"] == "expired":
                def old_count(h=h):
                    board.run("count", h["code"], name=h["name"], organisation=h["organisation"], area=h["area"], quantity=self.rng.randint(*SIZE_RANGE[h["size"]]),
                              until=iso(now - timedelta(days=1, hours=2)), reason="Count taken before the cold spell (simulated)")
                self.ev(now - timedelta(days=4, hours=2), old_count, f"expired count {h['code']}")
        # --- volunteer availability
        for v in self.vol:
            until = {"busy": now + timedelta(hours=8), "expiring": now + timedelta(minutes=35 + 10 * (v["i"] % 3)),
                     "late": now + timedelta(minutes=100), "unavailable": now + timedelta(hours=8)}.get(v["group"])
            until = until or now + timedelta(hours=rng.randint(6, 40), minutes=rng.choice([0, 15, 30, 45]))
            v["until"] = until
            self.ev(now - timedelta(hours=4, minutes=v["i"]), lambda v=v, until=until: board.run(
                "available", v["code"], driver=v["code"], quantity=v["capacity"], **{"from": iso(now - timedelta(hours=4))}, until=iso(until)),
                    f"available {v['code']}")
            if v["group"] == "unavailable":
                self.ev(now - timedelta(minutes=95), lambda v=v: board.run("unavailable", v["code"], driver=v["code"]), f"unavailable {v['code']}")
        # --- the ten active deliveries
        for i, (stage, r, drv, hub, est) in enumerate(trips):
            t0 = now - timedelta(minutes=190 - 9 * i)
            st = self.active_story(stage, r, drv, hub, est, t0, i)
        # --- 25 open pickups on the 6 open + 4 partial + remaining active + exceeding requirements
        targets = [r for r in O[:6] + P + A + X if r["left"] > 0]
        k = 0
        guard = 0
        while k < self.OPEN_PICKUPS and guard < 600:
            guard += 1
            r = targets[guard % len(targets)]
            drv_cap = self.pick_one(self.PICKUP_SIZES)
            q = min(drv_cap, r["left"])
            options = [h for h in self.hub_options(r) if h["free_budget"] >= q]
            if q < 3 or not options:
                continue
            hub = options[0] if guard % 3 else options[min(1, len(options) - 1)]
            r["left"] -= q
            hub["free_budget"] -= q
            pickup_by = now + timedelta(minutes=rng.randint(100, 1700))
            deliver_by = pickup_by + timedelta(hours=rng.randint(2, 6))
            t_post = now - timedelta(minutes=70 - 2 * k)

            def post(hub=hub, r=r, q=q, pickup_by=pickup_by, deliver_by=deliver_by):
                board.run("pickup", OFFICER_CODE, hub=hub["key"], site=f"ns-{r['code']}", quantity=q, pickup_by=iso(pickup_by), deliver_by=iso(deliver_by))
            self.ev(t_post, post, f"open pickup {k}")
            k += 1
        self.open_planned = k

    def active_story(self, stage, r, drv, hub, est, t0, i):
        board = self.board
        code, hkey, site = drv["code"], hub["key"], f"ns-{r['code']}"
        near_pick = self.now + timedelta(minutes=25 if i == 0 else 100 + 20 * i)
        pickup_by = near_pick if stage == "reserved" else self.now + timedelta(minutes=60)
        deliver_by = pickup_by + timedelta(hours=3 + i % 3)
        st = {}

        def post():
            q = min(est, max(1, self.nums()[1][site]["free"] - self.nums()[1][site]["posted"]))
            q = min(q, max(1, self.nums()[0][hkey]["free"] - self.nums()[0][hkey]["posted"]))
            before = set(self.store.get()["pickups"])
            board.run("pickup", OFFICER_CODE, hub=hkey, site=site, quantity=q, pickup_by=iso(pickup_by), deliver_by=iso(deliver_by))
            st["pickup"] = (set(self.store.get()["pickups"]) - before).pop()

        self.ev(t0, post, f"active {i} post")
        self.ev(t0 + timedelta(minutes=6), lambda: board.run("claim", code, driver=code, pickup=st["pickup"]), f"active {i} claim")
        if stage != "reserved":
            self.ev(t0 + timedelta(minutes=40), lambda: board.run("pick", code, driver=code), f"active {i} pick")
        if stage == "partial":
            def part():
                trip = self.store.get()["trips"][code.casefold()]
                board.run("receive", code, driver=code, quantity=max(1, round(trip["qty"] * 0.4)))
            self.ev(t0 + timedelta(minutes=85), part, f"active {i} partial receipt")
        if stage == "return":
            self.ev(t0 + timedelta(minutes=100), lambda: board.run("return_start", OFFICER_CODE, driver=code,
                                                                   reason="Shelter was closed on arrival, goods go back (simulated)."), f"active {i} return start")
        return st

    def make_reports(self):
        rng, now = self.rng, self.now
        areas = [geo.LOCALITY[a]["name"].split(",")[0] for a in DEMO_AREAS]
        rows = []
        for i in range(15):
            a = areas[i % len(areas)] if i < 13 else areas[(i - 13) * 3]
            lm = LANDMARKS[i % len(LANDMARKS)] if i < 13 else LANDMARKS[(i - 13) * 3 % len(LANDMARKS)]
            rows.append((a, lm, now - timedelta(hours=5 + i * 9 + rng.randint(0, 5))))
        # two deliberate overlaps (same area and landmark within a day), flagged by the real duplicate logic
        rows[13] = (rows[2][0], rows[2][1], rows[2][2] + timedelta(hours=7))
        rows[14] = (rows[5][0], rows[5][1], rows[5][2] + timedelta(hours=4))
        for i, (a, lm, t) in enumerate(rows):
            def make(i=i, a=a, lm=lm, t=t):
                body = {"submission_id": f"demo-report-{i + 1:03d}-{self.seed % 100000:05d}", "location_type": ["bridge", "pavement", "transport", "market", "park"][i % 5],
                        "area": a[:80], "landmark": lm, "people": 2 + (i * 5) % 13, "assistance": ["blankets", "both", "blankets", "shelter"][i % 4],
                        "observed_at": local(t - timedelta(minutes=30)), "notes": "SIMULATED citizen report for the demonstration.", "follow_up": False}
                res = dm.submit_report(self.d, body, f"198.51.100.{i + 1}")
                self.reports.append(res["reference"])
            self.ev(t, make, f"report {i}")

        def triage():
            for j, ref in enumerate(self.reports):
                if j in (0, 1, 3):
                    dm.act_report(self.d, "review", {"ref": ref, "note": "Looked at on the simulated rounds."}, OFFICER)
                elif j in (4, 6):
                    dm.act_report(self.d, "follow_up", {"ref": ref}, OFFICER)
                elif j == 7:
                    dm.act_report(self.d, "dismiss", {"ref": ref, "note": "Could not be found on the simulated rounds."}, OFFICER)
        self.reports = []
        self.ev(now - timedelta(minutes=30), triage, "triage reports")

    # ------------------------------------------------------------------ run
    def execute_events(self):
        previous = plan.set_clock(self.clock)
        before_clock, before_rand = self.d.clock, self.d.rand
        self.d.clock = self.clock
        ref_rng = random.Random(self.seed ^ 0xB10C)
        self.d.rand = lambda n: ref_rng.randbytes(n).hex()  # request and report references repeat for the same seed
        try:
            for t, _, fn, label in sorted(self.events, key=lambda e: (e[0], e[1])):
                self.clock.t = t
                try:
                    fn()
                except SeedError:
                    raise
                except Exception as exc:  # name the event that failed
                    raise SeedError(f"{label}: {type(exc).__name__}: {exc}") from exc
            self.clock.t = self.now
            self.d.sweep()
        finally:
            plan.set_clock(previous)
            self.d.clock, self.d.rand = before_clock, before_rand

    def locations(self):
        d = self.d
        if True:
            tally = geo.run_pipeline(d, self.store, demo=True)
            rows = []
            for h in self.sup:
                rows.append((f"hub:{h['key']}", h["lat"], h["lon"], "simulated", "demo_seed", "demo", "Demonstration collection point near the " + h["area"] + " locality centre.",
                             "seed", {"area": h["area"], "name": h["name"]}))
            for v in self.vol:
                if v["has_location"]:
                    rows.append((f"volunteer:{v['code'].casefold()}", round(v["lat"], 3), round(v["lon"], 3), "simulated", "demo_seed", "demo",
                                 "Demonstration starting point near the " + v["area"] + " locality centre.", "seed",
                                 {"area": v["area"], "max_km": float(v["max_km"]), "until": iso(v["until"]), "how": "simulated"}))
            d.loc_set_many(rows)
        return tally

    def accounts(self):
        if not self.auth:
            return []

        def make(email, role, name, code, profile, status="active"):
            password = secrets.token_urlsafe(14)
            try:
                aid = self.auth.create_account(email, password, role, name, code, profile, status, "demo-seed")
            except Exception:
                return None  # already exists: keep the earlier password
            self.credentials.append({"role": role, "status": status, "email": email, "password": password, "code": code})
            return aid
        for n in (1, 2):
            make(f"officer{n}@{DEMO_DOMAIN}", "duty_officer", f"Demo Duty Officer {n}", f"DEMO-DUTY-{n}", {})
        owners = [self.sup[i] for i in (0, 1, 4, 5)]
        for n, h in enumerate(owners, 1):
            aid = make(f"supplier{n}@{DEMO_DOMAIN}", "supplier", f"Demo Supplier {n}", h["code"],
                       {"org_type": "ngo" if n % 2 else "company", "collection_area": h["area"], "collection_window": "10:00 to 18:00 (simulated)"})
            if aid:
                self.auth.claim("hub", h["key"], aid, "demo-seed")
        picks = [next((v for v in self.vol if v["vehicle"] == k and v["group"] in ("available", "busy")), None) for k in ("van", "car", "two_wheeler", "truck")]
        for n, v in enumerate([p for p in picks if p], 1):
            aid = make(f"volunteer{n}@{DEMO_DOMAIN}", "volunteer", v["name"], v["code"],
                       {"service_area": v["area"].split(",")[0], "vehicle_type": v["vehicle"], "capacity": v["capacity"], "availability": "flexible"})
            if aid:
                self.auth.claim("volunteer", v["code"].casefold(), aid, "demo-seed")
        pend = [("Warm Hands Demo Trust", "ngo", "Rohini"), ("Demo Fabric Wholesalers", "company", "Karol Bagh"), ("Demo Youth Seva", "community_group", "Dwarka"),
                ("Demo Residents Forum", "community_group", "Saket"), ("Demo College Cell", "school_or_college", "Janakpuri")]
        for n, (org, kind, area) in enumerate(pend, 1):
            make(f"pending-supplier{n}@{DEMO_DOMAIN}", "supplier", org, f"DS-P{n}", {"org_type": kind, "collection_area": area}, "pending")
        return self.credentials

    def run(self):
        log = self.log
        log("Building the demonstration world")
        sizes = self.make_suppliers()
        self.make_volunteers()
        self.assign_volunteer_groups()
        self.choose_shelters()
        self.plan_requirements()
        self.plan_requirements_events()
        self.plan_history()
        self.plan_current()
        self.make_reports()
        log(f"{len(self.events)} dated events planned; replaying 14 days through the real command path")
        self.execute_events()
        tally = self.locations()
        creds = self.accounts()
        world = self.world(tally, sizes)
        self.d.meta_set("demo_world", world)
        return {"world": world, "credentials": creds, "skipped": self.skipped}

    def world(self, tally, sizes):
        doc = self.store.get()
        reqs = self.d.requests()
        world = {
            "seed": self.seed, "built_for": iso(self.now), "version": 1,
            "suppliers": [{k: s[k] for k in ("key", "name", "organisation", "area", "area_id", "size", "code", "lat", "lon", "role", "target")} for s in self.sup],
            "volunteers": [{k: v[k] for k in ("code", "name", "vehicle", "vehicle_label", "capacity", "area", "area_id", "max_km", "lat", "lon", "group", "has_location")}
                           for v in self.vol],
            "requirements": [{"ref": r.get("ref"), "code": r["code"], "role": r["role"], "state": r["role"]} for r in self.reqs],
            "spare_shelters": [c for _, c in self.shelter_queue][:60],
            "locations": tally, "size_classes": sizes,
            "assumptions": {"size_ranges": SIZE_RANGE, "vehicle_capacity": VEHICLE_CAPACITY, "max_km": MAX_KM},
        }
        world["counts"] = {
            "suppliers": len(self.sup), "volunteers": len(self.vol), "requirements": len(reqs),
            "citizen_reports": len(self.d.reports()), "pickups_open": sum(1 for p in doc["pickups"].values() if p["status"] == "open"),
            "deliveries_active": len(doc["trips"]), "deliveries_history": len(doc["history"]),
            "pending_supplier_approvals": 5, "pending_verification": sum(1 for r in reqs if r["status"] in dm.OPEN),
        }
        return world


rng_days = {i: 2 + (i * 5) % 5 for i in range(40)}  # how many days each hub's final count stays valid (2 to 6)


def seed(store, d, auth=None, seed=SEED, now=None, log=None):
    """Fill an EMPTY demonstration board and demand store. The caller (app/demo.py) guarantees both are demo storage."""
    return Seeder(store, d, auth, seed, now, log).run()
