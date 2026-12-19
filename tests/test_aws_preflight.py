"""Phase 5D.2: the read-only AWS preflight tool and the proposed deployment policies. NOTHING HERE TALKS TO AWS: clients are fakes, and the policy files are only read.

What this proves: the tool cannot reach any operation outside its read-only allow-list, it masks account numbers, it flags root and long-lived keys, it degrades to
"could not check" when a permission is missing, and the proposed IAM policies are well-formed, contain no wildcard actions or account numbers, and give the person
deploying no power to create users, keys or roles. What it does NOT prove: that any policy is sufficient (only the first real change set can show that).
"""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import aws_preflight as pf  # noqa: E402

IAM = ROOT / "infra" / "aws" / "iam"
ACCT = "123456789012"


class Denied(Exception):
    def __init__(self, code="AccessDenied"):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class Fake:
    """A client whose methods are looked up in a dict of callables or canned values; unlisted methods are an AccessDenied."""

    def __init__(self, table):
        self.table, self.calls = table, []

    def __getattr__(self, name):
        def call(**kw):
            self.calls.append((name, kw))
            v = self.table.get(name, Denied())
            if isinstance(v, Exception):
                raise v
            return v(**kw) if callable(v) else v
        return call


def clients(arn=f"arn:aws:sts::{ACCT}:assumed-role/AWSReservedSSO_Dev_abc123/person", **over):
    base = {
        "sts": {"get_caller_identity": {"Account": ACCT, "Arn": arn, "UserId": "X"}},
        "iam": {"get_role": {"Role": {"Arn": f"arn:aws:iam::{ACCT}:role/aws-reserved/sso.amazonaws.com/AWSReservedSSO_Dev_abc123"}},
                "simulate_principal_policy": lambda **kw: {"EvaluationResults": [{"EvalActionName": a, "EvalDecision": "allowed"} for a in kw["ActionNames"]]}},
        "freetier": {"get_account_plan_state": {"accountPlanType": "PAID", "accountPlanStatus": "ACTIVE", "accountPlanRemainingCredits": {"amount": 80.5, "unit": "USD"}}},
        "billing": {"get_credits": {"credits": [{"creditType": "PROMOTIONAL", "creditStatus": "ENABLED", "initialAmount": {"currencyAmount": "100", "currencyCode": "USD"},
                                                 "remainingAmount": {"currencyAmount": "80.50", "currencyCode": "USD"}, "applicableProductNames": ["AWS Lambda", "Amazon DynamoDB"],
                                                 "startDate": "2026-12-01", "endDate": "2027-11-30"}]}},
        "budgets": {"describe_budgets": {"Budgets": []}},
        "lambda": {"get_account_settings": {"AccountLimit": {"ConcurrentExecutions": 1000, "UnreservedConcurrentExecutions": 1000}}},
        "cloudformation": {"list_stacks": {"StackSummaries": []}},
        "dynamodb": {"list_tables": {"TableNames": []}},
    }
    base.update(over)
    return {k: Fake(v) for k, v in base.items()}


def run(cl, env=None, **kw):
    lines = []
    rep = pf.run(cl, "ap-south-1", env=env if env is not None else {}, out=lines.append, **kw)
    return rep, "\n".join(lines)


class Allowlist(unittest.TestCase):
    def test_nothing_outside_the_allow_list_is_reachable(self):
        ro = pf.ReadOnly("iam", Fake({}))
        for name in ("create_role", "put_role_policy", "delete_role", "attach_role_policy", "create_access_key", "create_user"):
            with self.assertRaises(pf.NotReadOnly):
                getattr(ro, name)
        with self.assertRaises(pf.NotReadOnly):
            pf.ReadOnly("billing", Fake({})).redeem_credits
        with self.assertRaises(pf.NotReadOnly):
            pf.ReadOnly("billing", Fake({})).transfer_credit
        with self.assertRaises(pf.NotReadOnly):
            pf.ReadOnly("freetier", Fake({})).upgrade_account_plan

    def test_every_allowed_call_is_a_read_by_name(self):
        for service, method in pf.ALLOWED:
            self.assertRegex(method, r"^(get|list|describe|simulate)_", (service, method))
            self.assertNotRegex(method, r"create|delete|put|update|modify|redeem|transfer|upgrade|attach|tag|set_|invoke|publish|send|run_|start|stop", (service, method))

    def test_cost_explorer_is_not_called_because_each_request_is_billed(self):
        self.assertFalse([s for s, _ in pf.ALLOWED if s == "ce"])


