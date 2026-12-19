# Phase 5D.1 report: AWS pre-deployment validation

*Written for: the project owner, who must decide whether to approve a controlled AWS development deployment (Phase 5D.2).*

**Headline.** Phase 5D.1 validated the AWS design as far as it can be validated **without an AWS account**. **Nothing was deployed, no AWS resource was created, no paid service was used, no message was sent, no production data was touched, and nothing was committed or pushed.** The Phase 5C commit (`b50dabd`) is unchanged; this phase's edits are uncommitted in the working tree. The validation found and fixed **one bug that would have broken every real event**, a **guessed API response parser**, a **password-recovery exposure**, a **cost model that understated writes about twofold**, and a **missing way to create the first officer**. It also leaves a list of things only a real deployment can answer (section 6).

## 1. SAM validation results

| Check | Result |
|---|---|
| Tools | `aws-sam-cli` 1.175.0, `cfn-lint` 1.58.0, boto3 1.44.5 / botocore 1.44.23, moto 5.2.7, installed with pip into an **isolated virtual environment on the secondary drive** (no administrator rights, nothing on the system drive, nothing in the system Python). The AWS CLI is **not installed**: v2 is an MSI that needs elevation, and no validation step needs it (see the plan for the options). |
| `cfn-lint` on `template.yaml` and `budget.yaml` | **First run: 1 error** (a plain YAML scalar containing `: `, which my own restricted reader had wrongly accepted) **and 1 warning** (a redundant `DependsOn`). Both fixed. **Final: clean, exit 0.** With informational rules on, only 26 notes of one kind remain (I3011: 13 secrets, queues and log groups have no explicit `DeletionPolicy`); this is deliberate, because teardown of a dev stack should delete them and retaining log groups keeps costing money. The table, user pool and bucket are `Retain`. |
| `sam validate --lint` | **"is a valid SAM Template"**, exit 0. |
| `sam build` | **Build Succeeded** for python3.12 / arm64, all four functions. |
| AWS contact | None: no AWS profile or `AWS_*` variable existed on the machine, so no credentials could be used. **One disclosure:** SAM printed a first-run telemetry notice and may have sent one anonymous usage event before I set `SAM_CLI_TELEMETRY=0`; that is the only outbound contact I am aware of from these tools. Package downloads from the public Python package index are the only other network use. |
| What this does **not** show | That CloudFormation can create the stack in an account, that IAM is sufficient, or any runtime behaviour. |

## 2. Lambda build results

| Item | Result |
|---|---|
| Runtime | python3.12 on arm64; the code is pure Python, no compiled dependency, so architecture cannot matter. Built and import-verified under Python 3.12 in isolated mode. |
| Dependencies | **None bundled** (`third_party: []`). boto3 comes from the Lambda runtime. **Risk:** the runtime's bundled boto3 may be older than the one the contract checks used (1.44.5) and may lack `geo-routes`; irrelevant while Location is off, to be checked before it is enabled. |
| Size | 61 files, **1,315,522 bytes unzipped, 396,618 zipped** (limits 250 MB and 50 MB). |
| Handlers | `aws.lambda_handler.api_handler`, `events_handler`, `scheduled_handler`, `worker_handler` all import with only the package visible; `boto3` is not imported at import time. |
| Exclusions | No SQLite, JSON, CSV, image, `.env` or key file; no `data/`, road-network, `demo/`; the builder refuses forbidden extensions, and the SAM-built artefact was checked again for them (none). |
| API Gateway event handling | Tested with synthetic payload-2.0 events, and, in the emulator run, through the real `from_environment` start-up with real boto3 clients (sign-in, cookie flags, CSRF, suspension, origin check). Real API Gateway events have not been seen. |
| Environment variables | All 23 `WARMLINK_*` names the template sets are read by the code (tested); the template uses `Ref`s to real resources for pool, client, bus, queue and secret ARNs. `WARMLINK_LOCATION_CALCULATOR` is read but not set (the routes API needs no calculator). |
| `sam local invoke` | **Not run**: it pulls a container image, which I treated as an unneeded install. |

