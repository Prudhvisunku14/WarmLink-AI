# AWS architecture (Phase 5C)

*Written for: engineers and reviewers who will approve, deploy or extend the AWS version of WarmLink. It assumes you know the local application.*

**Status in one paragraph.** Everything described here is **prepared and tested against in-memory fakes and, from Phase 5D.1, an independent emulator (moto) and the real botocore service models, all on a developer machine**. Nothing has been deployed, no AWS resource exists and no AWS call has ever been made by this code. The template passes `cfn-lint` and `sam validate --lint`. The local application (SQLite, local sign-in, `python run.py`) is unchanged and remains the default. See [aws-local-testing.md](aws-local-testing.md) for exactly what was and was not proven.

## 1. Selected architecture

```
                         visitors (browser)
                                |  https
                                v
                    +-----------------------+        +----------------------------+
                    |  CloudFront           |------->|  S3 bucket (front end)     |
                    |  (optional WAF)       |  OAC   |  public access blocked     |
                    +-----------+-----------+        +----------------------------+
                                | /api/*   adds x-origin-verify (Secrets Manager)
                                v
                    +-----------------------+
                    |  API Gateway HTTP API |  throttling, access log (no IPs)
                    +-----------+-----------+
                                v
                    +-----------------------+   Cognito (credential store, 3 groups)
                    |  Lambda: ApiFunction  |<--------------------------------------+
                    |  run.build(inject=..) |   Secrets Manager (CSRF, origin, approvals keys)
                    |  the SAME Web handler |
                    +-----+-----------+-----+
                          |           |
             DynamoDB (single table)  EventBridge bus  ---rule--->  SQS EventQueue ---> Lambda: EventsFunction
             board, accounts,         (events at-least-once)            |  (DLQ)         consumers: recommend-only,
             approvals, audit,                                          v                 notifications (mock by default)
             demand, outbox, jobs     EventBridge Scheduler rules  --> Lambda: ScheduleFunction
                                      (reconcile + relay, health, maintenance, dispatch)
                                      SQS JobQueue (+DLQ) --> Lambda: WorkerFunction (optimiser jobs; documented, mapping disabled)

   CloudWatch: 5 log groups, 14 alarms -> SNS AlarmTopic, 1 dashboard, EMF metrics (no dimensions)
```

**Choices and why**

| Decision | Reason |
|---|---|
| **SAM** (CloudFormation) rather than CDK | One YAML file reviewable without a toolchain; the project has no Node installed. |
| **One Lambda per concern** (API, events, schedule, worker) with four separate IAM roles | Least privilege: the API role cannot read the job queue; no role has a wildcard resource or a managed policy. |
| **The existing request handler is reused**, not re-implemented | `run.build(args, inject=...)` constructs the same `Web` class; `lambda_handler.invoke_web` feeds it an API Gateway event. There is **no second copy of any business rule** (checked by `tests/test_aws_lambda.py`, which drives the real routes). |
| **A single DynamoDB table** `<prefix>-data`, on-demand billing, point-in-time recovery | Few access patterns, bursty low traffic: no capacity planning, no per-table fixed cost. |
| **CloudFront in front of both S3 and the API (same origin)** | No CORS surface; cookies stay first-party and `HttpOnly`. |
| **Cognito as a credential store only** | The application's own account record stays the authority for role, status and profile, so registration cannot bypass the Phase 5B.2 approval engine. |
| **Events are at-least-once** with deterministic ids | SQS and EventBridge can deliver twice; every consumer is idempotent. |

## 2. Architecture compatibility matrix

Each row is something the local application relies on, whether it works inside Lambda, and what was done. "Tested" means tested against the in-memory fake in `tests/`, never against AWS.

