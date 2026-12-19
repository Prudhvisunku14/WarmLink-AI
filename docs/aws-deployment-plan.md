# AWS deployment plan (for Phase 5D, not executed)

*Written for: the project owner, who must approve each step, and the engineer who will run it.*

> **Phase 5D.2 note (2026-12-19):** the step-by-step, labelled procedure is now [aws-deployment-runbook.md](aws-deployment-runbook.md) (read-only versus creating commands, a change-set review before anything is created, a CloudFormation service role). Where the two differ, the runbook wins. The budget in this plan was corrected: it now measures gross usage (credits excluded) and no longer filters by tag, because both defects would have silenced its alerts.

**Nothing in this plan has been run.** It is a proposal for Phase 5D. Each stage ends with a stop for the owner's approval. Do not start Stage 1 without an explicit instruction naming the AWS account, the region and the spending ceiling.

## Prerequisites that need the owner (not obtainable by the code)

| Need | Why | Notes |
|---|---|---|
| An AWS account and an IAM identity for deployment, scoped to this project | Nothing can be created without it | Prefer a short-lived role over long-lived keys. Never put keys in the repository, `.env` files or chat. |
| Approved region (default `ap-south-1`) and monthly ceiling | Cost control | See [aws-cost-estimate.md](aws-cost-estimate.md). |
| A budget created first from `infra/aws/budget.yaml` | Early cost warning | Needs an email address for `NotifyEmail`. It counts gross usage (credits excluded) and watches the whole account; a `Project` tag filter is optional and works only after the tag is activated as a cost-allocation tag. |
| AWS SAM CLI and `cfn-lint` | Template validation and deployment | **Installed in an isolated virtual environment during Phase 5D.1** (SAM CLI 1.175.0, cfn-lint 1.58.0); the template passes both. |
| AWS CLI | Uploading the front end, invalidating CloudFront, creating the first officer | **Not installed.** v2 is an MSI installer that needs administrator rights (your approval); `pip install awscli` (v1) in the same virtual environment needs none. Alternative: do those three steps with a short boto3 script. |
| A new account may need CloudFront verification | CloudFront refuses new distributions in some new accounts until verified | Can block the first deployment; resolved by AWS Support, not by us. |
| A decision on the first duty officer | The first account cannot come from the repository | The owner creates it with `AdminCreateUser` and a temporary password they choose. No local account is copied. |
| Optional, each separately approved: SES sender identity, Bedrock model access, Amazon Location route calculator, WAF web ACL | Each is paid or needs an account-level grant | Off by default; the code refuses to use them without their own switches. |

## Stages

