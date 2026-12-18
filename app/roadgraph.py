"""Phase 5B.1: genuine road-network routing on a locally stored OpenStreetMap graph. Standard library only.

WHAT THIS IS
  A directed road graph built once from a public OpenStreetMap extract (tools/setup_road_network.py), loaded into
  memory, and searched with Dijkstra's algorithm. Distances are measured along real mapped roads. Durations are
  ESTIMATED from road-class speeds (below): the graph carries no traffic, no signal timings and no turn restrictions.
  Nothing here calls a network service. The only things that ever leave this machine are the map download made
  once by the setup tool, which contains no WarmLink data.

TRANSPORT MODES (what is actually modelled - nothing more is claimed)
  profile  vehicles                       road access rules used (from OSM tags)
  foot     none (walking)                 footways, paths, steps, streets; not motorways
  bike     bicycle                        streets and cycle tracks; not motorways; oneways respected
  motor    car, van                       motor-vehicle roads including motorways; oneways respected
  light    two_wheeler, auto_rickshaw     motor roads except motorways
  hgv      truck                          motor roads of tertiary class and above, plus unclassified/residential; no service roads
                                          or living streets. Time-of-day entry bans, axle limits and height limits are NOT modelled.
  Vehicles of one profile share the shortest-time path found for the profile's reference vehicle, and each vehicle's
  own duration is then computed along that path from its own speeds. A van and a car therefore take the same roads.

GEOMETRY AND CONNECTORS
  A position is snapped to the nearest junction that the profile can use. The straight "connector" from the real
  position to that junction is reported separately (never drawn as road) and costs time at a low connector speed.
"""

import hashlib
import heapq
import json
import math
import struct
import sys
import threading
from array import array
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta, timezone

import traffic as traffic_mod
from route_provider import KIND_LABEL, Provider

IST = timezone(timedelta(hours=5, minutes=30), "IST")

CLASSES = ["motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "tertiary",
           "tertiary_link", "unclassified", "residential", "living_street", "service", "road", "footway", "pedestrian", "path", "steps",
           "track", "cycleway"]
CLASS_IX = {c: i for i, c in enumerate(CLASSES)}
BIT = {"foot": 1, "bike": 2, "motor": 4, "light": 8, "hgv": 16}
PROFILES = tuple(BIT)
PROFILE_OF = {"none": "foot", "bicycle": "bike", "car": "motor", "van": "motor", "two_wheeler": "light", "auto_rickshaw": "light", "truck": "hgv"}
REFERENCE = {"foot": "none", "bike": "bicycle", "motor": "car", "light": "two_wheeler", "hgv": "truck"}
MODE_NOTES = {
    "foot": "Walking: footways, paths, steps and streets. Motorways excluded.",
    "bike": "Bicycle: streets and cycle tracks. Motorways excluded; one-way streets respected.",
    "motor": "Car and van: motor-vehicle roads, including motorways.",
    "light": "Two-wheeler and auto-rickshaw: motor-vehicle roads except motorways.",
    "hgv": "Goods vehicle (truck): roads of tertiary class and above, unclassified and residential streets; no service roads or "
           "living streets. Time-of-day entry bans, axle and height limits are NOT modelled.",
}

# Assumed free-flow urban planning speeds in km/h for a car. ASSUMPTIONS, not measurements of Delhi traffic.
FREE_FLOW = {"motorway": 70, "motorway_link": 45, "trunk": 50, "trunk_link": 35, "primary": 38, "primary_link": 28, "secondary": 30,
             "secondary_link": 24, "tertiary": 25, "tertiary_link": 22, "unclassified": 22, "residential": 18, "living_street": 10,
             "service": 12, "road": 15, "footway": 18, "pedestrian": 18, "path": 15, "steps": 10, "track": 12, "cycleway": 18}
VEHICLE_FACTOR = {"car": 1.0, "van": 0.9, "truck": 0.8, "two_wheeler": 1.15, "auto_rickshaw": 0.85}
VEHICLE_CAP = {"car": 60, "van": 55, "truck": 35, "two_wheeler": 45, "auto_rickshaw": 35}
BICYCLE_KMH, FOOT_KMH, STEPS_KMH = 12.0, 4.5, 2.5
JUNCTION_S = {"motor": 4.0, "light": 3.0, "hgv": 5.0, "bike": 2.0, "foot": 1.5}  # average delay per road segment boundary
CONNECTOR_KMH = {"none": 4.5, "bicycle": 10.0}
CONNECTOR_DEFAULT_KMH = 15.0
MAX_SNAP_M = 1500.0
NODE_EPS_M = 0.75   # a position this close to a junction is treated as being at it
MOTORISED = ("motor", "light", "hgv")
MOTOR_PROFILES = frozenset(MOTORISED)
MAGIC = b"WLRG1\n"
CELL = 0.004  # degrees, about 400 m: snapping grid
_VMAX = {}


def vehicle_speed_ms(vehicle, cls, maxspeed=0):
    """Metres per second for `vehicle` on a road class. Capped by the OSM maxspeed tag when there is one."""
    if vehicle == "none":
        return (STEPS_KMH if cls == "steps" else FOOT_KMH) / 3.6
    if vehicle == "bicycle":
        return min(BICYCLE_KMH, maxspeed or BICYCLE_KMH) / 3.6
    kmh = min(FREE_FLOW.get(cls, 15) * VEHICLE_FACTOR[vehicle], VEHICLE_CAP[vehicle])
    if maxspeed:
        kmh = min(kmh, float(maxspeed))
    return max(kmh, 3.0) / 3.6


