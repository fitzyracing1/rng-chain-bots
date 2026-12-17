"""RNG sources and RNG miners.

A miner "mines" by drawing random numbers from its own RNG until one of them,
combined with the block header, hashes below the difficulty target.
"""
from __future__ import annotations

import os
import random
import secrets
from typing import List, Optional, Sequence, Tuple


class RNGSource:
    """Draws 64-bit random numbers. Subclasses pick the underlying generator."""
    label = "rng"
    predictable = False

    def draw(self) -> int:
        raise NotImplementedError

    def clone_from_seed(self) -> "RNGSource":
        raise NotImplementedError("this source has no seed")


class SeededSource(RNGSource):
    """Python's random.Random (Mersenne Twister) with a fixed seed. Reproducible."""
    label = "python-random(seeded)"
    predictable = True

    def __init__(self, seed: int):
        self.seed = seed
        self._r = random.Random(seed)

    def draw(self) -> int:
        return self._r.getrandbits(64)

    def clone_from_seed(self) -> "SeededSource":
        return SeededSource(self.seed)


class SecretsSource(RNGSource):
    """The OS cryptographic RNG via secrets. Not reproducible or predictable."""
    label = "secrets(os-csprng)"

    def draw(self) -> int:
        return secrets.randbits(64)


class OsUrandomSource(RNGSource):
    """The OS RNG via os.urandom. Not reproducible or predictable."""
    label = "os.urandom"

    def draw(self) -> int:
        return int.from_bytes(os.urandom(8), "big")


class WeakSource(RNGSource):
    """A deliberately weak generator: a small seed space (default 16 bits).

    Educational only. If someone learns or guesses the seed, every past and
    future draw is known.
    """
    label = "weak-prng(small-seed)"
    predictable = True

    def __init__(self, seed: int, seed_bits: int = 16):
        if not 0 <= seed < (1 << seed_bits):
            raise ValueError("seed outside the weak seed space")
        self.seed = seed
        self.seed_bits = seed_bits
        self._r = random.Random(seed)

    def draw(self) -> int:
        return self._r.getrandbits(64)

    def clone_from_seed(self) -> "WeakSource":
        return WeakSource(self.seed, self.seed_bits)


class DrawLog:
    """Wraps a source and records every number it drew, in order."""

    def __init__(self, source: RNGSource):
        self.source = source
        self.draws: List[int] = []

    @property
    def label(self) -> str:
        return self.source.label

    def draw(self) -> int:
        n = self.source.draw()
        self.draws.append(n)
        return n


class Miner:
    def __init__(self, miner_id: str, source: RNGSource, record_draws: bool = False):
        self.miner_id = miner_id
        self.source = DrawLog(source) if record_draws else source
        self.total_draws = 0
        self.blocks_won = 0

    @property
    def label(self) -> str:
        return self.source.label

    def draw(self) -> int:
        self.total_draws += 1
        return self.source.draw()

    @property
    def draw_history(self) -> Optional[List[int]]:
        return getattr(self.source, "draws", None)


def make_miners(spec: Sequence[Tuple[str, RNGSource]], record_draws: bool = False) -> List[Miner]:
    return [Miner(mid, src, record_draws=record_draws) for mid, src in spec]
