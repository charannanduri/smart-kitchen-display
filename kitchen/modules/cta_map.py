"""A live, top-down map of the CTA 'L': every train on the network, a close-up around
your stations, and their next trains. The device moves the trains every minute.

    train_map:
      type: cta_map
      api_key: ${CTA_TRAIN_KEY}
      stations: ${CTA_STATIONS:-}     # map ids, e.g. "40380,41320"; empty: the nearest to home

    - {module: train_map, variant: zoom}       # the close-up: your stations and your lines' trains
    - {module: train_map, variant: network}    # all eight lines and all their trains
    - {module: train_map, variant: arrivals}   # a card per station with its next trains

The map (kitchen/assets/cta/network.json, from tools/cta_map_data.py) is drawn at build
time without trains and sent to the device as a picture; the trains are markers the
device draws on top from the positions the live API (worker/) or CTA itself reports,
pointing the way they're going. After the approach of ChicagoLMap
(github.com/charannanduri/ChicagoLMap): line shapes, station points and teardrop markers.
"""
from __future__ import annotations

import json
import math
import os
import random
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw
from pydantic import field_validator

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register
from kitchen.live import ROUTES, MapSprites, in_chicago
from kitchen.module import miles
from kitchen.render.canvas import INK, PAPER
from kitchen.render.theme import BLACK, CARD_PAD_X, CARD_PAD_Y, CARD_RADIUS, CARD_STROKE, GAP, HEADER_H, WHITE

ASSET = Path(__file__).resolve().parents[1] / "assets" / "cta" / "network.json"
POSITIONS_URL = "https://lapi.transitchicago.com/api/1.0/ttpositions.aspx"
ARRIVALS_URL = "https://lapi.transitchicago.com/api/1.0/ttarrivals.aspx"
NAMES = {"Red": "Red", "Blue": "Blue", "Brn": "Brown", "G": "Green", "Org": "Orange", "P": "Purple",
         "Pink": "Pink", "Y": "Yellow"}
M_PER_E5_LAT = 1.11132          # metres per 1e-5 degree of latitude
LOOP = (4188570, -8763090)      # Clark/Lake: where "the far end of a line" is measured from
LABEL = "caption"               # the letters on train markers


@lru_cache(maxsize=1)
def network() -> dict:
    d = json.loads(ASSET.read_text())
    d["by_id"] = {s["id"]: s for s in d["stations"]}
    return d


def e5(v: str | float) -> int:
    return round(float(v) * 1e5)


def _as_list(v) -> list:
    return [] if v is None else v if isinstance(v, list) else [v]


# ---------------------------------------------------------------------------- geometry
class View:
    """Where a map sits on the page and what it shows: a north-up projection whose
    integer form (kitchen.live.project) the device uses for the trains."""

    def __init__(self, box: Box, lat: float, lon: float, m_per_px: float, at: tuple[float, float] | None = None):
        """(lat, lon) lands at `at` within the box (default: its centre)."""
        self.box, self.m = box, m_per_px
        ax, ay = at or (box.w / 2, box.h / 2)
        py = M_PER_E5_LAT / m_per_px                      # pixels per 1e-5 degree of latitude
        px = py * math.cos(math.radians(lat / 1e5))
        self.sx, self.sy = round(px * 65536), round(py * 65536)
        self.lat0 = round(lat + ay / py)
        self.lon0 = round(lon - ax / px)

    @property
    def proj(self) -> tuple[int, int, int, int]:
        return self.lat0, self.lon0, self.sx, self.sy

    def xy(self, lat: int, lon: int) -> tuple[float, float]:
        """Position within the box, unrounded (for drawing the map itself)."""
        return (lon - self.lon0) * self.sx / 65536, (self.lat0 - lat) * self.sy / 65536

    def inside(self, lat: int, lon: int, pad: float = 0) -> bool:
        x, y = self.xy(lat, lon)
        return -pad <= x <= self.box.w + pad and -pad <= y <= self.box.h + pad

    @classmethod
    def fit(cls, box: Box, pts: list[tuple[int, int]], pad: int, area: Box | None = None) -> "View":
        """Show all of `pts`, centred in `area` (within the box; default: all of it)."""
        area = area or Box(0, 0, box.w, box.h)
        lats, lons = [p[0] for p in pts], [p[1] for p in pts]
        lat_c = (min(lats) + max(lats)) / 2
        h_m = (max(lats) - min(lats)) * M_PER_E5_LAT
        w_m = (max(lons) - min(lons)) * M_PER_E5_LAT * math.cos(math.radians(lat_c / 1e5))
        m = max(w_m / max(1, area.w - 2 * pad), h_m / max(1, area.h - 2 * pad))
        return cls(box, lat_c, (min(lons) + max(lons)) / 2, m, (area.x + area.w / 2, area.y + area.h / 2))


