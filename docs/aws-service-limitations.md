# AWS service limitations and known gaps

*Written for: reviewers and the next engineer, so that no limit is discovered by surprise after deployment.*

Limits quoted from AWS are **from the author's knowledge and have not been re-checked against current AWS documentation**; verify each in the Service Quotas console before relying on it. Items marked *(ours)* are limits of this implementation, which are known with certainty.

## Platform limits that shape the design

| Service | Limit (verify) | Consequence here |
|---|---|---|
| DynamoDB item size | 400 KB | The board is gzip-chunked at 300 KB per item *(ours)*. |
| DynamoDB transaction | 100 items and 4 MB per `TransactWriteItems` | The compressed board is capped at 11 chunks (about 3.3 MB) *(ours)*; larger raises `BoardTooLarge`. The demonstration board is about 25 KB. |
| DynamoDB partition | about 1,000 write units/s and 3,000 read units/s per partition key | Fixed index keys (`ACCOUNTS`, `REQUESTS`, `REPORTS`, `OUTBOX#pending`, …) are single partitions. Fine for hundreds to low thousands of records; shard by suffix before city scale. |
| DynamoDB transactions | cost twice a normal write; a client request token is honoured for 10 minutes | Every state change is a transaction; the cost model counts one unit per KB plus the extra. |
| DynamoDB TTL | deletion is lazy (typically within days) | Expiry is also checked from stored timestamps; TTL is housekeeping only. |
| API Gateway HTTP API | 30 s integration timeout; 10 MB payload | The API function times out at 28 s; request bodies are refused above 200 KB *(ours)*. |
| Lambda | 6 MB synchronous response; 15 min maximum; 250 MB unzipped package; new accounts may start with low concurrency (as low as 10) | Responses are small JSON; the optimiser cannot run unbounded inside a request; the package is 1.3 MB; no reserved concurrency was set so a deploy cannot fail on it. |
| Lambda cold starts | hundreds of ms for Python with this package (unmeasured) | Not measured; no provisioned concurrency (paid) is configured. |
| boto3 | the Lambda runtime bundles a version | `requirements-aws.txt` pins a local version (1.44.5, the version the contract checks used); the deployed behaviour is the runtime's, which may be older and lack newer services such as `geo-routes`. Check before enabling Location or Bedrock. |
| CloudFront | changes take minutes; `Authorization` and `Host` headers are not forwarded by the policies used | The cookie flow is the only supported session flow in the cloud. |
| CloudWatch | metric math alarm treated as one alarm; EMF metrics become custom metrics, each with a charge beyond the free allowance | No dimensions are emitted *(ours)*; there is no per-route breakdown. |
| SES | a new account is in a sandbox: only verified recipients, low daily quota | Real email needs sender verification and a production-access request. Not set up. |
| SNS SMS | India requires sender registration (DLT) and has sandbox/spending limits | Real SMS is not available without registration. Not set up. |
| Cognito | `ADMIN_USER_PASSWORD_AUTH` cannot answer an MFA challenge; password hashes cannot be imported by this path; Cognito's default email sender is limited to a small daily quota and is only used for recovery, which is disabled (`admin_only`) | No officer MFA; no migration of local passwords; no self-service password recovery. |
| Amazon Location Service | the routes API (`geo-routes`) coverage, travel modes and **response field names** were only partly confirmed | See below. |
| Amazon Bedrock | model availability per region and per account is not assumed | No model id is configured; nothing has been invoked. |

## Amazon Location: what was checked and what was not

**Checked in Phase 5D.1 against the botocore `geo-routes` service model (the published API definition, offline):** the signing name and IAM action prefix (`geo-routes`, action `geo-routes:CalculateRoutes`); the request members the code sends (`Origin` and `Destination` as `[longitude, latitude]`, `TravelMode` from `Car`, `Pedestrian`, `Scooter`, `Truck`, `LegGeometryFormat: Simple`, `OptimizeRoutingFor: FastestRoute`); the response fields the code reads (`Routes[].Summary.Distance` in metres and `.Duration` in seconds, with `Routes[].Legs[].Geometry.LineString` as `[longitude, latitude]` pairs, and, if a route has no summary, `Legs[].VehicleLegDetails|PedestrianLegDetails.Summary.Overview`). A parser that relied on field names invented in Phase 5C (`Overall`, `TravelOnlySummary`) was corrected. All six vehicle mappings produce valid requests, and a response built from the real output model parses to the expected figures.

