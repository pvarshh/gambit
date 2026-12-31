"""The backend interface: store ordered games, read them back in order."""

from __future__ import annotations

import abc

import chess


class Backend(abc.ABC):
    """A place games live.

    ``put(games)`` stores the ordered games and returns a refs dict for the
    manifest.  ``get(refs)`` reads the ordered games back, so the codec can
    replay them end to end.

    put() accepts:
      - ``on_progress(refs_partial)``: called after every successful write
        (each game for import, each batch for studies) with the refs recorded
        so far, so the caller can persist the manifest incrementally and
        survive a mid-store abort;
      - ``pace``: seconds to sleep *between* successive HTTP writes (never
        before the first one).
    """

    name: str = "?"

    @abc.abstractmethod
    def put(
        self,
        games: list[list[chess.Move]],
        *,
        on_progress=None,
        pace: float = 0.0,
    ) -> dict: ...

    @abc.abstractmethod
    def get(self, refs: dict) -> list[list[chess.Move]]: ...