def disk(r: float) -> list[tuple[int, int]]:
    n = math.ceil(r)
    return [(dx, dy) for dx in range(-n, n + 1) for dy in range(-n, n + 1) if dx * dx + dy * dy <= r * r + 1e-9]


def dilate(mask: Image.Image, r: float) -> Image.Image:
    """Grow the black pixels of an "L" mask by a disc of radius r (a halo)."""
    out = mask.copy()
    for dx, dy in disk(r):
        if dx or dy:
            out = ImageChops.darker(out, ImageChops.offset(mask, dx, dy))
    return out


def teardrops(r: float, tip: float, halo: float) -> MapSprites:
    """The train marker: a disc with a point toward where it's heading, in 16 headings,
    with a white halo so it stands clear of the lines beneath."""
    n = math.ceil(tip + halo) + 1
    size, k = 2 * n + 1, 8
    c = (n + 0.5) * k
    halos, inks = [], []
    for i in range(16):
        a = math.radians(i * 22.5)
        dx, dy = math.sin(a), -math.cos(a)
        big = Image.new("L", (size * k, size * k), 255)
        d = ImageDraw.Draw(big)
        d.ellipse((c - r * k, c - r * k, c + r * k, c + r * k), fill=0)
        al = math.acos(r / tip)
        phi = math.atan2(dy, dx)
        t1 = (c + r * k * math.cos(phi + al), c + r * k * math.sin(phi + al))
        t2 = (c + r * k * math.cos(phi - al), c + r * k * math.sin(phi - al))
        d.polygon([(c + dx * tip * k, c + dy * tip * k), t1, (c, c), t2], fill=0)
        ink = big.resize((size, size), Image.Resampling.BOX).point(lambda v: 0 if v < 128 else 255)
        halos.append(dilate(ink, halo).convert("1"))
        inks.append(ink.convert("1"))
    return MapSprites(size, size, n, n, halos, inks)


