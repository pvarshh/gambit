# gambit

**Store files as legal chess games.** gambit encodes any file into a sequence of
legal chess games you can keep on Lichess (or as plain PGN you can paste into
chess.com's analysis board), and decodes them back, byte for byte.

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg) ![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg) ![storage: lichess.org | chess.com PGN](https://img.shields.io/badge/storage-lichess.org%20%7C%20chess.com%20PGN-green)

![gambit demo](docs/demo.gif)

Watch the full 46s video (with audio) - download it from the
[v0.1.1 release](https://github.com/pvarshh/gambit/releases/tag/v0.1.1).

## Install

```
pip install -e .            # core: python-chess + httpx
pip install -e ".[crypto]"  # adds AES-256-GCM encryption support
```

Python 3.12+.

## Quickstart

```
$ gambit put note.txt --backend import
stored note.txt (53 bytes) via import
  1 games, 113 moves, 4.67 coded bits/move
  manifest: note.txt.gambit.json
$ gambit get note.txt.gambit.json -o back.txt
recovered 53 bytes -> back.txt (checksums verified against manifest)
```

The example above is a real run: the moves live in Lichess game
[`74lbtsrh`](https://lichess.org/74lbtsrh) (`1. b4 e6 2. c4 f6 3. Na3 f5 ...`).

## Why this works

A chess position with N legal moves can "hold" log2(N) bits: pick a move, and
which move you picked is information. Older tools (notably
[WintrCat/chessencryption](https://github.com/WintrCat/chessencryption)) spend
**floor(log2 N)** bits per move: with ~20 legal moves that is 4 bits, and the
remainder of the move alphabet is thrown away on every single move.

gambit instead runs an **interval coder** (an arithmetic coder turned inside
out) over the game:

- The decoder keeps an interval `[lo, hi)` that contains the part of the coded
  bit stream not yet emitted. Reading a move narrows the interval to that
  move's slice of the position's legal-move alphabet (moves sorted by UCI).
  Whenever both ends of the interval agree on the next binary digit, that
  digit is emitted and the interval is renormalised.
- Because narrowing depends only on *how many* moves are legal - never on
  *which* one was picked - the decoder reconstructs the exact bit stream from
  the moves alone.

On the encoder side this inverts into a simple rule: the remaining payload,
projected onto the interval, is a small window ("cylinder") of values, and a
move is **viable** exactly when its slice still intersects that window. Any
run of viable moves decodes to the same bytes, so wherever several moves are
viable the encoder is free to choose between them - that is steering. The
result: each move carries exactly log2(N) bits **in aggregate** - no floor
loss. Measured on 100KB of pseudo-random data, gambit emits 4.136 coded
bits/move while the entropy bound sum(log2 N_i)/moves over the same game is
**4.136** - the coder is provably at the bound; nothing is thrown away.

Forced positions (N=1) still cost a move and emit zero bits; that is chess,
not the coder, and it is part of the game.

### A note on the viral "5 bits per move"

Reels like @softwarebyjoe's "our whole database is just chess games" quote
~4-5 bits/move. Under *data-driven* play the average position has ~22 legal
moves (measured), so the honest ceiling is ~4.4 bits/move, not 5+. gambit's
advantage over floor-coding is therefore about **0.25 bits/move (~7% fewer
moves)**, not 25-30%. The benchmark table below shows the real deltas.

## Benchmarks

Real runs of [bench/benchmark.py](bench/benchmark.py) on this machine
(Apple Silicon MacBook, Python 3.14, python-chess 1.11), deterministic
pseudo-random inputs (`random.Random(1234).randbytes`), gambit round-tripping
through a PGN re-read. WintrCat rows run its `encode.py`/`decode.py` verbatim
on the same bytes.

| tool | input bytes | games | moves | payload bits/move | coded bits/move | encode s | decode s |
|---|---|---|---|---|---|---|---|
| gambit | 1024 | 6 | 1954 | 4.19 | 4.25 | 0.04 | 0.04 |
| wintrcat encode.py | 1024 | 11 | 2072 | 3.95 | - | 0.27 | 0.06 |
| gambit | 10240 | 56 | 19639 | 4.17 | 4.18 | 0.42 | 0.39 |
| wintrcat encode.py | 10240 | 96 | 21197 | 3.86 | - | 2.78 | 0.64 |
| gambit | 102400 | 580 | 196520 | 4.17 | 4.17 | 4.03 | 4.09 |
| wintrcat encode.py | 102400 | 983 | 210123 | 3.90 | - | 27.95 | 6.98 |
| gambit | 1048576 | 5900 | 2015734 | 4.16 | 4.16 | 42.20 | 41.20 |

Honest reading:

- gambit needs **~6.5% fewer moves** than WintrCat for the same bytes
  (196,520 vs 210,123 at 100KB) and produces **~40% fewer games** (580 vs 983)
  because its game-lifecycle policy keeps games alive longer. Fewer games
  also means fewer HTTP requests on Lichess.
- gambit encodes **~7x faster** (4.03s vs 27.95s at 100KB) and decodes
  ~1.7x faster. WintrCat's encoder rebuilds a move-code table as strings for
  every position; gambit's hot path is integer slicing.
- The rate gap is ~0.25 bits/move, i.e. ~7%, not the 25-30% the viral framing
  suggests: the floor loss per move is smaller than reel arithmetic implies.
- gambit's moves additionally carry a 13-byte container header (magic,
  version, length); `coded bits/move` is the honest per-move capacity
  including it.

## Usage

```
gambit put FILE [--backend study|import|local] [--password PW] [--out MANIFEST.json]
gambit get MANIFEST_or_ref [-o OUT] [--game] [--password PW]
gambit ls MANIFEST
gambit estimate FILE
python -m gambit ...          # equivalent
```

Backends:

- `local` (default) - writes one `.pgn` file next to the manifest. Offline.
- `import` - anonymous `POST /api/import`, one game per request, exponential
  backoff on 429. No account needed; game ids go in the manifest. This is the
  no-account path. The manifest is rewritten after *every* imported game, so a
  mid-store crash or rate-limit abort leaves the ids recorded; a re-run with
  the same command resumes (already-imported ids are skipped, nothing is
  re-posted). `--pace SECONDS` sleeps between imports - use about 8 for stores
  over ~100 games to stay under the anonymous rate limit.
- `study` - one chapter per game inside a Lichess study; batches of up to 20
  games per `POST /api/study/{id}/import-pgn`; when a study reaches the
  64-chapter cap, chains to the next study (your `--study ID[,ID...]` pool
  first, then fresh studies via `POST /api/study` - Lichess allows at most 30
  new studies per day, so big stores want a pre-made pool). Reads back with
  one `GET /api/study/{id}.pgn` per study. Needs `GAMBIT_LICHESS_TOKEN` with
  **both** `study:write` and `study:read` - write stores the chapters, but the
  read-back export is refused with `Missing scope: study:read` otherwise
  (gambit detects that 403 and tells you exactly what to do).

`gambit estimate FILE` runs the codec in memory and prints predicted games,
moves, bits/move and the HTTP request count per backend.

### The chess.com manual flow (no account, no API)

```
gambit put secret.txt --backend local      # writes secret.txt.gambit.pgn
```

Open chess.com's Analysis board, paste the PGN, and the games are there. Keep
the manifest (`secret.txt.gambit.json`) - it holds the checksums you need to
verify recovery later. To recover anywhere: `gambit get secret.txt.gambit.json`
after pointing the manifest's `pgn_path` at the PGN (or use the study/game
backends and recover from a bare id).

## Security notes - read this

- **Everything you store this way is PUBLIC.** Anonymous Lichess games and
  unlisted studies are readable by anyone with the id (and study chapters by
  anyone with the study). Treat the chess moves as a public noticeboard.
- `--password` gives you **confidentiality, not access control**: the payload
  is AES-256-GCM encrypted (scrypt KDF, random 12-byte nonce per 64KiB chunk)
  before encoding, so the moves look like random chess to everyone else - but
  anyone can still read the games, and you cannot revoke access. Anyone with
  the password and the moves gets the file back.
- The manifest is not secret either; it contains checksums and references.
- **Never store anything that violates Lichess's terms of service.** Large
  automated stores may get flagged; that is your account, your call.
- **Rate-limit etiquette:** gambit sends one request at a time, waits 60s on
  HTTP 429 and gives up after three tries. Keep it that way.

## Design notes

- **Container.** `GMBT` magic | version byte | u64 payload length | payload.
  Encrypted payloads are `16-byte scrypt salt` + per-64KiB-chunk frames
  (`u32 ciphertext length | 12-byte nonce | ciphertext+tag`), so byte lengths
  are always explicit. Per-chunk SHA-256s live in the manifest and are
  verified on `get`.
- **Game lifecycle.** A game ends only when the position is dead for storage
  purposes: checkmate, stalemate, insufficient material, the 50- or 75-move
  clock, or a claimable threefold. The coder interval persists across games,
  so a forced game end never strands bits - games are pure PGN bookkeeping.
  PGN re-reads (extra tags, no comments, Lichess-shaped) decode identically.
- **Steering scope, honestly.** For an optimal interval coder the payload
  pins the move wherever the remaining-payload window is finer than a slice -
  i.e. almost everywhere mid-file. Genuine multi-move freedom exists where the
  window straddles slice boundaries: always in the last few payload bits of a
  store, occasionally elsewhere. When it exists, gambit picks by score
  (maximise the next position's legal-move count, avoid terminal positions
  and threefold claims, prefer clock-resetting captures/pawn pushes late in
  games, then raw mobility, then UCI order), and the decoder provably accepts
  *any* viable choice: the test suite re-encodes the same bytes under
  min/max/random pick policies and decodes all of them to identical bytes.
- **Corruption.** A flipped move, a truncated PGN or a bad chunk fails loudly
  (container magic/length, GCM tag, or manifest SHA-256 mismatch).

## Tests

`pip install -e ".[dev]"` then `pytest`. The suite includes byte-exact
round-trips (empty, 1B, 1KB text, 100KB binary, 1MB random, 1MB with
`--password`), the steering alternative-choice property, codec determinism,
a Lichess-shaped PGN re-read, corrupted-chunk detection, and >64-chapter
study chaining against a fake Lichess. One live smoke test posts a tiny game
to real Lichess anonymously; it is skipped unless `LICHESS_SMOKE=1`.

## Credits

- [WintrCat/chessencryption](https://github.com/WintrCat/chessencryption)
  (MIT) - the per-move floor(log2 N) scheme gambit's coder improves on; its
  encoder is the benchmark baseline.
- [ivedmohan/chessql](https://github.com/ivedmohan/chessql) - AES-256-GCM +
  Lichess study import prior art.
- @softwarebyjoe's reel ("our whole database is just chess games") - the
  spark.

MIT licensed; see [LICENSE](LICENSE).
