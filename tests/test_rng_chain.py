import copy
import unittest

from rng_chain.attack import (compare_sources, draws_made, predict_next_block,
                              recover_weak_seed, steal_attempt)
from rng_chain.block import GENESIS_PREV_HASH, Block, Transaction
from rng_chain.chain import Blockchain, ChainParams, ValidationError, target_for
from rng_chain.demo import run_demo
from rng_chain.miners import (Miner, OsUrandomSource, SecretsSource, SeededSource,
                              WeakSource)


def seeded_miners(*seeds, prefix="m"):
    return [Miner(f"{prefix}{i}", SeededSource(s)) for i, s in enumerate(seeds)]


def small_chain(**kw):
    p = dict(initial_difficulty=16, target_draws=16, retarget_interval=4)
    p.update(kw)
    return Blockchain(ChainParams(**p))


class TestGenesisAndBlocks(unittest.TestCase):
    def test_genesis(self):
        c = Blockchain()
        g = c.blocks[0]
        self.assertEqual(g.index, 0)
        self.assertEqual(g.prev_hash, GENESIS_PREV_HASH)
        self.assertEqual(g.hash, g.compute_hash())
        self.assertEqual(c.height, 0)

    def test_genesis_allocations(self):
        c = Blockchain()
        self.assertEqual(c.balances(), {"alice": 1000, "bob": 1000, "carol": 500})

    def test_block_roundtrip_dict(self):
        c = small_chain()
        b = c.mine(seeded_miners(1))
        self.assertEqual(Block.from_dict(b.to_dict()).to_dict(), b.to_dict())

    def test_hash_changes_with_any_field(self):
        c = small_chain()
        b = c.mine(seeded_miners(1))
        base = b.compute_hash()
        for field, value in [("timestamp", b.timestamp + 1), ("prev_hash", "a" * 64),
                             ("miner", "other"), ("random_number", b.random_number + 1),
                             ("difficulty", b.difficulty + 1), ("draws", b.draws + 1),
                             ("index", b.index + 1)]:
            m = copy.deepcopy(b)
            setattr(m, field, value)
            self.assertNotEqual(m.compute_hash(), base, field)


class TestTarget(unittest.TestCase):
    def test_target_scales_inversely(self):
        self.assertEqual(target_for(1), 1 << 256)
        self.assertEqual(target_for(2), 1 << 255)
        self.assertLess(target_for(100), target_for(10))

    def test_bad_difficulty(self):
        with self.assertRaises(ValueError):
            target_for(0)


