"""Phase 5B.1: traffic conditions. Three clearly different things, never confused with one another.

  live_traffic        Real, current traffic from an authorised provider. NOT AVAILABLE: no provider is configured and
                      no paid or external traffic API is ever called. `LiveTrafficProvider` is an inert placeholder.
  road_network        Travel times from a road network's own class speeds. No traffic at all ("free flow" for an urban
                      plan). The default whenever a road graph is loaded.
  simulated           Demonstration scenarios below: documented multipliers applied to road-class travel times, plus
                      optional road closures on specified graph segments. Always labelled SIMULATED, never "live".

The multipliers are assumptions chosen to make the demonstration behave plausibly. They are not measurements of Delhi.
"""

from dataclasses import dataclass, field

MODES = {
    "live_traffic": "Live traffic (not available)",
    "road_network": "Road network, no live traffic",
    "simulated": "Simulated traffic conditions",
}

# multiplier on the free-flow travel time of a road class, by scenario. Motorised vehicles only; people on foot and
# bicycles are not slowed by the traffic scenarios (a documented simplification).
_BASE = {"motorway": 1.0, "motorway_link": 1.0, "trunk": 1.0, "trunk_link": 1.0, "primary": 1.0, "primary_link": 1.0,
         "secondary": 1.0, "secondary_link": 1.0, "tertiary": 1.0, "tertiary_link": 1.0, "unclassified": 1.0,
         "residential": 1.0, "living_street": 1.0, "service": 1.0, "road": 1.0}


def _scale(**by_group):
    groups = {"arterial": ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link"),
              "collector": ("secondary", "secondary_link", "tertiary", "tertiary_link"),
              "local": ("unclassified", "residential", "living_street", "service", "road")}
    out = dict(_BASE)
    for g, f in by_group.items():
        for c in groups[g]:
            out[c] = f
    return out


@dataclass(frozen=True)
class Traffic:
    key: str
    label: str
    mode: str
    multipliers: dict = field(default_factory=lambda: dict(_BASE), compare=False, hash=False)
    closed: frozenset = frozenset()
    note: str = ""

    @property
    def simulated(self):
        return self.mode == "simulated"

    def factor(self, road_class):
        return self.multipliers.get(road_class, 1.0)

    def overall(self):
        """One number for providers that have no road classes (the straight-line estimate): a plain mean."""
        vals = [self.multipliers[c] for c in ("primary", "secondary", "tertiary", "residential")]
        return round(sum(vals) / len(vals), 3)

    def public(self):
        return {"key": self.key, "label": self.label, "mode": self.mode, "mode_label": MODES[self.mode], "simulated": self.simulated,
                "overall_factor": self.overall(), "closures": len(self.closed), "note": self.note}


NORMAL = Traffic("normal", "Road network, no live traffic", "road_network",
                 note="Travel times come from road-class speeds only. No traffic is applied.")
SCENARIOS = {
    "normal": Traffic("normal", "Normal conditions (simulated)", "simulated", note="No congestion applied."),
    "morning_peak": Traffic("morning_peak", "Morning peak (simulated)", "simulated",
                            _scale(arterial=1.5, collector=1.35, local=1.1),
                            note="Assumed slowdown on arterial roads 50%, collectors 35%, local streets 10%."),
    "evening_peak": Traffic("evening_peak", "Evening peak (simulated)", "simulated",
                            _scale(arterial=1.7, collector=1.45, local=1.15),
                            note="Assumed slowdown on arterial roads 70%, collectors 45%, local streets 15%."),
    "heavy_congestion": Traffic("heavy_congestion", "Heavy congestion (simulated)", "simulated",
                                _scale(arterial=2.4, collector=2.0, local=1.4),
                                note="Assumed travel times 2.4x on arterial roads, 2x on collectors, 1.4x on local streets."),
}
CLOSURE = "road_closure"  # a closure is built from graph segments at run time (see roadgraph.RoadGraph.closure)


def scenario(key):
    """The simulated scenario for `key`, or the no-traffic default for 'normal'-like unknown keys. Raises for nonsense."""
    if key in (None, "", "none", "road_network"):
        return NORMAL
    if key not in SCENARIOS:
        raise ValueError("Choose one of: " + ", ".join(SCENARIOS) + ".")
    return SCENARIOS[key]


def catalogue():
    return [{**NORMAL.public(), "key": "road_network"}] + [s.public() for s in SCENARIOS.values()] + [
        {"key": CLOSURE, "label": "Temporary road closure (simulated)", "mode": "simulated", "mode_label": MODES["simulated"], "simulated": True,
         "overall_factor": 1.0, "closures": None,
         "note": "Closes real road segments on a graph and re-routes. Needs a loaded road network; with straight-line estimates no alternative path is claimed."}]


class LiveTrafficProvider:
    """Integration point for an authorised live-traffic source. Deliberately inert: no network call, no key read."""
    name = "live-traffic"
    available = False
    reason = "No authorised live-traffic provider is configured. Paid traffic APIs are not enabled."

    def describe(self):
        return {"name": self.name, "available": False, "mode": "live_traffic", "mode_label": MODES["live_traffic"], "reason": self.reason}
