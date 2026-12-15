from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.module import hm
from kitchen.render.theme import HEADER_H

BASE = "https://site.api.espn.com/apis/site/v2/sports/"
LEAGUES = {
    "nfl": ("football/nfl", "NFL"), "nba": ("basketball/nba", "NBA"), "mlb": ("baseball/mlb", "MLB"),
    "nhl": ("hockey/nhl", "NHL"), "wnba": ("basketball/wnba", "WNBA"), "mls": ("soccer/usa.1", "MLS"),
    "ncaaf": ("football/college-football", "CFB"), "ncaam": ("basketball/mens-college-basketball", "CBB"),
    "ncaaw": ("basketball/womens-college-basketball", "WCBB"), "epl": ("soccer/eng.1", "EPL"),
}


def _num(s) -> int:
    try:
        return int(float(s or 0))
    except (TypeError, ValueError):
        return 0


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
    """Your teams' games, today's league scoreboards and sports headlines (ESPN).

    Shows up only when there's something to see: a game of yours that is live, on
    today, or just finished; a league scoreboard only on days that league plays.
    """

    ttl = 300
    icon = "sportscourt"

    class Options(Module.Options):
        teams: list[str] = []            # "nfl:CHI", "nba:CLE", "ncaaf:194" (ESPN abbreviation or id)
        leagues: list[str] = ["nfl", "nba"]  # league-wide scoreboards + headlines
        days_back: int = 3
        days_ahead: int = 7
        final_hours: int = 15            # keep a final score up this long after the start (morning after)
        title: str = "Games"

    async def fetch(self, ctx):
        now = datetime.now(timezone.utc)
        lo, hi = now - timedelta(days=self.options.days_back), now + timedelta(days=self.options.days_ahead)
        mine: dict[str, dict] = {}
        my_ids: set[tuple[str, str]] = set()

        async def schedule(path: str, team: str, stype: str) -> dict:
            try:
                return await fetch.get_json(ctx.http, f"{BASE}{path}/teams/{team.lower()}/schedule",
                                            params={"seasontype": stype} if stype else {})
            except Exception:  # noqa: BLE001
                return {}

        async def team_sched(spec: str):
            league, team = spec.split(":", 1)
            path = LEAGUES[league][0]
            types = ["2", "3"] if league in ("ncaaf", "nfl", "ncaam", "nba", "nhl", "mlb") else [""]
            for d in await asyncio.gather(*(schedule(path, team, t) for t in types)):
                if not d:
                    continue
                tid = str(d.get("team", {}).get("id", team))
                my_ids.add((league, tid))
                for e in d.get("events", []):
                    when = datetime.fromisoformat(e["date"])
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

        team_leagues = {t.split(":", 1)[0] for t in self.options.teams}
        _, boards, news_lists = await asyncio.gather(  # everything at once
            asyncio.gather(*(team_sched(t) for t in self.options.teams)),
            asyncio.gather(*(scoreboard(lg) for lg in sorted(team_leagues | set(self.options.leagues)))),
            asyncio.gather(*(news(lg) for lg in self.options.leagues), return_exceptions=True))
        boards = dict(boards)
        # live scoreboards are fresher than team schedules
        for lg, games in boards.items():
            for g in games:
                if g["id"] in mine:
                    mine[g["id"]] = g
        heads = [h for chunk in news_lists if isinstance(chunk, list) for h in chunk]
        heads.sort(key=lambda a: a["published"], reverse=True)
        for g in mine.values():
            g["mine"] = [side for side in ("home", "away") if (g["league"], g[side].get("id")) in my_ids]
        return {"mine": list(mine.values()),
                "boards": {lg: boards.get(lg, []) for lg in self.options.leagues},
                "headlines": heads[:16]}

    # ------------------------------------------------------------------ render
    ROW_H = 32

    @staticmethod
    def _start(g: dict, tz) -> datetime:
        return datetime.fromisoformat(g["start"]).astimezone(tz)

    def _relevant(self, g: dict, now: datetime) -> bool:
        """Live, on today, or finished within the last `final_hours` (last night's result at breakfast)."""
        start = self._start(g, now.tzinfo)
        if g["state"] == "in":
            return True
        if g["state"] == "pre":
            return start.date() == now.date()
        return (now - start).total_seconds() <= self.options.final_hours * 3600

    def _my_games(self, data, ctx) -> list[dict]:
        order = {"in": 0, "pre": 1, "post": 2}
        games = [g for g in data["mine"] if self._relevant(g, ctx.now)]
        return sorted(games, key=lambda g: (order.get(g["state"], 3), g["start"]))

    def _boards(self, data, ctx) -> list[tuple[str, list[dict]]]:
        order = {"in": 0, "pre": 1, "post": 2}
        out = []
        for lg, games in data["boards"].items():
            today = [g for g in games if self._start(g, ctx.tz).date() == ctx.now.date() or g["state"] == "in"]
            if today:
                out.append((lg, sorted(today, key=lambda g: (order.get(g["state"], 3), g["start"]))))
        return out

    def visible(self, data, ctx) -> bool:
        v = ctx.slot.get("variant", "teams")
        if v == "teams":
            return bool(self._my_games(data, ctx))
        if v == "scores":
            return bool(self._boards(data, ctx))
        return bool(data["headlines"])

    def measure(self, c: Canvas, width: int, data, ctx):
        v = ctx.slot.get("variant", "teams")
        if v == "teams":
            n = len(self._my_games(data, ctx))
            return (HEADER_H + self.ROW_H - 6, HEADER_H + self.ROW_H * min(n, 4) - 6)
        return None

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        v = ctx.slot.get("variant", "teams")
        {"teams": self._teams, "scores": self._scores, "headlines": self._headlines}[v](c, box, data, ctx)

    def _status(self, g: dict, ctx) -> tuple[str, bool]:
        """(text, is_live) for the right-hand status column."""
        if g["state"] == "in":
            return g["detail"].replace(" - ", " "), True
        if g["state"] == "post":
            return ("Final" if "OT" not in g["detail"] else g["detail"].replace("/", " ")), False
        st = self._start(g, ctx.tz)
        day = "" if st.date() == ctx.now.date() else st.strftime("%a ")
        return day + hm(st), False

    # The widest game clock a league shows, so a live one has room as it changes.
    CLOCK_SAMPLE = {"ncaam": "12:34 2nd Half", "ncaaw": "End of 4th", "mlb": "Bot 9th", "mls": "90'+4'",
                    "epl": "90'+4'"}

    @staticmethod
    def _feed(g: dict, ctx) -> bool:
        """Have the device keep this game's score and clock current (live API, worker/)."""
        if g["state"] != "in" or not (g["home"].get("id") and g["away"].get("id")):
            return False
        ctx.live.feed({"games": [{"id": g["id"], "lg": LEAGUES[g["league"]][0], "h": g["home"]["id"],
                                  "a": g["away"]["id"]}]})
        return True

    def _teams(self, c: Canvas, box: Box, data, ctx) -> None:
        games = self._my_games(data, ctx)
        live = sum(g["state"] == "in" for g in games)
        inner = self.header(c, box, self.options.title, f"{live} live" if live else None)
        n = max(1, min(len(games), (inner.h + 8) // self.ROW_H))
        y = inner.y - 6
        for g in games[:n]:
            self._game_row(c, inner, y + 21, g, ctx)
            y += self.ROW_H

    def _game_row(self, c: Canvas, box: Box, bl: int, g: dict, ctx) -> None:
        text, live = self._status(g, ctx)
        feed = live and self._feed(g, ctx)
        if feed:  # the device draws the clock: a black capsule while live, "Final" when it's over
            sample = self.CLOCK_SAMPLE.get(g["league"], "End of 4th")
            cap = c.cap_height("caption")
            sw = max(c.measure(t, "caption") for t in (text, sample)) + 16 + 4
            ctx.live.text(Box(box.r - sw, bl - 1 - cap - 4, sw, cap + 9), bl - 1, "caption", "{$}",
                          source=f"g:{g['id']}:status", value=text, alt_style="subhead", pill=8, alt_dy=1,
                          align="right")
        elif live:
            sb = c.badge(box.r, bl - 1, text, "caption", anchor="r", pad_x=8)
            sw = sb.w
        else:
            sw = c.text(box.r, bl, text, "subhead", anchor="rs")
        x0 = box.x
        lw = c.text(x0, bl, LEAGUES[g["league"]][1], "footnote_strong")
        x0 += max(lw, 34) + 10
        avail = box.r - sw - 12 - x0
        a, h = g["away"], g["home"]
        scored = g["state"] in ("in", "post")

        def lead(t, other) -> bool:
            if g["state"] == "post":
                return bool(t.get("winner"))
            if g["state"] == "in":
                try:
                    return int(t.get("score") or 0) > int(other.get("score") or 0)
                except ValueError:
                    return False
            return False

        def score_w(t) -> int:
            if feed:  # room for the score as it grows until the next build (digits are tabular)
                return c.measure("8" * len(str(_num(t.get("score")) + 40)), "value_sm") + 2
            return c.measure(str(t.get("score") or "0"), "value_sm")

        def width(key: str) -> int:
            w = c.measure(" @ ", "footnote") + 8
            for t in (a, h):
                w += c.measure(t.get(key) or t.get("abbr", ""), "callout_strong")
                if scored:
                    w += 7 + score_w(t)
            return w

        key = "name" if width("name") <= avail else "abbr"
        x = x0
        for i, (side, t, other) in enumerate((("away", a, h), ("home", h, a))):
            # live: the lead can change between builds, so only the device's scores show it
            strong = (lead(t, other) or not scored) and not feed
            x += c.text(x, bl, t.get(key) or t.get("abbr", ""), "callout_strong" if strong else "callout")
            if feed:
                sw_ = score_w(t)
                cap = c.cap_height("value_sm")
                ctx.live.text(Box(x + 7, bl - cap - 3, sw_, cap + 6), bl, "value_sm", "{$}",
                              source=f"g:{g['id']}:{side}", value=str(t.get("score") or "0"),
                              strong=lead(t, other), alt_style="num", chars="0123456789")
                x += 7 + sw_
            elif scored:
                x += 7 + c.text(x + 7, bl, str(t.get("score") or "0"), "value_sm" if strong else "num")
            if i == 0:
                x += 4 + c.text(x + 4, bl, "@", "footnote") + 4

    def _scores(self, c: Canvas, box: Box, data, ctx) -> None:
        """Today's games league by league, in aligned columns."""
        boards = self._boards(data, ctx)
        live = sum(g["state"] == "in" for _, games in boards for g in games)
        inner = self.header(c, box, ctx.slot.get("title", "Today" if box.w < 260 else "Today's Games"),
                            f"{live} live" if live else None)
        row_h, head_h = 21, 22
        budget = inner.h - len(boards) * head_h
        rows_each = max(1, budget // row_h // max(1, len(boards)))
        y = inner.y - 4
        for lg, games in boards:
            if y + head_h + row_h > inner.b + 6:
                break
            c.text(inner.x, y + 14, LEAGUES[lg][1], "footnote_strong")
            y += head_h
            shown = games if len(games) <= rows_each else games[: rows_each - 1]
            for g in shown:
                bl = y + 13
                a, h = g["away"], g["home"]
                text, is_live = self._status(g, ctx)
                feed = is_live and self._feed(g, ctx)
                if g["state"] == "pre":
                    c.text(inner.x, bl, f"{a['abbr']} @ {h['abbr']}", "subhead")
                else:
                    for i, (side, t) in enumerate((("away", a), ("home", h))):
                        win = bool(t.get("winner")) if g["state"] == "post" else False
                        cx = inner.x + i * 70
                        aw = c.text(cx, bl, t["abbr"], "subhead_strong" if win else "subhead")
                        if feed:
                            bx = max(cx + aw + 3, cx + 58 - c.measure("888", "num") - 1)
                            cap = c.cap_height("num")
                            ctx.live.text(Box(bx, bl - cap - 2, cx + 58 - bx, cap + 4), bl, "num", "{$}",
                                          source=f"g:{g['id']}:{side}", value=str(t.get("score") or "0"),
                                          align="right", chars="0123456789")
                        else:
                            c.text(cx + 58, bl, str(t.get("score") or "0"), "num_strong" if win else "num",
                                   anchor="rs")
                room = max(0, inner.r - inner.x - 136)
                st = "footnote_strong" if is_live else "footnote"
                if c.measure(text, st) > room and " " in text:
                    text = text.split()[-1]  # "13:34 3rd" -> "3rd"
                if feed:
                    cap = c.cap_height(st)
                    ctx.live.text(Box(inner.r - room, bl - cap - 3, room, cap + 7), bl, st, "{$}",
                                  source=f"g:{g['id']}:status", value=text, alt_style="footnote", align="right")
                else:
                    c.text(inner.r, bl, text, st, anchor="rs", max_width=room)
                y += row_h
            if len(shown) < len(games):
                c.text(inner.x, y + 13, f"{len(games) - len(shown)} more", "footnote")
                y += row_h
            y += 4

    def _headlines(self, c: Canvas, box: Box, data, ctx) -> None:
        inner = self.header(c, box, "Sports")
        y = inner.y - 4
        for h in data["headlines"]:
            lines = c.wrap(h["headline"], "subhead_strong", inner.w - 46, max_lines=2)
            need = 19 * len(lines) + 10
            if y + need > inner.b + 6:
                break
            c.text(inner.x, y + 15, h["league"], "footnote_strong")
            for i, ln in enumerate(lines):
                c.text(inner.x + 46, y + 15 + i * 19, ln, "subhead_strong")
            y += need
