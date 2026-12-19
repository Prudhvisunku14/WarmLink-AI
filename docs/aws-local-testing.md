# Testing the AWS integration locally

*Written for: developers and reviewers who want to re-run the Phase 5C checks and understand exactly what they do and do not prove.*

**Rule of this document: a passing test here never means "it works on AWS".** Every AWS test uses an in-memory fake (`app/aws/tables.py:MemoryTable`, `tests/awshelp.py:FakeCognito`, fake event bus/queue, fake clients). No test opens a network connection to AWS, needs credentials, creates a resource or sends a message. boto3 is **not installed** in the development environment and is not needed to run any test.

## Mocked versus real

| Area | What the test uses | What a pass proves | What it does **not** prove |
|---|---|---|---|
| Table operations, conditions, transactions | `MemoryTable` (a faithful model of the subset of DynamoDB used) | The repository code issues correct conditional writes and handles cancellation/retry | That DynamoDB accepts the request shapes (`DynamoTable` builders are tested for shape only) |
| Repositories (board, accounts, approvals, demand, audit) | `MemoryTable` | Contract parity with the SQLite stores; races lose cleanly; audit chain detects tampering | Behaviour at DynamoDB's real latency, throttling or item-size limits |
| Cognito | `FakeCognito` + a test RSA key | JWT verification logic, status/role re-checks, no registration bypass | That real Cognito issues tokens in this shape or accepts these calls |
| Events (outbox, relay, consumers, DLQ redrive) | in-memory bus and queue | Idempotency, ordering tolerance, duplicates, poison handling, reconciliation from the board log | EventBridge/SQS delivery semantics, real DLQ behaviour |
| Notifications | `InAppProvider`, `MockProvider`, request-builder checks for SES/SNS | Preferences, opt-in, rate limits, dedupe, nothing sent without all switches | That SES or SNS would accept the messages (**no message was ever sent**) |
| Routing | fake Location client | Mode mapping, snapping of private points, fallback, no straight-line labelled as road | The real Amazon Location response shape and coverage (unverified) |
| Bedrock | fake Converse client | Prompt hardening, output sanitising, fallback | Any model output (**no model was invoked**) |
| Lambda adapter | the real `Web` handler driven with synthetic API Gateway v2 events | The same routes, authorisation and headers as local; cookie mapping; origin check; 404/401/403 behaviour | API Gateway's actual event content, timeouts or payload limits |
| Infrastructure template (in the unit suite) | `tools/simple_yaml.py` (restricted reader) + structural assertions | Resources exist; no public bucket; no wildcard allow; queues have DLQs; tags; parameters; recovery admin-only; rule passes `$.detail` | CloudFormation validity. The restricted reader once accepted a line real YAML rejects, which is why the next row exists. |
| Infrastructure template (validation venv, Phase 5D.1) | `cfn-lint` and `sam validate --lint`, `sam build` | The template is valid YAML, valid SAM and passes cfn-lint's rules; the package builds for python3.12/arm64 | That CloudFormation can create the stack, that IAM is sufficient, any runtime behaviour. Not a deployment. |
| SDK contracts (validation venv, Phase 5D.1) | `tools/validate_sdk_contracts.py`: botocore service models, moto emulator, botocore Stubber | Every request the code builds is valid for the real API model; the repository tests pass through the real `DynamoTable`; `from_environment` starts and serves a sign-in on real boto3 clients | Anything about AWS itself. moto is an independent re-implementation, not AWS; it does not implement `ClientRequestToken` and does not serialise concurrent writes. |
| Package | `tools/build_lambda_package.py --verify` | Only allowed files, size limits, handlers import with the standard library alone | Cold-start time or the runtime's boto3 version |
| Cost | `tools/aws_cost_model.py` | Arithmetic on stated assumptions | Any real price or bill |

## Commands

All commands run from the repository root. Use a temporary folder for scratch space if your system drive is nearly full.

