import contextlib
import io
import json
import os
import tempfile
import unittest
from collections import Counter

from rng_chain.block import REWARD_SENDER, Transaction
from rng_chain.chain import Blockchain, ValidationError
from rng_chain_bots import (BASE_PRICES, SERVICE_KINDS, STAKE_POOL, Market, MarketConfig, Service,
                            find_work_proof, summarize, work_proof_ok)
from rng_chain_bots.market import Reputation
from rng_chain_bots.registry import Registry, Registration


def cfg(**kw):
    base = dict(seed=11, rounds=25, n_bots=8)
    base.update(kw)
    return MarketConfig(**base)


def chain_txs(chain):
    return [t for b in chain.blocks[1:] for t in b.transactions if t.sender != REWARD_SENDER]


class MarketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = Market(cfg()).run()
        cls.s = summarize(cls.m)

    def test_one_block_per_round(self):
        self.assertEqual(self.m.chain.height, 25)
        self.assertEqual(len(self.m.history), 26)

    def test_every_kind_has_a_seller(self):
        for k in SERVICE_KINDS:
            self.assertTrue(any(b.sells(k) for b in self.m.bots.values()), k)

    def test_trades_happen_for_several_kinds(self):
        self.assertGreater(len(self.m.trades), 50)
        self.assertGreaterEqual(len({t.kind for t in self.m.trades}), 4)

    def test_no_bot_buys_from_itself(self):
        self.assertTrue(all(t.buyer != t.seller for t in self.m.trades))

    def test_buyers_only_pick_registered_sellers(self):
        self.assertTrue(all(self.m.registry.is_registered(t.seller) for t in self.m.trades))

    def test_offers_exclude_self_and_unsold_kinds(self):
        for kind in SERVICE_KINDS:
            for b, svc, rep in self.m.offers(kind, "bot-01"):
                self.assertNotEqual(b.name, "bot-01")
                self.assertTrue(b.sells(kind))
                self.assertEqual(svc.kind, kind)

    def test_buyers_prefer_better_value(self):
        # with no exploration, a seller at half the price of rivals wins every sale of that kind
        m = Market(cfg(explore=0.0, rounds=0))
        for b in m.bots.values():
            b.buy_chance = 1.0
            for svc in b.services.values():
                svc.reliability = 1.0
        kind = next(k for k in SERVICE_KINDS if sum(b.sells(k) for b in m.bots.values()) >= 2)
        sellers = [b for b in m.bots.values() if b.sells(kind)]
        cheap = sellers[0]
        for b in sellers[1:]:
            b.services[kind].price = 2 * BASE_PRICES[kind]
        cheap.services[kind].price = BASE_PRICES[kind]
        for _ in range(5):
            m.step()
        picked = [t for t in m.trades if t.kind == kind and t.buyer != cheap.name]
        self.assertTrue(picked)
        self.assertTrue(all(t.seller == cheap.name for t in picked))


class PaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = Market(cfg(attacker_fakes=6)).run()
        cls.s = summarize(cls.m)

    def test_chain_valid(self):
        ok, problems = self.m.chain.validate()
        self.assertTrue(ok, problems)

    def test_ledger_equals_chain(self):
        self.assertEqual(Counter(chain_txs(self.m.chain)), Counter(self.m.ledger))
        self.assertEqual(self.m.chain.pending, [])

    def test_payment_in_its_round_block(self):
        blocks = {b.index: b for b in self.m.chain.blocks}
        for t in self.m.trades:
            self.assertEqual(t.block, t.round + 0)
            self.assertIn(Transaction(t.buyer, t.seller, t.price), blocks[t.block].transactions)

    def test_refund_in_same_block_after_payment(self):
        blocks = {b.index: b for b in self.m.chain.blocks}
        refunded = [t for t in self.m.trades if t.refunded]
        self.assertTrue(refunded)
        for t in refunded:
            txs = blocks[t.block].transactions
            self.assertIn(Transaction(t.seller, t.buyer, t.price), txs)

    def test_conservation_except_rewards(self):
        bal = self.m.chain.balances()
        self.assertEqual(sum(bal.values()), self.m.genesis_supply + self.m.cfg.block_reward * self.m.chain.height)
        self.assertTrue(self.s["supply"]["conserved"])

    def test_each_block_changes_supply_only_by_reward(self):
        prev = sum(self.m.chain.balances(upto=0).values())
        for i in range(1, self.m.chain.height + 1):
            cur = sum(self.m.chain.balances(upto=i).values())
            self.assertEqual(cur - prev, self.m.cfg.block_reward)
            prev = cur

    def test_no_negative_balances(self):
        for i in range(self.m.chain.height + 1):
            self.assertTrue(all(v >= 0 for v in self.m.chain.balances(upto=i).values()))

    def test_queue_rejects_overspend(self):
        m = Market(cfg(rounds=0))
        w = m._working_balances()
        self.assertFalse(m._queue("bot-01", "bot-02", w["bot-01"] + 1, "pay", w))
        self.assertTrue(m.rejected_tx)

    def test_queue_rejects_double_spend(self):
        m = Market(cfg(rounds=0))
        w = m._working_balances()
        amt = w["bot-01"]
        self.assertTrue(m._queue("bot-01", "bot-02", amt, "pay", w))
        self.assertFalse(m._queue("bot-01", "bot-03", amt, "pay", w))
        m.chain.mine(m.miners())
        self.assertTrue(m.chain.validate()[0])

    def test_chain_rejects_double_spend_block(self):
        c = self.m.chain.copy()
        bal = c.balances()
        with self.assertRaises(ValidationError):
            c.mine([b.miner for b in self.m.bots.values() if b.miner][:2],
                   transactions=[Transaction("bot-01", "bot-02", bal["bot-01"]),
                                 Transaction("bot-01", "bot-03", bal["bot-01"])])

    def test_tampered_payment_detected(self):
        c = self.m.chain.copy()
        b = next(b for b in c.blocks[1:] if b.transactions)
        t = b.transactions[0]
        b.transactions[0] = Transaction(t.sender, t.recipient, t.amount + 500)
        self.assertFalse(c.validate()[0])

    def test_tampered_payment_with_rehash_detected(self):
        c = self.m.chain.copy()
        b = next(b for b in c.blocks[1:] if b.transactions)
        t = b.transactions[0]
        b.transactions[0] = Transaction(t.sender, "thief", t.amount)
        b.hash = b.compute_hash()
        ok, problems = c.validate()
        self.assertFalse(ok)

    def test_removed_block_detected(self):
        c = self.m.chain.copy()
        del c.blocks[3]
        self.assertFalse(c.validate()[0])


class ReputationTests(unittest.TestCase):
    def test_prior_and_updates(self):
        r = Reputation()
        self.assertEqual(r.score, 0.5)
        r.good += 3
        self.assertAlmostEqual(r.score, 0.8)
        r.bad += 5
        self.assertAlmostEqual(r.score, 0.4)

    def test_market_reputation_matches_trades(self):
        m = Market(cfg(attacker_fakes=4, sybil_defense=False)).run()
        for name, rep in m.reputation.items():
            good = sum(1 for t in m.trades if t.seller == name and t.delivered)
            bad = sum(1 for t in m.trades if t.seller == name and not t.delivered)
            self.assertEqual((rep.good, rep.bad), (good, bad), name)

    def test_low_reputation_sellers_delisted(self):
        m = Market(cfg(attacker_fakes=8, sybil_defense=False)).run()
        for name, rep in m.reputation.items():
            if rep.trades >= 3 and rep.score < m.cfg.min_reputation:
                for kind in SERVICE_KINDS:
                    self.assertNotIn(name, [b.name for b, _, _ in m.offers(kind, "bot-01")])

    def test_fakes_sell_at_most_a_few_times_each(self):
        m = Market(cfg(attacker_fakes=8, sybil_defense=False, explore=0.0)).run()
        per = Counter(t.seller for t in m.trades if t.fake_seller)
        self.assertTrue(per)
        self.assertTrue(all(v <= 3 for v in per.values()), per)

    def test_honest_failures_refunded_fake_failures_not(self):
        m = Market(cfg(attacker_fakes=5, sybil_defense=False)).run()
        for t in m.trades:
            if not t.delivered:
                self.assertEqual(t.refunded, not t.fake_seller)


