# AWS account readiness (Phase 5D.2)

*Written for: the project owner, who holds the AWS account and must make the decisions marked "owner" below, and the engineer who will run the first deployment.*

**Status on 2026-12-19: no AWS account check could be run.** The machine used for this phase has no AWS CLI, no `~/.aws` folder and no `AWS_*` environment variables, so nothing here was read from your account. Everything marked *not verified* needs your credentials and your explicit go-ahead for read-only calls. Nothing was created, changed or billed.

## 1. What is verified and what is not

| Item | State | How / why |
|---|---|---|
| Local commit is the Phase 5D.1 commit | **Verified** | `a96778f` (one commit ahead of `b50dabd`; `origin/main` is `5837ad7`) |
| SAM CLI, cfn-lint, Python 3.12 | **Verified** (isolated venv on D:) | SAM CLI 1.175.0, cfn-lint 1.58.0, Python 3.12.9; the template and `budget.yaml` pass `cfn-lint` |
| AWS CLI | **Not installed** | Needed for `aws login`/`aws sso login`, front-end upload, invalidation. See section 3 |
| AWS credentials / active identity | **Not verified** | none present; `aws sts get-caller-identity` not run |
| Masked account identifier | **Not available** | needs credentials |
| Identity type (root / IAM user / SSO) | **Not verified** | the preflight tool classifies it and refuses root |
| Account plan (Free or Paid) | **Not verified** | matters a great deal, see section 4 |
| Credit balance, expiry, eligible services | **Not verified** | no way to know offline; see section 4 |
| Existing budgets | **Not verified** | |
| Cost Explorer | **Deliberately not used** | each Cost Explorer API request is itself billed; read the console instead |
| Lambda concurrency limit, name clashes, IAM sufficiency | **Not verified** | `tools/aws_preflight.py` reads them once you approve |
| CloudFront account verification | **Not verifiable** | only the first distribution creation shows it |
| Region support | **Partly verified** from AWS documentation | section 5 |
| Public prices | **Partly verified** from AWS pages | [aws-cost-controls.md](aws-cost-controls.md) |

## 2. Findings that change the plan

1. **A budget can hide credit-funded spending.** AWS Budgets counts credits by default (`IncludeCredit` defaults to true), so with credits paying the bill the budget's "actual cost" stays near zero and never alerts. The original `infra/aws/budget.yaml` (Phase 5C) did exactly this. **Fixed in this phase:** gross usage is measured (`IncludeCredit: false`), and an alert also fires at 20% and 100% actual spend.
2. **A tag-filtered budget sees nothing on day one.** The original budget filtered on `Project=warmlink`; a cost-allocation tag takes up to a day to appear for activation, up to another day to activate, and is not applied retroactively. **Fixed:** the default budget watches the whole account; a tag filter is now an opt-in parameter (`TagFilterValue`).
3. **A "free plan" account behaves differently.** AWS's free plan (accounts created from 15 July 2025) lasts six months, is limited to selected services, and credits last twelve months or until used. Joining AWS Organizations (which is what IAM Identity Center's default setup does) upgrades such an account to a paid plan **and expires its Free Tier credits at once**, per AWS's Free Tier documentation. See section 3 for how the plan below avoids that.
4. **Promotional credits do not cover everything.** AWS Marketplace charges are excluded from standard promotional credits unless the credit's own terms say otherwise, and some Bedrock third-party models are billed through the Marketplace. WarmLink keeps Bedrock **off** in the first deployment, so this does not affect it yet.
5. **The AWS CLI v2 installer needs administrator approval** on Windows, and `aws login` (below) needs v2.

## 3. How to authenticate, without ever pasting a secret

Decide the account plan first (Billing console > Account plan, or `tools/aws_preflight.py` once you can authenticate). Then:

### Path A: `aws login` with an IAM user (recommended if the plan is Free, and simplest for a first dev deployment)

`aws login` signs you in through the browser with your console credentials and caches **short-lived** credentials that the CLI refreshes (AWS says about every 15 minutes). There are no access keys to store or leak.

1. **Owner, in the console as the account owner, once:** create an IAM user for yourself (not the root user), enable MFA on it, and give it two things: the managed policy `SignInLocalDevelopmentAccess` and a customer-managed policy created from [infra/aws/iam/deployer-caller-policy.proposal.json](../infra/aws/iam/deployer-caller-policy.proposal.json) (after you have reviewed it and replaced `<ACCOUNT_ID>` and `<REGION>`). Create the CloudFormation service role described in section 6 at the same time.
2. **Engineer:** install the AWS CLI v2 (needs your approval, section "Install" below), then run `aws login --profile warmlink-dev`. A browser opens; sign in; approve. Nothing is typed into the terminal.
3. Tell me when it works and **explicitly authorise read-only calls**. Then run `tools/aws_preflight.py` (section 7). It prints the account as `********1234`, the identity type and the region, and nothing secret.

### Path B: IAM Identity Center (use only if the plan is already Paid)

