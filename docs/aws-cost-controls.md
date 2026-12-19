# AWS cost controls and development plan (Phase 5D.2)

*Written for: the project owner, who decides the spending ceiling and reads the alerts, and the engineer who deploys and tears down the stack.*

**Nothing has been created, so nothing has been billed.** Every figure below is an estimate from a model ([tools/aws_cost_model.py](../tools/aws_cost_model.py)) fed with prices read from AWS's public pages on 2026-12-19. Where a page showed only the US East rate, or showed nothing, the table says so. These are not quotes, and AWS's real bill will differ.

## 1. Recommended spending ceiling (initial)

| Setting | Value | Reason |
|---|---|---|
| Expected cost of the dev stack, schedules on, a few synthetic testers | **about 3 to 4 USD a month**; idle about 2.7 USD | model: small demo 3.28, idle 2.66 |
| **Budget limit (gross, before credits)** | **25 USD per month** | about 7 times the expected cost, so an alert means something is wrong; low enough that a mistake costs little |
| Alerts | actual spend at **20%, 50%, 80%, 100%** and forecast above 100% | the 20% alert (5 USD) is the "something is running that I did not expect" signal |
| Personal hard stop | **delete the stack (section 6) at 50 USD of cumulative gross spend** or at the end of each test session, whichever is first | a budget cannot stop spending; you can |
| Review point | after the first week, replace the model's numbers with the bill's | the model's third digit is not reliable |

**Credits do not change the ceiling.** The budget is set to count *gross* usage (`IncludeCredit: false`, fixed in this phase), so alerts keep firing while credits pay. The credit balance, expiry and the services it covers are **not verified** ([aws-account-readiness.md](aws-account-readiness.md) section 4). Until you have read them, assume the credits might not cover CloudFront, Location, Bedrock or Marketplace items, and might expire sooner than you expect.

## 2. What is fixed and what scales

Regional rates for Mumbai were mostly not visible on AWS's pages, so the model keeps its Mumbai assumptions and records how each was checked (`PROVENANCE` in the tool).

