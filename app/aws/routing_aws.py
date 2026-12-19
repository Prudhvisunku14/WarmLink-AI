"""Amazon Location Service as a routing provider (`route_provider.Provider`), and the fallback wrapper around any provider.

STATUS: implemented, NOT cloud-tested. It has only been run against a fake client. The request below follows the public documentation of the
`geo-routes` client's `calculate_routes` operation (Origin/Destination as [longitude, latitude], TravelMode, LegGeometryFormat); the response is read
defensively and ANYTHING unexpected makes the answer `unavailable`. It has never been compared with a real response, and this is listed as a gap.

What it claims, and what it does not
  * `kind` is "road" only when the service returned a route with a finite distance and a finite duration. Nothing is ever converted from a
    straight line: an error, a timeout, an empty answer or a malformed one is `unavailable`, with a plain-words reason.
  * Live traffic is NOT requested and NOT claimed (no DepartNow, no traffic options). The duration is the service's typical-conditions figure.
  * Travel modes offered by CalculateRoutes are Car, Pedestrian, Scooter and Truck. Mapping used here, with the limits stated on every answer:
        none (on foot) -> Pedestrian        two_wheeler -> Scooter (a scooter's rules, not a motorcycle's)
        car, van, auto_rickshaw -> Car      truck -> Car (goods-vehicle weight/height restrictions are NOT modelled; Truck needs dimensions we do not hold)
        bicycle -> not offered, so `unavailable` (a car or pedestrian route is never substituted)
  * Whether a given mode has road data and restrictions for a given Delhi address is something only the service can say: coverage and the quality of
    walking and scooter routes in India have to be checked against a real account before any deadline decision relies on them.

Privacy
  * A volunteer's own position is a private location. Positions in state "reported" are snapped to about 100 m (3 decimals) BEFORE they leave the
    process; verified fixed sites (hubs, shelters) go at about 1 m. Nothing is logged: not the coordinates, not the response.
  * The Routes API calculates and does not store the request; no place index, tracker or geofence collection is created or used.

Cost and limits are in docs/aws-cost-estimate.md and docs/aws-service-limitations.md. The client is only built when AWS and the location switch are both on.
"""

import math
import threading
import time
from collections import OrderedDict

from aws.config import ConfigError
from route_provider import Provider, haversine_km

MODES = {"none": ("Pedestrian", ""), "two_wheeler": ("Scooter", "Computed for a scooter: motorcycle-specific rules are not modelled."),
         "car": ("Car", ""), "van": ("Car", "Computed for a car: van-specific restrictions are not modelled."),
         "auto_rickshaw": ("Car", "Computed for a car: auto-rickshaw-specific rules are not modelled."),
         "truck": ("Car", "Computed for a car: goods-vehicle weight and height restrictions are not modelled.")}
MAX_KM = 150.0       # beyond this, in a city relief operation, the inputs are wrong; refuse rather than pay for it
MAX_CACHE = 2000
CACHE_SECONDS = 15 * 60


def _snap(point):
    digits = 5 if (point.get("state") == "verified") else 3
    return round(float(point["lat"]), digits), round(float(point["lon"]), digits)


