"""Phase 5B: interchangeable routing providers.

Every provider answers the same question: how far, and how long, from point A to point B for a given vehicle.
Every answer says what kind of figure it is:

  road            a route computed on a road network (only from a routing engine that really ran)
  simulated_road  Demo Mode estimate: straight-line distance x a detour factor, at a configured average speed
  straight_line   great-circle distance only. A LOWER BOUND on the road distance. It carries no duration.
  unavailable     no figure. Nothing is substituted.

Providers
  SimulatedProvider      offline, deterministic, used by Demo Mode.
  StraightLineProvider   offline, used by Live Mode until a routing engine is configured. Distance only.
  OsrmProvider           a routing engine you host yourself. Opt-in through WARMLINK_OSRM_URL and accepted ONLY for a
                         loopback address, so coordinates never leave the machine. No public endpoint is ever used.
  AmazonLocationProvider placeholder for Phase 5C. Makes no network call and always answers `unavailable`.

Nothing here reads or writes a database, and nothing here may be called from inside an inventory transaction.
"""

import json
import math
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")

KIND_LABEL = {
    "road": "Road-network route",
    "simulated_road": "Estimated travel time — simulation model",
    "straight_line": "Straight-line distance only — travel time unverified",
    "unavailable": "Route unavailable",
}
VEHICLES = ("none", "bicycle", "two_wheeler", "auto_rickshaw", "car", "van", "truck")


@dataclass(frozen=True)
class TravelModel:
    """Assumptions of the offline demonstration model (docs/travel-time-model.md). Configurable, never measured."""
    detour: float = 1.35
    speeds: dict = field(default_factory=lambda: {"none": 4.0, "bicycle": 12.0, "two_wheeler": 25.0, "auto_rickshaw": 20.0,
                                                  "car": 22.0, "van": 18.0, "truck": 16.0})
    loading_min: int = 10
    handover_min: int = 5

    def public(self):
        return {"detour": self.detour, "speeds_kmh": dict(self.speeds), "loading_min": self.loading_min, "handover_min": self.handover_min}

    @classmethod
    def from_dict(cls, raw):
        base = cls()
        num = lambda v, lo, hi: isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi  # noqa: E731
        detour = raw.get("detour", base.detour)
        loading = raw.get("loading_min", base.loading_min)
        handover = raw.get("handover_min", base.handover_min)
        speeds = {**base.speeds, **(raw.get("speeds_kmh") or {})}
        if not num(detour, 1, 5):
            raise ValueError("detour must be a number from 1 to 5")
        if type(loading) is not int or type(handover) is not int or not 0 <= loading <= 240 or not 0 <= handover <= 240:
            raise ValueError("loading_min and handover_min must be whole minutes from 0 to 240")
        if set(speeds) != set(VEHICLES) or not all(num(v, 0.5, 130) for v in speeds.values()):
            raise ValueError("speeds_kmh must give 0.5 to 130 km/h for known vehicle types only")
        return cls(float(detour), {k: float(v) for k, v in speeds.items()}, loading, handover)

    @classmethod
    def load(cls, env=None):
        path = (os.environ if env is None else env).get("WARMLINK_TRAVEL_MODEL")
        if not path:
            return cls()
        with open(path, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))


def haversine_km(a, b):
    """Great-circle distance in km between (lat, lon) pairs. Mean Earth radius 6371.0088 km."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6371.0088 * math.asin(min(1.0, math.sqrt(h)))


_ACCURACY_ORDER = ("verified", "reported", "simulated", "approximate", "candidate", "unavailable")


def _accuracy(a, b):
    """The weaker of the two endpoints' position states."""
    states = [(x or {}).get("state", "unavailable") for x in (a, b)]
    return max(states, key=lambda s: _ACCURACY_ORDER.index(s) if s in _ACCURACY_ORDER else len(_ACCURACY_ORDER))


class Provider:
    name = "base"
    kind = "unavailable"
    has_duration = False
    expensive = False  # True when one route costs real computation, so callers should prefilter and batch (prepare)

    def identity(self):
        """A stable description for cache keys: unlike describe(), it never changes while the provider's answers do not."""
        return self.describe()

    def prepare(self, legs):
        """Optionally compute many (start, destination, vehicle) legs at once. The default does nothing."""
        return None

    def min_minutes(self, straight_km, vehicle):
        """A lower bound on the travel minutes for a straight-line distance, or None when no honest bound exists."""
        return None

    def _result(self, a, b, vehicle, kind, km=None, minutes=None, geometry=None, detail="", extra=None):
        point = lambda x: None if not x else {"lat": x["lat"], "lon": x["lon"]}  # noqa: E731
        out = {"start": point(a), "destination": point(b), "km": None if km is None else round(km, 2),
               "minutes": None if minutes is None else int(math.ceil(minutes - 1e-9)), "mode": vehicle, "geometry": geometry,
               "provider": self.name, "kind": kind, "label": KIND_LABEL[kind],
               "computed_at": datetime.now(IST).isoformat(timespec="seconds"), "accuracy": _accuracy(a, b),
               "status": "unavailable" if kind == "unavailable" else "ok", "detail": detail}
        if extra:
            out.update(extra)
        return out

    def route(self, a, b, vehicle):
        """a, b: {"lat", "lon", "state"} or None. vehicle: one of VEHICLES or None."""
        raise NotImplementedError

    def describe(self):
        return {"name": self.name, "kind": self.kind, "label": KIND_LABEL[self.kind], "road_network": self.kind == "road",
                "has_duration": self.has_duration}