**Stage 0: validate offline (no AWS). Done in Phase 5D.1.** `cfn-lint` and `sam validate --lint` accept the template, `sam build` succeeds, the SDK contract checks pass. Re-run them (commands in [aws-local-testing.md](aws-local-testing.md#validation-tools-phase-5d1-an-isolated-virtual-environment)) before deploying if anything changed.

**Stage 1: budget and guardrails.** Create the budget stack from `budget.yaml`. Confirm the alert email by sending a test through the console. Exit: budget visible, subscription confirmed.

**Stage 2: package.** Build into a new empty folder: `py -3.12 -X utf8 -B tools/build_lambda_package.py --out <new empty folder> --verify`. Check the reported size (about 1.3 MB). Exit: `--verify` passes.

**Stage 3: dev stack, first pass.** `sam deploy` with `infra/aws/parameters-dev.json` (`PublicOrigin` empty, `SchedulesEnabled=false`, `LocationEnabled=false`, no Bedrock model). Read the outputs. Expect: state-changing requests refused (fail-closed). Exit: stack `CREATE_COMPLETE`; if it fails, see [aws-rollback-plan.md](aws-rollback-plan.md).

**Stage 4: dev stack, second pass.** Set `PublicOrigin` to the CloudFront domain from the outputs and redeploy. Upload the `web/` files to the bucket (`Cache-Control: no-cache` for HTML and `runtime-config.js`; long caching for hashed assets if introduced). Invalidate the distribution. Exit: the home page loads over https.

**Stage 5: smoke tests on real AWS** (these are the first real tests; record each as *real*):
1. `/api/public` reachable via CloudFront and **not** via the raw API Gateway URL (origin-verify works).
2. Sign-in as the owner-created officer; session cookie is `HttpOnly; Secure; SameSite=Strict`; `/api/auth/me` returns the officer.
3. A POST from a wrong origin is refused; a POST from the CloudFront origin succeeds.
3b. **Proxy checks (security finding 6).** Send a request through CloudFront with a forged `X-Forwarded-For: 1.2.3.4` and a forged `CloudFront-Viewer-Address: 1.2.3.4:1`; confirm in the logs (the viewer is never logged, so use a rate-limit probe: repeat failed sign-ins from one address and confirm the limit applies to *that* address regardless of the forged values).
3c. Run the IAM policy simulator for each role: `dynamodb:UpdateItem` on a key beginning `AUDIT#` must be denied; on `BOARD#live` allowed.
3d. Check the Lambda runtime's boto3 version before enabling Location or Bedrock.
4. Register a volunteer: the account stays pending and has **no** Cognito user until approval rules let it in.
5. Create a request; read it back; confirm the DynamoDB item exists and the board version advanced by one.
6. Two simultaneous claims: exactly one wins.
7. Audit `verify()` over the stream returns ok.
8. Throw an error deliberately in a dev-only way and confirm a structured log line with a correlation id and no personal data.
9. Confirm each alarm exists, the dashboard renders and the SNS subscription is confirmed.
10. Enable `SchedulesEnabled=true`; confirm one reconcile run and the outbox draining; confirm the DLQs stay empty.

**Stage 6: Phase 5D acceptance.** Re-run the browser checks against the deployed site (they currently start a local server; a parameter to target a URL would be added first). Report real results and any remaining skips separately.

**Stage 7: prod.** Only after owner approval, with the prod parameter file: prod requires https origins, protects the table and the bucket from deletion, and should enable the alarm email. Decide the open items in [aws-security.md](aws-security.md) first (officer MFA, WAF, audit streaming).

## Exact commands for the first controlled development deployment (NOT RUN)

PowerShell, from the repository root, with the validation virtual environment's `Scripts` folder on `PATH` (or call each tool by full path). `<profile>` is an AWS credentials profile the owner has created for a **dev-only** identity; nothing below reads or writes credentials.

```text
$env:SAM_CLI_TELEMETRY = "0"
$env:AWS_PROFILE = "<profile>"
$env:AWS_REGION  = "ap-south-1"

# 1  Budget first. NotifyEmail has no default. (Budgets is a global service; if CloudFormation refuses it in this Region, deploy the same file in us-east-1.)
sam deploy --template-file infra/aws/budget.yaml --stack-name warmlink-budget `
   --parameter-overrides NotifyEmail=<owner email> MonthlyLimitUsd=25 ProjectTag=warmlink --resolve-s3 --no-confirm-changeset

# 2  Build the package (this repository's builder), then the SAM build
py -3.12 -X utf8 -B tools\build_lambda_package.py --out build\lambda --verify
sam build --template-file infra/aws/template.yaml

# 3  First pass: PublicOrigin left empty, schedules off, Location and Bedrock off. Review the change set before confirming.
sam deploy --template-file .aws-sam/build/template.yaml --stack-name warmlink-dev --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND `
   --parameter-overrides Environment=dev ProjectName=warmlink CostCenter=hackathon PublicOrigin= LogRetentionDays=14 SchedulesEnabled=false `
   CloudFrontPriceClass=PriceClass_100 LocationEnabled=false ApiThrottleRate=10 ApiThrottleBurst=20 --resolve-s3 --confirm-changeset

# 4  Read the outputs (SiteUrl, FrontendBucketName, UserPoolId, TableName ...)
sam list stack-outputs --stack-name warmlink-dev

# 5  Second pass: the same command with PublicOrigin=<SiteUrl>

# 6  Front end: HTML and runtime-config.js uncached, everything else short-cached; then invalidate
aws s3 sync web s3://<FrontendBucketName> --delete --cache-control "max-age=300"
aws s3 cp web/index.html s3://<FrontendBucketName>/index.html --cache-control "no-cache"
aws s3 cp web/runtime-config.js s3://<FrontendBucketName>/runtime-config.js --cache-control "no-cache"
aws cloudfront create-invalidation --distribution-id <id> --paths "/*"

# 7  The first duty officer: interactive, password typed at a hidden prompt, nothing written to a file. Needs the stack's WARMLINK_* values in the environment
#    (take them from the stack outputs and the function's configuration; none is a secret) and the dev-only AWS profile above.
py -3.12 -X utf8 -B tools\aws_bootstrap_officer.py --i-am-authorised-to-write-to-aws
```

Step 7 uses `tools/aws_bootstrap_officer.py`, added in Phase 5D.1 because creating a Cognito user alone cannot work: the application keeps its own account record, which decides role and status. The command asks you to type the table name before it writes anything, refuses to run without a terminal or without the explicit flag, and was exercised only against fakes and the emulator.

## Things deliberately **not** in this plan

- Migrating existing local users or passwords: not possible by copying hashes and not authorised. New people register normally; the owner re-creates the officers.
- Copying `live-counts.sqlite`, the demo folder or any local database to the cloud.
- Real emails or SMS, a Bedrock invocation, or route calculation, until each is approved on its own.

## Operating notes

- The dev stack should be **deleted when not in use**: the fixed charges are small but not zero ([aws-cost-estimate.md](aws-cost-estimate.md)). `DeletionPolicy: Retain` on the table and bucket means a stack delete leaves them behind; remove them by hand after confirming nothing is needed.
- Lambda concurrency in a new account can be as low as 10: sustained bursts will be throttled (and the throttle alarm will say so). Reserved concurrency was left out on purpose because it can fail a deployment in such accounts.
- The CloudFront-to-API shared value rotates only on redeploy.