class Behaviour(unittest.TestCase):
    def test_a_healthy_identity_reports_ok_and_masks_the_account(self):
        rep, out = run(clients())
        self.assertNotIn(ACCT, out)
        self.assertIn("********9012", out)
        self.assertIn("IAM Identity Center role", out)
        self.assertEqual(rep.blockers(), [])
        self.assertIn("80.50", out)
        self.assertIn("AWS Lambda", out)

    def test_get_credits_is_sent_the_start_date_the_real_model_requires(self):
        """Found by tools/validate_sdk_contracts.py stubbed: the real GetCredits model requires startDate, which a loose fake would never notice."""
        cl = clients()
        run(cl)
        kw = [k for n, k in cl["billing"].calls if n == "get_credits"][0]
        self.assertEqual(kw["accountId"], ACCT)
        self.assertLess(kw["startDate"], kw["endDate"])

    def test_every_twelve_digit_number_is_masked_wherever_it_appears(self):
        cl = clients(cloudformation={"list_stacks": {"StackSummaries": [{"StackName": "warmlink-dev", "StackStatus": "CREATE_COMPLETE"}]}},
                     budgets={"describe_budgets": {"Budgets": [{"BudgetName": f"b-{ACCT}", "BudgetType": "COST", "TimeUnit": "MONTHLY", "BudgetLimit": {"Amount": "25", "Unit": "USD"}}]}})
        _, out = run(cl)
        self.assertNotRegex(out, r"(?<!\d)\d{12}(?!\d)")

    def test_root_is_a_blocker(self):
        rep, out = run(clients(arn=f"arn:aws:iam::{ACCT}:root"))
        self.assertEqual([r[0] for r in rep.blockers()], ["identity"])
        self.assertIn("never deploy as root", out)

    def test_a_long_lived_key_is_warned_about_and_never_printed(self):
        env = {"AWS_ACCESS_KEY_ID": "AKIAEXAMPLEEXAMPLE12", "AWS_SECRET_ACCESS_KEY": "not-a-real-secret-value", "AWS_SESSION_TOKEN": "tok-not-real"}
        _, out = run(clients(), env=env)
        self.assertIn("long-lived", out)
        for secret in env.values():
            self.assertNotIn(secret, out)

    def test_missing_permissions_become_limited_not_failures(self):
        cl = clients(freetier={}, billing={}, budgets={}, iam={"get_role": Denied(), "simulate_principal_policy": Denied()}, dynamodb={}, cloudformation={}, **{"lambda": {}})
        rep, out = run(cl)
        statuses = {r[0]: r[1] for r in rep.rows}
        for k in ("account plan", "credits", "budgets", "permission simulation", "stacks", "tables", "lambda concurrency"):
            self.assertEqual(statuses[k], "LIMITED", k)
        self.assertIn("Billing", out)

    def test_a_budget_that_counts_credits_is_flagged(self):
        b = {"BudgetName": "warmlink-monthly", "BudgetType": "COST", "TimeUnit": "MONTHLY", "BudgetLimit": {"Amount": "25", "Unit": "USD"}, "CostTypes": {"IncludeCredit": True}}
        rep, out = run(clients(budgets={"describe_budgets": {"Budgets": [b]}}))
        self.assertEqual({r[0]: r[1] for r in rep.rows}["budget"], "WARN")
        self.assertIn("COUNTED", out)
        b["CostTypes"]["IncludeCredit"] = False
        rep, _ = run(clients(budgets={"describe_budgets": {"Budgets": [b]}}))
        self.assertEqual({r[0]: r[1] for r in rep.rows}["budget"], "OK")

    def test_a_free_plan_account_and_low_lambda_concurrency_are_warnings(self):
        cl = clients(freetier={"get_account_plan_state": {"accountPlanType": "FREE", "accountPlanStatus": "ACTIVE", "accountPlanRemainingCredits": {"amount": 100.0, "unit": "USD"}}},
                     **{"lambda": {"get_account_settings": {"AccountLimit": {"ConcurrentExecutions": 10, "UnreservedConcurrentExecutions": 10}}}})
        rep, out = run(cl)
        st = {r[0]: r[1] for r in rep.rows}
        self.assertEqual((st["account plan"], st["lambda concurrency"]), ("WARN", "WARN"))
        self.assertIn("limited to some services", out)

    def test_existing_stacks_and_tables_with_the_prefix_are_reported(self):
        cl = clients(cloudformation={"list_stacks": {"StackSummaries": [{"StackName": "warmlink-dev", "StackStatus": "CREATE_COMPLETE"},
                                                                       {"StackName": "warmlink-old", "StackStatus": "DELETE_COMPLETE"}, {"StackName": "other", "StackStatus": "CREATE_COMPLETE"}]}},
                     dynamodb={"list_tables": {"TableNames": ["warmlink-dev-data", "unrelated"]}})
        _, out = run(cl)
        self.assertIn("1 existing stack(s)", out)
        self.assertIn("warmlink-dev-data", out)

    def test_the_simulator_gets_the_role_arn_not_the_session_arn_and_only_reads(self):
        cl = clients()
        run(cl)
        self.assertEqual(cl["iam"].calls[0][0], "get_role")
        self.assertEqual(cl["iam"].calls[0][1], {"RoleName": "AWSReservedSSO_Dev_abc123"})
        sim = [c for c in cl["iam"].calls if c[0] == "simulate_principal_policy"]
        self.assertTrue(sim)
        self.assertIn("role/aws-reserved/sso.amazonaws.com", sim[0][1]["PolicySourceArn"])
        called = {(k, name) for k, f in cl.items() for name, _ in f.calls}
        self.assertTrue(called <= {(s, m) for s, m in pf.ALLOWED}, called - pf.ALLOWED)

    def test_the_simulator_checks_the_person_by_default_and_the_service_role_only_when_asked(self):
        person = set(pf.proposal_actions())
        direct = set(pf.proposal_actions(direct=True))
        self.assertIn("cloudformation:CreateChangeSet", person)
        self.assertNotIn("iam:CreateRole", person)
        self.assertIn("iam:CreateRole", direct)

    def test_main_refuses_without_the_flag_and_without_a_region(self):
        out = []
        self.assertEqual(pf.main([], out=out.append), 2)
        self.assertEqual(pf.main(["--i-authorise-read-only-aws-calls"], clients=clients(), out=out.append), 1)
        self.assertIn("no region", out[-1])
        self.assertEqual(pf.main(["--i-authorise-read-only-aws-calls", "--region", "ap-south-1"], clients=clients(), env={}, out=out.append), 0)

    def test_an_unusable_identity_stops_everything_else(self):
        cl = clients(sts={"get_caller_identity": Denied("ExpiredToken")})
        out = []
        code = pf.main(["--i-authorise-read-only-aws-calls", "--region", "ap-south-1"], clients=cl, out=out.append)
        self.assertEqual(code, 1)
        self.assertIn("Nothing was checked", out[-1])
        self.assertFalse(cl["billing"].calls)


