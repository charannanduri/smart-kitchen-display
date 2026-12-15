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

    def manifest(self) -> dict:
        m = {"t": "text", "r": _r(self.box), "bl": self.baseline, "f": self.font, "tpl": self.template,
             "al": self.align[0], "inv": int(self.invert)}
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
             chars: str | None = None) -> LiveText:
        """A text the device redraws. With `source`, {$} in the template is a live value
        (`chars` lists what it may contain; default: anything printable)."""
        name = font or (style if isinstance(style, str) else f"s{id(style)}")
        want = template_chars(template)
        if source is not None:
            want += (VALUE_CHARS if chars is None else chars) + value
        self.font(name, style, want)
        if alt_style:
            self.font(alt_style, alt_style, want)
        w = LiveText(box, baseline, name, template, align, invert, source, value, strong, alt_style, pill, alt_dy)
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

    def cycle(self, box: Box, frames: list[Image.Image], every: int = 60) -> LiveCycle:
        w = LiveCycle(box, frames, every)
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
        s = expand(w.template, now, sensors, val)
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
