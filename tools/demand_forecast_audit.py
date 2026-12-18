"""Audit whether shelter occupancy can be forecast and validated with the data WarmLink really has.

Reads only the recorded public DUSIB pages in tests/fixtures (real attendance, real listed capacity). No network access, no simulated
records, nothing written. Run:  py -3.12 -X utf8 -B tools/demand_forecast_audit.py [--json]

What it does
  1. Audits the data: nights, shelters, missing values, shelters over their listed capacity.
  2. Scores three baselines (previous night, 7-night median, seasonal naive) with a rolling-origin, one-night-ahead evaluation. MAE, RMSE, WAPE.
  3. Says, from the data itself, whether a learned or weather-aware model could be validated yet.
"""

import argparse
import gzip
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import feeds  # noqa: E402
import forecast_baselines as fb  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
PAGES = ("dusib_2026-12-17_nov25-dec02.html.gz", "dusib_2026-12-17_window.html.gz")   # oldest first; contiguous nights
WEATHER = FIXTURES / "open_meteo_2026-12-17T1400.json"
NOW = datetime(2026, 12, 17, 14, 10, tzinfo=feeds.IST)   # the moment those pages were recorded


def load_pages():
    """{code: [attendance per night]}, {code: capacity}, [night dates], for the recorded pages joined end to end."""
    series, capacity, dates = {}, {}, []
    for name in PAGES:
        raw = gzip.open(FIXTURES / name, "rt", encoding="utf8").read()
        rep = feeds.parse_dusib(raw, NOW)
        nights = rep["nights"]
        if dates and nights[0] <= dates[-1]:
            raise SystemExit(f"{name} overlaps the nights already loaded")
        dates += nights
        for row in rep["shelters"]:
            series.setdefault(row["code"], [None] * (len(dates) - len(nights))).extend(row["nights"])
            capacity[row["code"]] = row.get("capacity")
        for code, vals in series.items():   # a shelter missing from this page has no values for these nights
            if len(vals) < len(dates):
                vals.extend([None] * (len(dates) - len(vals)))
    return series, capacity, dates


def data_audit(series, capacity, dates):
    total = sum(len(v) for v in series.values())
    missing = sum(1 for v in series.values() for x in v if x is None)
    over = sum(1 for c, v in series.items() for x in v if x is not None and capacity.get(c) and x > capacity[c])
    never = sum(1 for v in series.values() if all(x is None for x in v))
    return {"shelters": len(series), "nights": len(dates), "first_night": dates[0], "last_night": dates[-1], "values": total, "missing": missing,
            "missing_share": round(missing / total, 4), "never_reported": never, "shelter_nights_over_capacity": over}


def weather_nights_recorded():
    """Nights of weather the repository holds that are already OVER at the time the pages were recorded (19:00 to 06:00 fully in the past).
    The fixture is one request: yesterday, today and tomorrow by the hour. Hours after the recording time are a forecast, not an observation."""
    obj = json.loads(WEATHER.read_text(encoding="utf8"))
    stamps = {datetime.fromisoformat(t).replace(tzinfo=feeds.IST) for t in obj["hourly"]["time"]}
    nights = 0
    for day in sorted({t.date() for t in stamps}):
        hours = feeds.night_window(datetime.combine(day, datetime.min.time()).replace(hour=20, tzinfo=feeds.IST))
        hours = [h.replace(tzinfo=feeds.IST) for h in hours]
        if all(h in stamps for h in hours) and hours[-1] < NOW:
            nights += 1
    return nights


def run():
    series, capacity, dates = load_pages()
    latest14 = {c: v[-14:] for c, v in series.items()}
    return {"data": data_audit(series, capacity, dates),
            "all_recorded_nights": fb.audit(series, capacity, "real", weather_nights_recorded()),
            "latest_14_nights_only": fb.audit(latest14, capacity, "real", weather_nights_recorded())}


def show(rep):
    d = rep["data"]
    print(f"Real DUSIB attendance: {d['shelters']} shelters, {d['nights']} nights ({d['first_night']} to {d['last_night']}), {d['missing_share']:.1%} of values not reported, "
          f"{d['never_reported']} shelters never reported, {d['shelter_nights_over_capacity']} shelter-nights above listed capacity.")
    for key, label in (("all_recorded_nights", "All recorded nights"), ("latest_14_nights_only", "Latest 14 nights only (what a live installation keeps)")):
        a = rep[key]
        print(f"\n{label}: {a['pairs_scored']} (shelter, night) pairs scored, one night ahead, rolling origin.")
        print(f"  {'method':<10}{'n':>7}{'MAE':>9}{'RMSE':>9}{'WAPE':>9}{'bias':>9}   over-capacity: hit / false alarm / missed (of actual)")
        for m, v in a["methods"].items():
            o = a["overcrowding"][m]
            print(f"  {m:<10}{v['n']:>7}{v['mae']:>9}{v['rmse']:>9}{v['wape']:>9}{v['bias']:>9}   {o['hit']} / {o['false_alarm']} / {o['missed']} (of {o['actual_over_capacity']})")
        print(f"  best by MAE: {a['best_by_mae']}")
        ml = a["ml"]
        print(f"  learned or weather-aware model testable: {'yes' if ml['ready'] else 'NO'}")
        for r in ml["reasons"]:
            print(f"    - {r}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    args = ap.parse_args()
    rep = run()
    print(json.dumps(rep, indent=2) if args.json else "", end="" if not args.json else "\n")
    if not args.json:
        show(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
