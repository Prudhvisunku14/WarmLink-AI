# Phase 5D.2 report: AWS account verification and safe deployment preparation

*Written for: the project owner, who decides whether and when a first development deployment is authorised.*

**Verdict: NOT READY for a controlled AWS development deployment, today.** The infrastructure, the tooling and the procedure are ready offline. What is missing is everything that needs *your* AWS identity: no AWS CLI and no credentials exist on this machine, so the account, plan, credits, budgets, permissions and quotas are **unverified**, and the budget and the IAM roles do not exist yet. Section 14 lists exactly what turns this into READY.

**Nothing was deployed, created, changed or billed.** No AWS API was called (there were no credentials). No push, no commit, no new branch. Phase 5D.1 is still HEAD (`a96778f`); the changes below are uncommitted.

## 1. AWS authentication readiness: NOT VERIFIED

No AWS CLI (`aws` is not on `PATH`), no `~/.aws`, no `AWS_*` variables. The recommended flow, `aws login` for an MFA-protected IAM user (short-lived credentials, no access keys), or IAM Identity Center only on a paid-plan account, is in [aws-account-readiness.md](aws-account-readiness.md) section 3. The AWS CLI v2 installer needs administrator approval; I did not install it.

## 2. Masked AWS account identity: NOT AVAILABLE

It needs credentials. `tools/aws_preflight.py` will print it as `********1234` with the identity type and region once you authorise read-only calls.

## 3. Selected AWS region: `ap-south-1` (Mumbai)

Amazon Location routes are listed for `ap-south-1` and **not** for `ap-south-2` (Hyderabad) in AWS's endpoint table (quota 100 requests a second). Other services are long-standing in Mumbai but were not individually re-verified from a fetched page. Reasoning, data residency, Bedrock caveats and pricing are in [aws-account-readiness.md](aws-account-readiness.md) section 5. No resource exists in any region.

## 4. AWS credits verification: NOT VERIFIED

Amount, expiry, eligible services and balance are unknown offline. Findings that matter (all from AWS documentation): a free-plan account (created from 15 July 2025) lasts six months, is limited to some services and **loses its credits at once if the account joins AWS Organizations**; promotional credits exclude AWS Marketplace by default (relevant to some Bedrock models); read-only `freetier:GetAccountPlanState` and `billing:GetCredits` exist and the preflight will try them. If they are refused, read Billing > Credits in the console and tell me the numbers.

## 5. Billing and budget readiness: NOT READY (defect found and fixed locally)

- **Defect:** the Phase 5C `budget.yaml` could not have warned anyone. AWS Budgets counts credits by default (so credit-funded spending stays near zero), and its tag filter sees nothing until the tag is activated (up to about two days, not retroactive).
- **Fix (local, tested):** gross usage measured (`IncludeCredit: false`, `IncludeRefund: false`), account-wide by default, optional tag filter, extra alerts at 20% and 100%. `cfn-lint` clean; two new tests.
- Not created. Recommended ceiling: **25 USD gross a month**, personal stop at 50 USD cumulative. A budget only emails; it stops nothing.
- Cost Explorer's API is billed per request, so no tool calls it.

## 6. IAM permission readiness: PROPOSED, NOT CREATED, NOT VERIFIED

- [deployer-caller-policy.proposal.json](../infra/aws/iam/deployer-caller-policy.proposal.json) (the person: change sets on `warmlink-*` stacks, pass one named role to CloudFormation, front-end upload, log reading, and a BOOTSTRAP ONLY section for the first officer; explicit denies on users, keys, roles, Bedrock, SES, Location, WAF, SNS publish, Cost Explorer).
- [cfn-service-role-policy.proposal.json](../infra/aws/iam/cfn-service-role-policy.proposal.json) and its [trust policy](../infra/aws/iam/cfn-service-role-trust.proposal.json) (CloudFormation only, scoped by the `warmlink-dev-` prefix; the exceptions with no name to scope by are listed).
- All 286 proposed action names were cross-checked against the botocore service models; this caught two invalid actions (`cloudformation:TagResource` / `UntagResource`), now removed. The remaining non-matches are valid permissions with no SDK operation (`iam:PassRole`, `logs:*LogDelivery`). **Sufficiency is not proven**: the first change set will name any missing action. Policy structure is tested (no wildcard action, no account numbers, one `PassRole` limited to CloudFormation).
- **Residual risk (finding 23):** the service role can create roles with any inline policy because the template sets no permissions boundary. Not a blocker for synthetic data; fix in Phase 5D.3.
- No IAM policy, user, role or key was created or modified.

