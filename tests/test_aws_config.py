"""Phase 5C: configuration parsing, and the guarantee that the local application is unchanged when no AWS setting is present. MOCK tests: nothing reaches AWS."""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT))

from aws import config as cfg  # noqa: E402


class Defaults(unittest.TestCase):
    def test_empty_environment_is_the_local_application(self):
        c = cfg.load({})
        self.assertEqual((c.environment, c.backend, c.auth_provider, c.notify_provider, c.aws_enabled), ("local", "sqlite", "local", "in_app", False))
        self.assertFalse(c.uses_aws)
        self.assertFalse(c.bedrock_invoke_allowed or c.location_allowed or c.notify_live)
        with self.assertRaises(cfg.ConfigError):
            c.require_aws("anything")

    def test_describe_holds_no_identifier_beyond_names_and_switches(self):
        text = str(cfg.load({"WARMLINK_COGNITO_POOL_ID": "ap-south-1_AbCdEfGhI", "WARMLINK_COGNITO_CLIENT_ID": "clientidvalue", "WARMLINK_CSRF_SECRET_ARN":
                             "arn:aws:secretsmanager:ap-south-1:123456789012:secret:wl-csrf-AbCdEf"}).describe())
        for banned in ("AbCdEfGhI", "clientidvalue", "123456789012", "secretsmanager"):
            self.assertNotIn(banned, text)

    def test_switches_need_an_explicit_yes(self):
        for raw in ("", "0", "no", "false", "off", "maybe"):
            self.assertFalse(cfg.load({"WARMLINK_AWS_ENABLE": raw}).aws_enabled, raw)
        for raw in ("1", "yes", "true", "on", " YES "):
            self.assertTrue(cfg.load({"WARMLINK_AWS_ENABLE": raw}).aws_enabled, raw)


class Refusals(unittest.TestCase):
    def test_bad_values_are_refused_with_a_message_that_names_the_variable(self):
        for env, name in (({"WARMLINK_ENV": "staging"}, "WARMLINK_ENV"), ({"WARMLINK_BACKEND": "mysql"}, "WARMLINK_BACKEND"), ({"WARMLINK_AUTH_PROVIDER": "ldap"}, "WARMLINK_AUTH_PROVIDER"),
                          ({"WARMLINK_NOTIFY_PROVIDER": "pager"}, "WARMLINK_NOTIFY_PROVIDER"), ({"WARMLINK_AWS_REGION": "mumbai"}, "WARMLINK_AWS_REGION"),
                          ({"WARMLINK_TABLE_PREFIX": "a b"}, "WARMLINK_TABLE_PREFIX"), ({"WARMLINK_COGNITO_POOL_ID": "pool"}, "WARMLINK_COGNITO_POOL_ID"),
                          ({"WARMLINK_TRUSTED_PROXY_HOPS": "9"}, "WARMLINK_TRUSTED_PROXY_HOPS"), ({"WARMLINK_TRUSTED_PROXY_HOPS": "x"}, "WARMLINK_TRUSTED_PROXY_HOPS")):
            with self.assertRaises(cfg.ConfigError, msg=str(env)) as ctx:
                cfg.load(env)
            self.assertIn(name, str(ctx.exception))

    def test_ddb_endpoint_is_loopback_only(self):
        self.assertEqual(cfg.load({"WARMLINK_DDB_ENDPOINT": "http://127.0.0.1:8000"}).ddb_endpoint, "http://127.0.0.1:8000")
        for bad in ("http://dynamodb.ap-south-1.amazonaws.com", "https://127.0.0.1:8000", "http://10.0.0.5:8000", "http://127.0.0.1", "http://localhost.evil.example:8000"):
            with self.assertRaises(cfg.ConfigError, msg=bad):
                cfg.load({"WARMLINK_DDB_ENDPOINT": bad})

    def test_origins_are_exact_https_and_never_a_wildcard(self):
        self.assertEqual(cfg.load({"WARMLINK_ALLOWED_ORIGINS": "https://a.example, https://b.example/"}).allowed_origins, ("https://a.example", "https://b.example"))
        for bad in ("*", "http://a.example", "https://a.example,*", "a.example"):
            with self.assertRaises(cfg.ConfigError, msg=bad):
                cfg.load({"WARMLINK_ALLOWED_ORIGINS": bad})
        for env in ({"WARMLINK_ENV": "prod"}, {"WARMLINK_ENV": "prod", "WARMLINK_ALLOWED_ORIGINS": "http://127.0.0.1:8080"}):
            with self.assertRaises(cfg.ConfigError):
                cfg.load(env)
        self.assertTrue(cfg.load({"WARMLINK_ENV": "prod", "WARMLINK_ALLOWED_ORIGINS": "https://app.example"}).allowed_origins)

    def test_secret_settings_take_an_arn_never_a_value(self):
        good = "arn:aws:secretsmanager:ap-south-1:123456789012:secret:wl-csrf-AbCdEf"
        self.assertEqual(cfg.load({"WARMLINK_CSRF_SECRET_ARN": good}).csrf_secret_arn, good)
        for name in ("WARMLINK_CSRF_SECRET_ARN", "WARMLINK_ORIGIN_SECRET_ARN", "WARMLINK_APPROVALS_SECRET_ARN"):
            for bad in ("hunter2-hunter2-hunter2", "arn:aws:s3:::bucket", "arn:aws:secretsmanager:ap-south-1:123:secret:x"):
                with self.assertRaises(cfg.ConfigError, msg=(name, bad)) as ctx:
                    cfg.load({name: bad})
                self.assertNotIn(bad, str(ctx.exception), "the refused value is not echoed back")


class LocalApplicationIsUnchanged(unittest.TestCase):
    def test_importing_the_local_application_imports_no_aws_code_and_no_boto3(self):
        code = ("import sys; sys.path.insert(0, 'app'); sys.path.insert(0, '.'); import run; "
                "bad = sorted(m for m in sys.modules if m == 'boto3' or m == 'botocore' or m == 'aws' or m.startswith('aws.')); print(bad)")
        out = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        self.assertEqual(out.stdout.strip().splitlines()[-1], "[]")

    def test_run_py_build_without_injection_behaves_as_before(self):
        import run
        parser = run.make_parser()
        args = parser.parse_args(["--demo", "--demo-dir", "x"])
        self.assertTrue(args.demo)
        self.assertEqual(parser.parse_args([]).port, 8080)
        self.assertTrue(callable(run.build) and callable(run.main))


if __name__ == "__main__":
    unittest.main()
