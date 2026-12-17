"""Educational tests: compare RNG sources, and exploit a weak, predictable RNG.

Nothing here touches real cryptography or real funds; it only shows why a
miner whose random numbers come from a small, guessable seed is unsafe.

Setup for the attack: the weak miner mines solo, so each block's stored
`draws` equals the number of draws that miner made, and the stored
`random_number` is its last draw for that block. All of that is public.
"""
from __future__ import annotations

import statistics
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .block import Block
from .chain import Blockchain, ChainParams, target_for
from .miners import Miner, RNGSource, WeakSource

Factory = Callable[[int], RNGSource]


def compare_sources(sources: Sequence[Tuple[str, RNGSource]], blocks: int = 40,
                    params: Optional[ChainParams] = None) -> List[Dict[str, float]]:
    """Mine `blocks` solo blocks with each source and report draws statistics."""
    out = []
    for name, src in sources:
        chain = Blockchain(params or ChainParams(retarget_interval=10**9))
        miner = Miner(name, src)
        draws = [chain.mine([miner]).draws for _ in range(blocks)]
        ok, _ = chain.validate()
        out.append({
            "source": name,
            "blocks": blocks,
            "mean_draws": statistics.mean(draws),
            "median_draws": statistics.median(draws),
            "min_draws": min(draws),
            "max_draws": max(draws),
            "chain_valid": ok,
        })
    return out


def _replay_matches(src: RNGSource, blocks: Sequence[Block], miner_id: str) -> bool:
    for b in blocks:
        if b.miner != miner_id or b.draws < 1:
            return False
        last = None
        for _ in range(b.draws):
            last = src.draw()
        if last != b.random_number:
            return False
    return True


def recover_weak_seed(blocks: Sequence[Block], miner_id: str, seed_bits: int = 16,
                      factory: Optional[Factory] = None) -> List[int]:
    """Brute-force the small seed space using only public block data.

    Returns every seed whose draw stream reproduces the miner's winning numbers.
    """
    factory = factory or (lambda s: WeakSource(s, seed_bits))
    return [s for s in range(1 << seed_bits) if _replay_matches(factory(s), blocks, miner_id)]


def draws_made(blocks: Sequence[Block]) -> int:
    return sum(b.draws for b in blocks)


def predict_next_block(chain: Blockchain, miner_id: str, factory: Factory, seed: int,
                       already_drawn: int, max_draws: int = 50_000_000) -> Tuple[int, int]:
    """Predict the winning number and draw count for the next block, from the seed alone.

    Rebuilds the candidate exactly as the chain would (without mining it),
    recreates the generator, skips the draws already used, and replays.
    Returns (predicted_winning_number, predicted_draws).
    """
    saved_clock = chain._clock
    try:
        cand = chain.candidate([])
    finally:
        chain._clock = saved_clock  # predicting must not change the chain
    target = target_for(cand.difficulty)
    src = factory(seed)
    for _ in range(already_drawn):
        src.draw()
    for i in range(1, max_draws + 1):
        n = src.draw()
        if cand.proof_value(miner=miner_id, random_number=n) < target:
            return n, i
    raise RuntimeError("prediction did not find a winner")


def steal_attempt(block: Block, thief_id: str) -> bool:
    """Would the block's winning number verify if `thief_id` claimed it?

    The miner id is hashed into the proof, so copying someone else's winning
    number under another name should fail.
    """
    return block.proof_value(miner=thief_id, random_number=block.random_number) < target_for(block.difficulty)
