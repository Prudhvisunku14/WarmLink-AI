"""Shelter occupancy baselines and a leakage-free rolling-origin evaluation (Phase 5B.1, audit only).

Nothing here is shown to a user. It exists to answer one question honestly: with the data WarmLink really has, can a forecast be validated well
enough to put in front of a Duty Officer? The answer is produced by `tools/demand_forecast_audit.py` and written up in docs/predictive-demand.md.

Rules this module enforces:

  * A forecast for night t is computed from a COPY of the values before t. A later value cannot reach it, and a test proves that changing the
    future leaves every forecast unchanged.
  * Every method is scored on the same (shelter, night) pairs, so a method that abstains more often cannot look better by being asked less.
  * Only real, recorded public data is accepted. `audit()` refuses a series whose provenance is not "real", so a simulated history can never be
    scored, and the result presented, as if it were real.
  * Metrics: MAE, RMSE and WAPE (sum of absolute errors over the sum of actual values), the three the specification asks for.
"""

from math import sqrt
from statistics import median

FIRST_TARGET = 7          # seasonal-naive needs a full week of history before the first night it can be scored on
MIN_NIGHTS_FOR_MEDIAN = 4  # of the last seven nights, at least this many must be reported
MIN_WEATHER_NIGHTS = 30    # a conservative gate (about four weeks of independent nights) before a weather-aware model is even attempted


def previous(history):
    """The last reported attendance."""
    for x in reversed(history):
        if x is not None:
            return float(x)
    return None


def median7(history):
    """The median of the last seven nights, if at least four of them were reported."""
    vals = [x for x in history[-7:] if x is not None]
    return float(median(vals)) if len(vals) >= MIN_NIGHTS_FOR_MEDIAN else None


def seasonal7(history):
    """The same weekday one week earlier (seasonal naive with a period of seven nights)."""
    if len(history) >= 7 and history[-7] is not None:
        return float(history[-7])
    return None


FORECASTERS = {"previous": previous, "median7": median7, "seasonal7": seasonal7}


def rolling_origin(series, forecasters=None, first=FIRST_TARGET):
    """One-night-ahead forecasts for every night from `first` on. `series` maps a shelter code to its attendance per night, oldest first,
    with None for a night that was not reported. Returns one row per (shelter, night) that was reported AND forecast by every method."""
    forecasters = forecasters or FORECASTERS
    rows = []
    for code in sorted(series):
        values = list(series[code])
        for t in range(first, len(values)):
            actual = values[t]
            if actual is None:
                continue
            history = list(values[:t])          # a copy: nothing at or after t is visible to a forecaster
            preds = {name: fn(history) for name, fn in forecasters.items()}
            if any(p is None for p in preds.values()):
                continue
            rows.append({"shelter": code, "night": t, "actual": float(actual), "forecast": preds})
    return rows


def coverage(series, forecasters=None, first=FIRST_TARGET):
    """For each method, how many reportable (shelter, night) pairs it can forecast on its own, against how many exist."""
    forecasters = forecasters or FORECASTERS
    total = 0
    can = {name: 0 for name in forecasters}
    for code in series:
        values = list(series[code])
        for t in range(first, len(values)):
            if values[t] is None:
                continue
            total += 1
            for name, fn in forecasters.items():
                if fn(list(values[:t])) is not None:
                    can[name] += 1
    return {"pairs": total, "by_method": can}


def metrics(rows, method):
    """MAE, RMSE, WAPE and bias for one method over `rows`. WAPE is None when every actual value is zero."""
    errs = [r["forecast"][method] - r["actual"] for r in rows]
    n = len(errs)
    if not n:
        return {"n": 0, "mae": None, "rmse": None, "wape": None, "bias": None}
    total = sum(r["actual"] for r in rows)
    return {"n": n, "mae": round(sum(abs(e) for e in errs) / n, 3), "rmse": round(sqrt(sum(e * e for e in errs) / n), 3),
            "wape": round(sum(abs(e) for e in errs) / total, 4) if total else None, "bias": round(sum(errs) / n, 3)}


def overcrowding(rows, capacity, method):
    """Occupancy risk as a yes/no: was the shelter over its listed capacity, and did the method say it would be?"""
    tp = fp = fn = tn = 0
    for r in rows:
        cap = capacity.get(r["shelter"])
        if not cap:
            continue
        actual, said = r["actual"] > cap, r["forecast"][method] > cap
        tp += actual and said
        fp += (not actual) and said
        fn += actual and (not said)
        tn += (not actual) and (not said)
    return {"actual_over_capacity": tp + fn, "hit": tp, "false_alarm": fp, "missed": fn, "correct_negative": tn}


def ml_readiness(series, weather_nights, min_train_targets=4):
    """Is a learned model, or a weather-aware one, even testable on this data? Computed, not asserted.

    A model that learns from the previous week needs a target night to follow a full week of history, so a 14-night window gives 7 usable target
    nights. A rolling-origin test needs a training stretch before each test night. A weather effect needs weather for the nights it is learned
    from: if only today's forecast is recorded there is nothing to learn from."""
    n = max((len(v) for v in series.values()), default=0)
    usable = max(0, n - FIRST_TARGET)
    folds = max(0, usable - min_train_targets)
    reasons = []
    if folds < 3:
        reasons.append(f"only {folds} rolling-origin test night(s) would remain after {min_train_targets} training nights ({n} nights recorded, the first {FIRST_TARGET} are needed as history)")
    if weather_nights < MIN_WEATHER_NIGHTS:
        reasons.append(f"{weather_nights} night(s) of weather are recorded; at least {MIN_WEATHER_NIGHTS} independent nights are needed before a weather effect can be separated from the weekday and the trend")
    return {"nights": n, "usable_targets": usable, "test_nights_after_training": folds, "weather_nights": weather_nights, "ready": not reasons, "reasons": reasons}


def audit(series, capacity, provenance, weather_nights=0):
    """The full audit of one real series. Refuses anything that is not recorded real data."""
    if provenance != "real":
        raise ValueError("A forecast audit scores recorded real data only. Simulated records are never scored or presented as if they were real.")
    rows = rolling_origin(series)
    out = {"provenance": provenance, "shelters": len(series), "pairs_scored": len(rows), "coverage": coverage(series), "methods": {}, "overcrowding": {},
           "ml": ml_readiness(series, weather_nights)}
    for name in FORECASTERS:
        out["methods"][name] = metrics(rows, name)
        out["overcrowding"][name] = overcrowding(rows, capacity, name)
    scored = [(m, v["mae"]) for m, v in out["methods"].items() if v["mae"] is not None]
    out["best_by_mae"] = min(scored, key=lambda x: (x[1], x[0]))[0] if scored else None
    return out