class TestMining(unittest.TestCase):
    def test_mined_block_is_linked_and_valid(self):
        c = small_chain()
        b = c.mine(seeded_miners(1, 2))
        self.assertEqual(b.index, 1)
        self.assertEqual(b.prev_hash, c.blocks[0].hash)
        self.assertEqual(b.hash, b.compute_hash())
        self.assertTrue(c.solves(b, b.miner, b.random_number))
        self.assertGreaterEqual(b.draws, 1)
        self.assertIn(b.miner, {"m0", "m1"})
        self.assertEqual(c.validate(), (True, []))

    def test_draws_counted_across_miners(self):
        c = small_chain(initial_difficulty=64, target_draws=64)
        ms = seeded_miners(3, 4, 5)
        total_blocks_draws = 0
        for _ in range(10):
            total_blocks_draws += c.mine(ms).draws
        self.assertEqual(sum(m.total_draws for m in ms), total_blocks_draws)

    def test_winner_gets_credit_and_reward(self):
        c = small_chain()
        ms = seeded_miners(7, 8)
        for _ in range(5):
            c.mine(ms)
        self.assertEqual(sum(m.blocks_won for m in ms), 5)
        bal = c.balances()
        for m in ms:
            self.assertEqual(bal.get(m.miner_id, 0), m.blocks_won * c.params.block_reward)

    def test_reward_amount_configurable(self):
        c = small_chain(block_reward=7)
        b = c.mine(seeded_miners(1))
        self.assertEqual(c.balances()[b.miner], 7)

    def test_pending_transactions_included_and_cleared(self):
        c = small_chain()
        c.add_transaction("alice", "bob", 10)
        b = c.mine(seeded_miners(1))
        self.assertEqual(b.transactions, [Transaction("alice", "bob", 10)])
        self.assertEqual(c.pending, [])
        self.assertEqual(c.balances()["bob"], 1010)

    def test_explicit_transactions_argument(self):
        c = small_chain()
        c.add_transaction("alice", "bob", 10)
        b = c.mine(seeded_miners(1), transactions=[Transaction("carol", "bob", 5)])
        self.assertEqual(b.transactions, [Transaction("carol", "bob", 5)])
        self.assertEqual(len(c.pending), 1)

    def test_multiple_miners_can_win(self):
        c = small_chain()
        ms = seeded_miners(1, 2, 3, 4)
        for _ in range(30):
            c.mine(ms)
        self.assertGreaterEqual(sum(1 for m in ms if m.blocks_won), 3)

    def test_no_miners_or_duplicate_ids_rejected(self):
        c = small_chain()
        with self.assertRaises(ValueError):
            c.mine([])
        with self.assertRaises(ValueError):
            c.mine([Miner("x", SeededSource(1)), Miner("x", SeededSource(2))])

    def test_max_draws_guard(self):
        c = small_chain(initial_difficulty=1 << 30, target_draws=1 << 30)
        with self.assertRaises(RuntimeError):
            c.mine(seeded_miners(1), max_draws=50)

    def test_timestamps_increase(self):
        c = small_chain()
        for _ in range(3):
            c.mine(seeded_miners(1))
        ts = [b.timestamp for b in c.blocks]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual(len(set(ts)), len(ts))

    def test_sources_all_mine_valid_blocks(self):
        for src in (SeededSource(9), SecretsSource(), OsUrandomSource(), WeakSource(123)):
            c = small_chain()
            m = Miner("solo", src)
            for _ in range(5):
                c.mine([m])
            self.assertEqual(c.validate(), (True, []), src.label)
            self.assertEqual(c.blocks[1].rng_source, src.label)


class TestDeterminism(unittest.TestCase):
    def run_chain(self, seeds):
        c = small_chain()
        ms = [Miner(f"m{i}", SeededSource(s)) for i, s in enumerate(seeds)]
        for i in range(8):
            if i % 2 == 0:
                c.add_transaction("alice", "bob", i + 1)
            c.mine(ms)
        return [b.to_dict() for b in c.blocks]

    def test_same_seeds_same_chain(self):
        self.assertEqual(self.run_chain([1, 2]), self.run_chain([1, 2]))

    def test_different_seeds_differ(self):
        self.assertNotEqual(self.run_chain([1, 2]), self.run_chain([3, 4]))

    def test_seeded_source_sequence_repeats(self):
        a, b = SeededSource(42), SeededSource(42)
        self.assertEqual([a.draw() for _ in range(20)], [b.draw() for _ in range(20)])

    def test_secrets_not_seeded(self):
        with self.assertRaises(NotImplementedError):
            SecretsSource().clone_from_seed()


