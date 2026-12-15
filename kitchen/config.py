"""config.yaml loading, with ${ENV} interpolation so secrets never live in the repo.

    api_key: ${CTA_TRAIN_KEY}             -> value of the env var, or "" if unset
    latitude: ${HOME_LAT:-41.8857}        -> env var, or the default after :-

For local runs a .env file next to config.yaml is read too (never committed).
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

_ENV = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Location(_Strict):
    name: str = "Home"
    latitude: float
    longitude: float


class Display(_Strict):
    width: int = 800
    height: int = 480
    margin: int = 16
    timezone: str = "America/Chicago"
    units: Literal["imperial", "metric"] = "imperial"
    clock_24h: bool = False


class Device(_Strict):
    check_minutes: int = Field(5, ge=1, description="how often new pages are built (the server's schedule); "
                                                    "the display looks for each just as it's due")
    full_refresh_minutes: int = Field(60, ge=5, description="full (flashing) refresh to clear ghosting")
    quiet_hours: list[str] | None = Field(None, description='["23:30", "05:30"]: no refreshes overnight')
    page_timeout_minutes: int = Field(10, ge=1, description="return to the first page after a button press")
    power: Literal["plugged", "battery"] = "plugged"
    battery_wake_minutes: int = 30
    firmware_url: str = Field("", description="where over-the-air updates are published (firmware.yml); "
                                              "empty: USB only")
    wifi_dot: bool = Field(True, description="a dot in the top-right corner: filled online, a ring offline")
    refresh_bar: int = Field(2, ge=0, le=8, description="px: a bar along the bottom edge counting down to "
                                                        "the next new pages; 0 = none")


class Live(_Strict):
    """The live API (worker/): scores, temperatures and trains, minute by minute."""
    url: str = Field("", description="https://kitchen-live.<account>.workers.dev; empty: off")
    token: str = ""
    poll_seconds: int = Field(60, ge=30)


class Page(_Strict):
    id: str
    title: str | None = None
    layout: dict[str, Any]


class AppConfig(_Strict):
    display: Display = Display()
    location: Location
    device: Device = Device()
    live: Live = Live()
    modules: dict[str, dict[str, Any]]
    pages: list[Page]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.display.timezone)


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k.strip(), v)


def _interpolate(node: Any) -> Any:
    if isinstance(node, str):
        m = _ENV.fullmatch(node.strip())
        if m:  # whole value is one reference: keep the env var's raw value
            return os.environ.get(m.group(1)) or (m.group(2) if m.group(2) is not None else "")
        return _ENV.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), node)
    if isinstance(node, list):
        return [_interpolate(x) for x in node]
    if isinstance(node, dict):
        return {k: _interpolate(v) for k, v in node.items()}
    return node


def load(path: Path) -> AppConfig:
    load_dotenv(path.parent / ".env")
    raw = yaml.safe_load(path.read_text())
    try:
        return AppConfig.model_validate(_interpolate(raw))
    except ValidationError as e:
        raise SystemExit(f"config error in {path}:\n{e}") from None


def posix_tz(name: str) -> str:
    """POSIX TZ rule for the device (e.g. 'CST6CDT,M3.2.0,M11.1.0'), read from the tzdata footer."""
    candidates = []
    try:
        import importlib.resources as ir
        candidates.append(ir.files("tzdata").joinpath("zoneinfo", *name.split("/")))
    except (ModuleNotFoundError, TypeError):
        pass
    import zoneinfo
    candidates += [Path(p) / name for p in zoneinfo.TZPATH]
    for c in candidates:
        try:
            data = Path(str(c)).read_bytes()
        except OSError:
            continue
        if data[:4] == b"TZif":
            footer = data.rstrip(b"\n").rsplit(b"\n", 1)[-1].decode()
            if footer:
                return footer
    raise ValueError(f"could not determine POSIX TZ for {name}")
