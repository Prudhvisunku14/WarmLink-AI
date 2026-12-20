# AWS demonstration deployment (Winter Hacks 2026)

*Written for: the project owner, who deploys, rehearses and cleans up the AWS demonstration.*

**Recommended template: [`infra/aws/demo/template.yaml`](../infra/aws/demo/template.yaml).** It is small on purpose: one DynamoDB table, one Lambda function, one log group and one optional policy. The 64-resource design in [`infra/aws/template.yaml`](../infra/aws/template.yaml) is the larger production-style design, was **never deployed** and is not needed for the demonstration. The root [`template.yaml`](../template.yaml) is the original Phase 1 prototype (a private Lambda with a small table) and is **legacy**.

## What AWS is used for

| AWS service | What it does in WarmLink | Where in the code |
|---|---|---|
| **Amazon DynamoDB** | Stores the **simulated** relief board: supplier blanket inventory, shelter requirements, pickups, claims, handovers, receipts and the activity log. Every Duty Officer, Supplier and Volunteer action runs the unchanged business rules and is committed with one conditional `TransactWriteItems` on the board revision. The screens are read back from DynamoDB. | [`app/aws/demo_board.py`](../app/aws/demo_board.py), [`app/aws/board_store.py`](../app/aws/board_store.py), [`app/aws/tables.py`](../app/aws/tables.py) |
| **AWS Lambda** | `warmlink-demo-audit` reads the stored board, verifies its SHA-256, runs the application's own inventory and delivery rules (`invariants.check`, `plan.numbers`) and writes its verdict back to DynamoDB. Started by the Duty Officer's **Run audit in AWS Lambda** button. | [`app/aws/audit_lambda.py`](../app/aws/audit_lambda.py) |
| **Amazon CloudWatch Logs** | The Lambda's log group, 7-day retention. | template |
| **AWS IAM** | The Lambda role may read `BOARD#demo` and `AUDIT#demo` and write `AUDIT#demo` only (condition on `dynamodb:LeadingKeys`). One optional customer-managed policy for the person running the app. | template |
| **AWS CloudFormation / SAM CLI** | Creates the above; `sam validate --lint`, `sam build` and `sam local invoke` were run (see the evidence below). | `infra/aws/demo/template.yaml` |

Not used and not created: API Gateway, Cognito, CloudFront, S3 website, VPC, Bedrock, SES, SNS, EventBridge, SQS, Secrets Manager. **The web application itself is not hosted in AWS**: it runs on the presenter's computer and talks to AWS.

## What stays local

Sign-in accounts, incoming citizen reports and approval records of the demonstration stay in the local, simulated SQLite files under `demo/`. Only the operational board (and the public shelter/weather context it was seeded with) lives in DynamoDB.

## Isolation of the simulated data

* The table name must start with `warmlink-demo` and end with `-data` (the template parameter, and the application, both refuse anything else).
* Board records use the key `BOARD#demo`; audit verdicts use `AUDIT#demo`. A development or production table can never be opened by this mode.
* Every record is labelled `SIMULATED relief data`; the screens say so.

## Cost (honest estimate, not a bill)

DynamoDB on-demand billing has no idle charge beyond storage (the board is about 25 KB; a few cents a year even at full price), reads and writes are billed per request (a demonstration is thousands of requests, i.e. fractions of a cent). Lambda: a handful of invocations, inside the free tier. CloudWatch Logs: kilobytes, 7-day retention. SAM's own artifact bucket (`aws-sam-cli-managed-default-*`) holds the packaged function (a few MB). Nothing is provisioned, so nothing runs up a bill while idle. Check the Billing console yourself: these figures are estimates and the Mumbai prices were not re-fetched for this document.

## Deploy

Prerequisites: an AWS account you own, **not** the root user; a CLI sign-in (`aws login`, `aws configure sso` or an `AWS_PROFILE`); `pip install aws-sam-cli boto3`.

