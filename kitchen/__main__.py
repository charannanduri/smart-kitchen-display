"""Command line: python -m kitchen <command>

  build    Render everything and write site/ (display.bin + status.json + the public
           web page: index.html and public/*.png, without private tiles [+ previews])
  preview  Render and write PNG previews to preview/ (what the panel will show)
  serve    Local server: device can point at http://<this-mac>:8765/display.bin
  modules  List available module types and their options
  inspect  Decrypt a display.bin and summarise it
  keygen   Print a new random display key
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import secrets
import shlex
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREVIEW_SENSORS = {"in_temp": "70°", "in_rh": "41%", "batt": "100%"}



LINK = re.compile(r"\b((?:https?|webcals?)://[^/\s'\"<>]+)[^\s'\"<>]*")


class RedactLinks(logging.Filter):
    """Cut every link in a log line down to its site: build logs are public in a public
    repository, and GitHub hides a secret only as written, not a link made from one
    (a webcal:// calendar fetched as https://, or an API key in a query string)."""

    def filter(self, record: logging.LogRecord) -> bool:
        text = record.getMessage()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        record.msg, record.args = LINK.sub(r"\1/…", text), None
        if record.exc_text:
            record.exc_text = LINK.sub(r"\1/…", record.exc_text)
        return True

def _setup(args):
    from . import config, registry
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    for h in logging.getLogger().handlers:
        h.addFilter(RedactLinks())
    registry.load_builtin()
    registry.load_plugins(ROOT / "plugins")
    cfg_path = Path(args.config)
    app = config.load(cfg_path)
    return app


def _now(app, at: str | None):
    if at:
        return datetime.fromisoformat(at).replace(tzinfo=app.tz)
    return datetime.now(app.tz)


async def _build(app, now, *, public: bool = True):
    from .build import fetch_all, instantiate, render_pages
    from .fetch import StateStore
    from .payload import parse_key
    key = parse_key(os.environ.get("DISPLAY_KEY"))
    store = StateStore(ROOT / ".cache" / "state.bin", key)
    modules = instantiate(app)
    results = await fetch_all(app, modules, store, now)
    store.save()
    result = render_pages(app, modules, results, now, PREVIEW_SENSORS)
    if public:  # the public web page: same data, private tiles left out, no device sensors
        result.public = render_pages(app, modules, results, now, public=True)
    return result, key


def cmd_build(args):
    from .build import write_outputs
    app = _setup(args)
    t0 = time.perf_counter()
    result, key = asyncio.run(_build(app, _now(app, args.at)))
    if key is None and not args.allow_plaintext:
        raise SystemExit("DISPLAY_KEY is not set. Set it (python -m kitchen keygen) or pass --allow-plaintext.")
    status = write_outputs(app, result, Path(args.out), key, previews=args.previews)
    for mid, err in result.errors.items():
        logging.warning("module %s: %s", mid, err)
    logging.info("built %d pages (%d public), %d bytes in %.1fs -> %s", status["pages"],
                 len(status["public_pages"]), status["bytes"], time.perf_counter() - t0, args.out)


def cmd_preview(args):
    from .build import write_outputs
    app = _setup(args)
    result, key = asyncio.run(_build(app, _now(app, args.at)))
    out = Path(args.out)
    write_outputs(app, result, out, key, previews=True)
    for p in result.pages:
        print(out / f"preview-{p.id}.png")
    print(f"public page: python -m http.server -d {shlex.quote(str(out))} 8000, then http://localhost:8000/")


def cmd_serve(args):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from .build import manifest_and_blob
    from .payload import seal
    app = _setup(args)
    cache: dict = {"at": 0, "payload": b"", "result": None}

    def current():
        if time.time() - cache["at"] > args.ttl:
            result, key = asyncio.run(_build(app, datetime.now(app.tz), public=False))
            m, blob = manifest_and_blob(app, result)
            cache.update(at=time.time(), payload=seal(m, blob, key), result=result)
        return cache

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                c = current()
                if self.path.startswith("/display.bin"):
                    body, ctype = c["payload"], "application/octet-stream"
                elif self.path.startswith("/preview/"):
                    import io
                    pid = self.path.rsplit("/", 1)[-1].removesuffix(".png")
                    page = next((p for p in c["result"].pages if p.id == pid), None)
                    if page is None:
                        self.send_error(404); return
                    buf = io.BytesIO(); page.preview.save(buf, "PNG")
                    body, ctype = buf.getvalue(), "image/png"
                else:
                    links = "".join(f'<p><img src="/preview/{p.id}.png" style="border:1px solid #ccc"></p>'
                                    for p in c["result"].pages)
                    body, ctype = f"<html><body style='font-family:sans-serif'>{links}</body></html>".encode(), "text/html"
                etag = f'"{hash(body) & 0xffffffff:x}"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304); self.end_headers(); return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", etag)
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:  # noqa: BLE001
                logging.exception("serve error")
                self.send_error(500, str(e))

    srv = ThreadingHTTPServer(("0.0.0.0", args.port), H)
    print(f"serving on http://0.0.0.0:{args.port}/  (device URL: http://<this-host>:{args.port}/display.bin)")
    srv.serve_forever()


def cmd_modules(args):
    from . import registry
    registry.load_builtin()
    registry.load_plugins(ROOT / "plugins")
    for name, cls in sorted(registry.REGISTRY.items()):
        doc = (cls.__doc__ or "").strip().splitlines()[0] if cls.__doc__ else ""
        print(f"\n{name}  —  {doc}")
        for fname, f in cls.Options.model_fields.items():
            default = "required" if f.is_required() else repr(f.default)
            print(f"    {fname:<22} {default:<28} {f.description or ''}")


def cmd_inspect(args):
    from .payload import open_, parse_key
    data = Path(args.file).read_bytes()
    m, blob = open_(data, parse_key(os.environ.get("DISPLAY_KEY")))
    m["fonts"] = {k: f"{len(v['g'])} glyphs" for k, v in m["fonts"].items()}
    if "prov" in m:
        for p in m["prov"].values():
            if "key" in p:
                p["key"] = "***"
    print(json.dumps(m, indent=1)[:6000])
    print(f"\nblob: {len(blob)} bytes")


def cmd_keygen(args):
    print(secrets.token_hex(32))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kitchen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", "--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--out", default=str(ROOT / "site"))
    b.add_argument("--previews", action="store_true", help="also write PNG previews (never in CI: Pages is public)")
    b.add_argument("--allow-plaintext", action="store_true"); b.add_argument("--at", help="render as if at ISO time")
    b.set_defaults(fn=cmd_build)
    p = sub.add_parser("preview"); p.add_argument("--out", default=str(ROOT / "preview")); p.add_argument("--at")
    p.set_defaults(fn=cmd_preview)
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8765)
    s.add_argument("--ttl", type=int, default=60, help="seconds to reuse a build"); s.set_defaults(fn=cmd_serve)
    sub.add_parser("modules").set_defaults(fn=cmd_modules)
    i = sub.add_parser("inspect"); i.add_argument("file"); i.set_defaults(fn=cmd_inspect)
    sub.add_parser("keygen").set_defaults(fn=cmd_keygen)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