class TestTransactions(unittest.TestCase):
    def test_transfer_updates_balances(self):
        c = small_chain()
        c.add_transaction("alice", "bob", 250)
        c.mine(seeded_miners(1))
        bal = c.balances()
        self.assertEqual((bal["alice"], bal["bob"]), (750, 1250))

    def test_overspend_rejected_on_submit(self):
        c = small_chain()
        with self.assertRaises(ValidationError):
            c.add_transaction("alice", "bob", 1001)

    def test_spend_exact_balance_ok(self):
        c = small_chain()
        c.add_transaction("carol", "bob", 500)
        c.mine(seeded_miners(1))
        self.assertEqual(c.balances()["carol"], 0)

    def test_double_spend_same_block(self):
        c = small_chain()
        c.add_transaction("carol", "bob", 300)
        with self.assertRaises(ValidationError):
            c.add_transaction("carol", "alice", 300)

    def test_double_spend_across_blocks(self):
        c = small_chain()
        c.add_transaction("carol", "bob", 500)
        c.mine(seeded_miners(1))
        with self.assertRaises(ValidationError):
            c.add_transaction("carol", "alice", 1)

    def test_pending_counts_against_balance(self):
        c = small_chain()
        c.add_transaction("alice", "bob", 600)
        with self.assertRaises(ValidationError):
            c.add_transaction("alice", "carol", 600)

    def test_bad_amounts(self):
        c = small_chain()
        for amt in (0, -1, 1.5, True, "5"):
            with self.assertRaises(ValidationError, msg=repr(amt)):
                c.add_transaction("alice", "bob", amt)

    def test_self_send_and_empty_names_and_reward_sender(self):
        c = small_chain()
        with self.assertRaises(ValidationError):
            c.add_transaction("alice", "alice", 1)
        with self.assertRaises(ValidationError):
            c.add_transaction("", "bob", 1)
        with self.assertRaises(ValidationError):
            c.add_transaction("REWARD", "bob", 1)

    def test_unknown_sender_has_no_funds(self):
        c = small_chain()
        with self.assertRaises(ValidationError):
            c.add_transaction("mallory", "bob", 1)

    def test_mining_rejects_invalid_explicit_transactions(self):
        c = small_chain()
        with self.assertRaises(ValidationError):
            c.mine(seeded_miners(1), transactions=[Transaction("carol", "bob", 501)])
        self.assertEqual(c.height, 0)

    def test_miner_can_spend_reward_later(self):
        c = small_chain()
        ms = [Miner("miner", SeededSource(1))]
        c.mine(ms)
        c.add_transaction("miner", "alice", 50)
        c.mine(ms)
        self.assertEqual(c.balances()["alice"], 1050)
        self.assertEqual(c.validate(), (True, []))


class TestValidationAndTampering(unittest.TestCase):
    def setUp(self):
        self.c = small_chain()
        ms = seeded_miners(1, 2)
        for i in range(6):
            self.c.add_transaction("alice", "bob", i + 1)
            self.c.mine(ms)

    def assertInvalid(self, chain, needle=None):
        ok, problems = chain.validate()
        self.assertFalse(ok)
        if needle:
            self.assertTrue(any(needle in p for p in problems), problems)

    def rehash(self, b):
        b.hash = b.compute_hash()

    def test_valid_chain(self):
        self.assertEqual(self.c.validate(), (True, []))

    def test_tamper_transaction_amount(self):
        t = self.c.copy()
        t.blocks[2].transactions[0] = Transaction("alice", "bob", 900)
        self.assertInvalid(t, "tampered")

    def test_tamper_transaction_and_rehash_breaks_link(self):
        t = self.c.copy()
        t.blocks[2].transactions[0] = Transaction("alice", "bob", 900)
        self.rehash(t.blocks[2])
        self.assertInvalid(t, "prev_hash")

    def test_tamper_random_number_without_rehash(self):
        t = self.c.copy()
        t.blocks[3].random_number += 1
        self.assertInvalid(t, "tampered")

    def test_changed_random_number_rehashed_fails_proof(self):
        t = self.c.copy()
        b = t.blocks[3]
        b.random_number = next(n for n in range(10**6) if not t.solves(b, b.miner, n))
        self.rehash(b)
        self.assertInvalid(t, "forged")

    def test_forged_number_missing(self):
        t = self.c.copy()
        t.blocks[1].random_number = None
        self.rehash(t.blocks[1])
        self.assertInvalid(t, "missing random number")

    def test_rewrite_winner_rehashed_fails(self):
        t = self.c.copy()
        b = t.blocks[2]
        b.miner = next(f"someone-{i}" for i in range(1000) if not t.solves(b, f"someone-{i}", b.random_number))
        self.rehash(b)
        self.assertInvalid(t, "forged")

    def test_bad_prev_hash(self):
        t = self.c.copy()
        t.blocks[4].prev_hash = "f" * 64
        self.rehash(t.blocks[4])
        self.assertInvalid(t, "prev_hash")

    def test_tamper_timestamp(self):
        t = self.c.copy()
        t.blocks[1].timestamp += 5
        self.assertInvalid(t, "tampered")

    def test_removed_block_breaks_chain(self):
        t = self.c.copy()
        del t.blocks[3]
        self.assertInvalid(t)

    def test_reordered_blocks_break_chain(self):
        t = self.c.copy()
        t.blocks[2], t.blocks[3] = t.blocks[3], t.blocks[2]
        self.assertInvalid(t)

    def test_altered_genesis(self):
        t = self.c.copy()
        t.blocks[0].transactions[0] = Transaction("REWARD", "alice", 10**9)
        t.blocks[0].hash = t.blocks[0].compute_hash()
        self.assertInvalid(t, "genesis")

    def test_difficulty_lowered(self):
        t = self.c.copy()
        t.blocks[2].difficulty = 1
        self.rehash(t.blocks[2])
        self.assertInvalid(t, "difficulty")

    def test_double_spend_injected_into_block(self):
        t = self.c.copy()
        b = t.blocks[5]
        b.transactions = [Transaction("carol", "bob", 400), Transaction("carol", "alice", 400)]
        self.rehash(b)
        ok, problems = t.validate()
        self.assertFalse(ok)

    def test_verify_block_directly(self):
        c = self.c
        c.verify_block(c.blocks[1], c.blocks[0], c.balances(upto=0), c.blocks[1].difficulty)
        bad = copy.deepcopy(c.blocks[1])
        bad.prev_hash = "1" * 64
        with self.assertRaises(ValidationError):
            c.verify_block(bad, c.blocks[0], c.balances(upto=0))

    def test_balances_upto(self):
        c = self.c
        self.assertEqual(c.balances(upto=0), {"alice": 1000, "bob": 1000, "carol": 500})
        self.assertEqual(c.balances(upto=c.height), c.balances())

    def test_copy_is_independent(self):
        t = self.c.copy()
        t.blocks[1].miner = "zzz"
        self.assertNotEqual(t.blocks[1].miner, self.c.blocks[1].miner)


