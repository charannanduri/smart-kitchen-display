"""End-to-end: build with demo data, encrypt, then decode like the device and compare pixels.

    python tests/test_pipeline.py
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path

from PIL import ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kitchen import config, registry  # noqa: E402
from kitchen.build import fetch_all, instantiate, manifest_and_blob, render_pages  # noqa: E402
from kitchen.config import Live  # noqa: E402
from kitchen.fetch import StateStore  # noqa: E402
from kitchen.live import LiveBar, LiveDot, LiveMap, LiveText, clip_span, draw_map  # noqa: E402
from kitchen.payload import seal  # noqa: E402

from device_sim import Device  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SENSORS = {"in_temp": "70°", "in_rh": "41%", "batt": "100%"}


@functools.cache
def build(now=None):
    """One build (demo data), shared by the tests."""
    os.environ.setdefault("KITCHEN_DEMO", "1")
    registry.load_builtin()
    registry.load_plugins(ROOT / "plugins")
    app = config.load(ROOT / "config.yaml")
    now = now or datetime.now(app.tz)
    modules = instantiate(app)
    store = StateStore(Path("/nonexistent/state.bin"))
    results = asyncio.run(fetch_all(app, modules, store, now))
    return app, render_pages(app, modules, results, now, SENSORS), now


def test_device_matches_preview():
    app, result, now = build()
    key = secrets.token_bytes(32)
    manifest, blob = manifest_and_blob(app, result)
    data = seal(manifest, blob, key)
    assert data[:4] == b"KDP1"
    assert len(data) < 1_500_000, "payload must fit the device's download buffer"
    dev = Device(data, key)
    assert len(dev.m["pages"]) == len(result.pages)
    for i, page in enumerate(result.pages):
        img = dev.page_image(i, now, SENSORS)
        diff = ImageChops.difference(img.convert("L"), page.preview.convert("L")).getbbox()
        assert diff is None, f"page {page.id}: device render differs from preview in {diff}"


def test_status():
    """Every page has the Wi-Fi dot (top right) and the countdown bar (bottom edge), the
    public page neither; the device draws them from its own state."""
    app, result, now = build()
    key = secrets.token_bytes(32)
    manifest, blob = manifest_and_blob(app, result)
    dev = Device(seal(manifest, blob, key), key)
    W, H = app.display.width, app.display.height
    t0 = int(now.timestamp()) // 60 * 60
    for i, page in enumerate(result.pages):
        dot = next(w for w in page.widgets if isinstance(w, LiveDot))
        bar = next(w for w in page.widgets if isinstance(w, LiveBar))
        assert (bar.box.x, bar.box.y, bar.box.w, bar.box.h) == (0, H - 2, W, 2), bar.box
        assert dot.box.x + dot.box.w <= W and dot.box.y >= 0 and dot.box.x >= W - app.display.margin, dot.box
        cx, cy = dot.box.x + dot.box.w // 2 - 1, dot.box.y + dot.box.h // 2 - 1
        pv = page.preview.convert("L")
        assert pv.getpixel((cx, cy)) == 0, "online: a filled dot"
        assert all(pv.getpixel((x, H - 1)) == 0 for x in range(W)), "a build that just arrived: a full bar"
        # offline, 2 of 5 minutes gone: a ring, and the bar 3/5 long
        st = {**SENSORS, "online": "0", "bar": f"{t0},{t0 + 300}"}
        img = dev.page_image(i, datetime.fromtimestamp(t0 + 130, now.tzinfo), st).convert("L")
        assert img.getpixel((cx, cy)) == 255 and img.getpixel((cx, dot.box.y)) == 0, "offline: a ring"
        row = [img.getpixel((x, H - 1)) for x in range(W)]
        assert row == [0] * 480 + [255] * (W - 480), "bar: 3/5 left"
        # once the next pages are due: empty
        img = dev.page_image(i, datetime.fromtimestamp(t0 + 330, now.tzinfo), st).convert("L")
        assert all(img.getpixel((x, H - 1)) == 255 for x in range(W)), "due: an empty bar"
    # the device's state changes those boxes and nothing else
    later = datetime.fromtimestamp(t0 + 200, now.tzinfo)
    for i, page in enumerate(result.pages):
        a = dev.page_image(i, later, SENSORS).convert("L")
        b = dev.page_image(i, later, {**SENSORS, "online": "0", "bar": f"{t0},{t0 + 300}"}).convert("L")
        diff = ImageChops.difference(a, b)
        assert diff.getbbox(), "offline and partway: something must change"
        for w in page.widgets:
            if isinstance(w, (LiveDot, LiveBar)):
                diff.paste(0, (w.box.x, w.box.y, w.box.x + w.box.w, w.box.y + w.box.h))
        assert diff.getbbox() is None, f"page {page.id}: the status changed pixels at {diff.getbbox()}"
    os.environ.setdefault("KITCHEN_DEMO", "1")
    modules = instantiate(app)
    results = asyncio.run(fetch_all(app, modules, StateStore(Path("/nonexistent/state.bin")), now))
    public = render_pages(app, modules, results, now, public=True)
    for page in public.pages:
        assert not any(isinstance(w, (LiveDot, LiveBar)) for w in page.widgets), page.id


def test_live_values():
    """With a live API, the device asks it for the temperature, and a fresh value
    replaces the build's inside that widget's box and nowhere else."""
    app, result, now = build()
    app = app.model_copy(update={"live": Live(url="https://live.example", token="t")})
    key = secrets.token_bytes(32)
    manifest, blob = manifest_and_blob(app, result)
    live = manifest["prov"]["live"]
    assert live["url"] == "https://live.example/live" and "wx" in json.loads(live["body"])
    i, page = next((i, p) for i, p in enumerate(result.pages) if p.id == "home")
    w = next(w for w in page.widgets if isinstance(w, LiveText) and w.source == "wx:temp")
    dev = Device(seal(manifest, blob, key), key, fresh={"wx:temp": ["-4°", 1]})
    diff = ImageChops.difference(dev.page_image(i, now, SENSORS).convert("L"), page.preview.convert("L")).getbbox()
    assert diff, "the fresh temperature wasn't drawn"
    b = w.box
    assert b.x <= diff[0] and b.y <= diff[1] and diff[2] <= b.x + b.w and diff[3] <= b.y + b.h, (diff, b)


def _map_page(result):
    i, page = next((i, p) for i, p in enumerate(result.pages) if any(isinstance(w, LiveMap) for w in p.widgets))
    return i, page, [w for w in page.widgets if isinstance(w, LiveMap)]


def _trains_across(w: LiveMap, n: int = 48) -> list[list]:
    """Positions spread over a map widget and just past its edges and corners, in every heading."""
    lat0, lon0, sx, sy = w.proj
    out = []
    for k in range(n):
        fx, fy = (k * 37 % n) / (n - 1) * 1.1 - 0.05, (k * 11 % n) / (n - 1) * 1.1 - 0.05
        out.append([round(lat0 - fy * w.box.h * 65536 / sy), round(lon0 + fx * w.box.w * 65536 / sx),
                    k * 360 // n, w.routes[k % len(w.routes)][0]])
    return out


def test_train_map():
    """Train markers: the device draws fresh positions exactly as the server would, only
    inside the map, and drops the build's positions once they're 10 minutes old."""
    from kitchen.render.canvas import Canvas

    app, result, now = build()
    key = secrets.token_bytes(32)
    manifest, blob = manifest_and_blob(app, result)
    data = seal(manifest, blob, key)
    i, page, maps = _map_page(result)
    fresh = [p for w in maps for p in _trains_across(w)]
    img = Device(data, key, positions=fresh).page_image(i, now, SENSORS)
    # the server's twin (kitchen.live.draw_map) agrees pixel for pixel, clipping included
    pv = Canvas(800, 480)
    pv.image.paste(page.preview.convert("L"))
    for w in maps:
        draw_map(w, pv.image, result.live.fonts[w.font] if w.font else None, fresh)
    diff = ImageChops.difference(img.convert("L"), pv.to_1bit().convert("L")).getbbox()
    assert diff is None, f"device and server disagree about train markers in {diff}"
    # markers change pixels inside the maps and nowhere else
    empty = Device(data, key, positions=[]).page_image(i, now, SENSORS)
    diff = ImageChops.difference(img.convert("L"), empty.convert("L")).getbbox()
    assert diff, "no train was drawn"
    for w in maps:
        b = w.box
        mask = ImageChops.difference(img.convert("L"), empty.convert("L")).crop((b.x, b.y, b.r, b.b))
        assert mask.getbbox(), f"no train drawn on the map at {b}"
    union = [min(w.box.x for w in maps), min(w.box.y for w in maps), max(w.box.r for w in maps),
             max(w.box.b for w in maps)]
    assert union[0] <= diff[0] and union[1] <= diff[1] and diff[2] <= union[2] and diff[3] <= union[3], diff
    outside = ImageChops.difference(img.convert("L"), empty.convert("L"))
    for w in maps:  # never on the card's border, corners included
        for yy in range(w.box.y, w.box.b):
            span = clip_span(w.clip, yy) or (0, 0)
            for xx in range(w.box.x, w.box.r):
                if not span[0] <= xx < span[1]:
                    assert outside.getpixel((xx, yy)) == 0, f"marker outside the clip at {(xx, yy)}"
    # without fresh positions: the build's while recent, nothing once they're old
    later = datetime.fromtimestamp(max(w.seen for w in maps) + 601, now.tzinfo)
    stale = Device(data, key).page_image(i, later, SENSORS)
    assert ImageChops.difference(stale.convert("L"), Device(data, key, positions=[]).page_image(
        i, later, SENSORS).convert("L")).getbbox() is None, "old positions are still drawn"


def test_train_positions_requested():
    """With a live API the device asks it for train positions too; without one it polls CTA."""
    app, result, now = build()
    i, page, maps = _map_page(result)
    manifest, _ = manifest_and_blob(app, result)
    if "pos" not in manifest["prov"]:      # no CTA key: nothing to ask for (demo build)
        return
    assert manifest["prov"]["pos"]["rt"] and manifest["prov"]["pos"]["key"]
    app = app.model_copy(update={"live": Live(url="https://live.example", token="t")})
    manifest, _ = manifest_and_blob(app, result)
    body = json.loads(manifest["prov"]["live"]["body"])
    assert body["pos"]["rt"] and body["pos"]["key"], body.keys()


def test_wrong_key_rejected():
    app, result, now = build()
    manifest, blob = manifest_and_blob(app, result)
    data = seal(manifest, blob, secrets.token_bytes(32))
    try:
        Device(data, secrets.token_bytes(32))
    except Exception:
        return
    raise AssertionError("payload decrypted with the wrong key")


if __name__ == "__main__":
    test_device_matches_preview()
    test_status()
    test_live_values()
    test_train_map()
    test_train_positions_requested()
    test_wrong_key_rejected()
    print("ok: device simulation matches the preview pixel-for-pixel; status dot and bar; "
          "live values stay in their boxes; "
          "train markers match and stay on their maps; wrong keys are rejected")
