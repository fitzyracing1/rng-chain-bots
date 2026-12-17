"""The sandbox blockchain: mining by RNG draws, validation, balances, retargeting."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .block import GENESIS_PREV_HASH, REWARD_SENDER, Block, Transaction, merkle_root
from .miners import Miner

BLOCK_REWARD = 50
HASH_SPACE = 1 << 256


class ValidationError(Exception):
    """Raised when a block or transaction is rejected."""


@dataclass
class ChainParams:
    initial_difficulty: int = 64       # expected total draws per block
    target_draws: int = 64             # what retargeting aims for
    retarget_interval: int = 5         # retarget every N mined blocks
    max_adjust_factor: int = 4         # difficulty can change by at most 4x per retarget
    min_difficulty: int = 1
    max_difficulty: int = 1 << 32
    block_reward: int = BLOCK_REWARD
    genesis_allocations: Dict[str, int] = field(
        default_factory=lambda: {"alice": 1000, "bob": 1000, "carol": 500}
    )
    start_time: int = 1_700_000_000    # fixed so seeded runs are reproducible


def target_for(difficulty: int) -> int:
    """A draw wins if its proof value is below this target.

    Each draw succeeds with probability about 1/difficulty, so the expected
    number of draws to solve a block is about `difficulty`.
    """
    if difficulty < 1:
        raise ValueError("difficulty must be >= 1")
    return HASH_SPACE // difficulty


class Blockchain:
    def __init__(self, params: Optional[ChainParams] = None):
        self.params = params or ChainParams()
        self.blocks: List[Block] = [self._genesis()]
        self.pending: List[Transaction] = []
        self._clock = self.params.start_time

    # ---------------------------------------------------------------- genesis
    def _genesis(self) -> Block:
        allocs = [
            Transaction(REWARD_SENDER, acct, amt)
            for acct, amt in sorted(self.params.genesis_allocations.items())
        ]
        g = Block(
            index=0,
            timestamp=self.params.start_time,
            prev_hash=GENESIS_PREV_HASH,
            transactions=allocs,
            difficulty=self.params.initial_difficulty,
            miner="genesis",
            rng_source="none",
            random_number=0,
            draws=0,
        )
        g.hash = g.compute_hash()
        return g

    @property
    def tip(self) -> Block:
        return self.blocks[-1]

    @property
    def height(self) -> int:
        return len(self.blocks) - 1

    # ----------------------------------------------------------- transactions
    def balances(self, upto: Optional[int] = None) -> Dict[str, int]:
        """Balances after applying blocks 0..upto (default: whole chain)."""
        end = len(self.blocks) if upto is None else upto + 1
        bal: Dict[str, int] = {}
        for b in self.blocks[:end]:
            if b.index > 0:
                bal[b.miner] = bal.get(b.miner, 0) + self.params.block_reward
            for t in b.transactions:
                if t.sender != REWARD_SENDER:
                    bal[t.sender] = bal.get(t.sender, 0) - t.amount
                bal[t.recipient] = bal.get(t.recipient, 0) + t.amount
        return bal

    @staticmethod
    def check_transactions(txs: Sequence[Transaction], balances: Dict[str, int]) -> None:
        """Apply txs to a copy of balances; raise ValidationError on any problem."""
        bal = dict(balances)
        for t in txs:
            if not isinstance(t.amount, int) or isinstance(t.amount, bool) or t.amount <= 0:
                raise ValidationError(f"invalid amount {t.amount!r} from {t.sender}")
            if not t.sender or not t.recipient:
                raise ValidationError("sender and recipient are required")
            if t.sender == REWARD_SENDER:
                raise ValidationError("REWARD is reserved for genesis allocations")
            if t.sender == t.recipient:
                raise ValidationError(f"{t.sender} cannot send to itself")
            if bal.get(t.sender, 0) < t.amount:
                raise ValidationError(
                    f"overspend/double spend: {t.sender} has {bal.get(t.sender, 0)} SIM, tried to send {t.amount}"
                )
            bal[t.sender] -= t.amount
            bal[t.recipient] = bal.get(t.recipient, 0) + t.amount

    def add_transaction(self, sender: str, recipient: str, amount: int) -> Transaction:
        """Queue a transaction for the next block, rejecting invalid ones now."""
        t = Transaction(sender, recipient, amount)
        self.check_transactions(self.pending + [t], self.balances())
        self.pending.append(t)
        return t

    # ------------------------------------------------------------- difficulty
    def next_difficulty(self) -> int:
        """Difficulty for the next block, retargeted every retarget_interval blocks."""
        p = self.params
        last = self.tip
        h = self.height + 1  # index of the next block
        if h <= 1 or (h - 1) % p.retarget_interval != 0:
            return last.difficulty
        window = self.blocks[-p.retarget_interval:]
        avg = sum(b.draws for b in window) / len(window)
        if avg <= 0:
            return last.difficulty
        ratio = p.target_draws / avg
        ratio = max(1 / p.max_adjust_factor, min(p.max_adjust_factor, ratio))
        new = int(round(last.difficulty * ratio))
        return max(p.min_difficulty, min(p.max_difficulty, max(1, new)))

    # ----------------------------------------------------------------- mining
    def candidate(self, transactions: Optional[Sequence[Transaction]] = None) -> Block:
        txs = list(self.pending if transactions is None else transactions)
        self.check_transactions(txs, self.balances())
        self._clock += 1
        return Block(
            index=self.height + 1,
            timestamp=self._clock,
            prev_hash=self.tip.hash,
            transactions=txs,
            difficulty=self.next_difficulty(),
        )

    @staticmethod
    def solves(block: Block, miner_id: str, n: int) -> bool:
        return block.proof_value(miner=miner_id, random_number=n) < target_for(block.difficulty)

    def mine(self, miners: Sequence[Miner], transactions: Optional[Sequence[Transaction]] = None,
             max_draws: int = 50_000_000) -> Block:
        """Competing RNG miners draw in round-robin turns; the first winning draw wins.

        Returns the solved block, appended to the chain. Pending transactions
        included in the block are cleared.
        """
        if not miners:
            raise ValueError("need at least one miner")
        ids = [m.miner_id for m in miners]
        if len(set(ids)) != len(ids):
            raise ValueError("miner ids must be unique")
        cand = self.candidate(transactions)
        target = target_for(cand.difficulty)
        total = 0
        turn = 0
        while total < max_draws:
            m = miners[turn % len(miners)]
            turn += 1
            n = m.draw()
            total += 1
            if cand.proof_value(miner=m.miner_id, random_number=n) < target:
                cand.miner = m.miner_id
                cand.rng_source = m.label
                cand.random_number = n
                cand.draws = total
                cand.hash = cand.compute_hash()
                m.blocks_won += 1
                self.blocks.append(cand)
                if transactions is None:
                    self.pending = []
                return cand
        raise RuntimeError("no miner solved the block within max_draws")

    # ------------------------------------------------------------- validation
    def verify_block(self, block: Block, prev: Block, balances_before: Dict[str, int],
                     expected_difficulty: Optional[int] = None) -> None:
        """Re-verify one block from its stored random number. Raises on failure."""
        if block.index != prev.index + 1:
            raise ValidationError(f"block {block.index}: wrong index after {prev.index}")
        if block.prev_hash != prev.hash:
            raise ValidationError(f"block {block.index}: prev_hash does not match previous block")
        if block.compute_hash() != block.hash:
            raise ValidationError(f"block {block.index}: hash does not match contents (tampered)")
        if block.difficulty < 1:
            raise ValidationError(f"block {block.index}: bad difficulty")
        if expected_difficulty is not None and block.difficulty != expected_difficulty:
            raise ValidationError(
                f"block {block.index}: difficulty {block.difficulty} != expected {expected_difficulty}"
            )
        if block.random_number is None or not isinstance(block.random_number, int):
            raise ValidationError(f"block {block.index}: missing random number")
        if not block.miner:
            raise ValidationError(f"block {block.index}: missing miner")
        if block.proof_value() >= target_for(block.difficulty):
            raise ValidationError(
                f"block {block.index}: random number {block.random_number} does not solve the block (forged)"
            )
        self.check_transactions(block.transactions, balances_before)

    def validate(self) -> Tuple[bool, List[str]]:
        """Validate the whole chain. Returns (ok, list of problems)."""
        problems: List[str] = []
        g = self.blocks[0]
        ref = self._genesis()
        if g.to_dict() != ref.to_dict():
            problems.append("genesis block was altered")
        # replay with a scratch chain so retarget expectations can be recomputed
        scratch = Blockchain(self.params)
        for i in range(1, len(self.blocks)):
            b = self.blocks[i]
            try:
                expected = scratch.next_difficulty()
                self.verify_block(b, self.blocks[i - 1], scratch.balances(), expected)
                scratch.blocks.append(b)
            except ValidationError as e:
                problems.append(str(e))
                # continue with the stored block so later errors are still reported
                scratch.blocks.append(b)
        return (not problems), problems

    # ------------------------------------------------------------ persistence
    def to_dict(self) -> dict:
        return {"blocks": [b.to_dict() for b in self.blocks]}

    def copy(self) -> "Blockchain":
        return copy.deepcopy(self)
