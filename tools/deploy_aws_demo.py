"""Deploy (or delete) the minimal Winter Hacks demonstration stack: infra/aws/demo/template.yaml.

    py -3.12 -X utf8 -B tools/deploy_aws_demo.py                 # check the sign-in, validate, show what will be created, ask, deploy, verify
    py -3.12 -X utf8 -B tools/deploy_aws_demo.py --yes           # the same without the question
    py -3.12 -X utf8 -B tools/deploy_aws_demo.py --verify-only   # only check an existing stack
    py -3.12 -X utf8 -B tools/deploy_aws_demo.py --delete        # remove the stack (and with it the table and the function)

It uses the AWS SDK's normal credential chain (a profile, `aws login`, SSO or environment variables). It never reads, prints or stores a credential, refuses
the root user, and prints the account only masked. It creates: one on-demand DynamoDB table, one Lambda function, one log group (7 days), one managed
policy, and, through `sam deploy --resolve-s3`, SAM's own artifact bucket in the same Region when the account has none yet (see docs/aws-demo-deployment.md).
SIMULATED data only. Needs the SAM CLI (`pip install aws-sam-cli`), which is not an AWS credential-bearing tool of its own.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "infra" / "aws" / "demo" / "template.yaml"
STACK = "warmlink-demo"
REGION = "ap-south-1"
TAGS = "Project=warmlink-ai Environment=demo Purpose=hackathon-demo-simulated-data-only"


def say(text=""):
    print(text, flush=True)


def identity(region):
    """(masked account, kind). Raises SystemExit with a plain instruction when there is no usable sign-in."""
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        who = boto3.client("sts", region_name=region).get_caller_identity()
    except (BotoCoreError, ClientError) as exc:
        raise SystemExit(f"No usable AWS sign-in ({type(exc).__name__}). Sign in first, for example:  aws login   or   aws configure sso   or   set AWS_PROFILE.\n"
                         "Then run this tool again. Nothing was created.")
    arn = who["Arn"]
    if arn.endswith(":root"):
        raise SystemExit("This is the AWS root user. Do not deploy with root credentials: sign in as an IAM user or role. Nothing was created.")
    kind = "assumed role / SSO" if ":assumed-role/" in arn else "IAM user" if ":user/" in arn else "principal"
    return "*" * 8 + who["Account"][-4:], kind


def run(cmd, env=None, check=True):
    say("$ " + " ".join(cmd))
    done = subprocess.run(cmd, cwd=ROOT, env=env)
    if check and done.returncode:
        raise SystemExit(f"Command failed ({done.returncode}). Stopped.")
    return done.returncode


def sam():
    exe = shutil.which("sam") or shutil.which("sam.cmd") or str(Path(sys.executable).with_name("sam.exe"))
    if not Path(exe).exists() and not shutil.which(exe):
        raise SystemExit("The AWS SAM CLI is not installed. Install it with:  pip install aws-sam-cli")
    return exe


def verify(region, stack):
    import boto3
    cf = boto3.client("cloudformation", region_name=region)
    ok = True

    def check(name, passed, detail=""):
        nonlocal ok
        ok &= bool(passed)
        say(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))

    try:
        info = cf.describe_stacks(StackName=stack)["Stacks"][0]
    except Exception as exc:                                         # noqa: BLE001
        check("CloudFormation stack exists", False, type(exc).__name__)
        return False
    check("CloudFormation stack completed", info["StackStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE"), info["StackStatus"])
    out = {o["OutputKey"]: o["OutputValue"] for o in info.get("Outputs", [])}
    table = out.get("TableName", "")
    ddb = boto3.client("dynamodb", region_name=region)
    desc = ddb.describe_table(TableName=table)["Table"]
    check("DynamoDB table is ACTIVE", desc["TableStatus"] == "ACTIVE", f"{table}, {desc.get('BillingModeSummary', {}).get('BillingMode')}")
    ttl = ddb.describe_time_to_live(TableName=table)["TimeToLiveDescription"]["TimeToLiveStatus"]
    check("TTL is enabled", ttl in ("ENABLED", "ENABLING"), ttl)
    lam = boto3.client("lambda", region_name=region).get_function_configuration(FunctionName=out.get("AuditFunctionName", ""))
    check("Lambda audit function is Active", lam.get("State") == "Active", f"{lam['FunctionName']}, {lam['Runtime']}")
    logs = boto3.client("logs", region_name=region).describe_log_groups(logGroupNamePrefix=f"/aws/lambda/{lam['FunctionName']}")["logGroups"]
    check("Log group has a short retention", bool(logs) and logs[0].get("retentionInDays", 9999) <= 30, str(logs[0].get("retentionInDays")) if logs else "")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--region", default=os.environ.get("WARMLINK_AWS_REGION", REGION))
    ap.add_argument("--stack", default=STACK)
    ap.add_argument("--yes", action="store_true", help="do not ask before deploying or deleting")
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--delete", action="store_true")
    args = ap.parse_args()

    masked, kind = identity(args.region)
    say(f"AWS sign-in OK: account {masked}, {kind}, Region {args.region}, stack {args.stack}")
    if args.verify_only:
        sys.exit(0 if verify(args.region, args.stack) else 1)
    if args.delete:
        say("This deletes the stack: the DynamoDB table (SIMULATED data only), the Lambda function, its log group and the policy.")
        if not args.yes and input("Type DELETE to continue: ").strip() != "DELETE":
            raise SystemExit("Not deleted.")
        run([sam(), "delete", "--stack-name", args.stack, "--region", args.region, "--no-prompts"])
        say("Deleted. SAM's artifact bucket (aws-sam-cli-managed-default-*) is shared and was left in place; see docs/aws-demo-deployment.md to remove it.")
        return

    env = {**os.environ, "PYTHONUTF8": "1"}
    run([sam(), "validate", "--lint", "-t", str(TEMPLATE), "--region", args.region], env)
    say("\nResources to be created (all in the Region above, all tagged Project=warmlink-ai): DynamoDB table warmlink-demo-data (on demand), Lambda function\n"
        "warmlink-demo-audit, log group (7 days), managed policy, and SAM's artifact bucket if this account has none in the Region.")
    if not args.yes and input("Deploy now? [y/N] ").strip().lower() != "y":
        raise SystemExit("Not deployed. Nothing was created.")
    build = ROOT / ".aws-sam" / "demo-build"
    run([sam(), "build", "-t", str(TEMPLATE), "--build-dir", str(build)], env)
    run([sam(), "deploy", "-t", str(build / "template.yaml"), "--stack-name", args.stack, "--region", args.region, "--capabilities", "CAPABILITY_IAM",
         "--resolve-s3", "--no-confirm-changeset", "--no-fail-on-empty-changeset", "--tags", *TAGS.split()], env)
    say("\nVerifying what was created:")
    good = verify(args.region, args.stack)
    say("\nNext: set WARMLINK_AWS_ENABLE=yes and WARMLINK_AUDIT_FUNCTION=warmlink-demo-audit (see .env.example), then start start_demo_aws.bat / start_demo_aws.sh.")
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()
