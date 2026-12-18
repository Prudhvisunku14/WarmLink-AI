# Public data pipeline

From public source to screen, with every rule that decides what a coordinator sees. All times are IST.

```mermaid
flowchart TD
    T["Refresh loop: every 5 min<br/>(or EventBridge in AWS)"] --> D{"Source due?<br/>weather 1 h · shelter 6 h<br/>after a failure 15 min"}
    D -- no --> S["Keep stored record"]
    D -- yes --> F["Fetch (20 s timeout, 4 MB cap)"]
    F --> P["Parse and validate"]
    P -- ok --> W["Store record: attempt, fetched, value"]
    P -- error --> E["Store record: attempt, error, detail<br/>+ last good value if any"]
    W --> V["public_view(): freshness + analysis"]
    E --> V
    V --> UI["/api/public → dashboard"]
```

## 1. DUSIB night shelter report

**Request.** One POST of the page's own public form (`fdt`, `tdt` in dd-mm-yyyy), covering the 14 nights that end yesterday. The plain GET page covers only the current month, which on the 1st–3rd of a month leaves fewer than three earlier nights. If the POST fails at the network level, the adapter falls back once to the default GET page. Both responses go through the same validation.

**Validation** (`feeds.parse_dusib`). The whole report is rejected (`SourceError`) if any of these fails:

| Check | Why |
|---|---|
| A header row with `NS Code`, `Night Shelter`, `Capacity`, dated columns, and `Average` last | Detects a layout change |
| Every date column is `dd/mm/yyyy`, in strictly increasing order, none in the future | No misread or invented dates |
| The sub-header is exactly `Day, Night` repeated once per date | Night values are taken from the second cell of each pair only |
| Each night cell is a whole number, `NA`, `-` or blank | Anything else is ambiguous and stops the parse |
| Capacity is a whole number; NS codes are unique | No duplicates or text capacities |
| At least 10 shelter rows; at least one night with reports | Detects an empty or broken page |
| Snapshot under 300 KB | Fits a DynamoDB item |

**Cross-checks** against the report's own totals rows. These are recorded and shown on the Data sources view; they do not block the data.

| Check | Result on 17 Dec 2026 |
|---|---|
| Parsed count of night reports = "Report Received" (latest night) | 240 = 240 ✓ |
| Parsed sum of night attendance = "Occupancy Summary" (latest night) | 5,831 = 5,831 ✓ |
| Parsed sum of capacities = "Occupancy Summary" capacity | 20,940 = 20,940 ✓ |
| Date columns are consecutive | 3–16 Dec ✓ |

**Stored fields.** Per shelter: code, name (max 120 characters), type (from the group rows: RCC building, Porta cabin, Tent and so on), listed capacity, and 14 night values (integer or `null`). Per report: night dates, latest night, per-night report counts and attendance sums, check results, and the page's "Updated on" stamp. That stamp is kept for the record only: on 17 December 2026 it matched the time of retrieval, so it shows when the page was rendered, not when the report was compiled. Agency names, Day columns and Average columns are not stored.

**Latest night** is the newest date column that contains at least one night report. If DUSIB lists yesterday's column before any shelter has reported, the previous night is used.

## 2. Open-Meteo forecast

**Request.** `latitude=28.66&longitude=77.22`, hourly `temperature_2m` and `apparent_temperature`, `current` for the same two variables, `timezone=Asia/Kolkata`, `past_days=1`, `forecast_days=2`.

**Validation** (`feeds.parse_open_meteo`): UTC offset must be 19,800 s (IST); both units must be °C; all 12 hours of the night window must be present and finite, between −60 and 60 °C. The `current` block is used only if it is within two hours of now.

**Night window.** 19:00 to 06:00. Before 07:00 it is the night that began yesterday evening; from 07:00 it is tonight. Stored values: the 12 hourly pairs, the lowest air temperature, and the lowest apparent temperature with its hour, plus the grid cell Open-Meteo actually used (28.6467, 77.1722, 227 m on 17 Dec 2026).

The forecast is shown as context only. It is not used to rank shelters, and no cold-wave alert is inferred from it.

## 3. Refresh and failure handling

`feeds.refresh()` fetches each source that is due, in parallel, once.

| Situation | Stored record | Screen |
|---|---|---|
| Success | `attempt`, `fetched`, `value` | Values, retrieval time, report date |
| Failure, earlier value exists | `attempt`, `error`, `detail`, plus the earlier `fetched` and `value` | Earlier values with their age, and "Latest attempt failed (Error)" |
| Failure, nothing stored | `attempt`, `error`, `detail` | "Unavailable", the error, and the next automatic check. No numbers |
| Never attempted | nothing | "Not retrieved" |

