#!/usr/bin/env python3
"""Rebuild kitchen/assets/cta/network.json: the CTA 'L' map drawn by the cta_map module.

    .venv/bin/python tools/cta_map_data.py

Downloads three small public datasets from the City of Chicago (about 1 MB in all):

  CTA - 'L' (Rail) Lines   the track, in short segments, each saying which lines use it
                           (so shared track like the Loop is known), every branch included
  CTA - 'L' Stops          every platform with its station (map id) and lines
  Hydro                    the river and the lakefront around downtown, for the close-up

ChicagoLMap (github.com/charannanduri/ChicagoLMap) draws its map the same way, from
line shapes and station points; its prebuilt GTFS shapes have one path per line and
miss the Green Line's Ashland/63rd branch, so the City's segments are used here.

The output keeps coordinates as integers in 1/100000 of a degree (about 1 m), the
unit the display uses for train positions, with each segment simplified to 3 m.
"""
from __future__ import annotations

import json
import math
import sys
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

LINES_URL = "https://data.cityofchicago.org/api/geospatial/xbyr-jnvx?method=export&format=GeoJSON"
STOPS_URL = "https://data.cityofchicago.org/resource/8pix-ypme.json?$limit=1000"
WATER_URL = "https://data.cityofchicago.org/resource/knfe-65pw.json"
OUT = Path(__file__).resolve().parents[1] / "kitchen" / "assets" / "cta" / "network.json"
TOLERANCE_M = 3.0
# water: downtown, where the close-up usually is (south, west, north, east), and pieces bigger than this
WATER_BOX = (41.83, -87.72, 41.95, -87.58)
WATER_MIN_M2 = 2000

# names in the datasets -> Train Tracker route codes
NAMES = {"red": "Red", "blue": "Blue", "brown": "Brn", "green": "G", "orange": "Org", "purple": "P",
         "pink": "Pink", "yellow": "Y"}
STOP_FLAGS = {"red": "Red", "blue": "Blue", "brn": "Brn", "g": "G", "o": "Org", "p": "P", "pexp": "P",
              "pnk": "Pink", "y": "Y"}
ORDER = ["Red", "Blue", "Brn", "G", "Org", "P", "Pink", "Y"]


def get_json(url: str, **query: str):
    if query:
        url += "?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(url, headers={"User-Agent": "kitchen-display-tools/1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def clip_ring(ring: list[tuple[int, int]], box: tuple[int, int, int, int]) -> list[tuple[int, int]]:
    """Sutherland-Hodgman: a polygon ring (lat, lon) cut to a box (south, west, north, east)."""
    s, w, n, e = box
    edges = [(1, w, True), (1, e, False), (0, s, True), (0, n, False)]  # (axis, value, keep >=)
    out = ring
    for axis, v, ge in edges:
        if not out:
            break
        inside = (lambda p: p[axis] >= v) if ge else (lambda p: p[axis] <= v)
        src, out = out, []
        for i, cur in enumerate(src):
            prev = src[i - 1]
            if inside(cur) != inside(prev):
                t = (v - prev[axis]) / (cur[axis] - prev[axis])
                q = [0, 0]
                q[axis] = v
                q[1 - axis] = round(prev[1 - axis] + t * (cur[1 - axis] - prev[1 - axis]))
                out.append(tuple(q))
            if inside(cur):
                out.append(cur)
    return out


def water() -> list[list[list[list[int]]]]:
    """Rivers, slips and the lake around downtown: polygons as [outer ring, holes...]."""
    s, w, n, e = WATER_BOX
    rows = get_json(WATER_URL, **{"$limit": "1000", "$where": (
        f"intersects(the_geom, 'POLYGON(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))')")})
    box = (e5(s), e5(w), e5(n), e5(e))
    out = []
    for r in rows:
        if float(r.get("shape_area") or 0) < WATER_MIN_M2:
            continue
        for poly in r["the_geom"]["coordinates"]:
            rings = []
            for ring in poly:
                pts = clip_ring([(e5(lat), e5(lon)) for lon, lat, *_ in ring], box)
                pts = simplify(pts + pts[:1], TOLERANCE_M)[:-1] if len(pts) > 3 else pts
                if len(pts) >= 3:
                    rings.append([list(p) for p in pts])
                elif not rings:
                    break  # the outer ring is outside the box: so are its holes
            if rings:
                out.append(rings)
    out.sort()
    return out


def routes_of(text: str) -> list[str]:
    """"Brown, Purple (Express), Red" -> ["Red", "Brn", "P"]."""
    out = set()
    for part in text.replace("(", ",").split(","):
        word = part.replace("Line", "").strip().lower()
        if word in NAMES:
            out.add(NAMES[word])
    return sorted(out, key=ORDER.index)