```powershell
py -3.12 -X utf8 -B tools\deploy_aws_demo.py
```

The tool prints your account **masked** (`********1234`), validates the template, lists what it will create and asks before deploying. Then it verifies the stack, the table (`ACTIVE`), TTL, the function (`Active`) and the log retention. Region defaults to `ap-south-1` (Mumbai); override with `--region` or `WARMLINK_AWS_REGION`.

Run the application against it:

```powershell
.\start_demo_aws.bat            # bash start_demo_aws.sh on Linux / macOS
```

It uses `WARMLINK_AWS_ENABLE=yes`, `WARMLINK_TABLE_PREFIX=warmlink-demo` and `WARMLINK_AUDIT_FUNCTION=warmlink-demo-audit`. No credential is ever read from a file by the application: the AWS SDK uses your own sign-in.

If your signed-in identity cannot use the table, attach the policy the stack created (`AppPolicyArn` in the stack outputs) to your IAM user or role.

## Independent verification (after deploying)

```powershell
py -3.12 -X utf8 -B tools\deploy_aws_demo.py --verify-only
py -3.12 -X utf8 -B tools\verify_aws_board.py --base http://127.0.0.1:8081 --credentials demo\credentials.txt
py -3.12 -X utf8 -B tools\browser_aws.py
```

`verify_aws_board.py` drives the real web API (a Supplier recount), then reads DynamoDB directly with the AWS SDK (HEAD record, chunks, SHA-256, decompressed board) and compares. `browser_aws.py` does the same through the real frontend in a headless browser, restarts the application, and stops the database to prove the error handling. The AWS Console view to show: **DynamoDB → Tables → `warmlink-demo-data` → Explore table items**, partition key `BOARD#demo`.

## Clean up after judging

```powershell
py -3.12 -X utf8 -B tools\deploy_aws_demo.py --delete        # deletes the stack, the table, the function, its log group, the policy
```

Optionally remove SAM's shared artifact bucket (only if nothing else in the account uses it): empty and delete the bucket `aws-sam-cli-managed-default-samclisourcebucket-*` in the Region and the stack `aws-sam-cli-managed-default`. Check the console afterwards: DynamoDB (no `warmlink-demo-data`), Lambda (no `warmlink-demo-audit`), CloudWatch Logs (no `/aws/lambda/warmlink-demo-audit`), IAM (no `warmlink-demo-AppAccessPolicy-*`).

## Rehearse without AWS: DynamoDB Local (clearly not the AWS cloud)

```powershell
.\start_demo_aws.bat local
```

Starts the **official DynamoDB Local** container (`amazon/dynamodb-local`) on `127.0.0.1:8000` and runs the same code against it. The screens say "DynamoDB Local (emulator)" and "not the AWS cloud". The Lambda button is hidden: the emulator does not provide Lambda.

## Verification evidence

| Evidence | Where it ran | Result |
|---|---|---|
| Board store, conditional writes, 8 concurrent writers, GC race, multi-chunk board, audit, missing-table error: `tests/test_aws_dynamodb_local.py` | **DynamoDB Local** (Docker, a real DynamoDB API) | see [README](../README.md#automated-testing-and-security) |
| Frontend + persistence + restart + outage: `tools/browser_aws.py` | DynamoDB Local | see README |
| Lambda handler in the real Lambda runtime image: `sam local invoke` | Docker, against DynamoDB Local | verdict `ok: true`, integrity verified, written back as an `AUDIT#demo` record |
| `cfn-lint`, `sam validate --lint`, `sam build` on `infra/aws/demo/template.yaml` | local | clean / valid / succeeded |
| **AWS cloud deployment** | **not performed by the author of this change: the machine had no AWS credentials** | see [the status section of the README](../README.md#locally-verified-vs-deployed-to-the-cloud) |

An AWS-cloud result is only claimed after you run the deployment and verification above and record it.
