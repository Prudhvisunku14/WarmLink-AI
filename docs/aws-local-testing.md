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
| Infrastructure template | `tools/simple_yaml.py` (restricted reader) + structural assertions | Resources exist; no public bucket; no wildcard allow; queues have DLQs; tags; parameters | **CloudFormation validity.** This is not `cfn-lint`, not `sam validate`, not a deployment. |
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
