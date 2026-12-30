"""PGN serialization for gambit games."""

from __future__ import annotations

import io

import chess
import chess.pgn

from .errors import CodecError

HEADER_DEFAULTS = {
    "Event": "gambit storage",
    "Site": "-",
    "Date": "????.??.??",
    "Round": "-",
    "White": "gambit",
    "Black": "gambit",
    "Result": "*",
}


def games_to_pgn(games, *, extra_headers: dict | None = None) -> str:
    """Render ordered games (lists of Moves) as a multi-game PGN string."""
    parts: list[str] = []
    for moves in games:
        game = chess.pgn.Game()
        game.headers.update(HEADER_DEFAULTS)
        if extra_headers:
            game.headers.update(extra_headers)
        node = game
        for move in moves:
            node = node.add_main_variation(move)
        parts.append(str(game))
    return "\n\n".join(parts) + ("\n" if parts else "")


def pgn_to_games(text: str) -> list[list[chess.Move]]:
    """Parse a PGN string (one or many games) back into ordered games."""
    stream = io.StringIO(text)
    games: list[list[chess.Move]] = []
    while True:
        game = chess.pgn.read_game(stream)
        if game is None:
            break
        if game.errors:
            raise CodecError(f"PGN parse error: {game.errors[0]}")
        games.append(list(game.mainline_moves()))
    return games
