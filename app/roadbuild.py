"""Phase 5B.1: build a RoadGraph from an OpenStreetMap PBF extract. One-off, offline, standard library only.

    py -3.12 tools/setup_road_network.py          (downloads the extract with your consent, then calls build())

Steps: read nodes and highway ways -> decide which of the five profiles may use each way (and in which direction)
from OSM tags -> cut ways into segments at junctions -> keep the largest connected piece -> write one compact file.

Tag handling is deliberately conservative and documented in docs/advanced-routing.md. Things NOT modelled: turn
restrictions, traffic signals, barriers and gates on nodes, time-based access, vehicle height/weight limits, toll roads.
"""

import re
import time
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime, timezone

import osmpbf
from roadgraph import BIT, CLASS_IX, RoadGraph, equirect_m

MOTOR_HW = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "tertiary",
            "tertiary_link", "unclassified", "residential", "living_street", "service", "road"}
HGV_HW = MOTOR_HW - {"living_street", "service"}
LIGHT_HW = MOTOR_HW - {"motorway", "motorway_link"}
BIKE_HW = (MOTOR_HW - {"motorway", "motorway_link"}) | {"cycleway", "path", "track"}
FOOT_HW = (MOTOR_HW - {"motorway", "motorway_link"}) | {"footway", "pedestrian", "path", "steps", "track"}
SKIP_SERVICE = {"parking_aisle", "driveway", "drive-through"}
DENY = {"no", "private", "military", "agricultural", "forestry", "delivery_no"}
KEEP_TAGS = ("highway", "oneway", "junction", "maxspeed", "access", "vehicle", "motor_vehicle", "motorcar", "motorcycle", "hgv", "bicycle",
             "foot", "service", "area", "oneway:bicycle", "cycleway", "cycleway:left", "cycleway:right", "cycleway:both", "name")
_MPH = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*mph\s*$", re.I)
_KMH = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:km/?h|kph)?\s*$", re.I)


def parse_maxspeed(text):
    if not text:
        return 0
    m = _MPH.match(text)
    if m:
        return min(255, int(round(float(m[1]) * 1.609)))
    m = _KMH.match(text)
    return min(255, int(round(float(m[1])))) if m else 0


def _explicit(tags, keys):
    """The first present access tag in `keys`, evaluated: True allowed, False denied, None not stated."""
    for k in keys:
        v = tags.get(k)
        if v:
            return v not in DENY
    return None


def access_bits(tags):
    """Bit mask of the profiles that may use this way (before direction)."""
    hw = tags.get("highway")
    if hw not in CLASS_IX or tags.get("area") == "yes":
        return 0
    if hw == "service" and tags.get("service") in SKIP_SERVICE:
        motor_ok = False
    else:
        motor_ok = True
    mask = 0
    veh = _explicit(tags, ("motor_vehicle", "vehicle", "access"))
    if hw in MOTOR_HW and motor_ok:
        general = _explicit(tags, ("motorcar", "motor_vehicle", "vehicle", "access"))
        if general is not False:
            mask |= BIT["motor"]
        light = _explicit(tags, ("motorcycle", "motor_vehicle", "vehicle", "access"))
        if hw in LIGHT_HW and light is not False:
            mask |= BIT["light"]
        hgv = _explicit(tags, ("hgv", "motor_vehicle", "vehicle", "access"))
        if hw in HGV_HW and hgv is not False:
            mask |= BIT["hgv"]
    elif veh is True and hw in ("track",) and motor_ok and _explicit(tags, ("motor_vehicle",)) is True:
        mask |= BIT["motor"] | BIT["light"]
    bike = _explicit(tags, ("bicycle", "vehicle", "access"))
    if (hw in BIKE_HW and bike is not False) or (hw in ("footway", "pedestrian") and tags.get("bicycle") in ("yes", "designated", "permissive")):
        mask |= BIT["bike"]
    foot = _explicit(tags, ("foot", "access"))
    if (hw in FOOT_HW and foot is not False) or (hw == "cycleway" and tags.get("foot") in ("yes", "designated", "permissive")):
        mask |= BIT["foot"]
    return mask


def directions(tags, mask):
    """(forward mask, reverse mask) after one-way rules. Walking ignores one-way restrictions."""
    ow = tags.get("oneway", "")
    hw = tags.get("highway")
    forward = ow in ("yes", "true", "1") or (not ow and (tags.get("junction") in ("roundabout", "circular") or hw in ("motorway", "motorway_link")))
    reverse = ow == "-1"
    walk = mask & BIT["foot"]
    if not forward and not reverse:
        return mask, mask
    contra_bike = tags.get("oneway:bicycle") == "no" or any(str(tags.get(k, "")).startswith("opposite") for k in
                                                          ("cycleway", "cycleway:left", "cycleway:right", "cycleway:both"))
    bike = mask & BIT["bike"] if contra_bike else 0
    if forward:
        return mask, walk | bike
    return walk | bike, mask


