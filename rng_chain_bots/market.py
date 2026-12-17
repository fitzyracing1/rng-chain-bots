"""The market loop: mine blocks, post offers, buy, pay on-chain, deliver, rate, reprice."""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from rng_chain.block import Transaction
from rng_chain.chain import Blockchain, ChainParams
from rng_chain.miners import Miner, SeededSource

from .bots import BASE_PRICES, DEMAND_WEIGHTS, SERVICE_KINDS, Bot, Service
from .registry import Registration, Registry, find_work_proof

STAKE_POOL = "STAKE-POOL"
ATTACKER = "mallory"


@dataclass
class MarketConfig:
    seed: int = 7
    rounds: int = 60
    n_bots: int = 10
    starting_sim: int = 200
    block_reward: int = 10
    difficulty: int = 32               # expected RNG draws per block
    sybil_defense: bool = True
    stake: int = 25
    work_difficulty: int = 2000        # expected draws for a registration proof
    attacker_fakes: int = 0            # fake sellers the attacker tries to list
    attacker_sim: int = 60             # attacker's own SIM for stakes
    attacker_draw_budget: int = 6000   # RNG draws the attacker can afford for proofs
    explore: float = 0.1               # chance a buyer tries a random seller
    min_reputation: float = 0.3        # sellers below this (after 3+ trades) are skipped


@dataclass
class Trade:
    round: int
    buyer: str
    seller: str
    kind: str
    price: int
    delivered: bool
    refunded: bool
    fake_seller: bool
    block: int = -1


@dataclass
class Reputation:
    good: int = 0
    bad: int = 0

    @property
    def score(self) -> float:
        # (successes + 1) / (trades + 2): a new seller starts at 0.5
        return (self.good + 1) / (self.good + self.bad + 2)

    @property
    def trades(self) -> int:
        return self.good + self.bad


