"""Live widgets: parts of a page the *device* redraws between server builds.

The server renders everything static into the page bitmap and leaves the live
boxes blank. The device fills them in and refreshes just those boxes (partial
refresh, no flashing) as time passes or fresh data arrives.

Widget types (keep in sync with firmware/src/live.cpp):

  text      A template like "{h}:{mm}" or "{dddd}, {mmmm} {d}" re-evaluated every minute.
            With a source, {$} is a value from the live API (worker/): a score, a game
            clock, a temperature. Until the device has a fresh one it shows the build's.
            Values are "strong" or not: a strong value can use a bolder font or sit in a
            black capsule (a game in progress); the other one, an alternate font.
  countdown Minutes until a list of times, e.g. "4  11  19 min"; optionally refreshed
            on-device from a live provider (CTA Train Tracker).
  cycle     A set of pre-rendered frames shown in turn (e.g. rotating headlines).
  map       A map (pre-rendered, without trains) with train markers on top, moved every
            minute from the live API's train positions (or the device's own CTA polling).
            The build's positions stand in until fresher ones arrive, and are dropped
            once they're 10 minutes old.
  dot       Connection status in a corner: filled while the display is online (Wi-Fi up and
            its last look for new pages answered), a ring while it isn't.
  bar       Counts down to the next new pages along the bottom edge: full when a build
            arrives, shorter each minute, empty when the next one is due.

The preview draws dot and bar from `sensors`: "online" ("1" or "0", default "1") and
"bar" ("start,end" in epoch seconds, default: a build that has just arrived).

Template tokens:
  {h} {hh} {H} {HH} {mm} {ampm} {ap}       time
  {dddd} {ddd} {mmmm} {mmm} {d} {dd} {yyyy} date
  {in_temp} {in_rh} {batt}                  device sensors (shows "–" if unavailable)
  {stale}                                   "" normally; "Last update 3:12p" if the device
                                            hasn't received a new build for 90 minutes
  {$}                                       the widget's live value
"""
from __future__ import annotations

import calendar
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from PIL import Image

from .render.atlas import AtlasSet
from .render.canvas import Box, Canvas
from .render.theme import BLACK, WHITE, Style

DAYS = list(calendar.day_name)          # Monday..Sunday
MONTHS = list(calendar.month_name)[1:]   # January..December

TOKEN_CHARS = {
    "h": "0123456789", "hh": "0123456789", "H": "0123456789", "HH": "0123456789", "mm": "0123456789",
    "ampm": "AMP", "ap": "ap", "dddd": "".join(DAYS), "ddd": "".join(d[:3] for d in DAYS),
    "mmmm": "".join(MONTHS), "mmm": "".join(m[:3] for m in MONTHS), "d": "0123456789",
    "dd": "0123456789", "yyyy": "0123456789", "in_temp": "0123456789-–°", "in_rh": "0123456789–%",
    "batt": "0123456789–%", "stale": "Last update 0123456789:ap",
}
_TOKEN = re.compile(r"\{(\w+)\}")
VALUE = "{$}"
# what a value from the live API can contain (ESPN game clocks: "End of 3rd", "Final OT", "45'+2'")
VALUE_CHARS = "".join(chr(c) for c in range(32, 127)) + "°–"


def template_chars(tpl: str) -> str:
    tpl = tpl.replace(VALUE, "")
    chars = set(_TOKEN.sub("", tpl))
    for tok in _TOKEN.findall(tpl):
        if tok not in TOKEN_CHARS:
            raise ValueError(f"unknown live token {{{tok}}}")
        chars |= set(TOKEN_CHARS[tok])
    return "".join(chars)


def expand(tpl: str, now: datetime, sensors: dict[str, str] | None = None, value: str = "") -> str:
    """Python twin of firmware expandTemplate()."""
    sensors = sensors or {}
    head, sep, tail = tpl.partition(VALUE)
    if sep:  # one {$} at most; the value itself is never expanded
        return expand(head, now, sensors) + value + expand(tail, now, sensors)
    h12 = now.hour % 12 or 12
    vals = {
        "h": str(h12), "hh": f"{h12:02d}", "H": str(now.hour), "HH": f"{now.hour:02d}", "mm": f"{now.minute:02d}",
        "ampm": "AM" if now.hour < 12 else "PM", "ap": "a" if now.hour < 12 else "p",
        "dddd": DAYS[now.weekday()], "ddd": DAYS[now.weekday()][:3], "mmmm": MONTHS[now.month - 1],
        "mmm": MONTHS[now.month - 1][:3], "d": str(now.day), "dd": f"{now.day:02d}", "yyyy": str(now.year),
        "in_temp": sensors.get("in_temp", "–"), "in_rh": sensors.get("in_rh", "–"), "batt": sensors.get("batt", "–"),
        "stale": sensors.get("stale", ""),
    }
    return _TOKEN.sub(lambda m: vals.get(m.group(1), ""), tpl)


