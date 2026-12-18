"""WarmLink AI account administration. Interactive, local, never scripted with passwords.

    py -3.12 manage.py create-officer     create the first (or another) Duty Officer
    py -3.12 manage.py reset-password     set a new password for an account (ends its sessions)
    py -3.12 manage.py list-accounts      show accounts (role, status, masked email)

The password is read with getpass (no echo) and is never accepted on the command line, so it cannot
end up in shell history. There are no default or demonstration accounts. The accounts database is
auth.sqlite in this folder (or --auth-db PATH), separate from the operational board.
"""

import argparse
import getpass
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "app"))
from auth import AuthError, LocalAuthProvider  # noqa: E402


def ask_password(prompt="Password: ", confirm=True, reader=getpass.getpass):
    first = reader(prompt)
    if confirm and reader("Repeat password: ") != first:
        raise AuthError("The passwords do not match.", 400, "password")
    return first


def create_officer(auth, ask=input, reader=getpass.getpass):
    existing = auth.count("duty_officer", "active")
    if existing:
        print(f"{existing} active Duty Officer account(s) already exist. Further officers should be invited from the Duty Officer dashboard.")
        if ask("Create another one here anyway? [y/N] ").strip().lower() != "y":
            return None
    email = ask("Email (used only to sign in): ").strip()
    name = ask("Display name: ").strip()
    code = ask("Officer code for the audit trail (letters, digits, - . /, no email or phone): ").strip()
    password = ask_password(reader=reader)
    aid = auth.create_account(email, password, "duty_officer", name, code, {}, "active", decided_by="cli")
    auth.audit("cli", "officer_created_by_cli", aid)
    return aid


def main(argv=None, ask=input, reader=getpass.getpass, interactive=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("create-officer", "reset-password", "list-accounts"))
    ap.add_argument("--auth-db", help="Accounts database (default auth.sqlite in this folder)")
    args = ap.parse_args(argv)
    tty = sys.stdin.isatty() if interactive is None else interactive
    if args.command != "list-accounts" and not tty:
        print("This command is interactive: run it in a terminal. Passwords are never read from pipes or arguments.")
        return 2
    auth = LocalAuthProvider(Path(args.auth_db) if args.auth_db else BASE / "auth.sqlite")
    try:
        if args.command == "create-officer":
            aid = create_officer(auth, ask, reader)
            print("Duty Officer account created. Sign in at the local address." if aid else "No account created.")
        elif args.command == "reset-password":
            email = ask("Account email: ").strip()
            auth.reset_password(email, ask_password("New password: ", reader=reader))
            print("Password changed. All sessions for that account were ended.")
        else:
            for a in auth.list_accounts():
                print(f"{a['role']:<13} {a['status']:<10} {a['email']:<28} {a['code']}")
    except AuthError as exc:
        print("Not done:", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
