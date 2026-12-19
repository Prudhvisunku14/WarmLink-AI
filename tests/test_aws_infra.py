"""Phase 5C: structural checks of the infrastructure templates (infra/aws/*.yaml). NOTHING IS DEPLOYED OR VALIDATED BY AWS.

What this proves: the template parses, every Ref / GetAtt / Sub / Condition points at something that exists, the security properties the design depends on
are present (no public bucket, origin access control, no wildcard allow, dead-letter queues, tags, retention, an append-only audit deny), and the handlers and
environment variables it names exist in the code. What it cannot prove: that any resource can be created in an account. (Phase 5D.1 additionally ran cfn-lint and `sam validate --lint` from an isolated
virtual environment: both accepted the template. They are not part of this suite because they need extra packages; the command is in docs/aws-local-testing.md.)
"""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("tools", "app", "."):
    sys.path.insert(0, str(ROOT / sub))
import simple_yaml  # noqa: E402

TEMPLATE = ROOT / "infra" / "aws" / "template.yaml"
BUDGET = ROOT / "infra" / "aws" / "budget.yaml"
PSEUDO = {"AWS::Region", "AWS::AccountId", "AWS::Partition", "AWS::StackName", "AWS::NoValue", "AWS::URLSuffix"}
TAGGABLE = {"AWS::DynamoDB::Table", "AWS::SQS::Queue", "AWS::SNS::Topic", "AWS::Events::EventBus", "AWS::SecretsManager::Secret", "AWS::S3::Bucket", "AWS::Logs::LogGroup",
            "AWS::IAM::Role", "AWS::CloudFront::Distribution"}


def walk(node, path=""):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")


