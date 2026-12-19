"""Create the FIRST Duty Officer in a deployed (AWS) environment. Interactive, deliberate, never scripted with a password.

    py -3.12 -X utf8 -B tools/aws_bootstrap_officer.py --i-am-authorised-to-write-to-aws

This is the cloud counterpart of `manage.py create-officer`. It exists because creating a Cognito user alone is not enough: the application keeps its own account
record, which is authoritative for role and status, and a person with no account record cannot sign in. It writes ONE account record (DynamoDB), ONE Cognito user and
the group membership, and one audit entry, through the same `CognitoAuthProvider.create_account` that registration uses. It sends no email (Cognito's message is
suppressed) and starts no service.

It touches AWS, so it is guarded four ways. Nothing here has ever been run against AWS; the tests use the fakes.
  1. the flag above must be given;
  2. the WARMLINK_* variables of the target environment must be set, including WARMLINK_AWS_ENABLE=yes (the deployment's own values, which are not secrets);
  3. it must run in a terminal: the password is read with getpass (no echo) and is never accepted from a pipe or an argument;
  4. you must type the name of the table it is about to write to.
It uses the credentials your own AWS profile or environment provides, which this program never reads, prints or stores. Use an identity limited to the development stack.
"""

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
from auth import AuthError  # noqa: E402


def ask_password(prompt="Password: ", reader=getpass.getpass):
    first = reader(prompt)
    if reader("Repeat password: ") != first:
        raise AuthError("The passwords do not match.", 400, "password")
    return first


def create_first_officer(rt, ask=input, reader=getpass.getpass):
    """Returns the new account id, or None when the person declines. `rt` is a lambda_handler Runtime (accounts, auth, config)."""
    target = rt.config.table_name
    print(f"This will write to DynamoDB table '{target}' and Cognito pool '{rt.config.cognito_pool_id}' in {rt.config.region}.")
    if ask(f"Type the table name ({target}) to continue: ").strip() != target:
        print("The name did not match. Nothing was changed.")
        return None
    existing = rt.accounts.count("duty_officer", "active")
    if existing:
        print(f"{existing} active Duty Officer account(s) already exist. Further officers should be invited from the Duty Officer dashboard.")
        if ask("Create another one here anyway? [y/N] ").strip().lower() != "y":
            return None
    email = ask("Email (used only to sign in): ").strip()
    name = ask("Display name: ").strip()
    code = ask("Officer code for the audit trail (letters, digits, - . /, no email or phone): ").strip()
    password = ask_password(reader=reader)
    aid = rt.auth.create_account(email, password, "duty_officer", name, code, {}, "active", decided_by="cli")
    rt.accounts.audit("cli", "officer_created_by_aws_bootstrap", aid)
    return aid


def main(argv=None, ask=input, reader=getpass.getpass, interactive=None, build=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--i-am-authorised-to-write-to-aws", action="store_true", dest="authorised")
    args = ap.parse_args(argv)
    if not args.authorised:
        print("Refused: this writes to AWS. Re-run with --i-am-authorised-to-write-to-aws only for an environment the project owner has approved.")
        return 2
    tty = sys.stdin.isatty() if interactive is None else interactive
    if not tty:
        print("This command is interactive: run it in a terminal. Passwords are never read from pipes or arguments.")
        return 2
    try:
        if build is None:
            from aws import lambda_handler
            build = lambda_handler.from_environment
        rt = build()
    except Exception as exc:       # ConfigError is the expected one; its message never contains a secret
        print(f"Not done: {type(exc).__name__}: {exc}")
        return 1
    try:
        aid = create_first_officer(rt, ask, reader)
    except AuthError as exc:
        print("Not done:", exc)
        return 1
    print("Duty Officer account created. Sign in at the site address." if aid else "No account created.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
