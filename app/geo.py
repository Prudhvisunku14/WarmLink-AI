"""Phase 5A: geographical intelligence.

Everything about WHERE things are, in one place:

* a small Delhi locality gazetteer (approximate centres, hand-entered, NOT surveyed),
* location states and provenance (verified, candidate, approximate, simulated, unavailable),
* a reusable shelter geocoding pipeline with a provider seam (nothing external is enabled by default),
* supplier and volunteer location submission with ownership and shift expiry,
* the Duty Officer operations-map payload.

Rules that never bend:
  - An approximate or geocoded point is never called a verified shelter entrance. Only an officer's
    attested record (`coords`, Phase 5.5B) is `verified`.
  - Simulated points exist only in Demo Mode storage and are labelled `simulated`.
  - Citizen-report locations never appear here.
  - A volunteer's location is one shift-scoped confirmation, never tracking, and expires with the shift.
"""

import hashlib
import json
import math
import re
import threading
import time
from datetime import datetime, timedelta

from auth import AuthError
from demand import COORD_SOURCES, DELHI_BOX, OPEN, official_shelters, fulfilment
from plan import driver_of

STATES = ("verified", "candidate", "approximate", "simulated", "unavailable")
STATE_LABEL = {
    "verified": "Verified by a Duty Officer",
    "candidate": "Candidate, not verified",
    "approximate": "Approximate (locality level)",
    "simulated": "Simulated for demonstration",
    "unavailable": "Location unavailable",
    "reported": "Reported by the owner, not yet verified",
}
MAX_SHIFT_HOURS = 14
MAX_TRAVEL_KM = 60
SIMULATED_RADIUS_M = 650

# Approximate locality centres. Hand-entered from general knowledge of Delhi, rounded to four decimals.
# They place a marker "somewhere in this locality" for review or demonstration. They are not surveyed points,
# are not shelter or supplier entrances, and may be off by one to three kilometres.
GAZETTEER = [
    {"id": "rohini", "name": "Rohini", "lat": 28.7360, "lon": 77.1130, "aliases": ["rohini"]},
    {"id": "dwarka", "name": "Dwarka", "lat": 28.5823, "lon": 77.0500, "aliases": ["dwarka"]},
    {"id": "karol-bagh", "name": "Karol Bagh", "lat": 28.6514, "lon": 77.1907, "aliases": ["karol bagh", "regharpura", "motia khan", "bapa nagar", "ajmal khan", "padam nagar"]},
    {"id": "saket", "name": "Saket", "lat": 28.5245, "lon": 77.2066, "aliases": ["saket", "malviya nagar"]},
    {"id": "lajpat-nagar", "name": "Lajpat Nagar", "lat": 28.5677, "lon": 77.2433, "aliases": ["lajpat nagar", "defence colony"]},
    {"id": "nehru-place", "name": "Nehru Place", "lat": 28.5491, "lon": 77.2531, "aliases": ["nehru place", "kalkaji", "govindpuri"]},
    {"id": "janakpuri", "name": "Janakpuri", "lat": 28.6219, "lon": 77.0878, "aliases": ["janakpuri", "tilak nagar", "vikaspuri"]},
    {"id": "civil-lines", "name": "Civil Lines", "lat": 28.6811, "lon": 77.2227, "aliases": ["civil lines", "kashmere gate", "kashmire gate", "tis hazari"]},
    {"id": "shahdara", "name": "Shahdara", "lat": 28.6733, "lon": 77.2896, "aliases": ["shahdara", "shahdra", "seelampur", "welcome"]},
    {"id": "mayur-vihar", "name": "Mayur Vihar", "lat": 28.6089, "lon": 77.2951, "aliases": ["mayur vihar", "patparganj", "trilokpuri"]},
    {"id": "pitampura", "name": "Pitampura", "lat": 28.7030, "lon": 77.1313, "aliases": ["pitampura", "shalimar bagh", "ashok vihar"]},
    {"id": "vasant-kunj", "name": "Vasant Kunj", "lat": 28.5200, "lon": 77.1590, "aliases": ["vasant kunj", "mahipalpur", "munirka"]},
    {"id": "connaught-place", "name": "Connaught Place", "lat": 28.6315, "lon": 77.2167, "aliases": ["connaught", "janpath", "barakhamba", "bengali market"]},
    {"id": "rajouri-garden", "name": "Rajouri Garden", "lat": 28.6490, "lon": 77.1166, "aliases": ["rajouri", "raja garden", "tagore garden"]},
    {"id": "hauz-khas", "name": "South Delhi (Hauz Khas)", "lat": 28.5494, "lon": 77.2001, "aliases": ["hauz khas", "green park", "safdarjung"]},
    {"id": "jama-masjid", "name": "Jama Masjid, Old Delhi", "lat": 28.6507, "lon": 77.2334, "aliases": ["jama masjid", "chandni chowk", "lahori gate", "fatehpuri", "mori gate", "ajmere gate", "ajmeri gate", "kucha", "turkman"]},
    {"id": "nizamuddin", "name": "Nizamuddin", "lat": 28.5880, "lon": 77.2509, "aliases": ["nizamuddin", "nizamuddin basti"]},
    {"id": "sarai-kale-khan", "name": "Sarai Kale Khan", "lat": 28.5882, "lon": 77.2576, "aliases": ["sarai kale khan", "sarai kale"]},
    {"id": "aiims", "name": "AIIMS, Ansari Nagar", "lat": 28.5672, "lon": 77.2100, "aliases": ["aiims", "ansari nagar"]},
    {"id": "lodhi", "name": "Lodhi Road", "lat": 28.5918, "lon": 77.2273, "aliases": ["lodhi"]},
    {"id": "okhla", "name": "Okhla", "lat": 28.5355, "lon": 77.2750, "aliases": ["okhla", "jamia nagar"]},
    {"id": "badarpur", "name": "Badarpur", "lat": 28.4936, "lon": 77.3036, "aliases": ["badarpur", "sangam vihar"]},
    {"id": "anand-vihar", "name": "Anand Vihar", "lat": 28.6469, "lon": 77.3159, "aliases": ["anand vihar", "karkardooma"]},
    {"id": "pahar-ganj", "name": "Pahar Ganj", "lat": 28.6439, "lon": 77.2121, "aliases": ["pahar ganj", "paharganj", "multani dhanda", "ram nagar"]},
    {"id": "yamuna-bazar", "name": "Yamuna Bazar", "lat": 28.6636, "lon": 77.2370, "aliases": ["yamuna bazar", "yamuna bazaar", "yamuna pushta", "yamuna"]},
    {"id": "mangolpuri", "name": "Mangolpuri", "lat": 28.6960, "lon": 77.0830, "aliases": ["mangolpuri", "sultanpuri"]},
    {"id": "bawana", "name": "Bawana", "lat": 28.7960, "lon": 77.0450, "aliases": ["bawana"]},
    {"id": "jhandewalan", "name": "Jhandewalan", "lat": 28.6446, "lon": 77.2000, "aliases": ["jhandewalan", "jhandewala"]},
]
LOCALITY = {g["id"]: g for g in GAZETTEER}