## 3. Security findings

Full list: [aws-security.md](aws-security.md) (now 21 items). Changes in this phase:

| Item | Outcome |
|---|---|
| **Password recovery** | **Fixed.** The user pool allowed email recovery; `ForgotPassword` is a public Cognito call needing only the (non-secret) client id, so anyone holding it could make Cognito email reset codes to real users. Now `admin_only`, pinned by a test. |
| **Proxy trust / client IP** | **Hardened, with an unverified assumption.** After the origin-verify value passes, the address comes from `CloudFront-Viewer-Address` (now forwarded); the `X-Forwarded-For` counting remains as fallback. Both rest on CloudFront/API Gateway behaviour that must be confirmed on the first deployment (a limit-evasion risk, not an authentication bypass). |
| **Audit-log tamper evidence** | **Improved, not solved.** An hourly check verifies all three hash chains and raises an alarm. Still detectable-not-preventable; whole-tail rewrites with the head would verify cleanly; Object Lock streaming is the real fix and is not built. |
| **Officer MFA** | **Decision recorded, not implemented.** It cannot be switched on safely without code and UI (the sign-in flow would return a challenge the application cannot answer and lock officers out). **Not a blocker for a dev deployment with synthetic data; a blocker for real operational use and prod.** |
| **API Gateway authorisation** | **Reviewed; deliberately none.** A gateway JWT authorizer reads only an `Authorization` header and this app uses a cookie; public routes must stay open; every protected route is authorised in the application. The origin-verify check is inside the function, so direct calls still cost an invocation. A WAF is the remedy (parameter ready, off by default). |
| **IAM least privilege** | **Reviewed role by role** against the actual client calls: no gaps found, no unused write permission found (the API role also lacks `sqs:SendMessage`/`PutEvents`, correctly: nothing on that path sends). The audit deny uses `dynamodb:LeadingKeys`; it cannot be simulated offline. |
| **Public S3 / CloudFront origin / secrets** | Re-reviewed in the template and accepted by `cfn-lint`: all public-access blocks on, OAC, CloudFront-only bucket policy, secrets generated in the stack and referenced by ARN only. The `{{resolve:secretsmanager:<ARN>}}` dynamic reference in a CloudFront header is **unconfirmed** until deployed. |
| **Token handling** | Access token only, in an `HttpOnly; Secure; SameSite=Strict` cookie (verified on the emulator); 60-minute lifetime; no refresh flow; suspension takes effect on the next request because status is re-read. |

## 4. AWS API compatibility findings

Method: botocore's service models (the published API definitions) validated every request the code builds; moto (an **independent re-implementation, not AWS**) ran the code; botocore's `Stubber` fed responses shaped like the real output models. Tool: `tools/validate_sdk_contracts.py`. **No claim of real AWS integration is made.**

