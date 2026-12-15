"""The build pipeline: fetch all module data -> render pages -> pack the device payload.

The pages are rendered twice from the same fetch: once for the device (encrypted) and
once for the public web page (site/index.html), which leaves out modules marked
`private` (calendar, trains near home...) and lets the other tiles take their space.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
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
from .render.layout import Solver, used_modules
from .render.theme import CARD_PAD_X, CARD_PAD_Y

log = logging.getLogger("kitchen")
SITE_TEMPLATE = Path(__file__).parent / "web" / "index.html"   # the public viewer (copied to site/)


@dataclass
class FetchResult:
    data: Any = None
    error: str | None = None
    setup: str | None = None
    quiet: bool = False          # setup needed, but keep the tile hidden meanwhile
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
    public: "BuildResult | None" = None   # the same pages without private modules (render_pages(public=True))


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


def _used_modules(app: AppConfig, modules: dict[str, Module] | None = None) -> set[str]:
    used: set[str] = set()
    for p in app.pages:
        used_modules(p.layout, used)
    if modules:  # plus the modules they read from
        todo = list(used)
        while todo:
            m = modules.get(todo.pop())
            for dep in (m.uses() if m else []):
                if dep not in used:
                    used.add(dep)
                    todo.append(dep)
    return used


class _Slots:
    """Answers the layout solver's questions about module slots on one page."""

    def __init__(self, modules: dict[str, Module], results: dict[str, "FetchResult"], app: AppConfig,
                 now: datetime, page: str, public: bool = False):
        self.modules, self.results, self.app, self.now, self.page = modules, results, app, now, page
        self.public = public
        self.scratch = Canvas(app.display.width, app.display.height)
        # Public: private modules' data isn't handed to the other modules either.
        self.peer_ids = [mid for mid in results if not (public and self.private(mid))]

    def private(self, mid: str) -> bool:
        m = self.modules.get(mid)
        return m is None or m.private

    def ctx(self, node: dict, live: LiveLayer | None = None) -> RenderContext:
        res = self.results[node["module"]]
        opts = {k: v for k, v in node.items() if k != "module"}
        return RenderContext(now=self.now, tz=self.app.tz, app=self.app, live=live or LiveLayer(), page=self.page,
                             slot=opts, stale=res.stale, peers={mid: self.results[mid].data for mid in self.peer_ids},
                             public=self.public)

    def card(self, node: dict) -> bool:
        m = self.modules[node["module"]]
        return bool(node.get("card", m.has_card(node)))

    def visible(self, node: dict) -> bool:
        m, res = self.modules[node["module"]], self.results[node["module"]]
        if self.public and m.private:
            return False              # the public page leaves personal tiles out; the others take the space
        if res.setup:
            return not res.quiet      # setup hints stay until configured (optional extras stay hidden)
        if res.data is None and res.error:
            return False              # failed with nothing cached: hide rather than show an error
        try:
            return bool(m.visible(res.data, self.ctx(node)))
        except Exception:  # noqa: BLE001
            log.error("visible() of %s failed\n%s", node["module"], traceback.format_exc())
            return True

    def urgent(self, node: dict) -> bool:
        m, res = self.modules[node["module"]], self.results[node["module"]]
        if res.data is None or res.setup:
            return False
        try:
            return bool(m.urgent(res.data, self.ctx(node)))
        except Exception:  # noqa: BLE001
            log.error("urgent() of %s failed\n%s", node["module"], traceback.format_exc())
            return False

    def measure(self, node: dict, width: int) -> tuple[int, int] | None:
        m, res = self.modules[node["module"]], self.results[node["module"]]
        card = self.card(node)
        inner_w = width - 2 * CARD_PAD_X if card else width
        if res.setup:
            r: Any = m.message_height(self.scratch, inner_w, res.setup)
        else:
            try:
                r = m.measure(self.scratch, inner_w, res.data, self.ctx(node))
            except Exception:  # noqa: BLE001
                log.error("measure() of %s failed\n%s", node["module"], traceback.format_exc())
                r = None
        if r is None:
            return None
        lo, hi = (r, r) if isinstance(r, (int, float)) else r
        pad = 2 * CARD_PAD_Y if card else 0
        return int(lo) + pad, int(hi) + pad