@dataclass
class LiveText:
    box: Box
    baseline: int
    font: str
    template: str
    align: str = "left"
    invert: bool = False
    source: str | None = None       # key in the live API's reply, e.g. "g:401910101:home"
    value: str = ""                 # {$} until the device has a fresh value: what the build saw
    strong: bool = True             # whether the build's value is strong
    font_alt: str | None = None     # font for values that aren't strong (default: font)
    pill: int = 0                   # > 0: strong values sit in a black capsule, this much side padding
    alt_dy: int = 0                 # baseline shift for values that aren't strong
    steps: list[tuple[int, str]] = field(default_factory=list)  # (from epoch, template): text that
    #                                 changes with the time, so the device stays right between builds

    def template_at(self, now: datetime) -> str:
        """The template for `now`: the last step that has started (the first before any)."""
        tpl = self.template
        for t, s in self.steps:
            if t <= now.timestamp():
                tpl = s
        return tpl

    def manifest(self) -> dict:
        m = {"t": "text", "r": _r(self.box), "bl": self.baseline, "f": self.font, "tpl": self.template,
             "al": self.align[0], "inv": int(self.invert)}
        if self.steps:
            m["at"] = [[t, s] for t, s in self.steps]
        if self.source is not None:
            m.update(src={"p": "live", "k": self.source}, val=self.value, st=int(self.strong))
            if self.font_alt:
                m["f2"] = self.font_alt
            if self.pill:
                m["pill"] = self.pill
            if self.alt_dy:
                m["dy2"] = self.alt_dy
        return m


@dataclass
class LiveCountdown:
    box: Box
    baseline: int
    font: str                       # first (soonest) value
    times: list[int]                # epoch seconds (fallback if the device has no live feed)
    font_rest: str | None = None    # later values
    unit_font: str | None = None
    source: dict[str, Any] | None = None  # e.g. {"p": "cta", "stpId": "30074", "rt": "Brn"}
    max: int = 3
    min: int = 0                    # hide entries sooner than this many minutes (walk time)
    sep: str = "  "
    unit: str = " min"
    due: str = "Due"
    empty: str = "–"
    align: str = "right"
    invert: bool = False

    def manifest(self) -> dict:
        m = {"t": "cd", "r": _r(self.box), "bl": self.baseline, "f": self.font, "f2": self.font_rest or self.font,
             "fu": self.unit_font or self.font_rest or self.font, "times": self.times, "max": self.max, "min": self.min,
             "sep": self.sep, "unit": self.unit, "due": self.due, "empty": self.empty, "al": self.align[0],
             "inv": int(self.invert)}
        if self.source:
            m["src"] = self.source
        return m


@dataclass
class LiveCycle:
    box: Box
    frames: list[Image.Image]
    every: int = 60  # seconds per frame

    def manifest(self, blob: bytearray) -> dict:
        refs = []
        for fr in self.frames:
            refs.append([len(blob), len(pack_1bit(fr))])
            blob.extend(pack_1bit(fr))
        return {"t": "cycle", "r": _r(self.box), "frames": refs, "every": self.every}


# ------------------------------------------------------------------ status
@dataclass
class LiveDot:
    box: Box        # square: its side is the dot's diameter
    line: int = 2   # the ring's thickness (offline)

    def manifest(self) -> dict:
        return {"t": "dot", "r": _r(self.box), "lw": self.line}


@dataclass
class LiveBar:
    box: Box

    def manifest(self) -> dict:
        return {"t": "bar", "r": _r(self.box)}


def dot_pixels(d: int, line: int, online: bool) -> list[tuple[int, int]]:
    """(column, row) of the black pixels of the status dot in its d x d box: a disc
    online, a ring `line` thick offline (firmware: renderWidget)."""
    inner = d - 2 * line
    out = []
    for j in range(d):
        for i in range(d):
            r2 = (2 * i + 1 - d) ** 2 + (2 * j + 1 - d) ** 2  # doubled, from the centre
            if r2 <= d * d and (online or r2 > inner * inner):
                out.append((i, j))
    return out


