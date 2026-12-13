"""Live widgets: parts of a page the *device* redraws between server builds.

The server renders everything static into the page bitmap and leaves the live
boxes blank. The device fills them in and refreshes just those boxes (partial
refresh, no flashing) as time passes or fresh data arrives.

Widget types (keep in sync with firmware/src/live.cpp):

  text      A template like "{h}:{mm}" or "{dddd}, {mmmm} {d}" re-evaluated every minute.
  countdown Minutes until a list of times, e.g. "4  11  19 min"; optionally refreshed
            on-device from a live provider (CTA Train Tracker).
  cycle     A set of pre-rendered frames shown in turn (e.g. rotating headlines).

Template tokens:
  {h} {hh} {H} {HH} {mm} {ampm} {ap}       time
  {dddd} {ddd} {mmmm} {mmm} {d} {dd} {yyyy} date
  {in_temp} {in_rh} {batt}                  device sensors (shows "–" if unavailable)
  {stale}                                   "" normally; "Last update 3:12p" if the device
                                            hasn't received a new build for 90 minutes
"""
from __future__ import annotations

import calendar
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


def template_chars(tpl: str) -> str:
    chars = set(_TOKEN.sub("", tpl))
    for tok in _TOKEN.findall(tpl):
        if tok not in TOKEN_CHARS:
            raise ValueError(f"unknown live token {{{tok}}}")
        chars |= set(TOKEN_CHARS[tok])
    return "".join(chars)


def expand(tpl: str, now: datetime, sensors: dict[str, str] | None = None) -> str:
    """Python twin of firmware expandTemplate()."""
    sensors = sensors or {}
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

    def manifest(self) -> dict:
        return {"t": "text", "r": _r(self.box), "bl": self.baseline, "f": self.font, "tpl": self.template,
                "al": self.align[0], "inv": int(self.invert)}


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
             align: str = "left", invert: bool = False) -> LiveText:
        name = font or (style if isinstance(style, str) else f"s{id(style)}")
        self.font(name, style, template_chars(template))
        w = LiveText(box, baseline, name, template, align, invert)
        self.widgets.append(w)
        return w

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
                a = self.fonts[w.font]
                s = expand(w.template, now, sensors)
                width = a.measure(s)
                x = _align_x(w.box, width, w.align)
                a.draw(c, x, w.baseline, s, ink)
            elif isinstance(w, LiveCountdown):
                segs = countdown_segments(w, now.timestamp())
                width = sum(self.fonts[f].measure(t) for f, t in segs)
                x = _align_x(w.box, width, w.align)
                for f, t in segs:
                    x += self.fonts[f].draw(c, x, w.baseline, t, ink)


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
