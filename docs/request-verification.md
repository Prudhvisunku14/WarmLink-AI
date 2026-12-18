# Blanket requests and verification

## Submitting a request

`#request` (public, no account). Section A organisation (type, searchable DUSIB shelter or typed name, area, city), section B requirement (people, usable blankets, additional blankets requested, confirmed incoming donations, reason, delivery date and time, urgency), section C verification (designation, contact method and detail, accuracy confirmation, consent).

Server-side rules (`validate_request` in `app/demand.py`; the browser mirrors them only for convenience):

* DUSIB shelters are chosen from the stored public report by code. The official name replaces anything typed. A code not in the report is refused.
* Other organisations may be typed in. They are marked **unverified**.
* Free text may not contain phone numbers, email addresses or links (contact details have their own private field). Beneficiary names are not collected and the form tells people not to enter them.
* `requested` may not exceed ten blankets per person. One extra person is never assumed to need one blanket.
* The delivery time must be in the future and within 60 days.
* Contact detail is stored in a separate `contacts` table. The `official_channel` method stores nothing.
* A hidden honeypot, a three-second minimum fill time, per-address and daily rate limits (`LIMITS`), a 6 KB body limit and a same-origin check guard the endpoint. Errors to the public are generic.

The reply is a **reference** (`BR-XXXXXXXX`) and a private **tracking code**. The tracking code is derived from a server secret and the client's submission id, so a lost reply can be retried and receives the same code; only a SHA-256 hash is stored. The page tells the requester that the request is awaiting verification and that submission does not guarantee delivery.

An exact retry (same submission id) is idempotent. A different submission with the same shelter, quantity and delivery window inside 24 hours is treated as the same request rather than a new one; near matches are only *flagged* (see below).

## Tracking

`#track` takes the reference **and** the code. A wrong reference and a wrong code give the same 404 message, and failures are rate limited. The page shows status, requested and confirmed figures, outstanding, reserved, in-transit and delivered quantities for verified requests, and a public timeline. It never shows officer names, notes, contact details or other requests.

Public status values: Submitted, Under verification, Verified, Partially allocated, Allocated, In transit, Partially fulfilled, Fulfilled, Rejected, Closed as a duplicate, Expired. Everything after *Verified* is **derived from the board ledger** (`fulfilment()`): it cannot be set by a requester or by any public endpoint.

## Lifecycle (server enforced)

```
pending ──start──▶ under_verification ──verify──▶ verified ──expire──▶ expired
   │                    │  ▲                          │
   │                    │  └──────reconfirm───────────┘
   ├──reject──▶ rejected│
   ├──duplicate▶ duplicate
   └──expire──▶ expired
```

`TRANSITIONS` in `app/demand.py` is the only definition; terminal states (`rejected`, `duplicate`, `expired`) have no exits. Every action writes an append-only event with the officer's code and time.

| Action | Needs | Effect |
|---|---|---|
| `start` | request is pending | status `under_verification` |
| `attempt` | started; method; outcome; "I made this attempt myself" | event only. The system never claims contact happened |
| `verify` | started; method; attestation; confirmed quantity ≥ 1; validity ending in the future within 30 days; a reason when the quantity differs from the request | writes the board requirement (below), status `verified` |
| `reject` | a reason | status `rejected`; contact purge scheduled |
| `reconfirm` | a reason | back to `under_verification`; public timeline shows "Reconfirmation requested" |
| `expire` | — | status `expired`; the site no longer counts as active demand |
| `duplicate` / `separate` | other request; a reason | links the pair; originals are preserved |

Verification methods: confirmed telephone communication, authorised organisation confirmation, physical field verification, official shelter representative confirmation. The officer records which one they actually used.

Only a signed-in **Duty Officer** can call these endpoints. A supplier or volunteer gets 403, an anonymous caller 401.

## What verify writes

`_verify` issues one board command with id `dv-<ref>-<n>`:

```
{action: "request", name, quantity: <confirmed>, until: <validity>, confirmed: true, ref: <DUSIB code>, by: <officer>}
```

The command sets the site's outstanding quantity (absolute). The board's own idempotency means the same command id is applied once. If the board already holds a requirement for the site that this request did not create, the officer must tick **replace** to proceed. The request record keeps `site_key`, `baseline_received` (so earlier receipts are not attributed to this request), method, officer, time, confirmed quantity, validity and adjustment reason.

## Duplicate detection

`related()` compares open and verified requests on: same DUSIB code, same normalised organisation name, same normalised area, overlapping delivery windows, text similarity of the reason (Jaccard on words), an existing outstanding requirement for the site, and proximity (150 m) when both have verified coordinates. Matches are **flags**, shown with the reasons, never merged automatically. An officer can compare side by side, mark a request as a duplicate of another (with a reason), or keep them separate (with a reason); both decisions are kept.

## Shelter verification links

An officer creates a link for one DUSIB shelter: random 256-bit token, validity 1–336 hours (default 72), revocable. Only the token's SHA-256 hash is stored; the raw link is shown once with a **Copy link** button. The link opens `#confirm/<token>`, which shows only that shelter's name and code and the request form. A submission through it enters the same queue as `shelter_link` source, consumes the link (replay is refused; an exact lost-reply retry returns the same reference), and grants no dashboard access. Wrong tokens are rate limited. The tokens are **never logged**.

WarmLink sends nothing. The officer shares the link themselves. On a local run the link points at `127.0.0.1` and works only on that computer or network; public use needs the production deployment and HTTPS described in [location and privacy](location-and-privacy.md).

## Notifications

In-app only, from real events: new request waiting, report awaiting review, requests flagged as possible duplicates, verified urgent shortages, requests about to expire; suppliers see "N pickups posted from your stock"; volunteers "N eligible pickups available". Nothing is sent outside the app.
