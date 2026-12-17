"""Scripted demo: python -m rng_chain demo"""
from __future__ import annotations

from typing import List, Tuple

from .attack import (compare_sources, draws_made, predict_next_block,
                     recover_weak_seed, steal_attempt)
from .chain import Blockchain, ChainParams, ValidationError
from .miners import (Miner, OsUrandomSource, SecretsSource, SeededSource, WeakSource)


class Checks:
    def __init__(self):
        self.results: List[Tuple[str, bool]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.results.append((name, bool(ok)))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    def summary(self) -> int:
        passed = sum(1 for _, ok in self.results if ok)
        total = len(self.results)
        print(f"\nChecks: {passed}/{total} passed -> {'PASS' if passed == total else 'FAIL'}")
        return 0 if passed == total else 1


def rejects(fn) -> bool:
    try:
        fn()
    except ValidationError:
        return True
    return False


def run_demo() -> int:
    c = Checks()
    params = ChainParams(initial_difficulty=48, target_draws=48, retarget_interval=4)
    chain = Blockchain(params)
    miners = [
        Miner("rng-alice", SeededSource(11)),
        Miner("rng-bob", SeededSource(22)),
        Miner("rng-carol", SecretsSource()),
        Miner("rng-dave", OsUrandomSource()),
    ]
    print("rng-chain demo: a sandbox blockchain mined by random number generators")
    print("SIM coins only; no real keys, wallets or cryptocurrency.\n")
    print("Genesis balances:", chain.balances())
    print("Miners:", ", ".join(f"{m.miner_id} [{m.label}]" for m in miners))

    print("\n== Mining: competing RNG miners ==")
    script = {
        1: [("alice", "bob", 120)],
        2: [("bob", "carol", 40)],
        3: [("carol", "alice", 15)],
        5: [("alice", "carol", 75), ("bob", "alice", 10)],
        7: [("carol", "bob", 30)],
    }
    for i in range(1, 13):
        for s, r, a in script.get(i, []):
            chain.add_transaction(s, r, a)
        b = chain.mine(miners)
        txs = ", ".join(f"{t.sender}->{t.recipient}:{t.amount}" for t in b.transactions) or "-"
        print(f"  block {b.index:2d} | winner {b.miner:9s} [{b.rng_source:22s}] | "
              f"winning number {b.random_number:>20d} | draws {b.draws:4d} | "
              f"difficulty {b.difficulty:3d} | txs {txs} | hash {b.hash[:12]}")

    print("\n== Results ==")
    for m in miners:
        print(f"  {m.miner_id:9s} [{m.label:22s}] blocks won {m.blocks_won:2d}, draws made {m.total_draws}")
    bal = chain.balances()
    print("  balances:", dict(sorted(bal.items())))
    avg = sum(b.draws for b in chain.blocks[1:]) / chain.height
    print(f"  average draws per block: {avg:.1f} (target {params.target_draws})")
    print("  difficulty over time:", [b.difficulty for b in chain.blocks])

    print("\n== Checks ==")
    ok, problems = chain.validate()
    c.check("full chain validates (every block re-verified from its stored random number)", ok, "; ".join(problems))
    winners = {b.miner for b in chain.blocks[1:]}
    c.check("more than one RNG miner won blocks", len(winners) >= 2, f"winners: {sorted(winners)}")
    rewards = sum(m.blocks_won for m in miners) * params.block_reward
    start = sum(params.genesis_allocations.values())
    c.check("block rewards paid: total SIM = genesis supply + rewards",
            sum(bal.values()) == start + rewards, f"{sum(bal.values())} == {start} + {rewards}")
    c.check("each winner's balance includes its rewards",
            all(bal.get(m.miner_id, 0) == m.blocks_won * params.block_reward for m in miners))

    # seeded determinism
    def seeded_run():
        ch = Blockchain(params)
        ms = [Miner("rng-alice", SeededSource(11)), Miner("rng-bob", SeededSource(22))]
        return [(b.miner, b.random_number, b.draws) for b in (ch.mine(ms) for _ in range(6))]
    c.check("same seeds reproduce the same winners, numbers and draws", seeded_run() == seeded_run())

    # tampering
    t = chain.copy(); t.blocks[3].transactions[0] = type(t.blocks[3].transactions[0])("bob", "carol", 999)
    ok, probs = t.validate()
    c.check("tampering with a transaction is detected", not ok, probs[0] if probs else "")

    t = chain.copy(); t.blocks[4].random_number += 1; t.blocks[4].hash = t.blocks[4].compute_hash()
    ok, probs = t.validate()
    c.check("changing the stored random number (re-hashed) fails the proof", not ok, probs[0] if probs else "")

    t = chain.copy(); t.blocks[2].miner = "rng-alice" if t.blocks[2].miner != "rng-alice" else "rng-bob"; t.blocks[2].hash = t.blocks[2].compute_hash()
    ok, probs = t.validate()
    c.check("rewriting the winner's name (re-hashed) fails the proof", not ok, probs[0] if probs else "")

    t = chain.copy(); t.blocks[5].prev_hash = "f" * 64; t.blocks[5].hash = t.blocks[5].compute_hash()
    ok, probs = t.validate()
    c.check("bad prev_hash breaks the chain", not ok, probs[0] if probs else "")

    t = chain.copy(); t.blocks[6].timestamp += 1
    ok, probs = t.validate()
    c.check("tampering with a timestamp (hash not updated) is detected", not ok, probs[0] if probs else "")

    # forged number: find a number that does not solve block 1
    b1 = chain.blocks[1]
    forged = next(n for n in range(100000) if not chain.solves(b1, b1.miner, n))
    t = chain.copy(); t.blocks[1].random_number = forged; t.blocks[1].hash = t.blocks[1].compute_hash()
    ok, probs = t.validate()
    c.check("forged random number is rejected", not ok, probs[0] if probs else "")

    # difficulty tampering
    t = chain.copy(); t.blocks[3].difficulty = 1; t.blocks[3].hash = t.blocks[3].compute_hash()
    ok, probs = t.validate()
    c.check("lowering a block's difficulty is rejected", not ok, probs[0] if probs else "")

    # overspend / double spend
    rich = max(bal, key=lambda k: bal[k] if k in ("alice", "bob", "carol") else -1)
    c.check("overspend is rejected",
            rejects(lambda: chain.add_transaction("alice", "bob", bal["alice"] + 1)))
    t = chain.copy()
    half = bal["bob"] // 2 + 1
    t.add_transaction("bob", "alice", half)
    c.check("double spend in the same block is rejected",
            rejects(lambda: t.add_transaction("bob", "carol", half)), f"bob has {bal['bob']}")
    t = chain.copy()
    t.add_transaction("carol", "alice", bal["carol"])
    t.mine(miners)
    c.check("double spend across blocks is rejected",
            rejects(lambda: t.add_transaction("carol", "bob", 1)), "carol spent everything in the previous block")
    c.check("negative or zero amounts are rejected",
            rejects(lambda: chain.add_transaction("alice", "bob", 0)) and
            rejects(lambda: chain.add_transaction("alice", "bob", -5)))

    # retargeting
    hard = Blockchain(ChainParams(initial_difficulty=8, target_draws=200, retarget_interval=4))
    hm = [Miner("m", SeededSource(5))]
    for _ in range(24):
        hard.mine(hm)
    hard_avg = sum(b.draws for b in hard.blocks[-8:]) / 8
    c.check("retarget raises difficulty when blocks are solved too fast",
            hard.tip.difficulty > 8 and hard_avg > 30,
            f"difficulty 8 -> {hard.tip.difficulty}, recent avg draws {hard_avg:.0f}, target 200")
    easy = Blockchain(ChainParams(initial_difficulty=400, target_draws=25, retarget_interval=4))
    em = [Miner("m", SeededSource(6))]
    for _ in range(24):
        easy.mine(em)
    easy_avg = sum(b.draws for b in easy.blocks[-8:]) / 8
    c.check("retarget lowers difficulty when blocks are solved too slowly",
            easy.tip.difficulty < 400 and easy_avg < 120,
            f"difficulty 400 -> {easy.tip.difficulty}, recent avg draws {easy_avg:.0f}, target 25")
    ok, _ = hard.validate(); ok2, _ = easy.validate()
    c.check("retargeted chains validate", ok and ok2)

    # RNG source comparison
    print("\n== RNG source comparison (solo miner, 40 blocks, difficulty 64) ==")
    rows = compare_sources([
        ("python-random(seed=1)", SeededSource(1)),
        ("secrets", SecretsSource()),
        ("os.urandom", OsUrandomSource()),
        ("weak-prng(seed=4242)", WeakSource(4242)),
    ], blocks=40)
    for r in rows:
        print(f"  {r['source']:22s} mean draws {r['mean_draws']:6.1f} | median {r['median_draws']:5.1f} | "
              f"min {r['min_draws']:3d} | max {r['max_draws']:4d} | valid {r['chain_valid']}")
    c.check("every RNG source produces valid blocks", all(r["chain_valid"] for r in rows))
    c.check("every RNG source averages near the difficulty (within 0.5x..1.6x of 64)",
            all(32 <= r["mean_draws"] <= 102 for r in rows))

    # weak RNG exploit
    print("\n== Educational attack: a weak RNG miner with a small (16-bit) seed ==")
    secret_seed = 4242
    weak_chain = Blockchain(ChainParams(initial_difficulty=64, target_draws=64, retarget_interval=10**9))
    weak = Miner("weak-miner", WeakSource(secret_seed))
    for _ in range(4):
        weak_chain.mine([weak])
    public = weak_chain.blocks[1:]
    print(f"  public data: " + ", ".join(f"(draws {b.draws}, winning {b.random_number})" for b in public))
    found = recover_weak_seed(public, "weak-miner", seed_bits=16)
    print(f"  brute force over 65536 seeds -> recovered: {found}")
    c.check("weak seed recovered from public block data alone", found == [secret_seed])
    factory = lambda s: WeakSource(s, 16)
    pred_n, pred_d = predict_next_block(weak_chain, "weak-miner", factory, found[0], draws_made(public))
    nxt = weak_chain.mine([weak])
    print(f"  predicted next block: winning number {pred_n}, draws {pred_d}")
    print(f"  actual    next block: winning number {nxt.random_number}, draws {nxt.draws}")
    c.check("with the seed known, the next winning number and draw count are predicted exactly",
            (pred_n, pred_d) == (nxt.random_number, nxt.draws))
    bound = all(b.proof_value(miner="attacker") != b.proof_value() for b in weak_chain.blocks[1:])
    lucky = sum(steal_attempt(b, "attacker") for b in weak_chain.blocks[1:])
    c.check("winning numbers are bound to the miner's name (proof changes with the name)",
            bound, f"copied numbers that happened to pass for 'attacker': {lucky} of {weak_chain.height}")
    strong = Blockchain(ChainParams(initial_difficulty=64, retarget_interval=10**9))
    sm = Miner("strong-miner", SecretsSource())
    for _ in range(4):
        strong.mine([sm])
    # a secrets miner has no seed; the weak-seed search finds nothing that explains it
    hits = recover_weak_seed(strong.blocks[1:], "strong-miner", seed_bits=12)
    c.check("the same seed search cannot explain a secrets-based miner (or finds no seed)",
            hits == [], f"hits: {hits}")

    return c.summary()
