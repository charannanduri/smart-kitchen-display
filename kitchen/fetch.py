"""HTTP + a small last-known-good cache so one flaky API never blanks a tile."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .payload import decrypt, encrypt

USER_AGENT = "kitchen-display/1.0 (e-paper dashboard; +https://github.com/)"


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"},
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=True,
    )


async def get(http: httpx.AsyncClient, url: str, *, retries: int = 2, **kw) -> httpx.Response:
    """GET, retrying network errors, 5xx and 429 (not other 4xx), then raising."""
    for attempt in range(retries + 1):
        last = attempt == retries
        try:
            r = await http.get(url, **kw)
        except httpx.TransportError:
            if last:
                raise
        else:
            if last or not (r.status_code >= 500 or r.status_code == 429):
                r.raise_for_status()
                return r
        await asyncio.sleep(0.8 * (attempt + 1))
    raise AssertionError("unreachable")


async def get_json(http: httpx.AsyncClient, url: str, **kw) -> Any:
    return (await get(http, url, **kw)).json()


async def get_text(http: httpx.AsyncClient, url: str, **kw) -> str:
    return (await get(http, url, **kw)).text


class StateStore:
    """Last-good fetch results per module id, optionally encrypted at rest.

    In CI the cache directory is persisted between runs with actions/cache; since
    it can hold calendar entries it is encrypted with the display key.
    """

    def __init__(self, path: Path, key: bytes | None = None):
        self.path, self.key = path, key
        self.data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = self.path.read_bytes()
            self.data = json.loads(decrypt(self.key, raw, b"state") if self.key else raw)
        except Exception:  # missing, from another key, or damaged: start afresh
            self.data = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(self.data, default=str).encode()
        self.path.write_bytes(encrypt(self.key, raw, b"state") if self.key else raw)

    def memo(self, module_id: str) -> dict[str, Any]:
        """A module's own small state, saved with the store."""
        return self.data.setdefault("_memo", {}).setdefault(module_id, {})

    def get(self, key: str) -> tuple[Any, datetime] | None:
        e = self.data.get(key)
        if not e:
            return None
        return e["data"], datetime.fromisoformat(e["at"])

    def put(self, key: str, value: Any) -> None:
        self.data[key] = {"at": datetime.now(timezone.utc).isoformat(), "data": value}
