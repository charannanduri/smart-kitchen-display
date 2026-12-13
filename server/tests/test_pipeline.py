"""End-to-end: build with demo data, encrypt, then decode like the device and compare pixels.

    cd server && python -m pytest -q        (or: python tests/test_pipeline.py)
"""
from __future__ import annotations

import asyncio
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
from kitchen.fetch import StateStore  # noqa: E402
from kitchen.payload import seal  # noqa: E402

from device_sim import Device  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SENSORS = {"in_temp": "70°", "in_rh": "41%", "batt": "100%"}


def build(now=None):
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
    test_wrong_key_rejected()
    print("ok: device simulation matches the preview pixel-for-pixel; wrong keys are rejected")