# ---------------------------------------------------------------------------- drawing
class MapPainter:
    """Draws one map (lines, stations, labels) into a box-sized layer."""

    def __init__(self, view: View):
        self.v = view
        self.cv = Canvas(view.box.w, view.box.h)
        self.taken: list[Box] = []                       # labels placed so far
        self.overlays: list[tuple[int, int, Image.Image]] = []
        self.tint: Image.Image | None = None             # the water's dots: not ink, for labels

    def water(self, polys: list[list[list[list[int]]]], every: int = 2) -> None:
        """Rivers and lake as a light tint of dots (grey on a 1-bit screen), under everything."""
        k = 4
        W, H = self.v.box.w, self.v.box.h
        m = Image.new("L", (W * k, H * k), 0)
        d = ImageDraw.Draw(m)
        for rings in polys:
            pts = [self.v.xy(*q) for q in rings[0]]
            if all(x < -2 or x > W + 2 for x, _ in pts) or all(y < -2 or y > H + 2 for _, y in pts):
                continue
            for i, ring in enumerate(rings):
                d.polygon([(x * k, y * k) for x, y in (self.v.xy(*q) for q in ring)], fill=0 if i else 255)
        m = m.resize((W, H), Image.Resampling.BOX).point(lambda v: 255 if v >= 128 else 0)
        dots = Image.new("L", (W, H), 0)
        px = dots.load()
        for y in range(0, H, every):     # a dot every `every` px on every `every`th row, offset: 25% grey
            for x in range((y // every % 2) * (every // 2 or 1), W, every):
                px[x, y] = 255
        self.tint = ImageChops.invert(ImageChops.multiply(m, dots))  # black where a dot goes
        self.cv.image.paste(ImageChops.darker(self.cv.image, self.tint))

    def lines(self, segments: list[dict], width, fill=INK) -> None:
        """width(segment) -> stroke width in px (0: skip). Thin ones first, bold on top."""
        segs = sorted(((width(s), s) for s in segments), key=lambda t: t[0])

        def paint(d: ImageDraw.ImageDraw, k: int) -> None:
            for w, s in segs:
                if w <= 0:
                    continue
                pts = [self.v.xy(*p) for p in s["p"]]
                if not any(-20 <= x <= self.v.box.w + 20 and -20 <= y <= self.v.box.h + 20 for x, y in pts):
                    continue
                pts = [(x * k, y * k) for x, y in pts]
                d.line(pts, fill=fill, width=round(w * k), joint="curve")
                rr = w * k / 2
                for x, y in (pts[0], pts[-1]):
                    d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=fill)

        self.cv.supersample(Box(0, 0, self.v.box.w, self.v.box.h), paint)

    def dots(self, pts: list[tuple[float, float]], r: float, ring: float, fill=PAPER, ring_fill=INK) -> None:
        def paint(d: ImageDraw.ImageDraw, k: int) -> None:
            for x, y in pts:
                R = (r + ring) * k
                d.ellipse((x * k - R, y * k - R, x * k + R, y * k + R), fill=ring_fill)
                if r > 0:
                    d.ellipse((x * k - r * k, y * k - r * k, x * k + r * k, y * k + r * k), fill=fill)
        self.cv.supersample(Box(0, 0, self.v.box.w, self.v.box.h), paint)

    def ink_in(self, b: Box) -> int:
        """Black pixels already in a part of the layer (to keep labels off the lines)."""
        x0, y0 = max(0, b.x), max(0, b.y)
        x1, y1 = min(self.cv.width, b.r), min(self.cv.height, b.b)
        if x1 <= x0 or y1 <= y0:
            return 0
        img = self.cv.image
        if self.tint is not None:  # the water's dots don't count
            img = ImageChops.lighter(img, ImageChops.invert(self.tint))
        return img.crop((x0, y0, x1, y1)).histogram()[0]

    def free(self, b: Box, margin: int = 4) -> bool:
        if b.x < margin or b.y < margin or b.r > self.cv.width - margin or b.b > self.cv.height - margin:
            return False
        return not any(b.x < t.r and t.x < b.r and b.y < t.b and t.y < b.b for t in self.taken)

    def label(self, x: float, y: float, text: str, style: str, *, gap: float, halo: float = 2.5,
              sides: str = "rlbtRLBT", keep: bool = True, max_ink: int | None = None) -> Box | None:
        """Put a name next to the point (x, y) where it's clearest: on the side with the
        least ink under it, not over another label. `sides`: r l b t, then the corners
        (R = upper right, L = lower left, B = lower right, T = upper left), in preference
        order. keep=True: stays on top of the trains (an overlay). Returns its box."""
        c = self.cv
        tw = c.measure(text, style)
        cap = c.cap_height(style)
        w, h = tw, cap
        best = None
        for rank, s in enumerate(sides):
            bx = {"r": x + gap, "l": x - gap - w, "b": x - w / 2, "t": x - w / 2,
                  "R": x + gap * .7, "B": x + gap * .7, "L": x - gap * .7 - w, "T": x - gap * .7 - w}[s]
            by = {"r": y - h / 2, "l": y - h / 2, "b": y + gap, "t": y - gap - h,
                  "R": y - gap * .7 - h, "T": y - gap * .7 - h, "B": y + gap * .7, "L": y + gap * .7}[s]
            b = Box(round(bx), round(by), w, h)
            if not self.free(Box(b.x - 3, b.y - 3, b.w + 6, b.h + 6)):
                continue
            score = self.ink_in(b.inset(-2)) + rank * 3
            if best is None or score < best[0]:
                best = (score, b)
        if best is None or (max_ink is not None and best[0] > max_ink):
            return None
        b = best[1]
        self.taken.append(b)
        self._text(b.x, b.y + cap, text, style, halo, keep)
        return b

    def _text(self, x: int, baseline: int, text: str, style: str, halo: float, keep: bool) -> None:
        c = self.cv
        tw = c.measure(text, style)
        asc, desc = c.ascent(style), style_desc(style)
        n = math.ceil(halo) + 1
        tmp = Canvas(tw + 2 * n + 4, asc + desc + 2 * n)
        tmp.text(n + 2, n + asc, text, style)
        ox, oy = x - n - 2, baseline - n - asc
        mask = tmp.image
        grown = dilate(mask, halo)
        c.image.paste(WHITE, (ox, oy), ImageChops.invert(grown))
        c.image.paste(BLACK, (ox, oy), ImageChops.invert(mask))
        if keep:
            self.overlays.append((ox, oy, grown))

    def compose(self, c: Canvas, box: Box) -> tuple[Image.Image, list[tuple[int, int, Image.Image]]]:
        """Put the layer on a card at `box`. Returns the finished picture of the box (for
        the device) and the overlays in page coordinates."""
        c.card(box)
        inner = box.inset(CARD_STROKE)
        mask = Canvas(inner.w, inner.h)
        mask.rounded(Box(0, 0, inner.w, inner.h), CARD_RADIUS - CARD_STROKE, fill=BLACK)
        layer = self.cv.image.crop((CARD_STROKE, CARD_STROKE, CARD_STROKE + inner.w, CARD_STROKE + inner.h))
        c.image.paste(layer, (inner.x, inner.y), ImageChops.invert(mask.image))
        frame = c.image.crop((box.x, box.y, box.r, box.b)).point(lambda v: 255 if v >= 128 else 0).convert("1")
        ovs = []
        for x, y, m in self.overlays:  # in page coordinates, cut to the inside of the card
            ax, ay = box.x + x, box.y + y
            x0, y0 = max(ax, inner.x + 1), max(ay, inner.y + 1)
            x1, y1 = min(ax + m.width, inner.r - 1), min(ay + m.height, inner.b - 1)
            if x1 > x0 and y1 > y0:
                cut = m.crop((x0 - ax, y0 - ay, x1 - ax, y1 - ay))
                bb = ImageChops.invert(cut).getbbox()
                if bb:
                    ovs.append((x0 + bb[0], y0 + bb[1], cut.crop(bb)))
        return frame, ovs


def style_desc(style: str) -> int:
    from kitchen.render.theme import style as get
    return get(style).pil.getmetrics()[1]


# ---------------------------------------------------------------------------- module
@register("cta_map")
class CTAMap(Module):
    """A live map of the CTA 'L' and the next trains at your stations (see the module docstring)."""

    ttl = 60
    icon = "tram"
    private = True              # it centres on your stations
    card = False                # draws its own cards: the maps fill them edge to edge
    max_stale = 1800

    class Options(Module.Options):
        api_key: str = ""                       # CTA Train Tracker key (secret: CTA_TRAIN_KEY)
        stations: list[str] = []                # map ids ("40380") or names; empty = nearest to home
        nearest: int = 2
        lines: list[str] = []                   # your lines, drawn bold; empty = the ones at your stations
        walk_minutes: int | dict[str, int] = 0  # hide trains you can't make (per station name or id)
        zoom: float = 10.0                      # close-up scale, metres per pixel
        poll_seconds: int = 60                  # device-side refresh

        @field_validator("stations", "lines", mode="before")
        @classmethod
        def _split(cls, v):  # from a secret: "40380,41320"
            return [s.strip() for s in v.split(",") if s.strip()] if isinstance(v, str) else v

    # ------------------------------------------------------------------ data
    def _stations(self, home: tuple[float, float]) -> list[dict]:
        net = network()
        out = []
        for want in self.options.stations:
            s = net["by_id"].get(want) or next((s for s in net["stations"] if s["name"].lower() == want.lower()),
                                                None)
            if s is None:
                raise ValueError(f"no CTA station {want!r}")
            out.append(s)
        if not out:
            out = sorted(net["stations"], key=lambda s: miles(home, (s["p"][0] / 1e5, s["p"][1] / 1e5)))
            out = out[: self.options.nearest]
        return out

    def _walk(self, st: dict) -> int:
        w = self.options.walk_minutes
        return w if isinstance(w, int) else int(w.get(st["id"], w.get(st["name"], 0)))

    async def fetch(self, ctx):
        loc = ctx.location
        stations = self._stations((loc.latitude, loc.longitude))
        key = self.options.api_key.strip()
        if not key:
            if os.environ.get("KITCHEN_DEMO"):
                return self.demo(ctx, stations)
            raise SetupNeeded("Add your CTA Train Tracker key as the CTA_TRAIN_KEY secret.")
        d = await fetch.get_json(ctx.http, POSITIONS_URL, params={
            "key": key, "rt": ",".join(ROUTES), "outputType": "JSON"})
        tt = d.get("ctatt", {})
        if tt.get("errCd") not in ("0", 0, None):
            raise RuntimeError(f"CTA error {tt.get('errCd')}: {tt.get('errNm')}")
        pos = positions(tt)
        seen = int(ctx.now.timestamp())
        if tt.get("tmst"):
            seen = int(datetime.fromisoformat(tt["tmst"]).replace(tzinfo=ctx.tz).timestamp())
        rows: dict[tuple, dict] = {}
        for st in stations:
            data = await fetch.get_json(ctx.http, ARRIVALS_URL, params={
                "key": key, "mapid": st["id"], "max": 40, "outputType": "JSON"})
            at = data.get("ctatt", {})
            if at.get("errCd") not in ("0", 0, None):
                raise RuntimeError(f"CTA error {at.get('errCd')}: {at.get('errNm')}")
            for e in _as_list(at.get("eta")):
                t = int(datetime.fromisoformat(e["arrT"]).replace(tzinfo=ctx.tz).timestamp())
                r = rows.setdefault((st["id"], e["stpId"], e["rt"]), {
                    "map": st["id"], "stp": e["stpId"], "rt": e["rt"], "dests": [], "toward": e.get("stpDe", ""),
                    "times": []})
                r["times"].append(t)
                if e["destNm"] not in r["dests"]:
                    r["dests"].append(e["destNm"])
        return {"pos": pos, "seen": seen, "stations": [s["id"] for s in stations],
                "walk": {s["id"]: self._walk(s) for s in stations}, "rows": list(rows.values())}

    def demo(self, ctx, stations: list[dict]) -> dict:
        """Trains spread along every line, moving on each minute; plausible arrivals."""
        rng = random.Random(int(ctx.now.timestamp()) // 60)
        pos = []
        for s in network()["segments"]:
            p = s["p"]
            for rt in s["l"]:
                for a, b in zip(p, p[1:]):
                    if rng.random() < 0.12:
                        f = rng.random()
                        lat, lon = round(a[0] + (b[0] - a[0]) * f), round(a[1] + (b[1] - a[1]) * f)
                        hdg = math.degrees(math.atan2((b[1] - a[1]) * 0.744, b[0] - a[0])) % 360
                        pos.append([lat, lon, int(hdg + (180 if rng.random() < .5 else 0)) % 360, rt])
        t0 = int(ctx.now.timestamp())
        rows = []
        for i, st in enumerate(stations):
            for j, rt in enumerate(st["l"]):
                for k, dest in enumerate(DEMO_DESTS.get(rt, ["Loop", "Loop"])):
                    rows.append({"map": st["id"], "stp": f"3{i}{j}{k}", "rt": rt, "dests": [dest], "toward": "",
                                 "times": [t0 + 60 * m + 20 for m in rng.sample(range(1, 25), 3)]})
        return {"pos": pos, "seen": t0, "stations": [s["id"] for s in stations],
                "walk": {s["id"]: self._walk(s) for s in stations}, "rows": rows}

    # ------------------------------------------------------------------ helpers
    def _mine(self, data) -> list[str]:
        if self.options.lines:
            return [r for r in ROUTES if r in self.options.lines]
        net = network()
        return [r for r in ROUTES if any(r in net["by_id"][s]["l"] for s in data["stations"] if s in net["by_id"])]

    def _register(self, ctx, data, *, positions_too: bool) -> None:
        key = self.options.api_key.strip()
        if not key:
            return
        if positions_too:
            ctx.live.provider("pos", {"key": key, "rt": ROUTES, "poll": self.options.poll_seconds})
            ctx.live.feed({"pos": {"key": key, "rt": ROUTES}})
        else:
            ctx.live.provider("cta", {"key": key, "mapids": sorted({r["map"] for r in data["rows"]}),
                                      "poll": self.options.poll_seconds})

    def visible(self, data, ctx) -> bool:
        if ctx.slot.get("variant") == "arrivals":
            return bool(data["stations"])
        return True

    ROW_H = 30

    def _rows(self, data, sid: str) -> list[dict]:
        order = {r: i for i, r in enumerate(ROUTES)}
        rows = [r for r in data["rows"] if r["map"] == sid]
        return sorted(rows, key=lambda r: (r["stp"], order.get(r["rt"], 9)))

    def measure(self, c: Canvas, width: int, data, ctx):
        if ctx.slot.get("variant") != "arrivals":
            return None
        n = max([len(self._rows(data, s)) for s in data["stations"]] + [1])
        return 2 * CARD_PAD_Y + HEADER_H + self.ROW_H * n - 6

    # ------------------------------------------------------------------ render
    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        variant = ctx.slot.get("variant", "zoom")
        if variant == "arrivals":
            self._arrivals(c, box, data, ctx)
        elif variant == "network":
            self._network(c, box, data, ctx)
        else:
            self._zoom(c, box, data, ctx)

    def _zoom_view(self, box: Box, data) -> View:
        net = network()
        pts = [net["by_id"][s]["p"] for s in data["stations"] if s in net["by_id"]] or [LOOP]
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        v = View(box, lat, lon, self.options.zoom)
        if len(pts) > 1 and not all(v.inside(*p, pad=-60) for p in pts):  # far apart: zoom out to fit
            v = View.fit(box, pts, 60)
        return v

    def _zoom(self, c: Canvas, box: Box, data, ctx) -> None:
        net = network()
        mine = set(self._mine(data))
        v = self._zoom_view(box, data)
        p = MapPainter(v)
        yours = lambda s: bool(mine & set(s["l"]))  # noqa: E731
        p.water(net.get("water", []))
        # other lines thin; yours bold: hollow where they run underground, solid above
        p.lines(net["segments"], lambda s: 0 if yours(s) else 2)
        p.lines([s for s in net["segments"] if yours(s) and s["sub"]], lambda s: 9)
        p.lines([s for s in net["segments"] if yours(s) and s["sub"]], lambda s: 3, fill=PAPER)
        p.lines([s for s in net["segments"] if yours(s) and not s["sub"]], lambda s: 6)
        here = [net["by_id"][s] for s in data["stations"] if s in net["by_id"]]
        others = [s for s in net["stations"] if s not in here and v.inside(*s["p"], pad=8)]
        p.dots([v.xy(*s["p"]) for s in others if yours(s)], 3.0, 2.0)
        p.dots([v.xy(*s["p"]) for s in others if not yours(s)], 2.5, 1.5)
        p.dots([v.xy(*s["p"]) for s in here], 4.0, 4.5)
        for s in here:
            x, y = v.xy(*s["p"])
            p.label(x, y, s["name"], "headline", gap=13, halo=3)

        def nearness(s: dict) -> float:
            x, y = v.xy(*s["p"])
            return min((math.hypot(x - hx, y - hy) for hx, hy in (v.xy(*h["p"]) for h in here)), default=0)

        # a few more names along your lines, nearest first, where they're clear of everything
        named = 0
        for s in sorted((s for s in others if yours(s) and v.inside(*s["p"], pad=-10)), key=nearness):
            x, y = v.xy(*s["p"])
            if named < 4 and p.label(x, y, s["name"], "footnote", gap=9, max_ink=12):
                named += 1
        letters = self._letters(sorted(mine, key=ROUTES.index))
        self._legend(p, [(letters[r], NAMES[r]) for r in sorted(mine, key=ROUTES.index)])
        frame, ovs = p.compose(c, box)
        routes = []
        for rt in sorted(mine, key=ROUTES.index, reverse=True):
            dx, dy = self._center(c, letters[rt])
            routes.append((rt, letters[rt], dx, dy))
        self._register(ctx, data, positions_too=True)
        ctx.live.map(box, frame, clip=self._clip(box), proj=v.proj, sprites=teardrops(10.5, 19.0, 2.0),
                     routes=routes, positions=data["pos"], seen=data["seen"], label_style=LABEL, overlays=ovs)

    @staticmethod
    def _clip(box: Box) -> tuple[int, int, int, int, int]:
        """Markers stay inside the card's border (corners included)."""
        return box.x + CARD_STROKE, box.y + CARD_STROKE, box.w - 2 * CARD_STROKE, box.h - 2 * CARD_STROKE, CARD_RADIUS

    def _legend(self, p: "MapPainter", items: list[tuple[str, str]]) -> None:
        """Which letter is which line, in the emptiest corner of the map (if one is empty)."""
        c = p.cv
        row, pad = 26, 12
        w = 21 + 7 + max(c.measure(name, "footnote_strong") for _, name in items) + 4
        h = row * len(items) - 5
        corners = [Box(c.width - w - pad, pad, w, h), Box(c.width - w - pad, c.height - h - pad, w, h),
                   Box(pad, pad, w, h), Box(pad, c.height - h - pad, w, h)]
        corners = [b for b in corners if p.free(b.inset(-4))]
        if not corners:
            return
        b = min(corners, key=lambda b: p.ink_in(b.inset(-4)))
        if p.ink_in(b.inset(-4)) > 30:
            return
        p.taken.append(b)
        c.rounded(b.inset(-4), 8, fill=WHITE)
        mask = Canvas(b.w + 8, b.h + 8)
        mask.rounded(Box(0, 0, mask.width, mask.height), 8, fill=BLACK)
        p.overlays.append((b.x - 4, b.y - 4, mask.image))
        for i, (letter, name) in enumerate(items):
            y = b.y + i * row
            self._disc(c, b.x, y, letter)
            c.text(b.x + 28, y + 10 + c.cap_height("footnote_strong") // 2, name, "footnote_strong")

    @staticmethod
    def _letters(routes: list[str]) -> dict[str, str]:
        """One letter per line on the markers (B, G, P...), two where they'd clash."""
        first = [NAMES[r][0] for r in routes]
        return {r: NAMES[r][0] if first.count(NAMES[r][0]) == 1 else NAMES[r][:2] for r in routes}

    @staticmethod
    def _center(c: Canvas, text: str) -> tuple[int, int]:
        """Pen offset that centres `text` on a marker's centre."""
        from kitchen.render.theme import style as get
        f = get(LABEL).pil
        x0, y0, x1, y1 = f.getbbox(text, anchor="ls", features=get(LABEL).features)
        return -round((x0 + x1) / 2), -round((y0 + y1) / 2)

    def _network(self, c: Canvas, box: Box, data, ctx) -> None:
        net = network()
        mine = set(self._mine(data))
        pts = [p for s in net["segments"] for p in s["p"]]
        top = CARD_PAD_Y + HEADER_H
        v = View.fit(box, pts, 12, Box(0, top, box.w, box.h - top))
        p = MapPainter(v)
        self.header(p.cv, Box(CARD_PAD_X, CARD_PAD_Y, box.w - 2 * CARD_PAD_X, HEADER_H), "All Lines")
        p.taken.append(Box(0, 0, box.w, top))
        p.lines(net["segments"], lambda s: 3.5 if mine & set(s["l"]) else 2)
        # a ring around your stations
        here = [v.xy(*net["by_id"][s]["p"]) for s in data["stations"] if s in net["by_id"]]
        if here:
            cx, cy = sum(x for x, _ in here) / len(here), sum(y for _, y in here) / len(here)
            rr = max(math.hypot(x - cx, y - cy) for x, y in here) + 10

            def ring(d: ImageDraw.ImageDraw, k: int) -> None:  # 2.5 px, with a white edge either side
                d.ellipse(((cx - rr - 2) * k, (cy - rr - 2) * k, (cx + rr + 2) * k, (cy + rr + 2) * k),
                          outline=PAPER, width=round(6.5 * k))
                d.ellipse(((cx - rr) * k, (cy - rr) * k, (cx + rr) * k, (cy + rr) * k), outline=INK,
                          width=round(2.5 * k))
            p.cv.supersample(Box(0, 0, box.w, box.h), ring)
            p.taken.append(Box(round(cx - rr), round(cy - rr), round(2 * rr), round(2 * rr)))
        # each line's name at its far end
        ends = {}
        for s in net["stations"]:
            for rt in s["l"]:
                d = (s["p"][0] - LOOP[0]) ** 2 + ((s["p"][1] - LOOP[1]) * 0.744) ** 2
                if rt not in ends or d > ends[rt][0]:
                    ends[rt] = (d, s)
        for rt in sorted(ends, key=lambda r: (r not in mine, ROUTES.index(r))):
            x, y = v.xy(*ends[rt][1]["p"])
            p.label(x, y, NAMES[rt], "footnote_strong", gap=6, halo=2.5, sides="blrtBLRT")
        frame, ovs = p.compose(c, box)
        self._register(ctx, data, positions_too=True)
        ctx.live.map(box, frame, clip=self._clip(box),
                     proj=v.proj, sprites=teardrops(3.6, 7.5, 1.0),
                     routes=[(r, "", 0, 0) for r in sorted(ROUTES, key=lambda r: r in mine)],  # yours on top
                     positions=data["pos"], seen=data["seen"], overlays=ovs)

    def _arrivals(self, c: Canvas, box: Box, data, ctx) -> None:
        net = network()
        sids = [s for s in data["stations"] if s in net["by_id"]]
        if not sids:
            return
        self._register(ctx, data, positions_too=False)
        letters = self._letters(sorted({rt for s in sids for rt in net["by_id"][s]["l"]}, key=ROUTES.index))
        w = (box.w - GAP * (len(sids) - 1)) // len(sids)
        for i, sid in enumerate(sids):
            st = net["by_id"][sid]
            card = Box(box.x + i * (w + GAP), box.y, w if i < len(sids) - 1 else box.r - (box.x + i * (w + GAP)),
                       box.h)
            c.card(card)
            inner = card.inset(CARD_PAD_X, CARD_PAD_Y)
            right = " · ".join(NAMES[r] for r in st["l"])
            body = self.header(c, inner, st["name"], right)
            rows = self._rows(data, sid)
            if not rows:
                c.text(body.x, body.y + 14, "No trains right now", "callout")
                continue
            y = body.y - 6
            # wide enough for the widest it can get ("Due, 18 min"): it may change on the device
            cd_w = c.measure("Due", "value_sm") + c.measure(", 88", "subhead_strong") + c.measure(" min", "footnote")
            for r in rows[: max(1, (body.h + 8) // self.ROW_H)]:
                bl = y + 21
                self._disc(c, body.x, bl - 16, letters.get(r["rt"], r["rt"][:1]))
                dx = body.x + 27
                c.text(dx, bl, self._dest(r), "callout_strong", max_width=body.r - cd_w - dx - 3)
                ctx.live.countdown(Box(body.r - cd_w, y + 2, cd_w, self.ROW_H - 4), bl, r["times"],
                                   style="value_sm", rest_style="subhead_strong", unit_style="footnote",
                                   source={"p": "cta", "m": r["map"], "s": r["stp"], "r": r["rt"]},
                                   min=data.get("walk", {}).get(sid, 0), max=2, align="right", sep=", ")
                y += self.ROW_H

    @staticmethod
    def _dest(r: dict) -> str:
        """Where a platform's trains go: "O'Hare", or "Loop or 63rd" when they differ."""
        if len(r["dests"]) == 1 or not r["toward"]:
            return r["dests"][0]
        t = r["toward"].replace("Service toward ", "")
        return t[:-3] if t.endswith(" St") else t

    @staticmethod
    def _disc(c: Canvas, x: int, y: int, letter: str) -> None:
        """The marker's face, 21 px with its top-left at (x, y): a black disc with the
        line's letter, as on the map."""
        def paint(d: ImageDraw.ImageDraw, k: int) -> None:
            d.ellipse((0, 0, 21 * k, 21 * k), fill=INK)
        c.supersample(Box(x, y, 21, 21), paint)
        dx, dy = CTAMap._center(c, letter)
        c.text(x + 10 + dx, y + 10 + dy, letter, LABEL, fill=WHITE)


DEMO_DESTS = {"Blue": ["O'Hare", "Forest Park"], "G": ["Harlem/Lake", "Cottage Grove"], "Pink": ["54th/Cermak", "Loop"],
              "Red": ["Howard", "95th/Dan Ryan"], "Brn": ["Kimball", "Loop"], "Org": ["Midway", "Loop"],
              "P": ["Linden", "Loop"], "Y": ["Skokie", "Howard"]}


def positions(tt: dict) -> list[list]:
    """Train Tracker positions -> [[lat, lon, heading, route], ...], lat/lon in 1e-5 degrees."""
    codes = {r.lower(): r for r in ROUTES}
    out = []
    for route in _as_list(tt.get("route")):
        rt = codes.get(str(route.get("@name", "")).lower())
        if not rt:
            continue
        for t in _as_list(route.get("train")):
            try:
                p = [e5(t["lat"]), e5(t["lon"]), int(t.get("heading") or 0) % 360, rt]
            except (KeyError, TypeError, ValueError):
                continue
            if in_chicago(p[0], p[1]):  # a train without a GPS fix reports 0, 0
                out.append(p)
    return out
