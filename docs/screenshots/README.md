# Screenshots

A small curated set. **All of them are Demo Mode: every supplier, volunteer, pickup, delivery, position and travel time is simulated.** The Demo Mode banner is visible in each application screen. Real: the DUSIB shelter names and codes, and the OpenStreetMap road geometry (c) OpenStreetMap contributors, ODbL. Durations are estimated, not live traffic.

`benchmark-tables.png` is the output of `tools/benchmark_5b1.py` rendered as a web page; it is not an application screen.

Regenerate the full set on your own machine with `py -3.12 -X utf8 tools/capture_v6.py` (writes to `UI_Audit_V6_Screenshots/`, which Git ignores).

## Phase 5B.2

The `5b2-*.png` images are the Approval Automation screen and the one-time-code screens, captured by `tools/browser_phase5b2.py` in Demo Mode. Every record in them is simulated and was created in a temporary demonstration world. The codes shown are single-use demonstration codes that no longer exist.