def bar_width(width: int, now: int, start: int, end: int) -> int:
    """How much of the countdown bar is filled at `now`: the share of start..end (new pages
    arrived..the next are due) still to go, taken at the start of the minute so the bar
    only moves with the device's minute redraw (firmware: renderWidget)."""
    if end <= start:
        return 0
    q = now - now % 60
    left = min(max(end - q, 0), end - start)
    return width * left // (end - start)


def status_state(sensors: dict | None, now: int) -> tuple[bool, int, int]:
    """(online, bar start, bar end) for a preview: from `sensors`, else online with a
    build that has just arrived (a full bar)."""
    s = sensors or {}
    start, end = (int(v) for v in s["bar"].split(",")) if s.get("bar") else (now, now + 1)
    return s.get("online", "1") == "1", start, end


def draw_status(w: "LiveDot | LiveBar", image: Image.Image, now: int, sensors: dict | None) -> None:
    online, start, end = status_state(sensors, now)
    b = w.box
    image.paste(WHITE, (b.x, b.y, b.x + b.w, b.y + b.h))
    px = image.load()
    if isinstance(w, LiveDot):
        for i, j in dot_pixels(b.w, w.line, online):
            px[b.x + i, b.y + j] = BLACK
    else:
        fill = bar_width(b.w, now, start, end)
        if fill:
            image.paste(BLACK, (b.x, b.y, b.x + fill, b.y + b.h))


# ------------------------------------------------------------------ train maps
ROUTES = ["Red", "Blue", "Brn", "G", "Org", "P", "Pink", "Y"]  # Train Tracker codes (firmware: routeIndex())
POS_MAX_AGE = 600       # seconds: train positions older than this aren't drawn
HEADINGS = 16           # marker sprites per map: one per 22.5° of heading


def in_chicago(lat: int, lon: int) -> bool:
    """A plausible train position (1e-5 degrees); a train without a GPS fix reports 0, 0.
    Twin of inChicago() in worker/src/index.js and firmware/src/net.cpp."""
    return 4150000 < lat < 4230000 and -8810000 < lon < -8740000


def heading_index(deg: int) -> int:
    """Which of the 16 marker sprites shows a train heading `deg` (0 = north, clockwise)."""
    return ((deg % 360) * HEADINGS + 180) // 360 % HEADINGS


def project(proj: tuple[int, int, int, int], x: int, y: int, lat: int, lon: int) -> tuple[int, int]:
    """Pixel of (lat, lon) in 1e-5 degrees, on a map whose top-left pixel is (x, y).
    proj = (lat0, lon0, sx, sy): the top-left corner, and pixels per 1e-5 degree x 65536.
    Integer maths, so the device lands on exactly the same pixel (firmware: projectPos())."""
    lat0, lon0, sx, sy = proj
    return x + (((lon - lon0) * sx + 32768) >> 16), y + (((lat0 - lat) * sy + 32768) >> 16)


def clip_span(clip: tuple[int, int, int, int, int], y: int) -> tuple[int, int] | None:
    """Columns [x0, x1) of row y inside a rounded clip rectangle (x, y, w, h, radius), or None
    (twin of firmware clipSpan())."""
    cx, cy, cw, ch, r = clip
    j = y - cy
    if j < 0 or j >= ch:
        return None
    k = min(j, ch - 1 - j)
    inset = 0
    if k < r:
        t = 2 * r - 2 * k - 1
        inset = r - math.isqrt(4 * r * r - t * t) // 2
    return cx + inset, cx + cw - inset


@dataclass
class MapSprites:
    """A train marker drawn in 16 headings. Each heading has two w x h planes: `halo`
    (every pixel the marker covers, cleared to white first) and `ink` (then set black).
    The train sits at pixel (ax, ay) of the sprite."""
    w: int
    h: int
    ax: int
    ay: int
    halo: list[Image.Image]   # black = set
    ink: list[Image.Image]


