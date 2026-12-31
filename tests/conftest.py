import urllib.parse

import httpx
import pytest

import chess
from gambit import pgn


@pytest.fixture
def fake_sleep():
    calls: list[float] = []

    def _sleep(seconds: float) -> None:
        calls.append(seconds)

    _sleep.calls = calls
    return _sleep


class FakeLichess:
    """Minimal in-memory lichess.org: /api/import, /game/export, /api/study."""

    def __init__(self) -> None:
        self.games: list = []
        self.studies: dict[str, list] = {}
        self.created_studies: list[dict] = []
        self.rate_limit_first_n = 0
        # after N successful imports every further import gets HTTP 429
        self.rate_limit_after_n = 0
        # study .pgn reads answer 403 Missing scope (study:read-less token)
        self.missing_study_read = False
        self.import_calls = 0
        self.study_batches: list[tuple[str, int]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        ua = request.headers.get("user-agent", "")
        assert ua.startswith("gambit/"), f"missing/bad User-Agent: {ua!r}"
        path = request.url.path
        if path == "/api/import":
            self.import_calls += 1
            if self.import_calls <= self.rate_limit_first_n:
                return httpx.Response(429, json={"error": "rate limit"})
            if self.rate_limit_after_n and self.import_calls > self.rate_limit_after_n:
                return httpx.Response(429, json={"error": "rate limit"})
            text = urllib.parse.parse_qs(request.content.decode())["pgn"][0]
            games = pgn.pgn_to_games(text)
            assert len(games) == 1, "one game per /api/import request"
            self.games.extend(games)
            gid = f"gid{len(self.games):04d}"
            # the real endpoint answers 303 with the id in Location
            return httpx.Response(303, headers={"location": f"/game/{gid}"})
        if path.startswith("/game/export/"):
            gid = path.rsplit("/", 1)[-1]
            idx = int(gid[3:]) - 1
            return httpx.Response(200, text=pgn.games_to_pgn([self.games[idx]]))
        if path == "/api/study":
            body = urllib.parse.parse_qs(request.content.decode())
            sid = f"stu{len(self.created_studies):03d}"
            self.created_studies.append({k: v[0] for k, v in body.items()})
            self.studies[sid] = []
            return httpx.Response(200, json={"id": sid})
        if path.endswith("/import-pgn"):
            sid = path.split("/")[3]
            text = urllib.parse.parse_qs(request.content.decode())["pgn"][0]
            games = pgn.pgn_to_games(text)
            self.study_batches.append((sid, len(games)))
            self.studies.setdefault(sid, []).extend(games)
            return httpx.Response(
                200, json={"chapters": [{"id": f"{sid}-{i}"} for i in range(len(games))]}
            )
        if path.startswith("/api/study/") and path.endswith(".pgn"):
            if self.missing_study_read:
                return httpx.Response(403, json={"error": "Missing scope: study:read"})
            sid = path.split("/")[3].rsplit(".", 1)[0]
            return httpx.Response(200, text=pgn.games_to_pgn(self.studies.get(sid, [])))
        return httpx.Response(404, text="no route")


@pytest.fixture
def fake_lichess():
    return FakeLichess()


@pytest.fixture
def fake_lichess_client(fake_lichess):
    from gambit.backends.lichess import make_client

    return make_client(token="test-token", transport=httpx.MockTransport(fake_lichess.handler))
