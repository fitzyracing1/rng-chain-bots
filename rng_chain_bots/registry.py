"""Seller registry with an optional sybil defense.

Without the defense, anyone can list a seller name for free, so one attacker can
flood the market with fake sellers.

With the defense on, registering a seller needs two things:
  1. a mined-work proof: the bot draws random numbers from its RNG until
     sha256("register|<name>|<n>") falls under a target, like mining a tiny block
     (about work_difficulty draws on average). Anyone can re-check the proof.
  2. a stake: STAKE SIM paid on-chain to the STAKE-POOL account. Fresh fake
     accounts have no SIM, so whoever runs them must fund every stake.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple

from rng_chain.block import sha256_hex

HASH_SPACE = 1 << 256


def _proof_value(name: str, n: int) -> int:
    return int(sha256_hex(f"register|{name}|{n}"), 16)


def work_proof_ok(name: str, n: int, work_difficulty: int) -> bool:
    return _proof_value(name, n) < HASH_SPACE // max(1, work_difficulty)


def find_work_proof(name: str, draw: Callable[[], int], work_difficulty: int,
                    max_draws: int) -> Tuple[Optional[int], int]:
    """Draw until a proof is found or max_draws is used. Returns (number or None, draws used)."""
    used = 0
    while used < max_draws:
        n = draw()
        used += 1
        if work_proof_ok(name, n, work_difficulty):
            return n, used
    return None, used


@dataclass
class Registration:
    name: str
    proof: Optional[int]
    stake: int
    funder: str


@dataclass
class Registry:
    defense: bool
    stake: int = 25
    work_difficulty: int = 2000
    entries: Dict[str, Registration] = field(default_factory=dict)

    def is_registered(self, name: str) -> bool:
        return name in self.entries

    def verify(self, name: str) -> bool:
        """Re-check a registration from what is stored (only meaningful with defense on)."""
        r = self.entries.get(name)
        if r is None:
            return False
        if not self.defense:
            return True
        return r.proof is not None and work_proof_ok(name, r.proof, self.work_difficulty) and r.stake >= self.stake
