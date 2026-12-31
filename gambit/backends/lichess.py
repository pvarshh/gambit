"""Lichess backends: anonymous one-game-per-request import, and study chapters.

Etiquette implemented here (mirrors the Lichess API guidance):
- every request carries a meaningful User-Agent,
- requests are sequential (one at a time),
- HTTP 429 waits 60 seconds before retrying, a bounded number of times.
"""

from __future__ import annotations

import time
from collections import deque

import chess
import httpx

from ..errors import BackendError, GambitError
from ..pgn import games_to_pgn, pgn_to_games
from .base import Backend

USER_AGENT = "gambit/0.1 (open-source file storage)"
DEFAULT_BASE_URL = "https://lichess.org"
RATE_LIMIT_WAIT = 60.0
STUDY_MAX_CHAPTERS = 64
STUDY_BATCH = 20


def make_client(
    token: str | None = None,
    *,
    base_url: str = DEFAULT_BASE_URL,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=base_url, headers=headers, timeout=60.0, transport=transport)


def _study_count(response_json, expected: int) -> int:
    if isinstance(response_json, dict):
        for key in ("chapters", "chapterIds"):
            val = response_json.get(key)
            if isinstance(val, list):
                if len(val) != expected:
                    raise BackendError(
                        f"study import created {len(val)} chapters, expected {expected}"
                    )
                return len(val)
    raise BackendError(f"unexpected study import response: {str(response_json)[:120]}")


class _LichessBackend(Backend):
    def __init__(self, client: httpx.Client, *, sleep=time.sleep, max_tries: int = 3) -> None:
        self.client = client
        self.sleep = sleep
        self.max_tries = max_tries

    def _post(self, url: str, data: dict) -> httpx.Response:
        for attempt in range(1, self.max_tries + 1):
            r = self.client.post(url, data=data)
            if r.status_code == 429 and attempt < self.max_tries:
                self.sleep(RATE_LIMIT_WAIT)
                continue
            return r
        raise BackendError(f"lichess {url}: still HTTP 429 after {self.max_tries} attempts")

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        return self.client.get(url, params=params)

    def _progress(self, on_progress, refs: dict) -> None:
        if on_progress is not None:
            on_progress(refs)


def _check_response(r: httpx.Response, what: str) -> None:
    """Raise on HTTP errors, with a targeted message for missing OAuth scopes."""
    if r.status_code == 403 and "missing scope" in r.text.lower():
        raise GambitError(
            "your Lichess OAuth token is missing a scope this call needs "
            f"({r.text.strip()[:140]}). Create a new token with BOTH study:read "
            "and study:write at https://lichess.org/account/oauth/token."
        )
    if r.status_code >= 400:
        raise BackendError(f"lichess {what} -> HTTP {r.status_code}: {r.text[:200]}")


def _game_id_from_response(r: httpx.Response) -> str | None:
    try:
        resp = r.json()
    except Exception:
        resp = None
    if isinstance(resp, dict) and resp.get("id"):
        return str(resp["id"])
    location = r.headers.get("location")
    if location:
        tail = location.rstrip("/").rsplit("/", 1)[-1]
        if tail:
            return tail
    return None


class LichessImportBackend(_LichessBackend):
    """Anonymous storage: POST /api/import, one game per request.

    The real endpoint answers HTTP 303 with the new game id in a Location
    header (``/game/<id>``); a JSON body with an ``id`` is also accepted for
    robustness.  Every successful import is reported through ``on_progress``
    with the ids recorded so far, so the caller can persist the manifest
    incrementally; a re-run passes those ids as ``already`` and imports only
    the missing tail (game order is the manifest order, so ids resume as a
    prefix).
    """

    name = "import"

    def put(
        self,
        games: list[list[chess.Move]],
        *,
        already: list[str] | None = None,
        on_progress=None,
        pace: float = 0.0,
    ) -> dict:
        ids = [str(g) for g in (already or [])]
        if len(ids) > len(games):
            raise BackendError(
                f"manifest holds {len(ids)} game ids but the container has "
                f"{len(games)} games; refusing to resume a mismatched store"
            )
        rest = games[len(ids):]
        for j, game in enumerate(rest):
            if j and pace:
                self.sleep(pace)
            r = self._post("/api/import", {"pgn": games_to_pgn([game])})
            _check_response(r, "/api/import")
            game_id = _game_id_from_response(r)
            if not game_id:
                raise BackendError(
                    f"no game id in /api/import response (HTTP {r.status_code}, "
                    f"Location={r.headers.get('location')!r}, body={r.text[:120]!r})"
                )
            ids.append(game_id)
            self._progress(on_progress, {"game_ids": list(ids)})
        if not rest and ids:
            self._progress(on_progress, {"game_ids": list(ids)})
        return {"game_ids": ids}

    def get(self, refs: dict) -> list[list[chess.Move]]:
        out: list[list[chess.Move]] = []
        for game_id in refs["game_ids"]:
            r = self._get(f"/game/export/{game_id}", params={"moves": "true", "tags": "true"})
            _check_response(r, f"/game/export/{game_id}")
            out.extend(pgn_to_games(r.text))
        return out


