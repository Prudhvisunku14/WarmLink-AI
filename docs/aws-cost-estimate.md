# AWS cost estimate (Phase 5C)

*Written for: the project owner, who must approve any spend before Phase 5D.*

**This is a calculation, not a quote and not a bill.** It comes from `tools/aws_cost_model.py`, which never contacts AWS. **Phase 5D.2 update (2026-12-19):** the unit prices were compared with AWS's public pages; CloudFront's India rates were corrected (HTTPS requests 0.012 per 10,000, not 0.009), and the tool now records which prices were confirmed, which were seen only at the US East rate and which could not be found (`PROVENANCE`). Most Mumbai rates were not visible on those pages and remain assumptions. The corrected totals, the spending ceiling, runaway-cost scenarios and teardown costs are in [aws-cost-controls.md](aws-cost-controls.md); where the two differ, **that document and the table below, as regenerated, win**. No AWS resource exists and nothing has been billed.

Reproduce: `py -3.12 -X utf8 -B tools/aws_cost_model.py` (add `--json` for the inputs and outputs of each workload).

## Result (USD per month, with the prices as assumed)

| Line | Small demo | Moderate testing | Larger operational |
|---|---:|---:|---:|
| Lambda requests | 0.02 | 0.21 | 4.03 |
| Lambda compute | 0.26 | 2.29 | 52.13 |
| API Gateway HTTP API | 0.06 | 1.00 | 20.00 |
| DynamoDB writes | 0.32 | 8.52 | 369.20 |
| DynamoDB reads | 0.03 | 0.84 | 37.80 |
| DynamoDB storage + point-in-time recovery | 0.01 | 0.11 | 1.14 |
| Cognito | 0.00 | 0.00 | 30.00 |
| CloudFront | 0.00 | 0.00 | 30.00 |
| S3 (front end, ~3 MB with versions) | 0.01 | 0.01 | 0.01 |
| EventBridge + SQS | 0.00 | 0.06 | 3.50 |
| CloudWatch Logs | 0.06 | 1.05 | 21.09 |
| Alarms, dashboard, custom metrics (**fixed**) | 1.30 | 1.30 | 1.30 |
| Secrets Manager (**fixed**) | 1.20 | 1.20 | 1.20 |
| Amazon Location routes (optional) | 0.00 | 10.00 | 200.00 |
| AWS WAF (optional, **fixed**) | 0.00 | 0.00 | 28.00 |
| Amazon Bedrock (optional) | 0.00 | 0.00 | 0.00 |
| **Total** | **≈ 3.28** | **≈ 26.59** | **≈ 799.40** |
| of which fixed whatever the use | 2.50 | 2.50 | 30.50 |
| **Range** (half / assumed / double the volume) | ≈ 3 / 3 / 4 | ≈ 15 / 27 / 50 | ≈ 384 / 799 / 1822 |

## Workload assumptions

| | Small demo | Moderate testing | Larger operational |
|---|---|---|---|
| Who | a few testers and a judging demo | a pilot with a few hundred accounts for a relief week | a city-scale season, thousands of active accounts |
| API requests / month | 60,000 | 1,000,000 | 20,000,000 |
| Active users (Cognito monthly active users) | 50 | 600 | 12,000 |
| Share of requests that write | 8% | 10% | 12% |
| Compressed board size | 25 KB | 40 KB | 90 KB |
| Average Lambda duration, 1024 MB, arm64 | 150 ms | 150 ms | 180 ms |
| Events / month | 3,000 | 60,000 | 1.5 million |
| Scheduled invocations (four rules: every 5 min ×2, every 30 min, hourly) | 19,440 | 19,440 | 19,440 |
| Optional | none | 20,000 route calculations | 400,000 route calculations, WAF on |

Other fixed assumptions: about 1.5 KB of log per request; about 6 KB per API response on the wire; DynamoDB **transactional** writes cost two units per KB (every state change is a transaction; a board save is the compressed board plus about 10 KB for the audit and approval items it commits with), reads one unit per 4 KB; 60% of requests read the board. Amazon Bedrock is **not** costed: no model has been chosen and it is off. Data transfer out beyond the CloudFront free allowance, KMS keys, NAT gateways (none are used), Route 53 and a custom domain are not included.

## What the numbers say

1. **A hackathon-scale deployment is a few dollars a month**, and most of that is the *fixed* part: three Secrets Manager secrets (about 1.20) and alarms and metrics beyond the free allowance (about 1.30). It is not zero even if nobody visits.
2. **The board-as-one-aggregate design is the cost driver at scale.** Every state-changing request rewrites the whole compressed board, so DynamoDB writes grow with *board size × write count*: about 369 of the 799 dollars in the largest workload. That is the price of keeping one copy of the business rules (see [aws-architecture.md](aws-architecture.md)). If the board grows past a few hundred KB, splitting it by area is the first optimisation, and it is a design change, not a setting.
3. **Lambda compute is the second driver** (about 52). Each API call that touches the optimiser can run for seconds; the model uses an average.
4. **Optional paid services dominate when switched on**: route calculation (200 at 400,000 routes) and WAF (about 28 fixed). Both are off by default (`LocationEnabled=false`, no `WebAclArn`).
5. **A cost trap that was avoided:** per-route metric dimensions would create 100+ separately billed custom metrics. Metrics are emitted without dimensions; the 13 metric names are only slightly above the 10-metric free allowance.
6. Cognito, CloudFront and the front-end bucket are inside free allowances for the first two workloads (as assumed here; verify the current terms).