## 7. SAM infrastructure readiness: READY offline

`cfn-lint` clean on `template.yaml` and `budget.yaml`; the infrastructure tests (40) pass; the Phase 5D.1 `sam validate --lint` and `sam build` results stand (the template is unchanged). Tooling verified: SAM CLI 1.175.0, cfn-lint 1.58.0, Python 3.12.9 (validation venv on D:). Not verifiable offline: that CloudFormation can create the 64 resources, CloudFront account verification, and IAM sufficiency.

## 8. Security review of the template, and blockers

Reviewed by reading `infra/aws/template.yaml` and the Phase 5D.1 evidence.

| Review item | Finding |
|---|---|
| Unexpected public resources | none: no Lambda function URL, no public bucket, no load balancer, no VPC; the HTTP API is public by design but refuses requests without the origin header |
| Excess IAM | four roles, no managed policies, no wildcard `Resource` in an Allow (tested); audit keys protected by a `LeadingKeys` deny (unverifiable offline: runbook step 9) |
| Public S3 | all four public-access blocks, bucket-owner-enforced, `GetObject` only for this distribution, TLS-only; retained on delete |
| CloudFront origin protection | origin access control for S3; `x-origin-verify` from a generated secret for the API; checked in the function |
| API Gateway authorisation | **no gateway authorizer, deliberately** (cookie authentication, public routes); every protected route is authorised in the application; throttle per route (dev 10 or 5 a second) |
| Lambda environment secrets | only Secrets Manager **ARNs**, never values |
| Deletion protection | table and bucket `Retain`; deletion protection on only for prod; dev stack deletable by design |
| Point-in-time recovery | enabled on the table |
| Log retention | set on all five log groups (dev 14 days) |
| EventBridge / SQS retries and DLQs | rule target retries 8; three DLQs with alarms; consumers idempotent; recommend-only |
| Security headers | response-headers policy (CSP, HSTS, X-Frame-Options, Referrer-Policy, Permissions-Policy): unverified on CloudFront |
| CORS | none configured: the site and API share one origin through CloudFront; cross-origin browser calls are not enabled |
| Rate-limit client-IP trust | preferred `CloudFront-Viewer-Address` after origin check; fallback assumption about API Gateway unverified (smoke test A6) |
| Audit-log integrity | tamper-evident, hourly verified and alarmed; not tamper-proof; no external anchor |
| Cognito role mapping | groups are a cache; the application's account record is authoritative; admin-only creation; recovery admin-only |
| Officer authentication and MFA | **no MFA** (security finding 19) |

**Blockers for real operational data or prod (not for a synthetic-data dev stack):** officer MFA, a WAF decision, an external audit anchor, the refresh-token and password-recovery design, a load test.
**Blockers for deployment itself:** none in the template. New this phase: the budget defect (fixed locally) and the service-role residual risk (documented).

## 9. Cost estimate and risks

Model totals (USD a month): small demo **3.28** (3 to 4), moderate testing **26.59** (15 to 50), larger **799.40** (384 to 1,822; was 791.90 before the CloudFront correction), idle **2.66**. Fixed about 2.50. These are estimates; Mumbai rates for DynamoDB, Lambda, API Gateway, CloudWatch and SQS were not visible on AWS's pages (US East rates were), and the Location route price could not be found. Full table, provenance and the runaway-cost list: [aws-cost-controls.md](aws-cost-controls.md). The main risk is a request flood: at the API throttle, about **0.50 USD an hour**, up to roughly 370 USD for a full month, with no WAF. Lower the dev throttle (the runbook uses 5 and 10).

## 10. Exact deployment commands (not executed)

[aws-deployment-runbook.md](aws-deployment-runbook.md): 17 steps, each command labelled READ-ONLY, LOCAL, CREATES, MODIFIES or DELETES, with stop conditions. The deployment itself is `sam deploy ... --no-execute-changeset` followed by a read of the change set (`describe-change-set`) and only then `execute-change-set`.

