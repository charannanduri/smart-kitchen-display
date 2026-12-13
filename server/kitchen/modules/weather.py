from __future__ import annotations

from datetime import datetime, timedelta

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.module import hm, hour_label
from kitchen.render import icons
from kitchen.render.components import CHIP_H, chip, chip_width
from kitchen.render.theme import style

WMO = {
    0: "Clear", 1: "Mostly Clear", 2: "Partly Cloudy", 3: "Cloudy", 45: "Fog", 48: "Freezing Fog",
    51: "Light Drizzle", 53: "Drizzle", 55: "Heavy Drizzle", 56: "Freezing Drizzle", 57: "Freezing Drizzle",
    61: "Light Rain", 63: "Rain", 65: "Heavy Rain", 66: "Freezing Rain", 67: "Freezing Rain",
    71: "Light Snow", 73: "Snow", 75: "Heavy Snow", 77: "Snow Grains", 80: "Showers", 81: "Rain Showers",
    82: "Heavy Showers", 85: "Snow Showers", 86: "Heavy Snow Showers", 95: "Thunderstorms",
    96: "Storms with Hail", 99: "Storms with Hail",
}


def _kind(code) -> str | None:
    """What's falling, in words, for the summary sentence."""
    code = int(code or 0)
    if code in (56, 57, 66, 67):
        return "freezing rain"
    if 51 <= code <= 55:
        return "drizzle"
    if 61 <= code <= 65 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code >= 95:
        return "storms"
    return None


def _t(v) -> str:
    return "–" if v is None else f"{round(v)}°"