class Template(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = simple_yaml.load(TEMPLATE)
        cls.res = cls.t["Resources"]
        cls.text = TEMPLATE.read_text(encoding="utf-8")

    def of_type(self, type_):
        return {k: v for k, v in self.res.items() if v["Type"] == type_}

    # ---------------------------------------------------------------- references
    def test_every_reference_resolves(self):
        params, conds, res = set(self.t["Parameters"]), set(self.t["Conditions"]), set(self.res)
        bad = []
        for path, node in walk({"R": self.res, "O": self.t["Outputs"], "G": self.t["Globals"], "C": self.t["Conditions"]}):
            if isinstance(node, dict) and "Ref" in node and len(node) == 1:
                target = node["Ref"]
                if target not in params | res | PSEUDO:
                    bad.append((path, target))
            if isinstance(node, dict) and "Fn::GetAtt" in node:
                target = node["Fn::GetAtt"]
                target = target[0] if isinstance(target, list) else target.split(".")[0]
                if target not in res:
                    bad.append((path, target))
            if isinstance(node, dict) and "Fn::Sub" in node:
                text = node["Fn::Sub"] if isinstance(node["Fn::Sub"], str) else node["Fn::Sub"][0]
                for name in re.findall(r"\$\{([^}!]+)\}", text):
                    if name.split(".")[0] not in params | res | PSEUDO:
                        bad.append((path, name))
            if isinstance(node, dict) and "Fn::If" in node and node["Fn::If"][0] not in conds:
                bad.append((path, node["Fn::If"][0]))
        for name, r in self.res.items():
            if "Condition" in r and r["Condition"] not in conds:
                bad.append((name, r["Condition"]))
            dep = r.get("DependsOn")
            for d in ([dep] if isinstance(dep, str) else dep or []):
                if d not in res:
                    bad.append((name, d))
        self.assertEqual(bad, [])

    def test_conditions_and_parameters_are_all_used(self):
        used = set(re.findall(r"\b(?:Fn::If|Condition)\b[^\n]*", self.text))
        for cond in self.t["Conditions"]:
            self.assertRegex(self.text, rf"\b{cond}\b.*|{cond}", cond)
            self.assertGreater(self.text.count(cond), 1, f"condition {cond} is declared but never used")
        for param in self.t["Parameters"]:
            self.assertGreater(len(re.findall(rf"\bRef: {param}\b|\${{{param}}}|\b{param}\b", self.text.split("Conditions:")[1])), 0, f"parameter {param} is never used")
        self.assertTrue(used)

    def test_no_circular_dependency_through_the_front_end(self):
        """CloudFront needs the API id; nothing the API depends on may need CloudFront. The public origin is therefore a parameter, not a reference."""
        env = self.t["Globals"]["Function"]["Environment"]["Variables"]
        for name, value in env.items():
            self.assertNotIn("Distribution", json.dumps(value), name)
        for fn in self.of_type("AWS::Serverless::Function").values():
            self.assertNotIn("Distribution", json.dumps(fn))

    # ---------------------------------------------------------------- storage and access
    def test_the_frontend_bucket_is_private_and_only_cloudfront_reads_it(self):
        bucket = self.res["FrontendBucket"]["Properties"]
        self.assertEqual(bucket["PublicAccessBlockConfiguration"], {"BlockPublicAcls": True, "BlockPublicPolicy": True, "IgnorePublicAcls": True, "RestrictPublicBuckets": True})
        self.assertEqual(bucket["OwnershipControls"]["Rules"][0]["ObjectOwnership"], "BucketOwnerEnforced")
        self.assertEqual(bucket["VersioningConfiguration"]["Status"], "Enabled")
        self.assertIn("ServerSideEncryptionConfiguration", bucket["BucketEncryption"])
        statements = self.res["FrontendBucketPolicy"]["Properties"]["PolicyDocument"]["Statement"]
        allows = [s for s in statements if s["Effect"] == "Allow"]
        self.assertEqual(len(allows), 1)
        self.assertEqual(allows[0]["Principal"], {"Service": "cloudfront.amazonaws.com"})
        self.assertEqual(allows[0]["Action"], "s3:GetObject")
        self.assertIn("AWS:SourceArn", allows[0]["Condition"]["StringEquals"], "restricted to this one distribution")
        self.assertTrue(any(s["Effect"] == "Deny" and s["Condition"]["Bool"]["aws:SecureTransport"] == "false" for s in statements))
        self.assertNotIn("AccessControl", bucket)
        self.assertNotIn("WebsiteConfiguration", bucket)
        self.assertNotIn("PublicRead", self.text)
        for other in self.of_type("AWS::S3::Bucket"):
            self.assertEqual(other, "FrontendBucket", "no other bucket without the same review")

    def test_cloudfront_uses_origin_access_control_not_the_legacy_identity(self):
        dist = self.res["Distribution"]["Properties"]["DistributionConfig"]
        front = next(o for o in dist["Origins"] if o["Id"] == "frontend")
        self.assertIn("OriginAccessControlId", front)
        self.assertEqual(front["S3OriginConfig"]["OriginAccessIdentity"], "")
        self.assertEqual(self.res["OriginAccessControl"]["Properties"]["OriginAccessControlConfig"]["SigningBehavior"], "always")
        self.assertNotIn("CloudFrontOriginAccessIdentity", self.text)

    def test_cloudfront_viewer_policy_and_api_behaviour(self):
        dist = self.res["Distribution"]["Properties"]["DistributionConfig"]
        self.assertEqual(dist["DefaultCacheBehavior"]["ViewerProtocolPolicy"], "redirect-to-https")
        api = dist["CacheBehaviors"][0]
        self.assertEqual((api["PathPattern"], api["TargetOriginId"], api["ViewerProtocolPolicy"]), ("/api/*", "api", "https-only"))
        cache = self.res["ApiCachePolicy"]["Properties"]["CachePolicyConfig"]
        self.assertEqual((cache["MinTTL"], cache["DefaultTTL"], cache["MaxTTL"]), (0, 0, 0), "API responses are never cached")
        origin = self.res["ApiOriginRequestPolicy"]["Properties"]["OriginRequestPolicyConfig"]
        self.assertNotIn("Host", origin["HeadersConfig"]["Headers"], "the viewer Host would break the API origin")
        self.assertEqual(origin["CookiesConfig"]["CookieBehavior"], "all")
        header = next(o for o in dist["Origins"] if o["Id"] == "api")["OriginCustomHeaders"][0]
        self.assertEqual(header["HeaderName"], "x-origin-verify")
        self.assertIn("resolve:secretsmanager", header["HeaderValue"]["Fn::Sub"])
        self.assertEqual(next(o for o in dist["Origins"] if o["Id"] == "api")["CustomOriginConfig"]["OriginProtocolPolicy"], "https-only")

    def test_security_headers_policy(self):
        cfg = self.res["SecurityHeaders"]["Properties"]["ResponseHeadersPolicyConfig"]["SecurityHeadersConfig"]
        csp = cfg["ContentSecurityPolicy"]["ContentSecurityPolicy"]
        for must in ("default-src 'self'", "frame-ancestors 'none'", "connect-src 'self'", "form-action 'self'"):
            self.assertIn(must, csp)
        self.assertNotIn("*", csp.replace("'self'", ""), "no wildcard source")
        self.assertEqual(cfg["FrameOptions"]["FrameOption"], "DENY")
        self.assertGreaterEqual(cfg["StrictTransportSecurity"]["AccessControlMaxAgeSec"], 31536000)

    def test_no_wildcard_cors_and_no_websocket_or_public_function_url(self):
        self.assertNotIn("CorsConfiguration", self.text)
        self.assertNotIn("AllowOrigins", self.text)
        self.assertNotIn("FunctionUrlConfig", self.text)
        self.assertNotIn("AWS::Lambda::Url", self.text)
        self.assertNotIn("AuthType: NONE", self.text)

    # ---------------------------------------------------------------- identity
    def test_cognito_is_admin_create_only_with_the_three_role_groups(self):
        pool = self.res["UserPool"]["Properties"]
        self.assertTrue(pool["AdminCreateUserConfig"]["AllowAdminCreateUserOnly"], "self sign-up cannot bypass the approval engine")
        self.assertGreaterEqual(pool["Policies"]["PasswordPolicy"]["MinimumLength"], 12)
        self.assertEqual(self.res["UserPool"]["DeletionPolicy"], "Retain")
        client = self.res["UserPoolClient"]["Properties"]
        self.assertFalse(client["GenerateSecret"])
        self.assertEqual(client["ExplicitAuthFlows"], ["ALLOW_ADMIN_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"])
        self.assertTrue(client["EnableTokenRevocation"])
        self.assertEqual(client["PreventUserExistenceErrors"], "ENABLED")
        self.assertLessEqual(client["AccessTokenValidity"], 60)
        self.assertEqual(sorted(g["Properties"]["GroupName"] for g in self.of_type("AWS::Cognito::UserPoolGroup").values()), ["duty-officers", "suppliers", "volunteers"])
        from aws.cognito import ROLE_GROUP
        self.assertEqual(sorted(ROLE_GROUP.values()), ["duty-officers", "suppliers", "volunteers"])

    def test_self_service_password_recovery_is_off_because_it_would_send_real_email(self):
        pool = next(iter(self.of_type("AWS::Cognito::UserPool").values()))["Properties"]
        mechanisms = [m["Name"] for m in pool["AccountRecoverySetting"]["RecoveryMechanisms"]]
        self.assertEqual(mechanisms, ["admin_only"], "Self-service recovery would let anyone holding the (public) client id make Cognito email reset codes")

    def test_the_viewer_address_header_is_forwarded_to_the_api_origin(self):
        policy = next(iter(self.of_type("AWS::CloudFront::OriginRequestPolicy").values()))["Properties"]["OriginRequestPolicyConfig"]
        self.assertIn("CloudFront-Viewer-Address", policy["HeadersConfig"]["Headers"])
        self.assertNotIn("Host", policy["HeadersConfig"]["Headers"])

    def test_secrets_are_generated_in_the_stack_and_never_written_in_it(self):
        secrets = self.of_type("AWS::SecretsManager::Secret")
        self.assertEqual(sorted(secrets), ["ApprovalsSecret", "CsrfSecret", "OriginVerifySecret"])
        for s in secrets.values():
            self.assertIn("GenerateSecretString", s["Properties"])
            self.assertNotIn("SecretString", s["Properties"])
        for path, node in walk(self.t):
            if isinstance(node, str):
                self.assertNotRegex(node, r"(?i)(AKIA[0-9A-Z]{16}|aws_secret_access_key|password\s*[:=]\s*\S{6,})", path)

    # ---------------------------------------------------------------- data and messaging
    def test_the_table_design(self):
        table = self.res["DataTable"]
        p = table["Properties"]
        self.assertEqual((table["DeletionPolicy"], table["UpdateReplacePolicy"]), ("Retain", "Retain"))
        self.assertEqual(p["BillingMode"], "PAY_PER_REQUEST")
        self.assertEqual([k["AttributeName"] for k in p["KeySchema"]], ["pk", "sk"])
        self.assertEqual(sorted(g["IndexName"] for g in p["GlobalSecondaryIndexes"]), ["gsi1", "gsi2"])
        self.assertEqual(p["TimeToLiveSpecification"], {"AttributeName": "ttl", "Enabled": True})
        self.assertTrue(p["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"])
        self.assertEqual(p["DeletionProtectionEnabled"], {"Fn::If": ["IsProd", True, False]})
        defined = {a["AttributeName"] for a in p["AttributeDefinitions"]}
        used = {k["AttributeName"] for k in p["KeySchema"]} | {k["AttributeName"] for g in p["GlobalSecondaryIndexes"] for k in g["KeySchema"]}
        self.assertEqual(defined, used, "DynamoDB rejects unused attribute definitions")
        from aws.config import AwsConfig
        self.assertEqual(AwsConfig(table_prefix="warmlink-dev").table_name, "warmlink-dev-data")
        self.assertEqual(p["TableName"], {"Fn::Sub": "${ProjectName}-${Environment}-data"})

    def test_every_queue_is_encrypted_and_every_working_queue_has_a_dead_letter_queue(self):
        queues = self.of_type("AWS::SQS::Queue")
        self.assertEqual(sorted(queues), ["EventDlq", "EventQueue", "JobDlq", "JobQueue", "RuleDlq"])
        for name, q in queues.items():
            self.assertTrue(q["Properties"]["SqsManagedSseEnabled"], name)
        for name, dlq in (("EventQueue", "EventDlq"), ("JobQueue", "JobDlq")):
            redrive = queues[name]["Properties"]["RedrivePolicy"]
            self.assertEqual(redrive["deadLetterTargetArn"], {"Fn::GetAtt": [dlq, "Arn"]})
            self.assertLessEqual(redrive["maxReceiveCount"], 5)
        self.assertGreaterEqual(queues["EventDlq"]["Properties"]["MessageRetentionPeriod"], queues["EventQueue"]["Properties"]["MessageRetentionPeriod"])
        for name, fn in (("EventQueue", "EventsFunction"), ("JobQueue", "WorkerFunction")):
            self.assertGreaterEqual(queues[name]["Properties"]["VisibilityTimeout"], 6 * self.res[fn]["Properties"]["Timeout"], "AWS recommends at least six times the function timeout")

    def test_the_rule_passes_only_the_event_detail_to_the_queue(self):
        """Found in Phase 5D.1: without InputPath the queue receives EventBridge's wrapper and every consumer would reject it."""
        rule = self.res["AppEventsRule"]["Properties"]
        self.assertEqual(rule["Targets"][0]["InputPath"], "$.detail")

    def test_event_rule_has_its_own_dead_letter_queue_and_only_it_may_send(self):
        rule = self.res["AppEventsRule"]["Properties"]
        self.assertEqual(rule["EventPattern"], {"source": ["warmlink.app"]})
        target = rule["Targets"][0]
        self.assertEqual(target["DeadLetterConfig"]["Arn"], {"Fn::GetAtt": ["RuleDlq", "Arn"]})
        self.assertIn("RetryPolicy", target)
        stmts = self.res["EventQueuePolicy"]["Properties"]["PolicyDocument"]["Statement"]
        allow = next(s for s in stmts if s["Effect"] == "Allow")
        self.assertEqual(allow["Condition"]["ArnEquals"]["aws:SourceArn"], {"Fn::GetAtt": ["AppEventsRule", "Arn"]})
        from aws.events import EventBridgeBus
        self.assertEqual(EventBridgeBus("b", client=object()).entries([{"id": "ev-00000001", "type": "pickup.created", "version": 1, "time": "t", "spec": "warmlink.event/1", "source": "warmlink.app",
                                                                           "correlation_id": "c", "subject": "s", "actor": "a", "data": {"pickup": "p", "qty": 1, "revision": 1}}])[0]["Source"], "warmlink.app")

    def test_event_source_mappings_report_batch_failures_and_the_worker_is_off(self):
        for fn, queue in (("EventsFunction", "EventQueue"), ("WorkerFunction", "JobQueue")):
            event = next(iter(self.res[fn]["Properties"]["Events"].values()))
            self.assertEqual(event["Type"], "SQS")
            self.assertEqual(event["Properties"]["FunctionResponseTypes"], ["ReportBatchItemFailures"])
            self.assertEqual(event["Properties"]["Queue"], {"Fn::GetAtt": [queue, "Arn"]})
        self.assertFalse(self.res["WorkerFunction"]["Properties"]["Events"]["Jobs"]["Properties"]["Enabled"], "heavy jobs are declared, not switched on")

    def test_schedules_are_off_unless_switched_on(self):
        for name in ("ReconcileRule", "HealthRule", "MaintenanceRule", "DispatchRule"):
            self.assertEqual(self.res[name]["Properties"]["State"], {"Fn::If": ["SchedulesOn", "ENABLED", "DISABLED"]})
            task = json.loads(self.res[name]["Properties"]["Targets"][0]["Input"])["task"]
            self.assertIn(task, ("reconcile", "health", "maintenance", "dispatch"))
        self.assertEqual(self.t["Parameters"]["SchedulesEnabled"]["Default"], "false")
        self.assertEqual(len(self.of_type("AWS::Lambda::Permission")), 4)

    # ---------------------------------------------------------------- IAM
    def allow_statements(self, role):
        stmts = []
        for s in self.res[role]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]:
            stmts.append(s["Fn::If"][1] if "Fn::If" in s else s)
        return stmts

    def test_no_wildcard_in_any_allow(self):
        for role in self.of_type("AWS::IAM::Role"):
            for s in self.allow_statements(role):
                if s["Effect"] != "Allow":
                    continue
                actions = [s["Action"]] if isinstance(s["Action"], str) else s["Action"]
                resources = s["Resource"] if isinstance(s["Resource"], list) else [s["Resource"]]
                for a in actions:
                    self.assertNotIn("*", a, (role, s["Sid"]))
                for r in resources:
                    self.assertNotEqual(r, "*", (role, s["Sid"]))
                    self.assertNotIn('"*"', json.dumps(r))
                self.assertNotIn("Principal", s)

    def test_no_managed_policies_and_no_admin_or_passrole(self):
        for name, role in self.of_type("AWS::IAM::Role").items():
            self.assertNotIn("ManagedPolicyArns", role["Properties"], name)
        self.assertNotIn("iam:", self.text.replace("AWS::IAM::Role", ""))
        self.assertNotIn("AdministratorAccess", self.text)
        self.assertNotIn("dynamodb:Scan", self.text)
        self.assertNotIn("dynamodb:*", self.text)

    def test_audit_entries_are_append_only_for_every_role_that_can_write_the_table(self):
        for role in ("ApiRole", "EventsRole", "ScheduleRole", "WorkerRole"):
            deny = [s for s in self.allow_statements(role) if s["Effect"] == "Deny"]
            self.assertEqual(len(deny), 1, role)
            self.assertEqual(sorted(deny[0]["Action"]), ["dynamodb:DeleteItem", "dynamodb:UpdateItem"])
            self.assertEqual(deny[0]["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"], ["AUDIT#*"])
        # the audit module's partition-key prefixes must be what the deny matches: entries AUDIT#<stream> are protected, the head and counters (AUDITHEAD#, ACOUNT#) are not
        from aws import audit
        entry_pk, _ = audit._entry_key("approvals", 1)
        head_pk, _ = audit._head_key("approvals")
        self.assertTrue(re.fullmatch(r"AUDIT#.*", entry_pk))
        self.assertFalse(re.fullmatch(r"AUDIT#.*", head_pk), "the chain head must stay updatable")

    def test_each_function_gets_only_what_it_does(self):
        def actions(role):
            out = set()
            for s in self.allow_statements(role):
                if s["Effect"] == "Allow":
                    out |= set([s["Action"]] if isinstance(s["Action"], str) else s["Action"])
            return out
        api, events, schedule, worker = (actions(r) for r in ("ApiRole", "EventsRole", "ScheduleRole", "WorkerRole"))
        self.assertIn("cognito-idp:AdminInitiateAuth", api)
        self.assertNotIn("events:PutEvents", api | events | worker)
        self.assertIn("events:PutEvents", schedule)
        self.assertFalse({a for a in events | worker if a.startswith("cognito-idp:")}, "the consumers and the worker never touch Cognito")
        self.assertFalse({a for a in api | events | schedule | worker if a.startswith(("ses:", "sns:", "sms-voice:", "mobiletargeting:"))}, "no permission to send a real message exists")
        self.assertFalse({a for a in events | schedule | worker if a.startswith(("bedrock:", "geo-routes:", "geo:"))})
        self.assertTrue(worker <= actions("ApiRole") | {"sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility", "logs:CreateLogStream", "logs:PutLogEvents"})
        needed = {"cognito-idp:" + "".join(w.capitalize() for w in n.split("_")) for n in ("admin_initiate_auth", "admin_create_user", "admin_set_user_password", "admin_add_user_to_group",
                                                                                         "admin_remove_user_from_group", "admin_enable_user", "admin_disable_user", "admin_user_global_sign_out", "admin_delete_user")}
        self.assertEqual({a for a in api if a.startswith("cognito-idp:")}, needed, "exactly the Cognito calls app/aws/cognito.py makes")
        src = (ROOT / "app" / "aws" / "cognito.py").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"self\.client\.(admin_[a-z_]+)\(", src)), {re.sub(r"(?<!^)(?=[A-Z])", "_", a.split(":")[1]).lower() for a in needed})

    def test_bedrock_and_location_grants_are_conditional_and_name_one_resource(self):
        for s in self.res["ApiRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]:
            if "Fn::If" in s:
                cond, stmt, none = s["Fn::If"]
                self.assertIn(cond, ("HasBedrock", "HasLocation"))
                self.assertEqual(none, {"Ref": "AWS::NoValue"})
                self.assertNotIn("*", json.dumps(stmt["Resource"]))

    def test_dynamodb_actions_match_what_the_table_client_calls(self):
        src = (ROOT / "app" / "aws" / "tables.py").read_text(encoding="utf-8")
        calls = set(re.findall(r'self\._send\("([a-z_]+)"', src))
        self.assertEqual(calls, {"get_item", "put_item", "update_item", "delete_item", "query", "transact_write_items"})
        granted = {a for a in self.allow_statements("ApiRole")[1]["Action"]}
        self.assertEqual(granted, {"dynamodb:GetItem", "dynamodb:Query", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:ConditionCheckItem"})

    # ---------------------------------------------------------------- compute and the code it names
    def test_handlers_exist_in_the_code(self):
        from aws import lambda_handler
        for name, fn in self.of_type("AWS::Serverless::Function").items():
            module, _, attr = fn["Properties"]["Handler"].rpartition(".")
            self.assertEqual(module, "aws.lambda_handler")
            self.assertTrue(callable(getattr(lambda_handler, attr)), name)
            self.assertLessEqual(fn["Properties"]["Timeout"], 900)
        self.assertLessEqual(self.res["ApiFunction"]["Properties"]["Timeout"], 29, "an API Gateway HTTP API integration cannot wait longer than 30 s")
        self.assertEqual(self.t["Globals"]["Function"]["Runtime"], "python3.12")
        self.assertEqual(self.t["Globals"]["Function"]["Architectures"], ["arm64"])
        for fn in self.of_type("AWS::Serverless::Function").values():
            self.assertEqual(fn["Properties"]["CodeUri"], "../../build/lambda/")
            self.assertIn("Role", fn["Properties"])

    def test_every_environment_variable_is_read_by_the_code_and_none_carries_a_secret(self):
        from aws import config as cfgmod
        code = "".join(p.read_text(encoding="utf-8") for p in list((ROOT / "app").rglob("*.py")) + [ROOT / "run.py"])
        env = self.t["Globals"]["Function"]["Environment"]["Variables"]
        for name, value in env.items():
            self.assertIn(f'"{name}"', code, f"{name} is set by the template but read by nothing")
            if name.endswith("_ARN"):
                self.assertEqual(set(value), {"Ref"}, "a secret is passed by reference (its ARN), never by value")
        loaded = cfgmod.load({"WARMLINK_ALLOWED_ORIGINS": "https://x.example", "WARMLINK_TRUSTED_PROXY_HOPS": "1", "WARMLINK_NOTIFY_PROVIDER": "in_app"})
        self.assertEqual(loaded.notify_provider, "in_app")
        self.assertEqual(env["WARMLINK_NOTIFY_PROVIDER"], "in_app", "no SES or SNS in the template")
        self.assertEqual(env["WARMLINK_AUTH_PROVIDER"], "cognito")
        self.assertEqual(env["WARMLINK_BACKEND"], "dynamodb")
        self.assertEqual(env["WARMLINK_ROUTING"], "estimate", "no road graph in Lambda")

    def test_optional_paid_services_default_to_off(self):
        p = self.t["Parameters"]
        self.assertEqual((p["BedrockModelId"]["Default"], p["LocationEnabled"]["Default"], p["WebAclArn"]["Default"], p["AlarmEmail"]["Default"]), ("", "false", "", ""))
        self.assertEqual(p["Environment"]["AllowedValues"], ["dev", "prod"])

    def test_http_api_is_throttled_and_logged_without_addresses(self):
        api = self.res["HttpApi"]["Properties"]
        self.assertIn("ThrottlingRateLimit", api["DefaultRouteSettings"])
        fmt = api["AccessLogSettings"]["Format"]
        json.loads(fmt.replace("$context.", "c_"))
        for banned in ("sourceIp", "userAgent", "identity", "Authorization", "cookie", "queryString", "path"):
            self.assertNotIn(banned, fmt)

    # ---------------------------------------------------------------- operations
    def test_every_log_group_has_retention_and_every_function_has_one(self):
        groups = self.of_type("AWS::Logs::LogGroup")
        for name, g in groups.items():
            self.assertEqual(g["Properties"]["RetentionInDays"], {"Ref": "LogRetentionDays"}, name)
        for fn in self.of_type("AWS::Serverless::Function").values():
            self.assertIn(fn["Properties"]["FunctionName"]["Fn::Sub"].rsplit("-", 1)[1], ("api", "events", "schedule", "worker"))
        names = {g["Properties"]["LogGroupName"]["Fn::Sub"] for g in groups.values()}
        for fn in self.of_type("AWS::Serverless::Function").values():
            self.assertIn("/aws/lambda/" + fn["Properties"]["FunctionName"]["Fn::Sub"], names)

    def test_alarms_cover_the_required_failure_modes(self):
        alarms = self.of_type("AWS::CloudWatch::Alarm")
        watched = {(a["Properties"].get("Namespace"), a["Properties"].get("MetricName")) for a in alarms.values()}
        for need in (("AWS/ApiGateway", "5xx"), ("AWS/ApiGateway", "Latency"), ("AWS/Lambda", "Errors"), ("AWS/Lambda", "Throttles"), ("AWS/SQS", "ApproximateNumberOfMessagesVisible"),
                     ("WarmLink", "AuthFailures"), ("WarmLink", "ApprovalFailures"), ("WarmLink", "DispatchFailures"), ("WarmLink", "OutboxPending"), ("WarmLink", "AuditChainBroken")):
            self.assertIn(need, watched)
        self.assertTrue(any("Metrics" in a["Properties"] for a in alarms.values()), "DynamoDB throttling uses metric math")
        self.assertEqual(sum(1 for a in alarms.values() if a["Properties"].get("Namespace") == "AWS/SQS"), 3, "one per dead-letter queue")
        for name, a in alarms.items():
            self.assertEqual(a["Properties"]["AlarmActions"], [{"Ref": "AlarmTopic"}], name)
            self.assertEqual(a["Properties"]["TreatMissingData"], "notBreaching", name)
        from aws import observability
        for ns, metric in watched:
            if ns == "WarmLink":
                self.assertIn(metric, observability.METRICS, "the alarm watches a metric the code can emit")

    def test_the_dashboard_body_is_valid_json_after_substitution(self):
        body = self.res["Dashboard"]["Properties"]["DashboardBody"]["Fn::Sub"]
        parsed = json.loads(re.sub(r"\$\{[^}]*\}", "x", body))
        self.assertGreaterEqual(len(parsed["widgets"]), 6)

    def test_taggable_resources_carry_the_cost_tags(self):
        missing = []
        for name, r in self.res.items():
            if r["Type"] in TAGGABLE or r["Type"] == "AWS::Serverless::Function":
                tags = r["Properties"].get("Tags")
                keys = {t["Key"] for t in tags} if isinstance(tags, list) else set(tags or {})
                if not {"Project", "Environment", "CostCenter", "ManagedBy"} <= keys:
                    missing.append(name)
        self.assertEqual(missing, [])
        self.assertIn("Project", self.res["UserPool"]["Properties"]["UserPoolTags"])
        self.assertIn("Project", self.res["HttpApi"]["Properties"]["Tags"])

    def test_nothing_that_costs_a_fixed_amount_is_created_unless_asked_for(self):
        types = {r["Type"] for r in self.res.values()}
        for expensive in ("AWS::WAFv2::WebACL", "AWS::EC2::NatGateway", "AWS::EC2::VPC", "AWS::RDS::DBInstance", "AWS::Kinesis::Stream", "AWS::OpenSearchService::Domain",
                          "AWS::ElasticLoadBalancingV2::LoadBalancer", "AWS::Route53::HostedZone", "AWS::KMS::Key", "AWS::Events::Archive", "AWS::CloudWatch::Dashboard" if False else "AWS::XRay::Group"):
            self.assertNotIn(expensive, types)
        self.assertEqual(len(self.of_type("AWS::CloudWatch::Dashboard")), 1, "dashboards cost a little each: one")


class BudgetTemplate(unittest.TestCase):
    def test_budget_requires_a_recipient_and_notifies_before_the_limit(self):
        t = simple_yaml.load(BUDGET)
        self.assertEqual(list(t["Resources"]), ["MonthlyBudget"])
        self.assertNotIn("Default", t["Parameters"]["NotifyEmail"])
        notes = t["Resources"]["MonthlyBudget"]["Properties"]["NotificationsWithSubscribers"]
        self.assertTrue(any(n["Notification"]["NotificationType"] == "FORECASTED" for n in notes))
        self.assertTrue(any(n["Notification"]["Threshold"] <= 50 for n in notes))
        for n in notes:
            self.assertEqual(n["Subscribers"][0]["SubscriptionType"], "EMAIL")

    def test_budget_counts_gross_usage_so_credits_cannot_hide_spending(self):
        """AWS Budgets includes credits by default, which would keep a credit-funded account at a net 0 and silence every alert."""
        props = simple_yaml.load(BUDGET)["Resources"]["MonthlyBudget"]["Properties"]["Budget"]
        self.assertIs(props["CostTypes"]["IncludeCredit"], False)
        self.assertIs(props["CostTypes"]["IncludeRefund"], False)

    def test_budget_has_no_tag_filter_unless_one_is_asked_for(self):
        """A tag filter watches nothing until the tag is activated for cost allocation: the default must not depend on it."""
        t = simple_yaml.load(BUDGET)
        self.assertEqual(t["Parameters"]["TagFilterValue"]["Default"], "")
        flt = t["Resources"]["MonthlyBudget"]["Properties"]["Budget"]["CostFilters"]
        self.assertEqual(flt["Fn::If"][0], "UseTagFilter")
        self.assertEqual(flt["Fn::If"][2], {"Ref": "AWS::NoValue"})
        self.assertTrue(any(n["Notification"]["NotificationType"] == "ACTUAL" and n["Notification"]["Threshold"] >= 100 for n in
                            t["Resources"]["MonthlyBudget"]["Properties"]["NotificationsWithSubscribers"]))


class ParameterFiles(unittest.TestCase):
    def test_parameter_files_name_only_declared_parameters_and_hold_no_secret(self):
        declared = simple_yaml.load(TEMPLATE)["Parameters"]
        for env in ("dev", "prod"):
            rows = json.loads((ROOT / "infra" / "aws" / f"parameters-{env}.json").read_text(encoding="utf-8"))
            for row in rows:
                self.assertIn(row["ParameterKey"], declared)
                allowed = declared[row["ParameterKey"]].get("AllowedValues")
                if allowed:
                    self.assertIn(row["ParameterValue"] if row["ParameterKey"] != "LogRetentionDays" else int(row["ParameterValue"]), allowed, row)
            self.assertEqual({r["ParameterKey"]: r["ParameterValue"] for r in rows}["Environment"], env)
            self.assertNotRegex(json.dumps(rows), r"(?i)password|secret|token|AKIA")

    def test_prod_is_stricter_than_dev(self):
        dev, prod = (({r["ParameterKey"]: r["ParameterValue"] for r in json.loads((ROOT / "infra" / "aws" / f"parameters-{e}.json").read_text(encoding="utf-8"))}) for e in ("dev", "prod"))
        self.assertGreater(int(prod["LogRetentionDays"]), int(dev["LogRetentionDays"]))
        self.assertEqual((dev["SchedulesEnabled"], prod["SchedulesEnabled"]), ("false", "true"))


class Loader(unittest.TestCase):
    def test_the_reader_refuses_what_it_does_not_understand(self):
        for bad in ("a: !Ref b\n", "a: &x 1\n", "a:\n\t- b\n", "a: 1\na: 2\n", "a: [1, 2\n"):
            with self.assertRaises(simple_yaml.YamlError, msg=bad):
                simple_yaml.loads(bad)

    def test_long_forms_and_blocks(self):
        t = simple_yaml.loads("A:\n  Fn::Sub: \"x-${B}\"\nB: |\n  one\n  two\nC: >-\n  folded\n  text\nD:\n- 1\n- k: v\n  w: [a, b]\n")
        self.assertEqual(t, {"A": {"Fn::Sub": "x-${B}"}, "B": "one\ntwo\n", "C": "folded text", "D": [1, {"k": "v", "w": ["a", "b"]}]})


if __name__ == "__main__":
    unittest.main()