class SimulatedProvider(Provider):
    name = "simulation-model"
    kind = "simulated_road"
    has_duration = True

    def __init__(self, model=None):
        self.model = model or TravelModel()

    def route(self, a, b, vehicle):
        if not a or not b:
            return self._result(a, b, vehicle, "unavailable", detail="A position is not recorded.")
        if vehicle not in self.model.speeds:
            return self._result(a, b, vehicle, "unavailable", detail="The vehicle type is not recorded, so no speed can be assumed.")
        km = haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) * self.model.detour
        return self._result(a, b, vehicle, "simulated_road", km, km / self.model.speeds[vehicle] * 60)

    def describe(self):
        return {**super().describe(), "assumptions": self.model.public()}


class StraightLineProvider(Provider):
    name = "straight-line"
    kind = "straight_line"

    def route(self, a, b, vehicle):
        if not a or not b:
            return self._result(a, b, vehicle, "unavailable", detail="A position is not recorded.")
        return self._result(a, b, vehicle, "straight_line", haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])),
                            detail="Great-circle distance. The road distance is longer, and no travel time is claimed.")


class UnavailableProvider(Provider):
    name = "none"

    def __init__(self, why="No routing provider is configured."):
        self.why = why

    def route(self, a, b, vehicle):
        return self._result(a, b, vehicle, "unavailable", detail=self.why)


class AmazonLocationProvider(UnavailableProvider):
    """Phase 5C integration point. Deliberately inert: no SDK import, no credentials read, no network call."""
    name = "amazon-location"

    def __init__(self):
        super().__init__("Amazon Location routing is not configured. It is planned for a later phase.")


def is_loopback_url(url):
    try:
        u = urllib.parse.urlsplit(url)
        u.port  # noqa: B018 - raises on a malformed port
    except ValueError:
        return False
    return u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1") and not u.username and not u.password


class OsrmProvider(Provider):
    """Client for self-hosted OSRM `route` services on this machine.

    One OSRM server answers for the ONE profile its data was prepared with; the profile name in the request path is ignored by the server. So
    each profile needs its own server, and this class claims only the profiles it was given an address for: a car engine is never asked for a
    walking or cycling route (that would be a road route for the wrong traveller, labelled as a walking one). `urls` maps a profile name to its address:

        {"car": "http://127.0.0.1:5001", "foot": "http://127.0.0.1:5002", "bike": "http://127.0.0.1:5003"}

    The car profile is also used for motorcycles, auto-rickshaws, vans and trucks, with the limits of that profile stated on every answer (no
    vehicle-specific restrictions such as weight, height or two-wheeler access)."""
    name = "osrm-local"
    kind = "road"
    has_duration = True
    expensive = True
    PROFILE = {"none": "foot", "bicycle": "bike"}    # everything else is driven
    PROFILES = ("car", "foot", "bike")
    APPROXIMATED = {"two_wheeler": "a motorcycle", "auto_rickshaw": "an auto-rickshaw", "van": "a van", "truck": "a goods vehicle"}

    def __init__(self, base_url=None, timeout=2.0, opener=None, urls=None):
        found = {k: v for k, v in (urls or {}).items() if v}
        if base_url:
            found.setdefault("car", base_url)
        for profile, url in found.items():
            if profile not in self.PROFILES:
                raise ValueError(f"Unknown routing profile '{profile}'. Use car, foot or bike.")
            if not is_loopback_url(url):
                raise ValueError("The OSRM URL must be http://127.0.0.1:<port> or http://localhost:<port>. Remote hosts are refused.")
        if not found:
            raise ValueError("Give at least one routing engine address.")
        self.urls = {k: v.rstrip("/") for k, v in sorted(found.items())}
        self.base = self.urls.get("car") or next(iter(self.urls.values()))
        self.timeout = timeout
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def identity(self):
        return {**self.describe(), "urls": self.urls}

    def describe(self):
        return {**super().describe(), "profiles": sorted(self.urls),
                "profile_note": "Each routing profile needs its own engine. " + ", ".join(sorted(self.urls)) + " configured; other travellers get no route rather than a route for the wrong traveller."}

    def supports(self, vehicle):
        return self.PROFILE.get(vehicle, "car") in self.urls

    def route(self, a, b, vehicle):
        if not a or not b:
            return self._result(a, b, vehicle, "unavailable", detail="A position is not recorded.")
        if vehicle not in VEHICLES:
            return self._result(a, b, vehicle, "unavailable", detail="The vehicle type is not recorded.")
        profile = self.PROFILE.get(vehicle, "car")
        base = self.urls.get(profile)
        if base is None:
            return self._result(a, b, vehicle, "unavailable", detail=f"No {profile} routing engine is configured, so no {'walking' if profile == 'foot' else 'cycling' if profile == 'bike' else 'driving'} "
                                                                    "route can be given. A route for a different kind of traveller is never substituted.")
        url = (f"{base}/route/v1/{'driving' if profile == 'car' else profile}/{a['lon']:.6f},{a['lat']:.6f};{b['lon']:.6f},{b['lat']:.6f}"
               "?overview=simplified&geometries=geojson&alternatives=false&steps=false")
        try:
            with self.opener.open(url, timeout=self.timeout) as resp:
                data = json.loads(resp.read(2_000_000))
            best = data["routes"][0]
            km, minutes = float(best["distance"]) / 1000, float(best["duration"]) / 60
            geometry = [[float(lat), float(lon)] for lon, lat in best["geometry"]["coordinates"]]
            if not (math.isfinite(km) and math.isfinite(minutes) and km >= 0 and minutes >= 0):
                raise ValueError
        except Exception as exc:  # engine down, no route, malformed answer: say so, substitute nothing
            return self._result(a, b, vehicle, "unavailable", detail=f"The local routing engine gave no usable route ({type(exc).__name__}).")
        note = f" Computed with the car profile for {self.APPROXIMATED[vehicle]}: vehicle-specific restrictions are not modelled." if vehicle in self.APPROXIMATED else ""
        return self._result(a, b, vehicle, "road", km, minutes, geometry, "Computed by the locally hosted routing engine. No live traffic." + note)