# The fifteen areas used for demonstration suppliers (see tools/seed_demo.py): the gazetteer id of each.
DEMO_AREAS = ["rohini", "dwarka", "karol-bagh", "saket", "lajpat-nagar", "nehru-place", "janakpuri", "civil-lines",
              "shahdara", "mayur-vihar", "pitampura", "vasant-kunj", "connaught-place", "rajouri-garden", "hauz-khas"]


# ------------------------------------------------------------------ small helpers
def normalise(text):
    """Case-folded words only: punctuation and repeated spaces removed. The original value is never altered."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).split())


def km(a, b):
    """Straight-line (great-circle) distance in kilometres between (lat, lon) pairs. Never a travel time."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def in_delhi(lat, lon):
    return DELHI_BOX[0] <= lat <= DELHI_BOX[1] and DELHI_BOX[2] <= lon <= DELHI_BOX[3]


def check_point(lat, lon):
    for v in (lat, lon):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v:
            raise AuthError("Enter latitude and longitude as numbers.", 400, "coordinates")
    if not in_delhi(lat, lon):
        raise AuthError("These coordinates are outside Delhi. Latitude should be about 28.4 to 28.9 and longitude 76.8 to 77.4.", 400, "coordinates")
    return round(float(lat), 6), round(float(lon), 6)


def locality_matches(name):
    """Distinct gazetteer localities whose alias appears in `name` as whole words."""
    text = " " + normalise(name) + " "
    found = []
    for g in GAZETTEER:
        if any(" " + normalise(a) + " " in text for a in g["aliases"]):
            found.append(g)
    return found


