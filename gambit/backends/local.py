"""Plain .pgn file backend: the offline default and the chess.com paste flow."""

from __future__ import annotations

from pathlib import Path

import chess

from ..pgn import games_to_pgn, pgn_to_games
from .base import Backend


class LocalBackend(Backend):
    name = "local"

    def __init__(self, pgn_path) -> None:
        self.pgn_path = Path(pgn_path)

    def put(self, games: list[list[chess.Move]], *, on_progress=None, pace: float = 0.0) -> dict:
        self.pgn_path.parent.mkdir(parents=True, exist_ok=True)
        self.pgn_path.write_text(games_to_pgn(games), encoding="utf-8")
        refs = {"pgn_path": str(self.pgn_path), "games": len(games)}
        if on_progress is not None:
            on_progress(dict(refs))
        return refs

    def get(self, refs: dict) -> list[list[chess.Move]]:
        return pgn_to_games(Path(refs["pgn_path"]).read_text(encoding="utf-8"))