| Local dependency | Problem on Lambda / DynamoDB | What Phase 5C does | Residual risk |
|---|---|---|---|
| `ThreadingHTTPServer` listening on a port | Lambda has no listening socket; API Gateway delivers a JSON event | `lambda_handler.invoke_web` turns the event into the same handler call (fake `rfile`/`wfile`/headers) and returns an API Gateway payload-2.0 response. Tested with the real routes. | Streaming responses and bodies over 200 KB are refused (limit documented). |
| Background threads, `threading.Timer`, the refresh thread, warm-up thread | A frozen Lambda container cannot run them | `Automation(background=False)`; no warm-up; work moved to four schedule rules (`reconcile`, which then relays the outbox, every 5 min; `health`, every 5 min; `dispatch`, every 30 min; `maintenance`, hourly) | Anything that relied on "within seconds of a change" now runs on the schedule interval or inline in the request. |
| **SQLite file stores** (`auth.sqlite`, `demand.sqlite`, `approvals.sqlite`, board DB) | Lambda's disk is ephemeral and not shared | `DynamoAccountStore`, `DynamoDemandStore`, `DynamoApprovalStore`, `DynamoBoardStore` with the same method contracts. `tests/test_aws_lambda.py` asserts no `.sqlite` file is created. | A method added to a SQLite store later must be added to its DynamoDB twin; the contract tests are the guard. |
| **SQLite transactions** (`BEGIN IMMEDIATE`, one connection serialises writers) | DynamoDB has no multi-statement transactions or locks; `TransactWriteItems` is at most 100 items / 4 MB and has no read-then-write step | Not mapped one-to-one. Each write is rewritten as an **optimistic** operation: read, compute, then one `TransactWriteItems` guarded by `ConditionExpression`s (`attribute_not_exists`, version equality, status equality). `common.run_tx` retries the whole read-compute-write loop on a condition failure with a fresh client token per attempt. | A conflict storm costs retries; the retry count is bounded and a failure is surfaced, never swallowed. |
| **Board = many rules over many records** (inventory, reservations, custody) | Re-implementing them per item would be a second copy of the logic | The board stays **one versioned aggregate** (gzip chunks ≤ 300 KB under a `HEAD` item). `save(doc, expected)` is one transaction: put chunks and replace `HEAD` only if `ver = expected`. Identical contract to `SQLiteStore.save`. | Every save rewrites the whole board: cost and latency grow with its size; all writers contend on `HEAD`, which caps sustained throughput at a few writes per second. Hard ceiling about 3.5 MB compressed (demo board ≈ 25 KB). |
| Atomic claims, no double-reserve | SQLite did this with one conditional `UPDATE` of the version | Same: the claim is a mutation of the aggregate committed by the `HEAD` condition. A concurrent claimer loses and re-reads. | As above. |
| Idempotent submissions (one request per submission id, one report per citizen submission, duplicate fingerprints) | Needs a durable store with atomic "first writer wins" | Lock items (`SUBREQ#`, `SUBREP#`, fingerprint locks) are written with `attribute_not_exists` **in the same transaction that creates the record**, so a retry is answered from the first and two simultaneous submissions create one record. Event consumers use `IDEM#<consumer>#<event id>` leases (60 s lease, 7-day record). Tested including parallel submissions with different bodies and one id. | DynamoDB TTL deletion is lazy (up to days); expiry is also checked from the stored timestamp. |
| Duplicate approval prevention | SQLite unique indexes and `UPDATE ... WHERE status='open'` | `EVAL#` items with a monotonic sequence under the same transaction, a `current` pointer, and a conditional status check on task resolution (`("eq","status","open")`). | – |
| One-time codes (OTP) replay | SQLite performed check and use under one lock | `OTP#<unit>#<stage>` items: use sets `used_at` under `attribute_not_exists(used_at)`; a rotation locks every earlier unused code in the same transaction; a wrong code increments `attempts` conditionally (the fifth locks it); `otp_claim` lets only one of two simultaneous requests take a code. The code itself is derived by HMAC, never stored. | – |
| **Append-only audit via SQLite triggers** (`audit_no_update`, `audit_no_delete`) | DynamoDB has **no triggers**; a database-level refusal cannot be reproduced | **Not equivalent, and not claimed to be.** Entries are written with `attribute_not_exists`, each carries the previous entry's hash, and the IAM roles Deny `UpdateItem`/`DeleteItem` on `AUDIT#*` keys via `dynamodb:LeadingKeys`. `AuditLog.verify()` detects any edit, removal or insertion, and since Phase 5D.1 the hourly `maintenance` task runs it on all three streams, emits `AuditChainBroken` and raises `AuditChainAlarm`. | IAM cannot force a condition expression on `PutItem`; an administrator can still rewrite history. Detected within the hour, not prevented. Hardening (S3 Object Lock stream) is listed in [aws-security.md](aws-security.md). |
| Sessions: HMAC cookie issued by the local auth store | Cognito issues tokens | Server calls `AdminInitiateAuth` (`ADMIN_USER_PASSWORD_AUTH`), stores the **access token** in the `HttpOnly` `wl_session` cookie, verifies it (RS256, JWKS cache, issuer, audience/client, `token_use`) on every request, and **re-reads the app account status and group each time**, so a suspended account loses access immediately even with a valid token. | No refresh-token flow and no HTTP password-recovery routes yet (see [aws-service-limitations.md](aws-service-limitations.md)). |
| Road-network graph (26 MB), `data/` (438 MB) | Exceeds the 250 MB unzipped package limit with dependencies; would slow cold starts | **Excluded from the package.** `tools/build_lambda_package.py` copies `run.py` and `app/**/*.py` only, refuses data/database/image extensions, and `--verify` imports the handlers with only the package visible. Package: 61 files, 1.3 MB unzipped. Routing uses the offline estimate until Amazon Location is switched on. | The road-network routing of Phase 5B.1 is not available inside Lambda; the estimate is labelled as such and never presented as road distance. |
| Optimiser CPU budgets (seconds of CPU) | API Gateway gives 29 s; Lambda API function timeout is 28 s | `execution.InlineExecutor` runs a job only if enough time remains, else `QueuedExecutor` writes an idempotent `JOB#` item and sends it to `JobQueue`; `Worker` (900 s, 2 GB) runs it later. The worker **is defined but its SQS mapping is disabled** in the template. | Large optimisations are not available in the cloud build until the worker is enabled and tested against real AWS. |
| Demo mode and demo files | Must never reach the cloud | `build(..., inject=...)` skips demo, purge and warm-up; the package builder excludes `demo/`; demo accounts cannot authenticate (they have no Cognito user). | – |
| Client IP for rate limits | Behind CloudFront and API Gateway the socket peer is AWS | After the CloudFront-only `x-origin-verify` value is checked, `client_ip` uses `CloudFront-Viewer-Address` (forwarded by the origin request policy). Otherwise it counts `X-Forwarded-For` addresses **from the right** by `WARMLINK_TRUSTED_PROXY_HOPS` (default 1). | Both behaviours are assumptions about CloudFront and API Gateway that no test here can confirm; the first deployment must check them ([aws-security.md](aws-security.md) finding 6). |
| EventBridge → SQS delivery shape | EventBridge wraps the event it delivers (`detail-type`, `source`, `detail` ...); the consumer validates OUR envelope | Found in Phase 5D.1: the in-memory bus passed bare envelopes, so no test noticed that a real rule would deliver the wrapper. The rule target now passes `InputPath: $.detail`, and `events.unwrap` also accepts the full wrapper; dedup uses OUR event id, never EventBridge's. Verified against the emulator, which delivers the wrapper. | Real EventBridge behaviour with `InputPath` is unconfirmed until deployment. |
| Log files, `print` | Lambda logs to CloudWatch | One JSON line per request/event via `observability.Logger`; redaction of tokens, cookies, emails, long numbers and coordinates. | Redaction is pattern-based; see [aws-security.md](aws-security.md). |
| Local clock | Lambda clocks are fine; DynamoDB TTL is lazy | All time comparisons use an injected clock; TTL is only housekeeping. | – |

