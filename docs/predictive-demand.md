# Predictive demand: audit and decision (Phase 5B.1)

**Decision: no forecast panel is added, and no learned model is shipped.** The existing rule-based demand intelligence stays as it is. A forecast panel appears only when it can be validated, and this audit shows what is missing. This page records the evidence, so the decision can be revisited when the missing data exists.

## The question

> Can shelter occupancy or overcrowding risk be forecast, and validated honestly, with the data WarmLink really has?

Scope was limited as asked: **occupancy and overcrowding risk only**. Not individual people, and not blanket quantities (which depend on stock and decisions, not on the weather alone).

## The data that exists

| Source | What it holds | Real or simulated |
|---|---|---|
| DUSIB night reports (two recorded pages in `tests/fixtures/`) | Attendance per shelter per night for **382 shelters**, **22 nights** (25 Nov – 16 Dec 2026), plus each shelter's listed capacity | **Real** |
| Open-Meteo | One recorded request: yesterday, today and tomorrow by the hour for one point | **Real**, but only **1** night of it is already over |
| The demonstration's 14-day history | Simulated suppliers, stock, requirements | **Simulated.** Never scored, never presented as real. `audit()` refuses it by construction |

A live installation keeps the **latest 14 nights** only. The 22-night figure exists because two recorded pages were joined for this audit.

Data quality, measured (`tools/demand_forecast_audit.py`): **48.1 % of shelter-nights are not reported**; **96 of 382 shelters never reported** in the window; 121 shelter-nights were above listed capacity.

## How it was evaluated

* **One night ahead, rolling origin.** For every shelter and every night from the 8th on, the forecast uses only the nights before it (a copy of the history, so nothing later is visible). A test proves that replacing the target night and everything after it leaves every forecast unchanged.
* **Three baselines**, the ones the specification asks for: *previous night*, *7-night median* (needs ≥ 4 reported nights of the last 7), *seasonal naive* (same night one week earlier).
* **Same pairs for every method.** A method that abstains more often cannot look better by being asked less.
* **Metrics:** MAE, RMSE, WAPE (sum of absolute errors ÷ sum of actual attendance), bias; plus whether a shelter over its listed capacity was foreseen (hit / false alarm / missed).
* **Leakage guard:** no later value reaches a forecast; no test or training mixes simulated records into real ones.

## Results (measured by the tool, on the recorded real pages)

All 22 recorded nights, 2,616 shelter-nights scored:

| Method | MAE | RMSE | WAPE | Over-capacity foreseen (hit / false alarm / missed, of 48) |
|---|---:|---:|---:|---|
| Previous night | 1.214 | 6.368 | 4.6 % | 40 / 6 / 8 |
| **7-night median** | **0.981** | 2.346 | **3.7 %** | 35 / 9 / 13 |
| Seasonal naive (7 nights) | 1.558 | 6.725 | 5.9 % | 30 / 12 / 18 |

Latest 14 nights only (what a live installation keeps), 1,168 shelter-nights scored:

| Method | MAE | RMSE | WAPE | Over-capacity foreseen (hit / false alarm / missed, of 26) |
|---|---:|---:|---:|---|
| Previous night | 1.045 | 2.118 | 4.1 % | 20 / 3 / 6 |
| **7-night median** | **0.941** | 2.246 | **3.7 %** | 17 / 2 / 9 |
| Seasonal naive (7 nights) | 1.288 | 3.053 | 5.0 % | 14 / 3 / 12 |

Reading it plainly:

* Shelter attendance is **very stable night to night**. A baseline is already off by about 4 % of attendance.
* The 7-night median has the lowest MAE; the previous night catches more of the over-capacity nights. Neither is better on everything. No method is "the" forecast.
* The system **already uses this information**: the data pipeline compares the latest night with the median of the prior seven nights ([data-pipeline.md](data-pipeline.md)), which is exactly the method this audit found to have the lowest MAE. The existing rule is the best of the three baselines tested; a panel that repeated it would add a number, not an insight.

## Why no learned or weather-aware model

The audit computes whether a model could even be tested (`forecast_baselines.ml_readiness`), rather than asserting it:

| Requirement | Have | Need |
|---|---:|---:|
| Nights of **observed** weather to learn a weather effect | **1** | ≥ 30 independent nights, so the effect can be separated from the weekday and the trend (a conservative gate set for this audit, not a statistical law) |
| Rolling-origin test nights after a training stretch (14-night window) | 3 | ≥ 3 and a model that beats the baselines |

Only one night of weather is on record. A weather effect cannot be learned from one night, and a model trained on the 14 city-wide weather values of a two-week window would confuse the weather with the weekday and the trend. A model built on the occupancy history alone would have to beat a baseline that is already within about 4 %, on data where nearly half the values are missing. **It is not justified, so it was not built.** Nothing was trained on simulated data.

## What would change the decision

1. **Weather history:** at least about a month of observed nights (Open-Meteo offers a historical archive; fetching it is a separate, reviewed step because it is a network call, and it was not made here).
2. **A longer attendance history than the 14 nights the live system keeps**, ideally through a colder stretch, so a cold-night effect exists to be learned.
3. **Fewer missing reports.** Almost half of the values are blank; a model learns the reporting pattern as much as the demand.
4. A model that beats the 7-night median and the previous night **on rolling-origin MAE and WAPE and on the over-capacity hit rate**, across folds, not in one lucky week.

Until then: the rules stay, ML validation is **pending**, and the product shows no forecast it cannot stand behind.

## Reproduce

```powershell
py -3.12 -X utf8 -B tools\demand_forecast_audit.py          # the tables above
py -3.12 -X utf8 -B tools\demand_forecast_audit.py --json   # everything, machine-readable
py -3.12 -X utf8 -B -m unittest tests.test_forecast_audit   # 19 tests
```

No network access, no simulated records, nothing is written. The tests recompute the audit's counts and the previous-night error with a separate plain loop, check the metrics by hand on small series, prove the no-leakage guarantee, and check that a simulated series is refused.

Files: `app/forecast_baselines.py` (baselines, rolling origin, metrics, readiness gate), `tools/demand_forecast_audit.py`, `tests/test_forecast_audit.py`.
