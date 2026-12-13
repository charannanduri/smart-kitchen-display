from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from kitchen import Box, Canvas, Module, fetch, register

BASE = "https://site.api.espn.com/apis/site/v2/sports/"
LEAGUES = {
    "nfl": ("football/nfl", "NFL"), "nba": ("basketball/nba", "NBA"), "mlb": ("baseball/mlb", "MLB"),
    "nhl": ("hockey/nhl", "NHL"), "wnba": ("basketball/wnba", "WNBA"), "mls": ("soccer/usa.1", "MLS"),
    "ncaaf": ("football/college-football", "CFB"), "ncaam": ("basketball/mens-college-basketball", "CBB"),
    "ncaaw": ("basketball/womens-college-basketball", "WCBB"), "epl": ("soccer/eng.1", "EPL"),
}


def _score(s):
    if isinstance(s, dict):
        return s.get("displayValue")
    return s


def _game(e: dict, league: str) -> dict:
    c = e["competitions"][0]
    st = c["status"]["type"]
    teams = {}
    for t in c["competitors"]:
        tm = t["team"]
        teams[t.get("homeAway", "home")] = {
            "id": str(tm.get("id")), "abbr": tm.get("abbreviation", ""),
            "name": tm.get("shortDisplayName") or tm.get("displayName", ""),
            "score": _score(t.get("score")), "winner": bool(t.get("winner")),
        }
    tv = ""
    for b in c.get("broadcasts") or []:
        tv = (b.get("media") or {}).get("shortName") or ", ".join(b.get("names") or [])
        if tv:
            break
    return {"id": str(e["id"]), "league": league, "start": e["date"], "state": st.get("state", "pre"),
            "completed": bool(st.get("completed")), "detail": st.get("shortDetail", ""),
            "name": st.get("name", ""), "home": teams.get("home", {}), "away": teams.get("away", {}), "tv": tv,
            "note": (c.get("notes") or [{}])[0].get("headline", "") if c.get("notes") else ""}