def equirect_m(lat1, lon1, lat2, lon2):
    """Fast, accurate to well under 1% at city scale. Metres."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371008.8 * math.hypot(x, y)


class CoverageError(Exception):
    pass


class RoadGraph:
    """The loaded graph. Immutable after load apart from lazily built caches."""

    def __init__(self, meta, nlat, nlon, seg_u, seg_v, seg_len, seg_cls, seg_ms, seg_fwd, seg_rev, shape_off, shape_lat, shape_lon, seg_way):
        self.meta = meta
        self.nlat, self.nlon = list(nlat), list(nlon)
        self.seg_u, self.seg_v = list(seg_u), list(seg_v)
        self.seg_len, self.seg_cls, self.seg_ms = list(seg_len), list(seg_cls), list(seg_ms)
        self.seg_fwd, self.seg_rev = list(seg_fwd), list(seg_rev)
        self.shape_off, self.shape_lat, self.shape_lon = list(shape_off), list(shape_lat), list(shape_lon)
        self.seg_way = list(seg_way)
        self.n, self.m = len(self.nlat), len(self.seg_u)
        self._lock = threading.RLock()
        self._costs = OrderedDict()
        self._ok = {}
        self._sgrid = None
        self._build_adjacency()
        self._build_grid()
        lats, lons = self.nlat, self.nlon
        self.bbox = (min(lats), min(lons), max(lats), max(lons)) if lats else (0, 0, 0, 0)

    # ------------------------------------------------------------------ structure
    def _build_adjacency(self):
        deg = [0] * (self.n + 1)
        for u, v in zip(self.seg_u, self.seg_v):
            deg[u] += 1
            deg[v] += 1
        off = [0] * (self.n + 1)
        for i in range(self.n):
            off[i + 1] = off[i] + deg[i]
        fill = off[:-1].copy()
        to, edge = [0] * off[-1], [0] * off[-1]
        for s, (u, v) in enumerate(zip(self.seg_u, self.seg_v)):
            to[fill[u]], edge[fill[u]] = v, 2 * s       # travelling u -> v is edge 2s
            fill[u] += 1
            to[fill[v]], edge[fill[v]] = u, 2 * s + 1   # travelling v -> u is edge 2s+1
            fill[v] += 1
        self.adj_off, self.adj_to, self.adj_e = off, to, edge

    def _build_grid(self):
        grid = defaultdict(list)
        for i, (la, lo) in enumerate(zip(self.nlat, self.nlon)):
            grid[int(la / CELL), int(lo / CELL)].append(i)
        self.grid = grid

    # ------------------------------------------------------------------ coverage and snapping
    def covers(self, lat, lon, margin_m=1500.0):
        s, w, n, e = self.bbox
        pad = margin_m / 111000.0
        return s - pad <= lat <= n + pad and w - pad <= lon <= e + pad

    def usable(self, profile):
        """Bytearray: 1 where a node touches a segment that `profile` may use AND lies in the profile's largest connected piece."""
        with self._lock:
            hit = self._ok.get(profile)
            if hit is not None:
                return hit
            bit = BIT[profile]
            parent = list(range(self.n))

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            touched = bytearray(self.n)
            for s in range(self.m):
                if (self.seg_fwd[s] | self.seg_rev[s]) & bit:
                    a, b = self.seg_u[s], self.seg_v[s]
                    touched[a] = touched[b] = 1
                    ra, rb = find(a), find(b)
                    if ra != rb:
                        parent[ra] = rb
            size = Counter(find(i) for i in range(self.n) if touched[i])
            main = size.most_common(1)[0][0] if size else -1
            ok = bytearray(self.n)
            for i in range(self.n):
                if touched[i] and find(i) == main:
                    ok[i] = 1
            self._ok[profile] = ok
            return ok

    def seg_points(self, s):
        """Vertices of segment s from its u end to its v end, and the cumulative distance in metres at each."""
        a, b = self.shape_off[s], self.shape_off[s + 1]
        pts = [(self.nlat[self.seg_u[s]], self.nlon[self.seg_u[s]])]
        pts += [(self.shape_lat[i], self.shape_lon[i]) for i in range(a, b)]
        pts.append((self.nlat[self.seg_v[s]], self.nlon[self.seg_v[s]]))
        cum = [0.0]
        for i in range(1, len(pts)):
            cum.append(cum[-1] + equirect_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]))
        return pts, cum

    def _segment_grid(self):
        with self._lock:
            if self._sgrid is not None:
                return self._sgrid
            grid = defaultdict(set)
            for s in range(self.m):
                pts, _ = self.seg_points(s)
                for i in range(1, len(pts)):
                    (la1, lo1), (la2, lo2) = pts[i - 1], pts[i]
                    steps = max(1, int(equirect_m(la1, lo1, la2, lo2) / 150.0))
                    for k in range(steps + 1):
                        f = k / steps
                        grid[int((la1 + (la2 - la1) * f) / CELL), int((lo1 + (lo2 - lo1) * f) / CELL)].add(s)
            self._sgrid = {k: tuple(v) for k, v in grid.items()}
            return self._sgrid

    def snap(self, lat, lon, profile, max_m=MAX_SNAP_M):
        """The nearest point on a road segment that `profile` may use, or None.
        Returns {"seg", "fm" (metres from the segment's u end), "len", "dist_m" (connector), "lat", "lon"}."""
        ok = self.usable(profile)
        bit = BIT[profile]
        grid = self._segment_grid()
        cy, cx = int(lat / CELL), int(lon / CELL)
        kx = math.cos(math.radians(lat))
        best, seen = None, set()
        for r in range(0, 8):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    for s in grid.get((cy + dy, cx + dx), ()):
                        if s in seen:
                            continue
                        seen.add(s)
                        if not ((self.seg_fwd[s] | self.seg_rev[s]) & bit) or not ok[self.seg_u[s]]:
                            continue
                        pts, cum = self.seg_points(s)
                        for i in range(1, len(pts)):
                            ax, ay = pts[i - 1][1] * kx, pts[i - 1][0]
                            bx, by = pts[i][1] * kx, pts[i][0]
                            px, py = lon * kx, lat
                            vx, vy = bx - ax, by - ay
                            den = vx * vx + vy * vy
                            t = 0.0 if den == 0 else max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / den))
                            qlat, qlon = pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * t, pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * t
                            d = equirect_m(lat, lon, qlat, qlon)
                            if best is None or d < best["dist_m"]:
                                piece = cum[i] - cum[i - 1]
                                best = {"seg": s, "fm": cum[i - 1] + piece * t, "len": cum[-1], "dist_m": d, "lat": qlat, "lon": qlon}
            if best is not None and best["dist_m"] <= r * 380.0:
                break
        return best if best and best["dist_m"] <= max_m else None

    def sub_polyline(self, s, a_m, b_m):
        """Points along segment s from distance a_m to b_m (either order), interpolated at both ends."""
        pts, cum = self.seg_points(s)
        lo, hi = min(a_m, b_m), max(a_m, b_m)

        def at(d):
            d = max(0.0, min(d, cum[-1]))
            for i in range(1, len(cum)):
                if d <= cum[i]:
                    span = cum[i] - cum[i - 1]
                    t = 0.0 if span == 0 else (d - cum[i - 1]) / span
                    return (pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * t, pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * t)
            return pts[-1]

        out = [at(lo)] + [pts[i] for i in range(len(pts)) if lo < cum[i] < hi] + [at(hi)]
        return out if a_m <= b_m else out[::-1]

    # ------------------------------------------------------------------ costs
    def seg_seconds(self, s, vehicle, traffic, profile=None):
        cls = CLASSES[self.seg_cls[s]]
        profile = profile or PROFILE_OF[vehicle]
        t = self.seg_len[s] / vehicle_speed_ms(vehicle, cls, self.seg_ms[s]) + JUNCTION_S[profile]
        if profile in MOTOR_PROFILES:
            t *= traffic.factor(cls)
        return t

    def costs(self, profile, traffic):
        """Milliseconds (integers) per directed edge for the profile's reference vehicle; -1 where the edge may not be used."""
        key = (profile, traffic.key)
        with self._lock:
            hit = self._costs.get(key)
            if hit is not None:
                self._costs.move_to_end(key)
                return hit
        bit, ref = BIT[profile], REFERENCE[profile]
        out = [-1] * (2 * self.m)
        closed = traffic.closed
        speed = {}
        for s in range(self.m):
            f, r = self.seg_fwd[s] & bit, self.seg_rev[s] & bit
            if not (f or r) or s in closed:
                continue
            ck = (self.seg_cls[s], self.seg_ms[s])
            base = speed.get(ck)
            if base is None:
                cls = CLASSES[ck[0]]
                mult = traffic.factor(cls) if profile in MOTOR_PROFILES else 1.0
                base = speed[ck] = (vehicle_speed_ms(ref, cls, ck[1]), mult)
            t = int(round((self.seg_len[s] / base[0] * base[1] + JUNCTION_S[profile]) * 1000))
            if f:
                out[2 * s] = t
            if r:
                out[2 * s + 1] = t
        with self._lock:
            self._costs[key] = out
            while len(self._costs) > 6:
                self._costs.popitem(last=False)
        return out

    # ------------------------------------------------------------------ search
    def search(self, cost, roots, targets, reverse=False, cutoff=4 * 3600 * 1000):
        """Dijkstra from one or more roots {node: starting cost in ms} until every node in `targets` is settled.
        Reverse = shortest paths TO the roots. Heap entries are single integers (cost << bits | node), which is
        about a third faster in CPython than tuples."""
        off, to, edge = self.adj_off, self.adj_to, self.adj_e
        bits = max(1, self.n.bit_length())
        mask = (1 << bits) - 1
        dist, pred = dict(roots), {}
        heap = [(c << bits) | n for n, c in roots.items()]
        heapq.heapify(heap)
        left = set(targets)
        pop, push, get = heapq.heappop, heapq.heappush, dist.get
        big = 1 << 62
        settled = 0
        flip = 1 if reverse else 0
        while heap:
            k = pop(heap)
            x, d = k & mask, k >> bits
            if d > get(x, big):
                continue
            settled += 1
            if x in left:
                left.discard(x)
                if not left:
                    break
            if d > cutoff:
                break
            for i in range(off[x], off[x + 1]):
                e = edge[i] ^ flip
                c = cost[e]
                if c < 0:
                    continue
                y = to[i]
                nd = d + c
                if nd < get(y, big):
                    dist[y] = nd
                    pred[y] = (x, e)
                    push(heap, (nd << bits) | y)
        return dist, pred, settled

    def astar(self, cost, roots, tails, goal, vmax_ms, cutoff=4 * 3600 * 1000):
        """A* from `roots` {node: starting cost} to the cheapest of `tails` {node: cost of the final piece} for a goal point.
        The heuristic (straight-line distance at the fastest possible speed) never overestimates, so the answer is exact.
        Returns (dist, pred, settled); every node whose total could beat the result is final in `dist`."""
        off, to, edge = self.adj_off, self.adj_to, self.adj_e
        nlat, nlon = self.nlat, self.nlon
        glat, glon = goal
        kx = math.cos(math.radians(glat)) * 111320.0
        ky = 110574.0
        hypot = math.hypot

        def h(n):
            return hypot((nlon[n] - glon) * kx, (nlat[n] - glat) * ky) / vmax_ms * 1000.0

        dist, pred = dict(roots), {}
        heap = [(c + h(n), c, n) for n, c in roots.items()]
        heapq.heapify(heap)
        pop, push, get = heapq.heappop, heapq.heappush, dist.get
        inf = float("inf")
        best, settled = inf, 0
        while heap:
            f, d, x = pop(heap)
            if d > get(x, inf):
                continue
            if f >= best or d > cutoff:
                break
            settled += 1
            t = tails.get(x)
            if t is not None and d + t < best:
                best = d + t
            for i in range(off[x], off[x + 1]):
                c = cost[edge[i]]
                if c < 0:
                    continue
                y = to[i]
                nd = d + c
                if nd < get(y, inf):
                    dist[y] = nd
                    pred[y] = (x, edge[i])
                    push(heap, (nd + h(y), nd, y))
        return dist, pred, settled

    @staticmethod
    def path_edges(pred, root, node, reverse):
        """Forward-ordered directed edge ids of the path between `root` and `node` found by `search`
        (root is where the search started: the source for a forward search, the destination for a reverse one)."""
        edges = []
        while node in pred:
            x, e = pred[node]
            edges.append(e)
            node = x
        return tuple(edges) if reverse else tuple(reversed(edges))

    # ------------------------------------------------------------------ paths
    def edge_ends(self, e):
        s = e >> 1
        return (self.seg_u[s], self.seg_v[s]) if e % 2 == 0 else (self.seg_v[s], self.seg_u[s])

    def path_metres(self, edges):
        return sum(self.seg_len[e >> 1] for e in edges)

    def path_seconds(self, edges, vehicle, traffic):
        profile = PROFILE_OF[vehicle]
        return sum(self.seg_seconds(e >> 1, vehicle, traffic, profile) for e in edges)

    def path_geometry(self, edges, start_node=None, thin_m=6.0):
        """[[lat, lon], ...] along the path, thinned so that a long route stays light to send to a browser."""
        pts = []
        for e in edges:
            s, rev = e >> 1, e % 2
            u, v = (self.seg_v[s], self.seg_u[s]) if rev else (self.seg_u[s], self.seg_v[s])
            a, b = self.shape_off[s], self.shape_off[s + 1]
            mid = [(self.shape_lat[i], self.shape_lon[i]) for i in range(a, b)]
            if rev:
                mid.reverse()
            if not pts:
                pts.append((self.nlat[u], self.nlon[u]))
            pts.extend(mid)
            pts.append((self.nlat[v], self.nlon[v]))
        if not pts and start_node is not None:
            pts = [(self.nlat[start_node], self.nlon[start_node])]
        out, last = [], None
        for i, p in enumerate(pts):
            if last is None or i == len(pts) - 1 or equirect_m(last[0], last[1], p[0], p[1]) >= thin_m:
                out.append([round(p[0], 6), round(p[1], 6)])
                last = p
        return out

    def segments_near(self, lat, lon, radius_m):
        """Segment ids with an end within `radius_m` of a point (used to place a simulated closure)."""
        cy, cx = int(lat / CELL), int(lon / CELL)
        reach = int(radius_m / 380.0) + 1
        out = set()
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                for i in self.grid.get((cy + dy, cx + dx), ()):
                    if equirect_m(lat, lon, self.nlat[i], self.nlon[i]) <= radius_m:
                        for j in range(self.adj_off[i], self.adj_off[i + 1]):
                            out.add(self.adj_e[j] >> 1)
        return out

    def describe(self):
        return {"source": self.meta.get("source"), "extract_date": self.meta.get("extract_date"), "built_at": self.meta.get("built_at"),
                "nodes": self.n, "segments": self.m, "bbox": [round(x, 4) for x in self.bbox], "licence": self.meta.get("licence"),
                "profiles": MODE_NOTES}

    # ------------------------------------------------------------------ files
    def save(self, path):
        arrays = [("nlat", "d", self.nlat), ("nlon", "d", self.nlon), ("seg_u", "i", self.seg_u), ("seg_v", "i", self.seg_v),
                  ("seg_len", "d", self.seg_len), ("seg_cls", "B", self.seg_cls), ("seg_ms", "B", self.seg_ms),
                  ("seg_fwd", "B", self.seg_fwd), ("seg_rev", "B", self.seg_rev), ("shape_off", "i", self.shape_off),
                  ("shape_lat", "d", self.shape_lat), ("shape_lon", "d", self.shape_lon), ("seg_way", "q", self.seg_way)]
        packed = [(name, code, array(code, data)) for name, code, data in arrays]
        header = json.dumps({"meta": self.meta, "byteorder": sys.byteorder,
                             "arrays": [{"name": n, "code": c, "count": len(a)} for n, c, a in packed]}).encode("utf-8")
        with open(path, "wb") as fh:
            fh.write(MAGIC + struct.pack("<Q", len(header)) + header)
            for _, _, a in packed:
                a.tofile(fh)

    @classmethod
    def load(cls, path):
        with open(path, "rb") as fh:
            if fh.read(len(MAGIC)) != MAGIC:
                raise ValueError("This is not a WarmLink road graph file.")
            (size,) = struct.unpack("<Q", fh.read(8))
            head = json.loads(fh.read(size))
            if head.get("byteorder") != sys.byteorder:
                raise ValueError("The road graph was built on a machine with a different byte order. Rebuild it here.")
            data = {}
            for spec in head["arrays"]:
                a = array(spec["code"])
                a.fromfile(fh, spec["count"])
                data[spec["name"]] = a
        return cls(head["meta"], **{k: data[k] for k in ("nlat", "nlon", "seg_u", "seg_v", "seg_len", "seg_cls", "seg_ms", "seg_fwd", "seg_rev",
                                                         "shape_off", "shape_lat", "shape_lon", "seg_way")})

    def closure(self, segments, key, label):
        """A simulated closure: these segments cannot be used in either direction."""
        segments = frozenset(segments)
        # the key names this exact set of closed segments, so nothing cached for one closure can ever be served for another
        key = f"{key}:{hashlib.sha1(','.join(map(str, sorted(segments))).encode()).hexdigest()[:8]}"
        return traffic_mod.Traffic(key, label, "simulated", closed=segments,
                                   note=f"{len(set(segments))} road segment(s) closed in the simulation. Not a report of a real closure.")




