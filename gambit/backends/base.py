"""The backend interface: store ordered games, read them back in order."""

from __future__ import annotations

import abc

import chess


class Backend(abc.ABC):
    """A place games live.

    ``put(games)`` stores the ordered games and returns a refs dict for the
    manifest.  ``get(refs)`` reads the games back, in the same order, so the
    codec can replay them end to end.
    """

    name: str = "?"

    @abc.abstractmethod
    def put(self, games: list[list[chess.Move]]) -> dict: ...

    @abc.abstractmethod
    def get(self, refs: dict) -> list[list[chess.Move]]: ...
