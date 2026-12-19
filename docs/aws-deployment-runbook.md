# AWS first-deployment runbook (Phase 5D.2)

*Written for: the engineer who will run the first controlled development deployment, and the owner who approves each stage.*

**NOTHING IN THIS RUNBOOK HAS BEEN RUN.** It is the procedure for a later phase (5D.3). Do not start without an explicit instruction from the owner naming the account, the region (`ap-south-1`) and the spending ceiling (25 USD gross a month). Use **synthetic data only**. Every step ends with a stop condition: if it is not met, stop and report; do not continue.

Each command is labelled:

| Label | Meaning |
|---|---|
| **[LOCAL]** | runs on this machine only, touches nothing in AWS |
| **[READ-ONLY]** | calls AWS but cannot create, change or bill anything (apart from API request metering that is free for these calls) |
| **[CREATES]** | creates AWS resources or objects; needs the owner's explicit approval first |
| **[MODIFIES]** | changes existing AWS resources or data |
| **[DELETES]** | removes resources or data; needs approval; read the target first |

Conventions: PowerShell, repository root as the working directory, temporary files and build output on `D:`. Replace `<...>` values yourself; **never paste an access key, secret, token or password into any command or chat**. Do not paste the full output of a command that prints an account number or ARN back to anyone; the preflight tool masks them.

```text
$env:SAM_CLI_TELEMETRY = "0"
$env:TEMP = "D:\wl_tmp"; $env:TMP = "D:\wl_tmp"          # C: has been nearly full on this machine
$env:AWS_PROFILE = "warmlink-dev"
$env:AWS_REGION  = "ap-south-1"; $env:AWS_DEFAULT_REGION = "ap-south-1"
$venv = "D:\wl_venv_5d1\Scripts"                          # SAM CLI, cfn-lint, boto3
```

---

## 1. AWS identity verification

Goal: know exactly who you are, as which kind of identity, in which account, before anything else.

```text
# [READ-ONLY] sign in (browser, short-lived credentials, no keys); see aws-account-readiness.md section 3
aws login --profile warmlink-dev

# [READ-ONLY] masked identity, plan, credits, budgets, limits, name clashes, simulated permissions
& "$venv\python.exe" -X utf8 -B tools\aws_preflight.py --i-authorise-read-only-aws-calls --profile warmlink-dev --region ap-south-1
```

If you prefer the raw CLI, `aws sts get-caller-identity` prints the full account number: run it for yourself, never paste it.

**Stop if:** the identity is the root user; credentials are long-lived `AKIA...` keys you did not intend; the account is not the one the owner named.

## 2. Region selection

`ap-south-1` (Mumbai); the reasoning is in [aws-account-readiness.md](aws-account-readiness.md) section 5. Pin it three ways so no command falls back to another region: the `AWS_REGION` variable above, `--region ap-south-1` on every `sam` and `aws` command below, and the profile's own region.

```text
# [READ-ONLY] confirm the profile's region (prints one word)
aws configure get region --profile warmlink-dev
```

**Stop if:** it prints anything other than `ap-south-1`.

## 3. Credit and billing verification

The owner reads these in the console and reports the numbers (the preflight tries the API but may not be permitted): account plan and expiry, credit balance and end date, **which services each credit covers**, payment method on file, whether any budget exists and whether it counts credits. See [aws-account-readiness.md](aws-account-readiness.md) section 4.

**Stop if:** the credits do not list the services in use (CloudFront, Lambda, DynamoDB, API Gateway, Cognito); the plan is Free and about to expire; there is no payment method and the owner has not accepted that.

## 4. Deployment-role permissions

The owner creates, in the console and after reviewing, **once**:

1. the customer-managed policy from `infra/aws/iam/deployer-caller-policy.proposal.json` (placeholders replaced);
2. the role `warmlink-cfn-deploy`, trust policy from `cfn-service-role-trust.proposal.json`, permissions from `cfn-service-role-policy.proposal.json`;
3. both attached as described in [aws-account-readiness.md](aws-account-readiness.md) sections 3 and 6.

