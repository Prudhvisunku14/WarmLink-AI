# Review notes for the proposed README

**Status: DRAFT working notes for the owner's review.**

Written for: the project owner, who will decide what replaces `README.md`.

The proposed file is [README.proposed.md](README.proposed.md). The live `README.md` has **not** been changed. To adopt the proposal after review, delete the draft notice at its top, copy its content over `README.md` and commit; nothing else needs to move, because every link in it is relative to the repository root and was checked.

## What changed compared with the current README

| Area | Current README | Proposed README |
|---|---|---|
| Focus | A long technical reference (about 240 lines) with every phase's detail inline | Submission-first: problem, solution, workflow, roles, Demo vs Live, install; deep detail lives in the linked `docs/` pages |
| AWS | Two paragraphs scattered under "Future AWS architecture" and "AWS deployment is pending" | A separate section with a diagram, marked **NOT DEPLOYED**, plus a section listing the AWS open-source tools actually used and what each does **not** prove |
| Test numbers | "933 tests, 910 passed, 23 skipped" (Phase 5B.2, out of date) | Current numbers from a fresh full run (see section 10 of the proposal) |
| Licence | Not mentioned | Stated plainly (no licence chosen yet; placeholder to resolve) |
| Team | Not named beyond "Team BOOMERS" | Placeholder for the member list |
| Moved out | Algorithm benchmark tables, performance tables, screenshot grid, multi-stop / criticality / reallocation / what-if sections | Linked from `docs/` instead of repeated (all still exist) |

If you prefer to keep the long technical README, the smallest useful merge is: take sections 7, 9, 10 and 13 from the proposal and replace the old "Future AWS architecture", "Testing" and "Contributing" sections with them.

## Claims carried over without re-measuring

These come from the existing README and project reports. I checked that each is recorded in the repository, but did not re-run the measurement for this task.

* 382 DUSIB shelters (phase 1 and 2 reports; benchmark documents).
* "Roughly half of shelter-nights unreported" and "about 22 real nights" (existing README and the demand-forecast audit).
* The 26 Demo Mode scenarios (demo walkthrough document).
* The optional road-graph downloads (38 MB extract, 26 MB graph) and the 10-second first-start time.
* The OTP lifetimes (6 and 12 hours) and the 5-attempt lock: from `docs/delivery-verification.md` and the application constants; covered by tests.

## Not verified by running

* **Live Mode start-up from a clean copy.** The clean-copy check covered Demo Mode only (`start_demo.bat`). `start_live.*` was read but not run, because it prompts for a first Duty Officer password and creates live-style databases.
* **Linux and macOS.** Written from the scripts only; the project was built and tested on Windows 11. The clean-copy start-up was run on Windows only.
* **Cost figures.** Quoted from the project's own model, which marks most Mumbai prices as unverified.

## Missing information that must be resolved before publication

0. **RESOLVED (uncommitted): the three timing errors.** The earlier full run had 3 errors in `tests/test_aws_demand.py`, caused by the test module (not the application). The module is fixed and the full suite is now clean: 1,298 run, 0 failures, 0 errors, 23 skipped. The fix is **uncommitted**; the proposed README quotes the clean result, so commit the test fix before relying on it.
1. **Licence.** The repository has no `LICENSE` file, and `THIRD_PARTY_NOTICES.md` says the team has not chosen one. Without a licence, all rights are reserved and others may not legally reuse the code. Check what the Winter Hacks rules require (many hackathons require an open-source licence), then choose one and add the file. This is the team's decision, not mine.
2. **Team members.** I do not have the member names, roles or contact links. The only commit author in Git is one GitHub account. Provide the list and say whether each person agrees to being named.
3. **Hackathon rules.** I have not read the official rules page. Confirm the required deliverables, whether the project must run on AWS or only use AWS tools, and the deadline. The README wording about "AWS open-source tools" must fit what the rules ask for.
4. **Repository link and visibility.** Confirm that `https://github.com/Prudhvisunku14/WarmLink-AI` is the repository you will submit and that it will be public. Your three local commits (Phases 5C, 5D.1 and 5D.2) are not pushed, so the public repository does not yet contain the AWS work described in the proposed README.
5. **Prompt files.** `WarmLink_Claude_Prompts.md` and `prompts/` are tracked in Git, so they would be public. Scan result: no credentials, keys, tokens, email addresses, phone numbers or account numbers. They do contain the first names of two team members, a day-by-day work split between them, and the event dates; they also say the video must show AWS, name the AI tools used and stay under three minutes. The decision to publish is the owner's; nothing was removed.
6. **Demo credentials and personal data in history.** Checked: across all 5 local commits no file named like a credential, database, key, environment file or `demo/` entry has ever been committed, and the only access-key-pattern matches are intentional placeholders (`local`, `localonly`), test fakes and the repository scanner's own pattern. This covers the local history only; if the public GitHub repository holds any history I cannot see, check it too.
7. **Screenshots: two files show a one-time or access code.** All 18 images in `docs/screenshots/` were viewed (none edited or deleted): no passwords, email addresses, phone numbers, AWS identifiers, access keys or coordinates are visible. Two show a code: `5b2-1440-volunteer-handover-code.png` (a six-digit handover code, single use) and `5b2-1440-verified-organisations.png` (a full enrolment code, single use). Both come from a temporary simulated world that no longer exists, and `docs/screenshots/README.md` says so, but they look like real codes. The decision to retake or blur them is the owner's. Limit: the tall images were viewed downscaled, so very small text was not checked.
8. **RESOLVED (uncommitted): `docs/location-and-privacy.md`.** It now says Leaflet is vendored and used, describes the tile behaviour of `--map-tiles osm`, `none` and the inert `amazon-location` placeholder, explains that `--offline` is separate, and keeps the verified, candidate, approximate, simulated, reported and unavailable states.
9. **Open question for the video.** Which platform and privacy setting the rules require. The repository's own build guide says "public or unlisted YouTube video, under three minutes, show AWS in the recording and name the AI coding tools"; I could not check that against the official rules. If "show AWS" means real AWS usage, the demo-video outline's offline-only AWS scene may not satisfy it.
10. **Time.** The same build guide gives the event as 17 to 20 December 2026 with a team target of 20:00 IST on 20 December. The machine's date is 19 December 2026, so the submission window is very short.
