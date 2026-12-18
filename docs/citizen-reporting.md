# Citizen reporting

`#report` (public, no account) lets someone tell the Duty Officers about a person or group who may need blankets or shelter help.

**It is not an emergency service.** The page says so and tells people to contact the emergency services when someone is in danger. A report is an **unverified lead**: it never creates blanket demand, never changes a shelter requirement and never dispatches a volunteer or a delivery.

## What is collected

| Field | Rule |
|---|---|
| Type of location | Pavement, bus stand/metro/railway, under a bridge, market, park, outside a building, other |
| Area and a public landmark | Required free text, no contact details |
| Approximate people | 1–500 |
| Assistance seeming needed | Blankets, shelter, both, other (other goes to officer review; WarmLink only distributes blankets) |
| When seen | Within the last 7 days, not in the future |
| Notes | Optional, 300 characters, no contact details. The form asks for the situation, not the people |
| Browser location | Optional. Requested **only after the person presses the button**. If refused or unavailable the page says so and they type the area instead. Coordinates must fall within the Delhi region; they are rounded to about 1 km before storage |
| Follow-up contact | Optional. Needs a separate consent tick and a method (telephone or email). Stored in the private `contacts` table |

Not collected, and the form has no field for them: names, photographs, identity numbers, exact positions of an individual.

## What officers see

`#reports` (Citizen Reports) lists reports with age, area, assistance, people and status (new, reviewed, follow-up, dismissed). Contact details are hidden until an officer chooses **Show contact**; that action is written to the report's history. Officers cannot turn a report into demand from here. To act on the underlying need they contact the nearest shelter or organisation and, if that organisation needs blankets, ask it to submit a request (or send a shelter verification link). The report stays as the lead.

Rounded browser locations are shown to officers as text only. **Citizen reports are never plotted on the map** and never appear in any public endpoint.

## Safeguards

* Same-origin JSON POST only, 6 KB limit, honeypot, minimum fill time, per-address hourly and daily limits, idempotent retries by submission id, generic public errors.
* Retention: details of a report are removed 30 days after it is closed and at the latest 60 days after submission; only the area, location type, assistance and count remain for statistics. Contacts are removed 30 days after closure and at the latest 180 days after submission. `DemandStore.purge()` runs on server start and when the summary is read, and each removal is recorded as `details_removed`.
* Nothing is stored in the visitor's browser. The reference shown on the confirmation page is the only thing the visitor needs; there is no tracking code for reports because nothing about them is visible publicly.

## What it will never claim

* It does not say a report was received by emergency services.
* It does not say anyone is on the way.
* It does not display "reports" counts to the public.