```text
# [READ-ONLY] the service role exists, and CloudFormation (only) may assume it
aws iam get-role --role-name warmlink-cfn-deploy --query "Role.AssumeRolePolicyDocument"

# [READ-ONLY] simulate the person's permissions (already part of step 1's preflight)
& "$venv\python.exe" -X utf8 -B tools\aws_preflight.py --i-authorise-read-only-aws-calls --profile warmlink-dev --region ap-south-1
```

**Stop if:** the simulation reports denied actions you expected to be allowed; anything allows `iam:CreateUser`, `iam:CreateAccessKey` or a wildcard action to the person.

## 5. Spending alerts (before any application resource)

```text
# [LOCAL] the template must still pass before it is used
& "$venv\cfn-lint.exe" infra\aws\budget.yaml

# [CREATES] one AWS Budget and the SAM artifact bucket stack (aws-sam-cli-managed-default, first run only)
sam deploy --template-file infra\aws\budget.yaml --stack-name warmlink-budget --region ap-south-1 `
   --role-arn arn:aws:iam::<ACCOUNT_ID>:role/warmlink-cfn-deploy --resolve-s3 --no-confirm-changeset `
   --parameter-overrides NotifyEmail=<owner email> MonthlyLimitUsd=25 ProjectTag=warmlink
# AWS Budgets is a global service. If CloudFormation refuses AWS::Budgets::Budget in ap-south-1, deploy the same file with --region us-east-1.

# [READ-ONLY] confirm the budget exists and counts GROSS usage (IncludeCredit false)
aws budgets describe-budgets --account-id <ACCOUNT_ID> --query "Budgets[].[BudgetName,CostTypes.IncludeCredit,BudgetLimit.Amount]"
```

Then confirm an alert can actually reach you: check the console budget page for the subscription state, and wait for or request a test notification. Set a calendar reminder to read the Bills page tomorrow.

**Stop if:** `IncludeCredit` is `true`; no email arrives; the budget filter shows a tag you have not activated.

## 6. CloudFormation change-set review

Build locally first; no AWS involved until the change set.

```text
# [LOCAL] offline validation, all must pass
& "$venv\cfn-lint.exe" infra\aws\template.yaml
& "$venv\sam.exe" validate --lint --template-file infra\aws\template.yaml --region ap-south-1
py -3.12 -X utf8 -B -m unittest tests.test_aws_infra tests.test_aws_preflight tests.test_repository_ready

# [LOCAL] Lambda package, into new empty folders on D:
py -3.12 -X utf8 -B tools\build_lambda_package.py --out D:\wl_build\lambda --verify
& "$venv\sam.exe" build --template-file infra\aws\template.yaml --build-dir D:\wl_build\sam

# [CREATES] a CHANGE SET only (SAM also leaves an empty stack in REVIEW_IN_PROGRESS); no application resource is created yet
sam deploy --template-file D:\wl_build\sam\template.yaml --stack-name warmlink-dev --region ap-south-1 `
   --role-arn arn:aws:iam::<ACCOUNT_ID>:role/warmlink-cfn-deploy --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND --resolve-s3 `
   --no-execute-changeset `
   --parameter-overrides Environment=dev ProjectName=warmlink CostCenter=hackathon PublicOrigin= LogRetentionDays=14 SchedulesEnabled=false `
   CloudFrontPriceClass=PriceClass_100 LocationEnabled=false ApiThrottleRate=5 ApiThrottleBurst=10 AlarmEmail=<owner email>

# [READ-ONLY] read the plan. The change set name is printed by the command above.
aws cloudformation describe-change-set --stack-name warmlink-dev --change-set-name <name> --region ap-south-1 `
   --query "Changes[].ResourceChange.[Action,LogicalResourceId,ResourceType]" --output table