# ====================================================================== provider
class RoadGraphProvider(Provider):
    """Routing provider backed by a RoadGraph. Results are `kind = road`: real road distances and geometry, estimated durations."""
    name = "osm-road-graph"
    kind = "road"
    has_duration = True
    expensive = True

    def __init__(self, graph, traffic=None, shared=None):
        self.graph = graph
        self.traffic = traffic or traffic_mod.NORMAL
        self._s = shared or {"lock": threading.RLock(), "snaps": {}, "legs": {}, "results": OrderedDict(), "stats": Counter(), "busy": threading.Lock()}
        self.model = None

    def with_traffic(self, traffic):
        return RoadGraphProvider(self.graph, traffic or traffic_mod.NORMAL, self._s)

    def clear(self):
        with self._s["lock"]:
            for k in ("legs", "results", "snaps"):
                self._s[k].clear()

    @property
    def stats(self):
        return dict(self._s["stats"])

    def identity(self):
        t = self.traffic
        closed = hashlib.sha1(",".join(map(str, sorted(t.closed))).encode()).hexdigest()[:10] if t.closed else ""
        return {"name": self.name, "kind": self.kind, "traffic": t.key, "closed": closed,
                "graph": [self.graph.meta.get("built_at"), self.graph.n, self.graph.m]}

    def min_minutes(self, straight_km, vehicle):
        """Lower bound on travel minutes: the straight line at the fastest speed any road gives this vehicle."""
        if vehicle not in PROFILE_OF or straight_km is None:
            return None
        v = _VMAX.get(vehicle)
        if v is None:
            v = _VMAX[vehicle] = max(vehicle_speed_ms(vehicle, c, 0) for c in CLASSES)
        return straight_km * 1000.0 / v / 60.0

    def describe(self):
        return {"name": self.name, "kind": self.kind, "label": KIND_LABEL["road"], "road_network": True, "has_duration": True,
                "traffic": self.traffic.public(), "graph": self.graph.describe(),
                "duration_basis": "Estimated from road-class speeds. No live traffic, signal timing or turn restrictions.",
                "distance_basis": "Measured along mapped roads (OpenStreetMap). Start and end connectors are straight lines.",
                "stats": self.stats}

    # ------------------------------------------------------------------ snapping
    def _snap(self, profile, p):
        key = (profile, round(p["lat"], 5), round(p["lon"], 5))
        with self._s["lock"]:
            if key in self._s["snaps"]:
                return self._s["snaps"][key]
        if not self.graph.covers(p["lat"], p["lon"]):
            res = ("outside", None)
        else:
            near = self.graph.snap(p["lat"], p["lon"], profile)
            res = ("ok", near) if near else ("far", None)
        with self._s["lock"]:
            self._s["snaps"][key] = res
        return res

    @staticmethod
    def _skey(sn):
        return (sn["seg"], int(round(sn["fm"] * 10)))

    def _speed(self, s, vehicle, profile):
        g = self.graph
        cls = CLASSES[g.seg_cls[s]]
        mult = self.traffic.factor(cls) if profile in MOTOR_PROFILES else 1.0
        return vehicle_speed_ms(vehicle, cls, g.seg_ms[s]) / mult

    def _at_junction(self, sn, profile, leaving):
        """A position within NODE_EPS_M of a junction IS at that junction. It may be left or reached there whatever the one-way direction of
        the segment it happened to snap to (the zero-length piece needs no travelling), and even if that segment is closed (the other roads
        meeting there may be open). Returns [(node, metres, edge id, milliseconds)]."""
        g, s = self.graph, sn["seg"]
        v = self._speed(s, REFERENCE[profile], profile)
        out = []
        if sn["fm"] <= NODE_EPS_M:  # at the u end: leaving toward u is edge 2s+1, arriving from u is edge 2s (their parity fixes the zero metres taken)
            out.append((g.seg_u[s], sn["fm"], 2 * s + 1 if leaving else 2 * s, int(round(sn["fm"] / v * 1000))))
        if sn["len"] - sn["fm"] <= NODE_EPS_M:
            out.append((g.seg_v[s], sn["len"] - sn["fm"], 2 * s if leaving else 2 * s + 1, int(round((sn["len"] - sn["fm"]) / v * 1000))))
        return out

    def _exits(self, sn, profile):
        """Ways to leave the snapped point onto the junction graph: [(node, metres, edge id, milliseconds under the reference vehicle)]."""
        g, s, bit = self.graph, sn["seg"], BIT[profile]
        out = []
        if s not in self.traffic.closed:
            v = self._speed(s, REFERENCE[profile], profile)
            if g.seg_rev[s] & bit:
                out.append((g.seg_u[s], sn["fm"], 2 * s + 1, int(round(sn["fm"] / v * 1000))))
            if g.seg_fwd[s] & bit:
                out.append((g.seg_v[s], sn["len"] - sn["fm"], 2 * s, int(round((sn["len"] - sn["fm"]) / v * 1000))))
        have = {x[0] for x in out}
        return out + [x for x in self._at_junction(sn, profile, True) if x[0] not in have]

    def _entries(self, sn, profile):
        """Ways to arrive at the snapped point from the junction graph."""
        g, s, bit = self.graph, sn["seg"], BIT[profile]
        out = []
        if s not in self.traffic.closed:
            v = self._speed(s, REFERENCE[profile], profile)
            if g.seg_fwd[s] & bit:
                out.append((g.seg_u[s], sn["fm"], 2 * s, int(round(sn["fm"] / v * 1000))))
            if g.seg_rev[s] & bit:
                out.append((g.seg_v[s], sn["len"] - sn["fm"], 2 * s + 1, int(round((sn["len"] - sn["fm"]) / v * 1000))))
        have = {x[0] for x in out}
        return out + [x for x in self._at_junction(sn, profile, False) if x[0] not in have]

    def _direct(self, a, b, profile):
        """Travelling along one segment from snap a to snap b: (metres, milliseconds) or None."""
        g, s, bit = self.graph, a["seg"], BIT[profile]
        if s != b["seg"] or s in self.traffic.closed:
            return None
        v = self._speed(s, REFERENCE[profile], profile)
        d = b["fm"] - a["fm"]
        if d >= 0 and g.seg_fwd[s] & bit or d <= 0 and g.seg_rev[s] & bit:
            return abs(d), int(round(abs(d) / v * 1000))
        return None

    def _vmax(self, profile):
        """The fastest speed (m/s) any edge of this profile can be given: the A* heuristic bound."""
        ref = REFERENCE[profile]
        return max(vehicle_speed_ms(ref, c, 0) for c in CLASSES) * 1.0

    # ------------------------------------------------------------------ searching
    def _search(self, profile, roots, targets, reverse):
        cost = self.graph.costs(profile, self.traffic)
        dist, pred, settled = self.graph.search(cost, roots, targets, reverse)
        self._s["stats"]["searches"] += 1
        self._s["stats"]["settled_nodes"] += settled
        return dist, pred

    def _finish(self, profile, S, D, dist, pred, reverse):
        """The best complete leg from snap S to snap D, read from a finished search.

        The search already folded the cost of the root-end piece into every distance, so the total for a candidate is
        the node distance plus the cost of the piece at the other end. Returns a leg tuple or None:
          ("direct", seg, from_m, to_m, seconds)
          ("via", seg0, fm0, head edge, node edges, tail edge, seg1, fm1, seconds)"""
        g = self.graph
        best = None
        direct = self._direct(S, D, profile)
        if direct:
            best = (direct[1], None)
        exits = {n: (e, c) for n, _, e, c in self._exits(S, profile)}
        entries = {n: (e, c) for n, _, e, c in self._entries(D, profile)}
        if reverse:  # roots are D's entry nodes; each S exit node is a candidate
            for n0, (e0, c0) in exits.items():
                if n0 in dist:
                    n1 = self._root_of(pred, n0)
                    if n1 in entries and (best is None or dist[n0] + c0 < best[0]):
                        best = (dist[n0] + c0, (n0, e0, n1, entries[n1][0], g.path_edges(pred, n1, n0, True)))
        else:  # roots are S's exit nodes; each D entry node is a candidate
            for n1, (e1, c1) in entries.items():
                if n1 in dist:
                    n0 = self._root_of(pred, n1)
                    if n0 in exits and (best is None or dist[n1] + c1 < best[0]):
                        best = (dist[n1] + c1, (n0, exits[n0][0], n1, e1, g.path_edges(pred, n0, n1, False)))
        if best is None:
            return None
        sec, pick = best
        if pick is None:
            return ("direct", S["seg"], S["fm"], D["fm"], sec / 1000.0)
        n0, e0, n1, e1, edges = pick
        return ("via", S["seg"], S["fm"], e0, edges, e1, D["seg"], D["fm"], sec / 1000.0)

    @staticmethod
    def _root_of(pred, node):
        while node in pred:
            node = pred[node][0]
        return node

    def prepare(self, legs):
        """Compute every (start, destination, vehicle) leg with as few graph searches as possible: one search from a
        shared destination (or source) answers every leg that ends (or starts) there. One batch runs at a time, so two
        requests that need the same legs never compute them twice."""
        with self._s["busy"]:
            self._prepare(legs)

    def _prepare(self, legs):
        need = defaultdict(dict)
        with self._s["lock"]:
            known = self._s["legs"]
            for a, b, veh in legs:
                profile = PROFILE_OF.get(veh)
                if not a or not b or profile is None:
                    continue
                sa, sb = self._snap(profile, a), self._snap(profile, b)
                if sa[0] != "ok" or sb[0] != "ok":
                    continue
                key = (profile, self._skey(sa[1]), self._skey(sb[1]), self.traffic.key)
                if key not in known:
                    need[profile][key] = (sa[1], sb[1])
        for profile, pairs in need.items():
            pairs = dict(pairs)
            while pairs:
                src = Counter(k[1] for k in pairs).most_common(1)[0]
                dst = Counter(k[2] for k in pairs).most_common(1)[0]
                if dst[1] >= src[1]:
                    group = {k: v for k, v in pairs.items() if k[2] == dst[0]}
                    D = next(iter(group.values()))[1]
                    roots = {n: c for n, _, _, c in self._entries(D, profile)}
                    targets = {n for _, (S, _) in group.items() for n, _, _, _ in self._exits(S, profile)}
                    dist, pred = self._search(profile, roots, targets, True) if roots else ({}, {})
                    reverse = True
                else:
                    group = {k: v for k, v in pairs.items() if k[1] == src[0]}
                    S = next(iter(group.values()))[0]
                    roots = {n: c for n, _, _, c in self._exits(S, profile)}
                    targets = {n for _, (_, D) in group.items() for n, _, _, _ in self._entries(D, profile)}
                    dist, pred = self._search(profile, roots, targets, False) if roots else ({}, {})
                    reverse = False
                with self._s["lock"]:
                    for key, (S2, D2) in group.items():
                        self._s["legs"][key] = self._finish(profile, S2, D2, dist, pred, reverse)
                for k in group:
                    del pairs[k]

    def leg_for(self, a, b, vehicle):
        """(status, leg, (snap a, snap b)). Computes the leg if it is not already known."""
        profile = PROFILE_OF.get(vehicle)
        sa, sb = self._snap(profile, a), self._snap(profile, b)
        if sa[0] != "ok" or sb[0] != "ok":
            return ("outside" if "outside" in (sa[0], sb[0]) else "far"), None, (sa, sb)
        key = (profile, self._skey(sa[1]), self._skey(sb[1]), self.traffic.key)
        with self._s["lock"]:
            hit = self._s["legs"].get(key, "miss")
        if hit == "miss":
            S, D = sa[1], sb[1]
            roots = {n: c for n, _, _, c in self._exits(S, profile)}
            tails = {n: c for n, _, _, c in self._entries(D, profile)}
            if roots and tails:
                cost = self.graph.costs(profile, self.traffic)
                dist, pred, settled = self.graph.astar(cost, roots, tails, (D["lat"], D["lon"]), self._vmax(profile))
                self._s["stats"]["searches"] += 1
                self._s["stats"]["settled_nodes"] += settled
            else:
                dist, pred = {}, {}
            hit = self._finish(profile, S, D, dist, pred, False)
            with self._s["lock"]:
                self._s["legs"][key] = hit
        else:
            self._s["stats"]["cache_hits"] += 1
        return ("ok" if hit is not None else "no_path"), hit, (sa, sb)

    # ------------------------------------------------------------------ one leg for a vehicle
    def _measure(self, leg, S, D, vehicle):
        """(metres, seconds, geometry, segment ids) for a leg, for this vehicle's own speeds."""
        g, profile = self.graph, PROFILE_OF[vehicle]
        pen = JUNCTION_S[profile]
        seg_sec = lambda s, m: m / (vehicle_speed_ms(vehicle, CLASSES[g.seg_cls[s]], g.seg_ms[s]) / (  # noqa: E731
            self.traffic.factor(CLASSES[g.seg_cls[s]]) if profile in MOTOR_PROFILES else 1.0))
        if leg[0] == "direct":
            _, s, a_m, b_m, _ = leg
            return abs(b_m - a_m), seg_sec(s, abs(b_m - a_m)), g.sub_polyline(s, a_m, b_m), [s]
        _, s0, fm0, e0, edges, e1, s1, fm1, _ = leg
        head_m = fm0 if e0 % 2 else S["len"] - fm0  # exit toward u travels fm metres; toward v travels the rest
        tail_m = fm1 if e1 % 2 == 0 else D["len"] - fm1
        metres = head_m + g.path_metres(edges) + tail_m
        seconds = seg_sec(s0, head_m) + g.path_seconds(edges, vehicle, self.traffic) + seg_sec(s1, tail_m)
        head = g.sub_polyline(s0, fm0, 0.0 if e0 % 2 else S["len"])
        tail = g.sub_polyline(s1, 0.0 if e1 % 2 == 0 else D["len"], fm1)
        mid = g.path_geometry(edges) if edges else []
        pts = head + [tuple(p) for p in mid] + tail
        used = ([s0] if head_m > NODE_EPS_M else []) + [e >> 1 for e in edges] + ([s1] if tail_m > NODE_EPS_M else [])  # a zero-length piece uses no road
        return metres, seconds, pts, used

    def route(self, a, b, vehicle):
        if not a or not b:
            return self._result(a, b, vehicle, "unavailable", detail="A position is not recorded.")
        if vehicle not in PROFILE_OF:
            return self._result(a, b, vehicle, "unavailable", detail="The vehicle type is not recorded, so no road profile can be chosen.")
        rkey = (vehicle, round(a["lat"], 5), round(a["lon"], 5), round(b["lat"], 5), round(b["lon"], 5), self.traffic.key)
        with self._s["lock"]:
            hit = self._s["results"].get(rkey)
            if hit is not None:
                self._s["results"].move_to_end(rkey)
                self._s["stats"]["result_hits"] += 1
                return {**hit, "start": self._pt(a), "destination": self._pt(b), "accuracy": self._acc(a, b)}
        status, leg, (sa, sb) = self.leg_for(a, b, vehicle)
        if status != "ok":
            why = {"outside": "A position lies outside the downloaded road network (the extract covers central and south Delhi).",
                   "far": f"A position is more than {int(MAX_SNAP_M)} m from any mapped road that this vehicle may use.",
                   "no_path": "No road route exists between the two positions for this vehicle (disconnected roads or one-way restrictions)."}[status]
            return self._result(a, b, vehicle, "unavailable", detail=why)
        S, D = sa[1], sb[1]
        profile = PROFILE_OF[vehicle]
        road_m, road_s, pts, segs = self._measure(leg, S, D, vehicle)
        ca, cb = S["dist_m"], D["dist_m"]
        kmh = CONNECTOR_KMH.get(vehicle, CONNECTOR_DEFAULT_KMH)
        seconds = road_s + (ca + cb) / (kmh / 3.6)
        geometry = [[round(p[0], 6), round(p[1], 6)] for p in _thin(pts)]
        connectors = [[[a["lat"], a["lon"]], [round(S["lat"], 6), round(S["lon"], 6)]],
                      [[round(D["lat"], 6), round(D["lon"], 6)], [b["lat"], b["lon"]]]]
        note = (f"Road distance measured on OpenStreetMap roads ({profile} profile). Duration estimated from road-class speeds"
                + (f"; {self.traffic.label}." if self.traffic.simulated else "; no live traffic."))
        res = self._result(a, b, vehicle, "road", (road_m + ca + cb) / 1000.0, seconds / 60.0, geometry, note,
                           {"road_km": round(road_m / 1000.0, 2), "connector_m": [int(round(ca)), int(round(cb))], "connectors": connectors,
                            "profile": profile, "segments": len(segs), "seg_ids": segs, "traffic": self.traffic.public(),
                            "duration_basis": "road-class speed model",
                            "straight_km": round(equirect_m(a["lat"], a["lon"], b["lat"], b["lon"]) / 1000.0, 2)})
        with self._s["lock"]:
            self._s["results"][rkey] = res
            while len(self._s["results"]) > 20000:
                self._s["results"].popitem(last=False)
        return res

    @staticmethod
    def _pt(x):
        return {"lat": x["lat"], "lon": x["lon"]}

    @staticmethod
    def _acc(a, b):
        from route_provider import _accuracy
        return _accuracy(a, b)

    # ------------------------------------------------------------------ scenario helpers
    def closure_on_route(self, a, b, vehicle, key="closure", share=0.5, radius_m=250.0):
        """Close the real roads around the point `share` of the way along the current route. Returns (traffic, description)
        or (None, reason). The closure is real graph surgery: the next route() call finds a genuinely different path."""
        r = self.route(a, b, vehicle)
        if r["status"] != "ok" or not r.get("seg_ids"):
            return None, "There is no road route to close."
        g = self.graph
        ids = r["seg_ids"]
        lens = [g.seg_len[s] for s in ids]
        target, run, centre = sum(lens) * share, 0.0, ids[0]
        for s, m in zip(ids, lens):
            run += m
            if run >= target:
                centre = s
                break
        lat, lon = g.nlat[g.seg_u[centre]], g.nlon[g.seg_u[centre]]
        near = g.segments_near(lat, lon, radius_m)
        closed = (near & set(ids)) or {centre}
        t = g.closure(closed, key, "Temporary road closure (simulated)")
        return t, f"{len(closed)} road segment(s) of the route near {lat:.4f}, {lon:.4f} are closed in the simulation."


def _thin(pts, step_m=6.0):
    out, last = [], None
    for i, p in enumerate(pts):
        if last is None or i == len(pts) - 1 or equirect_m(last[0], last[1], p[0], p[1]) >= step_m:
            out.append(p)
            last = p
    return out


def default_path(env=None):
    import os
    from pathlib import Path
    env = os.environ if env is None else env
    return Path(env.get("WARMLINK_ROAD_GRAPH") or Path(__file__).resolve().parent.parent / "data" / "roads" / "delhi-roads.graph")


def load_provider(env=None, log=None):
    """The road-graph provider if a graph file exists, else None. A broken file is reported and ignored (the application
    then falls back to its estimate, clearly labelled), never half-used."""
    path = default_path(env)
    if not path.exists():
        return None
    try:
        g = RoadGraph.load(path)
    except Exception as exc:  # corrupt or foreign file
        if log:
            log(f"Road network file {path.name} could not be used ({type(exc).__name__}: {exc}). Falling back to the estimate.")
        return None
    return RoadGraphProvider(g)