```text
# the whole unit suite, including the AWS tests (several minutes)
py -3.12 -X utf8 -B -m unittest discover -s tests -t .

# only the AWS tests
py -3.12 -X utf8 -B -m unittest tests.test_aws_tables tests.test_aws_board tests.test_aws_approvals tests.test_aws_auth tests.test_aws_demand tests.test_aws_events tests.test_aws_notify_observe tests.test_aws_adapters tests.test_aws_lambda tests.test_aws_infra tests.test_aws_config

# the Lambda package: build into a NEW EMPTY folder, then import the handlers from it
py -3.12 -X utf8 -B tools/build_lambda_package.py --out <new empty folder> --verify

# the cost model
py -3.12 -X utf8 -B tools/aws_cost_model.py

# the local application is unchanged
py -3.12 -X utf8 -B -m unittest tests.test_phase55b tests.test_repository_ready
```

`tests/test_aws_board.py` is slow (about 30 s per test in its last class) because it runs the dispatch engine on the demonstration world.

Browser checks (they start their own server on a temporary demo folder and never touch real data; run **one at a time**): `tools/browser_check.py`, `tools/browser_routes.py`, `tools/browser_demo.py`, `tools/browser_phase5b1.py`, `tools/browser_phase5b2.py`. Their purpose in Phase 5C is to confirm that routing every `fetch` through `apiUrl(...)` in `web/runtime-config.js` did not change the local application.

## Validation tools (Phase 5D.1): an isolated virtual environment

