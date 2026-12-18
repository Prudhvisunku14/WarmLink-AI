"""Phase 5B.1: a small OpenStreetMap PBF reader using only the Python standard library.

It understands exactly what road routing needs: dense nodes (id, latitude, longitude) and ways (id, tags, node
references). Relations, metadata (version, user, timestamps) and node tags are skipped. The format is protobuf
(https://wiki.openstreetmap.org/wiki/PBF_Format); only the handful of fields below are decoded, so no protobuf
package is needed.

    for block in read_blocks(path):          # one PrimitiveBlock at a time, so memory stays small
        block["nodes"]   -> (ids, lats, lons)   decimal degrees
        block["ways"]    -> [(way_id, {tag: value}, [node_id, ...]), ...]

Reading a 38 MB extract takes under a minute. Nothing here touches the network or any database.
"""

import struct
import zlib


class PbfError(ValueError):
    pass


# ------------------------------------------------------------------ protobuf wire format
def _varint(buf, pos):
    shift = result = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if b < 0x80:
            return result, pos
        shift += 7
        if shift > 70:
            raise PbfError("malformed varint")


def _packed(buf):
    """All varints of a packed repeated field."""
    out, pos, n = [], 0, len(buf)
    while pos < n:
        shift = result = 0
        while True:
            b = buf[pos]
            pos += 1
            result |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
        out.append(result)
    return out


def _zigzag(values):
    return [(v >> 1) ^ -(v & 1) for v in values]