async def fetch_all(app: AppConfig, modules: dict[str, Module], store: fetchlib.StateStore,
                    now: datetime) -> dict[str, FetchResult]:
    used = _used_modules(app, modules)
    missing = used - set(modules)
    if missing:
        raise SystemExit(f"layout references undefined modules: {', '.join(sorted(missing))}")
    results: dict[str, FetchResult] = {}
    async with fetchlib.client() as http:
        ctx = FetchContext(http=http, now=now, tz=app.tz, app=app)

        async def one(mid: str, m: Module):
            t0 = time.perf_counter()
            cached = store.get(mid)
            if m.min_interval and cached and (datetime.now(timezone.utc) - cached[1]).total_seconds() < m.min_interval:
                results[mid] = FetchResult(data=cached[0], at=cached[1])
                log.info("fetch %-12s reused (min_interval)", mid)
                return
            try:
                mctx = dataclasses.replace(ctx, memo=store.memo(mid))
                data = await asyncio.wait_for(m.fetch(mctx), timeout=45)
                data = json.loads(json.dumps(data, default=str))  # same shape fresh or cached
                store.put(mid, data)
                results[mid] = FetchResult(data=data, at=datetime.now(timezone.utc))
                log.info("fetch %-12s ok   %5.0f ms", mid, (time.perf_counter() - t0) * 1000)
            except SetupNeeded as e:
                results[mid] = FetchResult(setup=str(e), quiet=e.quiet)
                log.warning("fetch %-12s setup needed: %s", mid, e)
            except Exception as e:  # noqa: BLE001 - one bad module must not sink the build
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
                 now: datetime, sensors: dict[str, str] | None = None, *, public: bool = False) -> BuildResult:
    """Lay out and draw every page. With public=True, for the public web page: modules marked
    `private` count as having nothing to show (so the layout reflows) and ctx.public is set."""
    live = LiveLayer()
    errors: dict[str, str] = {mid: r.error for mid, r in results.items() if r.error}
    pages: list[tuple[str, Canvas, list]] = []
    W, H, M = app.display.width, app.display.height, app.display.margin
    for page in app.pages:
        c = Canvas(W, H)
        start = len(live.widgets)
        info = _Slots(modules, results, app, now, page.id, public)
        slots = Solver(info, now).solve(page.layout, Box(M, M, W - 2 * M, H - 2 * M))
        if public and not slots:  # a page of only personal tiles (the train map): leave it off
            continue
        for slot in slots:
            m, res = modules[slot.module], results[slot.module]
            if public and m.private:  # never reached (visible() said no); kept as a guard
                continue
            ctx = info.ctx(slot.node, live)
            box = slot.box
            if info.card(slot.node):
                c.card(box)
                box = box.inset(CARD_PAD_X, CARD_PAD_Y)
            title = getattr(m.options, "title", None) or m.type_name.replace("_", " ").capitalize()
            try:
                if res.setup:
                    m.render_message(c, box, title, res.setup)
                else:
                    m.render(c, box, res.data, ctx)
            except Exception as e:  # noqa: BLE001
                errors[slot.module] = f"render: {type(e).__name__}: {e}"
                log.error("render %s failed\n%s", slot.module, traceback.format_exc())
                c.clear(box)
                m.render_message(c, box, title, "Couldn't draw this tile.")
        # Device-side "Last update 3:12 PM" note in the bottom margin; blank while builds arrive.
        # (It sits just above the countdown bar; when it shows, the bar has long run out.)
        bar = app.device.refresh_bar
        live.text(Box(W // 2, H - M + 1, W // 2 - M, M - 2 - max(0, bar - 1)), H - 4, "footnote", "{stale}",
                  font="stale", align="right")
        if not public:  # the display's own status: the public page isn't a display
            if bar:
                live.bar(Box(0, H - bar, W, bar))  # the very bottom edge
            if app.device.wifi_dot:
                d = 8
                live.dot(Box(W - (M + d) // 2, (M - d) // 2, d, d))  # centred in the top-right corner
        pages.append((page.id, c, live.widgets[start:]))

    live.fonts.build()
    out: list[PageResult] = []
    for pid, c, widgets in pages:
        for w in widgets:   # live boxes stay blank in the image the device receives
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
        "fw": _firmware_url(app),
        "fonts": fonts,
        "pages": pages,
        "prov": _providers(app, result.live.providers),
    }
    return manifest, bytes(blob)


def _firmware_url(app: AppConfig) -> str:
    """Where the display looks for over-the-air updates: device.firmware_url, or in GitHub
    Actions this repository's Pages site, where render.yml puts the `firmware` release
    (Pages serves it directly; release downloads redirect, which the device can't follow)."""
    url = app.device.firmware_url
    if not url and os.environ.get("GITHUB_ACTIONS"):
        owner, repo = os.environ["GITHUB_REPOSITORY"].split("/")
        url = f"https://{owner}.github.io/{repo}/"
    return url if not url or url.endswith("/") else url + "/"


def _providers(app: AppConfig, providers: dict) -> dict:
    """Device-side data sources. With a live API configured, the device asks it for
    everything in one request (trains included) instead of polling CTA itself."""
    prov = {k: v for k, v in providers.items() if k != "live"}
    want = dict(providers.get("live") or {})
    if app.live.url and (want or "cta" in prov):
        if "cta" in prov:
            want["cta"] = {"key": prov["cta"].get("key", ""), "mapids": prov["cta"].get("mapids", [])}
        prov["live"] = {"url": app.live.url.rstrip("/") + "/live", "token": app.live.token,
                        "poll": app.live.poll_seconds, "body": json.dumps(want, separators=(",", ":"))}
    return prov


def write_outputs(app: AppConfig, result: BuildResult, out: Path, key: bytes | None, *,
                  previews: bool = False) -> dict:
    """display.bin (encrypted), status.json, and the public web page: index.html with
    public/<page>.png (result.public). With previews=True, also the private PNGs: never in CI."""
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
        "public_pages": [p.id for p in result.public.pages] if result.public else [],
    }
    if result.public is None:
        log.warning("no public render (BuildResult.public): the public page will have no images")
    else:
        (out / "public").mkdir(exist_ok=True)
        for p in result.public.pages:
            p.preview.save(out / "public" / f"{p.id}.png", optimize=True)
    (out / "index.html").write_bytes(SITE_TEMPLATE.read_bytes())
    (out / "status.json").write_text(json.dumps(status, indent=2))  # last: the page reads it to find the images
    if previews:
        for p in result.pages:
            p.preview.save(out / f"preview-{p.id}.png")
            p.base.save(out / f"base-{p.id}.png")
    return status
