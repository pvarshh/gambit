"""Real benchmarks: gambit vs WintrCat/chessencryption on identical inputs.

Usage: .venv/bin/python bench/benchmark.py [--sizes 1024,10240,102400,1048576]
       [--wintrcat-dir ./chessencryption]

Inputs are deterministic pseudo-random bytes (random.Random(1234)), the worst
case for both tools.  gambit encodes container_pack(file); WintrCat encodes the
raw file, so gambit additionally carries a 13-byte container header - noted in
the table.  Every number below comes from a live run of this script.
"""

from __future__ import annotations

import argparse
import importlib.util
import random
import sys
import tempfile
import time
from pathlib import Path

import chess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gambit import codec, container  # noqa: E402
from gambit import pgn as gpgn  # noqa: E402


def load_wintrcat(repo_dir: Path):
    sys.path.insert(0, str(repo_dir))
    enc_spec = importlib.util.spec_from_file_location("wintr_encode", repo_dir / "encode.py")
    dec_spec = importlib.util.spec_from_file_location("wintr_decode", repo_dir / "decode.py")
    enc = importlib.util.module_from_spec(enc_spec)
    dec = importlib.util.module_from_spec(dec_spec)
    enc_spec.loader.exec_module(enc)
    dec_spec.loader.exec_module(dec)
    return enc, dec


def count_moves(games) -> tuple[int, int]:
    moves = sum(len(g) for g in games)
    return moves, len(games)


def bench_gambit(data: bytes) -> dict:
    blob = container.container_pack(data)
    stats: dict = {}
    t0 = time.perf_counter()
    games = codec.encode(blob, stats=stats)
    t1 = time.perf_counter()
    text = gpgn.games_to_pgn(games)
    games2 = gpgn.pgn_to_games(text)
    t2 = time.perf_counter()
    out = codec.decode(games2)
    t3 = time.perf_counter()
    assert out == blob and container.container_parse(out) == data
    moves, n_games = stats["moves"], stats["games"]
    return {
        "moves": moves,
        "games": n_games,
        "enc_s": t1 - t0,
        "dec_s": t3 - t2,
        "bits_per_move": len(data) * 8 / moves,
        "coded_bits_per_move": len(blob) * 8 / moves,
    }


def bench_wintrcat(enc, dec, data: bytes, tmp: Path) -> dict:
    src = tmp / "in.bin"
    src.write_bytes(data)
    t0 = time.perf_counter()
    pgn_text = enc.encode(str(src))
    t1 = time.perf_counter()
    games = gpgn.pgn_to_games(pgn_text)
    moves, n_games = count_moves(games)
    out = tmp / "out.bin"
    t2 = time.perf_counter()
    dec.decode(pgn_text, str(out))
    t3 = time.perf_counter()
    assert out.read_bytes() == data, "wintrcat decode mismatch"
    return {
        "moves": moves,
        "games": n_games,
        "enc_s": t1 - t0,
        "dec_s": t3 - t2,
        "bits_per_move": len(data) * 8 / moves,
        "coded_bits_per_move": None,
    }


def fmt_row(name: str, size: int, m: dict) -> str:
    dec = f"{m['dec_s']:7.2f}" if m.get("dec_s") is not None else "      -"
    coded = (
        f"{m['coded_bits_per_move']:10.2f}" if m.get("coded_bits_per_move") is not None else "         -"
    )
    return (
        f"| {name} | {size} | {m['games']} | {m['moves']} | "
        f"{m['bits_per_move']:10.2f} | {coded} | {m['enc_s']:7.2f} | {dec} |"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sizes", default="1024,10240,102400,1048576")
    ap.add_argument(
        "--wintrcat-dir",
        default="./chessencryption",
        help="path to a WintrCat/chessencryption checkout for baseline rows "
        "(clone https://github.com/WintrCat/chessencryption); "
        "gambit-only rows are printed when it is missing",
    )
    args = ap.parse_args()
    sizes = [int(s) for s in args.sizes.split(",")]

    wintr = None
    wdir = Path(args.wintrcat_dir)
    if (wdir / "encode.py").exists():
        wintr = load_wintrcat(wdir)
        print(f"# wintrcat baseline: {wdir}")
    else:
        print(f"# wintrcat baseline MISSING at {wdir}; gambit-only rows")

    rows: list[str] = []
    header = (
        "| tool | input bytes | games | moves | payload bits/move | "
        "coded bits/move | encode s | decode s |\n|---|---|---|---|---|---|---|---|"
    )
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for size in sizes:
            data = random.Random(1234).randbytes(size)
            g = bench_gambit(data)
            rows.append(fmt_row(f"gambit", size, g))
            print(rows[-1], flush=True)
            if wintr and size <= 102400:
                w = bench_wintrcat(wintr[0], wintr[1], data, tmp)
                rows.append(fmt_row("wintrcat encode.py", size, w))
                print(rows[-1], flush=True)

    table = "\n".join([header] + rows)
    print("\n" + table)
    out = ROOT / "bench" / "results.md"
    out.write_text(
        "# gambit benchmarks (real run)\n\n"
        "Inputs: deterministic pseudo-random bytes (`random.Random(1234).randbytes`), "
        "the worst case for both tools.  "
        "gambit encodes `container_pack(file)` (13-byte header + payload); "
        "WintrCat's encode.py encodes the raw file, so gambit's *payload* bits/move "
        "slightly understates the capacity each of its moves carries "
        "(`coded bits/move` is the honest per-move capacity).  "
        "WintrCat rows limited to 100KB; the 1MB row is gambit-only per the brief.\n\n"
        + table
        + "\n"
    )
    print(f"# wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
