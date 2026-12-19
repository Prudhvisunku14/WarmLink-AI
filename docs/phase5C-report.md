# Phase 5C report: AWS integration and cloud readiness

*Written for: the project owner, who must decide whether Phase 5C is accepted and whether to proceed to Phase 5D (deployment).*

> **Superseded in part by [phase5D1-report.md](phase5D1-report.md).** Phase 5D.1 installed `cfn-lint` and the SAM CLI (the template now passes both), found and fixed an event-delivery bug and a guessed response parser, changed the cost estimates (transactional writes cost double) and closed a password-recovery exposure. Where this report says the template was not validated, or quotes cost totals, read the 5D.1 report.

**Headline.** Phase 5C is complete **locally**. The AWS integration is written and tested **against in-memory fakes only**. **Nothing was deployed, no AWS resource was created, no AWS API was called, no paid service was activated, no email or SMS was sent, no live database was touched, nothing was pushed or committed.** `cfn-lint`, `sam validate` and boto3 are not installed, so the template has not been validated by any AWS tool. The local application is unchanged in behaviour and remains the default. Baseline commit: `5837ad7`.

## 1. AWS architecture selected

SAM template (`infra/aws/template.yaml`): CloudFront (S3 front end via origin access control, `/api/*` to the API) → API Gateway HTTP API → Lambda running the **same** request handler → one DynamoDB table; Cognito as credential store; EventBridge bus → SQS (with dead-letter queues) → events Lambda; four schedule rules; optional worker for optimiser jobs (defined, not provisioned); CloudWatch logs, 13 alarms, one dashboard, SNS alarm topic; three Secrets Manager secrets. Full diagram, decisions, compatibility matrix and access patterns: [aws-architecture.md](aws-architecture.md).

## 2. Services and status

Classification key: **A** implemented and locally tested (fake); **B** implemented but not cloud-tested; **C** configuration prepared; **D** pending credentials or an external dependency; **E** not implemented.

| Component | Status | Notes |
|---|---|---|
| DynamoDB repositories (board, accounts, approvals, demand, audit, events, notifications) | **A** (logic) and **B** (real `DynamoTable` client) | Logic proven against `MemoryTable`; the request builders for real DynamoDB were checked for shape only. |
| DynamoDB table definition | **C** | In the template; never created. |
| Lambda adapter (`lambda_handler.py`) | **A** | Real `Web` handler driven by synthetic API Gateway v2 events. Never run in Lambda. |
| Lambda package | **A** | Built and import-verified with only the standard library (61 files, about 1.3 MB). Not uploaded. |
| API Gateway, CloudFront, S3, OAC, response headers, WAF hook | **C** | Template only; unvalidated. |
| Cognito (provider, JWT verification, status re-checks) | **A** (fake) / **B** (real calls) / **D** (user pool, first officer) | No real token ever verified. |
| EventBridge, SQS, DLQs | **A** (in-memory bus/queue) / **B** (real clients) / **C** (resources) | Delivery semantics of the real services untested. |
| Schedules (reconcile/relay, health, maintenance, dispatch) | **A** (task logic) / **C** (rules, disabled by default) | |
| Notifications: in-app, mock | **A** | |
| Notifications: SES, SNS | **B** (refuse to send unless every switch is set) / **D** (sender identity, SMS registration) | **No message was sent.** The template grants no SES or SNS permission. |
| Amazon Location routing | **B** / **D** | Response shape, coverage and IAM ARN unverified; no call made. |
| Amazon Bedrock advisory | **B** / **D** | No model id configured; no model invoked. Advice never decides anything. |
| Secrets Manager | **C** | Three generated secrets in the template; the app accepts ARNs only. |
| IAM roles | **C** | Four least-privilege roles, shape-tested (no wildcard Allow, no managed policy); sufficiency unproven until run. |
| CloudWatch logs, alarms, dashboard, EMF metrics | **A** (log/metric emission) / **C** (resources) | |
| AWS Budgets | **C** | `infra/aws/budget.yaml` ready; not created. |
| Optimiser worker (execution alternative) | **A** (logic) / **C** (mapping disabled) | Documented, not provisioned. |
| Refresh-token flow, password-recovery routes, officer MFA, audit Object Lock stream, WAF rules, multi-Region | **E** | Listed in [aws-service-limitations.md](aws-service-limitations.md). |

## 3. Files created and modified