A stored record is replaced only by one from a newer attempt, enforced by the SQLite `ON CONFLICT … WHERE` clause and the DynamoDB condition expression. Refreshing never reads or writes the operational board.

## 4. Freshness

| Source | Current | Delayed | Outdated | Unavailable |
|---|---|---|---|---|
| Shelter report | Latest night = expected night and retrieved ≤ 7 h ago | One night behind, or retrieved ≤ 13 h ago | Otherwise | No stored report |
| Forecast | Retrieved ≤ 2 h ago | ≤ 6 h | > 6 h | No stored forecast, or its night has ended |

*Expected night* = the calendar day of (now − 12 h), minus one day. At 14:00 on 17 December this gives 16 December; at 01:00 on 18 December it is still 16 December, because the night of the 17th is in progress. An outdated shelter report is still shown, with a banner naming its night, so that coordinators can see what is known. An expired forecast is hidden.

## 5. Follow-up analysis

`monitoring.analyse(snapshot)`. Each threshold is in `RULES` and is returned with the payload, so the interface prints the exact rules in use.

For each shelter, relative to the report's latest night *D*:

1. **Baseline.** The night values for the seven calendar nights *D−7 … D−1* that are present and numeric (including 0). If fewer than three exist, no median and no change is calculated ("Not enough history").
2. **Change** = attendance on *D* − median(baseline).
3. **Signals**, each with a plain-language sentence that quotes the numbers and dates:

| Signal | Rule | Tier |
|---|---|---|
| Over capacity | attendance > listed capacity | Contact first |
| Sharp rise | change ≥ max(5, ⌈20% × median⌉) | Contact first |
| Rise | change ≥ max(2, ⌈5% × median⌉) | Follow up |
| Near capacity | attendance ≥ 90% of capacity | Follow up |
| Missing latest report | *D* is NA but reported earlier in the 14-night window (listed separately) | Confirm missing report, if the last report is within *D−7 … D−1*; otherwise none |
| Not reported in window | no value in all 14 nights | none (counted, filterable) |
| Fall, steady, not enough history, capacity listed as 0 | informational | none |

4. **Ranking** (follow-up list = tiers 1 and 2): tier, then more signals in that tier, then the larger number of additional people (above capacity or above the median), then larger attendance, then NS code. Missing reports are ordered by most recent report, then larger last-known attendance.

**Reference check** (from the build guide, recomputed from the stored report): NS 002 Katra Maula Bux, Roshanara Road reported 37 on 16 Dec 2026; the median of 9–15 Dec (37, 35, 35, 35, 35, 36, 39) is 35; the change is +2 and meets the rise threshold max(2, ⌈1.75⌉) = 2. Reason shown: *"Attendance rose by 2 (+6%) compared with the prior seven-night median of 35 (7 valid nights, 9 Dec–15 Dec)."* This value lives only in the test fixture and tests, never in application code.

**What the analysis never does.** It produces no blanket quantity, shortage, deficit or demand figure. Every recommendation ends with: *"Confirm current needs with the shelter. Attendance is not a blanket count."* A test asserts this.

## 6. Payload to the screen

`GET /api/public` returns:

```text
now, city, coverage[]
sources.shelter / sources.weather:
    name, publisher, url, licence, cadence, retained,
    attempt, fetched, error, detail, next_check, freshness{level,label,detail},
    (shelter) latest_night, window, page_generated, checks[], records
    (weather) point, grid, night
shelters: latest_night, nights[], rows[], follow_up[codes], missing[codes], counts{}, rules{}, tiers{}, action
per_night: reported[], attendance[]
weather: point, grid, current, night{start, end, hours[], min_temperature_c, min_apparent_c, min_apparent_time}
```

The response measured 224 KB with the 17 December report. The browser polls it every 60 seconds; the server only reads stored records, so polling never contacts DUSIB or Open-Meteo.

## 7. Acceptance checks

| Check | How |
|---|---|
| Both live sources parse and validate | `py -3.12 run.py --check-sources` |
| Adapter rules against real snapshots | `tests/test_public.py` · `DusibAdapter`, `Weather` |
| Follow-up rules, reference case | `FollowUpRules` |
| Freshness levels | `Freshness` |
| Public refresh never creates or changes operational records | `Isolation` (board equals the empty initial board after refresh, after failure, and via the Lambda public event) |
| HTTP endpoints, CSP, Host and Origin protection | `HttpSmoke` |
| Live endpoints (opt-in) | `WARMLINK_LIVE=1`, `tests/test_sources_live.py` |

To refresh fixtures from a new download: `py -3.12 tests\fixtures\minimise_dusib.py SAVED_PAGE.html tests\fixtures\dusib_YYYY-MM-DD.html.gz`.