```

**Review checklist (read every line of the table):**

- Every action is `Add`. Nothing `Modify`, `Remove` or `Replace`.
- Exactly four `AWS::IAM::Role`. No other IAM type.
- Exactly one each of `AWS::DynamoDB::Table`, `AWS::Cognito::UserPool`, `AWS::S3::Bucket`, `AWS::CloudFront::Distribution`.
- **None** of: `AWS::WAFv2::*`, `AWS::EC2::*` (VPC, NAT, EIP), `AWS::RDS::*`, `AWS::Kinesis::*`, `AWS::OpenSearch*`, `AWS::KMS::Key`, `AWS::ElasticLoadBalancingV2::*`, `AWS::Route53::*`, any Bedrock, Location, SES resource.
- About 64 template resources plus a few SAM-generated ones (the HTTP API stage and permissions).
- Four schedule rules present and `State: DISABLED` (SchedulesEnabled=false).
- 14 alarms, one dashboard, one SNS topic with one subscription (`AlarmEmail`).

**Stop if:** any item differs. Do not execute a change set you have not read. `ApiThrottleRate=5` / `Burst=10` is a deliberate tightening of `parameters-dev.json` (see [aws-cost-controls.md](aws-cost-controls.md) section 3).

## 7. SAM deployment: first pass

```text
# [CREATES] about 64 resources: the actual deployment. Needs the owner's explicit go-ahead.
aws cloudformation execute-change-set --stack-name warmlink-dev --change-set-name <name> --region ap-south-1
aws cloudformation wait stack-create-complete --stack-name warmlink-dev --region ap-south-1     # CloudFront can take 5 to 15 minutes

# [READ-ONLY] outputs: SiteUrl, FrontendBucketName, UserPoolId, UserPoolClientId, TableName, EventBusName, DashboardName
aws cloudformation describe-stacks --stack-name warmlink-dev --region ap-south-1 --query "Stacks[0].Outputs" --output table

# [READ-ONLY] if it failed: the first failed event names the cause (and often the missing IAM action)
aws cloudformation describe-stack-events --stack-name warmlink-dev --region ap-south-1 `
   --query "StackEvents[?contains(ResourceStatus,'FAILED')].[LogicalResourceId,ResourceStatusReason]" --output table
```

Possible first-failure causes, in likelihood order: a missing IAM action in the service role (add it to the proposal and the role, and retry); the CloudFront account-verification block for new accounts (an AWS Support matter, not a code one); the dynamic secret reference in the CloudFront origin header; the origin request policy header list. If it fails the first time, follow [aws-rollback-plan.md](aws-rollback-plan.md): a stack in `ROLLBACK_COMPLETE` cannot be updated and must be deleted before retrying.

**Stop if:** the stack is not `CREATE_COMPLETE`.

### Second pass: PublicOrigin

State-changing requests are refused until `PublicOrigin` is set (fail closed, by design).

```text
# [MODIFIES] same command as step 6 with PublicOrigin=<SiteUrl output>, again with --no-execute-changeset; read the change set (only the Lambda environment and the CloudFront origin header should change), then:
aws cloudformation execute-change-set --stack-name warmlink-dev --change-set-name <name> --region ap-south-1
aws cloudformation wait stack-update-complete --stack-name warmlink-dev --region ap-south-1
```

## 8. Lambda and API Gateway health checks

```text
# [READ-ONLY] function configuration: runtime python3.12, arm64, 1024 MB, state Successful
aws lambda get-function-configuration --function-name warmlink-dev-api --region ap-south-1 `
   --query "[Runtime,Architectures[0],MemorySize,Timeout,LastUpdateStatus,State]"

# [READ-ONLY] the public landing endpoint through CloudFront: expect 200
curl.exe -s -o NUL -w "%{http_code}\n" https://<SiteUrl host>/api/public

# [READ-ONLY] the RAW API Gateway address must be refused without the origin header: expect 403
$api = aws apigatewayv2 get-apis --region ap-south-1 --query "Items[?contains(Name,'warmlink-dev')].ApiEndpoint | [0]" --output text
curl.exe -s -o NUL -w "%{http_code}\n" "$api/api/public"