## 3. DynamoDB access patterns

One table: partition key `pk`, sort key `sk`, `gsi1pk/gsi1sk`, `gsi2pk/gsi2sk`, `ttl`. A repeated prefix before `#` is the entity type.

| Entity (`pk`) | Purpose | Notable keys / indexes |
|---|---|---|
| `BOARD#live` (sort keys `HEAD`, `CHUNK#<gen>#n`, `REV#`) | the live board aggregate and a 30-day revision trail | read `HEAD`, then `CHUNK#<gen>#`; `REV#` for recent revisions |
| `ACCT#`, `EMAIL#`, `CODE#`, `OWNER#`, `OWNED#`, `ORGLINK#` | accounts and uniqueness locks (email, code) | `gsi1pk=ACCOUNTS` lists accounts (single partition; fine below a few thousand accounts) |
| `INVITE#` | officer-issued invitations | `gsi1pk=INVITES` |
| `OTP#`, `OTPID#`, `REVOKED#` | one-time codes, revoked tokens | conditional delete; ttl |
| `EVAL#`, `EVCUR#`, `TASKS#`, `STAGE#`, `HELD#`, `DISPUTE#` | approval evaluations, tasks, staged and held records, disputes | `gsi1pk=EVREC#<kind>#<id>` evaluations by record; `gsi2pk=EVCUR` current; `TASKOPEN` open tasks; `DISPUTES#open` |
| `ORG#`, `ORGENR#`, `ORGACC#`, `VERIFS#` | organisations, enrolments, verifications | `gsi1pk=ORGS`, `ORGENR#<org>`, `ORGACC#<org>` |
| `REQ#`, `REP#`, `SUB#`, `SUBREQ#`, `SUBREP#`, `DEMAND#`, `DUP#`, `COORD#`, `LOC#` | demand requests, citizen reports, submission locks, duplicates, corrections | `gsi1pk=REQUESTS` / `REPORTS` / `DUPS` / `COORDS` / `LOCS` (single partitions, bounded by retention) |
| `AUDIT#<stream>`, `AUDITHEAD#<stream>`, `COUNTER#` | hash-chained audit and its counters | sort key is a 12-digit sequence |
| `OUTBOX#`, `IDEM#` | outbox for events, consumer leases and done markers | `gsi1pk=OUTBOX#pending` |
| `JOB#` | queued optimiser jobs | idempotent put |
| `NPREF#`, `NSENT#`, `NLIMIT#`, `NOTIF#`, `MOCKOUT#` | notification preferences, dedupe, rate windows, in-app items, mock records | ttl |
| `METRICSTATE#`, `CONTACT#` | health-metric baseline; contact-verification challenges (hashed) | – |

