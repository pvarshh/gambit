"""Encode bytes as legal chess games and decode games back to bytes.

Decoder view
------------
A game is read move by move.  At each position the ``n`` legal moves, sorted
by UCI, split the coder interval into ``n`` consecutive slices.  The played
move's index selects a slice and the interval becomes that slice.  Whenever
both endpoints agree on the next binary digit of the coded stream, that digit
is emitted.  Narrowing depends only on ``n``, so the decoder reproduces the
emitted digits from the moves alone.

Encoder view
------------
The payload is a fixed bit string.  Let ``remaining`` be the payload bits not
yet emitted and ``tb`` the coder's precision.  The continuation must start
with the next ``min(remaining, tb)`` payload bits; projected onto the
interval's integer grid that is the cylinder

    f = next min(remaining, tb) payload bits, zero-padded to tb bits
    remaining >= tb:  cylinder = [f, f+1)               (a point)
    remaining <  tb:  cylinder = [f << s, (f+1) << s)   with s = tb - remaining

A move is *viable* exactly when its slice intersects the cylinder.  A viable
slice always exists (the coder invariant), so encoding can always continue,
and any run of viable choices decodes to the same bytes - which is why the
choice among viable moves is free and can be resolved by steering.

Viability is exact 64-bit arithmetic: for ``remaining >= tb`` the unique
viable slice is the slice containing ``f``; for ``remaining < tb`` (the last
few payload bits) the cylinder widens and several slices become viable.
"""

from __future__ import annotations

import chess

from .coder import IntervalCoder
from .container import HEADER_LEN, MAGIC, VERSION
from .errors import CodecError

__all__ = ["encode", "decode", "steer_pick", "BitReader", "viable_slices"]


class BitReader:
    """MSB-first bit access over a byte string, zero-padded past the end."""

    __slots__ = ("_data", "total")

    def __init__(self, data: bytes) -> None:
        self._data = data
        self.total = len(data) * 8

    def bit(self, i: int) -> int:
        if i >= self.total:
            return 0
        return (self._data[i >> 3] >> (7 - (i & 7))) & 1

    def read(self, pos: int, count: int) -> int:
        if count <= 0:
            return 0
        if pos + count > self.total:
            value = 0
            for j in range(count):
                value = (value << 1) | self.bit(pos + j)
            return value
        start = pos >> 3
        end = (pos + count + 7) >> 3
        chunk = int.from_bytes(self._data[start:end], "big")
        drop = (end << 3) - pos - count
        return (chunk >> drop) & ((1 << count) - 1)


def viable_slices(coder: IntervalCoder, reader: BitReader, pos: int, n: int) -> list[int]:
    """Indices of the legal moves (0..n-1, sorted-UCI order) whose slices
    intersect the payload cylinder at bit position ``pos``."""
    remaining = reader.total - pos
    tb = coder.tb
    lo, hi = coder.lo, coder.hi
    if remaining >= tb:
        f = reader.read(pos, tb)
        if not lo <= f < hi:
            raise CodecError("coder invariant broken: payload window outside interval")
        a, b = 0, n - 1
        while a < b:
            mid = (a + b + 1) // 2
            if coder.slice_lo(n, mid) <= f:
                a = mid
            else:
                b = mid - 1
        return [a]
    s = tb - remaining
    cyl_lo = reader.read(pos, remaining) << s
    cyl_hi = (reader.read(pos, remaining) + 1) << s
    out: list[int] = []
    for d in range(n):
        if coder.slice_lo(n, d) < cyl_hi and cyl_lo < coder.slice_hi(n, d):
            out.append(d)
    return out


def _position_key(board: chess.Board):
    fn = getattr(board, "_transposition_key", None)
    if fn is not None:
        return fn()
    from chess.polyglot import zobrist_hash

    return zobrist_hash(board)


class _Rep:
    """O(1) repetition counting over one game's history."""

    __slots__ = ("counts",)

    def __init__(self) -> None:
        self.counts: dict = {}

    def add(self, board: chess.Board) -> None:
        k = _position_key(board)
        self.counts[k] = self.counts.get(k, 0) + 1

    def count(self, board: chess.Board) -> int:
        return self.counts.get(_position_key(board), 0)


def _game_continuable(board: chess.Board, rep: _Rep, legal_count: int) -> bool:
    """False when the position ends the game under the storage policy: no
    legal moves (checkmate/stalemate), insufficient material, the 50-move or
    75-move clock, or a claimable threefold repetition."""
    if legal_count == 0:
        return False
    hm = board.halfmove_clock
    if hm >= 150:
        return False
    if board.is_insufficient_material():
        return False
    if hm >= 100:
        return False
    if rep.count(board) >= 3:
        return False
    return True