# [READ-ONLY] the Lambda runtime's boto3 version (security finding: needed before enabling Location or Bedrock). Look at the first log line or INIT_REPORT.
aws logs tail /aws/lambda/warmlink-dev-api --since 15m --region ap-south-1
```

**Stop if:** CloudFront returns anything but 200; the raw API returns 200 (origin protection failed, a **security blocker**: tear the stack down); the log shows an import error or a configuration error.

## 9. DynamoDB integration tests

The local suite proved the table code against an emulator; this step proves it against the real service. Read-only checks first, then the workload in steps 11 to 15 is the integration test.

```text
# [READ-ONLY] table settings: on-demand, TTL on attribute ttl, PITR enabled, two GSIs
aws dynamodb describe-table --table-name warmlink-dev-data --region ap-south-1 `
   --query "Table.[BillingModeSummary.BillingMode,GlobalSecondaryIndexes[].IndexName,DeletionProtectionEnabled]"
aws dynamodb describe-continuous-backups --table-name warmlink-dev-data --region ap-south-1 --query "ContinuousBackupsDescription.PointInTimeRecoveryDescription.PointInTimeRecoveryStatus"
aws dynamodb describe-time-to-live --table-name warmlink-dev-data --region ap-south-1

# [READ-ONLY] security finding 20: the application roles must be DENIED update/delete on audit keys and ALLOWED on the board
aws iam simulate-principal-policy --policy-source-arn <API function role ARN> --region ap-south-1 `
   --action-names dynamodb:UpdateItem dynamodb:DeleteItem --resource-arns <table ARN> `
   --context-entries "ContextKeyName=dynamodb:LeadingKeys,ContextKeyValues=AUDIT#auth,ContextKeyType=stringList" `
   --query "EvaluationResults[].[EvalActionName,EvalDecision]" --output table
#   expect implicitDeny/explicitDeny for both. Repeat with ContextKeyValues=BOARD#live: expect allowed.
```

**Stop if:** PITR is not `ENABLED`; the audit keys are updatable by the application role (a **security blocker**).

## 10. Cognito authentication

```text
# [READ-ONLY] MFA state, recovery and admin-only creation (expect recovery admin_only and AllowAdminCreateUserOnly true)
aws cognito-idp describe-user-pool --user-pool-id <UserPoolId> --region ap-south-1 `
   --query "UserPool.[MfaConfiguration,AccountRecoverySetting,AdminCreateUserConfig.AllowAdminCreateUserOnly,DeletionProtection]"
aws cognito-idp list-groups --user-pool-id <UserPoolId> --region ap-south-1 --query "Groups[].GroupName"
```

Expect three groups (duty officer, supplier, volunteer), MFA `OFF` (recorded security finding 19: acceptable for synthetic data only, a **blocker for real data**), recovery `admin_only`.

## 11. First Duty Officer bootstrap

Creates **one** account record (DynamoDB), **one** Cognito user and the group membership, plus one audit entry. Sends no email.

```text
# [READ-ONLY] load the stack's own configuration into this shell. These are identifiers and secret ARNs, not secrets.
$vars = aws lambda get-function-configuration --function-name warmlink-dev-api --region ap-south-1 --query "Environment.Variables" | ConvertFrom-Json
$vars.PSObject.Properties | ForEach-Object { Set-Item -Path "Env:$($_.Name)" -Value $_.Value }

# [CREATES] interactive: you type the table name to confirm, then a password at a hidden prompt (use a unique password you generate; never reuse or share it)
& "$venv\python.exe" -X utf8 -B tools\aws_bootstrap_officer.py --i-am-authorised-to-write-to-aws
```

Attach the BOOTSTRAP ONLY statements of the caller policy for this step and **detach them afterwards**. Do not run the tool twice.

**Stop if:** the tool errors; sign-in at the site fails after it reports success.

## 12. CloudFront and front-end verification

```text
# [MODIFIES] upload the static front end (bucket name from the stack outputs)
aws s3 sync web s3://<FrontendBucketName> --delete --cache-control "max-age=300" --region ap-south-1
aws s3 cp web\index.html s3://<FrontendBucketName>/index.html --cache-control "no-cache" --region ap-south-1
aws s3 cp web\runtime-config.js s3://<FrontendBucketName>/runtime-config.js --cache-control "no-cache" --region ap-south-1

# [MODIFIES] invalidate the cache (the first 1,000 paths a month are free)
aws cloudfront create-invalidation --distribution-id <id> --paths "/*"

# [READ-ONLY] the site, and the security headers it must send: HSTS, CSP, X-Frame-Options DENY, Referrer-Policy, Permissions-Policy
curl.exe -sI https://<SiteUrl host>/

# [READ-ONLY] the bucket must NOT be reachable directly: expect 403
curl.exe -s -o NUL -w "%{http_code}\n" https://<FrontendBucketName>.s3.ap-south-1.amazonaws.com/index.html
aws s3api get-public-access-block --bucket <FrontendBucketName> --region ap-south-1
```

