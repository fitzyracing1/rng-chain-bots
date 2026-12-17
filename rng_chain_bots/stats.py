"""Turn a finished market run into the numbers people care about."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Dict

from .bots import SERVICE_KINDS
from .market import STAKE_POOL, Market


def summarize(m: Market) -> dict:
    ok, problems = m.chain.validate()
    final_bal = m.chain.balances()
    supply = sum(final_bal.values())
    minted = m.chain.params.block_reward * m.chain.height

    buys = Counter(t.kind for t in m.trades)
    spend: Dict[str, int] = defaultdict(int)       # SIM paid, minus refunds
    for t in m.trades:
        spend[t.kind] += t.price - (t.price if t.refunded else 0)
    services = {}
    first = m.history[0]["avg_price"] if m.history else {}
    last = m.history[-1]["avg_price"] if m.history else {}
    for k in SERVICE_KINDS:
        ks = [t for t in m.trades if t.kind == k]
        services[k] = {
            "purchases": buys.get(k, 0),
            "net_spend": spend.get(k, 0),
            "failed_deliveries": sum(1 for t in ks if not t.delivered),
            "avg_price_start": first.get(k, 0.0),
            "avg_price_end": last.get(k, 0.0),
        }

    revenue: Dict[str, int] = defaultdict(int)
    for t in m.trades:
        if not t.refunded:
            revenue[t.seller] += t.price
    mined = Counter(b.miner for b in m.chain.blocks[1:])
    start = m.chain.balances(upto=0)
    earners = []
    for name, b in m.bots.items():
        if b.miner is None:
            continue
        earners.append({
            "bot": name,
            "sells": sorted(b.services),
            "sales_revenue": revenue.get(name, 0),
            "blocks_mined": mined.get(name, 0),
            "mining_income": mined.get(name, 0) * m.chain.params.block_reward,
            "start_balance": start.get(name, 0),
            "end_balance": final_bal.get(name, 0),
            "reputation": round(m.reputation[name].score, 3) if name in m.reputation else None,
        })
    earners.sort(key=lambda e: (-e["sales_revenue"], e["bot"]))

    volume = sum(t.price for t in m.trades)
    supplies = [h["supply"] for h in m.history] or [supply]
    avg_supply = sum(supplies) / len(supplies)
    scams = [t for t in m.trades if t.fake_seller]
    fakes = [n for n, b in m.bots.items() if not b.honest]

    most_bought = max(SERVICE_KINDS, key=lambda k: (buys.get(k, 0), k)) if m.trades else None
    top_spend = max(SERVICE_KINDS, key=lambda k: (spend.get(k, 0), k)) if m.trades else None
    return {
        "config": {
            "seed": m.cfg.seed, "rounds": m.round, "bots": m.cfg.n_bots,
            "sybil_defense": m.cfg.sybil_defense, "block_reward": m.cfg.block_reward,
            "stake": m.cfg.stake if m.cfg.sybil_defense else 0,
            "attacker_fakes": m.cfg.attacker_fakes,
        },
        "chain": {"height": m.chain.height, "valid": ok, "problems": problems, "tip_hash": m.chain.tip.hash},
        "supply": {
            "genesis": m.genesis_supply, "minted_by_block_rewards": minted, "final": supply,
            "inflation_pct": round(100 * minted / m.genesis_supply, 2) if m.genesis_supply else 0.0,
            "inflation_pct_per_block": round(100 * m.chain.params.block_reward / m.genesis_supply, 3)
            if m.genesis_supply else 0.0,
            "staked": final_bal.get(STAKE_POOL, 0),
            "conserved": supply == m.genesis_supply + minted,
        },
        "trading": {
            "purchases": len(m.trades),
            "volume_sim": volume,
            "refunds": sum(1 for t in m.trades if t.refunded),
            "failed_deliveries": sum(1 for t in m.trades if not t.delivered),
            "velocity": round(volume / avg_supply, 3) if avg_supply else 0.0,
            "rejected_transactions": len(m.rejected_tx),
        },
        "most_bought": most_bought,
        "highest_spend": top_spend,
        "services": services,
        "top_earners": earners,
        "sybil": {
            "fakes_attempted": m.fakes_attempted,
            "fakes_registered": sum(1 for n in fakes if m.registry.is_registered(n)),
            "scam_trades": len(scams),
            "sim_lost_to_fakes": sum(t.price for t in scams),
        },
        "price_trend": {k: [h["avg_price"][k] for h in m.history] for k in SERVICE_KINDS},
    }