## 11. Smoke-test plan

[aws-smoke-test-plan.md](aws-smoke-test-plan.md): 12 infrastructure and security checks, the full workflow (citizen request to audit trail, 10 steps) and 13 negative tests (unauthorised, cross-role, cross-owner, invalid, replayed and expired OTP, duplicate pickup claim, concurrent inventory, invalid approval, repeated events, network failure, immediate suspension, last officer), each mapped to the local test that proves the same rule. OTP expiry (6 hours) and `ClientRequestToken` replay cannot be fully exercised and are listed as such. Synthetic data only; none was run.

## 12. Rollback plan

[aws-rollback-plan.md](aws-rollback-plan.md) (unchanged, still never exercised) and runbook step 17: schedules off, `delete-stack`, then deliberate removal of the retained table, bucket and user pool, and the leftover-charge table in [aws-cost-controls.md](aws-cost-controls.md) section 6. Immediate teardown triggers are listed.

## 13. Files created or modified (all uncommitted)

Created: `docs/phase5D2-report.md`, `docs/aws-account-readiness.md`, `docs/aws-deployment-runbook.md`, `docs/aws-cost-controls.md`, `docs/aws-smoke-test-plan.md`, `infra/aws/iam/deployer-caller-policy.proposal.json`, `infra/aws/iam/cfn-service-role-policy.proposal.json`, `infra/aws/iam/cfn-service-role-trust.proposal.json`, `tools/aws_preflight.py`, `tests/test_aws_preflight.py`.
Modified: `infra/aws/budget.yaml`, `tools/aws_cost_model.py` (CloudFront rates, provenance), `tools/validate_sdk_contracts.py` (+2 checks), `tests/test_aws_infra.py` (+2 tests), `docs/aws-cost-estimate.md`, `docs/aws-deployment-plan.md`, `docs/aws-security.md` (findings 22 to 24), `docs/aws-local-testing.md`.
Not touched: `app/`, `web/`, `run.py`, `infra/aws/template.yaml`, `.env.example`, all databases and `demo/`. No application behaviour changed.

### Verification run

| Check | Result |
|---|---|
| Unit modules: repository readiness, all `test_aws_*` (374 tests) | **374 passed, 0 failed** |
| `tools/validate_sdk_contracts.py stubbed` (real botocore models) | **22 passed, 0 failed, 0 skipped**; found one defect in the preflight tool before any real call (`GetCredits` requires `startDate`) |
| `cfn-lint` on `budget.yaml` and `template.yaml` | clean (exit 0) |
| IAM action names vs botocore (286) | 277 matched; 9 reviewed by hand (2 invalid removed, 7 valid) |
| Full regression suite and browser suites | **not rerun**: no application behaviour changed |
| Any AWS API call | **none** |

**Environment issue:** the `C:` drive reached 0 MB free during this phase, making shell output intermittently unreliable (it is the volume holding Claude Code's own temporary files; all my scratch work is on `D:`). Nothing here caused it, I deleted nothing to make room, and it needs your attention.

## 14. Final recommendation: NOT READY

It becomes **READY for a controlled development deployment with synthetic data** when you have done, and told me, these (none is something I can do without you):

1. Confirmed the account plan, the credit balance, expiry and eligible services (section 4).
2. Authorised the AWS CLI v2 install (administrator approval) or installed it, and signed in with `aws login` as an MFA-protected IAM user (not root).
3. Reviewed and created the two IAM policies and the `warmlink-cfn-deploy` role (section 6).
4. Approved the read-only preflight, and it shows no blocker.
5. Approved the budget stack (25 USD, your email), and received a test alert.
6. Said explicitly: deploy account X to `ap-south-1`, ceiling 25 USD, synthetic data only.

Then Phase 5D.3 follows the runbook, one stage at a time, with your approval before each CREATES step.

## What I did not do

No `sam deploy`, no CloudFormation stack, change set or resource, no IAM change, no budget created or changed, no Bedrock or Location activation, no email or SMS, no user migration, no operational data upload, no push, no branch or repository, no commit, no install of the AWS CLI.