Then open the site in a browser and check: the page loads over https, a sign-in as the officer works, the session cookie is `HttpOnly; Secure; SameSite=Strict`, and the browser console shows no CSP violation.

**Stop if:** a header is missing; the bucket answers 200 directly (**blocker**); `runtime-config.js` is cached.

## 13 to 15. Workflow, approvals, OTP and inventory

Run [aws-smoke-test-plan.md](aws-smoke-test-plan.md) in order. It covers supplier and volunteer flows (step 13), the approval engine (step 14) and OTP handover, delivery and inventory reconciliation (step 15), each with its negative tests. Synthetic data only; every test is recorded as *real AWS*, with failures reported as they are.

## 16. CloudWatch monitoring

```text
# [READ-ONLY] every alarm exists and none is in ALARM after the tests (INSUFFICIENT_DATA is normal for treat-missing-as-not-breaching alarms)
aws cloudwatch describe-alarms --alarm-name-prefix warmlink-dev --region ap-south-1 --query "MetricAlarms[].[AlarmName,StateValue]" --output table

# [READ-ONLY] the alarm email subscription is CONFIRMED (not PendingConfirmation)
aws sns list-subscriptions-by-topic --topic-arn <alarm topic ARN> --region ap-south-1 --query "Subscriptions[].SubscriptionArn"

# [READ-ONLY] the three dead-letter queues are empty
aws sqs get-queue-attributes --queue-url <EventDlqUrl> --attribute-names ApproximateNumberOfMessages --region ap-south-1

# [READ-ONLY] logs contain a correlation id and NO personal data (read a sample yourself)
aws logs tail /aws/lambda/warmlink-dev-api --since 30m --region ap-south-1

# [MODIFIES] only after the smoke tests pass: switch the schedules on and watch one cycle (reconcile and relay run every 5 minutes)
#   re-run step 6 and 7 with SchedulesEnabled=true, reading the change set first.
```

Read the dashboard (`DashboardName` output) in the console. Check the budget and the Bills page for any non-zero line.

**Stop if:** a DLQ has messages; the subscription is pending; a log line contains an email address, phone number, token or coordinate pair.

## 17. Rollback and cleanup

Principles are in [aws-rollback-plan.md](aws-rollback-plan.md): the local application is never modified and remains the fallback.

```text
# [MODIFIES] stop event traffic without deleting anything: schedules off
#   re-run step 6 and 7 with SchedulesEnabled=false

# [DELETES] remove the application stack. Read first: the table, bucket and user pool are RETAINED by design.
aws cloudformation delete-stack --stack-name warmlink-dev --region ap-south-1
aws cloudformation wait stack-delete-complete --stack-name warmlink-dev --region ap-south-1

# [READ-ONLY] what is left behind, to delete by hand once you are sure (data loss: the dev table holds only synthetic data)
aws dynamodb list-tables --region ap-south-1 --query "TableNames[?starts_with(@,'warmlink-')]"
aws s3api list-buckets --query "Buckets[?starts_with(Name,'warmlink-dev-')].Name"
aws cognito-idp list-user-pools --max-results 20 --region ap-south-1 --query "UserPools[?starts_with(Name,'warmlink-')].Name"
aws secretsmanager list-secrets --region ap-south-1 --query "SecretList[?starts_with(Name,'warmlink-dev-')].[Name,DeletedDate]"

# [DELETES] each only after you have read its name above; the bucket needs every object VERSION removed first (use the console's Empty button)
aws dynamodb delete-table --table-name warmlink-dev-data --region ap-south-1
aws cognito-idp delete-user-pool --user-pool-id <UserPoolId> --region ap-south-1
aws s3api delete-bucket --bucket <FrontendBucketName> --region ap-south-1
```

Finally, delete the `warmlink-budget` stack and the `aws-sam-cli-managed-default` stack only if you are finished with AWS for now, and read the Bills page the next day. [aws-cost-controls.md](aws-cost-controls.md) section 6 lists each charge that can survive deletion.

**Unplanned rollback triggers (act immediately):** the raw API URL serves content without the origin header; the bucket is publicly readable; an audit key is updatable by an application role; a log shows a secret or personal data; spend alerts at 50% in the first day. Tear the stack down first, investigate afterwards.
