# AWS cost estimate (Phase 5C)

*Written for: the project owner, who must approve any spend before Phase 5D.*

**This is a calculation, not a quote and not a bill.** It comes from `tools/aws_cost_model.py`, which never contacts AWS. The unit prices in that file are approximate list prices for Asia Pacific (Mumbai) **written from memory and not fetched from AWS**; AWS changes prices and free-tier terms. Check every price on the AWS pricing pages and edit `PRICES` before relying on a total. No AWS resource exists and nothing has been billed.

Reproduce: `py -3.12 -X utf8 -B tools/aws_cost_model.py` (add `--json` for the inputs and outputs of each workload).

## Result (USD per month, with the prices as assumed)

| Line | Small demo | Moderate testing | Larger operational |
|---|---:|---:|---:|
| Lambda requests | 0.02 | 0.21 | 4.03 |
| Lambda compute | 0.26 | 2.29 | 52.13 |
| API Gateway HTTP API | 0.06 | 1.00 | 20.00 |
| DynamoDB writes | 0.16 | 4.26 | 184.60 |
| DynamoDB reads | 0.03 | 0.84 | 37.80 |
| DynamoDB storage + point-in-time recovery | 0.01 | 0.11 | 1.14 |
| Cognito | 0.00 | 0.00 | 30.00 |
| CloudFront | 0.00 | 0.00 | 22.50 |
| S3 | 0.01 | 0.01 | 0.01 |
| EventBridge + SQS | 0.00 | 0.06 | 3.50 |
| CloudWatch Logs | 0.06 | 1.05 | 21.09 |
| Alarms, dashboard, custom metrics (**fixed**) | 0.90 | 0.90 | 0.90 |
| Secrets Manager (**fixed**) | 1.20 | 1.20 | 1.20 |
| Amazon Location routes (optional) | 0.00 | 10.00 | 200.00 |
| AWS WAF (optional, **fixed**) | 0.00 | 0.00 | 28.00 |
| Amazon Bedrock (optional) | 0.00 | 0.00 | 0.00 (not modelled) |
| **Total** | **≈ 2.71** | **≈ 21.93** | **≈ 606.90** |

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

Other fixed assumptions: about 1.5 KB of log per request; about 6 KB per API response on the wire; DynamoDB writes cost one unit per KB (a board save is the compressed board plus about 10 units for audit and approval items); reads cost one unit per 4 KB; 60% of requests read the board. Amazon Bedrock is **not** costed: no model has been chosen and it is off. Data transfer out beyond the CloudFront free allowance, KMS keys, NAT gateways (none are used), Route 53 and a custom domain are not included.

## What the numbers say

1. **A hackathon-scale deployment is a few dollars a month**, and most of that is the *fixed* part: three Secrets Manager secrets (about 1.20) and alarms and metrics beyond the free allowance (about 0.90). It is not zero even if nobody visits.
2. **The board-as-one-aggregate design is the cost driver at scale.** Every state-changing request rewrites the whole compressed board, so DynamoDB writes grow with *board size × write count*: about 185 of the 607 dollars in the largest workload. That is the price of keeping one copy of the business rules (see [aws-architecture.md](aws-architecture.md)). If the board grows past a few hundred KB, splitting it by area is the first optimisation, and it is a design change, not a setting.
3. **Lambda compute is the second driver** (about 52). Each API call that touches the optimiser can run for seconds; the model uses an average.
4. **Optional paid services dominate when switched on**: route calculation (200 at 400,000 routes) and WAF (about 28 fixed). Both are off by default (`LocationEnabled=false`, no `WebAclArn`).
5. **A cost trap that was avoided:** per-route metric dimensions would create 100+ separately billed custom metrics. Metrics are emitted without dimensions; the 12 metric names are only slightly above the 10-metric free allowance.
6. Cognito, CloudFront and the front-end bucket are inside free allowances for the first two workloads (as assumed here; verify the current terms).

## Fixed-cost services to flag before approving

| Service | Fixed cost (assumed) | Note |
|---|---|---|
| Secrets Manager | 3 × 0.40 / month | CSRF key, origin-verify value, approval-record key. |
| CloudWatch alarms | 0.10 each beyond the free 10 | The template defines 13 alarms (one uses metric math, which the model treats as one alarm; verify how it is billed). |
| CloudWatch dashboard | 3.00 beyond the free 3 | One dashboard: inside the allowance. |
| Custom metrics | 0.30 each beyond 10 | Up to 12 metric names (`observability.METRICS`); only those actually emitted are billed. |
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