def e5(v: float) -> int:
    return round(v * 1e5)


def simplify(pts: list[tuple[int, int]], tol_m: float) -> list[tuple[int, int]]:
    """Douglas-Peucker on (lat_e5, lon_e5) points, measured in metres."""
    if len(pts) < 3:
        return pts
    ky = 1.11132                                   # metres per 1e-5 degree of latitude
    kx = ky * math.cos(math.radians(pts[0][0] / 1e5))

    def dist(p, a, b):
        px, py = (p[1] - a[1]) * kx, (p[0] - a[0]) * ky
        bx, by = (b[1] - a[1]) * kx, (b[0] - a[0]) * ky
        L = bx * bx + by * by
        t = 0.0 if L == 0 else max(0.0, min(1.0, (px * bx + py * by) / L))
        return math.hypot(px - t * bx, py - t * by)

    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        best, k = 0.0, -1
        for m in range(i + 1, j):
            d = dist(pts[m], pts[i], pts[j])
            if d > best:
                best, k = d, m
        if best > tol_m:
            keep[k] = True
            stack += [(i, k), (k, j)]
    return [p for p, kp in zip(pts, keep) if kp]


def main() -> int:
    lines = get_json(LINES_URL)
    stops = get_json(STOPS_URL)
    waters = water()

    segments = []
    for f in lines["features"]:
        props, geom = f["properties"], f["geometry"]
        rts = routes_of(props.get("lines") or "")
        if not rts:
            print(f"skipping segment without known lines: {props}", file=sys.stderr)
            continue
        parts = geom["coordinates"] if geom["type"] == "MultiLineString" else [geom["coordinates"]]
        for part in parts:
            pts = [(e5(lat), e5(lon)) for lon, lat, *_ in part]
            pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
            if len(pts) < 2:
                continue
            segments.append({"l": rts, "sub": int(props.get("type") == "Subway"),
                             "p": [list(p) for p in simplify(pts, TOLERANCE_M)]})
    segments.sort(key=lambda s: (s["l"], s["p"][0]))

    by_map: dict[str, dict] = {}
    for r in stops:
        loc = r.get("location") or {}
        if "latitude" not in loc:
            continue
        s = by_map.setdefault(r["map_id"], {"id": r["map_id"], "name": r["station_name"], "l": set(), "pts": []})
        s["l"] |= {code for flag, code in STOP_FLAGS.items() if r.get(flag)}
        s["pts"].append((float(loc["latitude"]), float(loc["longitude"])))
    stations = []
    for s in sorted(by_map.values(), key=lambda s: s["id"]):
        lat = sum(p[0] for p in s["pts"]) / len(s["pts"])
        lon = sum(p[1] for p in s["pts"]) / len(s["pts"])
        stations.append({"id": s["id"], "name": s["name"], "l": sorted(s["l"], key=ORDER.index),
                         "p": [e5(lat), e5(lon)]})

    doc = {"about": "CTA 'L' track segments and stations for kitchen/modules/cta_map.py. "
                    "Coordinates: [lat, lon] in 1e-5 degrees. Rebuild: tools/cta_map_data.py",
           "source": ["City of Chicago: CTA - 'L' (Rail) Lines (xbyr-jnvx)",
                      "City of Chicago: CTA - System Information - List of 'L' Stops (8pix-ypme)",
                      "City of Chicago: Hydro (knfe-65pw), around downtown"],
           "updated": date.today().isoformat(), "segments": segments, "stations": stations, "water": waters}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # one segment or station per line: small, and readable in a diff
    body = ",\n".join(json.dumps(x, separators=(",", ":")) for x in segments)
    sts = ",\n".join(json.dumps(x, separators=(",", ":"), ensure_ascii=False) for x in stations)
    wat = ",\n".join(json.dumps(x, separators=(",", ":")) for x in waters)
    head = {k: v for k, v in doc.items() if k not in ("segments", "stations", "water")}
    text = json.dumps(head, indent=1, ensure_ascii=False)[:-2] + \
        f',\n "segments": [\n{body}\n],\n "stations": [\n{sts}\n],\n "water": [\n{wat}\n]\n}}\n'
    json.loads(text)  # sanity
    OUT.write_text(text)
    npts = sum(len(s["p"]) for s in segments)
    wpts = sum(len(r) for p in waters for r in p)
    print(f"{OUT}: {len(segments)} segments ({npts} points), {len(stations)} stations, "
          f"{len(waters)} water areas ({wpts} points), {len(text)} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
