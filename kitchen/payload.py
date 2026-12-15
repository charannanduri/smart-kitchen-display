"""The device payload: one file holding every page, glyph atlas and live widget.

    file      = "KDP1" | nonce[12] | AES-256-GCM(plain, aad="KDP1") | tag[16]
                (or "KDP0" | plain, when no key is configured — local testing only)
    plain     = "KDPL" | u32le manifest_len | manifest (UTF-8 JSON) | blob
    blob      = bitmaps and glyphs; the manifest refers to them by [offset, length]

GCM authenticates as well as encrypts, so the device can fetch over any transport
(even plain HTTP) and still only ever draws frames that came from your server.
"""
from __future__ import annotations

import json
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC_ENC = b"KDP1"
MAGIC_PLAIN = b"KDP0"


def encrypt(key: bytes, data: bytes, aad: bytes) -> bytes:
    """nonce[12] | AES-256-GCM(data) | tag[16]"""
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, data, aad)


def decrypt(key: bytes, data: bytes, aad: bytes) -> bytes:
    return AESGCM(key).decrypt(data[:12], data[12:], aad)


def seal(manifest: dict, blob: bytes, key: bytes | None) -> bytes:
    m = json.dumps(manifest, separators=(",", ":"), ensure_ascii=False).encode()
    plain = b"KDPL" + struct.pack("<I", len(m)) + m + blob
    return MAGIC_PLAIN + plain if key is None else MAGIC_ENC + encrypt(key, plain, MAGIC_ENC)


def open_(data: bytes, key: bytes | None) -> tuple[dict, bytes]:
    """Inverse of seal(); used by tests and `kitchen inspect`."""
    if data[:4] == MAGIC_ENC:
        if key is None:
            raise ValueError("payload is encrypted; need the display key")
        plain = decrypt(key, data[4:], MAGIC_ENC)
    elif data[:4] == MAGIC_PLAIN:
        plain = data[4:]
    else:
        raise ValueError("not a kitchen display payload")
    assert plain[:4] == b"KDPL"
    (n,) = struct.unpack("<I", plain[4:8])
    return json.loads(plain[8:8 + n]), plain[8 + n:]


def parse_key(hex_key: str | None) -> bytes | None:
    if not hex_key:
        return None
    k = bytes.fromhex(hex_key.strip())
    if len(k) != 32:
        raise SystemExit("DISPLAY_KEY must be 64 hex characters (32 bytes)")
    return k