## Fixed-cost services to flag before approving

| Service | Fixed cost (assumed) | Note |
|---|---|---|
| Secrets Manager | 3 × 0.40 / month | CSRF key, origin-verify value, approval-record key. |
| CloudWatch alarms | 0.10 each beyond the free 10 | The template defines 14 alarms (one uses metric math, which the model treats as one alarm; verify how it is billed). |
| CloudWatch dashboard | 3.00 beyond the free 3 | One dashboard: inside the allowance. |
| Custom metrics | 0.30 each beyond 10 | Up to 13 metric names (`observability.METRICS`); only those actually emitted are billed. |
| AWS WAF | 5 per web ACL, 1 per rule, plus requests | Optional. |
| DynamoDB point-in-time recovery | about 0.23 per GB-month | Tiny at demo size. |
| NAT gateway, load balancer, provisioned capacity | not used | Deliberately avoided: none of the Lambdas are in a VPC. |

## Budget control

`infra/aws/budget.yaml` is a ready CloudFormation template for a monthly cost budget with email alerts at 50% (actual), 80% (actual) and 100% (forecast), filtered by the `Project` tag. **It has not been created.** `NotifyEmail` and the limit are required parameters with no default. Create it **before** anything else in a real account. Notes:

- A budget **notifies; it does not stop spending.** Pair it with the alarms and a habit of deleting the dev stack when finished.
- Budgets are account-level and reflect charges with a delay of hours.
- Tag-based filtering requires the `Project` tag to be activated as a cost-allocation tag in the Billing console (a manual step; activation takes time to take effect).
- Billing-metric CloudWatch alarms only exist in `us-east-1` and need "receive billing alerts" enabled; that is a separate, optional safeguard.

## Cost controls already in the template

On-demand DynamoDB (no idle capacity); HTTP API throttling parameters (`ApiThrottleRate`, `ApiThrottleBurst`; dev defaults 10/20 per second); Lambda in the default network (no NAT); 14-day log retention in dev; schedules **disabled** until `SchedulesEnabled=true`; the worker's SQS mapping disabled; Bedrock, Location, SES and SNS permissions absent unless a parameter turns them on; CloudFront `PriceClass_100`.

## How to update this document

Edit `PRICES` and the workloads in `tools/aws_cost_model.py`, run it, and paste the table. `tests/test_aws_infra.py` does not check prices; correctness of the dollar figures depends entirely on the assumptions above.

## Phase 5D.1 additions

**Range.** The last row of the table repeats the model with the *volumes* halved and doubled (requests, users, page loads, events, route calculations). Fixed items do not move. Prices are not varied: if the real prices differ from the assumed ones, scale the whole row. The honest summary is: **a development stack used lightly costs about 3 to 4 dollars a month; a stack that exists but is never used costs about 2.66** (secrets, alarms, metrics, scheduled invocations, storage), which is why a dev stack should be deleted when it is not being tested.

**Every resource in the template, by billing behaviour** (after the SAM transform the stack also contains API Gateway routes and integrations, Lambda permissions and event-source mappings; none of them is billed separately):

| Resource (count) | Billing behaviour |
|---|---|
| Lambda functions (4), event-source mapping (1 enabled, 1 disabled) | per request and GB-second; nothing while idle except the schedule invocations |
| API Gateway HTTP API (1) | per million requests |
| DynamoDB table (1) | on-demand reads/writes, storage beyond 25 GB, **point-in-time recovery per GB-month (continuous, small)**; the table is **retained** after a stack delete and keeps costing a little |
| Cognito user pool (1), client (1), groups (3) | monthly active users beyond the free allowance (assumes the "Essentials" tier, the default for new pools; verify) |
| CloudFront distribution (1), policies (5) | requests and data out beyond the free allowance; policies are free; optional WAF is **fixed** |
| S3 bucket (1) | storage and requests, a few MB; versions expire by lifecycle; **retained** after a stack delete |
| EventBridge bus (1), rules (5) | per event published; schedule and rule evaluation free |
| SQS queues (5) | per request beyond the free million; dead-letter queues idle at zero |
| Secrets Manager secrets (3) | **fixed per secret per month**, plus per 10,000 API calls (the Lambdas read them once per cold start) |
| CloudWatch log groups (5), alarms (14), dashboard (1), custom metrics (13 names) | ingestion and storage per GB; **alarms beyond 10 and metrics beyond 10 are fixed**; the dashboard is inside the free three |
| SNS topic (1), subscription (optional) | email delivery to a subscriber is free at this volume |
| IAM roles (4), CloudFront origin access control | free |

**Unexpected-dependency checks.** No VPC, NAT gateway, load balancer, KMS customer key, X-Ray, provisioned concurrency, Elasticsearch/OpenSearch, or reserved capacity is created; every log group has retention. Costs that are **not** modelled and worth knowing: API Gateway data transfer to CloudFront (about $14 a month at the largest workload if it were charged at a typical per-GB rate; likely free for an AWS origin but not verified), a retained table and bucket that remain after the stack is deleted.

**One risk that is not about money:** a brand-new AWS account may have to be verified before CloudFront distributions can be created. That blocks the first deployment, not the budget.
