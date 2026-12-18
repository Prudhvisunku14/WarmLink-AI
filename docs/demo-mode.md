# Demo Mode (Phase 5A)

WarmLink AI runs in one of two environments. They never share storage, sessions or accounts.

| | **Live Mode** (default) | **Demo Mode** (`--demo`) |
|---|---|---|
| Public data | Real DUSIB occupancy, real Open-Meteo weather | The same real sources (fetched, or the recorded fixture with `--offline`) |
| Suppliers, volunteers, requirements, pickups, deliveries, history | Only genuine records entered by authorised people | **Simulated**, fictional, labelled |
| Storage | `live-counts.sqlite`, `auth.sqlite`, `demand.sqlite` | `demo/board.sqlite`, `demo/auth.sqlite`, `demo/demand.sqlite` |
| Session cookie | `wl_session` | `wl_demo_session` |
| Banner | none | **DEMO MODE — Live public data with simulated relief operations.** (persistent, every screen, page title prefixed "DEMO ·") |
| Demonstration controls | HTTP 404, no menu entry | Duty Officers only |

Demo Mode exists so the optimiser, the map and the dashboards can be shown on a populated, realistic operation without inventing real-world impact. Simulated deliveries are never reported as real impact, and every simulated figure carries the word "simulated" or a dashed marker ring with an "S" badge.

## Starting each mode (Windows PowerShell, in the folder that contains `run.py`)

```powershell
# Live Mode (unchanged from earlier phases)
py -3.12 run.py --port 8080 --open

# Demo Mode: first start builds the simulated operations (about 6 seconds) and writes demo\credentials.txt
py -3.12 run.py --demo --port 8081 --open

# Demo Mode without any outside request (recorded DUSIB and weather, no map tiles)
py -3.12 run.py --demo --offline --map-tiles none --port 8081 --open
```

`--demo` cannot be combined with `--db`, `--auth-db`, `--demand-db`, `--ddb` or `--cloud`. Other demo options: `--demo-dir PATH` (another demonstration folder), `--reseed` (rebuild now, then start), `--offline`, `--map-tiles {osm,none}`.

## Demonstration accounts

There are no default or hard-coded passwords. Accounts are created locally with a generated, single-use-looking password:

* The first demo start creates a Duty Officer, a few Suppliers and Volunteers (active) and some pending accounts. Their emails use the reserved domain `warmlink-demo.example`. The generated passwords are printed once and saved to `demo\credentials.txt` (git-ignored, local only).
* To add one account yourself: `py -3.12 tools\seed_demo.py --add-account` (prompts for a role, name and a password typed twice, not echoed; it writes only to the demonstration store).
* Demonstration accounts exist only in `demo\auth.sqlite`. They cannot sign in to Live Mode, because Live Mode reads a different database and a different cookie name. A live account cannot sign in to the demonstration either.
* Nothing in Demo Mode sends email, SMS or any notification.

## Isolation, and how it is enforced

1. The demonstration folder carries a marker file (`.warmlink-demo`). `demo.guard_live` makes Live Mode refuse any database path inside a marked folder; `demo.guard_demo` makes Demo Mode refuse any path outside it.
2. Demonstration reset, scenarios and recalculation only receive the stores that `demo.open_environment` built, never a path argument.
3. Demonstration endpoints (`/api/demo/*`) answer 404 in Live Mode and require a signed-in Duty Officer in Demo Mode.
4. `tools/validate_demo.py` records the size and modification time of the live files (via `os.stat`, never opening them) before and after, and fails if either changed. `--inspect-live` is an opt-in read-only scan and must not be used against a running live application.
5. Live storage is never created or modified by any Phase 5A tool: tests and tools use temporary folders.

## What is real and what is simulated

See [demo-data-generation.md](demo-data-generation.md) for the full table. In short: real are DUSIB shelter names, codes, listed capacity and occupancy, and Open-Meteo weather. Everything operational is simulated, including the 14-day history and every coordinate except an officer-verified shelter position (none exist in a fresh demonstration).

## Resetting

*Demonstration Control → Reset the simulated operations* (confirmation required) rebuilds only `demo\board.sqlite` and `demo\demand.sqlite` from the deterministic seed, relative to the current time. Accounts are kept. Live data is never touched.

Related: [demo-scenarios.md](demo-scenarios.md), [geographical-intelligence.md](geographical-intelligence.md), [phase5A-report.md](phase5A-report.md).

## Approval automation in Demo Mode (Phase 5B.2)

Demo Mode also runs the approval engine against simulated records, keeps its evaluations and audit trail in a separate demonstration `approvals.sqlite`, defaults dispatch to *post unclaimed pickups* (Live defaults to *recommend*), and uses a simulated outbox for contact codes so nothing is sent. The Approval Automation screen shows a Demo Mode banner and every record it creates is labelled SIMULATED. See [automated approval engine](automated-approval-engine.md).