class LichessStudyBackend(_LichessBackend):
    """One chapter per game across one or more studies.

    Games go up in batches of at most 20 per POST /api/study/{id}/import-pgn.
    When a study reaches the 64-chapter cap the backend chains to the next
    study: first the user-provided ids (``--study``/pool), then freshly created
    studies via POST /api/study (Lichess allows at most 30 new studies per
    day).  A freshly created study ships with one empty chapter, which counts
    against the cap.
    """

    name = "study"

    def __init__(
        self,
        client: httpx.Client,
        study_ids: list[str] | None = None,
        *,
        name_prefix: str = "gambit",
        max_chapters: int = STUDY_MAX_CHAPTERS,
        batch: int = STUDY_BATCH,
        sleep=time.sleep,
        max_tries: int = 3,
    ) -> None:
        super().__init__(client, sleep=sleep, max_tries=max_tries)
        if not 1 <= batch <= 20:
            raise BackendError("lichess accepts at most 20 games per import-pgn request")
        if max_chapters < 2:
            raise BackendError("max_chapters must be >= 2 (a created study starts with 1 chapter)")
        self.study_ids = list(study_ids or [])
        self.name_prefix = name_prefix
        self.max_chapters = max_chapters
        self.batch = batch

    def _create_study(self, index: int) -> str:
        r = self._post(
            "/api/study",
            {
                "name": f"{self.name_prefix} storage {index:04d}",
                "visibility": "unlisted",
                "computer": "nobody",
                "explorer": "nobody",
                "cloneable": "nobody",
                "shareable": "nobody",
                "chat": "nobody",
            },
        )
        _check_response(r, "study creation")
        sid = r.json().get("id")
        if not sid:
            raise BackendError(f"unexpected study creation response: {str(r.json())[:120]}")
        return sid

    def put(
        self,
        games: list,
        *,
        on_progress=None,
        pace: float = 0.0,
    ) -> dict:
        pool = deque(self.study_ids)
        refs: dict = {"studies": []}
        created_count = 0
        hard_fails = 0
        i = 0
        while i < len(games):
            if pool:
                study_id = pool.popleft()
                used = 0
                created = False
            else:
                study_id = self._create_study(created_count)
                created_count += 1
                used = 1  # a fresh study ships with one empty chapter
                created = True
            stored = 0
            rolled = False
            while i < len(games) and stored < self.max_chapters - used:
                take = min(self.batch, self.max_chapters - used - stored, len(games) - i)
                if pace:
                    self.sleep(pace)
                r = self._post(
                    f"/api/study/{study_id}/import-pgn",
                    {"pgn": games_to_pgn(games[i:i + take])},
                )
                if r.status_code == 400:
                    # study full (or rejected): roll to the next study, retry the batch
                    rolled = True
                    hard_fails += 1
                    if hard_fails >= 3 and stored == 0:
                        raise BackendError(
                            f"lichess refused study import (HTTP 400): {r.text[:200]}"
                        )
                    break
                if r.status_code >= 400:
                    _check_response(r, "study import")
                hard_fails = 0
                stored += _study_count(r.json(), take)
                i += take
                self._progress(
                    on_progress,
                    {"studies": refs["studies"] + [
                        {"study_id": study_id, "games": stored, "created": created}
                    ]},
                )
            if stored == 0 and not rolled:
                raise BackendError(
                    f"study {study_id} accepted no games (chapter cap already used)"
                )
            refs["studies"].append(
                {"study_id": study_id, "games": stored, "created": created}
            )
            self._progress(on_progress, {"studies": list(refs["studies"])})
        return refs

    def get(self, refs: dict) -> list[list[chess.Move]]:
        out: list[list[chess.Move]] = []
        for entry in refs["studies"]:
            study_id = entry["study_id"] if isinstance(entry, dict) else entry
            r = self._get(f"/api/study/{study_id}.pgn")
            _check_response(r, f"/api/study/{study_id}.pgn")
            out.extend(pgn_to_games(r.text))
        return out


def plan_study_batches(
    games_count: int,
    *,
    pool_size: int = 0,
    max_chapters: int = STUDY_MAX_CHAPTERS,
    batch: int = STUDY_BATCH,
) -> list[int]:
    """Batch sizes per import-pgn request for ``games_count`` games, honouring
    the chapter cap per study.  ``gambit estimate`` uses this; put() follows
    the same fill order (pool studies first, then created ones at cap-1)."""
    remaining = games_count
    plan: list[int] = []
    for _ in range(pool_size):
        if remaining <= 0:
            return plan
        fill = min(max_chapters, remaining)
        remaining -= fill
        while fill > 0:
            b = min(batch, fill)
            plan.append(b)
            fill -= b
    while remaining > 0:
        fill = min(max_chapters - 1, remaining)  # created studies start with 1 chapter
        remaining -= fill
        while fill > 0:
            b = min(batch, fill)
            plan.append(b)
            fill -= b
    return plan