def spread(code, radius_m=SIMULATED_RADIUS_M):
    """A deterministic offset (within `radius_m`) from the locality centre, derived from the shelter code, so that
    several shelters in one locality do not sit on one point. Same code, same offset, every run."""
    h = hashlib.sha256(("spread:" + str(code)).encode()).digest()
    angle = int.from_bytes(h[:4], "big") / 2 ** 32 * 2 * math.pi
    dist = (0.25 + 0.75 * int.from_bytes(h[4:8], "big") / 2 ** 32) * radius_m
    return (dist * math.cos(angle) / 111320.0, dist * math.sin(angle) / (111320.0 * math.cos(math.radians(28.6))))


# ------------------------------------------------------------------ geocoding providers (the seam)
class Provider:
    """A geocoding source. `lookup` returns candidate dicts {lat, lon, label, kind, confidence}."""
    name = "base"
    enabled = False
    terms = ""

    def lookup(self, query):  # pragma: no cover - interface
        raise NotImplementedError


class GazetteerProvider(Provider):
    """Locality-level only. Always available, offline, free. Never more than `approximate`."""
    name = "gazetteer"
    enabled = True
    terms = "Local hand-entered locality centres. No terms; no network."

    def lookup(self, query):
        return [{"lat": g["lat"], "lon": g["lon"], "label": g["name"], "kind": "locality", "confidence": "locality",
                 "locality": g["id"]} for g in locality_matches(query)]


