"""Hour-by-hour text: the device switches forecast sentences on time by itself, so the
screen stays right even when a build is hours old.

    python tests/test_timed.py
"""
from __future__ import annotations

import secrets
import sys
from datetime import datetime
from pathlib import Path

from PIL import ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_pipeline as tp  # noqa: E402  (shares its build and device simulation)

from kitchen.render.canvas import Canvas  # noqa: E402


def test_timed_text():
    app, result, now = tp.build()
    timed = [(i, w) for i, p in enumerate(result.pages) for w in p.widgets
             if isinstance(w, tp.LiveText) and len(w.steps) > 1]
    assert timed, "the build has no hour-by-hour text"
    key = secrets.token_bytes(32)
    manifest, blob = tp.manifest_and_blob(app, result)
    dev = tp.Device(tp.seal(manifest, blob, key), key)
    for i, w in timed:
        page, b = result.pages[i], w.box
        crop = (b.x, b.y, b.x + b.w, b.y + b.h)
        t = datetime.fromtimestamp(w.steps[1][0], app.tz)        # the first change
        server = Canvas(page.base.width, page.base.height)
        server.image.paste(page.base.convert("L"))
        result.live.preview(server, [w], t, tp.SENSORS)
        device = dev.page_image(i, t, tp.SENSORS).convert("L").crop(crop)
        assert not ImageChops.difference(device, server.image.crop(crop)).getbbox(), \
            f"device and server disagree on {w.steps[1][1]!r}"
        before = dev.page_image(i, now, tp.SENSORS).convert("L").crop(crop)
        assert ImageChops.difference(device, before).getbbox(), f"{w.steps[1][1]!r} wasn't drawn"


if __name__ == "__main__":
    test_timed_text()
    print("ok: the device switches hour-by-hour text on time, exactly as the server draws it")
