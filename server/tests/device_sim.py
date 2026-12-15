"""A Python port of the firmware renderer (firmware/src/render.cpp + payload.cpp).

It reads nothing but the payload bytes, exactly like the device does, so comparing
its output with the server's preview proves the wire format, offsets and bit packing.
"""
from __future__ import annotations

import time as _time
from datetime import datetime

from PIL import Image

from kitchen.payload import open_

W, H, STRIDE = 800, 480, 100


class Device:
    def __init__(self, data: bytes, key: bytes | None, fresh: dict | None = None):
        """`fresh`: values as the live API returns them, {"wx:temp": ["31°", 1], ...}."""
        self.m, self.blob = open_(data, key)
        self.fonts = self.m["fonts"]
        self.fresh = fresh or {}

    def page_image(self, idx: int, now: datetime, sensors: dict | None = None) -> Image.Image:
        p = self.m["pages"][idx]
        fb = bytearray(self.blob[p["img"]["o"]: p["img"]["o"] + p["img"]["n"]])
        for w in p["live"]:
            self._widget(fb, w, now, sensors or {})
        # 1 = black -> image
        img = Image.frombytes("1", (W, H), bytes(b ^ 0xFF for b in fb))
        return img

    # -- framebuffer ops (mirror Framebuffer::*)
    @staticmethod
    def _set(fb, x, y, black):
        if 0 <= x < W and 0 <= y < H:
            i = y * STRIDE + (x >> 3)
            if black:
                fb[i] |= 0x80 >> (x & 7)
            else:
                fb[i] &= ~(0x80 >> (x & 7)) & 0xFF

    def _fill(self, fb, x, y, w, h, black):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self._set(fb, xx, yy, black)

    def _blit(self, fb, x, y, bits, w, h, black):
        stride = (w + 7) // 8
        for r in range(h):
            for c in range(w):
                if bits[r * stride + (c >> 3)] & (0x80 >> (c & 7)):
                    self._set(fb, x + c, y + r, black)

    def _glyph(self, font, ch):
        cp = ord(ch)
        if font["up"] and "a" <= ch <= "z":
            cp -= 32
        return font["g"].get(str(cp)) or font["g"].get(str(ord("?")))

    def _measure(self, font, s):
        return sum(g[0] for g in (self._glyph(font, ch) for ch in s) if g)

    def _text(self, fb, font, x, bl, s, black):
        pen = x
        for ch in s:
            g = self._glyph(font, ch)
            if not g:
                continue
            adv, x0, y0, w, h, off = g
            if w and h:
                self._blit(fb, pen + x0, bl + y0, self.blob[off:], w, h, black)
            pen += adv
        return pen - x

    def _align(self, w, width):
        x, _, bw, _ = w["r"]
        return {"c": x + (bw - width) // 2, "r": x + bw - width}.get(w["al"], x)

    def _widget(self, fb, w, now, sensors):
        from kitchen.live import expand
        x, y, bw, bh = w["r"]
        inv = w.get("inv", 0) == 1
        if w["t"] == "text":
            from kitchen.live import capsule_insets
            fresh = self.fresh.get(w["src"]["k"]) if "src" in w else None
            tries = ([fresh] if fresh else []) + [(w.get("val", ""), w.get("st", 1))]
            for k, (val, strong) in enumerate(tries):  # mirrors textLayout()
                s = expand(w["tpl"], now, sensors, val)
                fname = w["f"] if strong or "f2" not in w else w["f2"]
                pill = w.get("pill", 0) if strong else 0
                width = self._measure(self.fonts[fname], s) + 2 * pill
                if width <= bw or k == len(tries) - 1:
                    break
            self._fill(fb, x, y, bw, bh, inv)
            f = self.fonts[fname]
            px = self._align(w, width)
            if pill:
                for j, inset in enumerate(capsule_insets(bh)):
                    for xx in range(px + inset, px + width - inset):
                        self._set(fb, xx, y + j, not inv)
                self._text(fb, f, px + pill, w["bl"], s, inv)
            else:
                dy = 0 if fname == w["f"] else w.get("dy2", 0)
                self._text(fb, f, px, w["bl"] + dy, s, not inv)
        elif w["t"] == "cd":
            ts = now.timestamp()
            mins = sorted(int((t - ts) // 60) for t in w["times"] if t - ts > -30)
            mins = [m for m in mins if m >= w.get("min", 0)][: w["max"]]
            segs = []
            if not mins:
                segs = [(w["f"], w["empty"])]
            else:
                for i, m in enumerate(mins):
                    f = w["f"] if i == 0 else w["f2"]
                    if i:
                        segs.append((f, w["sep"]))
                    segs.append((f, w["due"] if m <= 0 else str(m)))
                if not (len(mins) == 1 and mins[0] <= 0):
                    segs.append((w["fu"], w["unit"]))
            width = sum(self._measure(self.fonts[f], t) for f, t in segs)
            self._fill(fb, x, y, bw, bh, inv)
            px = self._align(w, width)
            for f, t in segs:
                px += self._text(fb, self.fonts[f], px, w["bl"], t, not inv)
        elif w["t"] == "cycle":
            idx = int(now.timestamp() // w["every"]) % len(w["frames"])
            off, n = w["frames"][idx]
            self._fill(fb, x, y, bw, bh, False)
            self._blit(fb, x, y, self.blob[off:off + n], bw, bh, True)