def build(pbf_path, out_path, log=print, source="BBBike New Delhi extract", source_url="", checksum=""):
    t0 = time.time()
    ids, lats, lons, ways = array("q"), array("d"), array("d"), []
    ts = None
    for blk in osmpbf.read_blocks(pbf_path):
        if "header" in blk:
            ts = blk["header"].get("replication_timestamp")
            continue
        i, la, lo = blk["nodes"]
        ids.extend(i)
        lats.extend(la)
        lons.extend(lo)
        for wid, tags, refs in blk["ways"]:
            if "highway" in tags:
                ways.append((wid, {k: tags[k] for k in KEEP_TAGS if k in tags}, refs))
    log(f"  read {len(ids):,} nodes and {len(ways):,} highway ways in {time.time() - t0:.0f}s")
    if any(ids[i] > ids[i + 1] for i in range(0, len(ids) - 1, 997)):
        raise osmpbf.PbfError("Nodes are not sorted by id; this extract is not supported.")

    kept = []
    for wid, tags, refs in ways:
        mask = access_bits(tags)
        if mask and len(refs) >= 2:
            f, r = directions(tags, mask)
            if f | r:
                kept.append((wid, tags, refs, f, r))
    log(f"  {len(kept):,} ways are usable by at least one profile")

    needed = {r for _, _, refs, _, _ in kept for r in refs}
    xy, n_ids = {}, len(ids)
    for r in needed:
        p = bisect_left(ids, r)
        if p < n_ids and ids[p] == r:
            xy[r] = (lats[p], lons[p])
    del ids, lats, lons

    chains = []
    for wid, tags, refs, f, r in kept:
        run = []
        for ref in refs:
            if ref in xy:
                run.append(ref)
            else:
                if len(run) >= 2:
                    chains.append((wid, tags, run, f, r))
                run = []
        if len(run) >= 2:
            chains.append((wid, tags, run, f, r))
    use = Counter()
    for _, _, run, _, _ in chains:
        use.update(run)
        use[run[0]] += 1
        use[run[-1]] += 1
    inter = {n for n, c in use.items() if c >= 2}

    index, nlat, nlon = {}, [], []

    def node(osm_id):
        k = index.get(osm_id)
        if k is None:
            k = index[osm_id] = len(nlat)
            nlat.append(xy[osm_id][0])
            nlon.append(xy[osm_id][1])
        return k

    seg = defaultdict(list)
    shape_lat, shape_lon, shape_off = [], [], [0]
    for wid, tags, run, f, r in chains:
        cls = CLASS_IX[tags["highway"]]
        ms = parse_maxspeed(tags.get("maxspeed"))
        start, acc, mid = 0, 0.0, []
        for i in range(1, len(run)):
            a, b = xy[run[i - 1]], xy[run[i]]
            acc += equirect_m(a[0], a[1], b[0], b[1])
            if run[i] in inter or i == len(run) - 1:
                u, v = node(run[start]), node(run[i])
                if acc > 0 or mid:
                    seg["u"].append(u)
                    seg["v"].append(v)
                    seg["len"].append(acc)
                    seg["cls"].append(cls)
                    seg["ms"].append(ms)
                    seg["fwd"].append(f)
                    seg["rev"].append(r)
                    seg["way"].append(wid)
                    for p in mid:
                        shape_lat.append(p[0])
                        shape_lon.append(p[1])
                    shape_off.append(len(shape_lat))
                start, acc, mid = i, 0.0, []
            else:
                mid.append(b)
    log(f"  {len(seg['u']):,} segments between {len(nlat):,} junctions")

    # keep the largest connected piece
    n = len(nlat)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in zip(seg["u"], seg["v"]):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    size = Counter(find(i) for i in range(n))
    main = size.most_common(1)[0][0]
    remap, keep_lat, keep_lon = {}, [], []
    for i in range(n):
        if find(i) == main:
            remap[i] = len(keep_lat)
            keep_lat.append(nlat[i])
            keep_lon.append(nlon[i])
    cols = {k: [] for k in ("u", "v", "len", "cls", "ms", "fwd", "rev", "way")}
    s_lat, s_lon, s_off = [], [], [0]
    for s in range(len(seg["u"])):
        if seg["u"][s] in remap:
            for k in cols:
                cols[k].append(seg[k][s])
            cols["u"][-1], cols["v"][-1] = remap[seg["u"][s]], remap[seg["v"][s]]
            s_lat.extend(shape_lat[shape_off[s]:shape_off[s + 1]])
            s_lon.extend(shape_lon[shape_off[s]:shape_off[s + 1]])
            s_off.append(len(s_lat))
    extract_date = datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else None
    meta = {"format": 1, "source": source, "source_url": source_url, "pbf_md5": checksum, "extract_date": extract_date,
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "licence": "© OpenStreetMap contributors. Data available under the Open Database Licence (ODbL) 1.0: https://www.openstreetmap.org/copyright",
            "junctions": len(keep_lat), "segments": len(cols["u"]), "dropped_disconnected_junctions": n - len(keep_lat)}
    g = RoadGraph(meta, keep_lat, keep_lon, cols["u"], cols["v"], cols["len"], cols["cls"], cols["ms"], cols["fwd"], cols["rev"],
                  s_off, s_lat, s_lon, cols["way"])
    g.save(out_path)
    log(f"  graph: {g.n:,} junctions, {g.m:,} segments; written to {out_path} in {time.time() - t0:.0f}s")
    return meta