class TestRetarget(unittest.TestCase):
    def test_no_retarget_before_interval(self):
        c = small_chain(initial_difficulty=20, target_draws=20, retarget_interval=4)
        ms = seeded_miners(1)
        for _ in range(4):
            c.mine(ms)
            self.assertEqual(c.tip.difficulty, 20)

    def test_difficulty_rises_when_too_fast(self):
        c = small_chain(initial_difficulty=4, target_draws=128, retarget_interval=4)
        ms = seeded_miners(2)
        for _ in range(20):
            c.mine(ms)
        self.assertGreater(c.tip.difficulty, 4)
        self.assertEqual(c.validate(), (True, []))

    def test_difficulty_falls_when_too_slow(self):
        c = small_chain(initial_difficulty=512, target_draws=16, retarget_interval=4)
        ms = seeded_miners(3)
        for _ in range(20):
            c.mine(ms)
        self.assertLess(c.tip.difficulty, 512)
        self.assertEqual(c.validate(), (True, []))

    def test_average_draws_moves_toward_target(self):
        c = small_chain(initial_difficulty=4, target_draws=100, retarget_interval=4)
        ms = seeded_miners(4)
        for _ in range(60):
            c.mine(ms)
        early = sum(b.draws for b in c.blocks[1:9]) / 8
        late = sum(b.draws for b in c.blocks[-24:]) / 24
        self.assertGreater(late, early)
        self.assertGreater(late, 40)

    def test_adjust_factor_limited(self):
        c = small_chain(initial_difficulty=4, target_draws=10**6, retarget_interval=2, max_adjust_factor=4)
        ms = seeded_miners(5)
        prev = c.tip.difficulty
        for _ in range(6):
            b = c.mine(ms)
            self.assertLessEqual(b.difficulty, prev * 4)
            prev = b.difficulty

    def test_min_difficulty_floor(self):
        c = small_chain(initial_difficulty=64, target_draws=1, retarget_interval=1, min_difficulty=3)
        ms = seeded_miners(6)
        for _ in range(30):
            c.mine(ms)
        self.assertGreaterEqual(min(b.difficulty for b in c.blocks), 3)

    def test_max_difficulty_cap(self):
        c = small_chain(initial_difficulty=4, target_draws=10**6, retarget_interval=1, max_difficulty=32)
        ms = seeded_miners(7)
        for _ in range(10):
            c.mine(ms)
        self.assertLessEqual(max(b.difficulty for b in c.blocks), 32)


