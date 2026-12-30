"""GMBT container framing, AES-256-GCM encryption, manifest verification."""

import pytest

from gambit import container
from gambit.errors import ContainerError, CryptoError, ManifestError

cryptography = pytest.importorskip("cryptography", reason="crypto extra not installed")


def test_pack_parse_roundtrip():
    payload = b"some payload \x00\xff bytes"
    blob = container.container_pack(payload)
    assert blob[:4] == b"GMBT"
    assert blob[4] == 1
    assert len(blob) == 13 + len(payload)
    assert container.container_parse(blob) == payload


def test_parse_bad_magic():
    with pytest.raises(ContainerError):
        container.container_parse(b"XXXX" + bytes(9))


def test_parse_truncated():
    with pytest.raises(ContainerError):
        container.container_parse(b"GMBT\x01")


def test_parse_bad_version():
    blob = b"GMBT\x02" + (5).to_bytes(8, "big") + b"hello"
    with pytest.raises(ContainerError):
        container.container_parse(blob)


def test_encrypt_decrypt_roundtrip():
    payload = b"attack at dawn " * 1000  # 15000 bytes -> one 65536-chunk
    blob = container.encrypt_payload(payload, "pw")
    assert len(blob) == 16 + (4 + 12 + len(payload) + 16)
    assert container.decrypt_payload(blob, "pw") == payload


def test_encrypt_empty_payload():
    blob = container.encrypt_payload(b"", "pw")
    assert len(blob) == 16
    assert container.decrypt_payload(blob, "pw") == b""


def test_encrypt_chunked_framing():
    payload = bytes(range(256)) * 512  # 128 KiB -> two chunks + tail
    blob = container.encrypt_payload(payload, "pw", chunk_size=65536)
    assert container.decrypt_payload(blob, "pw") == payload


def test_wrong_password_fails():
    blob = container.encrypt_payload(b"secret", "right")
    with pytest.raises(CryptoError):
        container.decrypt_payload(blob, "wrong")


def test_tampered_ciphertext_fails():
    blob = bytearray(container.encrypt_payload(b"secret body", "pw"))
    blob[-3] ^= 0x40
    with pytest.raises(CryptoError):
        container.decrypt_payload(bytes(blob), "pw")


def test_manifest_chunk_verification_detects_corruption():
    payload = bytes(1024) + b"x" * 100
    manifest = container.build_manifest(
        backend="local",
        refs={},
        source_name="f.bin",
        payload=payload,
        encrypted=False,
        container_bytes=13 + len(payload),
        chunk_size=512,
        stats={"games": 1, "moves": 10},
    )
    container.verify_payload(payload, manifest)  # ok
    corrupt = bytearray(payload)
    corrupt[600] ^= 0xFF
    with pytest.raises(ManifestError):
        container.verify_payload(bytes(corrupt), manifest)


def test_verify_detects_wrong_size():
    payload = b"0123456789"
    manifest = container.build_manifest(
        backend="local", refs={}, source_name="f", payload=payload,
        encrypted=False, container_bytes=23, chunk_size=4, stats={},
    )
    with pytest.raises(ManifestError):
        container.verify_payload(payload[:-1], manifest)


def test_manifest_shape():
    manifest = container.build_manifest(
        backend="import", refs={"game_ids": ["abc"]}, source_name="f.bin",
        payload=b"data", encrypted=False, container_bytes=17, chunk_size=65536,
        stats={"games": 2, "moves": 30},
    )
    assert manifest["tool"] == "gambit"
    assert manifest["backend"] == "import"
    assert manifest["games"] == 2 and manifest["moves"] == 30
    assert manifest["chunks"][0]["size"] == 4
    assert "kdf" not in manifest
