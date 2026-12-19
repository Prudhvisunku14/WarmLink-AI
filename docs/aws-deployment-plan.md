# AWS deployment plan (for Phase 5D, not executed)

*Written for: the project owner, who must approve each step, and the engineer who will run it.*

**Nothing in this plan has been run.** It is a proposal for Phase 5D. Each stage ends with a stop for the owner's approval. Do not start Stage 1 without an explicit instruction naming the AWS account, the region and the spending ceiling.

## Prerequisites that need the owner (not obtainable by the code)

| Need | Why | Notes |
|---|---|---|
| An AWS account and an IAM identity for deployment, scoped to this project | Nothing can be created without it | Prefer a short-lived role over long-lived keys. Never put keys in the repository, `.env` files or chat. |
| Approved region (default `ap-south-1`) and monthly ceiling | Cost control | See [aws-cost-estimate.md](aws-cost-estimate.md). |
| A budget created first from `infra/aws/budget.yaml` | Early cost warning | Needs an email address for `NotifyEmail`; the `Project` tag must be activated as a cost-allocation tag. |
| `cfn-lint` and AWS SAM CLI installed | Template validation and deployment | Neither was available to Phase 5C. |
| A decision on the first duty officer | The first account cannot come from the repository | The owner creates it with `AdminCreateUser` and a temporary password they choose. No local account is copied. |
| Optional, each separately approved: SES sender identity, Bedrock model access, Amazon Location route calculator, WAF web ACL | Each is paid or needs an account-level grant | Off by default; the code refuses to use them without their own switches. |

## Stages

**Stage 0: validate offline (no AWS).** `cfn-lint infra/aws/template.yaml infra/aws/budget.yaml`; `sam validate --lint`; fix findings; re-run the unit suite. Exit: both linters clean.

**Stage 1: budget and guardrails.** Create the budget stack from `budget.yaml`. Confirm the alert email by sending a test through the console. Exit: budget visible, subscription confirmed.

**Stage 2: package.** Build into a new empty folder: `py -3.12 -X utf8 -B tools/build_lambda_package.py --out <new empty folder> --verify`. Check the reported size (about 1.3 MB). Exit: `--verify` passes.

**Stage 3: dev stack, first pass.** `sam deploy` with `infra/aws/parameters-dev.json` (`PublicOrigin` empty, `SchedulesEnabled=false`, `LocationEnabled=false`, no Bedrock model). Read the outputs. Expect: state-changing requests refused (fail-closed). Exit: stack `CREATE_COMPLETE`; if it fails, see [aws-rollback-plan.md](aws-rollback-plan.md).

**Stage 4: dev stack, second pass.** Set `PublicOrigin` to the CloudFront domain from the outputs and redeploy. Upload the `web/` files to the bucket (`Cache-Control: no-cache` for HTML and `runtime-config.js`; long caching for hashed assets if introduced). Invalidate the distribution. Exit: the home page loads over https.

**Stage 5: smoke tests on real AWS** (these are the first real tests; record each as *real*):
1. `/api/public` reachable via CloudFront and **not** via the raw API Gateway URL (origin-verify works).
2. Sign-in as the owner-created officer; session cookie is `HttpOnly; Secure; SameSite=Strict`; `/api/auth/me` returns the officer.
3. A POST from a wrong origin is refused; a POST from the CloudFront origin succeeds.
4. Register a volunteer: the account stays pending and has **no** Cognito user until approval rules let it in.
5. Create a request; read it back; confirm the DynamoDB item exists and the board version advanced by one.
6. Two simultaneous claims: exactly one wins.
7. Audit `verify()` over the stream returns ok.
8. Throw an error deliberately in a dev-only way and confirm a structured log line with a correlation id and no personal data.
9. Confirm each alarm exists, the dashboard renders and the SNS subscription is confirmed.
10. Enable `SchedulesEnabled=true`; confirm one reconcile run and the outbox draining; confirm the DLQs stay empty.

**Stage 6: Phase 5D acceptance.** Re-run the browser checks against the deployed site (they currently start a local server; a parameter to target a URL would be added first). Report real results and any remaining skips separately.

**Stage 7: prod.** Only after owner approval, with the prod parameter file: prod requires https origins, protects the table and the bucket from deletion, and should enable the alarm email. Decide the open items in [aws-security.md](aws-security.md) first (officer MFA, WAF, audit streaming).

## Things deliberately **not** in this plan

- Migrating existing local users or passwords: not possible by copying hashes and not authorised. New people register normally; the owner re-creates the officers.
- Copying `live-counts.sqlite`, the demo folder or any local database to the cloud.
- Real emails or SMS, a Bedrock invocation, or route calculation, until each is approved on its own.

## Operating notes

- The dev stack should be **deleted when not in use**: the fixed charges are small but not zero ([aws-cost-estimate.md](aws-cost-estimate.md)). `DeletionPolicy: Retain` on the table and bucket means a stack delete leaves them behind; remove them by hand after confirming nothing is needed.
- Lambda concurrency in a new account can be as low as 10: sustained bursts will be throttled (and the throttle alarm will say so). Reserved concurrency was left out on purpose because it can fail a deployment in such accounts.
- The CloudFront-to-API shared value rotates only on redeploy.