The unit suite needs nothing outside the standard library. The checks below need extra packages, so they live in a **throwaway virtual environment** that is not part of the project (the project's tests deliberately run without boto3). Nothing here needs an AWS account, credentials or the network beyond installing packages.

```text
py -3.12 -m venv <venv>
<venv>/python -m pip install aws-sam-cli "moto[dynamodb,sqs,events,cognitoidp,secretsmanager,server]"
        # brings cfn-lint, boto3 and botocore; checked versions: aws-sam-cli 1.175.0, cfn-lint 1.58.0, boto3 1.44.5, moto 5.2.7

set SAM_CLI_TELEMETRY=0                      # PowerShell: $env:SAM_CLI_TELEMETRY = "0"; SAM prints a telemetry notice on first run and collects by default

<venv>/cfn-lint infra/aws/template.yaml infra/aws/budget.yaml
<venv>/sam validate --lint --template-file infra/aws/template.yaml --region ap-south-1
py -3.12 -X utf8 -B tools/build_lambda_package.py --out build/lambda --verify          # build/ is ignored by Git
<venv>/sam build --template-file infra/aws/template.yaml --build-dir <empty folder>
<venv>/python -X utf8 -B tools/validate_sdk_contracts.py all
```

`sam validate` and `sam build` made no AWS call in the checked run: no AWS profile or environment variables existed. `tools/validate_sdk_contracts.py` installs a socket guard that refuses any connection to a non-loopback address and reports how many it blocked (must be 0), and uses fake credentials.

The expected result of `validate_sdk_contracts.py all` is 0 failures. Its skips are **not passes**: 7 repository tests use `MemoryTable` fault injection that an emulator cannot offer, 1 check (replayed `ClientRequestToken`) needs real DynamoDB, and 6 unit tests assert something that is false inside that tool (for instance "boto3 was never imported").

## What would be needed for a real-AWS test (not done)

1. An AWS account and credentials the owner has approved, a budget in place, and a dev stack created from `infra/aws/template.yaml`.
2. `boto3` installed (it ships in the Lambda runtime; locally it is optional and listed in `requirements-aws.txt`).
3. A written test plan marking each test **real**, run against the dev stack only. See [aws-deployment-plan.md](aws-deployment-plan.md).

Optional and never required: DynamoDB Local. `WARMLINK_DDB_ENDPOINT` accepts only a loopback address so that a hosted endpoint cannot be set by mistake. It is not used by any current test.

## Environment variables

Every variable the AWS integration reads. None of them holds a secret; a secret is referred to by a Secrets Manager ARN. A local run needs none of them. Variables marked *(existing)* predate Phase 5C.

| Variable | Meaning | Default |
|---|---|---|
| `WARMLINK_ENV` | `local`, `dev` or `prod`; `prod` refuses to start without https origins | `local` |
| `WARMLINK_BACKEND` | `sqlite` or `dynamodb` | `sqlite` |
| `WARMLINK_AUTH_PROVIDER` | `local` or `cognito` | `local` |
| `WARMLINK_AWS_ENABLE` | master switch; no real AWS object is built unless `yes` | off |
| `WARMLINK_AWS_REGION` | region name such as `ap-south-1` | `ap-south-1` |
| `WARMLINK_TABLE_PREFIX` | table name prefix; the table is `<prefix>-data` | `warmlink-<env>` |
| `WARMLINK_DDB_ENDPOINT` | DynamoDB Local loopback endpoint only | empty |
| `WARMLINK_COGNITO_POOL_ID` | user pool id (an identifier, not a credential) | empty |
| `WARMLINK_COGNITO_CLIENT_ID` | app client id | empty |
| `WARMLINK_EVENT_BUS` | EventBridge bus name | empty |
| `WARMLINK_QUEUE_URL` | SQS queue URL for events | empty |
| `WARMLINK_DLQ_URL` | dead-letter queue URL | empty |
| `WARMLINK_ALLOWED_ORIGINS` | comma-separated exact https origins allowed to make state-changing requests; a wildcard is refused | empty |
| `WARMLINK_PUBLIC_URL` | the public site address, used in links | empty |
| `WARMLINK_CSRF_SECRET_ARN` | Secrets Manager ARN of the CSRF key | empty |
| `WARMLINK_ORIGIN_SECRET_ARN` | ARN of the CloudFront-to-API shared value | empty |
| `WARMLINK_APPROVALS_SECRET_ARN` | ARN of the approval-record key | empty |
| `WARMLINK_TRUSTED_PROXY_HOPS` | trusted proxies in front of the API (0 to 3; CloudFront = 1) | `1` |
| `WARMLINK_NOTIFY_PROVIDER` | `in_app`, `mock`, `ses` or `sns` | `in_app` |
| `WARMLINK_NOTIFY_LIVE` | additional switch required for `ses`/`sns` to send | off |
| `WARMLINK_BEDROCK_MODEL_ID` | the model id for the optional advisory | empty |
| `WARMLINK_BEDROCK_ALLOW_INVOKE` | second switch required to call the model | off |
| `WARMLINK_LOCATION_CALCULATOR` | Amazon Location route calculator identifier | empty |
| `WARMLINK_LOCATION_ALLOW` | second switch required to call it | off |
| `WARMLINK_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |
| `WARMLINK_ROUTING` *(existing)* | routing mode of the local application; tests force `estimate` | local default |
| `WARMLINK_REGISTER_LIMIT` *(existing)* | registration rate limit of the local application | local default |

The same list, with comments, is in `.env.example`; `tests/test_repository_ready.py` checks that every name listed there is actually read by the code.

## Account preflight and its offline checks (Phase 5D.2)

`tools/aws_preflight.py` is the **read-only** tool for the moment you have AWS credentials: masked identity, plan, credits, budgets, Lambda concurrency limit, existing `warmlink-*` stacks and tables, and an IAM policy simulation of the proposed deployer policy. It cannot be reached without `--i-authorise-read-only-aws-calls`, calls only an allow-list of `Get*`/`List*`/`Describe*`/`SimulatePrincipalPolicy` operations, and is **not run yet** (no credentials exist on this machine). See [aws-account-readiness.md](aws-account-readiness.md) section 7.

Offline checks that need no account (the first uses the standard library only; the second needs the validation venv):

```text
py -3.12 -X utf8 -B -m unittest tests.test_aws_preflight tests.test_aws_infra       # 65 tests: the preflight tool, the proposed IAM policies, the templates incl. the budget
D:\wl_venv_5d1\Scripts\python.exe -X utf8 -B tools\validate_sdk_contracts.py stubbed  # 22 checks: every preflight request validated against the real botocore models
```
