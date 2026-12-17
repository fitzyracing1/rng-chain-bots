"""Scripted, seeded demo of the bot economy with PASS/FAIL checks."""
from __future__ import annotations

import copy
import json
import os
import tempfile
from collections import Counter
from typing import List, Optional, Tuple

from rng_chain.block import REWARD_SENDER, Transaction
from rng_chain.chain import Blockchain, ValidationError

from .market import STAKE_POOL, Market, MarketConfig
from .registry import work_proof_ok
from .stats import summarize

SEED = 7


def headline_config(**kw) -> MarketConfig:
    base = dict(seed=SEED, rounds=60, n_bots=10)
    base.update(kw)
    return MarketConfig(**base)


def chain_txs(chain: Blockchain) -> List[Transaction]:
    return [t for b in chain.blocks[1:] for t in b.transactions if t.sender != REWARD_SENDER]


def print_report(s: dict, out=print) -> None:
    c, sup, tr = s["config"], s["supply"], s["trading"]
    out(f"Market: {c['bots']} bots, {c['rounds']} rounds, seed {c['seed']}, "
        f"sybil defense {'on' if c['sybil_defense'] else 'off'}, fake sellers tried {c['attacker_fakes']}")
    out(f"Chain: height {s['chain']['height']}, valid {s['chain']['valid']}, tip {s['chain']['tip_hash'][:16]}...")
    out(f"Purchases: {tr['purchases']}  volume {tr['volume_sim']} SIM  refunds {tr['refunds']}  "
        f"failed deliveries {tr['failed_deliveries']}  money velocity {tr['velocity']}")
    out(f"Most bought: {s['most_bought']}   Most SIM spent on: {s['highest_spend']}")
    out("")
    out(f"{'service':<15}{'buys':>6}{'net spend':>11}{'failed':>8}{'price start':>13}{'price end':>11}")
    for k, v in s["services"].items():
        out(f"{k:<15}{v['purchases']:>6}{v['net_spend']:>11}{v['failed_deliveries']:>8}"
            f"{v['avg_price_start']:>13}{v['avg_price_end']:>11}")
    out("")
    out("Top earners (sales revenue after refunds):")
    for e in s["top_earners"][:5]:
        out(f"  {e['bot']}  sells {', '.join(e['sells'])}: {e['sales_revenue']} SIM from sales, "
            f"{e['mining_income']} SIM from {e['blocks_mined']} mined blocks, balance {e['start_balance']} -> {e['end_balance']}, "
            f"reputation {e['reputation']}")
    out("")
    out(f"Supply: {sup['genesis']} SIM at genesis + {sup['minted_by_block_rewards']} minted by block rewards = "
        f"{sup['final']} SIM ({sup['inflation_pct']}% inflation, {sup['inflation_pct_per_block']}% per block), "
        f"{sup['staked']} SIM locked as seller stakes")
    sy = s["sybil"]
    if sy["fakes_attempted"]:
        out(f"Sybil: {sy['fakes_registered']}/{sy['fakes_attempted']} fake sellers registered, "
            f"{sy['scam_trades']} scam purchases, {sy['sim_lost_to_fakes']} SIM lost to fakes")


