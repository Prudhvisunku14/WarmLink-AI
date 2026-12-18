"""City coverage registry for public monitoring context.

Only cities listed here are monitored. A city appears with a shelter source only
when a real, validated public adapter exists for it. Adding a city means adding
an entry here plus (optionally) a shelter adapter in feeds.py. Nothing in this
file is operational inventory and nothing here is shown as coverage unless a
source adapter is registered.
"""

CITIES = {
    "delhi": {
        "name": "Delhi",
        "region": "NCT of Delhi",
        "timezone": "Asia/Kolkata",
        # One city reference point for the forecast. It is not a shelter location.
        "weather_point": {"label": "Central Delhi", "lat": 28.66, "lon": 77.22},
        # Key into feeds.SHELTER_ADAPTERS. None means no public shelter report.
        "shelter_source": "dusib",
    },
}

DEFAULT_CITY = "delhi"


def coverage():
    """What is actually connected, per city. Used by the Data sources view."""
    return [
        {
            "id": key,
            "name": c["name"],
            "region": c["region"],
            "weather": c["weather_point"] is not None,
            "shelters": c["shelter_source"],
        }
        for key, c in CITIES.items()
    ]
