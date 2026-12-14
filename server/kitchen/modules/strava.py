"""Strava: your latest workout (with its route) after you finish, and a weekly recap.

Shows up only when there's something to see: for `recent_hours` after a workout
ends, and on Sunday evening / Monday morning for the week's totals. Uses your own
Strava API app; run tools/strava_auth.py once to get the refresh token.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, time, timedelta, timezone

import httpx

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register
from kitchen.module import hm
from kitchen.render.canvas import INK, PAPER

TOKEN_URL = "https://www.strava.com/oauth/token"
API = "https://www.strava.com/api/v3"

FOOT = {"Run", "TrailRun", "VirtualRun", "Walk", "Hike"}
BIKE = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "EBikeRide", "EMountainBikeRide", "Velomobile",
        "Handcycle"}
SWIM = {"Swim"}
NOUN = {"Run": "run", "TrailRun": "run", "VirtualRun": "run", "Walk": "walk", "Hike": "hike", "Swim": "swim",
        "WeightTraining": "workout", "Yoga": "yoga session"}


def decode_polyline(s: str) -> list[tuple[float, float]]:
    """Google's encoded polyline format, as Strava's map.summary_polyline uses."""
    pts, i, lat, lng = [], 0, 0, 0
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else result >> 1)
        lat += vals[0]
        lng += vals[1]
        pts.append((lat / 1e5, lng / 1e5))
    return pts


def encode_polyline(pts: list[tuple[float, float]]) -> str:
    out, plat, plng = [], 0, 0
    for lat, lng in pts:
        for v, prev in ((round(lat * 1e5), plat), (round(lng * 1e5), plng)):
            d = v - prev
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 0x20:
                out.append(chr((0x20 | (d & 0x1F)) + 63))
                d >>= 5
            out.append(chr(d + 63))
        plat, plng = round(lat * 1e5), round(lng * 1e5)
    return "".join(out)


def _clock(secs: float) -> str:
    secs = int(round(secs))
    h, m, s = secs // 3600, secs % 3600 // 60, secs % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _hm(secs: float) -> str:
    secs = int(secs)
    return f"{secs // 3600}h {secs % 3600 // 60}m" if secs >= 3600 else f"{secs // 60}m"


@register("strava")
class Strava(Module):
    """Your latest Strava workout, and the week's totals on Sunday evening and Monday morning."""

    icon = "rings"
    ttl = 900
    min_interval = 900          # Strava allows ~1000 reads a day; every 15 minutes is plenty
    max_stale = 12 * 3600

    class Options(Module.Options):
        client_id: str = ""
        client_secret: str = ""
        refresh_token: str = ""
        title: str = "Strava"
        recent_hours: int = 16       # show a workout this long after it ends (so last night's shows at breakfast)
        recap: bool = True           # the week's totals, Sunday from 5 PM and Monday until noon

    async def fetch(self, ctx):
        o = self.options
        if not (o.client_id and o.client_secret and o.refresh_token):
            if os.environ.get("KITCHEN_DEMO"):
                return self.demo(ctx)
            raise SetupNeeded("Add STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET and STRAVA_REFRESH_TOKEN "
                              "(see tools/strava_auth.py).", quiet=True)
        memo = ctx.memo
        now = datetime.now(timezone.utc).timestamp()
        token = memo.get("access_token") if (memo.get("expires_at") or 0) > now + 120 else None
        if not token:
            err: Exception | None = None
            tok = None
            for rt in [t for t in dict.fromkeys([memo.get("refresh_token"), o.refresh_token]) if t]:
                try:
                    r = await ctx.http.post(TOKEN_URL, data={"client_id": o.client_id, "client_secret": o.client_secret,
                                                             "grant_type": "refresh_token", "refresh_token": rt})
                    r.raise_for_status()
                    tok = r.json()
                    break
                except httpx.HTTPError as e:
                    err = e
            if tok is None:
                raise RuntimeError(f"Strava sign-in failed: {err}")
            # Strava may hand out a new refresh token; keep the newest (encrypted, between builds)
            memo.update(access_token=tok["access_token"], refresh_token=tok.get("refresh_token") or rt,
                        expires_at=tok.get("expires_at", 0))
            token = tok["access_token"]
        monday = datetime.combine(ctx.now.date() - timedelta(days=ctx.now.weekday() + 7), time.min, ctx.tz)
        acts = await fetch.get_json(ctx.http, f"{API}/athlete/activities",
                                    params={"after": int(monday.timestamp()), "per_page": 60},
                                    headers={"Authorization": f"Bearer {token}"})
        return {"activities": [self._slim(a) for a in acts]}

    @staticmethod
    def _slim(a: dict) -> dict:
        return {"name": a.get("name", ""), "type": a.get("sport_type") or a.get("type") or "Workout",
                "start": a.get("start_date"), "distance": a.get("distance") or 0, "moving": a.get("moving_time") or 0,
                "elapsed": a.get("elapsed_time") or 0, "elev": a.get("total_elevation_gain") or 0,
                "speed": a.get("average_speed") or 0, "hr": a.get("average_heartrate"),
                "kudos": a.get("kudos_count") or 0, "poly": (a.get("map") or {}).get("summary_polyline") or ""}

    def demo(self, ctx):
        start = datetime.combine(ctx.now.date(), time(7, 4), ctx.tz)
        if start > ctx.now:
            start -= timedelta(days=1)
        # a loop along the lakefront
        loop = [(41.9100 + 0.012 * math.sin(t / 40 * 2 * math.pi) * (1 if t < 20 else 0.6),
                 -87.6270 + 0.006 * (1 - math.cos(t / 40 * 2 * math.pi)) + 0.0015 * math.sin(t / 3))
                for t in range(41)]
        acts = [{"name": "Morning Run", "type": "Run", "start": start.astimezone(timezone.utc).isoformat(),
                 "distance": 8385, "moving": 2530, "elapsed": 2610, "elev": 21, "speed": 3.31, "hr": 151, "kudos": 6,
                 "poly": encode_polyline(loop)}]
        for days, kind, dist, mins in ((2, "Ride", 24140, 64), (4, "Run", 6437, 33), (5, "WeightTraining", 0, 45)):
            s = (start - timedelta(days=days)).astimezone(timezone.utc)
            acts.append({"name": "", "type": kind, "start": s.isoformat(), "distance": dist, "moving": mins * 60,
                         "elapsed": mins * 60, "elev": 0, "speed": dist / (mins * 60), "hr": None, "kudos": 2,
                         "poly": ""})
        return {"activities": acts}

    # ------------------------------------------------------------------ what to show
    def _acts(self, data, ctx) -> list[tuple[datetime, dict]]:
        out = []
        for a in data.get("activities") or []:
            try:
                out.append((datetime.fromisoformat(a["start"].replace("Z", "+00:00")).astimezone(ctx.tz), a))
            except (KeyError, ValueError, AttributeError):
                continue
        return sorted(out, key=lambda x: x[0])

    def _latest(self, data, ctx) -> tuple[datetime, dict] | None:
        acts = self._acts(data, ctx)
        if not acts:
            return None
        s, a = acts[-1]
        end = s + timedelta(seconds=a.get("elapsed") or a.get("moving") or 0)
        if timedelta(0) <= ctx.now - end <= timedelta(hours=self.options.recent_hours):
            return s, a
        return None

    def _recap_week(self, data, ctx) -> tuple[datetime, list[tuple[datetime, dict]]] | None:
        """(monday, activities) of the week to recap: this week on Sunday evening, last week on Monday morning."""
        if not self.options.recap:
            return None
        now = ctx.now
        if now.weekday() == 6 and now.hour >= 17:
            monday = now.date() - timedelta(days=6)
        elif now.weekday() == 0 and now.hour < 12:
            monday = now.date() - timedelta(days=7)
        else:
            return None
        acts = [(s, a) for s, a in self._acts(data, ctx) if monday <= s.date() < monday + timedelta(days=7)]
        return (datetime.combine(monday, time.min, ctx.tz), acts) if acts else None

    def visible(self, data, ctx) -> bool:
        return bool(self._latest(data, ctx) or self._recap_week(data, ctx))

    def measure(self, c: Canvas, width: int, data, ctx):
        if self._latest(data, ctx):
            return (30 + 50, 30 + 50 + 22)
        return (30 + 50, 30 + 50 + 64)

    # ------------------------------------------------------------------ drawing
    @property
    def _imperial(self) -> bool:
        return self.app.display.units == "imperial"

    def _dist(self, meters: float, kind: str) -> tuple[str, str]:
        if kind in SWIM:
            return (f"{meters / 0.9144:,.0f}", "yd") if self._imperial else (f"{meters:,.0f}", "m")
        v = meters / 1609.344 if self._imperial else meters / 1000
        return (f"{v:.2f}" if v < 10 else f"{v:.1f}"), ("mi" if self._imperial else "km")

    def _metrics(self, a: dict) -> list[tuple[str, str, str]]:
        """(value, unit, label) triples for the workout's sport."""
        kind, m, secs = a["type"], a.get("distance") or 0, a.get("moving") or 0
        out: list[tuple[str, str, str]] = []
        if m > 0:
            out.append((*self._dist(m, kind), "Distance"))
        out.append((_clock(secs), "", "Time"))
        if m > 0 and kind in FOOT:
            per = 1609.344 if self._imperial else 1000
            out.append((_clock(secs / (m / per)), "/mi" if self._imperial else "/km", "Pace"))
        elif m > 0 and kind in BIKE:
            v = m / secs * (2.236936 if self._imperial else 3.6) if secs else 0
            out.append((f"{v:.1f}", "mph" if self._imperial else "km/h", "Speed"))
        elif m > 0 and kind in SWIM:
            per = 91.44 if self._imperial else 100
            out.append((_clock(secs / (m / per)), "/100yd" if self._imperial else "/100m", "Pace"))
        elif a.get("hr"):
            out.append((f"{round(a['hr'])}", "bpm", "Avg Heart Rate"))
        return out

    def _when(self, s: datetime, ctx) -> str:
        if s.date() == ctx.now.date():
            return f"Today, {hm(s)}"
        if s.date() == ctx.now.date() - timedelta(days=1):
            return f"Yesterday, {hm(s)}"
        return f"{s.strftime('%A')}, {hm(s)}"

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        latest = self._latest(data, ctx)
        if latest:
            self._workout(c, box, data, ctx, *latest)
        else:
            recap = self._recap_week(data, ctx)
            if recap:
                self._recap(c, box, ctx, *recap)

    def _workout(self, c: Canvas, box: Box, data, ctx, s: datetime, a: dict) -> None:
        title = a.get("name") or NOUN.get(a["type"], "workout").capitalize()
        inner = self.header(c, box, title, self._when(s, ctx))
        pts = decode_polyline(a["poly"]) if a.get("poly") else []
        tall = inner.h >= 150   # room for the route drawn large under the numbers
        map_w = min(inner.h + 4, 64) if len(pts) > 2 and not tall else 0
        cols = self._metrics(a)
        area = Box(inner.x, inner.y, inner.w - (map_w + 14 if map_w else 0), inner.h)
        cw = area.w / max(1, len(cols))
        vb = inner.y + 4 + c.cap_height("value")
        for i, (v, unit, label) in enumerate(cols):
            x = round(area.x + cw * i)
            w = c.text(x, vb, v, "value", max_width=round(cw) - 4)
            if unit and c.measure(unit, "footnote_strong") + w + 3 < cw - 4:
                c.text(x + w + 3, vb, unit, "footnote_strong")
            c.text(x, vb + 19, label, "footnote")
        if map_w:
            self._route(c, Box(inner.r - map_w, inner.y - 2, map_w, min(map_w, inner.h + 2)), pts)
        week = self._this_week(data, ctx)
        if tall:
            if week:
                c.text(inner.x, inner.b, week, "footnote_strong", max_width=inner.w)
            if len(pts) > 2:
                self._route(c, Box(inner.x, vb + 34, inner.w, inner.b - vb - 58), pts)
        elif week and inner.h >= 64:
            c.text(inner.x, vb + 42, week, "footnote_strong", max_width=area.w)

    def _this_week(self, data, ctx) -> str:
        monday = ctx.now.date() - timedelta(days=ctx.now.weekday())
        acts = [a for s, a in self._acts(data, ctx) if s.date() >= monday]
        if not acts:
            return ""
        dist = sum(a.get("distance") or 0 for a in acts)
        n = len(acts)
        parts = [f"This week: {n} {'workout' if n == 1 else 'workouts'}"]
        if dist:
            v, unit = self._dist(dist, "Run")
            parts.append(f"{v} {unit}")
        parts.append(_hm(sum(a.get("moving") or 0 for a in acts)))
        return " · ".join(parts)

    def _route(self, c: Canvas, box: Box, pts: list[tuple[float, float]]) -> None:
        lat0 = sum(p[0] for p in pts) / len(pts)
        k = math.cos(math.radians(lat0))
        xs = [p[1] * k for p in pts]
        ys = [-p[0] for p in pts]
        w, h = max(xs) - min(xs) or 1e-6, max(ys) - min(ys) or 1e-6
        pad = 5
        scale = min((box.w - 2 * pad) / w, (box.h - 2 * pad) / h)
        ox = box.x + (box.w - w * scale) / 2
        oy = box.y + (box.h - h * scale) / 2
        xy = [(ox + (x - min(xs)) * scale, oy + (y - min(ys)) * scale) for x, y in zip(xs, ys)]

        def paint(d, kk):
            pp = [((x - box.x) * kk, (y - box.y) * kk) for x, y in xy]
            d.line(pp, fill=INK, width=round(2.5 * kk), joint="curve")
            (x0, y0), (x1, y1) = pp[0], pp[-1]
            r1, r2 = 4 * kk, 2 * kk
            d.ellipse((x1 - r1, y1 - r1, x1 + r1, y1 + r1), fill=INK)          # finish: a dot
            d.ellipse((x0 - r1, y0 - r1, x0 + r1, y0 + r1), fill=INK)          # start: a ring
            d.ellipse((x0 - r2, y0 - r2, x0 + r2, y0 + r2), fill=PAPER)

        c.supersample(box, paint)

    def _recap(self, c: Canvas, box: Box, ctx, monday: datetime, acts: list[tuple[datetime, dict]]) -> None:
        this_week = ctx.now.date() - monday.date() < timedelta(days=7)
        inner = self.header(c, box, "This Week" if this_week else "Last Week",
                            f"{len(acts)} {'workout' if len(acts) == 1 else 'workouts'}")
        dist = sum(a.get("distance") or 0 for _, a in acts)
        secs = sum(a.get("moving") or 0 for _, a in acts)
        vb = inner.y + 4 + c.cap_height("value")
        cols = []
        if dist:
            cols.append((*self._dist(dist, "Run"), "Distance"))
        cols.append((_hm(secs), "", "Time"))
        elev = sum(a.get("elev") or 0 for _, a in acts)
        if elev:
            cols.append(((f"{elev * 3.28084:,.0f}", "ft") if self._imperial else (f"{elev:,.0f}", "m")) + ("Climb",))
        cw = inner.w / 3
        for i, (v, unit, label) in enumerate(cols):
            x = round(inner.x + cw * i)
            w = c.text(x, vb, v, "value")
            if unit:
                c.text(x + w + 3, vb, unit, "footnote_strong")
            c.text(x, vb + 19, label, "footnote")
        # the workouts themselves, if there's room
        y = vb + 30
        rows = sorted(acts, key=lambda x: x[0], reverse=True)
        room = (inner.b - 15 - 72 - 8) - y
        if room >= 2 * 24:
            c.hline(inner.x, inner.r, y, 1)
            for s, a in rows[: room // 24]:
                y += 24
                c.text(inner.x, y - 6, s.strftime("%a"), "footnote_strong")
                name = a.get("name") or NOUN.get(a["type"], a["type"]).capitalize()
                c.text(inner.x + 44, y - 6, name, "callout", max_width=inner.w - 44 - 130)
                v = a.get("distance") or 0
                right = " · ".join(x for x in ((" ".join(self._dist(v, a["type"])) if v else ""),
                                               _clock(a.get("moving") or 0)) if x)
                c.text(inner.r, y - 6, right, "footnote", anchor="rs")
            y += 6
        # a bar per day (time spent), Monday to Sunday
        top, bot = max(y, inner.b - 15 - 72), inner.b - 15
        if bot - top < 16:
            return
        per_day = [0.0] * 7
        for s, a in acts:
            per_day[(s.date() - monday.date()).days] += a.get("moving") or 0
        most = max(per_day) or 1
        bw = inner.w / 7
        for i, v in enumerate(per_day):
            cx = round(inner.x + bw * (i + 0.5))
            hh = round((bot - top) * v / most)
            if v:
                c.capsule(Box(cx - 5, bot - max(hh, 8), 11, max(hh, 8)))
            else:
                c.hline(cx - 4, cx + 4, bot - 1, 2)
            c.text(cx, inner.b, "MTWTFSS"[i], "caption", anchor="ms")