**Still not confirmed (needs a real call):** road coverage and quality in the deployment Region for relief routes; how the service treats traffic when no departure time is given (the label says "not a live-traffic prediction" for that reason, not "no traffic"); whether `Pedestrian` accepts every option used; the exact IAM resource ARN for `geo-routes` (the grant uses `arn:aws:geo-routes:<region>::provider/default`); the pricing bucket; and whether the Lambda runtime's bundled boto3 is new enough to include `geo-routes` and `bedrock-runtime` Converse. **Check the runtime's boto3 version before enabling either**: if it is too old, the function fails with an unknown-service error and the code falls back to its offline estimate; the remedy is to ship boto3 in the package or a layer (about 60 MB unzipped, still inside the Lambda limit). Any surprise becomes `unavailable`, which makes the application fall back to its own offline estimate, **labelled as an estimate, never as a road route**. Bicycle is reported unavailable (no equivalent travel mode). A single request is limited to 150 km.

## Design limits of this implementation *(ours)*

1. **The board is one aggregate.** Every save rewrites it; all writers contend on one `HEAD` item; sustained writes are a few per second; cost grows with board size ([aws-cost-estimate.md](aws-cost-estimate.md)). **Measured (Phase 5D.1) on the seeded demonstration board:** 175 KB as JSON, 25.7 KB compressed (45 pickups, 128 receipts, 150 log entries, 38 volunteers). The compressed ceiling of about 3.3 MB is therefore roughly 128 such boards, which is on the order of ten thousand pickups: **size is not the first limit; cost per write (a save is about 26 KB written transactionally, so about 52 write units) and write contention on `HEAD` are.**
2. **The audit log is tamper-evident, not tamper-proof** ([aws-security.md](aws-security.md) finding 1).
3. **Rate limits are fixed windows**, so a burst across a window boundary can reach twice the limit.
4. **No refresh-token flow.** A session lasts for the access-token lifetime (60 minutes) and then requires signing in again.
5. **No HTTP password-recovery or change-password routes** for Cognito accounts; an administrator issues temporary passwords. Local sign-in is unchanged.
6. **Officer MFA is absent** in the AWS build.
7. **Road-network routing (Phase 5B.1) is not available in Lambda.** The 26 MB graph and `data/` are deliberately not in the package. Distances use the offline estimate (labelled) or, if approved, Amazon Location.
8. **The optimiser has an alternative execution path** (`execution.py`: inline when time remains, else queued to a worker) that is *defined and unit-tested but not provisioned*: the worker's SQS mapping is disabled in the template.
9. **Store methods that were deliberately not ported as-is:** `stock_hubs` of the approvals store is not ported (it needs an index of every hub); `wipe` on the approvals and demand stores **refuses** (a hosted table is never wiped by the application). Methods the SQLite store answers with a table scan (superseded evaluations, closed tasks, closed disputes) raise `NotImplementedError` instead of scanning. If a local feature starts depending on one of them, the cloud build will fail loudly rather than slowly.
10. **Events are at-least-once**; consumers are idempotent. There is no exactly-once guarantee anywhere, and none is claimed. Ordering is not assumed.
11. **Live dispatch is recommendation-only** in the cloud build. Consumers cannot post to the board, transfer custody or verify demand.
12. **Single table, one Region.** No multi-Region replication, no cross-Region failover.
13. **The template passes `cfn-lint` 1.58.0 and `sam validate --lint`, and `sam build` succeeds, but it has never been deployed.** What those tools cannot show: that CloudFormation can create the stack in a given account, whether `OriginRequestPolicy` accepts the headers listed (a CloudFront service-side rule), that the Bedrock and `geo-routes` ARN formats match what IAM expects, that a dynamic reference to a secret by ARN resolves in a CloudFront header, and that `InputPath: $.detail` on the rule target behaves as documented (the code also unwraps the full EventBridge wrapper, so it does not depend on it).
14. **The Lambda adapter handles GET and POST on `/api/*` only**, with bodies up to 200 KB; no streaming, no file download beyond what the handler returns as a body.
15. **Local development unaffected:** none of the limits above apply to `python run.py`.

## Scale guidance (rough)

The design suits a coordination desk: tens of officers, hundreds to a few thousand volunteers and suppliers, a board under a few hundred KB, a few writes per second. Beyond that, plan to split the board by area, shard the single-partition index keys, and re-measure the cost model. These are recommendations, not tested claims; no load test was run against AWS.