| Service | Finding |
|---|---|
| **EventBridge → SQS** | **Real bug found and fixed.** A rule delivers EventBridge's wrapper, not our envelope; consumers validate the envelope, so every real event would have failed and ended in the dead-letter queue. The in-memory bus had hidden this. Fixed twice over: the rule target passes `InputPath: $.detail` and `events.unwrap` accepts the wrapper; dedup uses our own event id. The emulator delivers the wrapper (it ignores `InputPath`), which is the case the unwrap handles. |
| **Amazon Location** | **Contract checked and parser corrected.** Request members, travel-mode enums and the response fields `Routes[].Summary.Distance` (metres) and `.Duration` (seconds) are as the model defines. A fallback that used invented names (`Overall`, `TravelOnlySummary`) was replaced by the real per-leg fields. Wording corrected: the service's traffic default is unconfirmed, so the label says "not a live-traffic prediction" (not "no traffic"). Real coverage, ARN and quotas still need a real call. |
| **DynamoDB** | Table created **from the template's own definition** in the emulator; **244 repository tests pass through the real `DynamoTable`** code (7 inapplicable: they use `MemoryTable` fault injection; 6 harness artefacts: assertions that "boto3 was never imported" are false inside that tool). One concurrency test failed first; the cause was the emulator's non-atomic transaction rollback (read from its source), not our conditions: with writes serialised, as DynamoDB guarantees, it passes. **`ClientRequestToken` replay cannot be tested** (the emulator does not implement it). Transactional writes cost double: fixed in the cost model. |
| **Cognito** | Emulated: create user, permanent password, group, `AdminInitiateAuth`, RS256 verification of the emulator's tokens, suspension disables the user. Request shapes of `AdminInitiateAuth`, `ForgotPassword`, `ConfirmForgotPassword`, `ChangePassword` validated against the model. Real Cognito token claims and error codes unverified. |
| **SQS, Secrets Manager** | Emulated send/receive/duplicate delivery; secrets are plain strings, matching what `GenerateSecretString` creates. |
| **Bedrock Converse** | Request valid against the model; a Converse-shaped answer parses; extra keys such as `approve` are dropped. **No model was invoked.** |
| **SES, SNS** | Request builders valid against the models; sent nothing (stubbed). The template grants no permission to send. |

## 5. Test results

| Check | Result |
|---|---|
| Full unit suite | **1,266 tests, 0 failures, 0 errors, 23 skipped** (Phase 5C: 1,252; **+14 new**: events unwrap, viewer-address, audit-chain verification, three template checks, eight bootstrap-command tests). The 23 skips are the same pending/opt-in tests as the baseline, not passes. |
| AWS-specific unit tests | All pass, including the new ones. |
| SDK contract tool (validation venv) | **48 checks passed, 0 failed, 8 skipped** (7 fault-injection tests the emulator cannot offer; 1 token-replay check needing real DynamoDB), 6 not applicable; socket guard: **0** attempts to reach a non-loopback address. |
| Browser suites | `browser_phase5b1` 189/189 and `browser_phase5b2` 91/91 on the first run. **`browser_check`, `browser_routes` and `browser_demo` crashed on their first run** (a connection reset, a failed screenshot, a page that did not render; no assertion had failed apart from two that follow the blank page), while the machine had about 2.5 of 16 GB of memory free. **Re-run one at a time: 484/484, 108/108 and 77/77**, identical to the baseline. I could not identify the cause of the first failure and have not proven it was memory; the web code did not change in this phase, and the passes on re-run are real. |
| Local Demo and Live modes | Unchanged: `run.py` and `web/` were not touched in 5D.1; the browser suites exercise a Demo server and the officer, supplier and volunteer screens, and `tests.test_phase55b` covers `run.build`. |
| `tests.test_repository_ready` | 14 tests OK with the new docs and tools (no personal paths, no secrets). |

## 6. Remaining blockers

**Before a controlled dev deployment (owner decisions and prerequisites):**
1. An AWS account, a dev-only identity, an approved Region and spending ceiling; the budget stack created first.
2. A way to run the three AWS CLI steps (install the AWS CLI v2, which needs administrator rights, or use `pip install awscli` in the validation environment, or a small boto3 script).
3. A possible CloudFront account verification on a new account (outside our control).
4. Approval to create the first duty officer with `tools/aws_bootstrap_officer.py` (new this phase; tested only on fakes and the emulator).

**Unknowns only a deployment can answer (each is a likely source of first-deploy errors):** CloudFormation actually creating all 64 resources; `OriginRequestPolicy` accepting `Content-Type` and `CloudFront-Viewer-Address`; the dynamic secret reference in the CloudFront header; whether API Gateway appends to `X-Forwarded-For` and CloudFront overwrites a spoofed viewer header; IAM sufficiency (an under-privileged role fails only at runtime) and the `LeadingKeys` deny; `ClientRequestToken` replay; the Lambda runtime's boto3 version; real Cognito claims; cold-start time.

**Before real operational data or prod:** officer MFA; a WAF decision; the Object Lock audit stream decision; a refresh-token and password-recovery design. These do not block a dev deployment with synthetic data.

