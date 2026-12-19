"""Phase 5D.1: the command that creates the first Duty Officer in a deployed environment. MOCK TESTS: DynamoDB is MemoryTable, Cognito is tests/awshelp.FakeCognito.
Nothing here has run against AWS."""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("app", "tests", "tools", "."):
    sys.path.insert(0, str(ROOT / sub))
import aws_bootstrap_officer as B  # noqa: E402
from aws import lambda_handler as L  # noqa: E402
from tests.test_aws_lambda import PW, event, make_runtime  # noqa: E402


def scripted(answers):
    queue = list(answers)
    return lambda prompt="": queue.pop(0)


class Bootstrap(unittest.TestCase):
    def run_main(self, argv, rt=None, answers=(), passwords=(), interactive=True):
        out = io.StringIO()
        pw = list(passwords)
        with contextlib.redirect_stdout(out):
            code = B.main(argv, ask=scripted(answers), reader=lambda prompt="": pw.pop(0), interactive=interactive, build=(lambda: rt))
        return code, out.getvalue()

    def test_refused_without_the_explicit_flag(self):
        code, text = self.run_main([], rt=make_runtime())
        self.assertEqual(code, 2)
        self.assertIn("Refused", text)

    def test_refused_when_not_interactive_and_never_reads_a_password(self):
        rt = make_runtime()
        code, text = self.run_main(["--i-am-authorised-to-write-to-aws"], rt=rt, interactive=False)
        self.assertEqual(code, 2)
        self.assertEqual(rt.accounts.count("duty_officer", "active"), 0)

    def test_a_wrong_table_name_changes_nothing(self):
        rt = make_runtime()
        code, text = self.run_main(["--i-am-authorised-to-write-to-aws"], rt=rt, answers=["some-other-table"])
        self.assertEqual(code, 0)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(rt.accounts.count("duty_officer", "active"), 0)
        self.assertEqual(rt.cognito.users if hasattr(rt.cognito, "users") else {}, {})

    def test_creates_one_officer_who_can_sign_in_and_audits_it_without_the_password(self):
        rt = make_runtime()
        answers = [rt.config.table_name, "first.officer@example.invalid", "First Officer", "OFF-FIRST"]
        code, text = self.run_main(["--i-am-authorised-to-write-to-aws"], rt=rt, answers=answers, passwords=[PW, PW])
        self.assertEqual(code, 0, text)
        self.assertIn("Duty Officer account created", text)
        self.assertNotIn(PW, text, "the password is never printed")
        self.assertEqual(rt.accounts.count("duty_officer", "active"), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            out = L.invoke_web(rt, event("POST", "/api/auth/login", {"email": "first.officer@example.invalid", "password": PW}, ip="198.18.77.1"))
        self.assertEqual(out["statusCode"], 200, out["body"])
        self.assertEqual(json.loads(out["body"])["account"]["role"], "duty_officer")
        actions = [r["action"] for r in rt.accounts.log.rows(limit=50)]
        self.assertIn("officer_created_by_aws_bootstrap", actions)
        self.assertNotIn(PW, json.dumps(rt.accounts.log.rows(limit=50)))

    def test_mismatched_passwords_create_nothing(self):
        rt = make_runtime()
        answers = [rt.config.table_name, "x.officer@example.invalid", "X", "OFF-X"]
        code, text = self.run_main(["--i-am-authorised-to-write-to-aws"], rt=rt, answers=answers, passwords=[PW, PW + "x"])
        self.assertEqual(code, 1)
        self.assertIn("do not match", text)
        self.assertEqual(rt.accounts.count("duty_officer", "active"), 0)

    def test_an_existing_officer_needs_a_second_confirmation(self):
        rt = make_runtime()
        rt.auth.create_account("existing@example.invalid", PW, "duty_officer", "Existing", "OFF-0", {}, "active", "bootstrap")
        code, text = self.run_main(["--i-am-authorised-to-write-to-aws"], rt=rt, answers=[rt.config.table_name, "n"])
        self.assertEqual(code, 0)
        self.assertIn("already exist", text)
        self.assertEqual(rt.accounts.count("duty_officer", "active"), 1)

    def test_a_configuration_error_is_reported_without_a_traceback_or_secret(self):
        def broken():
            raise L.cfgmod.ConfigError("The Lambda deployment needs WARMLINK_BACKEND=dynamodb and WARMLINK_AUTH_PROVIDER=cognito.")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = B.main(["--i-am-authorised-to-write-to-aws"], interactive=True, build=broken)
        self.assertEqual(code, 1)
        self.assertIn("ConfigError", out.getvalue())

    def test_without_aws_enabled_the_real_builder_refuses_before_any_client_exists(self):
        out = io.StringIO()
        import os
        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("WARMLINK_AWS_") or k in ("WARMLINK_BACKEND", "WARMLINK_AUTH_PROVIDER")}
        try:
            with contextlib.redirect_stdout(out):
                code = B.main(["--i-am-authorised-to-write-to-aws"], interactive=True)
        finally:
            os.environ.update(saved)
        self.assertEqual(code, 1)
        self.assertIn("switched off", out.getvalue())


if __name__ == "__main__":
    unittest.main()
