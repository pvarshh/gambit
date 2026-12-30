"""Codec round-trips over chess games, including steering and PGN re-read."""

import random

import chess
import pytest

from gambit import codec, container, pgn


def _blob(data: bytes) -> bytes:
    return container.container_pack(data)


def _full_roundtrip(data: bytes, *, lichess_shaped: bool = False):
    blob = _blob(data)
    stats: dict = {}
    games = codec.encode(blob, stats=stats)
    text = pgn.games_to_pgn(games)
    if lichess_shaped:
        # simulate a Lichess fetch: extra tags, no comments, many games
        text = pgn.games_to_pgn(
            games,
            extra_headers={
                "UTCDate": "2026.12.30",
                "UTCTime": "12:00:00",
                "WhiteElo": "?",
                "BlackElo": "?",
                "Site": "https://lichess.org/StudyChapterAAAAAAAA",
            },
        )
    games2 = pgn.pgn_to_games(text)
    assert codec.decode(games2) == blob
    assert container.container_parse(blob) == data
    return games, stats, text


def test_roundtrip_empty():
    games, stats, _ = _full_roundtrip(b"")
    assert stats["moves"] > 0


def test_roundtrip_1_byte():
    _full_roundtrip(b"A")


def test_roundtrip_1kb_text():
    text = ("gambit stores files as chess games. " * 32)[:1024].encode()
    _full_roundtrip(text, lichess_shaped=True)


def test_roundtrip_100kb_binary():
    data = random.Random(1234).randbytes(100_000)
    games, stats, _ = _full_roundtrip(data)
    assert stats["games"] >= 1
    assert stats["moves"] > 10_000


@pytest.mark.slow
def test_roundtrip_1mb_random():
    data = random.Random(1234).randbytes(1_000_000)
    _full_roundtrip(data)


@pytest.mark.slow
def test_roundtrip_1mb_random_with_password():
    data = random.Random(1234).randbytes(1_000_000)
    stored = container.encrypt_payload(data, "correct horse battery staple")
    blob = container.container_pack(stored)
    games = codec.encode(blob)
    blob2 = codec.decode(pgn.pgn_to_games(pgn.games_to_pgn(games)))
    assert container.decrypt_payload(container.container_parse(blob2), "correct horse battery staple") == data


def test_codec_determinism():
    data = random.Random(99).randbytes(2000)
    blob = _blob(data)
    g1 = codec.encode(blob)
    g2 = codec.encode(blob)
    assert [[m.uci() for m in game] for game in g1] == [[m.uci() for m in game] for game in g2]


def _picks():
    rng1 = random.Random(1)
    rng2 = random.Random(2)
    return {
        "default": None,
        "min": lambda viable, board, legal: viable[0],
        "max": lambda viable, board, legal: viable[-1],
        "rand1": lambda viable, board, legal: rng1.choice(viable),
        "rand2": lambda viable, board, legal: rng2.choice(viable),
    }


def test_steering_alternative_choices():
    """The decoder must work for ANY run of viable choices: every pick policy
    produces (possibly different) legal games that decode to the same bytes."""
    data = (b"the quick brown fox jumps over the lazy dog. " * 16)[:2048]
    blob = _blob(data)
    decodes = {}
    signatures = {}
    multi_hits = {}
    for name, pick in _picks().items():
        stats: dict = {}
        games = codec.encode(blob, pick=pick, stats=stats)
        assert stats["multi_viable"] > 0, f"{name}: steering freedom never exercised"
        multi_hits[name] = stats["multi_viable"]
        decodes[name] = codec.decode(games)
        signatures[name] = tuple(m.uci() for game in games for m in game)
    assert all(v == blob for v in decodes.values())
    assert len(set(signatures.values())) >= 2


def test_multi_viable_points_exist():
    data = b"xyz" * 40
    stats: dict = {}
    codec.encode(_blob(data), stats=stats)
    assert stats["multi_viable"] > 0


def test_corrupt_move_detected():
    data = b"hello gambit, this payload will be corrupted. " * 6
    blob = _blob(data)
    games = codec.encode(blob)
    game = games[0]
    assert len(game) > 10
    # corrupt one move: substitute a different legal move at that position
    board = chess.Board()
    for m in game[:6]:
        board.push(m)
    legal = list(board.legal_moves)
    original = game[6]
    alt = next(m for m in legal if m.uci() != original.uci())
    corrupted = [list(game[:6]) + [alt] + list(game[7:])] + games[1:]
    with pytest.raises(Exception):
        codec.decode(corrupted)


def test_truncated_games_detected():
    data = b"truncation test " * 10
    blob = _blob(data)
    games = codec.encode(blob)
    shortened = [g[: max(1, len(g) // 2)] for g in games]
    with pytest.raises(Exception):
        codec.decode(shortened)


def test_empty_payload_moves():
    """Even an empty file needs a container; the codec encodes it fine."""
    blob = _blob(b"")
    games = codec.encode(blob)
    assert codec.decode(games) == blob