class Market:
    def __init__(self, config: Optional[MarketConfig] = None):
        self.cfg = cfg = config or MarketConfig()
        self.rng = random.Random(cfg.seed)
        self.bots: Dict[str, Bot] = {}
        self.trades: List[Trade] = []
        self.ledger: List[Transaction] = []       # every tx the market queued, in order
        self.tx_kinds: List[str] = []             # "pay" / "refund" / "stake", parallel to ledger
        self.reputation: Dict[str, Reputation] = {}
        self.rejected_tx: List[str] = []
        self.history: List[dict] = []             # per-round snapshot
        self.registry = Registry(defense=cfg.sybil_defense, stake=cfg.stake,
                                 work_difficulty=cfg.work_difficulty)
        self.registration_draws: Dict[str, int] = {}
        self.fakes_attempted = 0
        self.round = 0
        self._make_bots()
        allocs = {b.name: cfg.starting_sim for b in self.bots.values() if b.miner is not None}
        if cfg.attacker_fakes:
            allocs[ATTACKER] = cfg.attacker_sim
        self.genesis_supply = sum(allocs.values())
        self.chain = Blockchain(ChainParams(
            initial_difficulty=cfg.difficulty, target_draws=cfg.difficulty,
            block_reward=cfg.block_reward, genesis_allocations=allocs,
        ))
        self._register_all()

    # ------------------------------------------------------------- setup
    def _make_bots(self) -> None:
        cfg, rng = self.cfg, self.rng
        for i in range(cfg.n_bots):
            name = f"bot-{i + 1:02d}"
            miner = Miner(name, SeededSource(rng.getrandbits(32)))
            n_services = 1 if rng.random() < 0.6 else 2
            # make sure every service kind has at least one seller
            first = SERVICE_KINDS[i % len(SERVICE_KINDS)]
            kinds = [first] + rng.sample([k for k in SERVICE_KINDS if k != first], n_services - 1)
            services = {}
            for k in kinds:
                base = BASE_PRICES[k]
                price = max(1, round(base * rng.uniform(0.8, 1.3)))
                services[k] = Service(kind=k, price=price, floor=max(1, round(base * 0.5)),
                                      reliability=round(rng.uniform(0.8, 0.99), 3))
            self.bots[name] = Bot(name=name, miner=miner, services=services, owner=name,
                                  buy_chance=round(rng.uniform(0.55, 0.85), 3))
        for j in range(cfg.attacker_fakes):
            name = f"{ATTACKER}-fake-{j + 1:02d}"
            services = {k: Service(kind=k, price=max(1, BASE_PRICES[k] // 2), floor=1, reliability=0.0)
                        for k in SERVICE_KINDS}
            self.bots[name] = Bot(name=name, miner=None, services=services, honest=False,
                                  buy_chance=0.0, owner=ATTACKER, funder=ATTACKER)

    def _queue(self, sender: str, recipient: str, amount: int, kind: str, working: Dict[str, int]) -> bool:
        """Queue a tx for the next block if it is valid against working balances."""
        t = Transaction(sender, recipient, amount)
        try:
            Blockchain.check_transactions([t], working)
        except Exception as e:  # ValidationError
            self.rejected_tx.append(str(e))
            return False
        working[sender] = working.get(sender, 0) - amount
        working[recipient] = working.get(recipient, 0) + amount
        self.chain.pending.append(t)
        self.ledger.append(t)
        self.tx_kinds.append(kind)
        return True

    def _working_balances(self) -> Dict[str, int]:
        bal = self.chain.balances()
        Blockchain.check_transactions(self.chain.pending, bal)
        for t in self.chain.pending:
            bal[t.sender] -= t.amount
            bal[t.recipient] = bal.get(t.recipient, 0) + t.amount
        return bal

    def _register_all(self) -> None:
        cfg = self.cfg
        working = self._working_balances()
        attacker_draws_left = cfg.attacker_draw_budget
        attacker_rng = random.Random(self.rng.getrandbits(32))
        for b in self.bots.values():
            is_fake = not b.honest
            if is_fake:
                self.fakes_attempted += 1
            if not self.registry.defense:
                self.registry.entries[b.name] = Registration(b.name, None, 0, "")
                self.reputation[b.name] = Reputation()
                continue
            payer = b.funder or b.name
            if working.get(payer, 0) < cfg.stake:
                continue  # cannot afford the stake
            if is_fake:
                draw = lambda r=attacker_rng: r.getrandbits(64)
                budget = attacker_draws_left
            else:
                draw = b.miner.draw
                budget = 50 * cfg.work_difficulty
            proof, used = find_work_proof(b.name, draw, cfg.work_difficulty, budget)
            if is_fake:
                attacker_draws_left -= used
            self.registration_draws[b.name] = used
            if proof is None:
                continue
            if not self._queue(payer, STAKE_POOL, cfg.stake, "stake", working):
                continue
            self.registry.entries[b.name] = Registration(b.name, proof, cfg.stake, payer)
            self.reputation[b.name] = Reputation()

    # ------------------------------------------------------------- market
    def offers(self, kind: str, buyer: str) -> List[tuple]:
        out = []
        for b in self.bots.values():
            if b.name == buyer or not b.sells(kind) or not self.registry.is_registered(b.name):
                continue
            if b.owner == self.bots[buyer].owner:
                continue
            rep = self.reputation[b.name]
            if rep.trades >= 3 and rep.score < self.cfg.min_reputation:
                continue  # delisted for bad reputation
            out.append((b, b.services[kind], rep.score))
        return out

    def miners(self) -> List[Miner]:
        ms = [b.miner for b in self.bots.values() if b.miner is not None]
        k = self.round % len(ms)  # rotate who draws first so nobody gets a fixed edge
        return ms[k:] + ms[:k]

    def step(self) -> dict:
        cfg, rng = self.cfg, self.rng
        self.round += 1
        working = self._working_balances()
        round_trades: List[Trade] = []
        buyers = [b for b in self.bots.values() if b.miner is not None]
        rng.shuffle(buyers)
        kinds = list(DEMAND_WEIGHTS)
        weights = [DEMAND_WEIGHTS[k] for k in kinds]
        for buyer in buyers:
            if rng.random() >= buyer.buy_chance:
                continue
            kind = rng.choices(kinds, weights)[0]
            budget = int(working.get(buyer.name, 0) * buyer.spend_fraction)
            cands = [c for c in self.offers(kind, buyer.name) if c[1].price <= budget]
            if not cands:
                continue
            if rng.random() < cfg.explore:
                seller, svc, _ = rng.choice(cands)
            else:
                seller, svc, _ = max(cands, key=lambda c: (c[2] / c[1].price, c[2], c[0].name))
            price = svc.price
            if not self._queue(buyer.name, seller.name, price, "pay", working):
                continue
            delivered = rng.random() < svc.reliability
            rep = self.reputation[seller.name]
            svc.sales += 1
            svc.sales_this_round += 1
            refunded = False
            if delivered:
                rep.good += 1
            else:
                rep.bad += 1
                svc.failures += 1
                if seller.honest:
                    refunded = self._queue(seller.name, buyer.name, price, "refund", working)
            round_trades.append(Trade(self.round, buyer.name, seller.name, kind, price,
                                      delivered, refunded, not seller.honest))
        block = self.chain.mine(self.miners())
        for t in round_trades:
            t.block = block.index
        self.trades.extend(round_trades)
        # sellers reprice
        for b in self.bots.values():
            for kind, svc in b.services.items():
                if svc.sales_this_round == 0:
                    svc.idle_rounds += 1
                else:
                    svc.idle_rounds = 0
                rivals = [o.services[kind].price for o in self.bots.values()
                          if o is not b and o.sells(kind) and o.honest and self.registry.is_registered(o.name)]
                if b.honest:
                    svc.adjust_price(rivals)
                else:
                    svc.sales_this_round = 0
        snap = {
            "round": self.round,
            "block": block.index,
            "miner": block.miner,
            "trades": len(round_trades),
            "volume": sum(t.price for t in round_trades),
            "supply": sum(self.chain.balances().values()),
            "avg_price": self._avg_prices(),
        }
        self.history.append(snap)
        return snap

    def _avg_prices(self) -> Dict[str, float]:
        out = {}
        for k in SERVICE_KINDS:
            ps = [b.services[k].price for b in self.bots.values()
                  if b.honest and b.sells(k) and self.registry.is_registered(b.name)]
            out[k] = round(sum(ps) / len(ps), 2) if ps else 0.0
        return out

    def run(self, rounds: Optional[int] = None) -> "Market":
        start = self._avg_prices()
        self.history.append({"round": 0, "block": 0, "miner": "genesis", "trades": 0, "volume": 0,
                             "supply": self.genesis_supply, "avg_price": start})
        for _ in range(self.cfg.rounds if rounds is None else rounds):
            self.step()
        return self