## 7. Estimated deployment costs

From `tools/aws_cost_model.py` (unit prices from memory, **not fetched**; check before relying on them; details and assumptions in [aws-cost-estimate.md](aws-cost-estimate.md)). The model was corrected this phase (DynamoDB transactional writes cost two units per KB; 14 alarms; 13 metric names; 19,440 scheduled invocations).

| Case | USD per month |
|---|---|
| **Dev stack created and left idle** (schedules on, nobody using it) | **about 2.66** |
| Small demo (60k requests) | about 3.28 (range at half to double the volume: 3 to 4) |
| Moderate testing (1M requests) | about 26.59 (15 to 50) |
| Larger operational (20M requests, WAF, route calculation on) | about 791.90 (382 to 1,805) |

Fixed whatever the use: about $2.50 (three secrets, alarms and metrics beyond the free allowance); WAF adds about $30 if switched on. **The largest line at scale is DynamoDB writes**, a direct consequence of keeping the board as one aggregate (measured: 25.7 KB compressed per save on the demo board, so about 52 write units; the 3.3 MB ceiling is roughly ten thousand pickups, so cost and write contention, not size, are the first limits). Not modelled: API Gateway data transfer to CloudFront; the retained table and bucket after a stack delete.

## 8. Exact next deployment commands

**Not run, and not to be run without your explicit approval.** The full, annotated sequence (budget, build, two-pass deploy, front end upload, first officer) is in [aws-deployment-plan.md](aws-deployment-plan.md#exact-commands-for-the-first-controlled-development-deployment-not-run). In outline, from the repository root:

```text
sam deploy --template-file infra/aws/budget.yaml --stack-name warmlink-budget ...            (1: budget first)
py -3.12 -X utf8 -B tools\build_lambda_package.py --out build\lambda --verify               (2: package)
sam build --template-file infra/aws/template.yaml
sam deploy --template-file .aws-sam/build/template.yaml --stack-name warmlink-dev ...       (3: first pass, PublicOrigin empty)
sam deploy ... PublicOrigin=<SiteUrl>                                                        (5: second pass)
aws s3 sync web s3://<FrontendBucketName> ...; aws cloudfront create-invalidation ...        (6: front end)
py -3.12 -X utf8 -B tools\aws_bootstrap_officer.py --i-am-authorised-to-write-to-aws         (7: first officer, interactive)
```

## 9. Is the project ready for a controlled AWS development deployment?

**Yes, conditionally: ready to be *deployed to a dev stack with synthetic data only*, once the prerequisites in section 6 are approved and provided.** Not ready for operational data or prod. The design now passes every check that can be done offline, and the offline checks have already caught real defects, which is the reason to expect the first real deployment to turn up more: section 6 lists the specific places to look. A first deployment should be treated as an experiment on a throwaway stack with the budget in place, a smoke-test list to run (including the proxy and IAM-simulator checks added in this phase), and the rollback plan open.

## Files changed in Phase 5D.1 (uncommitted)

**Modified:** `app/aws/events.py` (`unwrap`), `app/aws/lambda_handler.py` (viewer address, audit-chain check), `app/aws/observability.py` (metric name), `app/aws/routing_aws.py` (real response fields, honest wording), `infra/aws/template.yaml` (YAML fix, redundant dependency, `InputPath`, viewer-address header, admin-only recovery, audit alarm), `tools/aws_cost_model.py`, `tests/test_aws_adapters.py`, `test_aws_events.py`, `test_aws_infra.py`, `test_aws_lambda.py`, and the docs `aws-architecture.md`, `aws-cost-estimate.md`, `aws-deployment-plan.md`, `aws-local-testing.md`, `aws-security.md`, `aws-service-limitations.md`, `phase5C-report.md` (a pointer).
**New:** `tools/validate_sdk_contracts.py`, `tools/aws_bootstrap_officer.py`, `tests/test_aws_bootstrap.py`, this report.
