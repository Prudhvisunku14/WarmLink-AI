"""Build the Lambda deployment directory (what infra/aws/template.yaml calls CodeUri) and check that it stands on its own.

    py -3.12 tools/build_lambda_package.py --out D:/some/empty/dir          build and report
    py -3.12 tools/build_lambda_package.py --out D:/some/empty/dir --verify  also import the handlers in a clean interpreter that can see ONLY that directory

What goes in: run.py and every .py under app/ (the application's own modules, including app/aws/). What stays out, always: tests, docs, demo data and its credentials,
every *.sqlite or other database, .env files, the road-network files (data/roadnet/, *.pbf, *.npz, *.pkl, *.bin, tools/ and build scripts), the web/ front end (it is served
from S3), archives and screenshots. Anything else is refused by name, not skipped silently.

boto3 is NOT copied: the Lambda Python 3.12 runtime provides it. The version it provides is chosen by AWS, not by requirements-aws.txt; pin with a layer if that matters.
Nothing here uploads or deploys anything.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT_UNZIPPED = 250 * 1024 * 1024          # Lambda's unzipped deployment package limit
LIMIT_ZIPPED = 50 * 1024 * 1024             # direct upload limit; larger packages go through S3
FORBIDDEN = re.compile(r"(\.sqlite|\.db|\.env|credentials|\.pbf|\.npz|\.pkl|\.bin|\.zip|\.png|\.jpg|\.gz)$", re.I)


def collect():
    files = [(ROOT / "run.py", Path("run.py"))]
    for path in sorted((ROOT / "app").rglob("*")):
        if path.is_dir() or "__pycache__" in path.parts:
            continue
        if path.suffix != ".py":
            raise SystemExit(f"refusing to package {path.relative_to(ROOT)}: only .py files belong in the Lambda package")
        files.append((path, path.relative_to(ROOT / "app")))
    for src, dst in files:
        if FORBIDDEN.search(dst.name):
            raise SystemExit(f"refusing to package {dst}")
    return files


def build(out):
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty. Use a new directory.")
    out.mkdir(parents=True, exist_ok=True)
    files = collect()
    for src, dst in files:
        target = out / dst
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    return files


def sizes(out):
    total = sum(p.stat().st_size for p in Path(out).rglob("*") if p.is_file())
    zipped = 0
    tmp = Path(out).with_name(Path(out).name + ".check.zip")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in Path(out).rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(out))
    zipped = tmp.stat().st_size
    tmp.unlink()
    return total, zipped


VERIFY = r"""
import json, sys, sysconfig
pkg = sys.argv[1]
sys.path.insert(0, pkg)
import run
from aws import lambda_handler
std = sys.base_prefix.lower()
mods = {}
for name, m in list(sys.modules.items()):
    f = getattr(m, "__file__", None)
    if not f:
        continue
    f = f.lower().replace("\\", "/")
    if f.startswith(pkg.lower().replace("\\", "/")):
        mods[name] = "package"
    elif f.startswith(std.replace("\\", "/")) and "site-packages" not in f:
        mods[name] = "stdlib"
    else:
        mods[name] = "OTHER:" + f
print(json.dumps({"handlers": [h for h in ("api_handler", "events_handler", "scheduled_handler", "worker_handler") if callable(getattr(lambda_handler, h, None))],
                  "third_party": sorted(n for n, w in mods.items() if w.startswith("OTHER")),
                  "boto3_imported": "boto3" in sys.modules, "package_modules": sum(1 for w in mods.values() if w == "package")}))
"""


def verify(out):
    res = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", "-c", VERIFY, str(Path(out).resolve())], capture_output=True, text=True, cwd=str(Path(out).parent), timeout=120)
    if res.returncode:
        raise SystemExit("the package does not import on its own:\n" + res.stderr[-1500:])
    return json.loads(res.stdout.strip().splitlines()[-1])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="a NEW, empty directory (use D:, not C:)")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args(argv)
    files = build(args.out)
    total, zipped = sizes(args.out)
    report = {"files": len(files), "unzipped_bytes": total, "zipped_bytes": zipped, "within_unzipped_limit": total < LIMIT_UNZIPPED, "within_direct_upload_limit": zipped < LIMIT_ZIPPED}
    if args.verify:
        report["verify"] = verify(args.out)
    print(json.dumps(report, indent=2))
    return 0 if report["within_unzipped_limit"] else 1


if __name__ == "__main__":
    sys.exit(main())
