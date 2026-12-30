"""Storage backends.  One interface, three implementations."""

from __future__ import annotations

from ..errors import GambitError
from .base import Backend
from .local import LocalBackend

__all__ = ["Backend", "LocalBackend", "make_backend"]


def make_backend(
    name: str,
    *,
    pgn_path=None,
    client=None,
    study_ids=None,
) -> Backend:
    if name == "local":
        if pgn_path is None:
            raise GambitError("local backend needs a pgn output path")
        return LocalBackend(pgn_path)
    if name == "import":
        from .lichess import LichessImportBackend

        if client is None:
            raise GambitError("import backend needs an http client")
        return LichessImportBackend(client)
    if name == "study":
        from .lichess import LichessStudyBackend

        if client is None:
            raise GambitError("study backend needs an http client")
        return LichessStudyBackend(client, study_ids)
    raise GambitError(f"unknown backend {name!r} (choose study, import or local)")