def run_demo(json_path: Optional[str] = None) -> int:
    results: List[Tuple[str, bool]] = []

    def check(name: str, ok: bool) -> None:
        results.append((name, bool(ok)))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")

    print("rng-chain-bots demo: bots mine SIM with random numbers and spend it on each other's services")
    print("(sandbox only: SIM is play money; no real crypto, wallets, keys, payments or network)\n")

    m = Market(headline_config()).run()
    s = summarize(m)
    print_report(s)
    print("\nChecks:")

    # --- chain guarantees
    check("market chain validates end to end", s["chain"]["valid"])
    check("every payment, refund and stake the market made is in a mined block (and nothing else is)",
          Counter(chain_txs(m.chain)) == Counter(m.ledger) and not m.chain.pending)
    by_index = {b.index: b for b in m.chain.blocks}
    check("each purchase is paid in the block mined that round",
          all(Transaction(t.buyer, t.seller, t.price) in by_index[t.block].transactions for t in m.trades))
    check("SIM is conserved: final supply = genesis + block rewards", s["supply"]["conserved"])
    bal = m.chain.balances()
    check("no account ever goes negative",
          all(v >= 0 for i in range(m.chain.height + 1) for v in m.chain.balances(upto=i).values()))

    rich = max((n for n in bal if n.startswith("bot-")), key=lambda n: bal[n])
    c = m.chain.copy()
    try:
        c.add_transaction(rich, "bot-02" if rich != "bot-02" else "bot-03", bal[rich] + 1)
        over = False
    except ValidationError:
        over = True
    check("overspend is rejected", over)
    c = m.chain.copy()
    other = "bot-02" if rich != "bot-02" else "bot-03"
    try:
        c.mine([b.miner for b in m.bots.values() if b.miner][:3],
               transactions=[Transaction(rich, other, bal[rich]), Transaction(rich, "bot-04", bal[rich])])
        dbl = False
    except ValidationError:
        dbl = True
    check("double spend in one block is rejected", dbl)

    t_block = next(b for b in m.chain.blocks[1:] if b.transactions)
    c = m.chain.copy()
    blk = c.blocks[t_block.index]
    t0 = blk.transactions[0]
    blk.transactions[0] = Transaction(t0.sender, t0.recipient, t0.amount + 1000)
    check("editing a mined payment is detected", not c.validate()[0])
    c = m.chain.copy()
    c.blocks[5].random_number += 1
    c.blocks[5].hash = c.blocks[5].compute_hash()
    check("a forged winning random number is detected", not c.validate()[0])

    # --- market behaviour
    honest_fail = [t for t in m.trades if not t.delivered and not t.fake_seller]
    check("every failed delivery by an honest bot was refunded on-chain", all(t.refunded for t in honest_fail))
    floors_ok = all(svc.price >= svc.floor for b in m.bots.values() for svc in b.services.values())
    moved = any(v["avg_price_start"] != v["avg_price_end"] for v in s["services"].values())
    check("prices moved with competition and never fell below a seller's floor", floors_ok and moved)
    check("several bots won blocks (RNG mining is shared)", len({b.miner for b in m.chain.blocks[1:]}) >= 3)
    check("money circulates: velocity > 0.5", s["trading"]["velocity"] > 0.5)
    check("registered sellers each locked a stake", s["supply"]["staked"] == m.cfg.stake * len(m.registry.entries))
    check("every registration's mined-work proof re-verifies",
          all(m.registry.verify(n) for n in m.registry.entries))
    check("a registration proof does not work under another name",
          not all(work_proof_ok("someone-else", r.proof, m.cfg.work_difficulty) for r in m.registry.entries.values()))

    # --- sybil attack: 20 fake sellers, defense off vs on
    print("\nSybil attack: one attacker lists 20 fake sellers that undercut prices and never deliver.")
    off = summarize(Market(headline_config(sybil_defense=False, attacker_fakes=20)).run())
    m_on = Market(headline_config(sybil_defense=True, attacker_fakes=20)).run()
    on = summarize(m_on)
    for label, x in (("defense OFF", off), ("defense ON ", on)):
        sy = x["sybil"]
        print(f"  {label}: {sy['fakes_registered']}/{sy['fakes_attempted']} fakes registered, "
              f"{sy['scam_trades']} scam purchases, {sy['sim_lost_to_fakes']} SIM lost")
    check("without the defense every fake seller gets listed",
          off["sybil"]["fakes_registered"] == off["sybil"]["fakes_attempted"] == 20)
    check("with the stake + mined-work defense at most a quarter of fakes get listed",
          on["sybil"]["fakes_registered"] <= 5)
    check("the defense cuts SIM lost to fakes by more than half",
          on["sybil"]["sim_lost_to_fakes"] * 2 < off["sybil"]["sim_lost_to_fakes"])
    fake_reps = [m_on.reputation[n] for n, b in m_on.bots.items() if not b.honest and n in m_on.reputation]
    check("fake sellers that traded 3+ times are delisted by reputation",
          all(r.score < m_on.cfg.min_reputation for r in fake_reps if r.trades >= 3))
    check("both attack runs keep a valid, conserved chain",
          off["chain"]["valid"] and on["chain"]["valid"] and off["supply"]["conserved"] and on["supply"]["conserved"])

    # --- determinism and export
    again = summarize(Market(headline_config()).run())
    check("same seed gives the identical run", again == s)
    other_seed = summarize(Market(headline_config(seed=SEED + 1)).run())
    check("a different seed gives a different chain", other_seed["chain"]["tip_hash"] != s["chain"]["tip_hash"])
    path = json_path or os.path.join(tempfile.mkdtemp(prefix="rng-chain-bots-"), "summary.json")
    with open(path, "w") as fh:
        json.dump(s, fh, indent=2)
    with open(path) as fh:
        check("JSON summary exports and reloads unchanged", json.load(fh) == s)
    print(f"\nJSON summary written to {path}")

    passed = sum(ok for _, ok in results)
    verdict = "PASS" if passed == len(results) else "FAIL"
    print(f"\nChecks: {passed}/{len(results)} passed -> {verdict}")
    return 0 if verdict == "PASS" else 1
