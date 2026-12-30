"""Backend behaviour against an in-memory Lichess, plus one live smoke test."""

import os

import httpx
import pytest

from gambit import codec, container
from gambit.backends.lichess import (
    LichessImportBackend,
    LichessStudyBackend,
    make_client,
    plan_study_batches,
)
from gambit.errors import BackendError


def _fake_client(fake):
    return make_client(token="test-token", transport=httpx.MockTransport(fake.handler))


def _blob(data: bytes) -> bytes:
    return container.container_pack(data)


def test_import_put_get_roundtrip(fake_lichess, fake_sleep):
    be = LichessImportBackend(_fake_client(fake_lichess), sleep=fake_sleep)
    blob = _blob(b"hello gambit " * 5)
    games = codec.encode(blob)
    refs = be.put(games)
    assert len(refs["game_ids"]) == len(games)
    assert fake_lichess.import_calls == len(games)
    back = be.get(refs)
    assert codec.decode(back) == blob


def test_import_429_backoff_then_success(fake_lichess, fake_sleep):
    fake_lichess.rate_limit_first_n = 2
    be = LichessImportBackend(_fake_client(fake_lichess), sleep=fake_sleep, max_tries=3)
    games = codec.encode(_blob(b"backoff please"))
    refs = be.put(games)
    assert fake_sleep.calls == [60.0, 60.0]
    assert codec.decode(be.get(refs)) == _blob(b"backoff please")


def test_import_429_persists_raises(fake_lichess, fake_sleep):
    fake_lichess.rate_limit_first_n = 10**9
    be = LichessImportBackend(_fake_client(fake_lichess), sleep=fake_sleep, max_tries=2)
    with pytest.raises(BackendError):
        be.put(codec.encode(_blob(b"never gets through")))
    assert len(fake_sleep.calls) == 1


def test_study_batching_chaining_and_roundtrip(fake_lichess, fake_sleep):
    be = LichessStudyBackend(
        _fake_client(fake_lichess), ["s1", "s2", "s3", "s4"],
        max_chapters=2, batch=2, sleep=fake_sleep,
    )
    blob = _blob(b"study backend round trip payload " * 12)
    games = codec.encode(blob)
    assert len(games) >= 3
    refs = be.put(games)
    assert all(entry["games"] <= 2 for entry in refs["studies"])
    assert all(n <= 2 for _, n in fake_lichess.study_batches)
    assert len(refs["studies"]) >= 2
    back = be.get(refs)
    assert codec.decode(back) == blob


def test_study_default_cap_batch_never_exceeds_20(fake_lichess, fake_sleep):
    be = LichessStudyBackend(_fake_client(fake_lichess), ["s1", "s2", "s3", "s4"], sleep=fake_sleep)
    blob = _blob(b"batch cap check " * 40)
    games = codec.encode(blob)
    refs = be.put(games)
    assert all(n <= 20 for _, n in fake_lichess.study_batches)
    assert all(entry["games"] <= 64 for entry in refs["studies"])
    assert codec.decode(be.get(refs)) == blob


def test_study_creates_chained_studies(fake_lichess, fake_sleep):
    be = LichessStudyBackend(
        _fake_client(fake_lichess), [], max_chapters=3, batch=2, sleep=fake_sleep
    )
    payload = b"auto create studies " * 40
    games = codec.encode(_blob(payload))
    refs = be.put(games)
    created = [e for e in refs["studies"] if e["created"]]
    assert len(created) >= 2
    assert len(fake_lichess.created_studies) == len(created)
    for body in fake_lichess.created_studies:
        assert body["visibility"] == "unlisted"
        assert body["computer"] == "nobody"
    assert codec.decode(be.get(refs)) == _blob(payload)


def test_study_pool_then_creation(fake_lichess, fake_sleep):
    be = LichessStudyBackend(
        _fake_client(fake_lichess), ["poolA"], max_chapters=2, batch=2, sleep=fake_sleep
    )
    games = codec.encode(_blob(b"pool then create " * 30))
    refs = be.put(games)
    kinds = [(e["created"], e["games"]) for e in refs["studies"]]
    assert kinds[0] == (False, kinds[0][1])
    assert any(c for c, _ in kinds)
    assert sum(g for _, g in kinds) == len(games)


def test_study_400_rolls_to_next_study(fake_lichess, fake_sleep):
    base_handler = fake_lichess.handler

    def handler(request):
        if request.url.path.endswith("/import-pgn") and request.url.path.split("/")[3] == "s1":
            return httpx.Response(400, text="study is full")
        return base_handler(request)

    client = make_client(token="t", transport=httpx.MockTransport(handler))
    be = LichessStudyBackend(client, ["s1", "s2"], max_chapters=2, batch=2, sleep=fake_sleep)
    payload = b"roll over full study " * 8
    games = codec.encode(_blob(payload))
    refs = be.put(games)
    assert refs["studies"][0]["games"] == 0
    assert refs["studies"][1]["games"] > 0
    assert codec.decode(be.get(refs)) == _blob(payload)


def test_local_backend_roundtrip(tmp_path):
    from gambit.backends.local import LocalBackend

    be = LocalBackend(tmp_path / "store.pgn")
    blob = _blob(b"local backend " * 20)
    games = codec.encode(blob)
    refs = be.put(games)
    assert (tmp_path / "store.pgn").exists()
    assert codec.decode(be.get(refs)) == blob


def test_plan_study_batches():
    assert plan_study_batches(0) == []
    assert plan_study_batches(5) == [5]
    assert plan_study_batches(20) == [20]
    assert plan_study_batches(21) == [20, 1]
    # created studies hold only max_chapters-1 = 63 games each
    assert plan_study_batches(64) == [20, 20, 20, 3, 1]
    assert plan_study_batches(65) == [20, 20, 20, 3, 2]
    assert plan_study_batches(64, pool_size=1) == [20, 20, 20, 4]
    assert plan_study_batches(128, pool_size=1) == [20, 20, 20, 4, 20, 20, 20, 3, 1]


@pytest.mark.skipif(
    os.environ.get("LICHESS_SMOKE") != "1",
    reason="live Lichess smoke test; opt in with LICHESS_SMOKE=1 (anonymous import)",
)
def test_live_anonymous_import_smoke():
    blob = _blob(b"gambit live smoke test")
    games = codec.encode(blob)
    assert len(games) == 1
    be = LichessImportBackend(make_client())  # no token: anonymous
    refs = be.put(games)
    back = be.get(refs)
    assert codec.decode(back) == blob