def _fields(buf):
    """Yield (field number, wire type, value). value is an int for varints and bytes for length-delimited fields."""
    pos, n = 0, len(buf)
    while pos < n:
        key, pos = _varint(buf, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 2:
            size, pos = _varint(buf, pos)
            value = buf[pos:pos + size]
            pos += size
        elif wire == 1:
            value, pos = buf[pos:pos + 8], pos + 8
        elif wire == 5:
            value, pos = buf[pos:pos + 4], pos + 4
        else:
            raise PbfError(f"unsupported wire type {wire}")
        yield field, wire, value


def _delta(values):
    out, total = [], 0
    for v in values:
        total += v
        out.append(total)
    return out


# ------------------------------------------------------------------ OSM structures
def _string_table(buf):
    return [bytes(v).decode("utf-8", "replace") for f, _, v in _fields(buf) if f == 1]


def _dense(buf, lat_off, lon_off, gran):
    ids = lats = lons = ()
    for f, _, v in _fields(buf):
        if f == 1:
            ids = _delta(_zigzag(_packed(v)))
        elif f == 8:
            lats = _delta(_zigzag(_packed(v)))
        elif f == 9:
            lons = _delta(_zigzag(_packed(v)))
    k = 1e-9 * gran
    return ids, [(lat_off + gran * x) * 1e-9 for x in lats], [(lon_off + gran * x) * 1e-9 for x in lons]


def _way(buf, strings):
    wid, keys, vals, refs = 0, (), (), ()
    for f, _, v in _fields(buf):
        if f == 1:
            wid = v
        elif f == 2:
            keys = _packed(v)
        elif f == 3:
            vals = _packed(v)
        elif f == 8:
            refs = _delta(_zigzag(_packed(v)))
    return wid, {strings[k]: strings[x] for k, x in zip(keys, vals)}, refs


def _block(buf):
    strings, groups = [""], []
    gran, lat_off, lon_off = 100, 0, 0
    for f, _, v in _fields(buf):
        if f == 1:
            strings = _string_table(v)
        elif f == 2:
            groups.append(v)
        elif f == 17:
            gran = v
        elif f == 19:
            lat_off = (v >> 1) ^ -(v & 1)
        elif f == 20:
            lon_off = (v >> 1) ^ -(v & 1)
    ids, lats, lons, ways = [], [], [], []
    for g in groups:
        for f, _, v in _fields(g):
            if f == 2:
                a, b, c = _dense(v, lat_off, lon_off, gran)
                ids += a
                lats += b
                lons += c
            elif f == 3:
                ways.append(_way(v, strings))
            elif f == 1:  # plain (non-dense) node; rare in extracts
                nid = la = lo = 0
                for ff, _, vv in _fields(v):
                    if ff == 1:
                        nid = (vv >> 1) ^ -(vv & 1)
                    elif ff == 8:
                        la = (vv >> 1) ^ -(vv & 1)
                    elif ff == 9:
                        lo = (vv >> 1) ^ -(vv & 1)
                ids.append(nid)
                lats.append((lat_off + gran * la) * 1e-9)
                lons.append((lon_off + gran * lo) * 1e-9)
    return {"nodes": (ids, lats, lons), "ways": ways}


def read_blocks(path):
    """Yield each OSMData block as {"nodes": (ids, lats, lons), "ways": [...]}. Also yields {"header": {...}} first."""
    with open(path, "rb") as fh:
        while True:
            head = fh.read(4)
            if not head:
                return
            if len(head) < 4:
                raise PbfError("truncated file")
            (hsize,) = struct.unpack(">I", head)
            if hsize > 64 * 1024:
                raise PbfError("implausible header size; this is not an OSM PBF file")
            kind, dsize = "", 0
            for f, _, v in _fields(fh.read(hsize)):
                if f == 1:
                    kind = bytes(v).decode("ascii", "replace")
                elif f == 3:
                    dsize = v
            body = fh.read(dsize)
            raw, packed = None, None
            for f, _, v in _fields(body):
                if f == 1:
                    raw = v
                elif f == 3:
                    packed = v
            data = raw if raw is not None else zlib.decompress(packed) if packed is not None else None
            if data is None:
                raise PbfError("unsupported blob compression")
            if kind == "OSMHeader":
                info = {}
                for f, _, v in _fields(data):
                    if f == 4:
                        info.setdefault("required", []).append(bytes(v).decode("ascii", "replace"))
                    elif f == 32:
                        info["replication_timestamp"] = v
                    elif f == 16:
                        info["writing_program"] = bytes(v).decode("utf-8", "replace")
                yield {"header": info}
            elif kind == "OSMData":
                yield _block(data)


# ------------------------------------------------------------------ writing (used by the tests to build tiny fixtures)
def _w_varint(n):
    out = bytearray()
    n &= (1 << 64) - 1
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _w_zigzag(n):
    return (n << 1) ^ (n >> 63)


def _w_field(num, wire, payload):
    key = _w_varint((num << 3) | wire)
    return key + (_w_varint(len(payload)) + payload if wire == 2 else payload)


def _w_packed(values):
    return b"".join(_w_varint(v) for v in values)


def _w_delta(values):
    prev, out = 0, []
    for v in values:
        out.append(_w_zigzag(v - prev))
        prev = v
    return out


def write_test_pbf(path, nodes, ways):
    """Write a minimal valid PBF: nodes [(id, lat, lon)] sorted by id, ways [(id, {tags}, [node ids])].
    Only for building small test fixtures; production data comes from a downloaded extract."""
    strings = [b""]
    index = {}

    def s(text):
        if text not in index:
            index[text] = len(strings)
            strings.append(text.encode("utf-8"))
        return index[text]

    way_msgs = []
    for wid, tags, refs in ways:
        keys = [s(k) for k in tags]
        vals = [s(tags[k]) for k in tags]
        way_msgs.append(_w_field(1, 0, _w_varint(wid)) + _w_field(2, 2, _w_packed(keys)) + _w_field(3, 2, _w_packed(vals))
                        + _w_field(8, 2, _w_packed(_w_delta(refs))))
    ids = [n[0] for n in nodes]
    lat = [round(n[1] * 1e7) for n in nodes]
    lon = [round(n[2] * 1e7) for n in nodes]
    dense = (_w_field(1, 2, _w_packed(_w_delta(ids))) + _w_field(8, 2, _w_packed(_w_delta(lat)))
             + _w_field(9, 2, _w_packed(_w_delta(lon))))
    group_nodes = _w_field(2, 2, _w_field(2, 2, dense))
    group_ways = _w_field(2, 2, b"".join(_w_field(3, 2, m) for m in way_msgs))
    table = b"".join(_w_field(1, 2, x) for x in strings)
    block = _w_field(1, 2, table) + group_nodes + group_ways + _w_field(17, 0, _w_varint(100))

    def blob(kind, data):
        z = zlib.compress(data)
        body = _w_field(2, 0, _w_varint(len(data))) + _w_field(3, 2, z)
        head = _w_field(1, 2, kind.encode()) + _w_field(3, 0, _w_varint(len(body)))
        return struct.pack(">I", len(head)) + head + body

    with open(path, "wb") as fh:
        fh.write(blob("OSMHeader", _w_field(4, 2, b"OsmSchema-V0.6") + _w_field(4, 2, b"DenseNodes")))
        fh.write(blob("OSMData", block))