def steer_pick(viable: list[int], board: chess.Board, legal: list[chess.Move]) -> int:
    """Pick one of the viable moves by chess score (lexicographic, maximised):

    1. the move does not end the game,
    2. the number of legal moves in the next position,
    3. the move does not make a threefold-repetition claim available,
    4. when the halfmove clock is high (>= 80) a capture or pawn move, which
       resets it, is preferred,
    5. the resulting halfmove clock is low,
    6. the earlier move in sorted-UCI order (deterministic tie-break).
    """
    hm_before = board.halfmove_clock
    best_d: int | None = None
    best_key: tuple | None = None
    for d in viable:
        move = legal[d]
        resets = board.is_capture(move) or board.piece_type_at(move.from_square) == chess.PAWN
        board.push(move)
        try:
            over = board.is_game_over(claim_draw=True)
            n_next = sum(1 for _ in board.legal_moves)
            threefold = board.can_claim_threefold_repetition()
            hm_after = board.halfmove_clock
        finally:
            board.pop()
        key = (
            0 if over else 1,
            n_next,
            0 if threefold else 1,
            1 if (hm_before >= 80 and resets) else 0,
            -hm_after,
            -d,
        )
        if best_key is None or key > best_key:
            best_key, best_d = key, d
    if best_d is None:
        raise CodecError("steering called with an empty viable set")
    return best_d


def encode(
    data: bytes,
    *,
    pick=None,
    stats: dict | None = None,
) -> list[list[chess.Move]]:
    """Encode ``data`` (a container blob) into legal chess games.

    ``pick(viable, board, legal) -> d`` overrides the steering choice; it must
    return one of ``viable``.  ``stats`` (if given) collects ``moves``,
    ``games`` and ``multi_viable`` counts.  The coder interval persists across
    games, so a forced game end never strands bits.
    """
    reader = BitReader(data)
    total = reader.total
    coder = IntervalCoder()
    pos = 0
    n_moves = 0
    n_games = 0
    multi = 0
    games: list[list[chess.Move]] = []
    current: list[chess.Move] = []
    board = chess.Board()
    rep = _Rep()
    rep.add(board)
    while pos < total:
        legal = sorted(board.legal_moves, key=lambda m: m.uci())
        if not _game_continuable(board, rep, len(legal)):
            games.append(current)
            n_games += 1
            current = []
            board = chess.Board()
            rep = _Rep()
            rep.add(board)
            legal = sorted(board.legal_moves, key=lambda m: m.uci())
        n = len(legal)
        coder.ensure_sliceable(n)
        viable = viable_slices(coder, reader, pos, n)
        if not viable:
            raise CodecError("coder invariant broken: no viable move at bit position %d" % pos)
        if len(viable) > 1:
            multi += 1
            d = (pick or steer_pick)(viable, board, legal)
        else:
            d = viable[0]
        move = legal[d]
        coder.apply_slice(n, d)
        for bit in coder.renorm():
            if pos < total:
                if reader.bit(pos) != bit:
                    raise CodecError("emitted bit does not match payload")
                pos += 1
        board.push(move)
        rep.add(board)
        current.append(move)
        n_moves += 1
    games.append(current)
    n_games += 1
    if stats is not None:
        stats.update(moves=n_moves, games=n_games, multi_viable=multi)
    return games


def decode(games) -> bytes:
    """Decode ordered games back into the container blob."""
    coder = IntervalCoder()
    acc = bytearray()
    bitbuf = 0
    nbits = 0
    payload_len: int | None = None
    for game_moves in games:
        board = chess.Board()
        for move in game_moves:
            legal = sorted(board.legal_moves, key=lambda m: m.uci())
            ucis = [m.uci() for m in legal]
            uci = move.uci()
            try:
                d = ucis.index(uci)
            except ValueError:
                raise CodecError(f"stored move {uci} is not legal in the replayed position") from None
            n = len(legal)
            coder.ensure_sliceable(n)
            coder.apply_slice(n, d)
            for bit in coder.renorm():
                bitbuf = (bitbuf << 1) | bit
                nbits += 1
                if nbits == 8:
                    acc.append(bitbuf)
                    bitbuf = 0
                    nbits = 0
                    if payload_len is None:
                        if len(acc) >= 4 and bytes(acc[:4]) != MAGIC:
                            raise CodecError("decoded stream does not start with GMBT container magic")
                        if len(acc) >= 5 and acc[4] != VERSION:
                            raise CodecError(f"unsupported container version {acc[4]}")
                        if len(acc) >= HEADER_LEN:
                            payload_len = int.from_bytes(bytes(acc[5:HEADER_LEN]), "big")
                    if payload_len is not None and len(acc) >= HEADER_LEN + payload_len:
                        return bytes(acc[: HEADER_LEN + payload_len])
            board.push(move)
    raise CodecError("games ended before the container was complete")