class NominatimProvider(Provider):
    """OpenStreetMap Nominatim, for single officer-initiated lookups only.

    DISABLED unless explicitly enabled (environment WARMLINK_GEOCODER=nominatim), and even then it is limited to
    one request per second with an identifying User-Agent, at most `budget` lookups per process, and it is never
    called from a loop over the shelter list. Bulk geocoding of the public service is against its usage policy;
    use a licensed provider (for example Amazon Location Service, Phase 5B) for batch work."""
    name = "nominatim"
    terms = "https://operations.osmfoundation.org/policies/nominatim/ (max 1 request/second, identify the application, no bulk use)"
    URL = "https://nominatim.openstreetmap.org/search"

    def __init__(self, enabled=False, fetch=None, budget=25, agent="WarmLink-AI-hackathon/1.0 (local officer tool)"):
        self.enabled, self.budget, self.agent = enabled, budget, agent
        self._fetch, self._last, self._lock = fetch, 0.0, threading.Lock()

    def _get(self, url):
        if self._fetch:
            return self._fetch(url)
        from urllib.request import Request, urlopen
        with urlopen(Request(url, headers={"User-Agent": self.agent, "Accept": "application/json"}), timeout=10) as res:
            return json.loads(res.read(200000))

    def lookup(self, query):
        if not self.enabled:
            raise AuthError("External geocoding is not enabled.", 409, "geocoder_disabled")
        with self._lock:
            if self.budget <= 0:
                raise AuthError("The lookup budget for this session is used up. Place the shelter by hand.", 429, "geocoder_budget")
            wait = 1.05 - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self.budget -= 1
            self._last = time.monotonic()
        from urllib.parse import urlencode
        data = self._get(self.URL + "?" + urlencode({"q": query + ", Delhi, India", "format": "jsonv2", "limit": 5, "countrycodes": "in",
                                                      "viewbox": "76.7,29.0,77.5,28.3", "bounded": 1}))
        out = []
        for r in data if isinstance(data, list) else []:
            try:
                lat, lon = float(r["lat"]), float(r["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if in_delhi(lat, lon):
                out.append({"lat": round(lat, 6), "lon": round(lon, 6), "label": str(r.get("display_name", ""))[:160],
                            "kind": str(r.get("type", ""))[:30], "confidence": "geocoder"})
        return out


class AmazonLocationProvider(Provider):
    """Placeholder for Phase 5B. Nothing is called, no resource is created, nothing is configured."""
    name = "amazon-location"
    enabled = False
    terms = "Not configured in Phase 5A."

    def lookup(self, query):
        raise AuthError("Amazon Location Service is not configured.", 409, "geocoder_disabled")


def default_providers(env=None):
    import os
    env = env if env is not None else os.environ
    return [GazetteerProvider(), NominatimProvider(enabled=str(env.get("WARMLINK_GEOCODER", "")).lower() == "nominatim"),
            AmazonLocationProvider()]


# ------------------------------------------------------------------ the shelter geocoding pipeline
def resolve(d, key, known=None):
    """Best stored location for `key` (for example 'shelter:128'): officer-verified first, then any other state.
    Returns {lat, lon, state, source, ...} or None. `known` = (coords, locations) already loaded, for batch runs."""
    coords, locs = known if known else (d.coords(), d.locations())
    verified = coords.get(key)
    if verified:
        return {"lat": verified["lat"], "lon": verified["lon"], "state": "verified", "source": verified["source"],
                "method": COORD_SOURCES.get(verified["source"], verified["source"]), "by": verified["by"], "time": verified["time"],
                "note": verified["note"], "extra": {}}
    stored = locs.get(key)
    return stored if stored and stored["state"] != "unavailable" else None


def geocode_shelter(d, code, name, *, demo=False, providers=None, store=True, force=False, use_external=False, known=None):
    """Locate one shelter. Steps (docs/geocoding-pipeline.md):
    1 normalise, preserving the government values; 2 existing verified record wins; 3 stored result is reused;
    4 providers are consulted (the local gazetteer always, an external one only when enabled AND `use_external`);
    5 candidates are validated inside Delhi; 6 ambiguity is detected; 7 uncertain results are flagged for review;
    8 provenance is stored; 9 only results the provider terms allow are cached (gazetteer results always are).
    Never returns `verified` unless an officer verified it."""
    key = f"shelter:{code}"
    original = {"name": name, "code": code}  # government values, preserved as given
    out = {"key": key, "original": original, "normalised": normalise(name), "candidates": [], "ambiguous": False, "review": False,
           "providers": [], "state": "unavailable", "lat": None, "lon": None, "reason": ""}
    existing = resolve(d, key, known)
    if existing and not force:
        return {**out, "state": existing["state"], "lat": existing["lat"], "lon": existing["lon"], "source": existing["source"],
                "reason": "Already recorded: " + STATE_LABEL.get(existing["state"], existing["state"]), "reused": True,
                "review": existing["state"] in ("candidate", "approximate")}
    providers = providers if providers is not None else default_providers()
    cands = []
    for p in providers:
        if not p.enabled or (p.name != "gazetteer" and not use_external):
            continue
        out["providers"].append(p.name)
        for c in p.lookup(name):
            try:
                c["lat"], c["lon"] = check_point(c["lat"], c["lon"])
            except AuthError:
                continue
            cands.append({**c, "provider": p.name})
    out["candidates"] = cands
    if not cands:
        out["reason"] = "No locality or address match. Place the shelter by hand."
        out["review"] = True
        return out
    fine = [c for c in cands if c["provider"] != "gazetteer"]
    pool = fine or cands
    spreadm = max((km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a in pool for b in pool), default=0)
    if len(pool) > 1 and spreadm > 0.5:
        out.update(ambiguous=True, review=True, state="candidate",
                   reason=f"{len(pool)} different matches up to {spreadm:.1f} km apart. An officer must choose one.")
        return out
    pick = pool[0]
    out.update(lat=pick["lat"], lon=pick["lon"], source=pick["provider"], review=True)
    if pick["provider"] == "gazetteer":
        if demo:
            dlat, dlon = spread(code)
            lat, lon = check_point(pick["lat"] + dlat, pick["lon"] + dlon)
            out.update(state="simulated", lat=lat, lon=lon,
                       reason=f"Demonstration point near the {pick['label']} locality centre. Not the shelter's real position.")
        else:
            out.update(state="approximate", reason=f"Locality level only ({pick['label']}). Not a verified entrance.")
    else:
        out.update(state="candidate", reason="Geocoder match. Not verified until an officer checks it on the ground.")
    if store and out["state"] != "unavailable":
        d.loc_set(key, out["lat"], out["lon"], out["state"], out["source"], "pipeline",
                  out["reason"], "pipeline", {"original": original, "normalised": out["normalised"], "provider_terms": next(
                      (p.terms for p in providers if p.name == out["source"]), ""), "locality": pick.get("locality")})
    return out


def run_pipeline(d, store, *, demo=False, only=None, providers=None):
    """Batch over the stored DUSIB list using LOCAL providers only (never the network)."""
    shelters = official_shelters(store)
    local = providers if providers is not None else [GazetteerProvider()]
    tally = {s: 0 for s in STATES}
    known, rows = (d.coords(), d.locations()), []
    for code, row in sorted(shelters.items()):
        if only and code not in only:
            continue
        res = geocode_shelter(d, code, row["name"], demo=demo, providers=local, store=False, known=known)
        tally[res["state"]] += 1
        if res.get("reused") or res["lat"] is None:
            continue
        pick = next((p for p in local if p.name == res.get("source")), None)
        rows.append((f"shelter:{code}", res["lat"], res["lon"], res["state"], res["source"], "pipeline", res["reason"], "pipeline",
                     {"original": res["original"], "normalised": res["normalised"], "provider_terms": pick.terms if pick else ""}))
    if rows:
        d.loc_set_many(rows)
    return tally


# ------------------------------------------------------------------ locations owned by suppliers and volunteers
PIN = re.compile(r"^110\d{3}$")


def _how(body):
    how = body.get("how")
    if how not in ("browser", "map", "manual"):
        raise AuthError("Say how this location was chosen.", 400, "how")
    return how


def set_supplier_location(d, hub_key, hub_name, body, account):
    """A supplier proposes a collection-point location. It is `candidate` until a Duty Officer verifies it.
    Editing a verified location withdraws the verification (the new position needs checking again)."""
    if body.get("confirm") is not True:
        raise AuthError("Confirm that this is the collection point.", 400, "confirm")
    lat, lon = check_point(body.get("lat"), body.get("lon"))
    pin = str(body.get("pin") or "").strip()
    if pin and not PIN.match(pin):
        raise AuthError("Enter a six-digit Delhi PIN code starting 110, or leave it empty.", 400, "pin")
    area = " ".join(str(body.get("area") or "").split())[:80]
    if len(area) < 2 or "@" in area or re.search(r"\d{7,}", area):
        raise AuthError("Enter the collection area (no contact details).", 400, "area")
    how = _how(body)
    key = "hub:" + hub_key
    d.del_coord(key)
    d.loc_set(key, lat, lon, "candidate", "supplier_reported", how, f"Reported by the supplier ({how}).", account.code,
              {"pin": pin, "area": area, "name": hub_name})
    d.event("coord:" + key, account.code, "supplier_location", {"how": how})
    return {"key": key, "state": "candidate", "label": STATE_LABEL["candidate"]}


LOCATION_UPDATES_PER_HOUR = 6   # accepted shift-location updates per volunteer per rolling hour; a counter only, never a history of positions


def _spend_location_update(d, key, now):
    """Restrict repeated location updates. The only thing kept is a count and the time its hour began: no position, no trail.
    Removing a location does not reset the count, so remove-and-set cannot be used to get around the limit."""
    meta = "loc_rate:" + key
    row = d.meta_get(meta) or {}
    start, n = row.get("start"), int(row.get("n") or 0)
    try:
        fresh = start and datetime.fromisoformat(start) + timedelta(hours=1) > now
    except (TypeError, ValueError):
        fresh = False
    if not fresh:
        start, n = now.isoformat(timespec="seconds"), 0
    if n >= LOCATION_UPDATES_PER_HOUR:
        wait = max(60, int((datetime.fromisoformat(start) + timedelta(hours=1) - now).total_seconds()))
        raise AuthError(f"Your location can be updated {LOCATION_UPDATES_PER_HOUR} times an hour. Try again in about {max(1, wait // 60)} minutes. "
                        "Your last confirmed location is still in use for this shift.", 429, "location_rate", retry_after=wait)
    d.meta_set(meta, {"start": start, "n": n + 1})


def set_volunteer_location(d, code, body, account, now):
    """One confirmation for the current shift. Stored coarsely (about 100 m), expires with the shift, and a volunteer
    who never presses the button has no location at all."""
    key = "volunteer:" + " ".join(str(code).split()).casefold()
    if body.get("clear") is True:
        d.loc_del(key)
        return {"cleared": True}
    if body.get("confirm") is not True:
        raise AuthError("Confirm the location for this shift.", 400, "confirm")
    lat, lon = check_point(body.get("lat"), body.get("lon"))
    lat, lon = round(lat, 3), round(lon, 3)
    km_max = body.get("max_km")
    if type(km_max) not in (int, float) or isinstance(km_max, bool) or not 1 <= km_max <= MAX_TRAVEL_KM:
        raise AuthError(f"Choose a maximum travel distance between 1 and {MAX_TRAVEL_KM} km.", 400, "max_km")
    hours = body.get("shift_hours", 6)
    if type(hours) not in (int, float) or isinstance(hours, bool) or not 0.5 <= hours <= MAX_SHIFT_HOURS:
        raise AuthError(f"A shift location lasts 30 minutes to {MAX_SHIFT_HOURS} hours.", 400, "shift")
    area = " ".join(str(body.get("area") or "").split())[:80]
    if area and ("@" in area or re.search(r"\d{7,}", area)):
        raise AuthError("Enter a starting area without contact details.", 400, "area")
    how = _how(body)
    _spend_location_update(d, key, now)   # after validation, so a refused request does not use up the allowance
    until = (now + timedelta(hours=hours)).isoformat(timespec="seconds")
    d.loc_set(key, lat, lon, "reported", "volunteer_reported", how, "Confirmed by the volunteer for this shift.", account.code,
              {"area": area, "max_km": float(km_max), "until": until, "how": how})
    return {"key": key, "until": until, "state": "reported"}


def own_location(d, key, now):
    loc = d.locations().get(key)
    if not loc:
        return None
    until = loc["extra"].get("until")
    if until and until <= now.isoformat(timespec="seconds"):
        if key.startswith("volunteer:") and loc["state"] == "reported":
            d.loc_del(key)   # a shift location is removed when the shift ends; only the fact that it expired is reported
            return {"expired": True, "state": "expired", "lat": None, "lon": None, "extra": {"until": until}}
        return {**loc, "expired": True}
    return loc


def verify_location(d, key, body, officer):
    """An officer verifies a stored candidate/reported/approximate position. It moves to `coords` as verified."""
    loc = d.locations().get(key)
    if not loc or key.startswith("volunteer:"):
        raise AuthError("There is no location to verify for that record.", 404, "not_found")
    if body.get("attested") is not True:
        raise AuthError("Confirm that you checked this location.", 400, "attested")
    source = body.get("source")
    if source not in COORD_SOURCES:
        raise AuthError("Choose where the verification came from.", 400, "source")
    note = " ".join(str(body.get("note") or "").split())[:160]
    if not note:
        raise AuthError("Describe how the location was checked.", 400, "note")
    lat, lon = check_point(body.get("lat", loc["lat"]), body.get("lon", loc["lon"]))
    d.set_coord(key, lat, lon, source, note, officer.code)
    d.loc_del(key)
    d.event("coord:" + key, officer.code, "location_verified", {"source": source})
    return {"key": key, "state": "verified"}


# ------------------------------------------------------------------ the operations map (Duty Officer)
KIND_LABEL = {
    "shelter": "Shelter", "urgent": "Urgent verified requirement", "verified_need": "Verified requirement", "pending": "Pending verification",
    "supplier": "Supplier with stock", "supplier_off": "Supplier not available", "volunteer": "Available volunteer",
    "volunteer_off": "Volunteer not available", "delivery": "Active delivery",
}


def _vol_state(v, trips, code, now_iso):
    if code in trips:
        return "busy"
    if v["until"] <= now_iso:
        return "ended"
    if v["from"] > now_iso:
        return "later"
    return "available"


def ops_map(d, store, profile_of=None, demo=False, now=None):
    """Everything the Live Operations Map shows. Built only from stored records; no marker without a recorded location."""
    from service import board_state, public_view
    from prioritise import verified_demand
    now = now or d.clock()
    iso = now.isoformat(timespec="seconds")
    doc = store.get()
    state = board_state(doc)
    pub = public_view(store)
    rows = (pub.get("shelters") or {}).get("rows", [])
    coords, locs = d.coords(), d.locations()
    reqs = d.requests(("pending", "under_verification", "verified"))
    by_code = {}
    for r in reqs:
        if r["code"]:
            by_code.setdefault(r["code"], []).append(r)
    fl = {r["ref"]: fulfilment(r, state) for r in reqs if r["status"] == "verified"}

    def loc_of(key):
        if key in coords:
            c = coords[key]
            return {"lat": c["lat"], "lon": c["lon"], "state": "verified", "source": COORD_SOURCES.get(c["source"], c["source"]),
                    "by": c["by"], "time": c["time"], "note": c["note"]}
        l = locs.get(key)
        if l and l["state"] != "unavailable":
            return {"lat": l["lat"], "lon": l["lon"], "state": l["state"], "source": l["source"], "by": l["by"], "time": l["time"],
                    "note": l["note"], "extra": l.get("extra", {})}
        return None

    markers, unlocated = [], []

    def add(m):
        markers.append(m)
        return m

    # ---- shelters, with any requirement overlaid
    for r in rows:
        code = str(r["code"])
        l = loc_of("shelter:" + code)
        mine = by_code.get(code, [])
        ver = next((x for x in mine if x["status"] == "verified"), None)
        pend = [x for x in mine if x["status"] in OPEN]
        kind, req = "shelter", None
        if ver:
            f = fl[ver["ref"]]
            urgent = ver["verification"].get("urgency") in ("high", "critical") and (f.get("outstanding") or 0) > 0
            kind = "urgent" if urgent else "verified_need"
            req = {"ref": ver["ref"], "status": f.get("state"), "requested": ver["requested"], "verified": f.get("confirmed"),
                   "reserved": f.get("reserved"), "in_transit": f.get("in_transit"), "fulfilled": f.get("delivered"),
                   "outstanding": f.get("outstanding"), "urgency": ver["verification"].get("urgency"), "needed_by": ver["needed_by"]}
        elif pend:
            kind = "pending"
            req = {"ref": pend[0]["ref"], "status": pend[0]["status"], "requested": pend[0]["requested"], "verified": None,
                   "reserved": None, "in_transit": None, "fulfilled": None, "outstanding": None, "urgency": pend[0]["urgency"],
                   "needed_by": pend[0]["needed_by"]}
        if not l:
            if req:
                unlocated.append({"id": "shelter:" + code, "name": r["name"], "code": code, "kind": kind, "reason": "Location not recorded"})
            continue
        add({"id": "shelter:" + code, "kind": kind, "lat": l["lat"], "lon": l["lon"], "label": r["name"], "code": code, "location": l["state"],
             "location_label": STATE_LABEL.get(l["state"], l["state"]), "location_note": l.get("note", ""), "simulated": l["state"] == "simulated",
             "operational_simulated": bool(demo and req),
             "occupancy": {"reported": r.get("latest"), "capacity": r.get("capacity"), "date": r.get("last_reported"), "type": r.get("type")},
             "requirement": req})
    # ---- suppliers (collection points)
    for key, h in state["hubs"].items():
        l = loc_of("hub:" + key)
        prof = (profile_of("hub", key) if profile_of else None) or {}
        free, ok = h["free"], not h["issue"]
        kind = "supplier" if ok and (free or 0) > 0 else "supplier_off"
        if not l:
            unlocated.append({"id": "hub:" + key, "name": h["name"], "code": None, "kind": kind, "reason": "Location not recorded"})
            continue
        add({"id": "hub:" + key, "kind": kind, "lat": l["lat"], "lon": l["lon"], "label": h["name"], "code": None, "location": l["state"],
             "location_label": STATE_LABEL.get(l["state"], l["state"]), "location_note": l.get("note", ""),
             "simulated": l["state"] == "simulated", "operational_simulated": bool(demo),
             "supplier": {"organisation": h.get("organisation") or "", "area": h.get("area") or prof.get("collection_area") or "",
                          "on_hand": h["quantity"], "available": free, "reserved": h["committed"], "posted": h["posted"],
                          "awaiting_recount": bool(h.get("recount")), "issue": h["issue"], "count_valid_until": h["until"],
                          "window": prof.get("collection_window") or ""}})
    # ---- volunteers who confirmed a location for the current shift
    trips = state["trips"]
    for code, v in state["volunteers"].items():
        l = locs.get("volunteer:" + code)
        if not l or (l["extra"].get("until") and l["extra"]["until"] <= iso):
            continue
        st = _vol_state(v, trips, code, iso)
        prof = (profile_of("volunteer", code) if profile_of else None) or {}
        add({"id": "volunteer:" + code, "kind": "volunteer" if st == "available" else "volunteer_off", "lat": l["lat"], "lon": l["lon"],
             "label": code, "code": code, "location": "reported" if l["state"] == "reported" else l["state"],
             "location_label": "Shift location confirmed by the volunteer" if l["state"] == "reported" else STATE_LABEL.get(l["state"], l["state"]),
             "location_note": l.get("note", ""), "simulated": l["state"] == "simulated", "operational_simulated": bool(demo),
             "volunteer": {"vehicle": prof.get("vehicle_type") or "", "capacity": v["capacity"], "from": v["from"], "until": v["until"],
                           "status": {"available": "Available", "busy": "On a delivery", "ended": "Availability ended", "later": "Starts later"}[st],
                           "max_km": l["extra"].get("max_km"), "area": l["extra"].get("area") or ""}})
    # ---- active deliveries (at the destination, plus a route line when both ends are located)
    lines = []
    hub_loc = {k: loc_of("hub:" + k) for k in state["hubs"]}
    for code, t in trips.items():
        code = driver_of(code, t)
        site = state["sites"].get(t["site"])
        scode = (site or {}).get("ref", {}).get("code") if site else None
        sl = loc_of("shelter:" + scode) if scode else None
        hl = hub_loc.get(t["hub"])
        left = t["qty"] - t.get("delivered", 0) - t.get("returned", 0)
        info = {"code": code, "delivery": t["id"], "status": t["status"], "quantity": t["qty"], "remaining": left,
                "from": (state["hubs"].get(t["hub"]) or {}).get("name", t["hub"]), "to": (site or {}).get("name", t["site"]), "deliver_by": t["arrival"]}
        if sl:
            add({"id": "delivery:" + t["id"], "kind": "delivery", "lat": sl["lat"], "lon": sl["lon"], "label": f"{code} → {info['to']}", "code": code,
                 "location": sl["state"], "location_label": STATE_LABEL.get(sl["state"], sl["state"]), "location_note": "Shown at the destination shelter.",
                 "simulated": sl["state"] == "simulated", "operational_simulated": bool(demo), "delivery": info})
        else:
            unlocated.append({"id": "delivery:" + t["id"], "name": f"{code} → {info['to']}", "code": None, "kind": "delivery", "reason": "Destination location not recorded"})
        if sl and hl:
            lines.append({"id": t["id"], "from": [hl["lat"], hl["lon"]], "to": [sl["lat"], sl["lon"]], "status": t["status"]})
    # ---- side panels, all computed from the same records
    items = []
    for r in d.requests(("verified",)):
        f = fl.get(r["ref"], {})
        if (f.get("outstanding") or 0) > 0:
            items.append({"ref": r["ref"], "name": r["name"], "code": r["code"], "urgency": r["verification"].get("urgency"), "shortage": f["outstanding"],
                          "needed_by": r["needed_by"], "verified_at": r["verification"].get("verified_at"), "delivered": f.get("delivered") or 0,
                          "reserved": f.get("reserved") or 0, "in_transit": f.get("in_transit") or 0, "status": f["state"]})
    from demand import _verified_items
    ranked = verified_demand(_verified_items(d, state, now), now, state["supply"])
    pickups = sorted((p for p in state["pickups"].values() if p["status"] == "open" and not p["lapsed"]), key=lambda p: p["pickup_by"])[:8]
    exceptions = [{"delivery": t["id"], "driver": driver_of(c, t), "status": t["status"], "hub": t["hub"], "site": t["site"], "qty": t["qty"]}
                  for c, t in trips.items() if t["status"] == "RECONCILIATION_REQUIRED" or (t["state"] == "reserved" and (t.get("expires") or t["arrival"]) <= iso)]
    located = {m["code"] for m in markers if m["kind"] == "volunteer"}
    free_codes = {c for c, v in state["volunteers"].items() if _vol_state(v, trips, c, iso) == "available"}
    available_vols = len(free_codes)
    no_location = sorted(free_codes - located)
    critical = sum(1 for i in items if i["urgency"] in ("high", "critical"))
    totals = state["ops"]["totals"]
    return {
        "now": iso, "demo": bool(demo), "box": DELHI_BOX, "markers": markers, "lines": lines, "unlocated": unlocated,
        "counts": {"markers": len(markers), "unlocated": len(unlocated), "shelters_total": len(rows),
                   "by_kind": {k: sum(1 for m in markers if m["kind"] == k) for k in KIND_LABEL},
                   "by_state": {s: sum(1 for m in markers if m["location"] == s) for s in STATE_LABEL}},
        "tiles": {"available_blankets": state["supply"], "outstanding_demand": state["need"], "available_volunteers": available_vols,
                  "volunteers_registered": len(state["volunteers"]), "active_deliveries": totals["active_deliveries"], "critical_shortages": critical},
        "ledger": totals["demand"],
        "volunteers": {**totals["volunteers"], "free_with_location": len(free_codes & located), "free_without_location": no_location},
        "priority": ranked["items"][:10] if isinstance(ranked, dict) else [],
        "pickups": [{"id": p["id"], "hub": state["hubs"].get(p["hub"], {}).get("name", p["hub"]), "site": state["sites"].get(p["site"], {}).get("name", p["site"]),
                     "quantity": p["quantity"], "pickup_by": p["pickup_by"], "deliver_by": p["deliver_by"]} for p in pickups],
        "exceptions": exceptions, "activity": [{"time": x["time"], "note": x["note"], "by": x["by"]} for x in state["log"][:12]],
        "localities": [{"id": g["id"], "name": g["name"], "lat": g["lat"], "lon": g["lon"]} for g in GAZETTEER],
    }
