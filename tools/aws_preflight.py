"""READ-ONLY AWS preflight for WarmLink: who am I, which region, is this a deployable identity, what credits and budgets exist.

    py -3.12 -X utf8 -B tools/aws_preflight.py --i-authorise-read-only-aws-calls [--profile NAME] [--region ap-south-1]

It makes only `Get*`, `List*`, `Describe*` and `SimulatePrincipalPolicy` calls, chosen from a fixed allow-list (ALLOWED below). Anything else raises before a request is made, and a
test pins that no allowed name could create, change, delete, redeem or transfer anything. It creates no resource, changes no policy and starts no billable service.
The account number is masked everywhere it is printed (only the last four digits), and no credential, token or session value is ever read into the output.

What it can and cannot tell you (none of this has been run against AWS: the tests use fakes, and the request shapes were checked against the botocore service models):
  * identity: account (masked), identity type (root, IAM user, IAM Identity Center role, other role), region, and whether long-lived keys appear to be in use.
  * plan and credits: `freetier:GetAccountPlanState` and `billing:GetCredits`, if the identity may call them. Otherwise it says so and you read the Billing console.
  * budgets: existing ones, and whether each counts credits (a budget that does hides credit-funded spending).
  * limits: the Lambda account concurrency limit (a new account can have as little as 10).
  * name clashes: existing CloudFormation stacks and DynamoDB tables that begin with the project prefix.
  * permissions: the IAM policy simulator for the deployment actions. It ignores service control policies and the real resource, so a pass is "not obviously missing", not proof.
It deliberately does NOT call Cost Explorer: each Cost Explorer API request is itself billed.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROPOSALS = ROOT / "infra" / "aws" / "iam"

# (service, method) pairs this tool may call. Nothing outside the list can be reached through ReadOnly.
ALLOWED = {
    ("sts", "get_caller_identity"),
    ("iam", "get_role"),
    ("iam", "simulate_principal_policy"),
    ("freetier", "get_account_plan_state"),
    ("billing", "get_credits"),
    ("budgets", "describe_budgets"),
    ("lambda", "get_account_settings"),
    ("cloudformation", "list_stacks"),
    ("dynamodb", "list_tables"),
}
GLOBAL_BILLING_REGION = "us-east-1"          # the billing, free-tier and budgets endpoints are global and live here
LIVE_STACK_STATUSES_EXCLUDED = ("DELETE_COMPLETE",)

ACCOUNT_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")


class NotReadOnly(Exception):
    pass


def mask_account(account):
    s = str(account or "")
    return "********" + s[-4:] if len(s) >= 4 else "(unknown)"


def scrub(text):
    """Mask every 12-digit run (an account number) in anything about to be printed."""
    return ACCOUNT_RE.sub(lambda m: mask_account(m.group(0)), str(text))


class ReadOnly:
    """Wraps a client so only allow-listed read calls get through."""

    def __init__(self, service, client):
        self._service, self._client = service, client

    def __getattr__(self, name):
        if (self._service, name) not in ALLOWED:
            raise NotReadOnly(f"{self._service}.{name} is not on the read-only allow-list")
        return getattr(self._client, name)


def classify_identity(arn):
    """-> (kind, role_name or None). Kinds: root, iam_user, sso_role, role, federated, unknown."""
    a = str(arn or "")
    if a.endswith(":root"):
        return "root", None
    if ":assumed-role/" in a:
        role = a.split(":assumed-role/", 1)[1].split("/")[0]
        return ("sso_role" if role.startswith("AWSReservedSSO_") else "role"), role
    if ":user/" in a:
        return "iam_user", None
    if ":federated-user/" in a:
        return "federated", None
    return "unknown", None


def error_code(exc):
    resp = getattr(exc, "response", None) or {}
    return (resp.get("Error") or {}).get("Code") or type(exc).__name__


class Report:
    def __init__(self, out=print):
        self.out, self.rows = out, []

    def add(self, check, status, detail):
        """status: OK, WARN, LIMITED (could not check), BLOCKER."""
        self.rows.append((check, status, scrub(detail)))
        self.out(f"[{status:<7}] {check}: {scrub(detail)}")

    def blockers(self):
        return [r for r in self.rows if r[1] == "BLOCKER"]


def proposal_actions(direct=False):
    """Concrete (non-wildcard) Allow actions of the proposed policies, for the simulator. By default only the PERSON's policy: the service role holds the
    resource-creating actions. With direct=True (no service role, the person deploys with their own rights) both are included."""
    acts = set()
    for f in sorted(PROPOSALS.glob("*-policy.proposal.json")):     # the trust policy is not an action list
        if not direct and f.name.startswith("cfn-service-role"):
            continue
        for st in json.loads(f.read_text(encoding="utf-8")).get("Statement", []):
            if st.get("Effect") != "Allow":
                continue
            a = st.get("Action", [])
            for x in ([a] if isinstance(a, str) else a):
                if "*" not in x:
                    acts.add(x)
    return sorted(acts)


def check_identity(c, rep, env):
    ident = c["sts"].get_caller_identity()
    kind, role = classify_identity(ident.get("Arn"))
    label = {"root": "ROOT USER", "iam_user": "IAM user", "sso_role": "IAM Identity Center role", "role": "assumed role",
             "federated": "federated user", "unknown": "unrecognised"}[kind]
    rep.add("identity", "BLOCKER" if kind == "root" else "OK", f"account {mask_account(ident.get('Account'))}, {label}"
            + (" (never deploy as root: create an administrative or deployment identity and stop using root)" if kind == "root" else ""))
    key_id = (env.get("AWS_ACCESS_KEY_ID") or "")
    if key_id.startswith("AKIA"):
        rep.add("credential type", "WARN", "a long-lived access key (AKIA...) is in the environment; prefer IAM Identity Center or a short-lived role. The key itself is not shown.")
    elif key_id.startswith("ASIA"):
        rep.add("credential type", "OK", "temporary credentials (ASIA...) are in the environment")
    return ident, kind, role


def check_plan_and_credits(c, rep, account):
    try:
        st = c["freetier"].get_account_plan_state()
        rem = st.get("accountPlanRemainingCredits") or {}
        rep.add("account plan", "WARN" if st.get("accountPlanType") == "FREE" else "OK",
                f"type={st.get('accountPlanType')} status={st.get('accountPlanStatus')} remaining credits={rem.get('amount')} {rem.get('unit', '')} "
                f"expires={st.get('accountPlanExpirationDate')}"
                + ("  (a FREE plan account is limited to some services, expires after six months and can be upgraded to PAID in the console; see docs/aws-account-readiness.md)"
                   if st.get("accountPlanType") == "FREE" else ""))
    except Exception as exc:
        rep.add("account plan", "LIMITED", f"not readable ({error_code(exc)}). Check Billing and Cost Management > Credits, and Account > Account plan, in the console.")
    try:
        # startDate is a REQUIRED member of the real request model (found by the contract check). What the window selects (credits starting, ending or active within it)
        # is not documented in the model, so a deliberately wide one is used; read the amounts against the console.
        now = datetime.now(timezone.utc)
        credits = c["billing"].get_credits(accountId=account, startDate=now - timedelta(days=3 * 365), endDate=now + timedelta(days=3 * 365)).get("credits", [])
        if not credits:
            rep.add("credits", "WARN", "the call worked and returned no credits for this account (they may sit on another account in an organisation)")
        for cr in credits:
            rem, ini = cr.get("remainingAmount") or {}, cr.get("initialAmount") or {}
            prods = cr.get("applicableProductNames") or []
            rep.add("credit", "OK" if cr.get("creditStatus", "ENABLED") == "ENABLED" else "WARN",
                    f"{cr.get('creditType')} remaining {rem.get('currencyAmount')} of {ini.get('currencyAmount')} {rem.get('currencyCode', '')}, "
                    f"valid {str(cr.get('startDate'))[:10]} to {str(cr.get('endDate'))[:10]}, applies to {len(prods)} named product(s): "
                    + (", ".join(prods[:12]) + (" ..." if len(prods) > 12 else "") if prods else "(none listed: read the credit's terms in the console)"))
    except Exception as exc:
        rep.add("credits", "LIMITED", f"not readable ({error_code(exc)}). Read the Credits page in the Billing console and record balance, expiry and eligible services.")


def check_budgets(c, rep, account):
    try:
        budgets = c["budgets"].describe_budgets(AccountId=account).get("Budgets", [])
    except Exception as exc:
        rep.add("budgets", "LIMITED", f"not readable ({error_code(exc)}). Look at Billing > Budgets in the console.")
        return
    if not budgets:
        rep.add("budgets", "WARN", "no budget exists: create the budget stack first (docs/aws-deployment-runbook.md step 5)")
    for b in budgets:
        counts_credit = (b.get("CostTypes") or {}).get("IncludeCredit", True)
        lim = (b.get("BudgetLimit") or {})
        rep.add("budget", "WARN" if counts_credit and b.get("BudgetType") == "COST" else "OK",
                f"{b.get('BudgetName')}: {b.get('BudgetType')} {b.get('TimeUnit')} limit {lim.get('Amount')} {lim.get('Unit', '')}, credits "
                + ("COUNTED (credit-funded spending will not reach the limit)" if counts_credit else "not counted (alerts follow gross usage)"))


def check_lambda_limit(c, rep):
    try:
        lim = c["lambda"].get_account_settings().get("AccountLimit", {})
        n = lim.get("ConcurrentExecutions")
        rep.add("lambda concurrency", "WARN" if (n or 0) < 100 else "OK",
                f"account limit {n}, unreserved {lim.get('UnreservedConcurrentExecutions')}"
                + ("; low: a burst will be throttled, and reserved concurrency would fail a deployment (see the deployment plan)" if (n or 0) < 100 else ""))
    except Exception as exc:
        rep.add("lambda concurrency", "LIMITED", f"not readable ({error_code(exc)})")


def check_name_clashes(c, rep, prefix):
    try:
        stacks, token = [], None
        while True:
            r = c["cloudformation"].list_stacks(**({"NextToken": token} if token else {}))
            stacks += r.get("StackSummaries", [])
            token = r.get("NextToken")
            if not token:
                break
        live = [s["StackName"] for s in stacks if s["StackName"].startswith(prefix) and s.get("StackStatus") not in LIVE_STACK_STATUSES_EXCLUDED]
        rep.add("stacks", "WARN" if live else "OK", f"{len(live)} existing stack(s) begin with '{prefix}'" + (": " + ", ".join(live) if live else ""))
    except Exception as exc:
        rep.add("stacks", "LIMITED", f"not readable ({error_code(exc)})")
    try:
        names, token = [], None
        while True:
            r = c["dynamodb"].list_tables(**({"ExclusiveStartTableName": token} if token else {}))
            names += r.get("TableNames", [])
            token = r.get("LastEvaluatedTableName")
            if not token:
                break
        clash = [n for n in names if n.startswith(prefix)]
        rep.add("tables", "WARN" if clash else "OK", f"{len(clash)} existing DynamoDB table(s) begin with '{prefix}'" + (": " + ", ".join(clash) if clash else ""))
    except Exception as exc:
        rep.add("tables", "LIMITED", f"not readable ({error_code(exc)})")


def check_permissions(c, rep, arn, kind, role, direct=False):
    actions = proposal_actions(direct)
    if not actions:
        rep.add("permission simulation", "LIMITED", "no proposal files found, nothing to simulate")
        return
    source = arn
    try:
        if role:                                                   # the simulator wants the IAM role ARN, not the session ARN
            source = c["iam"].get_role(RoleName=role)["Role"]["Arn"]
        denied = []
        for i in range(0, len(actions), 50):
            r = c["iam"].simulate_principal_policy(PolicySourceArn=source, ActionNames=actions[i:i + 50], ResourceArns=["*"])
            denied += [e["EvalActionName"] for e in r.get("EvaluationResults", []) if e.get("EvalDecision") != "allowed"]
        if denied:
            rep.add("permission simulation", "WARN", f"{len(denied)} of {len(actions)} deployment actions are not allowed for this identity, e.g. " + ", ".join(sorted(denied)[:10]))
        else:
            rep.add("permission simulation", "OK", f"all {len(actions)} deployment actions are allowed (the simulator ignores SCPs and resource policies: not proof)")
    except Exception as exc:
        rep.add("permission simulation", "LIMITED", f"not run ({error_code(exc)}). The identity may not be allowed iam:GetRole / iam:SimulatePrincipalPolicy; the first change set will show the truth.")


def run(clients, region, prefix="warmlink", env=None, out=print, direct=False):
    c = {k: ReadOnly(k, v) for k, v in clients.items()}
    rep = Report(out)
    env = os.environ if env is None else env
    rep.add("region", "OK", region)
    ident, kind, role = check_identity(c, rep, env)
    account = ident.get("Account")
    check_plan_and_credits(c, rep, account)
    check_budgets(c, rep, account)
    check_lambda_limit(c, rep)
    check_name_clashes(c, rep, prefix)
    check_permissions(c, rep, ident.get("Arn"), kind, role, direct)
    rep.add("not checked", "LIMITED", "CloudFront account verification, service quotas other than Lambda, and Bedrock/Location access cannot be read here; see the runbook")
    return rep


def build_clients(profile, region):                                # pragma: no cover: needs boto3 and credentials
    import boto3
    sess = boto3.Session(profile_name=profile, region_name=region)
    g = GLOBAL_BILLING_REGION
    return {"sts": sess.client("sts"), "iam": sess.client("iam"), "lambda": sess.client("lambda"), "cloudformation": sess.client("cloudformation"),
            "dynamodb": sess.client("dynamodb"), "freetier": sess.client("freetier", region_name=g), "billing": sess.client("billing", region_name=g),
            "budgets": sess.client("budgets", region_name=g)}, sess.region_name


def main(argv=None, clients=None, env=None, out=print):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--i-authorise-read-only-aws-calls", action="store_true", dest="authorised")
    ap.add_argument("--profile")
    ap.add_argument("--region")
    ap.add_argument("--prefix", default="warmlink")
    ap.add_argument("--direct-deploy", action="store_true", help="also simulate the service-role actions (use when deploying without --role-arn)")
    args = ap.parse_args(argv)
    if not args.authorised:
        out("Refused: this makes read-only calls to AWS using your own credentials. Re-run with --i-authorise-read-only-aws-calls once you have approved it.")
        return 2
    region = args.region
    if clients is None:
        try:
            clients, sess_region = build_clients(args.profile, args.region)
        except Exception as exc:                                    # boto3 missing, no credentials, bad profile
            out(f"Not run: {type(exc).__name__}: {scrub(exc)}")
            return 1
        region = region or sess_region
    if not region:
        out("Not run: no region. Pass --region (the plan recommends ap-south-1) or set one in your profile.")
        return 1
    try:
        rep = run(clients, region, args.prefix, env, out, args.direct_deploy)
    except Exception as exc:                                        # the identity call itself failed: no credentials, expired token
        out(f"Not run: could not establish an identity ({error_code(exc)}). Nothing was checked.")
        return 1
    return 3 if rep.blockers() else 0


if __name__ == "__main__":
    sys.exit(main())
