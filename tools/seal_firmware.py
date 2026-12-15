#!/usr/bin/env python3
"""Seal a firmware build for over-the-air updates (the display checks it: firmware/src/ota.cpp).

    python tools/seal_firmware.py encrypt <firmware.bin> <build number> <body>   # needs DISPLAY_KEY
    python tools/seal_firmware.py sign <body> <build number> <out dir>        # needs FIRMWARE_SIGNING_KEY
    python tools/seal_firmware.py --new-key     # once: make the signing key pair

Two steps, so the firmware leaves the build machine already encrypted and the signing
machine never needs the display key. `sign` writes firmware.bin (sealed) and
firmware.ver (the build number, as text). Sealed:

    "KFW2" | signature[64] | nonce[12] | AES-256-GCM(build u64le | firmware, aad="KFW2") | tag[16]

- Encrypted with DISPLAY_KEY, because the firmware has that key compiled in: the file
  is public, its contents aren't.
- Signed (ECDSA P-256 over SHA-256 of everything after the signature) with
  FIRMWARE_SIGNING_KEY, which only the firmware workflow can use. The display holds just
  the public key (firmware/include/firmware_key.h), which can check a signature but not
  make one. So even someone who has the display key (it's used by every page build, and
  it's in the display's flash) can't produce firmware the display will install.
- The build number is inside both, so an old build can't be replayed as a new one.

Needs only the `cryptography` package, so the firmware workflow can run it on its own.
"""
import os
import struct
import sys
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

MAGIC = b"KFW2"
ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / "firmware" / "include" / "firmware_key.h"


def key_from_env(name: str, size: int) -> bytes:
    v = os.environ.get(name, "").strip()
    if len(v) != 2 * size:
        raise SystemExit(f"{name} is not set (or isn't {2 * size} hex characters)")
    return bytes.fromhex(v)


def encrypt(firmware: bytes, build: int, display_key: bytes) -> bytes:
    """"KFW2" | nonce | AES-256-GCM(build u64le | firmware) | tag: the part the signature covers."""
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(display_key).encrypt(nonce, struct.pack("<Q", build) + firmware, MAGIC)


def sign(body: bytes, signing: ec.EllipticCurvePrivateKey) -> bytes:
    if body[:4] != MAGIC:
        raise SystemExit("not an encrypted firmware body (seal_firmware.py encrypt)")
    r, s = decode_dss_signature(signing.sign(body, ec.ECDSA(hashes.SHA256())))
    return MAGIC + r.to_bytes(32, "big") + s.to_bytes(32, "big") + body[4:]


def seal(firmware: bytes, build: int, display_key: bytes, signing: ec.EllipticCurvePrivateKey) -> bytes:
    return sign(encrypt(firmware, build, display_key), signing)


def new_key() -> None:
    """A fresh key pair: the private half to .env (and the GitHub secret), the public half
    into the firmware. Firmware signed with an older key won't install after this."""
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    rows = ",\n".join("    " + ", ".join(f"0x{b:02x}" for b in pub[i:i + 13]) for i in range(0, 65, 13))
    HEADER.write_text(
        "// Public half of FIRMWARE_SIGNING_KEY (tools/seal_firmware.py --new-key). Public on purpose:\n"
        "// it can check a firmware signature, not make one.\n"
        "#pragma once\n#include <stdint.h>\n\n"
        f"static const uint8_t FIRMWARE_PUBLIC_KEY[65] = {{\n{rows}}};\n")
    env = ROOT / ".env"
    text = env.read_text() if env.exists() else ""
    lines = [ln for ln in text.splitlines() if not ln.startswith("FIRMWARE_SIGNING_KEY=")]
    secret = f"{priv.private_numbers().private_value:064x}"
    env.write_text("\n".join(lines + [f"FIRMWARE_SIGNING_KEY={secret}"]) + "\n")
    print(f"Wrote {HEADER.relative_to(ROOT)} and FIRMWARE_SIGNING_KEY in .env.")
    print("Add it to GitHub:  grep ^FIRMWARE_SIGNING_KEY= .env | cut -d= -f2 | gh secret set FIRMWARE_SIGNING_KEY")


def main() -> None:
    cmd = sys.argv[1:2]
    if cmd == ["--new-key"]:
        return new_key()
    if cmd == ["encrypt"]:
        src, build, dst = Path(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
        dst.write_bytes(encrypt(src.read_bytes(), build, key_from_env("DISPLAY_KEY", 32)))
        return print(f"encrypted firmware {build}: {src.stat().st_size} bytes -> {dst}")
    if cmd == ["sign"]:
        src, build, out = Path(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
        signing = ec.derive_private_key(int.from_bytes(key_from_env("FIRMWARE_SIGNING_KEY", 32), "big"),
                                        ec.SECP256R1())
        out.mkdir(parents=True, exist_ok=True)
        (out / "firmware.bin").write_bytes(sign(src.read_bytes(), signing))
        (out / "firmware.ver").write_text(f"{build}\n")
        return print(f"signed firmware {build} -> {out}/firmware.bin")
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