class PricingTests(unittest.TestCase):
    def test_raise_on_strong_demand(self):
        s = Service("storage", price=20, floor=5, reliability=0.9, sales_this_round=3)
        self.assertEqual(s.adjust_price([20]), 21)
        self.assertEqual(s.sales_this_round, 0)

    def test_cut_when_idle(self):
        s = Service("storage", price=20, floor=5, reliability=0.9, idle_rounds=2)
        self.assertEqual(s.adjust_price([20]), 19)

    def test_undercut_expensive(self):
        s = Service("storage", price=40, floor=5, reliability=0.9)
        self.assertEqual(s.adjust_price([10]), 38)

    def test_never_below_floor(self):
        s = Service("storage", price=6, floor=5, reliability=0.9, idle_rounds=5)
        for _ in range(20):
            s.idle_rounds = 5
            s.adjust_price([1])
        self.assertEqual(s.price, 5)

    def test_market_prices_move_and_respect_floors(self):
        m = Market(cfg(rounds=40)).run()
        s = summarize(m)
        self.assertTrue(any(v["avg_price_start"] != v["avg_price_end"] for v in s["services"].values()))
        for b in m.bots.values():
            for svc in b.services.values():
                self.assertGreaterEqual(svc.price, svc.floor)

    def test_starting_prices_near_base(self):
        m = Market(cfg(rounds=0))
        for b in m.bots.values():
            for k, svc in b.services.items():
                self.assertLessEqual(abs(svc.price - BASE_PRICES[k]), BASE_PRICES[k] * 0.35 + 1)