class TestWeakRNGAttack(unittest.TestCase):
    def weak_chain(self, seed, blocks=4, bits=16):
        c = Blockchain(ChainParams(initial_difficulty=32, target_draws=32, retarget_interval=10**9))
        m = Miner("weak", WeakSource(seed, bits))
        for _ in range(blocks):
            c.mine([m])
        return c, m

    def test_recover_seed_from_public_data(self):
        c, _ = self.weak_chain(4242)
        self.assertEqual(recover_weak_seed(c.blocks[1:], "weak", 16), [4242])

    def test_recover_other_seeds(self):
        for seed in (0, 1, 65535, 777):
            c, _ = self.weak_chain(seed, blocks=3)
            self.assertIn(seed, recover_weak_seed(c.blocks[1:], "weak", 16))

    def test_prediction_matches_next_block(self):
        c, m = self.weak_chain(1234)
        public = list(c.blocks[1:])
        seed = recover_weak_seed(public, "weak", 16)[0]
        pred = predict_next_block(c, "weak", lambda s: WeakSource(s, 16), seed, draws_made(public))
        height_before = c.height
        nxt = c.mine([m])
        self.assertEqual(c.height, height_before + 1)
        self.assertEqual(pred, (nxt.random_number, nxt.draws))

    def test_prediction_does_not_mutate_chain(self):
        c, _ = self.weak_chain(99, blocks=2)
        before = c.to_dict()
        clock = c._clock
        predict_next_block(c, "weak", lambda s: WeakSource(s, 16), 99, draws_made(c.blocks[1:]))
        self.assertEqual(c.to_dict(), before)
        self.assertEqual(c._clock, clock)

    def test_wrong_miner_name_not_recovered(self):
        c, _ = self.weak_chain(55)
        self.assertEqual(recover_weak_seed(c.blocks[1:], "other", 16), [])

    def test_proof_is_bound_to_miner_name(self):
        c, _ = self.weak_chain(8, blocks=5)
        for b in c.blocks[1:]:
            self.assertTrue(steal_attempt(b, "weak"))
            self.assertNotEqual(b.proof_value(miner="attacker"), b.proof_value())

    def test_copied_winning_number_rarely_works_for_other_miner(self):
        # Binding is probabilistic per block (about 1/difficulty chance of a lucky hit),
        # so check statistically at high difficulty.
        c = Blockchain(ChainParams(initial_difficulty=4096, target_draws=4096, retarget_interval=10**9))
        m = Miner("weak", WeakSource(8))
        blocks = [c.mine([m]) for _ in range(6)]
        stolen = sum(steal_attempt(b, "attacker") for b in blocks)
        self.assertLessEqual(stolen, 1)

    def test_weak_seed_bounds(self):
        with self.assertRaises(ValueError):
            WeakSource(1 << 16)
        with self.assertRaises(ValueError):
            WeakSource(-1)

    def test_compare_sources(self):
        rows = compare_sources([("seeded", SeededSource(1)), ("secrets", SecretsSource())], blocks=15)
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertTrue(r["chain_valid"])
            self.assertEqual(r["blocks"], 15)
            self.assertGreater(r["mean_draws"], 0)


class TestDemoAndCLI(unittest.TestCase):
    def test_demo_passes(self):
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_demo()
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn("25/25 passed -> PASS", buf.getvalue())

    def test_cli_demo(self):
        import contextlib, io
        from rng_chain.__main__ import main
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["demo"]), 0)

    def test_cli_no_command(self):
        import contextlib, io
        from rng_chain.__main__ import main
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([]), 2)


if __name__ == "__main__":
    unittest.main()
