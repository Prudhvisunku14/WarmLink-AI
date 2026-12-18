"""Download a public OpenStreetMap extract of Delhi and build the local road graph WarmLink uses for real road routing.

    py -3.12 tools/setup_road_network.py            asks before downloading anything
    py -3.12 tools/setup_road_network.py --yes      same, without asking (for scripts)
    py -3.12 tools/setup_road_network.py --pbf my-extract.osm.pbf    build from a file you already have (no download)

What it downloads (only when you agree): the BBBike "New Delhi" OpenStreetMap extract, about 38 MB, from
https://download.bbbike.org. That request carries no WarmLink data of any kind: no locations, no records, no accounts.
It writes into data/roads/ (ignored by Git):  the downloaded .pbf (38 MB) and delhi-roads.graph (about 26 MB).
Building takes about one minute. You can delete the .pbf afterwards with --delete-download.

The map data is (c) OpenStreetMap contributors, available under the Open Database Licence (ODbL) 1.0:
https://www.openstreetmap.org/copyright . The extract covers central and south Delhi (lat 28.44-28.74, lon 76.98-77.50);
journeys that start or end outside it are reported as "outside the road network" and keep the labelled estimate.

Needs only the Python standard library. Windows, macOS and Linux.
"""

import argparse
import hashlib
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

BASE = "https://download.bbbike.org/osm/bbbike/NewDelhi/"
PBF_NAME = "NewDelhi.osm.pbf"
AGENT = "WarmLinkAI-setup/5B.1 (local relief-planning prototype; one-off map download)"


def fetch(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=timeout)


def expected_md5():
    try:
        with fetch(BASE + "CHECKSUM.txt") as r:
            for line in r.read().decode("utf-8", "replace").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1] == PBF_NAME:
                    return parts[0]
    except (urllib.error.URLError, OSError):
        return None
    return None


def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(dest, want):
    print(f"Downloading {BASE + PBF_NAME} ...", flush=True)
    h, n = hashlib.md5(), 0
    tmp = dest.with_suffix(".part")
    with fetch(BASE + PBF_NAME, timeout=120) as r, open(tmp, "wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            h.update(chunk)
            n += len(chunk)
            if total:
                print(f"\r  {n / 1e6:6.1f} / {total / 1e6:.1f} MB", end="", flush=True)
    print()
    if want and h.hexdigest() != want:
        tmp.unlink(missing_ok=True)
        sys.exit("The downloaded file does not match the published checksum, so it was discarded. Try again, or download it by hand "
                 "and pass it with --pbf.")
    tmp.replace(dest)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="do not ask before downloading")
    ap.add_argument("--pbf", help="build from this OpenStreetMap .pbf file instead of downloading one")
    ap.add_argument("--out-dir", default=str(ROOT / "data" / "roads"), help="where the data is stored (default data/roads)")
    ap.add_argument("--force", action="store_true", help="download and build again even if the files exist")
    ap.add_argument("--delete-download", action="store_true", help="remove the .pbf after a successful build (the graph is kept)")
    args = ap.parse_args()
    out = Path(args.out_dir)
    graph = out / "delhi-roads.graph"
    if graph.exists() and not args.force:
        print(f"The road graph already exists: {graph}\nNothing to do. Use --force to rebuild it.")
        return 0
    out.mkdir(parents=True, exist_ok=True)
    pbf, md5, src_url = None, "", ""
    if args.pbf:
        pbf = Path(args.pbf)
        if not pbf.is_file():
            sys.exit(f"File not found: {pbf}")
        md5 = md5_of(pbf)
        src = "OpenStreetMap extract supplied by the user"
    else:
        pbf = out / PBF_NAME
        src, src_url = "BBBike New Delhi extract", BASE + PBF_NAME
        print("WarmLink road routing needs a public OpenStreetMap extract of Delhi.\n"
              f"  Download : {src_url}\n  Size     : about 38 MB (then about 26 MB for the built graph)\n"
              f"  Stored in: {out}\n  Licence  : (c) OpenStreetMap contributors, ODbL 1.0\n"
              "  The request sends no WarmLink data. Nothing else is downloaded or installed.")
        if not (pbf.exists() and not args.force):
            if not args.yes:
                try:
                    answer = input("Download it now? [y/N] ").strip().lower()
                except EOFError:
                    answer = ""
                if answer not in ("y", "yes"):
                    print("Cancelled. Nothing was downloaded. (WarmLink keeps using its labelled estimate.)")
                    return 1
            want = expected_md5()
            try:
                md5 = download(pbf, want)
            except (urllib.error.URLError, OSError) as exc:
                sys.exit(f"The download failed ({type(exc).__name__}: {exc}). Check your connection and run this again.")
        else:
            md5 = md5_of(pbf)
            print(f"Using the file already downloaded: {pbf}")
    import roadbuild
    print("Building the road graph (about a minute) ...", flush=True)
    try:
        meta = roadbuild.build(str(pbf), str(graph), source=src, source_url=src_url, checksum=md5)
    except Exception as exc:  # a corrupt or unsupported file: say so plainly
        graph.unlink(missing_ok=True)
        sys.exit(f"The map file could not be read ({type(exc).__name__}: {exc}).")
    if args.delete_download and not args.pbf:
        pbf.unlink(missing_ok=True)
    print(f"\nDone. {meta['junctions']:,} junctions, {meta['segments']:,} road segments (extract dated {meta['extract_date']}).\n"
          "Start WarmLink as usual: it detects the graph and uses real road routing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