@register("sports")
class Sports(Module):
    """Your teams' scores and schedules, league scoreboards and headlines (ESPN)."""

    ttl = 300

    class Options(Module.Options):
        teams: list[str] = []            # "nfl:CHI", "nba:CLE", "ncaaf:194" (ESPN abbreviation or id)
        leagues: list[str] = ["nfl", "nba"]  # league-wide scoreboards + headlines
        days_back: int = 3
        days_ahead: int = 7
        title: str = "Scores"

    async def fetch(self, ctx):
        now = datetime.now(timezone.utc)
        lo, hi = now - timedelta(days=self.options.days_back), now + timedelta(days=self.options.days_ahead)
        mine: dict[str, dict] = {}
        my_ids: set[tuple[str, str]] = set()

        async def team_sched(spec: str):
            league, team = spec.split(":", 1)
            path = LEAGUES[league][0]
            types = ["2", "3"] if league in ("ncaaf", "nfl", "ncaam", "nba", "nhl", "mlb") else [""]
            for stype in types:
                q = {"seasontype": stype} if stype else {}
                try:
                    d = await fetch.get_json(ctx.http, f"{BASE}{path}/teams/{team.lower()}/schedule", params=q)
                except Exception:  # noqa: BLE001
                    continue
                tid = str(d.get("team", {}).get("id", team))
                my_ids.add((league, tid))
                for e in d.get("events", []):
                    when = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
                    if lo <= when <= hi:
                        g = _game(e, league)
                        mine[g["id"]] = g

        async def scoreboard(league: str):
            d = await fetch.get_json(ctx.http, f"{BASE}{LEAGUES[league][0]}/scoreboard")
            return league, [_game(e, league) for e in d.get("events", [])]

        async def news(league: str):
            d = await fetch.get_json(ctx.http, f"{BASE}{LEAGUES[league][0]}/news", params={"limit": 8})
            return [{"league": LEAGUES[league][1], "headline": a.get("headline", ""),
                     "published": a.get("published", "")} for a in d.get("articles", [])]

        await asyncio.gather(*(team_sched(t) for t in self.options.teams))
        team_leagues = {t.split(":", 1)[0] for t in self.options.teams}
        boards = dict(await asyncio.gather(*(scoreboard(lg) for lg in sorted(team_leagues | set(self.options.leagues)))))
        # live scoreboards are fresher than team schedules
        for lg, games in boards.items():
            for g in games:
                if g["id"] in mine:
                    mine[g["id"]] = g
        heads = []
        for chunk in await asyncio.gather(*(news(lg) for lg in self.options.leagues), return_exceptions=True):
            if isinstance(chunk, list):
                heads += chunk
        heads.sort(key=lambda a: a["published"], reverse=True)
        for g in mine.values():
            g["mine"] = [side for side in ("home", "away") if (g["league"], g[side].get("id")) in my_ids]
        return {"mine": list(mine.values()),
                "boards": {lg: boards.get(lg, []) for lg in self.options.leagues},
                "headlines": heads[:16]}

    # ------------------------------------------------------------------ render
    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        v = ctx.slot.get("variant", "teams")
        {"teams": self._teams, "scores": self._scores, "headlines": self._headlines}[v](c, box, data, ctx)

    def _rank(self, g: dict, now: datetime) -> tuple:
        start = datetime.fromisoformat(g["start"].replace("Z", "+00:00"))
        age = (now - start).total_seconds() / 3600
        if g["state"] == "in":
            return (0, start)
        if g["state"] == "pre" and start.astimezone(now.tzinfo).date() == now.date():
            return (1, start)
        if g["state"] == "post" and age < 40:
            return (2, -start.timestamp())
        if g["state"] == "pre":
            return (3, start)
        return (4, -start.timestamp())

    def _teams(self, c: Canvas, box: Box, data, ctx) -> None:
        games = sorted(data["mine"], key=lambda g: self._rank(g, ctx.now))
        inner = self.header(c, box, self.options.title)
        if not games:
            c.text(inner.x, inner.y + 20, "No games for your teams this week.", "italic")
            return
        row_h = 24
        n = max(1, (inner.h + 6) // row_h)
        y = inner.y + 15
        for g in games[:n]:
            self._row(c, inner, y, g, ctx.now)
            y += row_h

    def _row(self, c: Canvas, box: Box, y: int, g: dict, now: datetime) -> None:
        start = datetime.fromisoformat(g["start"].replace("Z", "+00:00")).astimezone(now.tzinfo)
        status_w = 62
        if g["state"] == "in":
            c.badge(box.x, y, "Live", "badge", pad_x=6)
            right = g["detail"]
        elif g["state"] == "post":
            c.text(box.x, y, "Final" if "OT" not in g["detail"] else g["detail"].replace("/", " / "), "label")
            right = "Today" if start.date() == now.date() else \
                "Yesterday" if start.date() == now.date() - timedelta(days=1) else start.strftime("%a")
        else:
            day = "Today" if start.date() == now.date() else \
                "Tmrw" if start.date() == now.date() + timedelta(days=1) else start.strftime("%a")
            c.text(box.x, y, day, "label")
            t = f"{start.hour % 12 or 12}:{start.minute:02d}{'a' if start.hour < 12 else 'p'}"
            right = t + (f" · {g['tv']}" if g.get("tv") else "")
        rw = c.measure(right, "small")
        c.text(box.r, y, right, "small", anchor="rs")
        x = box.x + status_w
        limit = box.r - rw - 12
        a, h = g["away"], g["home"]
        live_or_done = g["state"] in ("in", "post")

        def bold(t, other):
            if g["state"] == "post":
                return t.get("winner")
            if g["state"] == "in":
                try:
                    return int(t.get("score") or 0) > int(other.get("score") or 0)
                except ValueError:
                    return False
            return False

        for i, (t, other) in enumerate(((a, h), (h, a))):
            st = "body_strong" if bold(t, other) else "body"
            name = t.get("name", "")
            avail = (limit - x) - (28 if live_or_done else 0) - (24 if i == 0 else 0)
            x += c.text(x, y, name, st, max_width=max(20, avail if i else avail // 2))
            if live_or_done and t.get("score") is not None:
                x += 6 + c.text(x + 6, y, str(t["score"]), "num_strong" if bold(t, other) else "num")
            if i == 0:
                x += 8 + c.text(x + 8, y, "@", "small") + 8

    def _scores(self, c: Canvas, box: Box, data, ctx) -> None:
        """League scoreboards in aligned columns: AWY 21  HOM 17   Final."""
        boards = [(lg, g) for lg, g in data["boards"].items()]
        if not boards:
            return
        row_h, head_h = 19, 24
        budget = box.h - len(boards) * (head_h + 8)
        rows_each = max(2, budget // row_h // len(boards))
        y = box.y
        order = {"in": 0, "pre": 1, "post": 2}
        for lg, games in boards:
            if y > box.b - head_h - row_h:
                break
            games = sorted(games, key=lambda g: (order.get(g["state"], 3), g["start"]))
            live = sum(g["state"] == "in" for g in games)
            inner = self.header(c, Box(box.x, y, box.w, box.b - y), f"{LEAGUES[lg][1]} today",
                                f"{live} live" if live else None)
            if not games:
                c.text(inner.x, inner.y + 14, "No games today", "italic_sm")
                y = inner.y + 30
                continue
            shown = games[:rows_each] if len(games) > rows_each else games
            if len(games) > rows_each:
                shown = games[: rows_each - 1]
            cy = inner.y + 12
            for g in shown:
                a, h = g["away"], g["home"]
                x0 = inner.x
                if g["state"] == "pre":
                    st = datetime.fromisoformat(g["start"].replace("Z", "+00:00")).astimezone(ctx.tz)
                    status = f"{st.hour % 12 or 12}:{st.minute:02d}{'a' if st.hour < 12 else 'p'}"
                    c.text(x0, cy, f"{a['abbr']}  @  {h['abbr']}", "small")
                else:
                    status = "Final" if g["state"] == "post" else g["detail"].replace(" - ", " ")
                    for i, t in enumerate((a, h)):
                        win = t.get("winner") if g["state"] == "post" else False
                        stl = "small_strong" if win else "small"
                        cx = x0 + i * 80
                        c.text(cx, cy, t["abbr"], stl)
                        c.text(cx + 62, cy, str(t.get("score") or "0"), stl, anchor="rs")
                c.text(inner.r, cy, status, "small", anchor="rs", max_width=inner.r - x0 - 170)
                cy += row_h
            if len(shown) < len(games):
                c.text(inner.x, cy, f"+ {len(games) - len(shown)} more", "italic_sm")
                cy += row_h
            y = cy + 4
            if y < box.b - 30:
                c.dotted_hline(box.x, box.r, y - 8, 2)

    def _headlines(self, c: Canvas, box: Box, data, ctx) -> None:
        inner = self.header(c, box, "Sports headlines")
        y = inner.y + 4
        for h in data["headlines"]:
            lines = c.wrap(h["headline"], "small_strong", inner.w - 44, max_lines=2)
            need = 18 * len(lines) + 8
            if y + need > inner.b + 4:
                break
            c.text(inner.x, y + 14, h["league"], "label")
            for i, ln in enumerate(lines):
                c.text(inner.x + 44, y + 14 + i * 18, ln, "small_strong")
            y += need
