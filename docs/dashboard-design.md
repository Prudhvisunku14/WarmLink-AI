# Dashboard design

Phase 2 · 17 December 2026. How the ten workspaces are laid out, what each figure means and which rules the interface follows.

**Updated for Phase 5.5A.** The workspace selector and the single shared interface are gone: each signed-in role has its own dashboard (see [Phase 5.5A: role dashboards](#phase-55a-role-dashboards) at the end). The ten Phase 2 workspaces below are now screens of the Duty Officer dashboard and keep the rules and figure definitions described here. Where this document says settings choose a workspace or that there is no sign-in, that was true of Phase 2 only.

## Rules the interface never breaks

1. **Public and operational figures are never combined.** Shelter attendance is people reported by a shelter. It never appears as stock, demand, a request or a delivery. The Command Centre shows the two in separate sections with separate origin badges.
2. **Unknown is not zero.** A quantity the board does not know is written out, for example *Awaiting verified inventory*, *Awaiting shelter confirmation*, *Excluded* or *Unreported*. A `0` appears only when the board positively records zero, such as zero active deliveries.
3. **Every figure says where it came from.** It carries one of five origin badges, each with a shape marker:

| Badge | Marker | Meaning |
|---|---|---|
| Live public | ● | Public report retrieved within its refresh interval and covering the expected latest night |
| Cached public | ◐ | Last good public retrieval kept after a delay or failed refresh, shown with its age |
| Team-confirmed | ■ | Physical count, shelter-confirmed request or volunteer-confirmed route |
| Expired | ▲ | Public report or team confirmation past its validity, excluded from new allocations |
| Unavailable | ○ | No usable value. Nothing is substituted |

4. **No control that does nothing.** Every visible navigation item and button performs a real action. Jackets, sweaters, socks and winter kits appear only as information in Inventory, not as selectable inputs.
5. **Roles are decided by the server.** (Phase 5.5A, replacing the Phase 2 rule that workspaces were views and not roles.) The navigation lists only what the signed-in role may use, and a link to anything else shows *Access denied*. Hiding a screen is a convenience: every endpoint checks the role itself.

## Shell

```mermaid
flowchart LR
    subgraph Sidebar["Sidebar (collapsible; drawer below 960 px)"]
        direction TB
        O["Overview: Command Centre, Shelter Intelligence"]
        P["Operations: Collection Centres, Shelter Requests,<br/>Volunteer Centre, Delivery Tracking, Inventory"]
        R["Records: Activity History, Data Sources, Settings"]
    end
    subgraph Top["Top bar"]
        T1["Title + description"]
        T2["City selector · connection + revision ·<br/>DUSIB chip · Forecast chip"]
        T3["Notifications · Reload"]
    end
    Sidebar --- Main["Workspace view"]
    Top --- Main
```

- **Collapse**: the desktop sidebar narrows to a 72 px icon rail. Labels stay in the DOM for screen readers and show as tooltips. The state persists in `localStorage`.
- **Mobile**: below 960 px the sidebar becomes a drawer, opened by the menu button and closed by the close button, the scrim, Escape or choosing an item.
- **Connection**: *Connected · rev N*, *Public data unreachable* (amber), *Board unreachable* (red) or *Offline*.
- **Notifications**: the 25 newest board log entries. Entries with a revision above the last one marked read are flagged *new*, and the bell shows how many. Public refresh failures and an unreachable board are listed at the top. *Mark all read* stores the current revision in this browser.
- **Auto refresh**: the board is read every 15 s (30 s or 60 s in Settings) and public data every 60 s, only while the tab is visible. Reads pause while any dialog is open, so a refresh never replaces the revision an open form was built on.

## Workspaces

| Workspace | Sections | Data |
|---|---|---|
| Command Centre | Public monitoring (8 tiles, 2 trend charts) · Operations (8 tiles, planner advice) · Action required · Contact first tonight | `/api/public`, `state.ops.totals`, `state.ops.actions` |
| Shelter Intelligence | Tabs: Follow-up, All shelters, Weather · shelter detail dialog | `/api/public` |
| Collection Centres | Status strip, search/status/sort filters, one card per centre, history dialog, inventory rules | `state.hubs`, `state.ops.points`, `state.log`, `state.history` |
| Shelter Requests | Search/status filters, one card per request, assigned-resources dialog | `state.sites`, `state.ops.requests`, `state.ops.deliveries` |
| Volunteer Centre | My code, scope, six sections, delivery state guide | `state.ops.deliveries` |
| Delivery Tracking | Status strip, search/state filters, delivery cards with timeline and next action | `state.ops.deliveries` |
| Inventory | Ledger table with totals, route plan, item types | `state.hubs`, `state.rides`, `state.ops.items` |
| Activity History | Search and type filter over the retained log | `state.log` |
| Data Sources | Source cards with validation checks, board card, indicator legend, coverage | `/api/public`, board status |
| Settings | Workspace, city, codes, refresh | `localStorage` |

### Command Centre tiles

| Public tile | Definition |
|---|---|
| Monitored shelters | Rows in the DUSIB report window |
| Reporting · night | Shelters with a night value on the latest night (typical = median of the 7 earlier nights) |
| Missing reports | Missed the latest night + no report in the window |
| Data completeness | Reporting ÷ monitored, rounded |
| Follow-up | Contact first + Follow up tiers |
| Above listed capacity | Shelters whose latest attendance exceeds listed capacity |
| Reported attendance | Sum of latest-night attendance over reporting shelters |
| Coldest hour tonight | Minimum apparent temperature 19:00–06:00 at the city point |

| Operational tile | Definition | When unknown |
|---|---|---|
| Confirmed on hand | Sum of on-hand counts at current centres | *Awaiting verified inventory* (no centre) / *Counts expired* |
| Available to allocate | Sum of (on hand − uncollected reservations) at current centres | *Awaiting verified inventory* / *Needs recount* |
| Reserved | Blankets held for reserved deliveries | *Awaiting verified inventory* |
| In transit | Blankets picked up and not yet received | *Awaiting verified inventory* |
| Confirmed outstanding demand | Sum of unassigned remaining across current requests | *Awaiting shelter confirmation* / *Needs reconfirmation* |
| Available volunteer routes | Route offers with no issue | — (a count) |
| Active deliveries | Reserved + in transit | — (a count) |
| Confirmed receipts | Deliveries confirmed received, with blanket total | — (a count) |

### Trend charts

Two separate line charts, never a dual axis: *Shelters reporting per night* (with a dashed reference line at the number monitored) and *People reported per night*. A night with no reports is a gap, not zero. Both have hover and keyboard tooltips (← →) and a table view. They are built with `charts.js`, the same kit as the Phase 1 shelter and weather charts.

### Action required

Built on the server by `operations.derive()` from board records only, sorted critical → needs attention → to do:

| Kind | Severity | Trigger | Button |
|---|---|---|---|
| missing_inventory | to do | No centre has a count | Record first count |
| conflict (centre) | critical | Count below reservations | Recount |
| recount | needs attention | Load returned to the centre | Recount |
| expired_inventory | needs attention | Count past its deadline | Recount |
| conflict (request) | critical | Request below commitments | Update request |
| expired_request | needs attention | Request past its deadline | Update request |
| no_transport | needs attention | Remaining demand and no matchable route | Confirm route |
| outstanding | to do | Remaining demand that routes can carry | Open Volunteer Centre |
| awaiting_receipt | needs attention | Load in transit | Confirm receipt |
| awaiting_pickup | needs attention | Reserved and departure passed | Confirm pickup |

Red is used only for the two critical conflicts and for genuine failures, such as an unreachable board or a failed validation check.

## Delivery states

The seven requested states map to backend facts with no extra transitions:

```mermaid
stateDiagram-v2
    [*] --> Open: ride (volunteer route offer)
    Open --> Reserved: reserve (volunteer accepted)
    Open --> Withdrawn: withdraw
    Reserved --> PickedUp_InTransit: pick (physical pickup)
    Reserved --> Cancelled: cancel
    PickedUp_InTransit --> Delivered: receive (shelter confirmed)
    PickedUp_InTransit --> Returned: return (recount required)
    Reserved --> ReconciliationRequired: linked count or request changed
    PickedUp_InTransit --> ReconciliationRequired: request changed below commitments
    Returned --> ReconciliationRequired: until the centre is recounted
```

*Picked up* and *In transit* are one backend state (`moving`), because a pickup is recorded at the moment the load leaves the centre. *Reconciliation required* is derived and is not stored. The buttons offered for it are the fixes (Recount centre, Update request) plus the transitions the backend still accepts (Cancel, Record return). Shared pickups across volunteers are Phase 3.

## Forms

All commands use one modal form (`forms.js`):

- Fields are validated in the browser with the server's rules (`validate.js`). Errors appear next to each field with `aria-invalid` and `aria-describedby`, and the first invalid field takes focus.
- A recount shows the previous count, the difference and the reservations held, and warns before a count below reservations. A request shows the current commitments and warns before a reduction below them.
- A new collection centre whose name matches an existing one is flagged as a recount. A shelter picked from the DUSIB list that already has a request is flagged as an update.
- **Stale revision**: if the board changed while the form was open, the server answers 409 with the latest state. The form stays open with the entries kept, shows *revision A → B*, refreshes its preview, clears the confirmation and asks for a fresh review. If the record the form acts on no longer exists, Confirm is disabled.
- **Lost response**: the form keeps one request ID for its lifetime, so *Confirm* after a network failure is a safe retry. The server returns *Already processed* rather than applying the command twice.

## Visual system

| Token | Value | Use |
|---|---|---|
| `--pine-900` | #0f3a2c | Sidebar, primary surfaces |
| `--pine-700` | #1b5c47 | Primary buttons, current item |
| `--warm-50` | #faf7f0 | Page background |
| `--surface` | #fffdf9 | Cards |
| `--amber-500` | #e09a26 | Focus ring, attention, counts |
| `--rust-700` | #a23a17 | Critical only |
| `--series-1` / `--series-2` | #1b6b51 / #c97a10 | Chart lines |

Icons are inline SVG paths in `util.js`. There are no emoji, no gradients (except the skeleton shimmer, which stops under `prefers-reduced-motion`) and no decorative statistics.

## Accessibility

- A skip link, landmarks (`aside`, `nav`, `header`, `main`, `footer`) and `aria-current="page"` on the current item.
- Status is shown by shape and text, never by colour alone. A focus ring on every control.
- Native `<dialog>` for forms and details: focus is trapped, Escape closes, and the dialog becomes a bottom sheet below 640 px.
- Charts are focusable SVGs with an `aria-label`, keyboard tooltips and a table view.
- Tables use `<caption>` and `scope`. Below 640 px, secondary columns fold into the name cell.

## Responsive checks

`tools/browser_check.py` renders every workspace at 390 × 844 (mobile), 768 × 1024 (mobile), 1024 × 768 and 1440 × 900 with Chrome device emulation. It asserts no horizontal page overflow at each size.

## Phase 5.5A: role dashboards

Three dashboards share one shell (collapsible sidebar, drawer on phones, top bar, profile menu with sign-out, notification centre) and differ in navigation, content and permissions. The palette is deep navy for structure, warm orange for the primary action and brand accent, white and light grey surfaces, **green for confirmed** states and **red for urgent** ones. Every state also carries a label or shape, never colour alone. There are no heavy gradients, and animation is limited and switched off under *reduce motion*.

| Role | Screens |
|---|---|
| Duty Officer (16) | Command Centre, Live Shelter Intelligence, Weather Monitoring, Shelter Requirements, Supplier Management, Inventory Overview, Volunteer Management, Pickup Coordination, Delivery Tracking, Allocation Optimisation, Backup Recommendations, Operational Data Readiness, CSV and JSON Imports, Approval Requests, Activity History, Settings |
| Supplier (10) | Dashboard, My Organisation, My Inventory, Add Blanket Stock, Pickup Requests, Scheduled Collections, Handover Confirmation, Donation History, Notifications, Profile |
| Volunteer (9) | Dashboard, Available Pickups, My Availability, My Assignments, Active Delivery, Delivery History, My Contributions, Notifications, Profile |

Rules specific to these dashboards: supplier and volunteer screens read a server-built view that contains only that account's records; an account with no records sees an honest empty state (*No stock recorded yet*, *Not counted yet*, *None*), never an example; a volunteer sees the area of a pickup, and the collection point's name and place only after claiming it; forms use labelled fields with inline errors that take focus; account decisions (approve, reject, suspend, reactivate, link a record, mark verified) use a confirmation dialog, and supplier and volunteer commands (record a count, claim, hand over, collect, receive, return, cancel) open a dialog form with an explanation of what will be recorded; loading uses skeletons. The signed-out landing page is a separate public site with its own layout. Screenshots are in `UI_Audit_Screenshots/` (see the [Phase 5.5A report](phase5.5A-report.md#8-screenshots)).
