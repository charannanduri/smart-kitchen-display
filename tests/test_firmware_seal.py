"""Sealed firmware: the display's checks (firmware/src/ota.cpp), done in Python on the same
bytes. A genuine build passes; a wrong signing key, any changed byte, a wrong display key,
and an old build relabelled as new are all refused.

    .venv/bin/python tests/test_firmware_seal.py
"""
import os
import struct
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from seal_firmware import MAGIC, seal  # noqa: E402


def install(file: bytes, published_build: int, display_key: bytes, public: ec.EllipticCurvePublicKey) -> bytes:
    """What ota::update() does with a download: returns the firmware, or raises."""
    if published_build <= CURRENT:
        raise ValueError("up to date")
    if len(file) < 4 + 64 + 12 + 8 + 16 or file[:4] != MAGIC:
        raise ValueError("not a signed firmware image")
    sig, body = file[4:68], file[68:]
    sig_der = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
    public.verify(sig_der, MAGIC + body, ec.ECDSA(hashes.SHA256()))  # signed message: "KFW2" | body
    plain = AESGCM(display_key).decrypt(body[:12], body[12:], MAGIC)
    (inside,) = struct.unpack("<Q", plain[:8])
    if inside != published_build:
        raise ValueError("version mismatch")
    return plain[8:]


def refused(*args) -> bool:
    try:
        install(*args)
    except (InvalidSignature, InvalidTag, ValueError):
        return True
    return False


CURRENT = 1_000


def test_seal() -> None:
    firmware = os.urandom(50_000)
    display_key, other_key = os.urandom(32), os.urandom(32)
    signing, stranger = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    public = signing.public_key()

    good = seal(firmware, 2_000, display_key, signing)
    assert install(good, 2_000, display_key, public) == firmware, "a genuine build must install"

    # Someone with the display key (it's in every page build) but not the signing key:
    assert refused(seal(firmware, 2_000, display_key, stranger), 2_000, display_key, public)
    # Any changed byte, anywhere after the magic:
    for at in (4, 40, 70, 80, 25_000, len(good) - 1):
        bad = bytearray(good)
        bad[at] ^= 1
        assert refused(bytes(bad), 2_000, display_key, public), f"a flipped byte at {at} got through"
    # Signed, but for another display:
    assert refused(good, 2_000, other_key, public)
    # A genuine old build replayed with a newer number on firmware.ver:
    old = seal(firmware, 1_500, display_key, signing)
    assert refused(old, 3_000, display_key, public)
    # Not newer than what's running:
    assert refused(seal(firmware, 900, display_key, signing), 900, display_key, public)
    # The previous, unsigned format:
    assert refused(b"KFW1" + good[68:], 2_000, display_key, public)
    print("ok: genuine firmware installs; wrong signer, tampering, wrong display, replays and unsigned files are refused")


if __name__ == "__main__":
    test_seal()
