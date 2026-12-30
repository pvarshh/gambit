"""CLI behaviour via main(), local backend end-to-end in tmp_path."""

import json

import httpx

import pytest

from gambit import cli
from gambit.errors import ManifestError


def _patch_client(monkeypatch, fake):
    real_make_client = cli.make_client

    def fake_make_client(token=None, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake.handler)
        return real_make_client(token, **kwargs)

    monkeypatch.setattr(cli, "make_client", fake_make_client)


def test_put_get_ls_estimate_local(tmp_path, capsys):
    src = tmp_path / "hello.bin"
    src.write_bytes(b"slardbert was here " * 40)
    manifest = tmp_path / "hello.bin.gambit.json"

    assert cli.main(["put", str(src), "--backend", "local", "--out", str(manifest)]) == 0
    assert manifest.exists()
    assert (tmp_path / "hello.bin.gambit.pgn").exists()

    assert cli.main(["ls", str(manifest)]) == 0
    ls_out = capsys.readouterr().out
    assert "local" in ls_out and "games" in ls_out

    back = tmp_path / "recovered.bin"
    assert cli.main(["get", str(manifest), "-o", str(back)]) == 0
    assert back.read_bytes() == src.read_bytes()
    assert "checksums verified" in capsys.readouterr().out

    assert cli.main(["estimate", str(src)]) == 0
    est = capsys.readouterr().out
    assert "bits/move" in est and "requests" in est


def test_put_import_and_get(tmp_path, monkeypatch, fake_lichess):
    monkeypatch.setenv("GAMBIT_LICHESS_TOKEN", "test-token")
    _patch_client(monkeypatch, fake_lichess)
    src = tmp_path / "f.bin"
    src.write_bytes(b"import backend flow " * 10)
    manifest = tmp_path / "f.bin.gambit.json"

    assert cli.main(["put", str(src), "--backend", "import", "--out", str(manifest)]) == 0
    m = json.loads(manifest.read_text())
    assert m["backend"] == "import"
    assert len(m["refs"]["game_ids"]) == m["games"]

    out = tmp_path / "back.bin"
    assert cli.main(["get", str(manifest), "-o", str(out)]) == 0
    assert out.read_bytes() == src.read_bytes()


def test_get_encrypted_requires_password(tmp_path):
    src = tmp_path / "sec.bin"
    src.write_bytes(b"top secret " * 30)
    manifest = tmp_path / "sec.bin.gambit.json"
    assert cli.main(["put", str(src), "--password", "hunter2", "--out", str(manifest)]) == 0
    out = tmp_path / "out.bin"
    assert cli.main(["get", str(manifest), "-o", str(out)]) == 1  # no password given
    assert not out.exists()
    assert cli.main(["get", str(manifest), "-o", str(out), "--password", "hunter2"]) == 0
    assert out.read_bytes() == src.read_bytes()


def test_get_wrong_password_fails(tmp_path):
    src = tmp_path / "sec.bin"
    src.write_bytes(b"secret " * 30)
    manifest = tmp_path / "sec.bin.gambit.json"
    assert cli.main(["put", str(src), "--password", "right", "--out", str(manifest)]) == 0
    out = tmp_path / "out.bin"
    assert cli.main(["get", str(manifest), "-o", str(out), "--password", "wrong"]) == 1
    assert not out.exists()


def test_put_studies_env_pool(tmp_path, monkeypatch, fake_lichess):
    monkeypatch.setenv("GAMBIT_LICHESS_TOKEN", "test-token")
    monkeypatch.setenv("GAMBIT_LICHESS_STUDY", "stua,stub")
    _patch_client(monkeypatch, fake_lichess)
    src = tmp_path / "f.bin"
    src.write_bytes(b"study flow " * 10)
    manifest = tmp_path / "f.bin.gambit.json"
    assert cli.main(["put", str(src), "--backend", "study", "--out", str(manifest)]) == 0
    m = json.loads(manifest.read_text())
    assert m["backend"] == "study"
    assert m["refs"]["studies"][0]["study_id"] == "stua"


def test_get_from_bare_study_id(tmp_path, monkeypatch, fake_lichess):
    monkeypatch.setenv("GAMBIT_LICHESS_TOKEN", "test-token")
    _patch_client(monkeypatch, fake_lichess)
    src = tmp_path / "tiny.bin"
    src.write_bytes(b"tiny")
    manifest = tmp_path / "tiny.bin.gambit.json"
    assert cli.main(["put", str(src), "--backend", "study", "--out", str(manifest)]) == 0
    sid = json.loads(manifest.read_text())["refs"]["studies"][0]["study_id"]

    out = tmp_path / "tiny.back"
    assert cli.main(["get", sid, "-o", str(out)]) == 0
    assert out.read_bytes() == src.read_bytes()


def test_manifest_not_gambit(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"tool": "other"}))
    assert cli.main(["ls", str(bad)]) == 1


def test_missing_token_is_error(tmp_path, monkeypatch):
    monkeypatch.delenv("GAMBIT_LICHESS_TOKEN", raising=False)
    src = tmp_path / "f.bin"
    src.write_bytes(b"x")
    assert cli.main(["put", str(src), "--backend", "study"]) == 1


def test_import_backend_needs_no_token(tmp_path, monkeypatch, fake_lichess):
    monkeypatch.delenv("GAMBIT_LICHESS_TOKEN", raising=False)
    _patch_client(monkeypatch, fake_lichess)
    src = tmp_path / "f.bin"
    src.write_bytes(b"anonymous import " * 5)
    manifest = tmp_path / "f.bin.gambit.json"
    assert cli.main(["put", str(src), "--backend", "import", "--out", str(manifest)]) == 0
    out = tmp_path / "back.bin"
    assert cli.main(["get", str(manifest), "-o", str(out)]) == 0
    assert out.read_bytes() == src.read_bytes()
