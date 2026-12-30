"""Chess-free tests of the interval coder and the viability rule."""

import random

from gambit.coder import IntervalCoder
from gambit.codec import BitReader, viable_slices


def _synthetic_roundtrip(seed: int):
    """Drive the coder over a random alphabet-size sequence and a random
    payload.  The encoder is allowed to pick ANY viable slice at every step
    (here: a seeded rng choice); the decoder replays the same slice indices
    and must emit the payload bits exactly.  This is the steering property in
    its purest form: arbitrary in-interval choices decode identically."""
    rng = random.Random(seed)
    data = rng.randbytes(rng.randint(0, 200))
    reader = BitReader(data)
    coder = IntervalCoder()
    pos = 0
    chosen: list[tuple[int, int]] = []
    forced_steps = 0
    while pos < reader.total:
        n = rng.randint(1, 60)
        coder.ensure_sliceable(n)
        viable = viable_slices(coder, reader, pos, n)
        assert viable, "a viable slice must always exist"
        if n == 1:
            forced_steps += 1
        d = rng.choice(viable)
        chosen.append((n, d))
        coder.apply_slice(n, d)
        emitted_before = pos
        for bit in coder.renorm():
            if pos < reader.total:
                assert reader.bit(pos) == bit
                pos += 1
        if n == 1:
            assert pos == emitted_before, "a forced move must cost zero bits"
    # decoder side
    coder2 = IntervalCoder()
    bits: list[int] = []
    for (n, d) in chosen:
        coder2.ensure_sliceable(n)
        coder2.apply_slice(n, d)
        bits.extend(coder2.renorm())
    assert len(bits) >= reader.total
    assert bits[: reader.total] == [reader.bit(i) for i in range(reader.total)]
    return data, chosen, forced_steps


def test_synthetic_roundtrip_seeds():
    total_forced = 0
    for seed in range(40):
        data, chosen, forced = _synthetic_roundtrip(seed)
        total_forced += forced
    assert total_forced > 0, "the seeds should exercise forced (n=1) positions"


def test_forced_moves_cost_zero_bits():
    data, chosen, forced = _synthetic_roundtrip(7)
    assert forced > 0


def test_viability_singleton_when_deep():
    """With many payload bits left, exactly one slice is viable."""
    rng = random.Random(3)
    data = rng.randbytes(64)
    reader = BitReader(data)
    coder = IntervalCoder()
    pos = 0
    while pos < reader.total - 1:
        n = rng.randint(2, 40)
        coder.ensure_sliceable(n)
        viable = viable_slices(coder, reader, pos, n)
        if reader.total - pos >= coder.tb:
            assert len(viable) == 1
        d = viable[0]
        coder.apply_slice(n, d)
        for bit in coder.renorm():
            if pos < reader.total:
                assert reader.bit(pos) == bit
                pos += 1


def test_viability_widens_at_eof():
    """The last few payload bits widen the cylinder: several slices viable."""
    data = b"\x55"
    reader = BitReader(data)
    coder = IntervalCoder()
    pos = 0
    counts = []
    while pos < reader.total:
        n = 8
        coder.ensure_sliceable(n)
        viable = viable_slices(coder, reader, pos, n)
        counts.append((reader.total - pos, len(viable)))
        d = viable[0]
        coder.apply_slice(n, d)
        for bit in coder.renorm():
            if pos < reader.total:
                pos += 1
    near_eof = [(remaining, c) for remaining, c in counts if remaining <= 2]
    assert near_eof, counts
    assert all(c >= 2 for _, c in near_eof), counts


def test_reader_read():
    r = BitReader(b"\xAB\xCD")
    assert r.read(0, 8) == 0xAB
    assert r.read(4, 8) == 0xBC
    assert r.read(0, 4) == 0xA
    assert r.read(12, 4) == 0xD
    assert r.read(16, 4) == 0  # past the end pads with zeros
    assert r.read(8, 16) == 0xCD00