IAM Identity Center is the better long-term answer for a team (permission sets, MFA, no IAM users). Its default setup **creates an AWS Organization**, which would upgrade a free-plan account and expire its credits (finding 3). An *account instance* avoids the organization, but AWS documents it as limited and bound to one account, and signing in to the AWS CLI through it may still need the organization form: not verified. So: choose Path B only on a Paid-plan account, create a permission set from the deployer policy, assign it to yourself, then `aws configure sso --profile warmlink-dev` and `aws sso login --profile warmlink-dev`.

### Never

- Do not paste an access key, secret key, session token, password, recovery code or MFA secret into chat, a file, `.env`, or Git. If a tool asks for one, stop.
- Do not deploy as the root user. The preflight tool treats a root identity as a blocker.
- Do not create long-lived access keys for this project. If one is ever unavoidable, scope it to the deployer policy, set a calendar date to delete it, and never keep it in the repository.

### Install (needs approval, not done)

| Option | Effect | Notes |
|---|---|---|
| AWS CLI v2 MSI, from AWS's download page | machine-wide install, **needs administrator approval** | required for `aws login`; the recommended route |
| `msiexec /a <msi> /qn TARGETDIR=D:\aws-cli` (administrative extract) | files only under D:, may work without elevation | not tested here; the CLI would be run by full path |
| `pip install awscli` (v1) in a **separate** venv | no admin; but v1 has no `aws login` | would force Path B or access keys; not recommended |

The preflight tool and `tools/aws_bootstrap_officer.py` use boto3, which reads the same `aws login` profile; the validation venv already contains a recent boto3.

## 4. Credits and billing: what to look at and who looks

I cannot read these from here. When you authenticate, `tools/aws_preflight.py` tries the read-only APIs `freetier:GetAccountPlanState` and `billing:GetCredits` (both confirmed to exist in the installed botocore service models; neither has been called against AWS). If your identity may not call them, **please read these in the console and tell me the numbers** (do not screenshot anything showing the full account number or payment details):

| Question | Where | Why it matters |
|---|---|---|
| Account plan: Free or Paid, and its expiry date | Billing and Cost Management > Account plan | a Free plan ends after six months |
| Credit balance, start and end date | Billing and Cost Management > Credits | the real ceiling on spending |
| **Which services each credit applies to** | the same page, per credit | do not assume Lambda, DynamoDB, CloudFront, Location or Bedrock are all covered |
| Existing budgets | Billing and Cost Management > Budgets | avoid a duplicate; check whether they count credits |
| Payment method on file | Billing > Payment preferences | credits do not stop charges once exhausted or expired |
| Cost allocation tags | Billing > Cost allocation tags | only needed if you want a `Project`-filtered budget |
| Cost Explorer | its console page | enabling it is free; its **API** costs 0.01 USD per request, so the tools never call it |

**A budget does not stop spending.** It sends email. `budget.yaml` has no budget action, no IAM change and no automatic shutdown. The brakes are in [aws-cost-controls.md](aws-cost-controls.md): a low API throttle, schedules off until needed, tearing the stack down when idle, and you reading the alerts.

## 5. Region decision: `ap-south-1` (Asia Pacific, Mumbai)

**Chosen primary development region: `ap-south-1`.** No resource has been created in it or any other region.

| Criterion | Finding | Confidence |
|---|---|---|
| Amazon Location routes (the only optional service that is geographically restricted) | AWS's endpoint table lists `routes.geo.ap-south-1.api.aws` and `routes.geo.ap-south-1.amazonaws.com`; Hyderabad (`ap-south-2`) is **not** listed | read from AWS's documentation this phase |
| Location default quota | 100 `CalculateRoutes` requests per second per region (adjustable) | same page |
| Lambda (Arm64, Python 3.12), API Gateway HTTP API, DynamoDB, Cognito, EventBridge, SQS, SNS, CloudWatch, Secrets Manager, S3 | long-standing services in Mumbai; **not individually re-verified from a fetched page this phase** | high but unconfirmed; the first change set fails immediately if something is missing |
| CloudFront | global service; the template only chooses a price class (`PriceClass_100` in dev) | documented |
| Amazon Bedrock | Anthropic models are offered to India customers through **India cross-Region inference** (Mumbai and Hyderabad, data stays in India) and also through **global** profiles (data may leave India); exact model ids not verified; Bedrock is OFF in this deployment | search results only; verify before enabling |
| Data residency | `ap-south-1` keeps DynamoDB, Cognito user records, logs and the SQS payloads inside India. CloudFront caches only the static front end and never `/api/*` responses (the API cache policy disables caching). If Bedrock is ever enabled, use only an India geographic profile, not a global one | design property, not verified on AWS |
| Latency (Delhi to Mumbai) | expected tens of milliseconds, plus CloudFront edge termination; **not measured** | assumption |
| Pricing | Mumbai is typically priced above US East; the cost model assumes about 14% more for DynamoDB and reads CloudFront from the India column | see [aws-cost-controls.md](aws-cost-controls.md) |
| IAM Identity Center home region / Budgets / billing APIs | these are global or live in `us-east-1`; they are not resources of this stack | documented |

