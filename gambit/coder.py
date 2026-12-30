"""The shared interval coder.

The coder carries a half-open interval ``[lo, hi)`` of integers with
``hi <= 2**tb``.  It represents the real interval ``[lo/2**tb, hi/2**tb)``
that contains the *continuation*: the part of the coded bit stream that has
not been emitted yet.

Every step narrows the interval to one of ``n`` consecutive slices of equal
nominal width and then emits the leading binary digits both endpoints agree
on (renormalising the interval each time a digit is emitted).  Because
narrowing depends only on ``n``, never on which slice was picked, the decoder
reproduces the emitted digits from the slice indices alone.
"""

from __future__ import annotations


class IntervalCoder:
    __slots__ = ("lo", "hi", "tb")

    def __init__(self) -> None:
        self.lo = 0
        self.hi = 1 << 64
        self.tb = 64

    def ensure_sliceable(self, n: int) -> None:
        """Scale the state up (same real interval, finer grid) until each of
        the ``n`` slices has width >= 1 on the integer grid."""
        while self.hi - self.lo < n:
            self.lo <<= 1
            self.hi <<= 1
            self.tb += 1

    def slice_lo(self, n: int, d: int) -> int:
        w = self.hi - self.lo
        return self.lo + (w * d) // n

    def slice_hi(self, n: int, d: int) -> int:
        w = self.hi - self.lo
        return self.lo + (w * (d + 1)) // n

    def apply_slice(self, n: int, d: int) -> None:
        w = self.hi - self.lo
        lo = self.lo + (w * d) // n
        hi = self.lo + (w * (d + 1)) // n
        self.lo, self.hi = lo, hi

    def renorm(self) -> list[int]:
        """Emit and strip the leading digits both endpoints agree on."""
        out: list[int] = []
        half = 1 << (self.tb - 1)
        top = 1 << self.tb
        lo, hi = self.lo, self.hi
        while True:
            if hi <= half:
                out.append(0)
                lo <<= 1
                hi <<= 1
            elif lo >= half:
                out.append(1)
                lo = 2 * lo - top
                hi = 2 * hi - top
            else:
                break
        self.lo, self.hi = lo, hi
        return out
