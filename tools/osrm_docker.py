"""Optional: run a self-hosted OSRM engine for each travel profile (car, foot, bike) with Docker, bound to this computer only.

    py -3.12 -X utf8 -B tools/osrm_docker.py prepare car      # one-off: extract and contract the road data for the profile (minutes)
    py -3.12 -X utf8 -B tools/osrm_docker.py start   car      # run the engine on 127.0.0.1:5001
    py -3.12 -X utf8 -B tools/osrm_docker.py status
    py -3.12 -X utf8 -B tools/osrm_docker.py stop    car
    py -3.12 -X utf8 -B tools/osrm_docker.py env              # the WARMLINK_OSRM_URLS value for the engines that are running
    add --dry-run to any command to print the Docker commands without running them

WarmLink works without any of this: its own road graph (tools/setup_road_network.py) already routes on the real road network. These engines are
an OPTIONAL second opinion. One OSRM server answers for the ONE profile its data was prepared with, so each profile needs its own container; WarmLink
asks an engine only for the traveller it was prepared for and gives no route (rather than a wrong one) when a profile has no engine.

Nothing here contacts a paid service. The OSM extract comes from data/roads/ (downloaded by tools/setup_road_network.py); the image is the public
`ghcr.io/project-osrm/osrm-backend`. Containers publish ports on 127.0.0.1 only. This tool starts and stops only containers whose name begins
with `warmlink-osrm-`.
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "roads"
IMAGE = "ghcr.io/project-osrm/osrm-backend"
PROFILES = {"car": {"lua": "car.lua", "port": 5001}, "foot": {"lua": "foot.lua", "port": 5002}, "bike": {"lua": "bicycle.lua", "port": 5003}}


def find_pbf():
    for name in ("delhi.osm.pbf", "NewDelhi.osm.pbf"):
        for folder in (DATA, DATA / "osrm-car"):
            if (folder / name).exists():
                return folder / name
    return None


def folder(profile):
    return DATA / f"osrm-{profile}"


def container(profile):
    return f"warmlink-osrm-{profile}"


def run(cmd, dry):
    print("  $ " + " ".join(cmd))
    if dry:
        return 0
    return subprocess.run(cmd).returncode


def docker_ok(dry):
    if dry or shutil.which("docker"):
        return True
    print("Docker was not found. Install Docker Desktop, or skip this step: WarmLink routes on its own road graph without it.")
    return False


def prepare(profile, dry):
    pbf = find_pbf()
    if pbf is None and not dry:
        print("No road extract found. Run  py -3.12 tools/setup_road_network.py  first.")
        return 1
    out = folder(profile)
    if not dry:
        out.mkdir(parents=True, exist_ok=True)
        target = out / "delhi.osm.pbf"
        if not target.exists():
            shutil.copy2(pbf, target)
    mount = f"{out}:/data"
    lua = f"/opt/{PROFILES[profile]['lua']}"
    for step in (["osrm-extract", "-p", lua, "/data/delhi.osm.pbf"], ["osrm-partition", "/data/delhi.osrm"], ["osrm-customize", "/data/delhi.osrm"]):
        if run(["docker", "run", "--rm", "-v", mount, IMAGE, *step], dry):
            return 1
    print(f"Prepared the {profile} profile in {out}")
    return 0


def start(profile, dry):
    out = folder(profile)
    if not dry and not (out / "delhi.osrm.cell_metrics").exists():
        print(f"The {profile} profile is not prepared yet. Run:  py -3.12 tools/osrm_docker.py prepare {profile}")
        return 1
    port = PROFILES[profile]["port"]
    return run(["docker", "run", "-d", "--rm", "--name", container(profile), "-p", f"127.0.0.1:{port}:5000", "-v", f"{out}:/data", IMAGE,
                "osrm-routed", "--algorithm", "mld", "/data/delhi.osrm"], dry)


def stop(profile, dry):
    return run(["docker", "stop", container(profile)], dry)


def running():
    if not shutil.which("docker"):
        return []
    res = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True)
    return [p for p in PROFILES if container(p) in res.stdout.split()]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("prepare", "start", "stop", "status", "env"))
    ap.add_argument("profile", nargs="?", choices=tuple(PROFILES))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.action in ("prepare", "start", "stop") and not a.profile:
        ap.error(f"{a.action} needs a profile: car, foot or bike")
    if not docker_ok(a.dry_run):
        return 1
    if a.action == "prepare":
        return prepare(a.profile, a.dry_run)
    if a.action == "start":
        return start(a.profile, a.dry_run)
    if a.action == "stop":
        return stop(a.profile, a.dry_run)
    on = running() if not a.dry_run else list(PROFILES)
    if a.action == "status":
        for p in PROFILES:
            print(f"{p:<5} {'running on 127.0.0.1:' + str(PROFILES[p]['port']) if p in on else 'not running'}")
        return 0
    print("WARMLINK_OSRM_URLS=" + ",".join(f"{p}=http://127.0.0.1:{PROFILES[p]['port']}" for p in PROFILES if p in on) if on else "No engine is running.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