**Why not Hyderabad (`ap-south-2`):** Location routes are not listed there, and fewer services and capacity are guaranteed in a newer region. **Why not Singapore or US East:** no latency or price advantage for Delhi users and weaker data-residency story.

An optional check you can run yourself once authenticated (read-only, prints service identifiers available in the region; it does not prove each feature): `aws ssm get-parameters-by-path --path /aws/service/global-infrastructure/regions/ap-south-1/services --query "Parameters[].Name" --region ap-south-1`.

## 6. Deployment permissions, by reading the template

Reviewed by reading `infra/aws/template.yaml` and `budget.yaml`, not by running anything. Two proposals, both **not created**:

- [infra/aws/iam/deployer-caller-policy.proposal.json](../infra/aws/iam/deployer-caller-policy.proposal.json): what **you** need. It can start change sets on `warmlink-*` stacks, pass one named role to CloudFormation, upload the front end, invalidate the cache, read logs and metrics, and (marked BOOTSTRAP ONLY) run the first-officer tool. It cannot create users, keys, roles or policies, and explicitly denies Bedrock, SES, Location, WAF, SNS publish, Organizations and Cost Explorer.
- [infra/aws/iam/cfn-service-role-policy.proposal.json](../infra/aws/iam/cfn-service-role-policy.proposal.json) with [the trust policy](../infra/aws/iam/cfn-service-role-trust.proposal.json): what **CloudFormation** needs, held by a role named `warmlink-cfn-deploy`. Resource ARNs are scoped by the `warmlink-dev-` prefix wherever AWS lets names be scoped. The exceptions (CloudFront, Cognito pool ids, Lambda event-source mappings, log delivery) have no name to scope by and are listed in the file.

Why a service role: the person deploying then needs almost none of the creation rights, so a stolen deployer session cannot create arbitrary resources; it can only ask CloudFormation to apply this template.

**Known residual risk (recorded, not fixed):** the service role can create an IAM role named `warmlink-dev-*` with any inline policy, because the template does not set a *permissions boundary* on its roles. A reviewer should treat the service role as powerful and keep it assumable only by CloudFormation (the trust policy does this). The fix, a boundary parameter on the four roles plus a matching `iam:PermissionsBoundary` condition, is listed as a Phase 5D.3 item.

**Not verified:** that these lists are *sufficient*. CloudFormation names the missing action when a change set or stack operation fails; expect one or two additions on the first run. The preflight tool can simulate the person's actions with the IAM policy simulator (a pass means "not obviously missing"; it ignores service control policies).

## 7. The read-only preflight (ready, not yet run)

```text
py -3.12 -X utf8 -B tools\aws_preflight.py --i-authorise-read-only-aws-calls --profile warmlink-dev --region ap-south-1
```

It makes only `Get*`, `List*`, `Describe*` and `SimulatePrincipalPolicy` calls from a fixed list, masks every 12-digit number, warns about long-lived keys and a root identity, and reports `LIMITED` instead of failing when a permission is missing. It exits 3 on a blocker (root). Add `--direct-deploy` only if you will deploy **without** the service role. The boto3 client it uses is not part of the application's dependencies; run it from the validation venv (`D:\wl_venv_5d1\Scripts\python.exe`).

What it checks against the botocore request models is recorded in `tools/validate_sdk_contracts.py stubbed` (22 checks, all passing). That check **found a defect** in the first version of the tool (`GetCredits` requires a start date) before any real call was made. The semantics of that date window are not documented in the model, so the credit list should be compared with the console.

## 8. Decisions that are yours

| # | Decision | Recommendation |
|---|---|---|
| 1 | Account plan and where the credits live | read it first; it decides Path A vs B |
| 2 | Who creates the IAM user, the two policies and the `warmlink-cfn-deploy` role | you, in the console, after reviewing the proposals |
| 3 | Whether I may install AWS CLI v2 (administrator approval) | yes, or install it yourself |
| 4 | Read-only AWS access for the preflight | approve once the identity is `aws login` or SSO, never root |
| 5 | The monthly ceiling | 25 USD gross to start ([aws-cost-controls.md](aws-cost-controls.md)) |
| 6 | The email address for budget and alarm notifications | yours; it must never be committed |

## 9. Verdict for this document

Account readiness is **NOT VERIFIED**, not "failed": every unknown above needs your authentication. Offline preparation is complete.

## Sources used

- Amazon Location endpoints and quotas: https://docs.aws.amazon.com/general/latest/gr/location.html
- AWS Free Tier plans and credits: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html and https://aws.amazon.com/free/terms
- AWS Budgets `CostTypes` (credits default true): https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_budgets_CostTypes.html
- Cost-allocation tag activation timing: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/activating-tags.html
- `aws login`: https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html
- IAM Identity Center instances: https://docs.aws.amazon.com/singlesignon/latest/userguide/identity-center-instances.html
- Bedrock India inference: https://aws.amazon.com/blogs/machine-learning/amazon-bedrock-expands-claude-model-availability-to-india-cross-region-inference/
