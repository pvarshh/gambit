# gambit benchmarks (real run)

Inputs: deterministic pseudo-random bytes (`random.Random(1234).randbytes`), the worst case for both tools.  gambit encodes `container_pack(file)` (13-byte header + payload); WintrCat's encode.py encodes the raw file, so gambit's *payload* bits/move slightly understates the capacity each of its moves carries (`coded bits/move` is the honest per-move capacity).  WintrCat rows limited to 100KB; the 1MB row is gambit-only per the brief.

| tool | input bytes | games | moves | payload bits/move | coded bits/move | encode s | decode s |
|---|---|---|---|---|---|---|---|
| gambit | 1024 | 6 | 1954 |       4.19 |       4.25 |    0.04 |    0.04 |
| wintrcat encode.py | 1024 | 11 | 2072 |       3.95 |          - |    0.27 |    0.06 |
| gambit | 10240 | 56 | 19639 |       4.17 |       4.18 |    0.42 |    0.39 |
| wintrcat encode.py | 10240 | 96 | 21197 |       3.86 |          - |    2.78 |    0.64 |
| gambit | 102400 | 580 | 196520 |       4.17 |       4.17 |    4.03 |    4.09 |
| wintrcat encode.py | 102400 | 983 | 210123 |       3.90 |          - |   27.95 |    6.98 |
| gambit | 1048576 | 5900 | 2015734 |       4.16 |       4.16 |   42.20 |   41.20 |