@dataclass
class LiveMap(LiveCycle):
    """A map with live train markers. frames[0] is the map without trains (the device puts
    it back before every redraw). It is a LiveCycle only so the build hands it the blob.

    Markers are drawn route by route in `routes` order, each train in the order received,
    clipped to `clip`; then the `overlays` (station names...) are copied back from the map
    so they stay readable on top of the trains.
    """
    clip: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0)   # x, y, w, h, corner radius (absolute)
    proj: tuple[int, int, int, int] = (0, 0, 0, 0)          # see project(), relative to the box
    sprites: MapSprites | None = None
    routes: list[tuple[str, str, int, int]] = field(default_factory=list)  # (route, label, dx, dy)
    font: str | None = None                                  # label font (atlas name)
    overlays: list[tuple[int, int, Image.Image]] = field(default_factory=list)  # (x, y, mask) absolute
    positions: list[list] = field(default_factory=list)      # the build's [[lat, lon, heading, route], ...]
    seen: int = 0                                            # when those were observed (epoch)

    def manifest(self, blob: bytearray) -> dict:
        def put(img: Image.Image) -> list[int]:
            bits = pack_1bit(img)
            ref = [len(blob), len(bits)]
            blob.extend(bits)
            return ref

        s = self.sprites
        m: dict[str, Any] = {"t": "map", "r": _r(self.box), "bg": put(self.frames[0]), "clip": list(self.clip),
                             "prj": list(self.proj), "src": {"p": "pos"}, "seen": self.seen,
                             "rts": [list(r) for r in self.routes],
                             "pos": [p for p in self.positions if p[3] in {r[0] for r in self.routes}]}
        if s:
            refs = [(put(h), put(k)) for h, k in zip(s.halo, s.ink)]
            plane = s.h * ((s.w + 7) // 8)
            assert all(a[1] == plane and b == [a[0] + plane, plane] for a, b in refs)
            assert all(refs[i][0][0] == refs[0][0][0] + 2 * plane * i for i in range(len(refs)))
            m["mk"] = {"w": s.w, "h": s.h, "ax": s.ax, "ay": s.ay, "o": refs[0][0][0]}  # halo, ink, halo, ink...
        if self.font:
            m["f"] = self.font
        m["ov"] = [[x, y, im.width, im.height, put(im)[0]] for x, y, im in self.overlays]
        return m

    def current(self, now_ts: float, fresh: list | None = None) -> list:
        """The positions to draw: fresh ones from the live API if any, else the build's
        while they're recent (twin of firmware mapPositions())."""
        if fresh is not None:
            return fresh
        return self.positions if now_ts - self.seen < POS_MAX_AGE else []


def map_ops(w: LiveMap, positions: list) -> list[tuple[int, int, int, str, int, int]]:
    """What the device draws, in order: (x, y, sprite, label, dx, dy) for every train
    whose marker touches the clip area (twin of firmware renderMap())."""
    s = w.sprites
    cx, cy, cw, ch, _ = w.clip
    ops = []
    for rt, label, dx, dy in w.routes:
        for lat, lon, hdg, prt in positions:
            if prt != rt:
                continue
            x, y = project(w.proj, w.box.x, w.box.y, lat, lon)
            if x - s.ax >= cx + cw or y - s.ay >= cy + ch or x - s.ax + s.w <= cx or y - s.ay + s.h <= cy:
                continue
            ops.append((x, y, heading_index(hdg), label, dx, dy))
    return ops


def draw_map(w: LiveMap, image: Image.Image, atlas: "Any | None", positions: list) -> None:
    """Draw a map widget onto an "L" image exactly as the firmware does."""
    px = image.load()
    image.paste(w.frames[0].convert("L"), (w.box.x, w.box.y))
    s = w.sprites

    def plane(img: Image.Image, x0: int, y0: int, value: int) -> None:
        src = img.load()
        for r in range(img.height):
            span = clip_span(w.clip, y0 + r)
            if span is None:
                continue
            for c in range(img.width):
                if span[0] <= x0 + c < span[1] and src[c, r] < 128:
                    px[x0 + c, y0 + r] = value

    for x, y, idx, label, dx, dy in map_ops(w, positions):
        plane(s.halo[idx], x - s.ax, y - s.ay, WHITE)
        plane(s.ink[idx], x - s.ax, y - s.ay, BLACK)
        if label and atlas is not None:
            pen = x + dx
            for ch in atlas._norm(label):
                g = atlas.glyphs.get(ch, atlas.glyphs["?"])
                if g.w and g.h:
                    stride = (g.w + 7) // 8
                    for r in range(g.h):
                        yy = y + dy + g.y0 + r
                        span = clip_span(w.clip, yy)
                        if span is None:
                            continue
                        for c in range(g.w):
                            xx = pen + g.x0 + c
                            if span[0] <= xx < span[1] and g.bits[r * stride + (c >> 3)] & (0x80 >> (c & 7)):
                                px[xx, yy] = WHITE
                pen += g.adv
    bg = w.frames[0].convert("L").load()
    for ox, oy, mask in w.overlays:
        m = mask.load()
        for r in range(mask.height):
            for c in range(mask.width):
                if m[c, r] < 128:
                    px[ox + c, oy + r] = bg[ox + c - w.box.x, oy + r - w.box.y]


def _r(b: Box) -> list[int]:
    return [b.x, b.y, b.w, b.h]


def pack_1bit(img: Image.Image) -> bytes:
    """Pack an image as 1 = black, MSB first, rows padded to bytes."""
    g = img.convert("L").point(lambda v: 255 if v < 128 else 0)  # black -> 1
    return g.convert("1", dither=Image.Dither.NONE).tobytes()


@dataclass
class LiveLayer:
    """Per-build collector modules use while rendering (ctx.live)."""
    fonts: AtlasSet = field(default_factory=AtlasSet)
    widgets: list[Any] = field(default_factory=list)
    providers: dict[str, dict] = field(default_factory=dict)

    def font(self, name: str, style: str | Style, chars: str) -> str:
        self.fonts.request(name, style, chars)
        return name

    def text(self, box: Box, baseline: int, style: str | Style, template: str, *, font: str | None = None,
             align: str = "left", invert: bool = False, source: str | None = None, value: str = "",
             strong: bool = True, alt_style: str | None = None, pill: int = 0, alt_dy: int = 0,
             chars: str | None = None, steps: list[tuple[int, str]] | None = None) -> LiveText:
        """A text the device redraws. With `source`, {$} in the template is a live value
        (`chars` lists what it may contain; default: anything printable). With `steps`
        [(epoch, template), ...], the template changes at those times."""
        name = font or (style if isinstance(style, str) else f"s{id(style)}")
        want = template_chars(template) + "".join(template_chars(s) for _, s in steps or [])
        if source is not None:
            want += (VALUE_CHARS if chars is None else chars) + value
        self.font(name, style, want)
        if alt_style:
            self.font(alt_style, alt_style, want)
        w = LiveText(box, baseline, name, template, align, invert, source, value, strong, alt_style, pill, alt_dy,
                     sorted(steps or []))
        self.widgets.append(w)
        return w

    def feed(self, config: dict) -> None:
        """Ask the live API (worker/) for something: {"games": [...]} or {"wx": {...}}."""
        self.provider("live", config)

    def countdown(self, box: Box, baseline: int, times: list[int], *, style: str, rest_style: str | None = None,
                  unit_style: str | None = None, **kw) -> LiveCountdown:
        digits = "0123456789"
        extra = kw.get("sep", "  ") + kw.get("due", "Due") + kw.get("empty", "–")
        self.font(style, style, digits + extra)
        if rest_style:
            self.font(rest_style, rest_style, digits + extra)
        if unit_style:
            self.font(unit_style, unit_style, kw.get("unit", " min"))
        else:
            self.font(rest_style or style, rest_style or style, kw.get("unit", " min"))
        w = LiveCountdown(box, baseline, style, times, rest_style, unit_style, **kw)
        self.widgets.append(w)
        return w

    def dot(self, box: Box, line: int = 2) -> LiveDot:
        """Connection status (see LiveDot)."""
        w = LiveDot(box, line)
        self.widgets.append(w)
        return w

    def bar(self, box: Box) -> LiveBar:
        """A countdown to the next new pages (see LiveBar)."""
        w = LiveBar(box)
        self.widgets.append(w)
        return w

    def cycle(self, box: Box, frames: list[Image.Image], every: int = 60) -> LiveCycle:
        w = LiveCycle(box, frames, every)
        self.widgets.append(w)
        return w

    def map(self, box: Box, background: Image.Image, *, clip: tuple[int, int, int, int, int],
            proj: tuple[int, int, int, int], sprites: MapSprites, routes: list[tuple[str, str, int, int]],
            positions: list[list], seen: int, label_style: str | Style | None = None,
            overlays: list[tuple[int, int, Image.Image]] | None = None) -> LiveMap:
        """A map whose train markers the device moves (see LiveMap). Positions are
        [lat, lon, heading, route] with lat/lon in 1e-5 degrees."""
        font = None
        labels = "".join(lbl for _, lbl, _, _ in routes)
        if labels and label_style is not None:
            font = self.font(label_style if isinstance(label_style, str) else f"s{id(label_style)}",
                             label_style, labels)
        w = LiveMap(box, [background], 60, clip, proj, sprites, routes, font, overlays or [], positions, seen)
        self.widgets.append(w)
        return w

    def provider(self, name: str, config: dict) -> None:
        cur = self.providers.setdefault(name, {})
        for k, v in config.items():
            if isinstance(v, list):
                cur.setdefault(k, [])
                cur[k] += [x for x in v if x not in cur[k]]
            else:
                cur[k] = v

    # ------------------------------------------------------------ preview
    def preview(self, c: Canvas, widgets: list[Any], now: datetime, sensors: dict[str, str] | None = None) -> None:
        """Draw widgets exactly as the firmware would (firmware/src/live.cpp)."""
        for w in widgets:
            if isinstance(w, (LiveDot, LiveBar)):
                draw_status(w, c.image, int(now.timestamp()), sensors)
                continue
            if isinstance(w, LiveMap):
                draw_map(w, c.image, self.fonts[w.font] if w.font else None, w.current(now.timestamp()))
                continue
            if isinstance(w, LiveCycle):
                idx = int(now.timestamp() // w.every) % len(w.frames)  # same rotation as the device
                c.image.paste(w.frames[idx].convert("L"), (w.box.x, w.box.y))
                continue
            c.clear(w.box, BLACK if w.invert else WHITE)
            ink = WHITE if w.invert else BLACK
            if isinstance(w, LiveText):
                s, f, pill, width = text_layout(w, now, sensors, lambda n, t: self.fonts[n].measure(t))
                x = _align_x(w.box, width, w.align)
                if pill:
                    for j, inset in enumerate(capsule_insets(w.box.h)):
                        c.draw.line((x + inset, w.box.y + j, x + width - 1 - inset, w.box.y + j), fill=ink)
                    self.fonts[f].draw(c, x + pill, w.baseline, s, WHITE if ink == BLACK else BLACK)
                else:
                    self.fonts[f].draw(c, x, w.baseline + (0 if f == w.font else w.alt_dy), s, ink)
            elif isinstance(w, LiveCountdown):
                segs = countdown_segments(w, now.timestamp())
                width = sum(self.fonts[f].measure(t) for f, t in segs)
                x = _align_x(w.box, width, w.align)
                for f, t in segs:
                    x += self.fonts[f].draw(c, x, w.baseline, t, ink)


def text_layout(w: LiveText, now: datetime, sensors: dict | None, measure,
                fresh: tuple[str, bool] | None = None) -> tuple[str, str, int, int]:
    """Python twin of firmware textLayout(): (text, font, pill padding, width).

    `fresh` is a value from the live API; if it doesn't fit the box, the build's value is used.
    """
    tries = ([fresh] if fresh is not None and w.source is not None else []) + [(w.value, w.strong)]
    for k, (val, strong) in enumerate(tries):
        s = expand(w.template_at(now), now, sensors, val)
        f = w.font if strong or not w.font_alt else w.font_alt
        pill = w.pill if strong else 0
        width = measure(f, s) + 2 * pill
        if width <= w.box.w or k == len(tries) - 1:
            return s, f, pill, width
    raise AssertionError


def capsule_insets(h: int) -> list[int]:
    """Per-row inset of a capsule h pixels tall (twin of firmware capsuleInset())."""
    return [(h - math.isqrt(h * h - (2 * j + 1 - h) ** 2)) // 2 for j in range(h)]


def countdown_segments(w: LiveCountdown, now_ts: float) -> list[tuple[str, str]]:
    """Python twin of firmware countdownSegments()."""
    mins = sorted(int((t - now_ts) // 60) for t in w.times if t - now_ts > -30)
    mins = [m for m in mins if m >= w.min][: w.max]
    if not mins:
        return [(w.font, w.empty)]
    segs: list[tuple[str, str]] = []
    for i, m in enumerate(mins):
        f = w.font if i == 0 else (w.font_rest or w.font)
        if i:
            segs.append((f, w.sep))
        segs.append((f, w.due if m <= 0 else str(m)))
    if not (len(mins) == 1 and mins[0] <= 0):
        segs.append((w.unit_font or w.font_rest or w.font, w.unit))
    return segs


def _align_x(box: Box, width: int, align: str) -> int:
    if align.startswith("c"):
        return box.x + (box.w - width) // 2
    if align.startswith("r"):
        return box.r - width
    return box.x