def parse_osrm_urls(text):
    """'car=http://127.0.0.1:5001,foot=http://127.0.0.1:5002' -> {'car': ..., 'foot': ...}. Raises ValueError for anything else."""
    out = {}
    for part in [x.strip() for x in (text or "").split(",") if x.strip()]:
        profile, sep, url = part.partition("=")
        if not sep or not profile.strip() or not url.strip():
            raise ValueError("WARMLINK_OSRM_URLS must look like car=http://127.0.0.1:5001,foot=http://127.0.0.1:5002")
        out[profile.strip().casefold()] = url.strip()
    return out


MOTORISED_VEHICLES = ("two_wheeler", "auto_rickshaw", "car", "van", "truck")  # people on foot and bicycles are not slowed by a traffic scenario


class TrafficProvider(Provider):
    """An ESTIMATE with a SIMULATED traffic scenario applied: the estimated minutes of a motorised vehicle are multiplied by the scenario's
    overall factor. Never presented as live traffic. A road closure is not modelled here: with no road network there is no alternative path to
    find, so none is claimed (use a road-network provider, or mark a route unavailable in the What-If Simulator)."""

    def __init__(self, base, traffic):
        self.base, self.traffic = base, traffic
        self.name, self.kind, self.has_duration, self.expensive = base.name, base.kind, base.has_duration, base.expensive

    def identity(self):
        return {**self.base.identity(), "traffic": self.traffic.key, "factor": self.traffic.overall()}

    def prepare(self, legs):
        return self.base.prepare(legs)

    def min_minutes(self, straight_km, vehicle):
        return self.base.min_minutes(straight_km, vehicle)  # a factor of 1 or more only lengthens a trip, so the base lower bound stays valid

    def route(self, a, b, vehicle):
        r = self.base.route(a, b, vehicle)
        f = self.traffic.overall()
        if r["status"] == "ok" and r["minutes"] is not None and vehicle in MOTORISED_VEHICLES and f != 1.0:
            r = {**r, "minutes": int(math.ceil(r["minutes"] * f - 1e-9)),
                 "detail": (r.get("detail") or "") + f" Simulated traffic: {self.traffic.label}, travel time x{f:g}. Not live traffic."}
        return r

    def describe(self):
        return {**self.base.describe(), "traffic": self.traffic.public()}


_ROAD_GRAPH = {"on": False, "log": None}


def enable_road_graph(on=True, log=None):
    """run.py switches this on, so only the real application server ever loads the road graph. Library callers and the unit
    tests leave it off and stay deterministic whether or not a graph file happens to exist on the machine."""
    _ROAD_GRAPH.update(on=on, log=log)


def choose(demo, model=None, env=None, road_graph=None, log=None):
    """The routing provider to use. Order: a self-hosted OSRM engine (WARMLINK_OSRM_URL), then a local road graph built by
    tools/setup_road_network.py (only when `road_graph` is True: run.py asks for it, library callers and tests do not),
    then the estimate (Demo Mode) or straight-line distance (Live Mode). WARMLINK_ROUTING=estimate forces the estimate."""
    env = os.environ if env is None else env
    url, urls = env.get("WARMLINK_OSRM_URL"), env.get("WARMLINK_OSRM_URLS")
    if url or urls:
        return OsrmProvider(url, urls=parse_osrm_urls(urls) if urls else None)
    if (_ROAD_GRAPH["on"] if road_graph is None else road_graph) and env.get("WARMLINK_ROUTING", "auto") != "estimate":
        import roadgraph  # imported here: the graph module needs this one
        found = roadgraph.load_provider(env, log or _ROAD_GRAPH["log"])
        if found is not None:
            return found
    return SimulatedProvider(model or TravelModel.load(env)) if demo else StraightLineProvider()