**New:** `app/aws/` (17 modules, about 4,450 lines: tables, config, common, audit, board_store, approvals_repo, accounts_repo, demand_repo, cognito, events, notifications, observability, consumers, routing_aws, bedrock, execution, lambda_handler); `infra/aws/` (template.yaml, budget.yaml, two parameter files); `tests/test_aws_*.py` (11 files) and `tests/awshelp.py`; `tools/simple_yaml.py`, `tools/build_lambda_package.py`, `tools/aws_cost_model.py`; `web/runtime-config.js`; the eight `docs/aws-*.md` / `docs/phase5C-report.md` documents.

**Modified:** `run.py` (split into `make_parser`, `LocalServer`, `main`, `build(args, parser, inject)`; local behaviour verified by the existing tests); `web/api.js`, `web/auth.js`, `web/public-forms.js` (every request goes through `apiUrl`, which refuses cross-origin bases and is a no-op locally); `.env.example` (new commented section); `.gitignore` (`build/`); `README.md` (a pointer paragraph). The pre-existing root `template.yaml`, `requirements-aws.txt` and `service.py` `DynamoStore` were left alone.

## 4. Lambda compatibility results

Detailed in the compatibility matrix in [aws-architecture.md](aws-architecture.md). Summary: the handler is reused unchanged through an adapter (tested on the real routes, authorisation, CSRF and error paths); threads and timers are replaced by schedule tasks; SQLite files are never created (asserted); the road graph and `data/` are excluded from the package; optimiser work has an inline/queued alternative. **Not verified:** real cold start, real API Gateway event contents, timeouts and payload limits.

## 5. DynamoDB transaction verification

Verified **only against `MemoryTable`**, which models conditions, `TransactWriteItems` atomicity, cancellation reasons, client-token idempotence and item/transaction limits. Covered with real threads: optimistic board save (one winner), atomic claims, one record per submission id under parallel and mismatched-body submissions, duplicate-approval prevention, one-time code replay/rotation/lockout, event consumer leases, outbox. Mutation checks (removing a condition) made the relevant tests fail, which shows the tests exercise those conditions. **SQLite transactions were not mapped one-to-one**; each is an optimistic read-compute-conditional-write loop (`common.run_tx`). The audit log is **not** claimed to be trigger-equivalent ([aws-security.md](aws-security.md) finding 1). The real DynamoDB behaviour is unverified.

## 6. Cognito status

Provider, verification (RS256, JWKS cache, issuer, client, `token_use`, expiry), per-request status/role re-check, admin-created users only, group mapping and status synchronisation: tested with a fake Cognito. Registration still goes through the Phase 5B.2 approval engine. **Existing users and passwords were not migrated** (as instructed); the path is documented. No refresh-token flow, no HTTP password-recovery routes, no officer MFA. No user pool exists.

## 7. Event-driven status

Versioned envelopes with deterministic ids and correlation ids; transactional outbox; relay; reconciler that rebuilds events from the board log; idempotent consumers with leases; DLQ redrive; at-least-once assumed throughout. Consumers recommend only: they cannot transfer custody, verify demand from untrusted reports or post a live dispatch. Tested in memory; real EventBridge/SQS untested.

## 8. Routing status

`routing_aws.AmazonLocationProvider` (off unless AWS is enabled **and** `WARMLINK_LOCATION_ALLOW=yes`) with a fallback to the Phase 5B.1 behaviour; unverified points are snapped to three decimals before leaving the process; a straight-line estimate is never labelled as road; failures become `unavailable`. Tested with a fake client. The real response shape and coverage are unverified. Road-graph routing from Phase 5B.1 is not available inside Lambda.

## 9. Bedrock status

Optional interface (`bedrock.py`): structured request, prompt-injection fencing, output through the existing sanitiser, deterministic fallback, a call budget. **No model was invoked and no evaluation result exists; none is claimed.** Needs a model id, `WARMLINK_AWS_ENABLE` and `WARMLINK_BEDROCK_ALLOW_INVOKE`.

## 10. Frontend status

All requests use `apiUrl`; `runtime-config.js` defaults to same-origin and refuses cross-origin bases. CloudFront serves the files from a private bucket. Confirmed against the local application by all five browser suites (below). Not tested against a deployed site.

## 11. Security findings

Sixteen items in [aws-security.md](aws-security.md). The ones to decide on: the audit log is tamper-evident not tamper-proof; no officer MFA; no WAF by default; the IP hop count must match the topology; log redaction is pattern-based.

## 12. Local AWS test results (all fake-backed)

The eleven `tests/test_aws_*.py` files add **319 tests** to the suite (the unit total went from 933 to 1,252), all passing. They prove logic and contracts; they do **not** prove anything about AWS (see the table in [aws-local-testing.md](aws-local-testing.md)). The template was checked by a restricted YAML reader plus structural assertions; this is **not** `cfn-lint` or `sam validate`.

## 13. Full regression results

Run after all changes, scratch files on a secondary drive:

| Check | Result |
|---|---|
| Full unit suite | **1,252 tests, 0 failures, 0 errors, 23 skipped** (baseline: 933 tests, 910 passed, 23 skipped; so 1,229 passed now) |
| browser_check | 484 passed, 0 failed (baseline 484) |
| browser_routes | 108/108 (baseline 108) |
| browser_demo | 77 passed, 0 failed (baseline 77) |
| browser_phase5b1 | 189/189 (baseline 189) |
| browser_phase5b2 | 91/91 (baseline 91) |
| `validate_demo --rebuild-check` (temporary demo folder) | 23 of 23 checks passed |
| Repository-ready checks | 14 tests OK, run after all docs were written |
| Lambda package rebuild with `--verify` | handlers import with only the standard library; boto3 not imported |
| Clean-copy check | the tracked-plus-new file set copied to an empty folder (no databases, no `data/`, no demo folder; 9.5 MB) ran 264 tests (repository-ready, config, infra, lambda, notify/observe, tables, auth, adapters, phase55b): OK, 2 skipped |

**Skips (23 in the full run, identical to the baseline; none are new).** They come from tests the project already marks as pending or opt-in: those that need authorised real operational records, a locally hosted road-network engine or the real public feeds (`WARMLINK_LIVE=1`), the opt-in in-process browser test (the five browser suites above were run separately), and a few that skip when the demonstration world lacks a particular case. They are not counted as passes. Skipped reasons were read from the test sources; the full-run log does not itemise them. The 2 skips in the clean copy are among those same tests. No test was weakened, removed or edited to pass, and no existing test file was modified; the `run.py` refactor is covered by the unchanged existing tests, which pass.

The clean-copy check is **not** a `git clone` of a published commit, because nothing is committed.

## 14. Cost estimates

From `tools/aws_cost_model.py`, with unit prices written from memory and **not fetched** (verify before use): about **$2.71** a month for a small demo, **$21.93** for moderate testing, **$606.90** for a larger operational workload (of which about $2.10 to $30.10 is fixed). The board-as-one-aggregate design makes DynamoDB writes the largest line at scale (about $185 of $607); Amazon Location (about $200) and WAF are off by default. Fixed-cost services flagged; the budget template is ready and **not created**. Details: [aws-cost-estimate.md](aws-cost-estimate.md).

## 15. Deployment prerequisites

An AWS account and a deployment identity; approved region and ceiling; the budget created first; `cfn-lint` and the SAM CLI; the owner creating the first duty officer; separate approvals for SES, SMS registration, Bedrock access and Location. Staged plan: [aws-deployment-plan.md](aws-deployment-plan.md); rollback: [aws-rollback-plan.md](aws-rollback-plan.md).

## 16. Remaining gaps

Template not validated or deployed; real-AWS behaviour of every client untested; Amazon Location and Bedrock shapes unverified; no refresh tokens, password recovery or officer MFA; audit not trigger-equivalent; no WAF rules; single-partition index keys and whole-board rewrite limit scale; optimiser worker not provisioned; `Content-Type` forwarding by the CloudFront origin request policy unconfirmed. Full list: [aws-service-limitations.md](aws-service-limitations.md).

## 17. Exact local test commands

```text
py -3.12 -X utf8 -B -m unittest discover -s tests -t .
py -3.12 -X utf8 -B -m unittest tests.test_aws_tables tests.test_aws_board tests.test_aws_approvals tests.test_aws_auth tests.test_aws_demand tests.test_aws_events tests.test_aws_notify_observe tests.test_aws_adapters tests.test_aws_lambda tests.test_aws_infra tests.test_aws_config
py -3.12 -X utf8 -B tools/build_lambda_package.py --out <new empty folder> --verify
py -3.12 -X utf8 -B tools/aws_cost_model.py
py -3.12 -X utf8 -B tools/browser_check.py        (also browser_routes, browser_demo, browser_phase5b1, browser_phase5b2; one at a time)
py -3.12 -X utf8 -B tools/validate_demo.py --demo-dir <temporary folder> --rebuild-check     (after tools/seed_demo.py --offline --demo-dir <same folder>)
```

## 18. Phase 5D readiness

**Not ready to deploy.** Ready to *begin* Phase 5D's first stage (offline validation with `cfn-lint` and `sam validate`) once those tools are installed, and the rest only after the owner provides an account, a region, a ceiling and approvals as listed in item 15. The first real-AWS tests will be the first evidence about any of the *B* and *D* rows; until then, no claim of AWS connectivity or deployment should be made.

**Stopped here.** No commit, no push to `main`, no deployment, no resource creation. Awaiting the owner's decision.
