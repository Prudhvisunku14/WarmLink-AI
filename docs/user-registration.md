# User registration (Phase 5.5A)

WarmLink has three roles. Nobody can register as anything else, and nobody is created by default: a fresh install has **no accounts at all**, so the first thing to do is create the first Duty Officer.

All commands below use port 8080 (port 8765 belongs to another application on the development machine).

## 1. First Duty Officer (command line, once)

```
py -3.12 manage.py create-officer
```

The command asks for a name, an officer code (recorded on every change that officer makes), an email address and a password. The password is read with `getpass`, so it is not echoed and never appears on the command line or in shell history; it must be at least 10 characters, not on the common-password list, and typed twice. The account is stored in `auth.sqlite` with a scrypt hash. There are no default credentials and no administrator password in the source or in any file.

Other commands:

```
py -3.12 manage.py list-accounts        # role, status, masked email; no hashes
py -3.12 manage.py reset-password       # interactive; ends every session for that account
```

Add `--auth-db <path>` to any of them to use a different auth database file. `list-accounts` shows masked emails and never any hash.

## 2. Start the server

```
py -3.12 run.py --port 8080 --open
```

The auth database is `auth.sqlite` next to `run.py` unless `--auth-db` says otherwise. When serving over HTTPS (for example behind a reverse proxy) add `--secure-cookies`. See `docs/authentication.md`.

## 3. Duty Officer

| Step | Who | What |
|---|---|---|
| 1 | Operator | Run `manage.py create-officer` as above. |
| 2 | Officer | Open `http://localhost:8080`, choose **Duty Officer**, **Log in**. |
| 3 | Officer | To add a colleague: **Approval Requests → Invite a Duty Officer**. The page shows a single-use link containing a random token. The link is valid for 72 hours, and only a hash of the token is stored. |
| 4 | Colleague | Open the link. It opens the Duty Officer registration form with the invitation code already filled in. Enter name, officer code (recorded on every change they make), email and password. The invitation is consumed by a successful registration and cannot be reused. |

Without a valid invitation the officer form is not offered and the server refuses `role: duty_officer` (403).

## 4. Supplier

1. On the landing page choose **Supplier → Register**.
2. Enter **organisation name**, **organisation type** (NGO, company, community group, religious body, school or college, individual, other), **organisation code** (a short code the organisation chooses, 2 to 50 letters, numbers or `. _ ( ) - /`), **collection area** (a locality), **email** and **password**. A contact name, phone number or email-like text in the name, code or area fields is refused.
3. Submit. The account is created with status **pending approval**. The page explains that a Duty Officer must approve it. Logging in at this point shows the pending message after the password has been checked, but no dashboard.
4. A Duty Officer opens **Approval Requests** (or **Supplier Management**), reviews the organisation, and chooses **Approve** or **Reject**. The decision is recorded in the audit trail. A rejected or suspended account cannot sign in, and a live session is ended the next time the browser calls the server.
5. After approval the supplier logs in and sees only the Supplier dashboard. The new account has **no records**: no inventory, pickups or history are attached to it. Stock appears only when the supplier records a count under **Add Blanket Stock**, which the server stamps with the supplier's own organisation.
6. If a collection point with the same name was already recorded by the team before this account existed, the server refuses to hand it over automatically. A Duty Officer must link it explicitly in **Approval Requests → Existing records without an owner**.

## 5. Volunteer

1. On the landing page choose **Volunteer → Register**.
2. Enter a **display name or code** (the label shown on assignments and used on the board; never a phone number or email), **service area**, **vehicle type** (none, bicycle, two-wheeler, car, van, truck), **carrying capacity** in blankets, **usual availability** (weekday daytime, weekday evening, night, weekends, flexible), **email** and **password**.
3. Submit. A volunteer account is **active at once**, with no officer approval, but it can see only eligible pickups and its own deliveries.
4. The volunteer opens **My Availability** and posts a window using the existing availability command (a volunteer who has not done this sees only a "register your availability" notice); **Available Pickups** then shows pickups that fit their capacity and window, with the collection point's name and exact place hidden until the volunteer claims one.
5. If the chosen name or code already appears in operational records (a volunteer, route or delivery with that label), registration is refused with `unlinked` ("choose a different code, or ask a Duty Officer to link the existing record"). The volunteer should pick a different code. A successful registration claims the code for the account immediately, so a second account cannot take it. Records with no owner are listed to Duty Officers under **Approval Requests → Existing records without an owner**; a Duty Officer can link one only to an active account with the identical code.

## 6. Everyone

* **Log out** is in the profile menu. It ends the server session, clears the cookie and wipes everything held in the browser.
* **Password**: Settings (officer) or Profile (supplier, volunteer) → change password. The old password is required, and every other session of the account ends.
* **Lost password**: there is no email-based reset in this phase (see `docs/phase5.5A-report.md#security-limitations`). A Duty Officer can suspend and reactivate an account; the operator can run `manage.py reset-password` for any account.
* Sessions expire after 30 minutes idle or 12 hours in total, and five wrong passwords for one email within 15 minutes lock that email for the rest of the window.

## What is not collected

No phone numbers, home addresses, identity numbers or contact names are collected. The email address exists only in `auth.sqlite` as a login identifier and is shown masked to Duty Officers. Operational records (board, requests, deliveries) reference accounts only by organisation name or volunteer code.