| Service | Charged by | Rate used (USD) | Checked against AWS's pages |
|---|---|---|---|
| Secrets Manager, 3 secrets | per secret per month | 0.40 each | **US rate confirmed** (a worked example) |
| CloudWatch alarms, 14 | per alarm per month after 10 free | 0.10 | **confirmed**, 10 alarms always free |
| CloudWatch custom metrics, 13 names | per metric per month after 10 free | 0.30 | **confirmed** (first 10,000), 10 free |
| CloudWatch dashboard, 1 | 3 free | 0 | **confirmed** 3 free; paid price not visible |
| Lambda, Arm64, 1 GB | per request and per GB-second | 0.20 per million; 0.0000133334 per GB-s | request rate and x86 compute rate confirmed (US); Arm is the usual 20% less: **inferred** |
| Lambda free tier | per month | 1 M requests, 400,000 GB-s | **confirmed**; the page does not say it is permanent |
| API Gateway HTTP API | per million requests | 1.00 (first 300 M) | **inferred** from a worked example; 1 M free a month for **12 months** only, new accounts |
| DynamoDB on-demand | per million units | writes 0.71, reads 0.14, storage 0.285 per GB, PITR 0.228 per GB | **US East rate seen**: 0.625 / 0.125 / 0.25; the model adds about 14% for Mumbai (**assumption**); **transactional writes cost 2 units per KB: confirmed** |
| Cognito, Essentials tier | per monthly active user | 10,000 free, then 0.015 | **confirmed**; Essentials is the default for new pools |
| CloudFront | data out, HTTPS requests | 1 TB and 10 M requests free; then 0.109 per GB and 0.012 per 10,000 HTTPS requests | **confirmed, India column** (the model previously used 0.009, the HTTP rate: corrected) |
| S3 | per GB-month | 0.025 | not re-checked (about 3 MB stored) |
| SQS | per million requests | 0.40; 1 M free | the free amount is confirmed; the rate was **not visible** |
| EventBridge, custom bus and schedules | per million events | 1.00 | **confirmed** (classic bus; AWS's page also describes a newer per-GB bus: the template uses the classic one, re-check before changing it); service events free; scheduler 14 M free |
| CloudWatch Logs | per GB ingested and stored | 0.67 and 0.033 | the US page shows about 0.50 and 0.03; the model is deliberately higher |
| Amazon Location routes (optional) | per 1,000 requests | 0.50 | **NOT found** (price cells did not load); a 3-month trial of 10,000 routes a month exists |
| AWS WAF (optional) | ACL + rules + requests | about 28 a month | **not fetched** |
| Bedrock (optional, off) | per token | not modelled | not fetched; only third-party Marketplace-billed models are an issue for credits |

Fixed monthly cost with schedules on and no users is about **2.5 USD** (alarms 0.40, metrics 0.90, secrets 1.20) plus pennies for storage and about 0.13 for scheduled Lambda time; everything else is usage-based and mostly inside free tiers for a handful of testers.

### Modelled monthly totals (corrected this phase)

| Workload | Total | Range (half, assumed, double the volume) | Note |
|---|---|---|---|
| Small demo | **3.28** | 3 / 3 / 4 | all free tiers apply |
| Moderate testing (1 M requests) | **26.59** | 15 / 27 / 50 | includes 10 USD of optional Location routing |
| Larger operational workload | **799.40** (was 791.90) | 384 / 799 / 1,822 | WAF and Location included; CloudFront rate corrected |
| Idle dev stack | **2.66** | n/a | |

## 3. What could cause an unexpectedly high bill

Ranked by how likely and how large. "Cap" means a control already in the template.

| Cause | How it grows | Cap / control | Residual |
|---|---|---|---|
| **A flood of requests** to the public forms (citizen requests, reports, registration) | each request costs API Gateway + Lambda + DynamoDB; a request that writes costs the most (a transactional rewrite of the board) | stage throttle 10 requests a second per route (dev) | **At the cap, sustained all month, about 25.9 million requests: roughly 60 USD if they are cheap rejections, up to about 370 USD if they all write** (model: about 14 USD per million write-heavy requests). That is about **0.50 USD an hour** at the cap. Lower `ApiThrottleRate` to 2 and `ApiThrottleBurst` to 5 for a dev stack nobody needs to load-test. No WAF. |
| **Leaving the stack up** | fixed cost 2.5 a month; schedules add about 0.13 | budget alert | only your attention |
| **Retry or redrive loops** (SQS, EventBridge, Lambda) | repeated invocations | DLQs after 3 to 5 receives; event retries bounded (8 attempts); DLQ alarms | do not redrive a DLQ without finding the cause |
| **Chatty logging** | log ingestion 0.67 per GB | the code logs identifiers and outcomes only; 14-day retention in dev | raising `WARMLINK_LOG_LEVEL` to DEBUG |
| **Custom metrics sprawl** | 0.30 per metric name per month | 13 names, no dimensions (tested) | adding dimensions multiplies the count |
| **Turning on Location** (`LocationEnabled=true`) | per route; the number depends on how often officers recalculate | off by default; the code also needs `WARMLINK_LOCATION_ALLOW` | trial covers 10,000 a month for 3 months only |
| **Turning on Bedrock** (`BedrockModelId`) | per token | off; the service role **denies** `bedrock:*` | a model chosen later may be billed outside credits |
| **WAF** | fixed about 28 a month | off | `WebAclArn` |
| **Leftovers after deleting the stack** | storage, PITR | see section 6 | forgetting to delete them |
| **Free plan expiry or credit expiry** | the account starts charging the card | none in code | read the dates |
| **A second region by accident** | `sam deploy` without `--region` uses the profile's | the runbook pins `ap-south-1` | an old stack in another region |

**Data transfer:** CloudFront to viewers is the only meaningful transfer charge (1 TB a month free; the front end is about 3 MB). Calls inside the region between Lambda, DynamoDB, SQS, EventBridge and Secrets Manager have no transfer charge. The API Gateway to CloudFront hop is expected to be free for responses of a few kilobytes but was **not confirmed**. No NAT gateway, VPC, load balancer or Elastic IP exists in the template (a test pins this).

## 4. Budgets: what they are and are not

- `infra/aws/budget.yaml` creates one cost budget with email alerts. It **does not stop anything**. AWS also offers *budget actions* that can attach a deny policy; none is configured, because that needs an IAM role and is a decision for later.
- Budget data lags real usage (AWS refreshes it a few times a day; **not confirmed here**), so expect an alert hours after the spend, not minutes.
- Whether a budget's email address needs a confirmation step was **not confirmed**; the runbook therefore checks, after creating it, that a notification really arrives. The **SNS alarm-topic subscription** (`AlarmEmail`) certainly does need one: click the link in the first email or no alarm ever reaches you. Set `AlarmEmail` in the dev deployment (the checked-in `parameters-dev.json` leaves it empty, so alarms would otherwise go nowhere).
- A tag-filtered budget (`TagFilterValue=warmlink`) works only after `Project` is activated as a cost-allocation tag (up to about two days), and not for earlier usage.

## 5. Creating the budget (first, before anything else)

The command is in [aws-deployment-runbook.md](aws-deployment-runbook.md) step 5. It is **not run**. It needs your approval and your email address as a parameter value. The address goes to AWS and into the stack parameters, never into the repository.

## 6. Teardown, and the charges that survive it

Run only on your instruction. Commands, with read-only ones marked, are in the runbook step 17.

| Resource | After `sam delete` | What to do | Cost if forgotten |
|---|---|---|---|
| DynamoDB table `warmlink-dev-data` | **kept** (`DeletionPolicy: Retain`) | export anything wanted, then delete the table by hand | storage 0.285 per GB-month plus PITR 0.228; cents for synthetic data |
| Front-end bucket | **kept** (`Retain`, versioned) | empty **including old versions**, then delete | cents |
| Cognito user pool | **kept** (`Retain`) | delete the pool (deletion protection is off in dev) | free under 10,000 users; holds the synthetic users |
| 3 Secrets Manager secrets | deleted, but Secrets Manager normally keeps a deleted secret for a **recovery window** (default 30 days) | optionally force-delete without recovery (destructive, your approval) | **whether a secret in its recovery window is billed was not confirmed**; assume up to 1.20 USD |
| Log groups, alarms, dashboard, queues, topic, rules, bus, Lambda functions, HTTP API, CloudFront distribution and policies | deleted with the stack | none; CloudFront takes several minutes | none |
| `aws-sam-cli-managed-default` stack and its S3 bucket (created by `--resolve-s3`) | **kept** | delete the bucket contents then the stack, if you will not deploy again | cents |
| Budget stack `warmlink-budget` | **kept** | delete last, or keep | AWS's pricing page says a cost budget with no actions is free (not re-verified) |
| Credits | none are refunded or restored by deleting resources | n/a | n/a |

After teardown, check **Billing and Cost Management > Bills** the next day. A charge you cannot explain is a leftover.

## 7. What changed in the repository this phase

- `infra/aws/budget.yaml`: credits excluded from the measure; account-wide by default; optional tag filter; extra alerts at 20% and 100%. Tests added.
- `tools/aws_cost_model.py`: CloudFront request and data rates corrected; provenance table added; output regenerated (see section 2).
- `docs/aws-cost-estimate.md` keeps the Phase 5D.1 resource-by-billing table; this document supersedes its totals where they differ (larger workload 799.40, not 791.90).
