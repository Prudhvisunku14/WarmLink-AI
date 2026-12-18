# Contributing to WarmLink AI

Thanks for testing and improving WarmLink AI. This is a hackathon demo (Team BOOMERS, AWS Winter Hacks 2026) being hardened by its team, so small, well-evidenced changes are best.

## Ground rules

* **Never commit** databases (`*.sqlite*`), `demo/`, `credentials.txt`, `.env`, keys, road-network downloads or screenshots of real data. `.gitignore` covers these; check `git status` before you commit.
* **Never paste** demo logins, tokens or personal data into issues, pull requests or chat.
* Do not claim more than the code proves: label simulated data as simulated and estimates as estimates. Do not present a straight line as a verified road route.
* Do not add third-party Python packages without discussing it first; the project runs on the standard library.
* Do not remove or weaken a test, scan or permission check to make something pass. Fix the cause, or open an issue.
* Never send real emails, SMS or notifications, and never query public Nominatim in bulk.

## Setup

```powershell
git clone https://github.com/Prudhvisunku14/WarmLink-AI.git
cd WarmLink-AI
.\start_demo.bat          # bash start_demo.sh on Linux/macOS
```

See [docs/quick-start.md](docs/quick-start.md).

## Workflow

1. Open an issue with the matching template (bug, UI improvement, feature request, algorithm issue).
2. Create a branch from `main`: `git switch -c fix/short-description`.
3. Make the change, with a test where behaviour changes.
4. Run the unit tests (about six minutes), and the browser check that covers your area if you changed a screen:

   ```powershell
   py -3.12 -X utf8 -B -m unittest discover -s tests -t .
   py -3.12 -X utf8 tools\browser_check.py        # one browser tool at a time
   ```

5. Open a pull request describing what changed, how you checked it, and any limitation. Keep it focused.

Tests use temporary storage and never open your own databases. Report skipped tests as skipped, not passed.

## Where things are

* Server and rules: `run.py`, `app/` (see the source map in [docs/reference-manual.md](docs/reference-manual.md)).
* Frontend: `web/` (vanilla ES modules, no build step; a strict content-security-policy forbids inline scripts).
* Algorithms: `app/geo_optimise.py`, `allocation.py`, `sensitivity.py`, `multistop.py`, `reallocation.py`; see [docs/optimisation-model.md](docs/optimisation-model.md).
* Known gaps: [docs/known-limitations.md](docs/known-limitations.md). Testing checklist: [docs/team-testing-guide.md](docs/team-testing-guide.md).

## Style

Plain, honest wording on screen (what is real, estimated or simulated). Keep functions small and comments about *why*. Match the existing code style; no formatter is enforced.
