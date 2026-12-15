from __future__ import annotations

import asyncio
import os
from datetime import datetime

from pydantic import field_validator

from kitchen import Box, Canvas, Module, SetupNeeded, fetch, register
from kitchen.module import miles
from kitchen.render.theme import HEADER_H

STOPS_URL = "https://data.cityofchicago.org/resource/8pix-ypme.json?$limit=1000"
ARRIVALS_URL = "https://lapi.transitchicago.com/api/1.0/ttarrivals.aspx"
LINES = {  # Train Tracker route code -> (badge, name, dataset column)
    "Red": ("RED", "Red", "red"), "Blue": ("BLUE", "Blue", "blue"), "Brn": ("BRN", "Brown", "brn"),
    "G": ("GRN", "Green", "g"), "Org": ("ORG", "Orange", "o"), "P": ("PRP", "Purple", "p"),
    "Pink": ("PINK", "Pink", "pnk"), "Y": ("YEL", "Yellow", "y"),
}


@register("cta_trains")
class CTATrains(Module):
    """Live CTA 'L' arrivals for the stations near home; the device refreshes them every minute.

    Hidden when no trains are predicted (e.g. overnight).
    """

    ttl = 60
    icon = "tram"
    private = True
    max_stale = 1800

    class Options(Module.Options):
        api_key: str = ""                      # CTA Train Tracker key (secret: CTA_TRAIN_KEY)
        stations: list[str] = []               # map ids ("40380") or names; empty = nearest to home
        nearest: int = 2                       # how many stations when picking automatically
        walk_minutes: int | dict[str, int] = 0 # hide trains you can't make (per station name or id)
        lines: list[str] = []                  # e.g. ["Brn", "Red"]; empty = all
        title: str = "Trains"
        max_rows: int = 3
        poll_seconds: int = 60                 # device-side refresh

        @field_validator("stations", mode="before")
        @classmethod
        def _split(cls, v):  # from a secret: "40380,41320"
            return [s.strip() for s in v.split(",") if s.strip()] if isinstance(v, str) else v

    async def _stations(self, ctx) -> list[dict]:
        memo, today = ctx.memo, ctx.now.date().toordinal()
        if not memo.get("stops") or today - memo.get("stops_day", 0) >= 7:  # stations rarely move
            keep = ("map_id", "station_name", "station_descriptive_name", "location")
            stops = [{k: r.get(k) for k in keep} for r in await fetch.get_json(ctx.http, STOPS_URL)]
            memo.update(stops=stops, stops_day=today)
        rows = memo["stops"]
        by_map: dict[str, dict] = {}
        for r in rows:
            m = by_map.setdefault(r["map_id"], {"map_id": r["map_id"], "name": r["station_name"],
                                                "lat": float(r["location"]["latitude"]),
                                                "lon": float(r["location"]["longitude"])})
            m["desc"] = r["station_descriptive_name"]
        loc = ctx.location
        for m in by_map.values():
            m["dist"] = miles((loc.latitude, loc.longitude), (m["lat"], m["lon"]))
        wanted = [s.strip() for s in self.options.stations if s.strip()]
        if wanted:
            out = []
            for w in wanted:
                if w in by_map:
                    out.append(by_map[w])
                    continue
                cands = [m for m in by_map.values() if w.lower() in (m["name"].lower(), m["desc"].lower())]
                if not cands:
                    raise ValueError(f"no CTA station named {w!r}")
                out.append(min(cands, key=lambda m: m["dist"]))
            return out
        return sorted(by_map.values(), key=lambda m: m["dist"])[: self.options.nearest]

    def _walk(self, st: dict) -> int:
        w = self.options.walk_minutes
        if isinstance(w, int):
            return w
        return int(w.get(st["map_id"], w.get(st["name"], 0)))

    async def fetch(self, ctx):
        key = self.options.api_key.strip()
        if not key:
            if os.environ.get("KITCHEN_DEMO"):
                return self.demo(ctx)
            raise SetupNeeded("Add your CTA Train Tracker key as the CTA_TRAIN_KEY secret.")
        stations = await self._stations(ctx)
        for k, st in enumerate(stations):
            st["order"] = k  # as listed (or nearest first)
        rows: dict[tuple, dict] = {}
        replies = await asyncio.gather(*(fetch.get_json(ctx.http, ARRIVALS_URL, params={
            "key": key, "mapid": st["map_id"], "max": 40, "outputType": "JSON"}) for st in stations))
        for st, data in zip(stations, replies):
            tt = data.get("ctatt", {})
            if tt.get("errCd") not in ("0", 0, None):
                raise RuntimeError(f"CTA error {tt.get('errCd')}: {tt.get('errNm')}")
            for e in tt.get("eta") or []:
                if self.options.lines and e["rt"] not in self.options.lines:
                    continue
                t = datetime.fromisoformat(e["arrT"]).replace(tzinfo=ctx.tz)
                r = rows.setdefault((st["map_id"], e["stpId"], e["rt"]), {
                    "map": st["map_id"], "stp": e["stpId"], "rt": e["rt"], "station": st["name"],
                    "dest": e["destNm"], "dist": st["order"], "walk": self._walk(st), "times": [], "sched": []})
                r["times"].append(int(t.timestamp()))
                if e.get("isSch") == "1":
                    r["sched"].append(int(t.timestamp()))
        out = sorted(rows.values(), key=lambda r: (r["dist"], r["rt"], min(r["times"])))
        return {"rows": out, "stations": [{"map": s["map_id"], "name": s["name"], "dist": s["dist"],
                                            "walk": self._walk(s)} for s in stations]}

    def demo(self, ctx):
        t0 = int(ctx.now.timestamp())
        mk = lambda rt, dest, mins, stp, station="Clark/Lake", m="40380": {
            "map": m, "stp": stp, "rt": rt, "station": station, "dest": dest, "dist": 0.3, "walk": 0,
            "times": [t0 + 60 * x + 20 for x in mins], "sched": []}
        return {"rows": [mk("Brn", "Kimball", [3, 11, 19], "30074"), mk("Brn", "Loop", [6, 14, 22], "30075"),
                         mk("Blue", "O'Hare", [2, 9, 17], "30375"), mk("Blue", "Forest Park", [5, 13], "30374")],
                "stations": [{"map": "40380", "name": "Clark/Lake", "dist": 0.3, "walk": 0}]}

    # ------------------------------------------------------------------ render
    ROW_H = 31

    def visible(self, data, ctx) -> bool:
        return bool(data["rows"])

    def measure(self, c: Canvas, width: int, data, ctx):
        n = min(len(data["rows"]), self.options.max_rows)
        return (HEADER_H + self.ROW_H * min(n, 2) - 6, HEADER_H + self.ROW_H * n - 6)

    @staticmethod
    def _pick(rows: list[dict], n: int) -> list[dict]:
        """n rows: every station and line gets its soonest train before any gets a second."""
        groups: dict[tuple, list[dict]] = {}
        for r in rows:
            groups.setdefault((r["map"], r["rt"]), []).append(r)
        for g in groups.values():
            g.sort(key=lambda r: min(r["times"]))
        out = []
        for k in range(max(map(len, groups.values()), default=0)):
            out += [g[k] for g in groups.values() if k < len(g)]
        return out[:n]

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        rows, stations = data["rows"], data["stations"]
        single = len({r["station"] for r in rows}) <= 1
        right = None
        if stations and single:
            s = stations[0]
            right = s["name"] + (f" · {s['walk']} min walk" if s.get("walk") else "")
        inner = self.header(c, box, self.options.title, right)
        if self.options.api_key:
            ctx.live.provider("cta", {"key": self.options.api_key, "mapids": sorted({r["map"] for r in rows}),
                                      "poll": self.options.poll_seconds})
        n = max(1, min(len(rows), self.options.max_rows, (inner.h + 8) // self.ROW_H))
        badge_w = c.measure("Purple", "caption") + 18
        cd_w = 132
        y = inner.y - 6
        for r in self._pick(rows, n):
            bl = y + 21
            _, name, _ = LINES.get(r["rt"], (r["rt"], r["rt"], ""))
            c.badge(inner.x, bl - 1, name, "caption", min_w=badge_w)
            dx = inner.x + badge_w + 10
            w = c.text(dx, bl, r["dest"], "callout_strong", max_width=inner.r - cd_w - dx - 4)
            if not single:
                c.text(dx + w + 7, bl, r["station"], "footnote", max_width=max(0, inner.r - cd_w - dx - w - 11))
            ctx.live.countdown(Box(inner.r - cd_w, y + 2, cd_w, self.ROW_H - 4), bl + 1, r["times"],
                               style="value", rest_style="subhead_strong", unit_style="footnote",
                               source={"p": "cta", "m": r["map"], "s": r["stp"], "r": r["rt"]},
                               min=r.get("walk", 0), align="right", sep=", ")
            y += self.ROW_H
