from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from kitchen import Box, Canvas, Module, fetch, register
from kitchen.render import icons
from kitchen.render.theme import BLACK, WHITE, style

WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Rain showers",
    82: "Heavy showers", 85: "Snow showers", 86: "Heavy snow showers", 95: "Thunderstorms",
    96: "Storms, hail", 99: "Storms, hail",
}
COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _t(v) -> str:
    return "–" if v is None else f"{round(v)}°"


def _hm(iso: str) -> str:
    d = datetime.fromisoformat(iso)
    return f"{d.hour % 12 or 12}:{d.minute:02d}"


@register("weather")
class Weather(Module):
    """Current conditions, 7-day outlook and hourly chart (Open-Meteo, no key needed) + NWS alerts."""

    ttl = 600

    class Options(Module.Options):
        alerts: bool = True                      # US National Weather Service warnings
        air_quality: bool = True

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

    # ------------------------------------------------------------------ render
    def render(self, c: Canvas, box: Box, data, ctx) -> None:
        variant = ctx.slot.get("variant", "now")
        {"now": self._now, "week": self._week, "hourly": self._hourly}[variant](c, box, data, ctx)

    def _now(self, c: Canvas, box: Box, d, ctx) -> None:
        cur, daily = d["current"], d["daily"]
        code = int(cur["weather_code"])
        icon_sz = 62
        icons.weather_icon(c, Box(box.x - 4, box.y - 2, icon_sz, icon_sz), code, bool(cur.get("is_day", 1)))
        temp = _t(cur["temperature_2m"])
        tx = box.x + icon_sz + 6
        disp = style("display")
        digit_h = -disp.pil.getbbox("0", anchor="ls")[1]
        tb = box.y + digit_h + 4
        tw = c.text(tx, tb, temp, disp)
        sx = tx + tw + 14
        sw = box.r - sx
        c.text(sx, box.y + 15, WMO.get(code, ""), "small_strong", max_width=sw)
        c.text(sx, box.y + 34, f"H {_t(daily['temperature_2m_max'][0])}  L {_t(daily['temperature_2m_min'][0])}",
               "small", max_width=sw)
        c.text(sx, box.y + 53, f"Feels {_t(cur['apparent_temperature'])}", "small", max_width=sw)

        y = tb + 26
        alerts = [a for a in d.get("alerts") or [] if a.get("event")]
        if alerts:
            c.badge(box.x, y, alerts[0]["event"], "badge", pad_x=6)
        else:
            unit = "mph" if ctx.app.display.units == "imperial" else "km/h"
            wind = f"{COMPASS[round(cur['wind_direction_10m'] / 22.5) % 16]} {round(cur['wind_speed_10m'])} {unit}"
            bits = [f"Rain {daily['precipitation_probability_max'][0] or 0}%", f"Wind {wind}"]
            if d.get("aqi") is not None:
                bits.append(f"AQI {round(d['aqi'])}")
            c.text(box.x, y, "  ·  ".join(bits), "small", max_width=box.w)
        y2 = y + 21
        if y2 <= box.b:
            icons.glyph(c, Box(box.x, y2 - 12, 13, 13), "home")
            ctx.live.text(Box(box.x + 18, y2 - 14, 150, 18), y2, "small", "Inside {in_temp}  ·  {in_rh}")
            now_iso = ctx.now.strftime("%Y-%m-%dT%H:%M")
            sunset = daily["sunset"][0]
            label, iso = ("Sunset", sunset) if now_iso < sunset else ("Sunrise", daily["sunrise"][1])
            c.text(box.r, y2, f"{label} {_hm(iso)}", "small", anchor="rs")

    def _week(self, c: Canvas, box: Box, d, ctx) -> None:
        daily = d["daily"]
        n = min(7, len(daily["time"]))
        col = box.w / n
        his = [v for v in daily["temperature_2m_max"][:n] if v is not None]
        los = [v for v in daily["temperature_2m_min"][:n] if v is not None]
        tmin, tmax = min(los), max(his)
        span = max(1.0, tmax - tmin)
        lab_bl = box.y + c.cap_height("label")
        icon_top, icon_sz = box.y + 17, 30
        top = icon_top + icon_sz + 8 + 15   # room for the high label above the bar
        bottom = box.b - 17                 # room for the low label below the bar
        for i in range(n):
            cx = round(box.x + col * (i + 0.5))
            day = datetime.fromisoformat(daily["time"][i])
            name = day.strftime("%a")
            if i == 0:
                c.badge(cx, lab_bl, name, "label", anchor="m", pad_x=4, pad_y=3)
            else:
                c.text(cx, lab_bl, name, "label", anchor="ms")
            icons.weather_icon(c, Box(cx - icon_sz // 2, icon_top, icon_sz, icon_sz), int(daily["weather_code"][i]))
            hi, lo = daily["temperature_2m_max"][i], daily["temperature_2m_min"][i]
            if hi is None or lo is None:
                continue
            y_hi = round(bottom - (hi - tmin) / span * (bottom - top))
            y_lo = round(bottom - (lo - tmin) / span * (bottom - top))
            y_lo = max(y_lo, y_hi + 6)
            c.rounded(Box(cx - 3, y_hi, 7, y_lo - y_hi), 3)
            c.text(cx + 1, y_hi - 4, _t(hi), "small_strong", anchor="ms")
            c.text(cx + 1, y_lo + 14, _t(lo), "small", anchor="ms")

    def _hourly(self, c: Canvas, box: Box, d, ctx) -> None:
        h = d["hourly"]
        now_key = ctx.now.strftime("%Y-%m-%dT%H:00")
        start = next((i for i, t in enumerate(h["time"]) if t >= now_key), 0)
        idx = list(range(start, min(start + 25, len(h["time"]))))
        if len(idx) < 4:
            return self.render_message(c, box, "Next 24 hours", "No hourly data.")
        inner = self.header(c, box, "Next 24 hours", "Shading: chance of precipitation")
        temps = [h["temperature_2m"][i] for i in idx]
        lo, hi = min(temps), max(temps)
        span = max(1.0, hi - lo)
        plot = Box(inner.x + 12, inner.y + 24, inner.w - 24, inner.h - 24 - 44)
        xs = [plot.x + plot.w * k / (len(idx) - 1) for k in range(len(idx))]
        ys = [plot.b - (t - lo) / span * plot.h for t in temps]
        # precipitation chance: a light dithered area rising from the plot floor
        for k, i in enumerate(idx[:-1]):
            p = (h["precipitation_probability"][i] or 0) / 100
            if p >= 0.05:
                x0, x1 = round(xs[k]), round(xs[k + 1])
                hh = max(2, round((plot.h + 8) * p))
                c.pattern(Box(x0, plot.b + 4 - hh, x1 - x0, hh), 0.25)
        def paint(dr, k):
            pts = [((x - plot.x + 2) * k, (y - plot.y + 2) * k) for x, y in zip(xs, ys)]
            dr.line(pts, fill=(0, 255), width=3 * k, joint="curve")
        c.supersample(Box(plot.x - 2, plot.y - 2, plot.w + 4, plot.h + 4), paint)
        for k in range(0, len(idx), 3):
            i = idx[k]
            x, y = xs[k], ys[k]
            c.rounded(Box(round(x) - 4, round(y) - 4, 9, 9), 4, fill=WHITE, outline=BLACK, width=2)
            c.text(x, y - 10, _t(temps[k]), "small_strong", anchor="ms")
            t = datetime.fromisoformat(h["time"][i])
            lab = "Now" if k == 0 else f"{t.hour % 12 or 12}{'a' if t.hour < 12 else 'p'}"
            c.text(x, plot.b + 44, lab, "small", anchor="ms")
            icons.weather_icon(c, Box(round(x) - 11, plot.b + 6, 22, 22), int(h["weather_code"][i]),
                               bool(h["is_day"][i]))