class AmazonLocationProvider(Provider):
    name = "amazon-location"
    kind = "road"
    has_duration = True
    expensive = True

    def __init__(self, config, client=None, clock=time.time, timeout_note=""):
        if not (config.aws_enabled and config.location_allowed):
            raise ConfigError("Amazon Location routing is a paid service. It needs WARMLINK_AWS_ENABLE=yes and WARMLINK_LOCATION_ALLOW=yes, set by an approved deployment.")
        self.config, self._client, self.clock = config, client, clock
        self._cache, self._lock = OrderedDict(), threading.Lock()
        self.calls = 0
        self.cache_hits = 0

    def client(self):
        if self._client is None:
            import boto3
            self._client = boto3.client("geo-routes", region_name=self.config.region)
        return self._client

    def describe(self):
        return {**super().describe(), "modes": {k: v[0] for k, v in MODES.items()}, "live_traffic": False, "bicycle": "not offered",
                "status": "not cloud-tested", "note": "Durations are requested without a departure time, so they are not a live-traffic prediction (the service's own traffic handling has not been checked against AWS). Positions of volunteers are snapped to about 100 m before leaving the process."}

    def identity(self):
        return {**self.describe(), "region": self.config.region}

    def request(self, a, b, vehicle):
        """The CalculateRoutes request for a leg (pure; used by the tests)."""
        mode = MODES[vehicle][0]
        (alat, alon), (blat, blon) = _snap(a), _snap(b)
        return {"Origin": [alon, alat], "Destination": [blon, blat], "TravelMode": mode, "LegGeometryFormat": "Simple", "OptimizeRoutingFor": "FastestRoute"}

    @staticmethod
    def _read(response):
        """(km, minutes, geometry) from a response, or raises ValueError. Reads the documented summary and falls back to summing the legs."""
        routes = response.get("Routes") or []
        if not routes:
            raise ValueError("no route returned")
        route = routes[0]
        meters = seconds = None
        # The real output model (botocore "geo-routes" CalculateRoutes, checked in Phase 5D.1): Routes[].Summary.Distance is metres and .Duration is seconds, both
        # integers. When a route carries no summary, the legs' own overview figures are summed:
        # Legs[].VehicleLegDetails.Summary.Overview or Legs[].PedestrianLegDetails.Summary.Overview, each with Distance and Duration.
        summary = route.get("Summary") or {}
        if isinstance(summary, dict) and "Distance" in summary and "Duration" in summary:
            meters, seconds = summary["Distance"], summary["Duration"]
        else:
            legs = route.get("Legs") or []
            parts = []
            for leg in legs:
                details = leg.get("VehicleLegDetails") or leg.get("PedestrianLegDetails") or {}
                parts.append(((details.get("Summary") or {}).get("Overview")) or {})
            if legs and all(isinstance(p, dict) and "Distance" in p and "Duration" in p for p in parts):
                meters, seconds = sum(p["Distance"] for p in parts), sum(p["Duration"] for p in parts)
        if meters is None or seconds is None:
            raise ValueError("no distance and duration in the answer")
        km, minutes = float(meters) / 1000, float(seconds) / 60
        if not (math.isfinite(km) and math.isfinite(minutes) and km >= 0 and minutes >= 0):
            raise ValueError("non-finite figures")
        geometry = []
        for leg in route.get("Legs") or []:
            line = ((leg.get("Geometry") or {}).get("LineString")) or []
            geometry += [[float(p[1]), float(p[0])] for p in line if isinstance(p, (list, tuple)) and len(p) >= 2]
        return km, minutes, (geometry or None)

    def _cached(self, key):
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] > self.clock():
                self._cache.move_to_end(key)
                self.cache_hits += 1
                return hit[1]
            self._cache.pop(key, None)
        return None

    def _remember(self, key, value):
        with self._lock:
            self._cache[key] = (self.clock() + CACHE_SECONDS, value)
            while len(self._cache) > MAX_CACHE:
                self._cache.popitem(last=False)

    def route(self, a, b, vehicle):
        if not a or not b:
            return self._result(a, b, vehicle, "unavailable", detail="A position is not recorded.")
        if vehicle == "bicycle":
            return self._result(a, b, vehicle, "unavailable", detail="Amazon Location does not offer cycling routes, and a route for a different traveller is never substituted.")
        if vehicle not in MODES:
            return self._result(a, b, vehicle, "unavailable", detail="The vehicle type is not recorded.")
        if haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) > MAX_KM:
            return self._result(a, b, vehicle, "unavailable", detail="The two positions are too far apart for a city route; check the recorded positions.")
        req = self.request(a, b, vehicle)
        key = (tuple(req["Origin"]), tuple(req["Destination"]), req["TravelMode"])
        got = self._cached(key)
        if got is None:
            try:
                self.calls += 1
                got = self._read(self.client().calculate_routes(**req))
            except Exception as exc:       # throttled, denied, no route, malformed: say so and substitute nothing
                return self._result(a, b, vehicle, "unavailable", detail=f"Amazon Location gave no usable route ({type(exc).__name__}).")
            self._remember(key, got)
        km, minutes, geometry = got
        note = MODES[vehicle][1]
        return self._result(a, b, vehicle, "road", km, minutes, geometry,
                            "Computed by Amazon Location Service with no departure time given, so it is not a live-traffic prediction." + (" " + note if note else ""))


class FallbackProvider(Provider):
    """Asks `primary`; when it has no route, answers from `fallback`, whose own kind and label say what the figure is. A straight-line or simulated figure
    is never relabelled as a road route: the answer keeps the fallback's kind, and `detail` records that the primary had none."""

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback
        self.name = f"{primary.name}+{fallback.name}"
        self.kind, self.has_duration, self.expensive = primary.kind, primary.has_duration, primary.expensive

    def identity(self):
        return {"primary": self.primary.identity(), "fallback": self.fallback.identity()}

    def describe(self):
        return {**self.primary.describe(), "fallback": self.fallback.describe()}

    def prepare(self, legs):
        return self.primary.prepare(legs)

    def min_minutes(self, straight_km, vehicle):
        return self.fallback.min_minutes(straight_km, vehicle) if self.primary.min_minutes(straight_km, vehicle) is None else self.primary.min_minutes(straight_km, vehicle)

    def route(self, a, b, vehicle):
        r = self.primary.route(a, b, vehicle)
        if r["status"] == "ok":
            return r
        alt = self.fallback.route(a, b, vehicle)
        if alt["status"] == "ok":
            return {**alt, "detail": (alt.get("detail") or "") + f" The road-network provider had no route: {r.get('detail', '')}".rstrip()}
        return r


def build_provider(config, fallback, client=None):
    """The provider the Lambda deployment uses: Amazon Location when switched on, else the fallback alone. Never raises for a missing switch: a deployment
    that has not enabled paid routing simply keeps the offline estimate or straight-line figure, honestly labelled."""
    if config.aws_enabled and config.location_allowed:
        return FallbackProvider(AmazonLocationProvider(config, client), fallback)
    return fallback
