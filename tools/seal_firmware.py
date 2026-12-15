#!/usr/bin/env python3
"""Encrypt a firmware build for over-the-air updates (the device checks for it; see firmware/src/ota.cpp).

    python tools/seal_firmware.py <firmware.bin> <version> <out dir>

Writes firmware.bin (sealed) and firmware.ver (the version, as text). Sealed:
"KFW1" | nonce[12] | AES-256-GCM(version as 8 bytes LE + firmware) | tag[16], with DISPLAY_KEY.
Only a display holding that key can read it, and it installs nothing that fails the check,
so publishing it is safe even though it contains the key's own build.
"""
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kitchen.payload import encrypt, parse_key  # noqa: E402

MAGIC = b"KFW1"


def main() -> None:
    src, version, out = Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3])
    key = parse_key(os.environ.get("DISPLAY_KEY"))
    if key is None:
        raise SystemExit("DISPLAY_KEY is not set")
    out.mkdir(parents=True, exist_ok=True)
    plain = struct.pack("<Q", version) + src.read_bytes()
    (out / "firmware.bin").write_bytes(MAGIC + encrypt(key, plain, MAGIC))
    (out / "firmware.ver").write_text(f"{version}\n")
    print(f"sealed firmware {version}: {len(plain) - 8} bytes -> {out}/firmware.bin")


if __name__ == "__main__":
    main()
