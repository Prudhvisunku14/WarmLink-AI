"""Build (or rebuild) the SIMULATED relief operations used by Demo Mode.

    py -3.12 tools/seed_demo.py                       build demo/ (fetches the public DUSIB and weather data once)
    py -3.12 tools/seed_demo.py --offline             use the recorded DUSIB/weather fixture instead of the network
    py -3.12 tools/seed_demo.py --seed 7              a different, equally reproducible world
    py -3.12 tools/seed_demo.py --open-pickups 25     the stress profile (25 OPEN pickups; the exact solver cannot always prove these)
    py -3.12 tools/seed_demo.py --demo-dir D:\\x\\demo   somewhere else (must be new/empty or a folder this tool made)

Safe to re-run: it only ever touches the demonstration folder (a marker file is required), rebuilds the simulated operations
deterministically, and keeps accounts that already exist. It never opens live-counts.sqlite, the live auth.sqlite or the live
demand.sqlite, and refuses any folder that is not a demonstration folder.

Demo accounts get random passwords generated on this machine. They are printed once, written to <demo>/credentials.txt
(git-ignored) and never hard-coded anywhere. Create more at any time with:  py -3.12 tools/seed_demo.py --add-account
"""

import argparse
import getpass
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "app"))

import demo  # noqa: E402
import demo_seed  # noqa: E402
from auth import AuthError, ROLES  # noqa: E402
from feeds import IST  # noqa: E402


def add_account(stores, env, ask=input, reader=getpass.getpass):
    """Interactive, local: the password is typed (never passed on the command line) and the account exists only in demo storage."""
    role = ask(f"Role ({'/'.join(ROLES)}): ").strip()
    email = ask("Email (use the reserved domain, for example name@warmlink-demo.example): ").strip()
    if not email.lower().endswith(".example"):
        print("Demonstration accounts must use the reserved .example domain so they can never be mistaken for real people.")
        return 1
    name, code = ask("Display name: ").strip(), ask("Code (officer code, supplier code or volunteer code): ").strip()
    password = reader("Password: ")
    if reader("Repeat password: ") != password:
        print("The passwords do not match.")
        return 1
    profile = {}
    if role == "supplier":
        profile = {"org_type": "other", "collection_area": ask("Collection area: ").strip() or "Delhi"}
    elif role == "volunteer":
        profile = {"service_area": ask("Service area: ").strip() or "Delhi", "vehicle_type": ask("Vehicle (none/bicycle/two_wheeler/auto_rickshaw/car/van/truck): ").strip() or "none",
                   "capacity": int(ask("Capacity (blankets): ") or 5), "availability": "flexible"}
    try:
        stores.auth.create_account(email, password, role, name, code, profile, "active", "demo-cli")
    except AuthError as exc:
        print("Not created:", exc)
        return 1
    print(f"Created {role} account {email} in the demonstration store only.")
    return 0


def main(argv=None, ask=input, reader=getpass.getpass):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo-dir", help="demonstration folder (default demo/ in the project)")
    ap.add_argument("--seed", type=int, default=demo_seed.SEED, help=f"deterministic seed (default {demo_seed.SEED})")
    ap.add_argument("--now", help="build relative to this moment, ISO 8601 with offset (default: now, IST)")
    ap.add_argument("--offline", action="store_true", help="use the recorded DUSIB/weather fixture instead of fetching")
    ap.add_argument("--open-pickups", type=int, default=None, help="open pickups to post (default 15; 25 = stress profile)")
    ap.add_argument("--no-accounts", action="store_true", help="do not create demonstration accounts")
    ap.add_argument("--add-account", action="store_true", help="add one demonstration account interactively and exit")
    args = ap.parse_args(argv)
    env = demo.prepare(Path(args.demo_dir) if args.demo_dir else BASE / "demo")
    stores = demo.Stores(env)
    if args.add_account:
        return add_account(stores, env, ask, reader)
    if args.open_pickups is not None:
        demo_seed.Seeder.OPEN_PICKUPS = max(0, min(60, args.open_pickups))
    now = datetime.fromisoformat(args.now).astimezone(IST) if args.now else None
    out = demo.build(stores, args.seed, now, args.offline, print, accounts=not args.no_accounts)
    w = out["world"]
    print(f"\nDemonstration data built in {out['seconds']} s (seed {w['seed']}, public data: {out['public_data']}) in {env.root}")
    for k, v in w["counts"].items():
        print(f"  {k.replace('_', ' '):<28}{v}")
    if out["skipped"]:
        print("  skipped (stock or demand ran out in the plan):", len(out["skipped"]))
    written = demo.write_credentials(env, out["credentials"])
    if out["credentials"]:
        print("\nNew demonstration accounts (shown once; also saved to", written, "):")
        for c in out["credentials"]:
            print(f"  {c['role']:<14}{c['status']:<9}{c['email']:<44}{c['password']}   code {c['code']}")
    else:
        print("\nAccounts already exist; their passwords are unchanged (see credentials.txt).")
    print("\nStart the demonstration:  py -3.12 run.py --demo --port 8081 --open")
    return 0


if __name__ == "__main__":
    sys.exit(main())
