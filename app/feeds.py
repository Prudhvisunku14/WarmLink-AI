"""Public context adapters: DUSIB night-shelter occupancy and Open-Meteo forecast.

Rules that hold for every function in this module:
- Only published values are retained. NA, '-' and blanks stay None (unknown);
  a published 0 stays 0.
- Day columns and the Average column are never read as night attendance.
- Nothing here creates, changes or infers blanket stock, shelter requests,
  volunteers, routes or deliveries. The output is monitoring context only.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from math import isfinite
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from cities import CITIES, DEFAULT_CITY

IST = timezone(timedelta(hours=5, minutes=30))
USER_AGENT = "WarmLinkAI/1.0 (noncommercial winter relief coordination pilot)"
MAX_BYTES = 4_000_000
WINDOW_NIGHTS = 14  # nights requested from DUSIB: latest night plus 13 before it
MAX_SNAPSHOT_BYTES = 300_000  # stays well under the 400 KB DynamoDB item limit

DUSIB_URL = "https://delhishelterboard.in/occupancy-report/index-dt.php"
METEO_URL = "https://api.open-meteo.com/v1/forecast"

# Refresh cadence. A failed attempt is retried sooner but never in a tight loop.
SOURCES = {
    "shelter": {"ttl": timedelta(hours=6), "retry": timedelta(minutes=15)},
    "weather": {"ttl": timedelta(hours=1), "retry": timedelta(minutes=15)},
}

SHELTER_TYPES = {
    "RCC BUILDING": "RCC building",
    "PORTA CABIN": "Porta cabin",
    "SPECIAL DRIVE": "Special drive",
    "TEMPORARY BUILDING": "Temporary building",
    "TENT": "Tent",
    "SUMMER SHELTERS": "Summer shelter",
}
MISSING = ("NA", "-", "")


class SourceError(ValueError):
    """The public source responded but its content failed validation."""


# ---------------------------------------------------------------- DUSIB parser
class _Rows(HTMLParser):
    """Flatten every <tr> into a list of whitespace-normalised cell strings."""

    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        if tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        if tag == "tr" and self.row:
            self.rows.append(self.row)


def _night_value(cell):
    if cell.isdigit():
        return int(cell)
    if cell in MISSING:
        return None
    raise SourceError("Unexpected value in a night column")


def _page_generated(raw):
    """DUSIB prints 'Updated on Thu, 17 Dec, 2026 at 02:05:14 pm'.

    Observed to equal the time the page was rendered, so it is kept for the
    record but never treated as the date of the occupancy report.
    """
    m = re.search(
        r"Updated on\s+\w{3},\s*(\d{1,2} \w{3}, \d{4})\s+at\s+(\d{1,2}:\d{2}:\d{2}\s*[apAP][mM])",
        raw,
    )
    if not m:
        return None
    try:
        t = datetime.strptime(f"{m.group(1)} {m.group(2).upper()}", "%d %b, %Y %I:%M:%S %p")
    except ValueError:
        return None
    return t.replace(tzinfo=IST).isoformat(timespec="seconds")


def parse_dusib(raw, now):
    """Parse the DUSIB occupancy report into a validated, minimised snapshot."""
    table = _Rows()
    table.feed(raw)
    rows = table.rows
    try:
        h = next(k for k, r in enumerate(rows) if r[1:4] == ["NS Code", "Night Shelter", "Capacity"])
    except StopIteration:
        raise SourceError("Report header not found") from None
    head = rows[h]
    if len(head) < 7 or head[-1] != "Average":
        raise SourceError("Unexpected header layout")
    labels = head[5:-1]
    if not labels or not all(re.fullmatch(r"\d\d/\d\d/\d{4}", x) for x in labels):
        raise SourceError("Unexpected date columns")
    dates = [datetime.strptime(x, "%d/%m/%Y").date() for x in labels]
    n = len(dates)
    if dates != sorted(set(dates)):
        raise SourceError("Date columns are not in order")
    if dates[-1] > now.date():
        raise SourceError("Report contains a future date")
    if rows[h + 1][: 2 * n] != ["Day", "Night"] * n:
        raise SourceError("Day and Night columns are not aligned")
    width = 5 + 2 * n  # serial, code, name, capacity, agency, then Day/Night pairs

    shelters, seen, group, totals = [], set(), None, {}
    for row in rows[h + 2 :]:
        if len(row) == 1:
            if row[0]:
                group = SHELTER_TYPES.get(row[0].upper(), row[0][:40].capitalize())
            continue
        if len(row) >= width and row[2] in ("Occupancy Summary", "Report Received"):
            totals[row[2]] = row
            continue
        if len(row) < width or not row[1].isdigit():
            continue
        code = row[1]
        if code in seen:
            raise SourceError(f"Duplicate shelter code {code}")
        if not row[3].isdigit():
            raise SourceError(f"Capacity for shelter {code} is not a whole number")
        seen.add(code)
        shelters.append(
            {
                "code": code,
                "name": " ".join(row[2].split())[:120] or f"NS {code}",
                "type": group,
                "capacity": int(row[3]),
                # Night is the second cell of each pair. Day and Average are excluded.
                "nights": [_night_value(row[6 + 2 * j]) for j in range(n)],
            }
        )
    if len(shelters) < 10:
        raise SourceError("Too few shelter rows; the report layout may have changed")

    nights = [d.isoformat() for d in dates]
    reported = [sum(s["nights"][j] is not None for s in shelters) for j in range(n)]
    attendance = [sum(s["nights"][j] or 0 for s in shelters) for j in range(n)]
    # The latest night is the last date column that holds at least one report.
    with_data = [j for j in range(n) if reported[j]]
    if not with_data:
        raise SourceError("No night reports in the requested window")
    latest = with_data[-1]

    checks = []

    def cross_check(label, row_name, ours, what):
        row = totals.get(row_name)
        if not row:
            checks.append({"name": label, "ok": None, "detail": f"'{row_name}' row not present"})
            return
        theirs = row[6 + 2 * latest]
        ok = theirs.isdigit() and int(theirs) == ours
        checks.append(
            {
                "name": label,
                "ok": ok,
                "detail": f"{what} for {nights[latest]}: parsed {ours}, report states {theirs or 'blank'}",
            }
        )

    cross_check("Reports received match", "Report Received", reported[latest], "Night reports")
    cross_check("Attendance total matches", "Occupancy Summary", attendance[latest], "Night attendance")
    cap_row = totals.get("Occupancy Summary")
    cap_total = sum(s["capacity"] for s in shelters)
    if cap_row and cap_row[3].isdigit():
        checks.append(
            {
                "name": "Capacity total matches",
                "ok": int(cap_row[3]) == cap_total,
                "detail": f"Parsed {cap_total}, report states {cap_row[3]}",
            }
        )
    consecutive = all((b - a).days == 1 for a, b in zip(dates, dates[1:]))
    checks.append(
        {
            "name": "Consecutive nights",
            "ok": consecutive,
            "detail": f"{n} dated columns from {nights[0]} to {nights[-1]}",
        }
    )

    return {
        "source": "dusib",
        "nights": nights,
        "latest_night": nights[latest],
        "page_generated": _page_generated(raw),
        "shelters": shelters,
        "per_night": {"reported": reported, "attendance": attendance},
        "checks": checks,
    }


# ----------------------------------------------------------- Open-Meteo parser
def night_window(now):
    """19:00 to 06:00 IST. Before 07:00 the current night is the one that began yesterday."""
    base = now.astimezone(IST).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    start_day = base.date() - timedelta(days=1) if base.hour < 7 else base.date()
    start = datetime.combine(start_day, datetime.min.time()).replace(hour=19)
    return [start + timedelta(hours=i) for i in range(12)]


def _temp(x):
    x = float(x)
    if not isfinite(x) or not -60 <= x <= 60:
        raise SourceError("Temperature outside the valid range")
    return round(x, 1)


def parse_open_meteo(raw, now, point):
    obj = json.loads(raw)
    units = obj.get("hourly_units", {})
    if obj.get("utc_offset_seconds") != 19800:
        raise SourceError("Forecast timezone is not IST")
    if units.get("temperature_2m") != "°C" or units.get("apparent_temperature") != "°C":
        raise SourceError("Forecast units changed")
    hourly = obj["hourly"]
    table = {
        t: (a, b)
        for t, a, b in zip(
            hourly["time"], hourly["temperature_2m"], hourly["apparent_temperature"], strict=True
        )
    }
    hours = []
    for t in night_window(now):
        key = t.isoformat(timespec="minutes")
        if key not in table or None in table[key]:
            raise SourceError("Forecast does not cover tonight")
        temp, feels = table[key]
        hours.append({"time": key, "temperature_c": _temp(temp), "apparent_c": _temp(feels)})
    coldest = min(hours, key=lambda x: (x["apparent_c"], x["time"]))
    current = None
    cur = obj.get("current")
    if cur and obj.get("current_units", {}).get("apparent_temperature") == "°C":
        when = datetime.fromisoformat(cur["time"]).replace(tzinfo=IST)
        if abs(now - when) <= timedelta(hours=2):
            current = {
                "time": cur["time"],
                "temperature_c": _temp(cur["temperature_2m"]),
                "apparent_c": _temp(cur["apparent_temperature"]),
            }
    return {
        "source": "open-meteo",
        "point": point,
        "grid": {
            "lat": round(float(obj["latitude"]), 4),
            "lon": round(float(obj["longitude"]), 4),
            "elevation_m": obj.get("elevation"),
        },
        "current": current,
        "night": {
            "start": hours[0]["time"],
            "end": hours[-1]["time"],
            "hours": hours,
            "min_temperature_c": min(h["temperature_c"] for h in hours),
            "min_apparent_c": coldest["apparent_c"],
            "min_apparent_time": coldest["time"],
        },
    }


# ------------------------------------------------------------------- fetching
def _read(req):
    with urlopen(req, timeout=20) as res:
        raw = res.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise SourceError("Oversize response")
    return raw.decode("utf-8", errors="replace")


def dusib_window(now):
    last = now.astimezone(IST).date() - timedelta(days=1)
    return last - timedelta(days=WINDOW_NIGHTS - 1), last


def fetch_dusib(now):
    """One POST of the public report form for an explicit night window.

    The plain GET page only covers the current month, which leaves fewer than
    three earlier nights during the first days of a month. If the form request
    fails at the network level, fall back once to the default page.
    """
    first, last = dusib_window(now)
    form = urlencode(
        {
            "day_night": "both",
            "fdt": first.strftime("%d-%m-%Y"),
            "tdt": last.strftime("%d-%m-%Y"),
            "purpose": "",
            "submit": "Go",
        }
    ).encode()
    headers = {"User-Agent": USER_AGENT}
    try:
        return _read(
            Request(
                DUSIB_URL,
                data=form,
                headers={**headers, "Content-Type": "application/x-www-form-urlencoded"},
            )
        )
    except (URLError, TimeoutError, ConnectionError):
        return _read(Request(DUSIB_URL, headers=headers))


def meteo_url(point):
    query = urlencode(
        {
            "latitude": point["lat"],
            "longitude": point["lon"],
            "hourly": "temperature_2m,apparent_temperature",
            "current": "temperature_2m,apparent_temperature",
            "timezone": "Asia/Kolkata",
            "past_days": 1,
            "forecast_days": 2,
        }
    )
    return f"{METEO_URL}?{query}"


def fetch(key, now, city=DEFAULT_CITY):
    if key == "shelter":
        return fetch_dusib(now)
    point = CITIES[city]["weather_point"]
    return _read(Request(meteo_url(point), headers={"User-Agent": USER_AGENT}))


def parse(key, raw, now, city=DEFAULT_CITY):
    if key == "shelter":
        value = parse_dusib(raw, now)
    else:
        value = parse_open_meteo(raw, now, CITIES[city]["weather_point"])
    if len(json.dumps(value).encode()) > MAX_SNAPSHOT_BYTES:
        raise SourceError("Snapshot too large to store")
    return value


def city_sources(city=DEFAULT_CITY):
    keys = ["weather"]
    if CITIES[city]["shelter_source"] == "dusib":
        keys.insert(0, "shelter")
    return keys


# ------------------------------------------------------------------- refresh
def _due(item, key, now):
    if not item.get("attempt"):
        return True
    age = now - datetime.fromisoformat(item["attempt"])
    wait = SOURCES[key]["retry"] if item.get("error") else SOURCES[key]["ttl"]
    return age < timedelta(0) or age >= wait


def refresh(old, getter=fetch, now=None, city=DEFAULT_CITY):
    """Fetch each due source once. A failure keeps the prior value, labelled with the error."""
    now = now or datetime.now(IST)

    def update(key):
        previous = old.get(key, {})
        if not _due(previous, key, now):
            return key, previous
        attempt = now.isoformat(timespec="seconds")
        try:
            value = parse(key, getter(key, now), now, city)
            return key, {"attempt": attempt, "fetched": attempt, "value": value}
        except Exception as exc:  # network, HTTP, JSON or validation failure
            item = {k: v for k, v in previous.items() if k in ("fetched", "value")}
            detail = str(exc)[:160] if isinstance(exc, SourceError) else ""
            return key, {**item, "attempt": attempt, "error": type(exc).__name__, "detail": detail}

    keys = city_sources(city)
    with ThreadPoolExecutor(max_workers=len(keys)) as pool:
        return dict(pool.map(update, keys))


def next_check(key, item):
    if not item.get("attempt"):
        return None
    wait = SOURCES[key]["retry"] if item.get("error") else SOURCES[key]["ttl"]
    return (datetime.fromisoformat(item["attempt"]) + wait).isoformat(timespec="seconds")


# ------------------------------------------------------------------ freshness
def expected_latest_night(now):
    """Night a complete DUSIB report could cover by now: the night before (now - 12 h)."""
    return (now.astimezone(IST) - timedelta(hours=12)).date() - timedelta(days=1)


def freshness(key, item, now=None):
    """Classify one source as current, delayed, outdated or unavailable, with the reason."""
    now = now or datetime.now(IST)
    failed = item.get("error")
    note = f" Latest attempt failed ({failed})." if failed and "value" in item else ""
    if "value" not in item:
        if failed:
            return {"level": "unavailable", "label": "Unavailable",
                    "detail": f"Retrieval failed ({failed}). No earlier data is stored."}
        return {"level": "unavailable", "label": "Not retrieved",
                "detail": "This source has not been retrieved yet."}
    age = now - datetime.fromisoformat(item["fetched"])
    hours = age.total_seconds() / 3600
    if key == "weather":
        night_end = datetime.fromisoformat(item["value"]["night"]["end"]).replace(tzinfo=IST)
        if night_end < now:
            return {"level": "unavailable", "label": "Expired",
                    "detail": "The stored forecast covers a night that has ended." + note}
        if hours <= 2:
            level, label = "current", "Current"
        elif hours <= 6:
            level, label = "delayed", "Delayed"
        else:
            level, label = "outdated", "Outdated"
        return {"level": level, "label": label,
                "detail": f"Forecast retrieved {hours:.1f} h ago." + note}
    latest = date.fromisoformat(item["value"]["latest_night"])
    lag = (expected_latest_night(now) - latest).days
    if lag <= 0 and hours <= 7:
        level, label = "current", "Current"
    elif lag <= 1 and hours <= 13:
        level, label = "delayed", "Delayed"
    else:
        level, label = "outdated", "Outdated"
    behind = f"{lag} night{'s' if lag != 1 else ''} behind the expected report" if lag > 0 else "the expected latest night"
    return {
        "level": level,
        "label": label,
        "detail": f"Latest night {latest.isoformat()} is {behind}; retrieved {hours:.1f} h ago." + note,
    }
