"""GMBT container: framing, optional AES-256-GCM encryption, manifest helpers.

Container layout (unencrypted): magic ``GMBT`` | version byte | u64 big-endian
payload length | payload bytes.

Encrypted payload layout: 16-byte scrypt salt, then per 64 KiB plaintext chunk
a frame of ``u32 ciphertext length | 12-byte nonce | ciphertext+tag``.  The
GCM tag makes each ciphertext 16 bytes longer than its plaintext, so the u32
framing is what tells the decoder the exact byte length of every chunk.
"""

from __future__ import annotations

import hashlib
import os
import struct
from datetime import datetime, timezone

from .errors import ContainerError, CryptoError, ManifestError

MAGIC = b"GMBT"
VERSION = 1
HEADER_LEN = 13
DEFAULT_CHUNK = 65536
SALT_LEN = 16
NONCE_LEN = 12
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1


def container_pack(payload: bytes) -> bytes:
    return MAGIC + bytes((VERSION,)) + struct.pack(">Q", len(payload)) + payload


def container_parse(data: bytes) -> bytes:
    if len(data) < HEADER_LEN:
        raise ContainerError(f"container truncated: {len(data)} < {HEADER_LEN} bytes")
    if bytes(data[:4]) != MAGIC:
        raise ContainerError("bad container magic (expected GMBT)")
    if data[4] != VERSION:
        raise ContainerError(f"unsupported container version {data[4]}")
    (length,) = struct.unpack(">Q", bytes(data[5:HEADER_LEN]))
    payload = bytes(data[HEADER_LEN:])
    if len(payload) < length:
        raise ContainerError(f"container payload truncated: {len(payload)} < {length}")
    return payload[:length]


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise CryptoError(
            "encrypted mode needs the 'cryptography' package: pip install 'gambit[crypto]'"
        ) from None
    return AESGCM


def derive_key(password: str | bytes, salt: bytes) -> bytes:
    if isinstance(password, str):
        password = password.encode("utf-8")
    return hashlib.scrypt(
        password, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32, maxmem=2**26
    )


def encrypt_payload(payload: bytes, password: str | bytes, chunk_size: int = DEFAULT_CHUNK) -> bytes:
    AESGCM = _aesgcm()
    salt = os.urandom(SALT_LEN)
    key = derive_key(password, salt)
    out = bytearray(salt)
    for off in range(0, len(payload), chunk_size):
        chunk = payload[off:off + chunk_size]
        nonce = os.urandom(NONCE_LEN)
        ct = AESGCM(key).encrypt(nonce, chunk, None)
        out += struct.pack(">I", len(ct)) + nonce + ct
    return bytes(out)


def decrypt_payload(blob: bytes, password: str | bytes) -> bytes:
    AESGCM = _aesgcm()
    if len(blob) < SALT_LEN:
        raise ContainerError("encrypted payload truncated (missing salt)")
    salt, rest = bytes(blob[:SALT_LEN]), bytes(blob[SALT_LEN:])
    key = derive_key(password, salt)
    out = bytearray()
    off = 0
    while off < len(rest):
        if off + 4 > len(rest):
            raise ContainerError("encrypted chunk framing truncated")
        (ct_len,) = struct.unpack(">I", rest[off:off + 4])
        off += 4
        if off + NONCE_LEN + ct_len > len(rest):
            raise ContainerError("encrypted chunk framing truncated")
        nonce = bytes(rest[off:off + NONCE_LEN])
        off += NONCE_LEN
        ct = bytes(rest[off:off + ct_len])
        off += ct_len
        try:
            out += AESGCM(key).decrypt(nonce, ct, None)
        except Exception as exc:
            raise CryptoError("decryption failed (wrong password or corrupted chunk)") from exc
    return bytes(out)


def chunk_manifest(payload: bytes, chunk_size: int = DEFAULT_CHUNK) -> list[dict]:
    out = []
    for off in range(0, len(payload), chunk_size):
        chunk = payload[off:off + chunk_size]
        out.append({"size": len(chunk), "sha256": hashlib.sha256(chunk).hexdigest()})
    if not payload:
        out.append({"size": 0, "sha256": hashlib.sha256(b"").hexdigest()})
    return out


def build_manifest(
    *,
    backend: str,
    refs: dict,
    source_name: str,
    payload: bytes,
    encrypted: bool,
    container_bytes: int,
    chunk_size: int,
    stats: dict,
) -> dict:
    manifest = {
        "tool": "gambit",
        "manifest_version": 1,
        "backend": backend,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {
            "name": source_name,
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        },
        "encrypted": encrypted,
        "container_bytes": container_bytes,
        "chunk_size": chunk_size,
        "chunks": chunk_manifest(payload, chunk_size),
        "games": stats.get("games", 0),
        "moves": stats.get("moves", 0),
        "refs": refs,
    }
    if encrypted:
        manifest["kdf"] = {
            "name": "scrypt",
            "n": SCRYPT_N,
            "r": SCRYPT_R,
            "p": SCRYPT_P,
            "salt_location": "first 16 bytes of the container payload",
        }
    return manifest


def verify_payload(payload: bytes, manifest: dict, chunk_size: int | None = None) -> None:
    """Raise ManifestError when ``payload`` does not match the manifest's digests."""
    if chunk_size is None:
        chunk_size = manifest.get("chunk_size", DEFAULT_CHUNK)
    src = manifest.get("source", {})
    want = manifest.get("chunks") or []
    got = chunk_manifest(payload, chunk_size)
    if len(got) != len(want):
        raise ManifestError(f"payload chunk count {len(got)} != manifest {len(want)}")
    for i, (g, e) in enumerate(zip(got, want)):
        if g["sha256"] != e.get("sha256"):
            raise ManifestError(
                f"chunk {i} corrupted: sha256 mismatch "
                f"(manifest {e.get('sha256', '')[:12]}..., got {g['sha256'][:12]}...)"
            )
    if src.get("sha256") and hashlib.sha256(payload).hexdigest() != src["sha256"]:
        raise ManifestError("payload sha256 does not match the manifest")
