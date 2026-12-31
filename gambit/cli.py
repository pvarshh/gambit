"""gambit command line interface."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import math
import os
import sys
from pathlib import Path

from . import codec, container
from .backends import make_backend
from .backends.lichess import DEFAULT_BASE_URL, STUDY_BATCH, STUDY_MAX_CHAPTERS, make_client, plan_study_batches
from .errors import GambitError, ManifestError

TOKEN_ENV = "GAMBIT_LICHESS_TOKEN"
STUDY_ENV = "GAMBIT_LICHESS_STUDY"
PASSWORD_ENV = "GAMBIT_PASSWORD"


def _password(args) -> str | None:
    if getattr(args, "password", None) is None:
        return os.environ.get(PASSWORD_ENV) or None
    if args.password == "":
        return getpass.getpass("gambit password: ")
    return args.password


def _lichess_client(args, *, require_token: bool = True) -> object:
    token = os.environ.get(TOKEN_ENV)
    if require_token and not token:
        raise GambitError(
            f"set {TOKEN_ENV} with a Lichess OAuth token (study:write for --backend study)"
        )
    return make_client(token, base_url=args.lichess_base or DEFAULT_BASE_URL)


def _study_pool(args) -> list[str]:
    raw = args.study or os.environ.get(STUDY_ENV, "")
    return [s.strip() for s in raw.split(",") if s.strip()]


def _put_with_backend(args, games, *, on_progress=None, already=None) -> tuple[str, dict]:
    name = args.backend
    if name == "local":
        pgn_path = Path(args.pgn_out) if args.pgn_out else Path(str(args.file) + ".gambit.pgn")
        return name, make_backend("local", pgn_path=pgn_path).put(games, on_progress=on_progress)
    client = _lichess_client(args, require_token=(name == "study"))
    if name == "import":
        return name, make_backend("import", client=client).put(
            games, already=already, on_progress=on_progress, pace=args.pace
        )
    if name == "study":
        return name, make_backend("study", client=client, study_ids=_study_pool(args)).put(
            games, on_progress=on_progress, pace=args.pace
        )
    raise GambitError(f"unknown backend {name!r}")


def _resume_ids(manifest: dict) -> list[str]:
    """Game ids already imported under a matching partial manifest, so a re-run
    skips them.  Resuming is safe only for unencrypted import stores: the
    container bytes must be identical for the stored games to line up."""
    ids = manifest.get("refs", {}).get("game_ids") or []
    games = manifest.get("games", 0)
    if games and len(ids) >= games:
        return []  # complete store: nothing to resume
    if ids:
        print(f"resuming: {len(ids)} of {manifest['games']} games already imported")
    return list(ids)


def _load_partial_manifest(out: Path, args, *, source_sha: str, payload_len: int, encrypted: bool) -> tuple[dict | None, list[str]]:
    """A previous partial manifest for the SAME unencrypted import store."""
    if not out.exists() or args.backend != "import" or encrypted:
        return None, []
    try:
        old = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, []
    if not isinstance(old, dict) or old.get("tool") != "gambit" or old.get("backend") != "import":
        return None, []
    src = old.get("source", {})
    if src.get("sha256") != source_sha or src.get("size") != payload_len:
        done = len(old.get("refs", {}).get("game_ids") or [])
        if done and done < old.get("games", 0):
            raise ManifestError(
                f"{out} is an incomplete store of a different file; "
                "move or delete it before putting new content"
            )
        return None, []
    if old.get("encrypted"):
        raise ManifestError(
            "this store is encrypted and partially imported; encryption uses a "
            "fresh key each run, so resume would corrupt it - delete the manifest "
            "and PGN and start over"
        )
    return old, _resume_ids(old)


def cmd_put(args) -> int:
    src = Path(args.file)
    payload = src.read_bytes()
    password = _password(args)
    chunk_size = args.chunk_size
    if password is not None:
        encrypted = True
        stored = container.encrypt_payload(payload, password, chunk_size)
    else:
        encrypted = False
        stored = payload
    blob = container.container_pack(stored)
    stats: dict = {}
    games = codec.encode(blob, stats=stats)
    out = Path(args.out) if args.out else Path(str(src) + ".gambit.json")
    source_sha = hashlib.sha256(payload).hexdigest()
    _old, already = _load_partial_manifest(
        out, args, source_sha=source_sha, payload_len=len(payload), encrypted=encrypted
    )
    manifest = container.build_manifest(
        backend=args.backend,
        refs={"game_ids": list(already)} if already else {},
        source_name=src.name,
        payload=payload,
        encrypted=encrypted,
        container_bytes=len(blob),
        chunk_size=chunk_size,
        stats=stats,
    )

    def _sink(partial_refs: dict) -> None:
        manifest["refs"] = partial_refs
        out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if already:
        _sink({"game_ids": list(already)})
    backend_name, refs = _put_with_backend(args, games, on_progress=_sink, already=already)
    manifest["refs"] = refs
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"stored {src} ({len(payload)} bytes) via {backend_name}")
    print(f"  {stats['games']} games, {stats['moves']} moves, "
          f"{len(blob) * 8 / stats['moves']:.2f} coded bits/move")
    print(f"  manifest: {out}")
    return 0


def _get_games_for_manifest(args, manifest, base_dir: Path):
    name = manifest["backend"]
    refs = manifest["refs"]
    if name == "local":
        p = Path(refs["pgn_path"])
        if not p.is_absolute():
            p = base_dir / p
        return make_backend("local", pgn_path=p).get(refs)
    client = _lichess_client(args, require_token=(name == "study"))
    if name == "import":
        return make_backend("import", client=client).get(refs)
    if name == "study":
        return make_backend("study", client=client, study_ids=refs.get("studies")).get(refs)
    raise GambitError(f"unknown backend {name!r}")


def _write_output(args, manifest: dict | None, payload: bytes) -> Path:
    if args.out:
        out = Path(args.out)
    elif manifest is not None:
        out = Path(manifest["source"]["name"])
    else:
        out = Path("gambit.out")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(payload)
    return out


def cmd_get(args) -> int:
    password = _password(args)
    ref = args.ref
    manifest: dict | None = None
    path = Path(ref)
    if path.exists():
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("tool") != "gambit":
            raise ManifestError(f"{ref} is not a gambit manifest")
        if manifest.get("backend") == "import":
            total = manifest.get("games", 0)
            have = len(manifest.get("refs", {}).get("game_ids") or [])
            if total and have < total:
                raise ManifestError(
                    f"store incomplete: only {have} of {total} games imported; "
                    "re-run gambit put on the original file to resume"
                )
        games = _get_games_for_manifest(args, manifest, path.parent)
        blob = codec.decode(games)
        stored = container.container_parse(blob)
        if manifest.get("encrypted"):
            if password is None:
                raise ManifestError("this store is encrypted; pass --password")
            payload = container.decrypt_payload(stored, password)
        else:
            payload = stored
        container.verify_payload(payload, manifest)
        out = _write_output(args, manifest, payload)
        print(f"recovered {len(payload)} bytes -> {out} (checksums verified against manifest)")
        return 0
    if args.game:
        client = _lichess_client(args, require_token=False)
        games = make_backend("import", client=client).get({"game_ids": [ref]})
    else:
        client = _lichess_client(args)
        games = make_backend("study", client=client, study_ids=[ref]).get({"studies": [{"study_id": ref}]})
    blob = codec.decode(games)
    stored = container.container_parse(blob)
    if password is not None:
        payload = container.decrypt_payload(stored, password)
    else:
        payload = stored
    out = _write_output(args, None, payload)
    print(f"recovered {len(payload)} bytes -> {out} (bare ref: no manifest, checksums not verified)")
    return 0


def cmd_ls(args) -> int:
    path = Path(args.manifest)
    m = json.loads(path.read_text(encoding="utf-8"))
    if m.get("tool") != "gambit":
        raise ManifestError(f"{args.manifest} is not a gambit manifest")
    src = m["source"]
    refs = m["refs"]
    print(f"backend    {m['backend']}{'  (encrypted)' if m['encrypted'] else ''}")
    print(f"source     {src['name']}  {src['size']} bytes  sha256 {src['sha256'][:16]}...")
    print(
        f"coded      {m['container_bytes']} container bytes -> {m['games']} games, "
        f"{m['moves']} moves ({m['container_bytes'] * 8 / m['moves']:.2f} coded bits/move)"
    )
    print(f"chunks     {len(m['chunks'])} sha256-verified chunks (chunk_size {m['chunk_size']})")
    if m["backend"] == "import":
        ids = refs["game_ids"]
        print(f"games      {len(ids)}: {', '.join(ids[:8])}{' ...' if len(ids) > 8 else ''}")
    elif m["backend"] == "study":
        studies = refs["studies"]
        ids = [s["study_id"] if isinstance(s, dict) else s for s in studies]
        counts = [s["games"] if isinstance(s, dict) else "?" for s in studies]
        print(f"studies    {', '.join(ids)}  chapters {counts}")
    else:
        print(f"pgn        {refs['pgn_path']}")
    return 0


def cmd_estimate(args) -> int:
    src = Path(args.file)
    payload = src.read_bytes()
    blob = container.container_pack(payload)
    stats: dict = {}
    games = codec.encode(blob, stats=stats)
    moves, games_count = stats["moves"], stats["games"]
    coded = len(blob) * 8
    print(f"file       {src}  {len(payload)} bytes")
    print(f"container  {len(blob)} bytes ({coded} coded bits)")
    print(
        f"codec      {games_count} games, {moves} moves, "
        f"{coded / moves:.2f} coded bits/move, {len(payload) * 8 / moves:.2f} payload bits/move"
    )
    plan = plan_study_batches(games_count)
    import_reqs = games_count
    print(
        f"requests   study: {len(plan)} import-pgn POSTs "
        f"({math.ceil(games_count / STUDY_MAX_CHAPTERS)} studies), "
        f"import: {import_reqs} POST /api/import, local: 0"
    )
    print(
        f"encryption adds ~{16 + len(payload) // container.DEFAULT_CHUNK * (4 + 12 + 16)} bytes "
        "to the container when --password is used"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gambit", description="Store files as legal chess games."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pp = sub.add_parser("put", help="store a file as chess games")
    pp.add_argument("file")
    pp.add_argument("--backend", choices=["study", "import", "local"], default="local")
    pp.add_argument(
        "--password", nargs="?", const="", default=None, metavar="PASSWORD",
        help="encrypt with AES-256-GCM (scrypt KDF); pass without a value to be prompted",
    )
    pp.add_argument("--out", help="manifest path (default: <file>.gambit.json)")
    pp.add_argument("--pgn-out", help="local backend PGN path (default: <file>.gambit.pgn)")
    pp.add_argument(
        "--study", metavar="ID[,ID...]",
        help="lichess study id(s) to fill first; more studies are created when they fill",
    )
    pp.add_argument("--chunk-size", type=int, default=container.DEFAULT_CHUNK)
    pp.add_argument(
        "--pace", type=float, default=0.0, metavar="SECONDS",
        help="sleep between lichess write requests; use about 8 for stores over "
             "~100 games to stay under the anonymous rate limit",
    )
    pp.add_argument("--lichess-base", default=None, help=argparse.SUPPRESS)
    pp.set_defaults(func=cmd_put)

    gp = sub.add_parser("get", help="recover a stored file")
    gp.add_argument("ref", help="manifest path, or a bare study id / game id (with --game)")
    gp.add_argument("-o", "--out", help="output path (default: the manifest's source name)")
    gp.add_argument("--game", action="store_true", help="treat REF as a single /api/import game id")
    gp.add_argument("--password", nargs="?", const="", default=None, metavar="PASSWORD")
    gp.add_argument("--lichess-base", default=None, help=argparse.SUPPRESS)
    gp.set_defaults(func=cmd_get)

    lp = sub.add_parser("ls", help="summarize a manifest")
    lp.add_argument("manifest")
    lp.set_defaults(func=cmd_ls)

    ep = sub.add_parser("estimate", help="dry-run codec cost of a file")
    ep.add_argument("file")
    ep.set_defaults(func=cmd_estimate)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except GambitError as exc:
        print(f"gambit: error: {exc}", file=sys.stderr)
        return 1