class SybilTests(unittest.TestCase):
    def test_work_proof_roundtrip(self):
        import random
        r = random.Random(1)
        n, used = find_work_proof("bot-x", lambda: r.getrandbits(64), 500, 100000)
        self.assertIsNotNone(n)
        self.assertTrue(work_proof_ok("bot-x", n, 500))
        self.assertFalse(work_proof_ok("bot-y", n, 500 * 1000))

    def test_proof_budget_exhausted(self):
        n, used = find_work_proof("bot-x", lambda: 1, 1 << 200, 50)
        self.assertIsNone(n)
        self.assertEqual(used, 50)

    def test_registry_verify(self):
        reg = Registry(defense=True, stake=25, work_difficulty=10)
        reg.entries["a"] = Registration("a", None, 25, "a")
        self.assertFalse(reg.verify("a"))
        self.assertFalse(reg.verify("missing"))

    def test_no_defense_all_fakes_listed(self):
        m = Market(cfg(attacker_fakes=15, sybil_defense=False))
        self.assertEqual(sum(1 for b in m.bots.values() if not b.honest and m.registry.is_registered(b.name)), 15)

    def test_defense_limits_fakes(self):
        m = Market(cfg(attacker_fakes=15, sybil_defense=True))
        listed = sum(1 for b in m.bots.values() if not b.honest and m.registry.is_registered(b.name))
        self.assertLessEqual(listed, m.cfg.attacker_sim // m.cfg.stake)
        self.assertTrue(all(m.registry.verify(n) for n in m.registry.entries))

    def test_defense_reduces_losses(self):
        off = summarize(Market(cfg(attacker_fakes=15, sybil_defense=False, rounds=40)).run())
        on = summarize(Market(cfg(attacker_fakes=15, sybil_defense=True, rounds=40)).run())
        self.assertLess(on["sybil"]["sim_lost_to_fakes"] * 2, off["sybil"]["sim_lost_to_fakes"])
        self.assertLess(on["sybil"]["scam_trades"], off["sybil"]["scam_trades"])

    def test_stakes_paid_on_chain(self):
        m = Market(cfg(attacker_fakes=5)).run()
        self.assertEqual(m.chain.balances().get(STAKE_POOL, 0), m.cfg.stake * len(m.registry.entries))
        stakes = [t for t, k in zip(m.ledger, m.tx_kinds) if k == "stake"]
        self.assertEqual(len(stakes), len(m.registry.entries))
        self.assertTrue(all(t in m.chain.blocks[1].transactions for t in stakes))

    def test_draw_budget_limits_fakes(self):
        m = Market(cfg(attacker_fakes=10, attacker_sim=10_000, attacker_draw_budget=3000))
        listed = sum(1 for b in m.bots.values() if not b.honest and m.registry.is_registered(b.name))
        self.assertLess(listed, 10)

    def test_fakes_do_not_buy_or_mine(self):
        m = Market(cfg(attacker_fakes=4, sybil_defense=False)).run()
        fakes = {n for n, b in m.bots.items() if not b.honest}
        self.assertFalse(any(t.buyer in fakes for t in m.trades))
        self.assertFalse(any(b.miner in fakes for b in m.chain.blocks[1:]))


class StatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = Market(cfg(rounds=30)).run()
        cls.s = summarize(cls.m)

    def test_most_bought_and_spend(self):
        counts = Counter(t.kind for t in self.m.trades)
        self.assertEqual(self.s["services"][self.s["most_bought"]]["purchases"], max(counts.values()))
        spends = [v["net_spend"] for v in self.s["services"].values()]
        self.assertEqual(self.s["services"][self.s["highest_spend"]]["net_spend"], max(spends))

    def test_purchases_add_up(self):
        self.assertEqual(sum(v["purchases"] for v in self.s["services"].values()), len(self.m.trades))
        self.assertEqual(self.s["trading"]["volume_sim"], sum(t.price for t in self.m.trades))

    def test_top_earners_sorted_and_revenue_correct(self):
        e = self.s["top_earners"]
        self.assertEqual([x["sales_revenue"] for x in e], sorted((x["sales_revenue"] for x in e), reverse=True))
        top = e[0]["bot"]
        self.assertEqual(e[0]["sales_revenue"],
                         sum(t.price for t in self.m.trades if t.seller == top and not t.refunded))

    def test_mining_income_matches_blocks(self):
        total = sum(x["blocks_mined"] for x in self.s["top_earners"])
        self.assertEqual(total, self.m.chain.height)

    def test_inflation(self):
        sup = self.s["supply"]
        self.assertEqual(sup["minted_by_block_rewards"], 30 * self.m.cfg.block_reward)
        self.assertAlmostEqual(sup["inflation_pct"], 100 * sup["minted_by_block_rewards"] / sup["genesis"], places=2)

    def test_velocity(self):
        avg = sum(h["supply"] for h in self.m.history) / len(self.m.history)
        self.assertAlmostEqual(self.s["trading"]["velocity"], round(self.s["trading"]["volume_sim"] / avg, 3))

    def test_price_trend_length(self):
        for k in SERVICE_KINDS:
            self.assertEqual(len(self.s["price_trend"][k]), 31)

    def test_json_serializable(self):
        self.assertEqual(json.loads(json.dumps(self.s)), self.s)


class DeterminismTests(unittest.TestCase):
    def test_same_seed_same_everything(self):
        a = summarize(Market(cfg(attacker_fakes=3)).run())
        b = summarize(Market(cfg(attacker_fakes=3)).run())
        self.assertEqual(a, b)

    def test_different_seed_differs(self):
        a = summarize(Market(cfg(seed=1)).run())
        b = summarize(Market(cfg(seed=2)).run())
        self.assertNotEqual(a["chain"]["tip_hash"], b["chain"]["tip_hash"])


class CliTests(unittest.TestCase):
    def test_demo_passes(self):
        from rng_chain_bots.__main__ import main
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["demo"])
        self.assertEqual(rc, 0)
        last = buf.getvalue().strip().splitlines()[-1]
        self.assertRegex(last, r"^Checks: (\d+)/\1 passed -> PASS$")

    def test_report_prints_stats_and_json(self):
        from rng_chain_bots.__main__ import main
        path = os.path.join(tempfile.mkdtemp(), "s.json")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["report", "--rounds", "15", "--json", path])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Most bought:", out)
        self.assertIn("Top earners", out)
        with open(path) as fh:
            self.assertEqual(json.load(fh)["config"]["rounds"], 15)

    def test_report_json_stdout(self):
        from rng_chain_bots.__main__ import main
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["report", "--rounds", "5", "--fakes", "3", "--no-defense", "--json", "-"])
        s = json.loads(buf.getvalue())
        self.assertEqual(s["sybil"]["fakes_registered"], 3)


if __name__ == "__main__":
    unittest.main()
