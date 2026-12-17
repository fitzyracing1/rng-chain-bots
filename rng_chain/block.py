"""Block and transaction data types, plus canonical hashing."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional

GENESIS_PREV_HASH = "0" * 64
REWARD_SENDER = "REWARD"  # pseudo-sender of the block reward; holds no balance


@dataclass(frozen=True)
class Transaction:
    """A simulated SIM coin transfer between named sandbox accounts."""
    sender: str
    recipient: str
    amount: int

    def to_dict(self) -> Dict[str, Any]:
        return {"sender": self.sender, "recipient": self.recipient, "amount": self.amount}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Transaction":
        return cls(sender=d["sender"], recipient=d["recipient"], amount=d["amount"])


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def merkle_root(transactions: List[Transaction]) -> str:
    """Hash of the transaction list (empty list hashes to sha256("[]"))."""
    return sha256_hex(canonical([t.to_dict() for t in transactions]))


@dataclass
class Block:
    index: int
    timestamp: int
    prev_hash: str
    transactions: List[Transaction]
    difficulty: int          # expected draws needed to solve this block
    miner: str = ""
    rng_source: str = ""     # label of the miner's RNG, e.g. "python-random(seeded)"
    random_number: Optional[int] = None  # the winning draw
    draws: int = 0           # total draws by all competing miners for this block
    hash: str = ""

    def header(self) -> Dict[str, Any]:
        """Everything the proof hashes over, except the random number itself."""
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "prev_hash": self.prev_hash,
            "merkle_root": merkle_root(self.transactions),
            "difficulty": self.difficulty,
            "miner": self.miner,
        }

    def proof_value(self, miner: Optional[str] = None, random_number: Optional[int] = None) -> int:
        """sha256(header with miner || random_number) as a 256-bit integer.

        Binding the miner id into the proof means a winning number found by one
        miner is useless to anyone else who tries to claim it.
        """
        h = self.header()
        if miner is not None:
            h["miner"] = miner
        n = self.random_number if random_number is None else random_number
        return int(sha256_hex(canonical(h) + "|" + str(n)), 16)

    def compute_hash(self) -> str:
        body = self.header()
        body["random_number"] = self.random_number
        body["rng_source"] = self.rng_source
        body["draws"] = self.draws
        return sha256_hex(canonical(body))

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["transactions"] = [t.to_dict() for t in self.transactions]
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Block":
        d = dict(d)
        d["transactions"] = [Transaction.from_dict(t) for t in d.get("transactions", [])]
        return cls(**d)
