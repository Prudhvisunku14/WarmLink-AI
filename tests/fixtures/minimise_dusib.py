"""Turn a saved DUSIB occupancy page into a minimised, gzipped test fixture.

Usage (Windows):
    py -3.12 tests\\fixtures\\minimise_dusib.py SAVED_PAGE.html tests\\fixtures\\dusib_YYYY-MM-DD.html.gz

Keeps the table structure the adapter validates: header, Day/Night sub-header,
shelter-type group rows, shelter rows and the two totals rows, plus the page's
"Updated on" line. The agency column is blanked because WarmLink does not
retain it. Values are copied exactly; nothing is generated or altered.
"""

import gzip
import re
import sys
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
from feeds import _Rows  # noqa: E402


def minimise(raw):
    table = _Rows()
    table.feed(raw)
    rows = table.rows
    h = next(k for k, r in enumerate(rows) if r[1:4] == ["NS Code", "Night Shelter", "Capacity"])
    keep = [rows[h], rows[h + 1]]
    for r in rows[h + 2 :]:
        if len(r) == 1 and r[0]:
            keep.append(r)
        elif len(r) > 4 and r[1].isdigit():
            keep.append(r[:4] + [""] + r[5:])
        elif len(r) > 3 and r[2] in ("Occupancy Summary", "Report Received"):
            keep.append(r)
    stamp = re.search(r"Updated on[^<]{0,60}", raw)
    body = "".join("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in r) + "</tr>\n" for r in keep)
    head = f"<p>{escape(stamp.group(0))}</p>\n" if stamp else ""
    return f"<html><body>\n{head}<table>\n{body}</table>\n</body></html>\n"


if __name__ == "__main__":
    src, dest = sys.argv[1], sys.argv[2]
    html = minimise(Path(src).read_text(encoding="utf-8", errors="replace"))
    with gzip.open(dest, "wt", encoding="utf-8") as fh:
        fh.write(html)
    print(f"Wrote {dest} ({len(html)} characters before compression)")
