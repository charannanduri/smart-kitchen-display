"""The build pipeline: fetch all module data -> render pages -> pack the device payload."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import fetch as fetchlib
from .config import AppConfig, posix_tz
from .live import LiveLayer
from .module import FetchContext, Module, RenderContext, SetupNeeded
from .registry import REGISTRY
from .render.canvas import Box, Canvas
from .render.layout import draw_dividers, solve

log = logging.getLogger("kitchen")


@dataclass
class FetchResult:
    data: Any = None
    error: str | None = None
    setup: str | None = None
    stale: bool = False
    at: datetime | None = None


@dataclass
class PageResult:
    id: str
    base: Any            # PIL 1-bit image the device receives (live boxes blank)
    preview: Any         # base + live widgets drawn as the device would draw them
    widgets: list = field(default_factory=list)


@dataclass
class BuildResult:
    pages: list[PageResult]
    live: LiveLayer
    generated: datetime
    errors: dict[str, str]


def instantiate(app: AppConfig) -> dict[str, Module]:
    out: dict[str, Module] = {}
    for mid, raw in app.modules.items():
        raw = dict(raw or {})
        tname = raw.pop("type", mid)
        cls = REGISTRY.get(tname)
        if cls is None:
            raise SystemExit(f"modules.{mid}: unknown type {tname!r}. Available: {', '.join(sorted(REGISTRY))}")
        try:
            opts = cls.Options.model_validate(raw)
        except ValidationError as e:
            raise SystemExit(f"modules.{mid} ({tname}) options invalid:\n{e}") from None
        out[mid] = cls(mid, opts, app)
    return out


def _used_modules(app: AppConfig) -> set[str]:
    used: set[str] = set()

    def walk(n: dict):
        if "module" in n:
            used.add(n["module"])
        for k in ("rows", "columns"):
            for kid in n.get(k, []):
                walk(kid)
    for p in app.pages:
        walk(p.layout)
    return used


async def fetch_all(app: AppConfig, modules: dict[str, Module], store: fetchlib.StateStore,
                    now: datetime) -> dict[str, FetchResult]:
    used = _used_modules(app)
    missing = used - set(modules)
    if missing:
        raise SystemExit(f"layout references undefined modules: {', '.join(sorted(missing))}")
    results: dict[str, FetchResult] = {}
    async with fetchlib.client() as http:
        ctx = FetchContext(http=http, now=now, tz=app.tz, app=app)

        async def one(mid: str, m: Module):
            t0 = time.perf_counter()
            try:
                data = await asyncio.wait_for(m.fetch(ctx), timeout=45)
                data = json.loads(json.dumps(data, default=str))  # same shape fresh or cached
                store.put(mid, data)
                results[mid] = FetchResult(data=data, at=datetime.now(timezone.utc))
                log.info("fetch %-12s ok   %5.0f ms", mid, (time.perf_counter() - t0) * 1000)
            except SetupNeeded as e:
                results[mid] = FetchResult(setup=str(e))
                log.warning("fetch %-12s setup needed: %s", mid, e)
            except Exception as e:  # noqa: BLE001 - one bad module must not sink the build
                cached = store.get(mid)
                msg = f"{type(e).__name__}: {e}"
                log.warning("fetch %-12s FAIL %s", mid, msg)
                log.debug(traceback.format_exc())
                if cached and (datetime.now(timezone.utc) - cached[1]).total_seconds() < m.max_stale:
                    results[mid] = FetchResult(data=cached[0], stale=True, at=cached[1], error=msg)
                else:
                    results[mid] = FetchResult(error=msg)

        await asyncio.gather(*(one(mid, modules[mid]) for mid in sorted(used)))
    return results


def render_pages(app: AppConfig, modules: dict[str, Module], results: dict[str, FetchResult],
                 now: datetime, sensors: dict[str, str] | None = None) -> BuildResult:
    live = LiveLayer()
    errors: dict[str, str] = {}
    pages: list[tuple[str, Canvas, list]] = []
    W, H, M = app.display.width, app.display.height, app.display.margin
    for page in app.pages:
        c = Canvas(W, H)
        start = len(live.widgets)
        slots, dividers = solve(page.layout, Box(M, M, W - 2 * M, H - 2 * M))
        for slot in slots:
            m, res = modules[slot.module], results[slot.module]
            ctx = RenderContext(now=now, tz=app.tz, app=app, live=live, page=page.id, slot=slot.options,
                                stale=res.stale, fetched_at=res.at)
            try:
                if res.setup:
                    m.render_message(c, slot.box, m.type_name.replace("_", " "), res.setup)
                elif res.data is None and res.error:
                    errors[slot.module] = res.error
                    m.render_message(c, slot.box, m.type_name.replace("_", " "), "Temporarily unavailable.")
                else:
                    m.render(c, slot.box, res.data, ctx)
            except Exception as e:  # noqa: BLE001
                errors[slot.module] = f"render: {type(e).__name__}: {e}"
                log.error("render %s failed\n%s", slot.module, traceback.format_exc())
                c.clear(slot.box)
                m.render_message(c, slot.box, m.type_name.replace("_", " "), "Couldn't draw this tile.")
        draw_dividers(c, dividers)
        # Device-side "Offline · as of 3:12p" note, tucked into the bottom margin; blank when fresh.
        live.text(Box(W // 2, H - M + 2, W // 2 - M, M - 3), H - 5, "label", "{stale}", font="stale",
                  align="right")
        pages.append((page.id, c, live.widgets[start:]))

    live.fonts.build()
    out: list[PageResult] = []
    for pid, c, widgets in pages:
        # Live boxes stay blank in the device image; dividers must not cross them.
        for w in widgets:
            c.clear(w.box)
        base = c.to_1bit()
        pv = Canvas(W, H)
        pv.image.paste(base.convert("L"))
        live.preview(pv, widgets, now, sensors)
        out.append(PageResult(pid, base, pv.to_1bit(), widgets))
    return BuildResult(out, live, now, errors)


def manifest_and_blob(app: AppConfig, result: BuildResult) -> tuple[dict, bytes]:
    from .live import LiveCycle, pack_1bit

    blob = bytearray()
    fonts = {name: a.to_manifest(blob) for name, a in result.live.fonts.atlases.items()}
    pages = []
    for p in result.pages:
        bits = pack_1bit(p.base)
        img = {"o": len(blob), "n": len(bits), "w": p.base.width, "h": p.base.height}
        blob.extend(bits)
        widgets = [w.manifest(blob) if isinstance(w, LiveCycle) else w.manifest() for w in p.widgets]
        pages.append({"id": p.id, "img": img, "live": widgets})
    d = app.device
    quiet = None
    if d.quiet_hours and len(d.quiet_hours) == 2:
        quiet = [int(t.split(":")[0]) * 60 + int(t.split(":")[1]) for t in d.quiet_hours]
    manifest = {
        "v": 1,
        "gen": int(result.generated.timestamp()),
        "tz": posix_tz(app.display.timezone),
        "units": "F" if app.display.units == "imperial" else "C",
        "check": d.check_minutes * 60,
        "full": d.full_refresh_minutes,
        "quiet": quiet,
        "timeout": d.page_timeout_minutes * 60,
        "power": d.power,
        "wake": d.battery_wake_minutes,
        "fonts": fonts,
        "pages": pages,
        "prov": result.live.providers,
    }
    return manifest, bytes(blob)


def write_outputs(app: AppConfig, result: BuildResult, out: Path, key: bytes | None, *,
                  previews: bool = True) -> dict:
    from .payload import seal

    out.mkdir(parents=True, exist_ok=True)
    manifest, blob = manifest_and_blob(app, result)
    payload = seal(manifest, blob, key)
    (out / "display.bin").write_bytes(payload)
    status = {
        "generated": result.generated.isoformat(timespec="seconds"),
        "pages": len(result.pages),
        "bytes": len(payload),
        "encrypted": key is not None,
        "module_errors": len(result.errors),
    }
    (out / "status.json").write_text(json.dumps(status, indent=2))
    if previews:
        for p in result.pages:
            p.preview.save(out / f"preview-{p.id}.png")
            p.base.save(out / f"base-{p.id}.png")
    return status
