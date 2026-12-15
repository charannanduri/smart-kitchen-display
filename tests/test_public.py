"""The public web page: same build, private tiles left out.

    python tests/test_public.py

With demo data, renders every page for the device and for the public page and checks
that no private module (calendar, trains, Muse...) is drawn, measured or handed to
another module in the public render, that the public files are written (and the
private previews aren't), and that the device's render is unchanged by the public one.
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
import sys
import tempfile
from datetime import datetime, time, timedelta
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kitchen import config, registry  # noqa: E402
from kitchen.build import SITE_TEMPLATE, fetch_all, instantiate, manifest_and_blob, render_pages, write_outputs  # noqa: E402
from kitchen.fetch import StateStore  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SENSORS = {"in_temp": "70°", "in_rh": "41%", "batt": "100%"}
# Must stay private: they show where you live and go, and what you do.
PERSONAL = {"calendar", "ride", "strava", "agent", "cta_trains", "note"}


@functools.cache
def setup():
    os.environ.setdefault("KITCHEN_DEMO", "1")
    registry.load_builtin()
    registry.load_plugins(ROOT / "plugins")
    return config.load(ROOT / "config.yaml")


@functools.cache
def fetched(now: datetime):
    """One fetch (demo data) per moment, shared by both renders as in a real build."""
    app = setup()
    modules = instantiate(app)
    results = asyncio.run(fetch_all(app, modules, StateStore(Path("/nonexistent/state.bin")), now))
    return app, modules, results


def moments() -> list[datetime]:
    """Now, plus a weekday morning and an evening: some tiles only appear at certain times."""
    app = setup()
    now = datetime.now(app.tz).replace(second=0, microsecond=0)
    day = now.date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return [now, datetime.combine(day, time(7, 40), app.tz), datetime.combine(now.date(), time(17, 30), app.tz)]


class Spy:
    """Records every call into the modules' visible/measure/render while active."""

    def __init__(self, modules):
        self.modules, self.calls = modules, []

    def __enter__(self):
        for mid, m in self.modules.items():
            for name in ("visible", "measure", "render"):
                setattr(m, name, self._wrap(mid, name, getattr(m, name)))
        return self

    def __exit__(self, *exc):
        for m in self.modules.values():
            for name in ("visible", "measure", "render"):
                vars(m).pop(name, None)

    def _wrap(self, mid, name, fn):
        def call(*args, **kw):
            ctx = kw.get("ctx", args[-1] if args else None)
            self.calls.append((mid, name, ctx.public, set(ctx.peers)))
            return fn(*args, **kw)
        return call

    def rendered(self) -> set[str]:
        return {mid for mid, name, _, _ in self.calls if name == "render"}


def snapshot(app, result) -> tuple:
    manifest, blob = manifest_and_blob(app, result)
    return ([(p.id, p.base.tobytes(), p.preview.tobytes()) for p in result.pages],
            json.dumps(manifest, sort_keys=True, default=str), blob)


def test_private_flags():
    setup()
    flagged = {name for name, cls in registry.REGISTRY.items() if cls.private}
    assert PERSONAL <= flagged, f"not marked private: {sorted(PERSONAL - flagged)}"


def test_public_render():
    rendered_private: set[str] = set()
    for now in moments():
        app, modules, results = fetched(now)
        private = {mid for mid, m in modules.items() if m.private}
        assert private, "config has no private modules?"

        with Spy(modules) as spy:
            before = render_pages(app, modules, results, now, SENSORS)
        rendered_private |= spy.rendered() & private

        with Spy(modules) as spy:
            public = render_pages(app, modules, results, now, public=True)
        leaked = {(mid, name) for mid, name, _, _ in spy.calls if mid in private}
        assert not leaked, f"{now:%a %H:%M}: private modules ran in the public render: {sorted(leaked)}"
        assert spy.rendered(), f"{now:%a %H:%M}: the public render drew nothing"
        assert all(pub for _, _, pub, _ in spy.calls), "ctx.public not set in the public render"
        assert not any(peers & private for *_, peers in spy.calls), "private data handed to a public module"
        # every page with a public tile, in order; a page of only personal tiles is left off
        ids = [p.id for p in public.pages]
        assert ids == [p for p in [q.id for q in before.pages] if p in ids] and "home" in ids, ids
        if "trains" in [p.id for p in before.pages]:
            assert "trains" not in ids, "the train map page (all personal) is on the public page"
        for p in public.pages:
            assert p.preview.size == (app.display.width, app.display.height) and p.preview.mode == "1"

        after = render_pages(app, modules, results, now, SENSORS)
        assert snapshot(app, before) == snapshot(app, after), \
            f"{now:%a %H:%M}: the public render changed the device's render"
    assert rendered_private, "no private module was drawn in the device render: the test proves nothing"


def test_public_outputs():
    now = moments()[0]
    app, modules, results = fetched(now)
    result = render_pages(app, modules, results, now, SENSORS)
    result.public = render_pages(app, modules, results, now, public=True)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        status = write_outputs(app, result, out, None)
        ids = [p.id for p in result.public.pages]
        assert status["public_pages"] == ids and json.loads((out / "status.json").read_text()) == status
        for pid in ids:
            with Image.open(out / "public" / f"{pid}.png") as im:
                assert im.mode == "1" and im.size == (app.display.width, app.display.height), (pid, im.mode)
            assert (out / "public" / f"{pid}.png").stat().st_size < 100_000
        html = (out / "index.html").read_text()
        assert html == SITE_TEMPLATE.read_text()
        assert "status.json" in html and "public/" in html
        for ext in ("http://", "https://", 'src="//', 'href="//', "@import", "url("):
            assert ext not in html, f"index.html must be self-contained, found {ext!r}"
        leftovers = sorted(p.name for p in out.iterdir() if p.name.startswith(("preview-", "base-")))
        assert not leftovers, f"private previews written without previews=True: {leftovers}"
        assert sorted(p.name for p in out.iterdir()) == ["display.bin", "index.html", "public", "status.json"]


if __name__ == "__main__":
    test_private_flags()
    test_public_render()
    test_public_outputs()
    print("ok: private modules never run in the public render, the device render is unchanged by it, "
          "and the public page and images are written (private previews aren't)")