@register("weather")
class Weather(Module):
    """Current conditions with a plain-language outlook, the week, and the next hours.

    Open-Meteo (no key needed), plus US National Weather Service alerts. Variants:
    now (no card), week, hourly.
    """

    ttl = 600
    icon = "sun"

    class Options(Module.Options):
        alerts: bool = True                      # US National Weather Service warnings
        air_quality: bool = True
        gust_mph: int = 25                       # show a wind chip from this gust speed
        aqi_from: int = 100                      # show an air-quality chip from this US AQI
        uv_from: int = 6                         # show a UV chip from this index (daytime)

    async def fetch(self, ctx):
        loc, units = ctx.location, ctx.app.display.units
        imperial = units == "imperial"
        params = {
            "latitude": loc.latitude, "longitude": loc.longitude, "timezone": ctx.app.display.timezone,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,is_day,weather_code,"
                       "wind_speed_10m,wind_direction_10m,wind_gusts_10m,precipitation",
            "hourly": "temperature_2m,precipitation_probability,weather_code,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                     "precipitation_sum,snowfall_sum,sunrise,sunset,uv_index_max,daylight_duration",
            "forecast_days": 8, "forecast_hours": 30,
            "temperature_unit": "fahrenheit" if imperial else "celsius",
            "wind_speed_unit": "mph" if imperial else "kmh",
            "precipitation_unit": "inch" if imperial else "mm",
        }
        data = await fetch.get_json(ctx.http, "https://api.open-meteo.com/v1/forecast", params=params)
        out = {"current": data["current"], "hourly": data["hourly"], "daily": data["daily"], "aqi": None,
               "alerts": []}
        if self.options.air_quality:
            try:
                aq = await fetch.get_json(ctx.http, "https://air-quality-api.open-meteo.com/v1/air-quality",
                                          params={"latitude": loc.latitude, "longitude": loc.longitude,
                                                  "current": "us_aqi"}, retries=0)
                out["aqi"] = aq.get("current", {}).get("us_aqi")
            except Exception:  # noqa: BLE001 - optional garnish
                pass
        if self.options.alerts:
            try:
                al = await fetch.get_json(ctx.http, "https://api.weather.gov/alerts/active",
                                          params={"point": f"{loc.latitude:.4f},{loc.longitude:.4f}"},
                                          headers={"Accept": "application/geo+json"}, retries=0)
                for f in al.get("features", [])[:3]:
                    p = f.get("properties", {})
                    out["alerts"].append({"event": p.get("event"), "ends": p.get("ends") or p.get("expires"),
                                          "severity": p.get("severity")})
            except Exception:  # noqa: BLE001
                pass
        return out

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _hours(d, now: datetime) -> list[int]:
        h = d["hourly"]
        key = now.strftime("%Y-%m-%dT%H:00")
        return [i for i, t in enumerate(h["time"]) if t >= key]

    def summary(self, d, now: datetime) -> str | None:
        """One sentence about what's coming, like Apple Weather's: 'Rain likely around 3 PM.'"""
        h, daily = d["hourly"], d["daily"]
        idx = self._hours(d, now)[:12]
        prob = lambda i: h["precipitation_probability"][i] or 0
        wet = lambda i: prob(i) >= 50 or (_kind(h["weather_code"][i]) is not None and prob(i) >= 35)
        falling = _kind(d["current"]["weather_code"])
        if falling:
            for i in idx[1:]:
                if not wet(i):
                    return f"{falling.capitalize()} ending around {hour_label(datetime.fromisoformat(h['time'][i]))}."
            return f"{falling.capitalize()} continuing for the next several hours."
        for n, i in enumerate(idx):
            if wet(i):
                what = _kind(h["weather_code"][i]) or ("snow" if (h["temperature_2m"][i] or 40) <= 32 else "rain")
                if n <= 1:
                    return f"{what.capitalize()} starting soon."
                return f"{what.capitalize()} likely around {hour_label(datetime.fromisoformat(h['time'][i]))}."
        hi0, hi1 = daily["temperature_2m_max"][0], daily["temperature_2m_max"][1]
        if hi0 is not None and hi1 is not None:
            if hi1 - hi0 <= -10:
                return f"Much colder tomorrow, with a high of {_t(hi1)}."
            if hi1 - hi0 >= 10:
                return f"Warmer tomorrow, with a high of {_t(hi1)}."
        return None

    def _chips(self, c: Canvas, d, ctx) -> list[dict]:
        cur, daily = d["current"], d["daily"]
        chips: list[dict] = []
        for a in d.get("alerts") or []:
            if a.get("event"):
                chips.append({"text": a["event"], "icon": "warning", "invert": True})
                break
        chips.append({"text": "{in_temp}  {in_rh}", "sample": "100°  100%", "icon": "house", "live": True})
        now_iso = ctx.now.strftime("%Y-%m-%dT%H:%M")
        sunset = daily["sunset"][0]
        if now_iso < daily["sunrise"][0]:
            chips.append({"text": hm(datetime.fromisoformat(daily["sunrise"][0])), "icon": "sunrise"})
        elif now_iso < sunset:
            chips.append({"text": hm(datetime.fromisoformat(sunset)), "icon": "sunset"})
        else:
            chips.append({"text": hm(datetime.fromisoformat(daily["sunrise"][1])), "icon": "sunrise"})
        imperial = ctx.app.display.units == "imperial"
        gust = cur.get("wind_gusts_10m") or 0
        if gust >= (self.options.gust_mph if imperial else self.options.gust_mph * 1.6):
            chips.append({"text": f"Gusts {round(gust)} {'mph' if imperial else 'km/h'}", "icon": "wind"})
        if d.get("aqi") is not None and d["aqi"] >= self.options.aqi_from:
            chips.append({"text": f"AQI {round(d['aqi'])}"})
        uv = (daily.get("uv_index_max") or [None])[0]
        if uv is not None and uv >= self.options.uv_from and cur.get("is_day"):
            chips.append({"text": f"UV {round(uv)}", "icon": "uv"})
        return chips

    # ------------------------------------------------------------------ render
    def has_card(self, slot) -> bool:
        return slot.get("variant", "now") != "now"   # current conditions sit on the page, like the clock

    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        variant = ctx.slot.get("variant", "now")
        {"now": self._now, "week": self._week, "hourly": self._hourly}[variant](c, box, data, ctx)

    def measure(self, c: Canvas, width: int, data, ctx):
        variant = ctx.slot.get("variant", "now")
        if variant == "now":
            return 64 + (28 if self.summary(data, ctx.now) else 0) + 10 + CHIP_H
        if variant == "week":
            return (90, 190)
        return 128  # hourly

    def _now(self, c: Canvas, box: Box, d, ctx) -> None:
        cur, daily = d["current"], d["daily"]
        code = int(cur["weather_code"])
        need = self.measure(c, box.w, d, ctx)
        if box.h > need + 16:  # beside the clock: centre on it
            box = Box(box.x, box.y + (box.h - need) // 2, box.w, need)
        icon_sz = 56
        icons.weather_icon(c, Box(box.x, box.y + 4, icon_sz, icon_sz), code, bool(cur.get("is_day", 1)))
        tx = box.x + icon_sz + 12
        digit_h = -style("temp_hero").pil.getbbox("0", anchor="ls")[1]
        tb = box.y + 4 + digit_h
        tw = c.text(tx, tb, _t(cur["temperature_2m"]), "temp_hero")
        sx = tx + tw + 16
        sw = box.r - sx
        c.text(sx, box.y + 20, WMO.get(code, ""), "headline", max_width=sw)
        c.text(sx, box.y + 41, f"H:{_t(daily['temperature_2m_max'][0])}  L:{_t(daily['temperature_2m_min'][0])}",
               "subhead", max_width=sw)
        c.text(sx, box.y + 60, f"Feels like {_t(cur['apparent_temperature'])}", "subhead", max_width=sw)
        y = box.y + 64
        s = self.summary(d, ctx.now)
        if s:
            c.text(box.x, y + 19, s, "callout", max_width=box.w)
            y += 28
        y += 10
        x = box.x
        for ch in self._chips(c, d, ctx):
            w = chip_width(c, ch.get("sample") or ch["text"], ch.get("icon"))
            if x + w > box.r:
                continue
            chip(c, x, y, ch["text"], ch.get("icon"), invert=ch.get("invert", False),
                 live=ctx.live if ch.get("live") else None, sample=ch.get("sample"))
            x += w + 8

    def _week(self, c: Canvas, box: Box, d, ctx) -> None:
        daily = d["daily"]
        n = min(7, len(daily["time"]))
        full = box.h >= 150
        inner = self.header(c, box, "7-Day Forecast") if full else box
        col = inner.w / n
        rainy = [(daily["precipitation_probability_max"][i] or 0) >= 30 for i in range(n)]
        lab_bl = inner.y + c.cap_height("footnote_strong")
        icon_top, icon_sz = inner.y + 22, (max(28, min(40, int(col * 0.36))) if full else 26)
        hi_st, lo_st = ("callout_strong", "callout") if full and col > 90 else ("subhead_strong", "subhead")
        for i in range(n):
            cx = round(inner.x + col * (i + 0.5))
            name = "Today" if i == 0 else datetime.fromisoformat(daily["time"][i]).strftime("%a")
            c.text(cx, lab_bl, name, "footnote_strong", anchor="ms")
            icons.weather_icon(c, Box(cx - icon_sz // 2, icon_top, icon_sz, icon_sz), int(daily["weather_code"][i]))
            if rainy[i] and full:
                c.text(cx, icon_top + icon_sz + 14, f"{daily['precipitation_probability_max'][i]}%", "footnote_strong",
                       anchor="ms")
        if not full:
            for i in range(n):
                cx = round(inner.x + col * (i + 0.5))
                hi, lo = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
                c.text(cx + 2, icon_top + icon_sz + 18, _t(hi), "subhead_strong", anchor="ms")
                c.text(cx + 2, icon_top + icon_sz + 36, _t(lo), "subhead", anchor="ms")
            return
        # full: a range bar per day on a shared scale, high above and low below
        his = [v for v in daily["temperature_2m_max"][:n] if v is not None]
        los = [v for v in daily["temperature_2m_min"][:n] if v is not None]
        tmin, tmax = min(los), max(his)
        span = max(1.0, tmax - tmin)
        top = icon_top + icon_sz + (20 if any(rainy) else 6) + 18
        bottom = inner.b - 18
        for i in range(n):
            hi, lo = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
            if hi is None or lo is None:
                continue
            cx = round(inner.x + col * (i + 0.5))
            y_hi = round(bottom - (hi - tmin) / span * (bottom - top))
            y_lo = max(round(bottom - (lo - tmin) / span * (bottom - top)), y_hi + 8)
            c.capsule(Box(cx - 3, y_hi, 7, y_lo - y_hi))
            c.text(cx + 2, y_hi - 6, _t(hi), hi_st, anchor="ms")
            c.text(cx + 2, y_lo + 16, _t(lo), lo_st, anchor="ms")

    def _hourly(self, c: Canvas, box: Box, d, ctx) -> None:
        h = d["hourly"]
        idx = self._hours(d, ctx.now)
        inner = self.header(c, box, "Hourly Forecast", self.summary(d, ctx.now), icon="clock")
        step = 2
        cols = [idx[k] for k in range(0, min(len(idx), 25), step)]
        n = max(1, min(len(cols), inner.w // 58))
        cols = cols[:n]
        cw = inner.w / n
        any_rain = any((h["precipitation_probability"][i] or 0) >= 30 for i in cols)
        for k, i in enumerate(cols):
            cx = round(inner.x + cw * (k + 0.5))
            t = datetime.fromisoformat(h["time"][i])
            lab = "Now" if k == 0 else hour_label(t)
            y = inner.y + c.cap_height("footnote_strong")
            c.text(cx, y, lab, "footnote_strong", anchor="ms")
            icons.weather_icon(c, Box(cx - 15, inner.y + 22, 30, 30), int(h["weather_code"][i]), bool(h["is_day"][i]))
            p = h["precipitation_probability"][i] or 0
            if p >= 30:
                c.text(cx, inner.y + 68, f"{p}%", "footnote_strong", anchor="ms")
            c.text(cx + 2, inner.y + (90 if any_rain else 76), _t(h["temperature_2m"][i]), "headline", anchor="ms")