class ProposedPolicies(unittest.TestCase):
    FILES = ("deployer-caller-policy.proposal.json", "cfn-service-role-policy.proposal.json", "cfn-service-role-trust.proposal.json")

    def load(self, name):
        return json.loads((IAM / name).read_text(encoding="utf-8"))

    def test_the_files_are_valid_json_and_say_they_are_proposals(self):
        for f in self.FILES:
            doc = self.load(f)
            self.assertIn("PROPOSAL, NOT CREATED", doc["Comment"])
            self.assertTrue(doc["Statement"])

    def test_no_account_number_or_credential_is_written_in_them(self):
        for f in self.FILES:
            text = (IAM / f).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?<!\d)\d{12}(?!\d)")
            self.assertNotRegex(text, r"(?i)AKIA|ASIA[A-Z0-9]{8}|secret_access|aws_session_token")
            self.assertIn("<ACCOUNT_ID>", text)

    def test_no_wildcard_action_is_allowed(self):
        for f in self.FILES[:2]:
            for st in self.load(f)["Statement"]:
                if st["Effect"] == "Allow":
                    acts = [st["Action"]] if isinstance(st["Action"], str) else st["Action"]
                    for a in acts:
                        self.assertNotIn("*", a, (f, st["Sid"], a))

    def test_a_wildcard_resource_is_only_where_aws_gives_no_name_to_scope_by(self):
        allowed_star = {"LambdaEventSourceMappings", "LogDeliveryForApiAccessLogs", "SecretsManagerRandomValue", "CloudFrontIdsAreGeneratedSoNoNameScope",
                        "ReadOnlyOverview", "CloudFrontInvalidationAndRead", "SmokeTestObservation", "NeverTheseEvenByMistake"}
        for f in self.FILES[:2]:
            for st in self.load(f)["Statement"]:
                res = [st["Resource"]] if isinstance(st["Resource"], str) else st["Resource"]
                if "*" in res:
                    self.assertIn(st["Sid"], allowed_star, (f, st["Sid"]))

    def test_the_person_deploying_cannot_create_users_keys_or_roles(self):
        doc = self.load("deployer-caller-policy.proposal.json")
        allowed = {a for st in doc["Statement"] if st["Effect"] == "Allow" for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"])}
        for forbidden in ("iam:CreateUser", "iam:CreateAccessKey", "iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:CreatePolicy", "ce:GetCostAndUsage"):
            self.assertNotIn(forbidden, allowed)
        deny = [a for st in doc["Statement"] if st["Effect"] == "Deny" for a in st["Action"]]
        for must in ("iam:CreateAccessKey", "iam:CreateUser", "iam:CreateRole", "bedrock:*", "ses:*", "ce:*"):
            self.assertIn(must, deny)

    def test_pass_role_is_limited_to_one_named_role_and_to_cloudformation(self):
        doc = self.load("deployer-caller-policy.proposal.json")
        st = [s for s in doc["Statement"] if "iam:PassRole" in (s["Action"] if isinstance(s["Action"], list) else [s["Action"]])]
        self.assertEqual(len(st), 1)
        self.assertEqual(st[0]["Resource"], "arn:aws:iam::<ACCOUNT_ID>:role/warmlink-cfn-deploy")
        self.assertEqual(st[0]["Condition"]["StringEquals"]["iam:PassedToService"], "cloudformation.amazonaws.com")

    def test_the_service_role_cannot_enable_the_optional_paid_services(self):
        doc = self.load("cfn-service-role-policy.proposal.json")
        deny = [a for st in doc["Statement"] if st["Effect"] == "Deny" for a in st["Action"]]
        for must in ("bedrock:*", "geo-routes:*", "ses:*", "wafv2:*", "sns:Publish"):
            self.assertIn(must, deny)
        allow = {a for st in doc["Statement"] if st["Effect"] == "Allow" for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"])}
        self.assertFalse({a for a in allow if a.split(":")[0] in ("bedrock", "ses", "wafv2", "geo-routes", "geo")})

    def test_trust_policy_names_only_cloudformation_in_this_account(self):
        st = self.load("cfn-service-role-trust.proposal.json")["Statement"][0]
        self.assertEqual(st["Principal"], {"Service": "cloudformation.amazonaws.com"})
        self.assertIn("aws:SourceAccount", st["Condition"]["StringEquals"])

    def test_service_role_resources_follow_the_template_naming(self):
        """Each named-resource scope must still match a prefix the template really uses, so a rename cannot silently break the proposal."""
        tpl = (ROOT / "infra" / "aws" / "template.yaml").read_text(encoding="utf-8")
        self.assertIn('"${ProjectName}-${Environment}-data"', tpl)
        self.assertIn('"/aws/lambda/${ProjectName}-${Environment}-api"', tpl)
        self.assertIn("/aws/apigateway/", tpl.split("ApiAccessLogGroup:")[1][:300])
        res = json.dumps(self.load("cfn-service-role-policy.proposal.json"))
        for token in ("table/warmlink-dev-*", "function:warmlink-dev-*", "log-group:/aws/apigateway/warmlink-dev-*", "sqs:<REGION>:<ACCOUNT_ID>:warmlink-dev-*"):
            self.assertIn(token, res)


if __name__ == "__main__":
    unittest.main()