Single-partition secondary-index keys (`ACCOUNTS`, `REQUESTS`, …) are a known scaling limit: each partition tops out near 1,000 write units/second. At the intended scale (hundreds to low thousands of records) this is irrelevant; at city scale they should be sharded by a suffix. See [aws-service-limitations.md](aws-service-limitations.md).

## 4. Environments

| Setting | Local (default) | AWS dev | AWS prod |
|---|---|---|---|
| `WARMLINK_ENV` | `local` | `dev` | `prod` (refuses to start without https origins) |
| Backend / auth | SQLite / local | DynamoDB / Cognito | DynamoDB / Cognito |
| Table | – | `<prefix>-data`, deletion protection off, but retained when the stack is deleted | deletion protection on, retained |
| Schedules | – | disabled by default | enabled by `SchedulesEnabled=true` after review |
| Alarms | – | created, email optional | created, email recommended |

Every environment variable is listed, with its meaning and no value, in [aws-local-testing.md](aws-local-testing.md#environment-variables).

## 5. Deployment checklist (nothing below has been done)

- [ ] Project owner approves deployment, region (default `ap-south-1`) and the cost ceiling in [aws-cost-estimate.md](aws-cost-estimate.md).
- [ ] An AWS account exists, with a budget created from `infra/aws/budget.yaml` **first**.
- [ ] `cfn-lint` and `sam validate --lint` pass on `infra/aws/template.yaml` (not yet run).
- [ ] The Lambda package is built with `tools/build_lambda_package.py --out <new empty dir> --verify`.
- [ ] Parameters chosen (`infra/aws/parameters-dev.json`); `PublicOrigin` left empty for the first pass.
- [ ] First deploy to **dev only**; read the stack outputs; second pass sets `PublicOrigin` to the CloudFront domain.
- [ ] Front-end files uploaded to the bucket with `Cache-Control: no-cache` for HTML and `runtime-config.js`.
- [ ] A first duty-officer account created by the owner with `AdminCreateUser` (never from a file in the repository).
- [ ] Smoke tests, then the real-AWS test pass listed in [aws-deployment-plan.md](aws-deployment-plan.md).
- [ ] Alarm topic subscription confirmed; the alarms and dashboard reviewed.

## 6. Where to read next

[aws-security.md](aws-security.md) · [aws-cost-estimate.md](aws-cost-estimate.md) · [aws-deployment-plan.md](aws-deployment-plan.md) · [aws-rollback-plan.md](aws-rollback-plan.md) · [aws-service-limitations.md](aws-service-limitations.md) · [phase5C-report.md](phase5C-report.md)
