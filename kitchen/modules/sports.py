from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.module import hm
from kitchen.modules.news import draw_list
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
    """Your teams: their games when they matter, and their news (ESPN).

    `teams` is in order of importance: when there isn't room for everything, the
    first teams win. A game shows only while it matters: live, starting soon, or
    just finished (last night's result at breakfast).
    """

    ttl = 300
    icon = "sportscourt"

    class Options(Module.Options):
        teams: list[str] = []            # most important first: "ncaaf:194", "nfl:CLE" (ESPN abbreviation or id)
        days_back: int = 3
        days_ahead: int = 7
        soon_hours: int = 12             # an upcoming game shows from this long before (or all day on game day)
        final_hours: int = 15            # a final score stays this long after the start (the morning after)
        news: bool = True                # the teams' headlines, for the `headlines` variant
        news_days: int = 2
        title: str = "Games"
        rows: int = 2                    # the home tile: the game that matters now, then the next one

    async def fetch(self, ctx):
        now = datetime.now(timezone.utc)
        lo, hi = now - timedelta(days=self.options.days_back), now + timedelta(days=self.options.days_ahead)
        games: dict[str, dict] = {}
        prio: dict[tuple[str, str], int] = {}   # (league, team id) -> rank in `teams`

        async def get(path: str, **params) -> dict:
            try:
                return await fetch.get_json(ctx.http, f"{BASE}{path}", params=params)
            except Exception:  # noqa: BLE001 - one team's hiccup shouldn't sink the rest
                return {}

        async def team(rank: int, spec: str) -> list[dict]:
            league, abbr = spec.split(":", 1)
            path = LEAGUES[league][0]
            types = ["2", "3"] if league in ("ncaaf", "nfl", "ncaam", "nba", "nhl", "mlb") else [""]
            scheds = await asyncio.gather(*(get(f"{path}/teams/{abbr.lower()}/schedule",
                                                **({"seasontype": t} if t else {})) for t in types))
            info = next((d["team"] for d in scheds if d.get("team", {}).get("id")), None)
            if info is None:
                return []
            tid = str(info["id"])
            prio.setdefault((league, tid), rank)
            for d in scheds:
                for e in d.get("events", []):
                    if lo <= datetime.fromisoformat(e["date"]) <= hi:
                        g = _game(e, league)
                        games[g["id"]] = g
            if not self.options.news:
                return []
            label = info.get("name") or info.get("displayName") or abbr
            if league.startswith("ncaa"):  # "Ohio State Football": the school, and which team
                label = f"{info.get('location') or label} {'Football' if league == 'ncaaf' else 'Basketball'}"
            d = await get(f"{path}/news", team=tid, limit=12)
            return [{"title": a.get("headline", ""), "source": label, "rank": rank,
                     "ts": int(datetime.fromisoformat(a["published"]).timestamp()) if a.get("published") else None}
                    for a in d.get("articles", [])
                    if a.get("type") != "Media" and about(a, tid)]

        def about(a: dict, tid: str) -> bool:
            """A story about this team (or its game), not a league-wide roundup that mentions it."""
            teams = {str(c.get("teamId")) for c in a.get("categories", []) if c.get("type") == "team"}
            return tid in teams and len(teams) <= 2

        async def scoreboard(league: str) -> list[dict]:
            d = await get(f"{LEAGUES[league][0]}/scoreboard")
            return [_game(e, league) for e in d.get("events", [])]

        leagues = sorted({t.split(":", 1)[0] for t in self.options.teams})
        news, boards = await asyncio.gather(  # everything at once
            asyncio.gather(*(team(i, t) for i, t in enumerate(self.options.teams))),
            asyncio.gather(*(scoreboard(lg) for lg in leagues)))
        for g in (g for board in boards for g in board):  # scoreboards are fresher than team schedules
            if g["id"] in games:
                games[g["id"]] = g
        if not prio:
            raise RuntimeError("ESPN returned none of the teams")
        for g in games.values():  # a game ranks as its more important team
            g["rank"] = min(prio.get((g["league"], g[s].get("id")), 99) for s in ("home", "away"))
        return {"games": sorted(games.values(), key=lambda g: g["start"]), "headlines": self._news(news)}

    def _news(self, per_team: list[list[dict]]) -> list[dict]:
        """Recent stories, a round at a time: each team's newest in order of importance, then
        each one's second newest... so every team gets a say and the first teams lead."""
        cutoff = datetime.now(timezone.utc).timestamp() - self.options.news_days * 86400
        seen: set[str] = set()
        queues = []
        for stories in per_team:
            q = []
            for s in sorted(stories, key=lambda s: -(s["ts"] or 0)):
                if s["title"] and (s["ts"] or 0) >= cutoff and s["title"] not in seen:
                    seen.add(s["title"])
                    q.append(s)
            queues.append(q)
        out = []
        for r in range(max(map(len, queues), default=0)):
            out += [q[r] for q in queues if r < len(q)]
        return out[:24]

    def demo(self, ctx):
        now = datetime.now(timezone.utc)
        t = lambda name, abbr, tid, score=None, winner=False: {"id": tid, "abbr": abbr, "name": name,
                                                               "score": score, "winner": winner}
        g = lambda gid, league, rank, hours, state, detail, away, home: {
            "id": gid, "league": league, "rank": rank, "start": (now + timedelta(hours=hours)).isoformat(),
            "state": state, "completed": state == "post", "detail": detail, "name": "", "tv": "", "note": "",
            "away": away, "home": home}
        ts = lambda h: int((now - timedelta(hours=h)).timestamp())
        return {
            "games": [
                g("1", "ncaaf", 0, 26, "pre", "", t("Michigan", "MICH", "130"), t("Ohio State", "OSU", "194")),
                g("2", "nba", 2, -1, "in", "5:51 - 4th", t("Heat", "MIA", "14", "101"), t("Cavaliers", "CLE", "5", "106")),
                g("3", "nfl", 1, -14, "post", "Final", t("Browns", "CLE", "5", "24", True), t("Bears", "CHI", "3", "20")),
            ],
            "headlines": [
                {"title": "Buckeyes open as favorites in the playoff quarterfinal", "source": "Ohio State Football",
                 "ts": ts(2), "rank": 0},
                {"title": "Browns' rookie quarterback earns a second straight start", "source": "Browns",
                 "ts": ts(5), "rank": 1},
                {"title": "Cavaliers look to end their three-game skid at home", "source": "Cavaliers",
                 "ts": ts(3), "rank": 2},
                {"title": "Bears sign veteran safety to the practice squad", "source": "Bears", "ts": ts(8),
                 "rank": 4},
            ]}

    # ------------------------------------------------------------------ which games
    ROW_H = 32
    GROUP_H = 24

    @staticmethod
    def _start(g: dict, tz) -> datetime:
        return datetime.fromisoformat(g["start"]).astimezone(tz)

    def _relevant(self, g: dict, now: datetime) -> bool:
        """Live; starting soon or later today; or finished within `final_hours` of the start."""
        start = self._start(g, now.tzinfo)
        if g["state"] == "in":
            return True
        if g["state"] == "pre":
            return start.date() == now.date() or start - now <= timedelta(hours=self.options.soon_hours)
        return timedelta(0) <= now - start <= timedelta(hours=self.options.final_hours)

    def _games(self, data, ctx, *, week: bool = False) -> list[dict]:
        """Games worth showing, most important first (see `teams`), live before upcoming before final.
        week: also the coming week's schedule, after anything that matters right now."""
        horizon = ctx.now + timedelta(days=7)
        out = [g for g in data.get("games") or []
               if self._relevant(g, ctx.now) or (week and g["state"] == "pre" and self._start(g, ctx.tz) < horizon)]
        order = {"in": 0, "pre": 1, "post": 2}
        return sorted(out, key=lambda g: (not self._relevant(g, ctx.now), g.get("rank", 99),
                                          order.get(g["state"], 3), g["start"]))

    def visible(self, data, ctx) -> bool:
        v = ctx.slot.get("variant", "teams")
        if v == "headlines":
            return bool(data.get("headlines"))
        return bool(self._games(data, ctx, week=v == "week"))

    def urgent(self, data, ctx) -> bool:
        return ctx.slot.get("variant", "teams") == "teams" and any(g["state"] == "in" for g in self._games(data, ctx))

    def measure(self, c: Canvas, width: int, data, ctx):
        if ctx.slot.get("variant", "teams") == "teams":
            n = len(self._home(data, ctx))
            return (HEADER_H + self.ROW_H - 6, HEADER_H + self.ROW_H * n - 6)
        return None

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        v = ctx.slot.get("variant", "teams")
        {"teams": self._teams, "week": self._week, "headlines": self._headlines}[v](c, box, data, ctx)

    # ------------------------------------------------------------------ drawing
    def _status(self, g: dict, ctx, *, day: bool = True) -> tuple[str, bool]:
        """(text, is_live) for the right-hand status column."""
        if g["state"] == "in":
            return g["detail"].replace(" - ", " "), True
        if g["state"] == "post":
            return ("Final" if "OT" not in g["detail"] else g["detail"].replace("/", " ")), False
        st = self._start(g, ctx.tz)
        return ("" if not day or st.date() == ctx.now.date() else st.strftime("%a ")) + hm(st), False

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

    def _home(self, data, ctx) -> list[dict]:
        """At most `rows` games for the home tile: the one that matters now (more only if
        several are live), then your most important team's next game today or tomorrow.
        The rest is on the week page."""
        now_games = self._games(data, ctx)
        live = [g for g in now_games if g["state"] == "in"]
        shown = live[: self.options.rows] if live else now_games[:1]
        if len(shown) < self.options.rows:
            end = datetime.combine(ctx.now.date() + timedelta(days=2), time.min, ctx.tz)
            nxt = [g for g in self._games(data, ctx, week=True)
                   if g["state"] == "pre" and g not in shown and self._start(g, ctx.tz) < end]
            shown += sorted(nxt, key=lambda g: (g["rank"], g["start"]))[: self.options.rows - len(shown)]
        return shown

    def _teams(self, c: Canvas, box: Box, data, ctx) -> None:
        games = self._home(data, ctx)
        shown = games[: max(1, (box.h - HEADER_H + 8) // self.ROW_H)]
        live = sum(g["state"] == "in" for g in shown)
        inner = self.header(c, box, self.options.title, f"{live} live" if live else None)
        y = inner.y - 6
        for g in shown:
            self._game_row(c, inner, y + 21, g, ctx)
            y += self.ROW_H

    def _week(self, c: Canvas, box: Box, data, ctx) -> None:
        """The days ahead: the most important games that fit, by day."""
        games = self._games(data, ctx, week=True)
        day = lambda g: max(self._start(g, ctx.tz).date(), ctx.now.date())
        # keep the most important games that fit, counting a label for each new day
        keep: list[dict] = []
        for g in games:
            trial = keep + [g]
            if len({day(x) for x in trial}) * self.GROUP_H + len(trial) * self.ROW_H > box.h - HEADER_H + 10:
                break
            keep = trial
        live = sum(g["state"] == "in" for g in keep)
        inner = self.header(c, box, ctx.slot.get("title", "Your Games"), f"{live} live" if live else None)
        y = inner.y - 6
        last = None
        for g in sorted(keep, key=lambda g: (day(g), g["start"])):
            d = day(g)
            if d != last:
                label = ("Today" if d == ctx.now.date() else "Tomorrow" if d == ctx.now.date() + timedelta(days=1)
                         else f"{d.strftime('%A')}, {d.strftime('%b')} {d.day}")
                c.text(inner.x, y + 17, label, "footnote_strong")
                y += self.GROUP_H
                last = d
            self._game_row(c, inner, y + 21, g, ctx, day=False)
            y += self.ROW_H

    def _game_row(self, c: Canvas, box: Box, bl: int, g: dict, ctx, *, day: bool = True) -> None:
        text, live = self._status(g, ctx, day=day)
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

    def _headlines(self, c: Canvas, box: Box, data, ctx) -> None:
        """Your teams' news, the most important teams first."""
        inner = self.header(c, box, ctx.slot.get("title", "Your Teams"))
        draw_list(c, Box(inner.x, inner.y - 6, inner.w, inner.h + 6), data.get("headlines") or [], ctx)
